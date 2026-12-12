"""Empirical, simultaneous degree-two swath matching on inter-line residuals.

No polynomial is fitted to bottom elevations. Local planes only compare two
surveys at the same XY cell centre. Source XYZ are immutable; the result is a
separate vertical correction model, not a sound-speed/sensor recalibration.
"""
from dataclasses import dataclass,asdict
from itertools import groupby,combinations
from collections import defaultdict
import json
import math
import numpy as np
from scipy.sparse import coo_matrix,vstack
from scipy.sparse.linalg import lsmr
from scipy.linalg import eigh
from .project import POINT_DTYPE,check_cancel,utc_now,atomic_json
from .attributes import prepare_attributes,values
from .adjustment import spatial_hash,_trim,metrics

PAIR=np.dtype([('x','f8'),('y','f8'),('d','f8'),('variance','f8'),
    ('ui','f8'),('uj','f8'),('ti','f8'),('tj','f8'),('ai','f8'),('aj','f8'),
    ('fi','f8',(3,)),('fj','f8',(3,)),('hash','u8'),('held','?')])


@dataclass
class LevelOptions:
    coordinate:str='angle'
    beam_cutoff:float|None=65.0
    angle_power:float=4.0
    weighted_grid:bool=True
    match_cell:float=1.0
    min_points:int=6
    max_roughness:float=.15
    max_slope_degrees:float=30.0
    max_pair_difference:float=5.0
    min_train:int=30
    min_holdout:int=10
    samples_per_pair:int=4096
    max_observations:int=200_000
    holdout_block:float=16.0
    max_correction:float=2.0
    tolerance:float=.05
    huber_scale:float=.01
    outer_inner_priority:float=3.0
    max_iterations:int=25
    anchor_ids:tuple=()
    window_size:float|None=None
    smoothness:float=.05

    def validate(self,project):
        if self.coordinate not in ('angle','across'):raise ValueError('Choose signed beam angle (degrees) or across-track distance (metres).')
        if self.beam_cutoff is not None and not 0<self.beam_cutoff<90:raise ValueError('Beam cutoff must be between 0 and 90 degrees, or disabled.')
        for name in ('match_cell','max_roughness','max_pair_difference','holdout_block','max_correction','tolerance','huber_scale'):
            if not math.isfinite(getattr(self,name)) or getattr(self,name)<=0:raise ValueError(f'{name} must be positive and finite.')
        if self.holdout_block<4*self.match_cell:raise ValueError('Spatial validation blocks must span at least four matching cells.')
        if not 0<self.max_slope_degrees<89:raise ValueError('Invalid matching slope limit.')
        if not 0<=self.angle_power<=20 or not 0<=self.outer_inner_priority<=20:raise ValueError('Invalid angle-weight exponent/overlap priority.')
        if not math.isclose(project.config.tile_size/self.match_cell,round(project.config.tile_size/self.match_cell)):
            raise ValueError('Matching cell size must divide the project tile size.')
        if (project.config.tile_size/self.match_cell)**2*220>project.config.memory_budget_mb*1024**2*.4:
            raise ValueError('Matching tile arrays exceed the memory plan; increase matching cell size.')
        if self.min_points<6 or min(self.min_train,self.min_holdout)<3 or self.samples_per_pair<self.min_train+self.min_holdout:raise ValueError('Insufficient matching/holdout sample budget.')
        if not 100<=self.max_observations<=500_000 or self.max_observations*PAIR.itemsize*5>project.config.memory_budget_mb*1024**2*.6:
            raise ValueError('Overlap observation budget exceeds the memory plan; lower the sample budget.')
        if self.window_size is not None and (not math.isfinite(self.window_size) or self.window_size<=0):raise ValueError('Along-track window length must be positive in the mapped ping/time units.')
        if not math.isfinite(self.smoothness) or self.smoothness<=0:raise ValueError('Window regularisation must be positive.')
        if not 1<=self.max_iterations<=100:raise ValueError('Invalid iteration limit.')


