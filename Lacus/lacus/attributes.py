"""Explicit sonar attribute mappings, independent of the immutable schema-2 cache.

LAS scan_angle is deliberately NOT interpreted as a sonar beam angle. Mapping
it (or any extra dimension) is an explicit user decision with recorded units.
"""
from pathlib import Path
from functools import lru_cache
import hashlib
import json
import shutil
import numpy as np
import laspy
from .project import atomic_json,check_cancel
from .readers import fau_records

ATTR_DTYPE=np.dtype([('angle','<f8'),('across','<f8'),('along','<f8')])


def available_mappings(project):
    path=project.root/'sonar_attributes.json'
    return json.loads(path.read_text('utf-8')) if path.exists() else {}


def save_mappings(project,mappings):
    with project.lock():
        atomic_json(project.root/'sonar_attributes.json',mappings)
    project.record('sonar_attribute_mapping',mappings)


def prepare_attributes(project,mappings=None,progress=None,cancel=None):
    """One streaming pass per distinct LAS snapshot; disk-backed source-row lookup."""
    mappings=available_mappings(project) if mappings is None else mappings
    descriptors={};swaths=project.swaths();folder=project.root/'attributes';folder.mkdir(exist_ok=True)
    for number,s in enumerate(swaths):
        check_cancel(cancel);meta=json.loads(s['metadata']);mapping=mappings.get(str(s['id']),{})
        if meta['format']=='FAU':
            descriptors[str(s['id'])]=dict(kind='native_fau',angle=meta.get('variant')==1,
                across=False,along=True,along_kind='timestamp',ranges=None)
            continue
        mapping={key:mapping.get(key) for key in ('angle','across','along','angle_scale','across_scale','along_kind')}
        mapping['angle_scale']=float(mapping['angle_scale'] or 1.0)
        mapping['across_scale']=float(mapping['across_scale'] or 1.0)
        if not all(np.isfinite(mapping[k]) and mapping[k]!=0 for k in ('angle_scale','across_scale')):
            raise ValueError('Attribute unit multipliers must be finite and nonzero.')
        for name in ('angle','across','along'):
            if mapping[name] and mapping[name] not in meta['dimensions']:
                raise ValueError(f'{s["name"]}: LAS dimension {mapping[name]} does not exist.')
        key=hashlib.sha256(json.dumps([meta['sha256'],mapping],sort_keys=True).encode()).hexdigest()
        path=folder/(key+'.npy');info=folder/(key+'.json')
        if not path.exists() or not info.exists():
            count=meta['point_count'];needed=count*ATTR_DTYPE.itemsize
            if shutil.disk_usage(folder).free<needed+64*1024**2:raise ValueError('Insufficient disk space for the sonar-attribute index.')
            temp=folder/(key+'.partial.npy');ranges={name:[None,None] for name in ('angle','across','along')}
            out=None
            try:
                out=np.lib.format.open_memmap(temp,mode='w+',dtype=ATTR_DTYPE,shape=(count,))
                offset=0
                with laspy.open(project.root/meta['snapshot']) as source:
                    for records in source.chunk_iterator(project.config.chunk_points):
                        check_cancel(cancel);n=len(records)
                        for name in ranges:
                            dimension=mapping[name]
                            values=np.asarray(records[dimension],dtype=float) if dimension else np.full(n,np.nan)
                            if name!='along':values=values*mapping[name+'_scale']
                            out[name][offset:offset+n]=values
                            finite=values[np.isfinite(values)]
                            if len(finite):
                                lo,hi=ranges[name];ranges[name]=[float(min(finite.min(),lo if lo is not None else np.inf)),float(max(finite.max(),hi if hi is not None else -np.inf))]
                        offset+=n
                        if progress:progress((number+offset/max(count,1))/max(len(swaths),1),f'Index sonar attributes: {s["name"]} ({offset:,})')
                if offset!=count:raise ValueError('Sonar attribute count differs from the immutable source header.')
                out.flush();del out;out=None;temp.replace(path);atomic_json(info,dict(mapping=mapping,ranges=ranges,source_sha256=meta['sha256']))
            except BaseException:
                if out is not None:del out
                temp.unlink(missing_ok=True);raise
        details=json.loads(info.read_text('utf-8'))
        descriptors[str(s['id'])]=dict(kind='indexed_las',path=str(path.relative_to(project.root)),key=key,
            angle=bool(mapping['angle']),across=bool(mapping['across']),along=bool(mapping['along']),
            along_kind=mapping['along_kind'] or 'timestamp',ranges=details['ranges'],mapping=mapping)
    return descriptors


@lru_cache(maxsize=16)
def _array(path):
    return np.load(path,mmap_mode='r',allow_pickle=False)


def values(project,descriptor,points):
    if descriptor['kind']=='native_fau':
        return dict(angle=points['angle'].astype(float),across=np.full(len(points),np.nan),along=points['time'].astype(float))
    data=_array(str(project.root/descriptor['path']))[points['index']]
    return {name:data[name] for name in ('angle','across','along')}


def processing_mask(project,solution,sid,points,gridding=None):
    """Outer beams are reversibly excluded, never deleted from source/cache."""
    settings=gridding if gridding is not None else (solution or {}).get('gridding',{})
    cutoff=settings.get('beam_cutoff')
    if not cutoff:return np.ones(len(points),dtype=bool)
    descriptors=settings.get('attributes') or (solution or {}).get('attributes')
    if not descriptors:raise ValueError('Beam cutoff requires explicit sonar-angle attributes.')
    angle=values(project,descriptors[str(sid)],points)['angle']
    if np.any(~np.isfinite(angle)&~points['rejected']):raise ValueError('Beam cutoff requires known angles for every accepted observation.')
    return np.isfinite(angle)&(abs(angle)<=cutoff)


def beam_weights(project,solution,sid,points,gridding=None):
    settings=gridding if gridding is not None else (solution or {}).get('gridding',{})
    if not settings.get('weighted'):return np.ones(len(points))
    descriptors=settings.get('attributes') or (solution or {}).get('attributes')
    if not descriptors:raise ValueError('Beam-weighted gridding requires explicit sonar-angle attributes.')
    angle=values(project,descriptors[str(sid)],points)['angle']
    if np.any(~np.isfinite(angle)|(abs(angle)>=90)):
        raise ValueError('Beam weighting requires finite sonar angles strictly between -90 and +90 degrees.')
    return np.cos(np.radians(angle))**settings.get('angle_power',4.0)


def point_correction(project,solution,sid,points):
    from .project import correction
    if not solution or solution.get('model')!='quadratic':
        return correction(solution,sid,points['x'],points['y'])
    from .leveling import evaluate
    p=solution['corrections'].get(str(sid))
    if not p:return np.zeros(len(points))
    attrs=values(project,solution['attributes'][str(sid)],points)
    u=attrs['angle' if p['coordinate']=='angle' else 'across']
    eligible=~points['rejected']&processing_mask(project,solution,sid,points)
    valid=np.isfinite(u)
    if len(p['knots'])>1:valid &= np.isfinite(attrs['along'])
    if np.any(eligible&~valid):
        raise ValueError('An observation lacks attributes required by the accepted correction; export/display refused.')
    out=np.zeros(len(points));use=eligible&valid
    out[use]=evaluate(p,u[use],attrs['along'][use]);return out
