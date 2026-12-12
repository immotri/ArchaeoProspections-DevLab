from __future__ import annotations
from dataclasses import dataclass
from itertools import groupby
import math
import numpy as np
from .project import POINT_DTYPE, check_cancel, correction
from .attributes import point_correction,processing_mask,beam_weights,values as sonar_values


@dataclass
class RasterFrame:
    layers: dict
    extent: tuple  # xmin, ymin, xmax, ymax; arrays start at south and increase north
    resolution: float


class ResolutionLimit(ValueError):
    """The requested original-resolution area exceeds a declared memory limit."""


def iter_region(project,bbox=None,ids=None,cancel=None,include_rejected=False,solution=None,gridding=None):
    bbox=bbox or project.bounds(ids)
    if bbox is None:return
    for row in project.tile_rows(bbox,ids):
        with project.raw_path(row['sid'],row['tx'],row['ty']).open('rb') as stream:
            while True:
                check_cancel(cancel)
                p=np.fromfile(stream,dtype=POINT_DTYPE,count=project.config.chunk_points)
                if not len(p):break
                mask=((p['x']>=bbox[0])&(p['x']<=bbox[2])&(p['y']>=bbox[1])&(p['y']<=bbox[3]))
                if not include_rejected:mask &= ~p['rejected']
                if not include_rejected:mask &= processing_mask(project,solution,row['sid'],p,gridding)
                if np.any(mask):yield row['sid'],p[mask]


