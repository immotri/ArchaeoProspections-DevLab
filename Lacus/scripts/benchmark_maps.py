"""Reproducible 330-line / ~14 km² extent map-cache benchmark.

Synthetic sparse sounding spacing is intentionally disclosed. This exercises
file count, geographic extent and genuine quadratic correction evaluation; it
does not stand in for a high-density Mondsee acceptance test or measure FPS.
"""
import argparse
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import json
import os
import platform
import threading
import time
import numpy as np
import psutil
from lacus.project import Project,Config,atomic_json
from lacus.demo import write_fau
from lacus.readers import ImportOptions,fau_dtype
from lacus.ingest import import_file
from lacus.preflight import inspect_batch,batch_diagnostics
from lacus.mapcache import cached_raster_view
from lacus.visual_export import export_visualisation


def main():
    parser=argparse.ArgumentParser();parser.add_argument('folder');parser.add_argument('--swaths',type=int,default=330);parser.add_argument('--pings',type=int,default=1000);parser.add_argument('--beams',type=int,default=18);parser.add_argument('--report',required=True);args=parser.parse_args()
    root=Path(args.folder);project=Project.create(root,Config(name='SYNTHETIC map scaling benchmark',vertical_datum='Synthetic local elevation only',tile_size=128,qc_cell=4,chunk_points=50000,memory_budget_mb=512));sources=root/'generated_sources';sources.mkdir()
    timings={};paths=[];corrections={};attrs={};process=psutil.Process();peak=[process.memory_info().rss];stop=threading.Event()
    def monitor():
        while not stop.wait(.02):peak[0]=max(peak[0],process.memory_info().rss)
    watcher=threading.Thread(target=monitor,daemon=True);watcher.start()
    def measured(label,fn):
        start=time.perf_counter();value=fn();timings[label]=time.perf_counter()-start;return value
    generation=indexing=0.
    try:
        across=np.linspace(-18,18,args.beams);angle=np.round(np.degrees(np.arctan(across/25)),2);y=np.linspace(0,3500,args.pings)
        for i in range(args.swaths):
            started=time.perf_counter();x,yy=np.meshgrid(400018+i*12+across,5300000+y);theta=np.tile(angle,args.pings)
            a=0. if i==0 else .00008*np.sin(i*.31);b=0. if i==0 else .001*np.cos(i*.27);c=0. if i==0 else .15*np.sin(i*.17)
            z=-50+.0005*(x.ravel()-400000)+.003*(yy.ravel()-5300000)+a*theta**2+b*theta+c
            path=sources/f'SYNTHETIC_{i+1:04}.fau';write_fau(path,x.ravel(),yy.ravel(),z)
            with path.open('r+b') as stream:
                stream.seek(768);records=np.fromfile(stream,dtype=fau_dtype());records['angle']=np.rint(theta*100).astype('i2');stream.seek(768);records.tofile(stream)
            generation+=time.perf_counter()-started;started=time.perf_counter();sid=import_file(project,path,ImportOptions(identity_confirmed=True))[0];indexing+=time.perf_counter()-started;paths.append(path)
            attrs[str(sid)]=dict(kind='native_fau');corrections[str(sid)]=dict(coordinate='angle',knots=[0.],coefficients=[[-a,-b,-c]],domain=[float(angle.min()),float(angle.max())])
            if i%25==0 or i==args.swaths-1:print(f'SYNTHETIC indexing {i+1}/{args.swaths}',flush=True)
        timings.update(generation_seconds=generation,ingestion_index_seconds=indexing)
        entries=measured('header_review_seconds',lambda:inspect_batch(paths,project.config.crs));checks=measured('position_diagnostics_seconds',lambda:batch_diagnostics(entries,project.config.crs))
        solution=dict(model='quadratic',created='SYNTHETIC known corrections, not estimated',attributes=attrs,corrections=corrections,gridding=dict(weighted=True,angle_power=4,beam_cutoff=65,attributes=attrs))
        frame=measured('corrected_overview_cold_seconds',lambda:cached_raster_view(project,solution=solution))
        from lacus.views import raw_raster_view
        direct=measured('direct_uncached_quadratic_map_seconds',lambda:raw_raster_view(project,frame.extent,solution=solution,resolution=frame.resolution))
        differences=np.abs(frame.layers['Bathymetry']-direct.layers['Bathymetry']);max_difference=float(np.nanmax(differences))
        assert max_difference<1e-5
        import lacus.mapcache as module
        original=module.raw_raster_view;calls=[0]
        def traced(*a,**k):calls[0]+=1;return original(*a,**k)
        module.raw_raster_view=traced
        try:warm=measured('corrected_overview_warm_seconds',lambda:cached_raster_view(Project(project.root),solution=solution))
        finally:module.raw_raster_view=original
        roi=(401000.,5301000.,401064.,5301064.)
        detail=measured('roi_0_5m_cold_seconds',lambda:cached_raster_view(project,roi,solution=solution,resolution=.5))
        measured('roi_0_5m_warm_seconds',lambda:cached_raster_view(project,roi,solution=solution,resolution=.5))
        measured('numeric_geotiff_with_coverage_and_overviews_seconds',lambda:export_visualisation(project,root/'benchmark_bathymetry.tif',resolution=8.,solution=solution,rendered=False))
        bounds=project.bounds();pixels=frame.layers['Bathymetry'];observations=args.swaths*args.pings*args.beams
        result=dict(label='SYNTHETIC benchmark; geometry/count scaling only, not real Mondsee performance',swaths=args.swaths,observations=observations,
            bounds=list(bounds),bounding_area_km2=(bounds[2]-bounds[0])*(bounds[3]-bounds[1])/1e6,
            sounding_spacing=dict(across_metres=float(across[1]-across[0]),along_metres=float(y[1]-y[0]),interpretation='Much sparser than a high-resolution MBES survey. Representative real-density benchmarking remains outstanding.'),
            correction='Known injected quadratic error removed from native FAU angles; no solver performance/accuracy claim in this benchmark',
            timings=timings,overview_resolution=frame.resolution,overview_shape=list(pixels.shape),overview_occupied_pixels=int(np.isfinite(pixels).sum()),
            max_cached_direct_elevation_difference_m=max_difference,warm_overview_raw_grid_calls=calls[0],warm_overview_cache=warm.cache_info,roi_shape=list(detail.layers['Bathymetry'].shape),
            measured_peak_rss_bytes=peak[0],configured_working_budget_mib=512,raw_point_bytes=sum(f.stat().st_size for f in (root/'raw').rglob('*.bin')),
            map_cache_bytes=sum(f.stat().st_size for f in (root/'cache'/'maps').rglob('*.npz')),
            platform=platform.platform(),python=platform.python_version(),logical_cpus=os.cpu_count(),host_memory_bytes=psutil.virtual_memory().total,
            blocked_source_previews=sum(bool(c['error']) for c in checks),native_windows='not run',gpu_or_fps='not exercised',opals='not installed; no comparative execution')
        atomic_json(Path(args.report),result);print(json.dumps(result,indent=2))
    finally:stop.set();watcher.join(timeout=1)


if __name__=='__main__':main()
