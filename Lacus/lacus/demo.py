from pathlib import Path
import json
import struct
import numpy as np
import laspy
from pyproj import CRS
from .project import Project,Config,atomic_json
from .readers import ImportOptions,fau_dtype
from .ingest import import_file


def bottom(x,y):
    z=-26+.018*x+.007*y+.12*np.sin(x/22)*np.cos(y/18)
    for px,py in [(64,37),(67,40),(70,43),(73,46),(76,49),(145,75)]:
        z+=.75*np.exp(-((x-px)**2+(y-py)**2)/(.6**2))
    z+=1.25*np.exp(-((x-124)/8)**8-((y-53)/2.2)**4)
    z+=.30*np.exp(-((y-(80+.035*x))/.5)**2)
    return z


def write_fau(path,x,y,z,rejected=None,endian='<'):
    header=bytearray(768)
    header[:8]=b'fau__uaf' if endian=='<' else b'_uaffau_'
    label=b'#utm33nNwgs84';header[8:8+len(label)]=label
    producer=b'Lacus SYNTHETIC fixture';header[28:28+len(producer)]=producer
    struct.pack_into(endian+'i',header,64,768)
    records=np.zeros(len(x),dtype=fau_dtype(endian))
    records['e']=np.rint(x*100).astype('i4');records['n']=np.rint(y*100).astype('i4')
    records['depth']=np.rint(-z*100).astype('i4')
    records['sec']=1795650000+np.arange(len(x))//100
    records['centisec']=np.arange(len(x))%100;records['quality']=15
    if rejected is not None:records['quality'][rejected]|=128
    records['amplitude']=35
    with Path(path).open('wb') as f:f.write(header);records.tofile(f)


def create_demo(root,spacing=.4,progress=None,cancel=None):
    root=Path(root);project=Project.create(root,Config(name='Synthetic lake • piles & wreck',
                          vertical_datum='Synthetic local elevation; no real-world survey datum',tile_size=64,qc_cell=1 if spacing<=.4 else 2))
    sources=root/'demo_sources';sources.mkdir()
    rng=np.random.default_rng(8941);truth={}
    offsets=[0,.18,-.12,.27,-.08,.10]
    for i,bias in enumerate(offsets):
        xx,yy=np.meshgrid(np.arange(.2,200,spacing),np.arange(i*16+.2,i*16+36,spacing))
        x,y=xx.ravel(),yy.ravel();z=bottom(x,y)+bias+rng.normal(0,.008,len(x))
        header=laspy.LasHeader(point_format=3,version='1.2');header.scales=np.array([.001]*3)
        header.offsets=np.array([400000,5300000,0]);header.add_crs(CRS(32633))
        header.add_extra_dim(laspy.ExtraBytesParams(name='survey_quality',type='u1'))
        p=laspy.LasData(header);p.x=x+400000;p.y=y+5300000;p.z=z
        p.intensity=np.rint(220+35*np.sin(x/9)).astype('u2');p.point_source_id=np.full(len(x),i+1,dtype='u2')
        p.return_number=np.ones(len(x),dtype='u1');p.number_of_returns=np.ones(len(x),dtype='u1');p.gps_time=479500000+np.arange(len(x))*.001
        p.header.global_encoding.gps_time_type=1;p['survey_quality']=np.full(len(x),15,dtype='u1')
        path=sources/f'SYNTHETIC_line_{i+1:02}.las';p.write(path)
        ids=import_file(project,path,ImportOptions(identity_confirmed=True),cancel=cancel)
        truth[str(ids[0])]=-bias
        if progress:progress((i+1)/7,f'Synthetic line {i+1}/6 indexed')
    atomic_json(root/'synthetic_truth.json',dict(note='Synthetic validation only; not Mondsee survey data',corrections=truth,spacing=spacing))
    x=np.arange(12,dtype=float)+400000;y=np.full(12,5300000.)
    write_fau(sources/'SYNTHETIC_format_example.fau',x,y,np.full(12,-25.))
    project.record('synthetic_demo',dict(seed=8941,spacing=spacing))
    if progress:progress(1,'Synthetic project ready')
    return project
