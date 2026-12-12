"""Robust simultaneous relative-height adjustment on matched local cell planes.

This estimates object-space vertical bias/tilt, not sonar sensor calibration.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from itertools import groupby, combinations
from collections import defaultdict
import math
import json
import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import lsmr
from scipy.linalg import eigh
from .project import check_cancel, correction, utc_now, atomic_json

OBS = np.dtype([('x','f8'),('y','f8'),('d','f8'),('variance','f8'),('hash','u8'),('held','?')])


@dataclass
class AdjustOptions:
    model: str = 'bias'
    min_points: int = 6
    max_roughness: float = .15
    max_slope_degrees: float = 30.0
    max_pair_difference: float = 5.0
    min_train: int = 30
    min_holdout: int = 10
    samples_per_pair: int = 2048
    max_observations: int = 500_000
    holdout_block: float = 16.0
    max_correction: float = 2.0
    max_tilt: float = .005
    tolerance: float = .05
    max_iterations: int = 20
    anchor_ids: tuple = ()

    def validate(self):
        if self.model not in ('bias','plane'):
            raise ValueError('Model must be bias or plane.')
        for field in ('max_roughness','max_pair_difference','max_correction','max_tilt',
                      'holdout_block','tolerance'):
            if not math.isfinite(getattr(self,field)) or getattr(self,field)<=0:
                raise ValueError(f'{field} must be positive and finite.')
        if not 0 < self.max_slope_degrees < 89:
            raise ValueError('Slope limit must be between 0 and 89 degrees.')
        if self.min_points<6 or self.min_train<3 or self.min_holdout<3:
            raise ValueError('Too few points or validation samples requested.')
        if self.samples_per_pair < self.min_train+self.min_holdout:
            raise ValueError('Increase the per-pair sample budget.')
        if not 100 <= self.max_observations <= 2_000_000:
            raise ValueError('Observation budget must be between 100 and 2,000,000.')


def spatial_hash(x,y,spacing):
    ix = np.floor(x/spacing).astype(np.int64).astype(np.uint64)
    iy = np.floor(y/spacing).astype(np.int64).astype(np.uint64)
    return (ix*np.uint64(11400714819323198485)) ^ (iy*np.uint64(14029467366897019727))


def _trim(a, cap):
    if len(a)<=cap:
        return a
    # Separate quotas preserve independent geographic holdout blocks.
    train,held = a[~a['held']],a[a['held']]
    chunks = []
    for b,k in ((train,int(cap*.8)),(held,cap-int(cap*.8))):
        if len(b)>k:
            b = b[np.argpartition(b['hash'],k-1)[:k]]
        chunks.append(b)
    return np.concatenate(chunks)


def collect_observations(project,options,progress=None,cancel=None):
    pairs = {}
    rows = project.tile_rows()
    groups = [(key,list(values)) for key,values in groupby(rows,key=lambda r:(r['tx'],r['ty']))]
    cap = options.samples_per_pair
    exclusions=project.exclusions()
    for i,(_,tile_rows) in enumerate(groups):
        check_cancel(cancel)
        loaded = []
        for row in tile_rows:
            cells = project.cells(row)
            mask = ((cells['n']>=options.min_points) & cells['fit']
                    & (cells['rms']<=options.max_roughness)
                    & (np.hypot(cells['sx'],cells['sy'])<=math.tan(math.radians(options.max_slope_degrees))))
            loaded.append((row,cells[mask]))
        for (ri,ci),(rj,cj) in combinations(loaded,2):
            check_cancel(cancel)
            _,ai,aj = np.intersect1d(ci['key'],cj['key'],assume_unique=True,return_indices=True)
            if not len(ai):
                continue
            ci2,cj2 = ci[ai],cj[aj]
            delta = ci2['z']-cj2['z']
            valid = abs(delta)<=options.max_pair_difference
            ci2,cj2,delta = ci2[valid],cj2[valid],delta[valid]
            if not len(delta):
                continue
            x,y = project.cell_xy(ri,ci2)
            keep=np.ones(len(x),dtype=bool)
            for patch in exclusions:
                keep &= ~((x>=patch['xmin'])&(x<=patch['xmax'])&(y>=patch['ymin'])&(y<=patch['ymax']))
            x,y,ci2,cj2,delta=x[keep],y[keep],ci2[keep],cj2[keep],delta[keep]
            if not len(x):continue
            a = np.empty(len(x),dtype=OBS)
            a['x'],a['y'],a['d'] = x,y,delta
            a['variance'] = (.01**2 + ci2['rms']**2/np.minimum(ci2['n'],25)
                             + cj2['rms']**2/np.minimum(cj2['n'],25))
            a['hash'] = spatial_hash(x,y,project.config.qc_cell)
            a['held'] = spatial_hash(x,y,options.holdout_block)%5==0
            pair = (ri['sid'],rj['sid'])
            pairs[pair] = _trim(np.concatenate((pairs.get(pair,np.empty(0,dtype=OBS)),a)),cap)
        newcap = min(options.samples_per_pair,options.max_observations//max(len(pairs),1))
        if newcap < max(64,options.min_train+options.min_holdout):
            raise ValueError('Too many overlap pairs for the configured observation budget. Increase the budget or split the survey.')
        if newcap < cap:
            cap = newcap
            pairs = {p:_trim(a,cap) for p,a in pairs.items()}
        if progress:
            progress(.55*(i+1)/max(len(groups),1),f'Compare overlaps: {i+1}/{len(groups)} tiles; {len(pairs)} pairs')
    usable = {p:a for p,a in pairs.items() if np.count_nonzero(~a['held'])>=options.min_train
              and np.count_nonzero(a['held'])>=options.min_holdout}
    rejected = [{'pair':list(p),'samples':len(a),'reason':'Insufficient training or spatial holdout support'}
                for p,a in pairs.items() if p not in usable]
    return usable,rejected


def metrics(values):
    v = np.asarray(values)
    if not len(v):
        return dict(n=0,median=None,rmse=None,mae=None,nmad=None,p95_abs=None)
    median = float(np.median(v))
    return dict(n=len(v),median=median,rmse=float(np.sqrt(np.mean(v*v))),mae=float(np.mean(abs(v))),
                nmad=float(1.4826*np.median(abs(v-median))),p95_abs=float(np.quantile(abs(v),.95)))


def solve_adjustment(project,options=None,progress=None,cancel=None):
    options = options or AdjustOptions()
    options.validate()
    swaths = project.swaths()
    if len(swaths)<2:
        raise ValueError('Import at least two independently identified swaths.')
    if any(not json.loads(s['options']).get('identity_confirmed',False) for s in swaths):
        raise ValueError('Swath identities are unconfirmed. Confirm the mapping in the swath inspector before adjustment.')
    pairs,rejected = collect_observations(project,options,progress,cancel)
    if not pairs:
        raise ValueError('No overlaps with enough valid local planes and spatial holdout support. Check density, QC cell size and quality limits.')
    ids = [s['id'] for s in swaths]
    if not set(options.anchor_ids)<=set(ids):
        raise ValueError('Unknown anchor swath id.')
    parent = {sid:sid for sid in ids}
    def find(sid):
        while parent[sid]!=sid:
            parent[sid] = parent[parent[sid]]
            sid = parent[sid]
        return sid
    for a,b in pairs:
        parent[find(a)] = find(b)
    components = defaultdict(list)
    for sid in ids:
        components[find(sid)].append(sid)
    anchors = set(options.anchor_ids)
    for component in components.values():
        if not anchors.intersection(component):
            anchors.add(min(component))
    parameters = 1 if options.model=='bias' else 3
    free = {sid:i for i,sid in enumerate(sid for sid in ids if sid not in anchors)}
    if not free:
        raise ValueError('All swaths are fixed. Leave at least one swath free.')
    if len(free)*parameters>2048:
        raise ValueError('This release caps identifiability analysis at 2,048 free parameters. Split the block or use bias-only.')
    centers = {s['id']:((s['xmin']+s['xmax'])/2,(s['ymin']+s['ymax'])/2,
                     max(10,(s['xmax']-s['xmin'])/2,(s['ymax']-s['ymin'])/2)) for s in swaths}
    row_indices,col_indices,values = [],[],[]
    targets,weights = [],[]
    position = 0
    for (si,sj),a in pairs.items():
        train = a[~a['held']]
        rows = np.arange(position,position+len(train))
        for sid,sign in ((si,1),(sj,-1)):
            if sid in anchors:
                continue
            x0,y0,scale = centers[sid]
            basis = [np.ones(len(train))]
            if parameters==3:
                basis += [(train['x']-x0)/scale,(train['y']-y0)/scale]
            for k,b in enumerate(basis):
                row_indices.append(rows)
                col_indices.append(np.full(len(rows),free[sid]*parameters+k))
                values.append(sign*b)
        targets.append(-train['d'])
        weights.append(1/(train['variance']*len(train)))
        position += len(train)
    A = coo_matrix((np.concatenate(values),(np.concatenate(row_indices),np.concatenate(col_indices))),
                   shape=(position,len(free)*parameters)).tocsr()
    b,base = np.concatenate(targets),np.concatenate(weights)
    check_cancel(cancel)
    # Detect geometry that cannot constrain the chosen correction model.
    gram = (A.T@A).toarray()
    diag = np.sqrt(np.maximum(np.diag(gram),1e-30))
    normal = gram/diag[:,None]/diag[None,:]
    low = float(eigh(normal,subset_by_index=[0,0],check_finite=False,eigvals_only=True)[0])
    high = float(eigh(normal,subset_by_index=[len(diag)-1,len(diag)-1],check_finite=False,eigvals_only=True)[0])
    if low <= high*1e-10:
        raise ValueError('Overlap geometry cannot constrain this model. Try bias-only, add cross-lines, or fix additional well-established reference swaths.')
    robust = np.ones(len(b))
    x = np.zeros(A.shape[1])
    iterations = 0
    for iteration in range(options.max_iterations):
        check_cancel(cancel)
        w = np.sqrt(base*robust)
        result = lsmr(A.multiply(w[:,None]),b*w,atol=1e-10,btol=1e-10,
                      maxiter=max(500,A.shape[1]*6))
        new = result[0]
        if result[1] not in (0,1,2,4,5):
            raise RuntimeError(f'Sparse adjustment did not converge (LSMR status {result[1]}).')
        residual = A@new-b
        sigma = max(.005,1.4826*float(np.median(abs(residual-np.median(residual)))))
        robust = np.minimum(1,1.5*sigma/np.maximum(abs(residual),1e-15))
        iterations = iteration+1
        done = np.max(abs(new-x))<1e-7
        x = new
        if progress:
            progress(.55+.35*iterations/options.max_iterations,f'Robust network solve: iteration {iterations}; scale {sigma:.4f} m')
        if done:
            break
    corrections = {}
    for sid in ids:
        x0,y0,scale = centers[sid]
        p = np.zeros(3)
        if sid in free:
            p[:parameters] = x[free[sid]*parameters:(free[sid]+1)*parameters]
        corrections[str(sid)] = dict(bias=float(p[0]),sx=float(p[1]/scale),sy=float(p[2]/scale),
                                     x0=x0,y0=y0,fixed=sid in anchors)
    solution = dict(version=1,created=utc_now(),project_root=str(project.root),
                    swath_ids=ids,model=options.model,options=asdict(options),
                    corrections=corrections,components=list(components.values()),anchors=sorted(anchors),
                    rejected_pairs=rejected,iterations=iterations,rank_ratio=low/high)
    solution['weighting']='Empirical local-plane scatter with a 0.01 m modelling floor; not instrument TPU or absolute accuracy.'
    solution['excluded_patches']=project.exclusions()
    solution['network_cycle_count']=len(pairs)-len(ids)+len(components)
    before = {False:[],True:[]}
    after = {False:[],True:[]}
    pair_reports = []
    for (si,sj),a in pairs.items():
        check_cancel(cancel)
        residual = a['d'] + correction(solution,si,a['x'],a['y'])-correction(solution,sj,a['x'],a['y'])
        report = dict(i=si,j=sj)
        for held,name in ((False,'training'),(True,'holdout')):
            selected = a['held']==held
            before[held].append(a['d'][selected])
            after[held].append(residual[selected])
            report[name] = dict(before=metrics(a['d'][selected]),after=metrics(residual[selected]))
        pair_reports.append(report)
    solution['pairs'] = pair_reports
    for held,name in ((False,'training'),(True,'holdout')):
        bv,av = np.concatenate(before[held]),np.concatenate(after[held])
        solution[name] = dict(before=metrics(bv),after=metrics(av))
        if held:
            edges = np.linspace(-max(options.tolerance*5,float(np.quantile(abs(bv),.99)),.05),
                                 max(options.tolerance*5,float(np.quantile(abs(bv),.99)),.05),81)
            solution['histogram'] = dict(edges=edges.tolist(),before=np.histogram(bv,edges)[0].tolist(),
                                         after=np.histogram(av,edges)[0].tolist())
    max_shift,max_slope = 0.0,0.0
    for s in swaths:
        p = corrections[str(s['id'])]
        xx = np.array([s['xmin'],s['xmin'],s['xmax'],s['xmax']])
        yy = np.array([s['ymin'],s['ymax'],s['ymin'],s['ymax']])
        max_shift = max(max_shift,float(np.max(abs(correction(solution,s['id'],xx,yy)))))
        max_slope = max(max_slope,math.hypot(p['sx'],p['sy']))
    held = solution['holdout']
    improved = held['after']['rmse']<=held['before']['rmse']+.001
    # Check each supported pair too: pooled results can conceal a degraded seam.
    degraded = [p for p in pair_reports if p['holdout']['after']['rmse']>
                p['holdout']['before']['rmse']+max(.005,options.tolerance*.2)]
    solution['max_shift'] = max_shift
    solution['max_tilt'] = max_slope
    solution['meets_tolerance'] = all(p['holdout']['after']['p95_abs']<=options.tolerance for p in pair_reports)
    solution['safe_to_apply'] = bool(improved and not degraded and max_shift<=options.max_correction
                                      and max_slope<=options.max_tilt)
    warnings = ['Relative alignment only: reference swaths define the datum; absolute accuracy is not established.',
                'Holdout uses separate spatial blocks of the same surveys, not independent survey control.']
    if len(components)>1:
        warnings.append(f'{len(components)} disconnected components; relative heights between components are unconstrained.')
    if solution['network_cycle_count']==0 and len(ids)>20:
        warnings.append('The overlap graph has no redundant cycles; long-chain drift is weakly checked. Independent cross-lines or distributed controls are needed.')
    isolated = [v[0] for v in components.values() if len(v)==1]
    if isolated:
        warnings.append(f'No supported overlaps for swaths {isolated}; no correction estimated for them.')
    if not solution['meets_tolerance']:
        warnings.append('One or more overlap pairs exceed the requested holdout P95 tolerance.')
    if not solution['safe_to_apply']:
        warnings.append('Application blocked: a shift/tilt limit or holdout degradation safeguard failed.')
    if options.model=='plane':
        warnings.append('Planar height trends are empirical corrections; they are not estimated sonar roll/pitch calibration.')
    solution['warnings'] = warnings
    name = 'adjustment_'+solution['created'].replace(':','-').replace('+','_')+'.json'
    atomic_json(project.root/'reports'/name,solution)
    project.record('estimate_adjustment',dict(model=options.model,created=solution['created'],report=name,options=asdict(options),safe_to_apply=solution['safe_to_apply']))
    if progress:
        progress(1,'Candidate ready. Review holdout residuals and reference swaths before applying.')
    return solution
