"""Clearly synthetic, reproducible quadratic/along-track acceptance fixture."""
from pathlib import Path
import numpy as np
import laspy
from pyproj import CRS
from .project import Project,Config,atomic_json
from .readers import ImportOptions
from .ingest import import_file
from .attributes import save_mappings


def bottom(x,y):
    """Sloping, gently undulating bottom with narrow piles and wreck-like edges."""
    surface=-15+.018*x-.009*y+.03*np.sin(x/6)*np.cos(y/9)
    pile=(abs(x-12.5)<.35-1e-6)&(abs(y-18.5)<.35-1e-6)
    wreck=(abs(x-28)<2-1e-6)&(abs(y-31)<.7-1e-6)
    return surface+pile*.7+wreck*.4


def create_leveling_demo(folder,spacing=.25,varying=False,outliers=True):
    project=Project.create(folder,Config(name='SYNTHETIC quadratic matching • piles & wreck',qc_cell=1.,chunk_points=50000))
    inputs=project.root/'demo_sources';inputs.mkdir();mappings={};truth={}
    x,y=np.meshgrid(np.arange(spacing/2,40,spacing),np.arange(spacing/2,48,spacing));x=x.ravel();y=y.ravel();z=bottom(x,y)
    rng=np.random.default_rng(473)
    for i,(a,b,c) in enumerate(((0.,0.,0.),(.00009,.0012,.11),(-.000055,-.0015,-.08)),1):
        angle=(x-20)*2.4+(y-24)*(.04 if i==3 else 0);ping=y*4
        factor=1+.35*(y-24)/24 if varying else np.ones(len(y));error=(a*angle**2+b*angle+c)*factor
        zz=z+error+rng.normal(0,.0015,len(z))
        if outliers and i==2:zz[::991]+=.8
        header=laspy.LasHeader(version='1.4',point_format=6);header.scales=np.array([.0001]*3);header.offsets=np.array([400000.,5300000.,-15.]);header.add_crs(CRS(32633))
        for name in ('beam_angle','across_track','ping_id'):header.add_extra_dim(laspy.ExtraBytesParams(name=name,type='f8'))
        las=laspy.LasData(header);las.x=400000+x;las.y=5300000+y;las.z=zz;las.gps_time=100000+ping*.1
        las.point_source_id=np.full(len(x),i,dtype='u2');las['beam_angle']=angle;las['across_track']=x-20;las['ping_id']=ping
        path=inputs/f'SYNTHETIC_smile_{i:02d}.las';las.write(path);sid=import_file(project,path,ImportOptions(identity_confirmed=True))[0]
        mappings[str(sid)]=dict(angle='beam_angle',across='across_track',along='ping_id',angle_scale=1.,across_scale=1.,along_kind='ping')
        truth[str(sid)]=dict(error_coefficients=[a,b,c],varying=varying)
    save_mappings(project,mappings);atomic_json(project.root/'quadratic_truth.json',dict(synthetic=True,spacing=spacing,swaths=truth,raw_points=3*len(x),targets='0.7 m pile; 0.4 m wreck-like rectangle; natural slope and undulations'))
    return project
