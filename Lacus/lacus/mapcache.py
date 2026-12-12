"""On-demand multiresolution map tiles from ALL source observations.

Each cached resolution is gridded directly, never upsampled from an overview.
Tiles have global pixel origins. Derived products use neighbourhood halos after
assembly. Cache identity includes sources, CRS, selected lines and correction
parameters; rejected previews cannot contaminate accepted-state maps.
"""
from dataclasses import asdict
from pathlib import Path
import hashlib
import json
import math
import os
import uuid
import zipfile
import shutil
import numpy as np
from .project import check_cancel,atomic_json,utc_now
from .views import RasterFrame,ResolutionLimit,raw_raster_view
from .analysis import derived_layers

BLOCK=256
BASE_LAYERS=('Bathymetry','Local roughness','Height correction','Intensity',
             'Sounding density','Swath count','Dominant swath','Overlap spread',
             'Shoalest return','Within-cell relief','Pair difference')


class CacheNotReady(RuntimeError):
    """An interactive cache-only request may not scan source data."""


def state_key(project,ids=None,solution=None,gridding=None):
    selected=[s for s in project.swaths() if ids is None or s['id'] in ids]
    payload=dict(engine=2,config={k:getattr(project.config,k) for k in ('crs','vertical_datum','tile_size')},
        sources=[{k:s[k] for k in ('id','n','xmin','ymin','xmax','ymax','options','metadata')} for s in selected],
        solution={k:v for k,v in (solution or {}).items() if k in ('created','model','corrections','attributes','gridding')},gridding=gridding)
    return hashlib.sha256(json.dumps(payload,sort_keys=True,allow_nan=False).encode()).hexdigest()[:32]


def automatic_resolution(bbox,max_side=1000,min_resolution=.25,max_pixels=800000):
    res=min_resolution
    while True:
        nx=math.ceil((bbox[2]-bbox[0])/res)+2;ny=math.ceil((bbox[3]-bbox[1])/res)+2
        if max(nx,ny)<=max_side and nx*ny<=max_pixels:return res
        res*=2


