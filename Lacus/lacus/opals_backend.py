"""Optional OPALS process boundary: no vendor binaries or licence are bundled."""
from pathlib import Path
import json
import shutil
import subprocess
import time
from .project import atomic_json


def discover(root=None):
    modules=['Import','Export','Info','Overlap','ICP','Grid','Cell','Normals','PointStats','GridFeature','Openness','Shade','Segmentation','LSM','GeorefApprox','RobFilter','TerrainFilter','StripAdjust','DirectGeoref','Snellius']
    found={}
    for name in modules:
        executable='opals'+name
        candidates=[]
        if root:
            base=Path(root);candidates=[base/(executable+'.exe'),base/'bin'/(executable+'.exe'),base/executable,base/'bin'/executable]
        result=next((str(p) for p in candidates if p.is_file()),None) or shutil.which(executable)
        found[name]=result
    return dict(available=bool(found['Import']),modules=found,
                runtime='ICP/View/StripAdjust require matching MATLAB Runtime per OPALS documentation.',
                licence='Installed license and redistribution rights must be verified with TU Wien; no license bundled.')


def run_module(name,args,root=None,timeout=3600):
    executable=discover(root)['modules'].get(name)
    if not executable:raise RuntimeError(f'OPALS {name} is not installed or configured.')
    if not isinstance(args,list) or not all(isinstance(v,str) for v in args):raise ValueError('Supply a list of arguments.')
    start=time.perf_counter()
    result=subprocess.run([executable,*args],capture_output=True,text=True,timeout=timeout,shell=False)
    report=dict(module=name,arguments=args,seconds=time.perf_counter()-start,returncode=result.returncode,
                stdout=result.stdout,stderr=result.stderr)
    if result.returncode:raise RuntimeError(json.dumps(report,indent=2))
    return report


def benchmark_grid(las_path,output,root=None,cell_size=1.0):
    """Run Import + Cell end to end; report conversion separately. Licence/runtime verified externally."""
    output=Path(output);output.mkdir(parents=True,exist_ok=False)
    odm=output/'input.odm';raster=output/'cell_mean.tif'
    ingest=run_module('Import',['-inFile',str(Path(las_path).resolve()),'-outFile',str(odm)],root)
    grid=run_module('Cell',['-inFile',str(odm),'-outFile',str(raster),'-cellSize',str(cell_size),'-feature','mean','-attribute','z'],root)
    report=dict(status='executed',import_step=ingest,grid_step=grid,
                note='Compare identical accepted observations, grid alignment and masks; inspect vendor logs before scientific use.')
    atomic_json(output/'opals_benchmark.json',report);return report