def interpolate_coefficients(parameters,along):
    knots=np.asarray(parameters['knots']);coef=np.asarray(parameters['coefficients'])
    if len(knots)==1:return np.broadcast_to(coef[0],(len(along),3))
    return np.column_stack([np.interp(along,knots,coef[:,k]) for k in range(3)])


def evaluate(parameters,u,along=None):
    u=np.asarray(u,dtype=float);along=np.zeros_like(u) if along is None else np.asarray(along)
    coef=interpolate_coefficients(parameters,along)
    return coef[:,0]*u*u+coef[:,1]*u+coef[:,2]


def _hats(knots,t):
    if len(knots)==1:return np.zeros(len(t),dtype=int),np.zeros(len(t),dtype=int),np.ones(len(t)),np.zeros(len(t))
    left=np.clip(np.searchsorted(knots,t,side='right')-1,0,len(knots)-2);right=left+1
    weight=np.clip((t-knots[left])/(knots[right]-knots[left]),0,1)
    return left,right,1-weight,weight


def _summary(project,row,descriptor,options,cancel,ranges):
    """Bounded sufficient statistics; compare plane intercepts at identical XY."""
    cell=options.match_cell;side=round(project.config.tile_size/cell);size=side*side
    sums=np.zeros((18,size));u_scale=60.0 if options.coordinate=='angle' else 50.0
    with project.raw_path(row['sid'],row['tx'],row['ty']).open('rb') as stream:
        while True:
            check_cancel(cancel);p=np.fromfile(stream,dtype=POINT_DTYPE,count=project.config.chunk_points)
            if not len(p):break
            good=~p['rejected'];p=p[good]
            if not len(p):continue
            attrs=values(project,descriptor,p);u=attrs[options.coordinate]
            required=np.isfinite(u)
            if options.beam_cutoff or options.weighted_grid:required &= np.isfinite(attrs['angle'])&(abs(attrs['angle'])<90)
            if options.window_size:required &= np.isfinite(attrs['along'])
            if not required.all():raise ValueError(f'Swath {row["sid"]}: missing/invalid sonar attributes; map the required fields or disable angle-dependent options.')
            if options.beam_cutoff:
                mask=abs(attrs['angle'])<=options.beam_cutoff;p=p[mask];attrs={k:v[mask] for k,v in attrs.items()};u=u[mask]
            if not len(p):continue
            ranges[0]=min(ranges[0],float(u.min()));ranges[1]=max(ranges[1],float(u.max()))
            if options.window_size:ranges[2]=min(ranges[2],float(attrs['along'].min()));ranges[3]=max(ranges[3],float(attrs['along'].max()))
            gx=np.floor(p['x']/cell+1e-7).astype('i8');gy=np.floor(p['y']/cell+1e-7).astype('i8')
            ix=gx-round(row['tx']*project.config.tile_size/cell);iy=gy-round(row['ty']*project.config.tile_size/cell)
            key=iy*side+ix;dx=p['x']-(gx+.5)*cell;dy=p['y']-(gy+.5)*cell;z=p['z'];u=u/u_scale
            along=np.where(np.isfinite(attrs['along']),attrs['along'],0)
            angle=np.where(np.isfinite(attrs['angle']),abs(attrs['angle']),0)
            arrays=(np.ones(len(p)),dx,dy,dx*dx,dx*dy,dy*dy,z,dx*z,dy*z,z*z,
                    u,u*u,dx*u,dy*u,dx*u*u,dy*u*u,along,angle)
            for target,a in zip(sums,arrays):target+=np.bincount(key,weights=a,minlength=size)
    good=sums[0]>=options.min_points;key=np.flatnonzero(good)
    if not len(key):return None
    s=sums[:,key];n=s[0];normal=np.empty((len(key),3,3))
    normal[:,0,:]=s[[0,1,2]].T;normal[:,1,:]=s[[1,3,4]].T;normal[:,2,:]=s[[2,4,5]].T
    eig=np.linalg.eigvalsh(normal);valid=eig[:,0]>np.maximum(eig[:,-1]*1e-9,1e-12)
    key=key[valid];s=s[:,valid];n=n[valid];normal=normal[valid]
    if not len(key):return None
    inverse=np.linalg.inv(normal);rhs=s[[6,7,8]].T;beta=np.einsum('nij,nj->ni',inverse,rhs)
    rms=np.sqrt(np.maximum(0,(s[9]-np.sum(beta*rhs,axis=1))/n))
    good=(rms<=options.max_roughness)&(np.hypot(beta[:,1],beta[:,2])<=math.tan(math.radians(options.max_slope_degrees)))
    for patch in project.exclusions():
        x=(key%side+.5)*cell+row['tx']*project.config.tile_size;y=(key//side+.5)*cell+row['ty']*project.config.tile_size
        good &= ~((x>=patch['xmin'])&(x<=patch['xmax'])&(y>=patch['ymin'])&(y<=patch['ymax']))
    # The same plane-evaluation operator is applied to correction basis values.
    # This avoids translating unequal point centroids into a false height bias.
    first=inverse[:,0,:]
    f1=np.sum(first*s[[10,12,13]].T,axis=1);f2=np.sum(first*s[[11,14,15]].T,axis=1)
    return dict(key=key[good],z=beta[good,0],rms=rms[good],n=n[good],
        f=np.column_stack([f2,f1,np.ones(len(key))])[good],u=(s[10]/n*u_scale)[good],
        t=(s[16]/n)[good],angle=(s[17]/n)[good])


def collect(project,options,attributes,progress=None,cancel=None):
    pairs={};ranges={s['id']:[np.inf,-np.inf,np.inf,-np.inf] for s in project.swaths()}
    groups=[(key,list(rows)) for key,rows in groupby(project.tile_rows(),key=lambda r:(r['tx'],r['ty']))]
    cap=options.samples_per_pair;side=round(project.config.tile_size/options.match_cell)
    for number,((tx,ty),rows) in enumerate(groups):
        check_cancel(cancel);loaded=[];loaded_bytes=0
        for row in rows:
            data=_summary(project,row,attributes[str(row['sid'])],options,cancel,ranges[row['sid']])
            if data is not None:
                loaded_bytes+=sum(a.nbytes for a in data.values())
                if loaded_bytes>project.config.memory_budget_mb*1024**2*.25:
                    raise ValueError('Too many dense swaths overlap this matching tile for the memory plan. Increase matching cell size or the memory budget; full observations remain unchanged.')
                loaded.append((row['sid'],data))
        for (si,a),(sj,b) in combinations(loaded,2):
            _,ia,ib=np.intersect1d(a['key'],b['key'],assume_unique=True,return_indices=True)
            if not len(ia):continue
            d=a['z'][ia]-b['z'][ib];good=abs(d)<=options.max_pair_difference;ia=ia[good];ib=ib[good];d=d[good]
            if not len(ia):continue
            out=np.empty(len(ia),dtype=PAIR);k=a['key'][ia]
            out['x']=(k%side+.5)*options.match_cell+tx*project.config.tile_size
            out['y']=(k//side+.5)*options.match_cell+ty*project.config.tile_size;out['d']=d
            out['variance']=.01**2+a['rms'][ia]**2/np.minimum(a['n'][ia],25)+b['rms'][ib]**2/np.minimum(b['n'][ib],25)
            for target,source in (('u','u'),('t','t'),('a','angle'),('f','f')):
                out[target+'i']=a[source][ia];out[target+'j']=b[source][ib]
            out['hash']=spatial_hash(out['x'],out['y'],options.match_cell);out['held']=spatial_hash(out['x'],out['y'],options.holdout_block)%5==0
            pair=(si,sj);pairs[pair]=_trim(np.concatenate([pairs.get(pair,np.empty(0,dtype=PAIR)),out]),cap)
        next_cap=min(options.samples_per_pair,options.max_observations//max(len(pairs),1))
        if next_cap<options.min_train+options.min_holdout:raise ValueError('Overlap graph exceeds the sample budget; increase the budget or split the block.')
        if next_cap<cap:cap=next_cap;pairs={p:_trim(a,cap) for p,a in pairs.items()}
        if progress:progress(.15+.45*(number+1)/max(len(groups),1),f'Match overlap planes: {number+1}/{len(groups)} tiles')
    usable={p:a for p,a in pairs.items() if np.sum(~a['held'])>=options.min_train and np.sum(a['held'])>=options.min_holdout}
    rejected=[dict(pair=list(p),samples=len(a),reason='Insufficient training/spatial holdout support') for p,a in pairs.items() if p not in usable]
    return usable,rejected,ranges


def solve_leveling(project,options=None,mappings=None,progress=None,cancel=None):
    options=options or LevelOptions();options.validate(project);swaths=project.swaths();ids=[s['id'] for s in swaths]
    if len(ids)<2:raise ValueError('At least two independently identified swaths are required.')
    if any(not json.loads(s['options']).get('identity_confirmed') for s in swaths):raise ValueError('Confirm swath identities before matching.')
    attributes=prepare_attributes(project,mappings,lambda f,msg:progress(.15*f,msg) if progress else None,cancel)
    for s in swaths:
        desc=attributes[str(s['id'])]
        required=[options.coordinate]+(['angle'] if options.beam_cutoff or options.weighted_grid else [])+(['along'] if options.window_size else [])
        missing=[key for key in set(required) if not desc.get(key)]
        if missing:raise ValueError(f'{s["name"]}: missing mapped {", ".join(missing)}. Use Sonar attributes; LAS scan angles are not assumed to be MBES beam angles.')
    pairs,rejected,ranges=collect(project,options,attributes,progress,cancel)
    if not pairs:raise ValueError('No usable overlaps. Check swath coordinates, matching cell size, outer-beam cutoff and quality limits.')
    parent={sid:sid for sid in ids}
    def find(sid):
        while parent[sid]!=sid:parent[sid]=parent[parent[sid]];sid=parent[sid]
        return sid
    for si,sj in pairs:parent[find(si)]=find(sj)
    components=defaultdict(list)
    for sid in ids:components[find(sid)].append(sid)
    anchors=set(options.anchor_ids)
    if not anchors<=set(ids):raise ValueError('Unknown reference swath.')
    for component in components.values():
        if not anchors.intersection(component):anchors.add(min(component))
    knots={};offsets={};columns=0
    for sid in ids:
        if options.window_size and np.isfinite(ranges[sid][2]):
            start,stop=ranges[sid][2:];nodes=max(2,math.ceil((stop-start)/(options.window_size/2))+1)
            knots[sid]=np.linspace(start,stop,nodes) if stop>start else np.array([start])
        else:knots[sid]=np.array([0.])
        if sid not in anchors:offsets[sid]=columns;columns+=3*len(knots[sid])
    if not columns:raise ValueError('All supported swaths are fixed; select fewer reference lines.')
    if columns>2048:raise ValueError('This release supports 2,048 free coefficients. Increase the along-track window size or split the block.')
    ri=[];ci=[];vv=[];targets=[];weights=[];position=0
    for (si,sj),a in pairs.items():
        train=a[~a['held']];rows=np.arange(position,position+len(train))
        for sid,side,sign in ((si,'i',1),(sj,'j',-1)):
            if sid in anchors:continue
            left,right,wl,wr=_hats(knots[sid],train['t'+side])
            for nodes,w in ((left,wl),(right,wr)):
                for k in range(3):ri.append(rows);ci.append(offsets[sid]+nodes*3+k);vv.append(sign*train['f'+side][:,k]*w)
        targets.append(-train['d'])
        # Prefer complementary outer/inner geometry, while retaining all valid pairs.
        priority=1+options.outer_inner_priority*np.minimum(abs(train['ai']-train['aj'])/65.,1)
        weights.append(priority/(train['variance']*len(train)));position+=len(train)
    A=coo_matrix((np.concatenate(vv),(np.concatenate(ri),np.concatenate(ci))),shape=(position,columns)).tocsr();b=np.concatenate(targets);base=np.concatenate(weights)
    reg_rows=[];reg_cols=[];reg_values=[];r=0
    if options.window_size:
        for sid,offset in offsets.items():
            for node in range(len(knots[sid])-1):
                for k in range(3):reg_rows.extend([r,r]);reg_cols.extend([offset+3*node+k,offset+3*(node+1)+k]);reg_values.extend([-options.smoothness,options.smoothness]);r+=1
    R=coo_matrix((reg_values,(reg_rows,reg_cols)),shape=(r,columns)).tocsr()
    check_cancel(cancel);normal=(A.T@A+R.T@R).toarray();diag=np.sqrt(np.maximum(normal.diagonal(),1e-30));normal/=diag[:,None]*diag[None,:]
    low=float(eigh(normal,subset_by_index=[0,0],eigvals_only=True,check_finite=False)[0]);high=float(eigh(normal,subset_by_index=[columns-1,columns-1],eigvals_only=True,check_finite=False)[0])
    if low<=max(high,1)*1e-10:raise ValueError('Quadratic coefficients are not identifiable from these overlaps. Add wider/complementary overlaps, fix reference lines, use larger along-track windows, or use bias/plane adjustment. No arbitrary warp has been estimated.')
    x=np.zeros(columns);robust=np.ones(len(b));iterations=0;converged=False
    for iteration in range(options.max_iterations):
        check_cancel(cancel);w=np.sqrt(base*robust);matrix=vstack([A.multiply(w[:,None]),R],format='csr')
        solved=lsmr(matrix,np.r_[b*w,np.zeros(R.shape[0])],atol=1e-10,btol=1e-10,maxiter=max(500,columns*8))
        if solved[1] not in (0,1,2,4,5):raise RuntimeError(f'Global quadratic solve did not converge: LSMR status {solved[1]}.')
        new=solved[0];residual=A@new-b
        sigma=max(options.huber_scale,1.4826*float(np.median(abs(residual-np.median(residual)))))
        robust=np.minimum(1,1.5*sigma/np.maximum(abs(residual),1e-15));iterations=iteration+1
        done=np.max(abs(new-x))<1e-7;x=new
        if progress:progress(.6+.3*iterations/options.max_iterations,f'Global robust quadratic solve: iteration {iterations}')
        if done:converged=True;break
    corrections={};max_shift=0.
    for sid in ids:
        scale=60. if options.coordinate=='angle' else 50.
        coef=np.zeros((len(knots[sid]),3)) if sid in anchors else x[offsets[sid]:offsets[sid]+3*len(knots[sid])].reshape(-1,3)
        original=coef/np.array([scale*scale,scale,1.])
        domain=ranges[sid][:2] if np.isfinite(ranges[sid][0]) else [0.,0.]
        corrections[str(sid)]=dict(coordinate=options.coordinate,units='degrees' if options.coordinate=='angle' else 'metres',
            knots=knots[sid].tolist(),coefficients=original.tolist(),fixed=sid in anchors,domain=domain,
            along_kind=attributes[str(sid)].get('along_kind','timestamp'),bias=float(original[0,2]),sx=0.,sy=0.,x0=0.,y0=0.)
        for a_,b_,c_ in original:
            u=np.r_[domain,(-b_/(2*a_)) if abs(a_)>1e-15 and domain[0]<-b_/(2*a_)<domain[1] else domain[0]]
            max_shift=max(max_shift,float(np.max(abs(a_*u*u+b_*u+c_))))
    solution=dict(version=2,created=utc_now(),project_root=str(project.root),swath_ids=ids,model='quadratic',
        options=asdict(options),corrections=corrections,attributes=attributes,anchors=sorted(anchors),components=list(components.values()),
        excluded_patches=project.exclusions(),rank_ratio=low/high,iterations=iterations,irls_converged=converged,rejected_pairs=rejected,
        gridding=dict(weighted=options.weighted_grid,angle_power=options.angle_power,beam_cutoff=options.beam_cutoff,attributes=attributes),
        weighting='Empirical plane scatter; Huber IRLS; balanced line pairs; complementary inner/outer priority. Not instrument uncertainty.',
        gauge='Each listed reference swath is fixed at a=b=c=0; one reference is chosen per disconnected component.',
        window_model='Piecewise-linear coefficients with 50% overlapping knot spacing and first-difference regularisation.' if options.window_size else 'One quadratic per swath.')
    before={False:[],True:[]};after={False:[],True:[]};reports=[];diagnostics=defaultdict(list)
    for (si,sj),a in pairs.items():
        di=_predicted(corrections[str(si)],a['fi'],a['ti']);dj=_predicted(corrections[str(sj)],a['fj'],a['tj']);residual=a['d']+di-dj
        report=dict(i=si,j=sj)
        for held,name in ((False,'training'),(True,'holdout')):
            mask=a['held']==held;before[held].append(a['d'][mask]);after[held].append(residual[mask]);report[name]=dict(before=metrics(a['d'][mask]),after=metrics(residual[mask]))
        reports.append(report)
        # Dots on the fit plot are the correction required after removing the
        # neighbour's fitted correction, not raw bottom elevations.
        for sid,side,sign,other in ((si,'i',1,dj),(sj,'j',-1,di)):
            take=np.linspace(0,len(a)-1,min(512,len(a)),dtype=int)
            data=np.column_stack([a['u'+side],a['t'+side],sign*a['d'],sign*residual,-sign*a['d']+other,a['held']])[take]
            diagnostics[sid].append(data)
    solution['pairs']=reports;solution['network_cycle_count']=len(pairs)-len(ids)+len(components)
    for held,name in ((False,'training'),(True,'holdout')):solution[name]=dict(before=metrics(np.concatenate(before[held])),after=metrics(np.concatenate(after[held])))
    solution['diagnostics']={str(sid):np.concatenate(chunks)[::max(1,math.ceil(sum(len(c) for c in chunks)/2048))].tolist() for sid,chunks in diagnostics.items()}
    degraded=[p for p in reports if p['holdout']['after']['rmse']>p['holdout']['before']['rmse']+max(.005,options.tolerance*.2)]
    solution['max_shift']=max_shift;solution['max_tilt']=None
    solution['meets_tolerance']=all(p['holdout']['after']['p95_abs']<=options.tolerance for p in reports)
    solution['safe_to_apply']=bool(converged and max_shift<=options.max_correction and not degraded and solution['holdout']['after']['rmse']<=solution['holdout']['before']['rmse']+.001)
    warnings=['Empirical relative continuity only; not acoustic refraction correction or absolute-depth calibration.',
        'Quadratic correction is evaluated on original observations. No spatial smoothing or object deletion is applied.',
        'Spatial holdout uses different XY patches of these surveys, not independent hydrographic controls.',
        'Degree two limits flexibility but does not prove feature preservation. Inspect pile/wreck relief and cross-sections.',
        'Weighted gridding does not fill unobserved gaps. Any interpolated display pixels remain separate derived products.']
    if len(components)>1:warnings.append(f'{len(components)} disconnected components have separate relative datums.')
    if options.window_size:warnings.append('Along-track coefficients depend on mapped ping/time values, linear interpolation and regularisation; inspect window transitions and poorly supported intervals.')
    if not converged:warnings.append('Robust IRLS did not converge within the iteration cap; application is blocked.')
    if not solution['meets_tolerance']:warnings.append('Some spatial holdout residuals exceed the requested P95 tolerance.')
    if not solution['safe_to_apply']:warnings.append('Application blocked by correction magnitude or holdout-degradation safeguards.')
    solution['warnings']=warnings
    path=project.root/'reports'/('leveling_'+solution['created'].replace(':','-')+'.json');atomic_json(path,solution)
    project.record('estimate_adjustment',dict(model='quadratic',created=solution['created'],report=path.name,options=asdict(options),safe_to_apply=solution['safe_to_apply']))
    if progress:progress(1,'Quadratic candidate ready; inspect residual curves, objects and before/after hillshade before applying.')
    return solution


def _predicted(parameters,features,along):
    scale=60. if parameters['coordinate']=='angle' else 50.
    coef=interpolate_coefficients(parameters,along)*np.array([scale*scale,scale,1.])
    return np.sum(coef*features,axis=1)