class MapCache:
    def __init__(self,project,ids=None,solution=None,gridding=None,cache_only=False,pixel_limit=None):
        self.project=project;self.ids=ids;self.solution=solution;self.gridding=gridding
        self.cache_only=cache_only;self.pixel_limit=pixel_limit
        self.key=state_key(project,ids,solution,gridding)
        self.folder=project.root/'cache'/'maps'/self.key
        self.hits=0;self.misses=0

    def path(self,res,tx,ty):return self.folder/f'{res:.12g}'/f'{tx}_{ty}.npz'

    def tile(self,res,tx,ty,cancel=None):
        check_cancel(cancel)
        check_cancel(cancel);path=self.path(res,tx,ty)
        if path.exists():
            try:
                with np.load(path,allow_pickle=False) as data:
                    result={k:data[k] for k in data.files}
                if set(result)!=set(BASE_LAYERS) or any(a.shape!=(BLOCK,BLOCK) or a.dtype!=np.float32 for a in result.values()):raise ValueError('Invalid cached tile')
                self.hits+=1;return result
            except (OSError,ValueError,EOFError,zipfile.BadZipFile):
                if self.cache_only:raise CacheNotReady('A map tile is incomplete or unavailable.')
                path.unlink(missing_ok=True)
        if self.cache_only:raise CacheNotReady('This map tile has not been prepared yet.')
        extent=(tx*BLOCK*res,ty*BLOCK*res,(tx+1)*BLOCK*res,(ty+1)*BLOCK*res)
        rows=self.project.tile_rows(extent,self.ids)
        if rows:
            frame=raw_raster_view(self.project,extent,self.ids,self.solution,res,cancel=cancel,gridding=self.gridding)
            result={k:frame.layers.get(k,np.full((BLOCK,BLOCK),np.nan,dtype='f4')) for k in BASE_LAYERS}
        else:result={k:np.full((BLOCK,BLOCK),np.nan,dtype='f4') for k in BASE_LAYERS}
        check_cancel(cancel);path.parent.mkdir(parents=True,exist_ok=True)
        if shutil.disk_usage(path.parent).free<64*1024**2:raise ValueError('Less than 64 MiB remains for map-cache writes. Free space or use another project drive; source observations are unchanged.')
        temp=path.with_name(path.name+'.'+uuid.uuid4().hex+'.partial')
        try:
            with temp.open('wb') as stream:
                np.savez_compressed(stream,**result);stream.flush();os.fsync(stream.fileno())
            check_cancel(cancel);os.replace(temp,path)
        finally:temp.unlink(missing_ok=True)
        self.misses+=1;return result

    def coordinates(self,res,bbox=None):
        # Visit occupied spatial tiles, rather than every pixel in a bounding
        # rectangle that may contain distant/disconnected survey components.
        size=self.project.config.tile_size;span=BLOCK*res;coords=set()
        for row in self.project.tile_rows(bbox,self.ids):
            left,bottom=row['tx']*size,row['ty']*size
            right,top=left+size,bottom+size
            if bbox:left,bottom,right,top=max(left,bbox[0]),max(bottom,bbox[1]),min(right,bbox[2]),min(top,bbox[3])
            if right<=left or top<=bottom:continue
            for tx in range(math.floor(left/span),math.ceil(right/span-1e-10)):
                for ty in range(math.floor(bottom/span),math.ceil(top/span-1e-10)):coords.add((tx,ty))
        return sorted(coords)

    def frame(self,bbox,res,derive=True,scale_metres=5.,progress=None,cancel=None):
        if not math.isfinite(res) or res<=0:raise ValueError('Map pixel size must be positive and finite.')
        if len(bbox)!=4 or not np.isfinite(bbox).all() or bbox[2]<=bbox[0] or bbox[3]<=bbox[1]:raise ValueError('Map bounds must be finite and ordered.')
        gx=math.floor(bbox[0]/res+1e-7);gy=math.floor(bbox[1]/res+1e-7)
        nx=max(1,math.ceil(bbox[2]/res-1e-7)-gx);ny=max(1,math.ceil(bbox[3]/res-1e-7)-gy)
        halo=math.ceil(4*scale_metres/res)+2 if derive else 0
        width,height=nx+2*halo,ny+2*halo
        limit=self.project.config.memory_budget_mb*1024**2//640
        if self.pixel_limit is not None:limit=min(limit,self.pixel_limit)
        if width*height>limit:
            raise ResolutionLimit(f'This {res:g} m map needs {width*height:,} pixels including its neighbourhood; the map limit is {limit:,}. Zoom closer, choose larger pixels, or increase the project memory budget. No source observations were sampled.')
        ox,oy=gx-halo,gy-halo
        layers={k:np.full((height,width),np.nan,dtype='f4') for k in BASE_LAYERS}
        coords=[(tx,ty) for tx in range(ox//BLOCK,(ox+width-1)//BLOCK+1) for ty in range(oy//BLOCK,(oy+height-1)//BLOCK+1)]
        for i,(tx,ty) in enumerate(coords):
            tile=self.tile(res,tx,ty,cancel)
            x0,y0=max(ox,tx*BLOCK),max(oy,ty*BLOCK);x1,y1=min(ox+width,(tx+1)*BLOCK),min(oy+height,(ty+1)*BLOCK)
            source=np.s_[y0-ty*BLOCK:y1-ty*BLOCK,x0-tx*BLOCK:x1-tx*BLOCK]
            dest=np.s_[y0-oy:y1-oy,x0-ox:x1-ox]
            for k in BASE_LAYERS:layers[k][dest]=tile[k][source]
            if progress:progress((i+1)/len(coords),f'Map tiles: {self.hits} reused / {self.misses} prepared · {res:g} m pixels')
        frame=RasterFrame(layers,(ox*res,oy*res,(ox+width)*res,(oy+height)*res),res)
        from .views import hillshade
        frame.layers['Hillshade'],frame.layers['Slope']=hillshade(layers['Bathymetry'],res)
        if derive:derived_layers(frame,scale_metres)
        if halo:frame.layers={k:a[halo:halo+ny,halo:halo+nx].copy() for k,a in frame.layers.items()}
        frame.extent=(gx*res,gy*res,(gx+nx)*res,(gy+ny)*res)
        frame.cache_info=dict(hits=self.hits,misses=self.misses,key=self.key,all_observations=True)
        return frame


def cached_raster_view(project,bbox=None,ids=None,solution=None,resolution=None,
                       gridding=None,derive=True,scale_metres=5.,progress=None,cancel=None):
    bbox=bbox or project.bounds(ids)
    if bbox is None:raise ValueError('No active source observations.')
    # Include the maximum coordinate in an automatic whole-survey view.
    if bbox==project.bounds(ids):bbox=(bbox[0],bbox[1],bbox[2]+1e-6,bbox[3]+1e-6)
    res=resolution or automatic_resolution(bbox,max_pixels=min(800000,project.config.memory_budget_mb*1024**2//768))
    return MapCache(project,ids,solution,gridding).frame(bbox,res,derive,scale_metres,progress,cancel)


def prepare_maps(project,resolution=.5,ids=None,solution=None,include_original=True,progress=None,cancel=None):
    if not math.isfinite(resolution) or resolution<=0:raise ValueError('Map resolution must be positive and finite.')
    caches=[MapCache(project,ids,solution)]
    if solution and include_original:caches.append(MapCache(project,ids))
    coords=caches[0].coordinates(resolution);total=len(coords)*len(caches)
    for n,cache in enumerate(caches):
        for i,(tx,ty) in enumerate(coords):
            cache.tile(resolution,tx,ty,cancel)
            if progress:progress((n*len(coords)+i+1)/max(total,1),f'Prepare reusable maps: {n*len(coords)+i+1}/{total} blocks at {resolution:g} m')
    result=dict(created=utc_now(),resolution=resolution,blocks=total,hits=sum(c.hits for c in caches),new_blocks=sum(c.misses for c in caches),state_keys=[c.key for c in caches],original_included=include_original)
    project.record('prepare_maps',result);return result


def raster_estimate(bounds,resolution,bands=1,bytes_per_sample=4):
    if not bounds or not math.isfinite(resolution) or resolution<=0:raise ValueError('Choose valid bounds and pixel size.')
    width=math.floor((bounds[2]-math.floor(bounds[0]/resolution)*resolution)/resolution)+1
    height=math.floor((bounds[3]-math.floor(bounds[1]/resolution)*resolution)/resolution)+1
    return dict(width=width,height=height,pixels=width*height,uncompressed_bytes=width*height*bands*bytes_per_sample)
