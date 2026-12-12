"""Reproducible synthetic scaling benchmark; never labels generated data as a real survey."""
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
import laspy
import psutil
from pyproj import CRS
from lacus.project import Project,Config,atomic_json
from lacus.readers import ImportOptions
from lacus.ingest import import_file
from lacus.adjustment import AdjustOptions,solve_adjustment
from lacus.views import query_points,raster_view
from lacus.exporters import export_geotiff


def main():
    parser=argparse.ArgumentParser();parser.add_argument('folder');parser.add_argument('--swaths',type=int,default=6);parser.add_argument('--points-per-swath',type=int,default=100000);parser.add_argument('--memory-budget-mb',type=int,default=512);parser.add_argument('--report',required=True);args=parser.parse_args()
    if args.swaths<2 or args.points_per_swath<3000:parser.error('Use at least two swaths and 3,000 points per swath.')
    root=Path(args.folder);project=Project.create(root,Config(name=f'SYNTHETIC scaling: {args.swaths} swaths',vertical_datum='Synthetic local elevation only',tile_size=64,qc_cell=2,chunk_points=50000,memory_budget_mb=args.memory_budget_mb))
    sources=root/'generated_sources';sources.mkdir();rng=np.random.default_rng(90210)
    process=psutil.Process();peak=[process.memory_info().rss];stop=threading.Event()
    def monitor():
        while not stop.wait(.02):peak[0]=max(peak[0],process.memory_info().rss)
    monitor_thread=threading.Thread(target=monitor,daemon=True);monitor_thread.start()
    timings={};truth={}
    def measured(name,fn):
        start=time.perf_counter();result=fn();timings[name]=time.perf_counter()-start;return result
    try:
        started=time.perf_counter();generate_seconds=0.;import_seconds=0.
        for i in range(args.swaths):
            start=time.perf_counter();bias=0. if i==0 else float(np.sin(i*.31)*.25)
            path=sources/f'SYNTHETIC_{i+1:04}.las';header=laspy.LasHeader(point_format=3,version='1.2');header.scales=np.array([.001]*3);header.offsets=np.array([400000,5300000,0]);header.add_crs(CRS(32633))
            with laspy.open(path,'w',header=header) as writer:
                for first in range(0,args.points_per_swath,50000):
                    idx=np.arange(first,min(args.points_per_swath,first+50000));x=idx%240*.5;y=(idx//240+.25)*24/np.ceil(args.points_per_swath/240)+i*12
                    p=laspy.ScaleAwarePointRecord.zeros(len(idx),header=header);p.x=x+400000;p.y=y+5300000;p.z=-50+.0003*x+.005*y+bias+rng.normal(0,.008,len(idx));p.point_source_id=np.full(len(idx),i+1,dtype='u2');p.gps_time=479500000+idx*.001;writer.write_points(p)
            generate_seconds+=time.perf_counter()-start
            start=time.perf_counter();sid=import_file(project,path,ImportOptions(identity_confirmed=True))[0];import_seconds+=time.perf_counter()-start;truth[str(sid)]=-bias
            if i%10==0 or i==args.swaths-1:print(f'SYNTHETIC index: {i+1}/{args.swaths} swaths',flush=True)
        timings.update(generate_seconds=generate_seconds,import_and_index_seconds=import_seconds)
        solution=measured('global_adjustment_seconds',lambda:solve_adjustment(project,AdjustOptions(holdout_block=8)))
        frame=measured('display_frame_seconds',lambda:raster_view(project,solution=solution,max_pixels=800000))
        sample=measured('display_sample_seconds',lambda:query_points(project,solution=solution,budget=100000))
        export=measured('full_resolution_geotiff_seconds',lambda:export_geotiff(project,root/'benchmark_mean.tif',1,solution=solution))
        duration=time.perf_counter()-started
        raw_bytes=sum(p.stat().st_size for p in (root/'raw').rglob('*.bin'));total_bytes=sum(p.stat().st_size for p in root.rglob('*') if p.is_file())
        bounds=project.bounds()
        report=dict(label='SYNTHETIC BENCHMARK — not Mondsee or any measured lake survey',swaths=args.swaths,observations=args.swaths*args.points_per_swath,
                    extent_metres=list(bounds),extent_area_m2=(bounds[2]-bounds[0])*(bounds[3]-bounds[1]),
                    platform=platform.platform(),python=platform.python_version(),logical_cpus=os.cpu_count(),physical_memory_bytes=psutil.virtual_memory().total,
                    configured_working_budget_mb=args.memory_budget_mb,measured_process_peak_rss_bytes=peak[0],raw_cache_bytes=raw_bytes,total_project_bytes=total_bytes,
                    timings=timings,total_seconds=duration,display_points=len(sample),display_resolution=frame.resolution,
                    holdout=solution['holdout'],safe_to_apply=solution['safe_to_apply'],meets_tolerance=solution['meets_tolerance'],
                    max_known_bias_error_metres=max(abs(solution['corrections'][sid]['bias']-value) for sid,value in truth.items()),
                    connected_components=solution['components'],reference_swaths=solution['anchors'],warnings=solution['warnings'],
                    max_known_relative_bias_error_metres=max(abs(solution['corrections'][str(sid)]['bias']-(truth[str(sid)]-truth[str(next(a for a in solution['anchors'] if a in component))])) for component in solution['components'] for sid in component),
                    opals='not installed; comparative benchmark not run',windows='not run',gpu='not exercised')
        atomic_json(Path(args.report),report);print(json.dumps(report,indent=2))
    finally:stop.set();monitor_thread.join(timeout=1)

if __name__=='__main__':main()
