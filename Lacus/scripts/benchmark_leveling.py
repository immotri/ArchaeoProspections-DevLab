"""Reproduce the 0.3 SYNTHETIC acceptance/geometry benchmark (not lake scale)."""
from pathlib import Path
import argparse
import json
import platform
import sys
import threading
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import numpy as np
import psutil
from lacus.leveling_demo import create_leveling_demo,bottom
from lacus.leveling import solve_leveling,LevelOptions
from lacus.geometry_check import scan_geometry,export_footprints
from lacus.views import query_points_full,raw_raster_view
from lacus.readers import ImportOptions
from lacus.project import atomic_json


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('workspace',type=Path);parser.add_argument('--output',required=True,type=Path);parser.add_argument('--spacing',type=float,default=.25);args=parser.parse_args()
    args.workspace.mkdir(parents=True,exist_ok=True);process=psutil.Process();peak=[process.memory_info().rss];stop=threading.Event()
    def monitor():
        while not stop.wait(.01):peak[0]=max(peak[0],process.memory_info().rss)
    sampler=threading.Thread(target=monitor,daemon=True);sampler.start()
    try:
        started=time.perf_counter();project=create_leveling_demo(args.workspace/'synthetic',spacing=args.spacing);import_seconds=time.perf_counter()-started
        started=time.perf_counter();solution=solve_leveling(project,LevelOptions(holdout_block=8,max_observations=100000));solve_seconds=time.perf_counter()-started
        started=time.perf_counter();grid=raw_raster_view(project,solution=solution,resolution=args.spacing);grid_seconds=time.perf_counter()-started
        items=[(s['source'],ImportOptions(identity_confirmed=True)) for s in project.swaths()]
        scan=scan_geometry(items,project.config.crs,args.workspace/'geometry',2.)
        warm=scan_geometry(items,project.config.crs,args.workspace/'geometry',2.)
        started=time.perf_counter();outputs=export_footprints(scan,args.workspace/'shapefiles');shape_seconds=time.perf_counter()-started
        fixed=query_points_full(project,ids=[3],solution=solution);x=fixed[:,0]-400000;y=fixed[:,1]-5300000
        base=-15+.018*x-.009*y+.03*np.sin(x/6)*np.cos(y/9)
        pile=(abs(x-12.5)<.35)&(abs(y-18.5)<.35);wreck=(abs(x-28)<2)&(abs(y-31)<.7)
        count=sum(s['n'] for s in project.swaths());total_bytes=sum(p.stat().st_size for p in args.workspace.rglob('*') if p.is_file())
        result=dict(version='0.3.0',synthetic=True,platform=platform.platform(),python=platform.python_version(),cpu_count=psutil.cpu_count(),
            observations=count,swaths=3,spacing_m=args.spacing,import_index_seconds=import_seconds,quadratic_solve_seconds=solve_seconds,
            weighted_grid_seconds=grid_seconds,geometry_cold_seconds=scan['seconds'],geometry_warm_seconds=warm['seconds'],
            geometry_soundings_per_second=count/max(scan['seconds'],1e-9),shapefile_export_seconds=shape_seconds,shapefile_paths=outputs,
            holdout=solution['holdout'],parameters=solution['corrections'],safe_to_apply=solution['safe_to_apply'],
            pile_relief_m=float(np.median(fixed[pile,2]-base[pile])),wreck_relief_m=float(np.median(fixed[wreck,2]-base[wreck])),
            truth_pile_relief_m=.7,truth_wreck_relief_m=.4,corrected_target_p99_error_m=float(np.quantile(abs(fixed[:,2]-bottom(x,y)),.99)),
            peak_process_rss_bytes=peak[0],total_working_disk_bytes=total_bytes,
            boundary='Small synthetic fixture only. No real Mondsee/SeaBat data, 330-swath quadratic network, native Windows or GPU benchmark was run.')
        atomic_json(args.output,result);print(json.dumps(result,indent=2))
    finally:stop.set();sampler.join()


if __name__=='__main__':main()