def query_points_full(project,bbox=None,ids=None,solution=None,cancel=None,max_points=None):
    """Two bounded passes; return EVERY accepted observation, never a stride/sample."""
    limit=max_points if max_points is not None else max(1000,project.config.memory_budget_mb*1024**2//384)
    total=0
    for _,p in iter_region(project,bbox,ids,cancel,solution=solution):
        total+=len(p)
        if total>limit:
            raise ResolutionLimit(f'Full resolution requires more than {limit:,} observations in this area. Zoom to a smaller area in the 2D map and select Load visible area. No observations have been silently sampled.')
    out=np.empty((total,10),dtype=np.float64);offset=0
    for sid,p in iter_region(project,bbox,ids,cancel,solution=solution):
        target=out[offset:offset+len(p)];dz=point_correction(project,solution,sid,p)
        angle=sonar_values(project,solution['attributes'][str(sid)],p)['angle'] if (solution or {}).get('attributes') else p['angle']
        for col,values in enumerate((p['x'],p['y'],p['z']+dz,sid,p['intensity'],dz,p['index'],p['time'],angle,p['rejected'])):target[:,col]=values
        offset+=len(p)
    return out


def raw_raster_view(project,bbox=None,ids=None,solution=None,resolution=.25,max_pixels=None,cancel=None,gridding=None):
    """Grid all original accepted observations at the EXACT requested cell size."""
    automatic=bbox is None;bbox=bbox or project.bounds(ids)
    if bbox is None:raise ValueError('No visible observations.')
    if not math.isfinite(resolution) or resolution<=0:raise ValueError('Pixel size must be positive and finite.')
    grid_x=math.floor(bbox[0]/resolution+1e-7);grid_y=math.floor(bbox[1]/resolution+1e-7)
    xmin=grid_x*resolution;ymin=grid_y*resolution
    nx=max(1,math.floor((bbox[2]-xmin)/resolution+1e-7)+1 if automatic else math.ceil((bbox[2]-xmin)/resolution-1e-7))
    ny=max(1,math.floor((bbox[3]-ymin)/resolution+1e-7)+1 if automatic else math.ceil((bbox[3]-ymin)/resolution-1e-7));size=nx*ny
    limit=max_pixels or project.config.memory_budget_mb*1024**2//256
    if size>limit:
        raise ResolutionLimit(f'The requested {resolution:g} m grid has {size:,} pixels; the current limit is {limit:,}. Select a smaller area or a larger pixel size. The requested resolution was not changed.')
    counts=np.zeros(size);weight_sum=np.zeros(size);zsum=np.zeros(size);z2sum=np.zeros(size);shift_sum=np.zeros(size);isum=np.zeros(size)
    swath_count=np.zeros(size);swath_z=np.zeros(size);swath_z2=np.zeros(size);dominant=np.full(size,np.nan);largest=np.zeros(size)
    z0=None
    area=(xmin,ymin,xmin+nx*resolution,ymin+ny*resolution)
    present={r['sid'] for r in project.tile_rows(area,ids)}
    selected_swaths=[s for s in project.swaths() if ids is None or s['id'] in ids]
    swaths=[s for s in selected_swaths if s['id'] in present]
    shallow=np.full(size,-np.inf);deep=np.full(size,np.inf)
    pair=[]
    for source in swaths:
        local_n=np.zeros(size);local_w=np.zeros(size);local_z=np.zeros(size)
        for sid,p in iter_region(project,(xmin,ymin,xmin+nx*resolution,ymin+ny*resolution),[source['id']],cancel,solution=solution,gridding=gridding):
            # Anchor bin indices globally. Subtracting two large coordinates before
            # division can assign boundary points differently in neighbouring blocks.
            x=p['x'];y=p['y'];ix=np.floor(x/resolution+1e-7).astype(np.int64)-grid_x;iy=np.floor(y/resolution+1e-7).astype(np.int64)-grid_y
            good=(ix>=0)&(ix<nx)&(iy>=0)&(iy<ny);p=p[good];ix=ix[good];iy=iy[good]
            if not len(p):continue
            key=iy*nx+ix;shift=point_correction(project,solution,sid,p);z=p['z']+shift;weights=beam_weights(project,solution,sid,p,gridding)
            if z0 is None:z0=float(z[0])
            centered=z-z0;n=np.bincount(key,minlength=size)
            np.maximum.at(shallow,key,z);np.minimum.at(deep,key,z)
            local_n+=n;local_w+=np.bincount(key,weights=weights,minlength=size);local_z+=np.bincount(key,weights=centered*weights,minlength=size)
            z2sum+=np.bincount(key,weights=centered*centered*weights,minlength=size)
            shift_sum+=np.bincount(key,weights=shift*weights,minlength=size);isum+=np.bincount(key,weights=p['intensity']*weights,minlength=size)
        good=local_w>0;mean=np.zeros(size);mean[good]=local_z[good]/local_w[good]
        counts+=local_n;weight_sum+=local_w;zsum+=local_z;swath_count[good]+=1;swath_z[good]+=mean[good];swath_z2[good]+=mean[good]**2
        stronger=local_w>largest;dominant[stronger]=source['id'];largest[stronger]=local_w[stronger]
        if len(selected_swaths)==2:pair.append(np.where(good,mean,np.nan))
    valid=weight_sum>0;z=np.full(size,np.nan);rough=z.copy();shift=z.copy();intensity=z.copy();spread=z.copy()
    z[valid]=zsum[valid]/weight_sum[valid]+(z0 or 0)
    rough[valid]=np.sqrt(np.maximum(0,z2sum[valid]/weight_sum[valid]-(zsum[valid]/weight_sum[valid])**2))
    shift[valid]=shift_sum[valid]/weight_sum[valid];intensity[valid]=isum[valid]/weight_sum[valid]
    overlap=swath_count>1;spread[overlap]=np.sqrt(np.maximum(0,swath_z2[overlap]/swath_count[overlap]-(swath_z[overlap]/swath_count[overlap])**2))
    shape=lambda a:np.asarray(a,dtype='f4').reshape(ny,nx)
    layers={'Bathymetry':shape(z),'Local roughness':shape(rough),'Height correction':shape(shift),'Intensity':shape(intensity),
            'Shoalest return':shape(np.where(valid,shallow,np.nan)),
            'Within-cell relief':shape(np.where(valid,shallow-deep,np.nan)),
            'Sounding density':shape(np.where(valid,counts/resolution**2,np.nan)),
            'Swath count':shape(np.where(valid,swath_count,np.nan)),'Dominant swath':shape(dominant),'Overlap spread':shape(spread)}
    layers['Hillshade'],layers['Slope']=hillshade(layers['Bathymetry'],resolution)
    if len(pair)==2:layers['Pair difference']=shape(pair[0]-pair[1])
    return RasterFrame(layers,(xmin,ymin,xmin+nx*resolution,ymin+ny*resolution),resolution)


def hillshade(z,resolution,azimuth=315,altitude=40):
    good = np.isfinite(z)
    # No interpolation across data gaps. Unsupported derivatives remain flat.
    dx,dy = np.zeros_like(z),np.zeros_like(z)
    if z.shape[1]>2:
        valid = good[:,2:] & good[:,:-2] & good[:,1:-1]
        dx[:,1:-1] = np.where(valid,(z[:,2:]-z[:,:-2])/(2*resolution),0)
    if z.shape[0]>2:
        valid = good[2:,:] & good[:-2,:] & good[1:-1,:]
        dy[1:-1,:] = np.where(valid,(z[2:,:]-z[:-2,:])/(2*resolution),0)
    az,alt = np.radians(azimuth),np.radians(altitude)
    shade = (-dx*np.sin(az)*np.cos(alt)-dy*np.cos(az)*np.cos(alt)+np.sin(alt))/np.sqrt(1+dx*dx+dy*dy)
    shade[~good] = np.nan
    slope = np.degrees(np.arctan(np.hypot(dx,dy)))
    slope[~good] = np.nan
    return np.clip(shade,0,1),slope


def raster_view(project,bbox=None,ids=None,solution=None,max_side=1100,
                max_pixels=1_300_000,progress=None,cancel=None,gridding=None):
    bbox = bbox or project.bounds(ids)
    if bbox is None:
        raise ValueError('No visible soundings.')
    res = project.config.qc_cell
    max_pixels=min(max_pixels,project.config.memory_budget_mb*1024**2//256)
    while True:
        xmin,ymin = math.floor(bbox[0]/res)*res,math.floor(bbox[1]/res)*res
        nx = max(1,math.ceil((bbox[2]-xmin)/res))
        ny = max(1,math.ceil((bbox[3]-ymin)/res))
        if nx<=max_side and ny<=max_side and nx*ny<=max_pixels:
            break
        res *= 2
    if (solution or {}).get('model')=='quadratic' or gridding:
        return raw_raster_view(project,bbox,ids,solution,res,max_pixels,cancel,gridding)
    level = min(round(math.log2(res/project.config.qc_cell)),
                round(math.log2(project.config.tile_size/project.config.qc_cell)))
    length = nx*ny
    sums = np.zeros((6,length),dtype=np.float64)  # z,z2,coverage,n,correction,roughness
    dominant = np.zeros(length,dtype=np.float32)
    largest = np.zeros(length,dtype=np.float64)
    rows = sorted(project.tile_rows((xmin,ymin,xmin+nx*res,ymin+ny*res),ids),key=lambda r:r['sid'])
    by_swath = [(sid,list(v)) for sid,v in groupby(rows,key=lambda r:r['sid'])]
    pair_z = []
    for index,(sid,tiles) in enumerate(by_swath):
        # Aggregate each swath once per output pixel, including resolutions above tile size.
        local = np.zeros((4,length),dtype=np.float64)
        for row in tiles:
            check_cancel(cancel)
            a = project.cells(row,level)
            x,y = project.cell_xy(row,a,level)
            ix,iy = np.floor((x-xmin)/res).astype(int),np.floor((y-ymin)/res).astype(int)
            good = (ix>=0)&(ix<nx)&(iy>=0)&(iy<ny)
            ix,iy,x,y,a = ix[good],iy[good],x[good],y[good],a[good]
            key = iy*nx+ix
            shift = correction(solution,sid,x,y)
            for target,values in zip(local,(a['n']*(a['z']+shift),a['n'],a['n']*shift,a['n']*a['rms'])):
                np.add.at(target,key,values)
        valid = local[1]>0
        z = np.zeros(length)
        z[valid] = local[0,valid]/local[1,valid]
        sums[0,valid] += z[valid]
        sums[1,valid] += z[valid]**2
        sums[2,valid] += 1
        sums[3] += local[1]
        sums[4,valid] += local[2,valid]/local[1,valid]
        sums[5,valid] += local[3,valid]/local[1,valid]
        better = local[1]>largest
        dominant[better],largest[better] = sid,local[1,better]
        if len(by_swath)==2:
            z[~valid] = np.nan
            pair_z.append(z)
        if progress:
            progress((index+1)/max(len(by_swath),1),f'Render LOD: swath {index+1}/{len(by_swath)}; {res:g} m cells')
    valid = sums[2]>0
    z,spread,shift,rough = [np.full(length,np.nan) for _ in range(4)]
    z[valid] = sums[0,valid]/sums[2,valid]
    overlap = sums[2]>1
    spread[overlap] = np.sqrt(np.maximum(0,sums[1,overlap]/sums[2,overlap]-z[overlap]**2))
    shift[valid],rough[valid] = sums[4,valid]/sums[2,valid],sums[5,valid]/sums[2,valid]
    density,coverage = sums[3]/res**2,sums[2]
    density[~valid],coverage[~valid],dominant[~valid] = np.nan,np.nan,np.nan
    def shaped(a):
        return a.reshape(ny,nx).astype(np.float32)
    shade,slope = hillshade(shaped(z),res)
    layers = {'Bathymetry':shaped(z),'Hillshade':shade,'Slope':slope,
              'Sounding density':shaped(density),'Swath count':shaped(coverage),
              'Overlap spread':shaped(spread),'Dominant swath':shaped(dominant),
              'Height correction':shaped(shift),'Local roughness':shaped(rough)}
    if len(pair_z)==2:
        layers['Pair difference'] = shaped(pair_z[0]-pair_z[1])
    return RasterFrame(layers,(xmin,ymin,xmin+nx*res,ymin+ny*res),res)


def query_points(project,bbox=None,ids=None,solution=None,budget=250_000,cancel=None,include_rejected=False):
    """Deterministic proportional raw sampling. Memory maps are sliced BEFORE copying."""
    if budget<1:
        return np.empty((0,10))
    bbox = bbox or project.bounds(ids)
    if bbox is None:
        return np.empty((0,10))
    rows = project.tile_rows(bbox,ids)
    total = sum(r['n'] for r in rows)
    chunks = []
    used = 0
    for row in rows:
        check_cancel(cancel)
        allocation = min(budget-used,max(1,int(budget*row['n']/max(total,1))))
        if allocation<=0:
            break
        data = np.memmap(project.raw_path(row['sid'],row['tx'],row['ty']),dtype=POINT_DTYPE,mode='r')
        step = max(1,math.ceil(len(data)/allocation))
        p = np.array(data[::step][:allocation])
        del data
        valid = ((p['x']>=bbox[0])&(p['x']<=bbox[2])&(p['y']>=bbox[1])&(p['y']<=bbox[3]))
        if not include_rejected:
            valid &= ~p['rejected']
            valid &= processing_mask(project,solution,row['sid'],p)
        p = p[valid]
        x,y = p['x'],p['y']
        dz = point_correction(project,solution,row['sid'],p)
        angle=sonar_values(project,solution['attributes'][str(row['sid'])],p)['angle'] if (solution or {}).get('attributes') else p['angle']
        chunks.append(np.column_stack((x,y,p['z']+dz,np.full(len(p),row['sid']),p['intensity'],dz,
                                       p['index'],p['time'],angle,p['rejected'])))
        used += len(p)
    return np.concatenate(chunks) if chunks else np.empty((0,10))


def profile(project,start,end,width=1.0,ids=None,solution=None,budget=100_000,cancel=None,with_observations=False):
    start,end = np.asarray(start,float),np.asarray(end,float)
    vector = end-start
    length = float(np.linalg.norm(vector))
    if length<=0 or width<=0:
        raise ValueError('Profile length and width must be positive.')
    direction = vector/length
    bbox = (min(start[0],end[0])-width/2,min(start[1],end[1])-width/2,
            max(start[0],end[0])+width/2,max(start[1],end[1])+width/2)
    points = query_points(project,bbox,ids,solution,budget,cancel)
    relative = points[:,:2]-start
    along = relative@direction
    across = abs(relative[:,0]*direction[1]-relative[:,1]*direction[0])
    valid = (along>=0)&(along<=length)&(across<=width/2)
    result = np.column_stack((along[valid],points[valid,2:4]))
    if with_observations:
        result=np.column_stack((result,points[valid,6],points[valid,0],points[valid,1]))
    return result[np.argsort(result[:,0])]


SECTION_DTYPE=np.dtype([('distance','<f8'),('before','<f8'),('after','<f8'),
                       ('sid','<i8'),('index','<u8'),('x','<f8'),('y','<f8'),('retained','?')])


@dataclass
class SectionFrame:
    observations: np.ndarray
    start: tuple
    end: tuple
    width: float
    length: float
    solution_id: str
    model: str | None


def profile_comparison(project,start,end,width=1.0,ids=None,solution=None,cancel=None,max_points=None,progress=None):
    """Paired BEFORE/AFTER values from exactly the same original corridor records.

    Every accepted original observation is retained on the before side. The
    after side also applies the displayed solution's reversible beam cutoff.
    No surface sampling, gridding, averaging or silent decimation is used.
    """
    start,end=np.asarray(start,dtype=float),np.asarray(end,dtype=float)
    if start.shape!=(2,) or end.shape!=(2,) or not np.isfinite(np.r_[start,end,width]).all() or width<=0:
        raise ValueError('Section endpoints must be finite XY pairs and corridor width must be positive.')
    vector=end-start;length=float(np.linalg.norm(vector))
    if length<=1e-9:raise ValueError('Choose two different section endpoints.')
    direction=vector/length;half=width/2
    bbox=(min(start[0],end[0])-half,min(start[1],end[1])-half,
          max(start[0],end[0])+half,max(start[1],end[1])+half)
    limit=max_points if max_points is not None else min(500000,project.config.memory_budget_mb*1024**2//1024)
    def chunks():
        for sid,p in iter_region(project,bbox,ids,cancel):
            relative=np.column_stack((p['x']-start[0],p['y']-start[1]));along=relative@direction
            across=abs(relative[:,0]*direction[1]-relative[:,1]*direction[0])
            keep=(along>=-1e-8)&(along<=length+1e-8)&(across<=half+1e-8)
            if np.any(keep):yield sid,p[keep],np.clip(along[keep],0,length)
    count=0
    for _,p,_ in chunks():
        count+=len(p)
        if count>limit:
            raise ResolutionLimit(f'The section contains more than {limit:,} original soundings. Shorten the section, reduce corridor width or select fewer swaths. No soundings were silently sampled.')
    result=np.empty(count,dtype=SECTION_DTYPE);offset=0
    for sid,p,along in chunks():
        check_cancel(cancel);n=len(p);out=result[offset:offset+n]
        retained=processing_mask(project,solution,sid,p);delta=point_correction(project,solution,sid,p)
        out['distance']=along;out['before']=p['z'];out['after']=np.where(retained,p['z']+delta,np.nan)
        out['sid']=sid;out['index']=p['index'];out['x']=p['x'];out['y']=p['y'];out['retained']=retained
        offset+=n
        if progress:progress(offset/max(count,1),f'Section A–B: {offset:,}/{count:,} original soundings')
    order=np.argsort(result['distance'],kind='stable');result=result[order]
    return SectionFrame(result,tuple(start),tuple(end),float(width),length,
                        (solution or {}).get('created','raw'),(solution or {}).get('model'))
