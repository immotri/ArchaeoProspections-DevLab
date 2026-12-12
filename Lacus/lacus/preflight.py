"""Header-first CRS review before copying/indexing a large survey.

LAS extents come from headers; FAU uses a bounded, distributed record sample.
These previews flag hypotheses and never establish the true CRS from overlap.
"""
from dataclasses import asdict
from pathlib import Path
from functools import lru_cache
import json
import math
import numpy as np
from pyproj import CRS,Transformer
from .project import check_cancel,utc_now
from .readers import ImportOptions,inspect_source,validate_reference,fau_dtype


def short_crs(value):
    if not value:return ''
    crs=CRS(value);auth=crs.to_authority()
    return ':'.join(auth) if auth else crs.to_string()


def inspect_geometry(path,options=None,sample_count=4096):
    options=options or ImportOptions(fau_variant=2 if Path(path).suffix.lower()=='.fu2' else 1)
    meta=inspect_source(path,options)
    if meta['format']=='LAS':meta['preview_method']='LAS header bounding box; soundings not scanned'
    else:
        if not meta['point_count']:raise ValueError('The FAU file contains no soundings.')
        records=np.memmap(path,dtype=fau_dtype(meta['endian']),offset=meta['offset'],mode='r')
        indices=np.linspace(0,len(records)-1,min(len(records),sample_count),dtype=np.int64);a=np.array(records[indices]);del records
        # FAU geometry is centimetre Easting/Northing, as in the validated reader.
        x=a['e'].astype(float)*.01;y=a['n'].astype(float)*.01
        meta['bounds']=[float(x.min()),float(y.min()),float(x.max()),float(y.max())]
        meta['preview_method']=f'Distributed sample of {len(a):,} FAU records; approximate extent, not a complete coverage scan'
    return meta


def inspect_batch(paths,target_crs,progress=None,cancel=None):
    entries=[]
    for i,path in enumerate(paths):
        check_cancel(cancel);options=ImportOptions(fau_variant=2 if Path(path).suffix.lower()=='.fu2' else 1)
        try:
            meta=inspect_geometry(path,options)
            if meta.get('crs'):options.declared_crs=short_crs(meta['crs'])
            error=None
        except Exception as exc:meta={};error=str(exc)
        entries.append(dict(path=str(Path(path).resolve()),metadata=meta,options=asdict(options),error=error,size_bytes=Path(path).stat().st_size if Path(path).exists() else 0))
        if progress:progress((i+1)/max(len(paths),1),f'Header review {i+1}/{len(paths)} · {Path(path).name}')
    return entries


@lru_cache(maxsize=32)
def _transform(source,target):
    return Transformer.from_crs(source,target,always_xy=True,allow_ballpark=False,only_best=True)


def coordinate_preview(meta,options,target_crs):
    return _preview(json.dumps(meta,sort_keys=True),json.dumps(asdict(options),sort_keys=True),target_crs)


@lru_cache(maxsize=4096)
def _preview(metadata,settings,target_crs):
    meta=json.loads(metadata);options=ImportOptions(**json.loads(settings));options.validate()
    source=validate_reference(meta,options,target_crs)
    if 'bounds' not in meta:raise ValueError('No usable preview extent; select the FAU layout/byte order and inspect again.')
    x0,y0,x1,y1=meta['bounds'];f=np.linspace(0,1,17)
    x=np.r_[x0+(x1-x0)*f,np.full(17,x1),x1-(x1-x0)*f,np.full(17,x0)]
    y=np.r_[np.full(17,y0),y0+(y1-y0)*f,np.full(17,y1),y1-(y1-y0)*f]
    if options.swap_xy:x,y=y,x
    operation='No horizontal transformation: source coordinates already use the project CRS.';accuracy=None
    if not CRS(source).equals(CRS(target_crs),ignore_axis_order=True):
        transform=_transform(source,target_crs)
        x,y=transform.transform(x,y,errcheck=True);operation=transform.description;accuracy=transform.accuracy
    x=np.asarray(x);y=np.asarray(y)
    if not np.isfinite(x).all() or not np.isfinite(y).all():raise ValueError('The proposed source CRS produces non-finite project coordinates.')
    lon,lat=_transform(target_crs,'EPSG:4326').transform(float(np.mean(x)),float(np.mean(y)),errcheck=True)
    warnings=[];area=CRS(source).area_of_use
    if area and (lat<area.south or lat>area.north or (area.west<=area.east and not area.west<=lon<=area.east)):
        warnings.append('Outside the proposed source CRS area of use; verify zone, units, axis order and datum.')
    if abs(lat)>90 or abs(lon)>180:raise ValueError('Implausible geographic position.')
    notes=['Stored CRS label will be ignored; original coordinates are interpreted using the stated source CRS, then transformed to the project CRS.'] if options.override_embedded_crs else []
    return dict(bounds=[float(x.min()),float(y.min()),float(x.max()),float(y.max())],outline=np.column_stack([x,y]).tolist(),
        lon=float(lon),lat=float(lat),source_crs=short_crs(source),target_crs=short_crs(target_crs),operation=operation,
        operation_accuracy_m=accuracy,warnings=warnings,notes=notes,preview_method=meta.get('preview_method','Approximate extent preview'))


def batch_diagnostics(entries,target_crs):
    result=[]
    for entry in entries:
        try:
            preview=coordinate_preview(entry['metadata'],ImportOptions(**entry['options']),target_crs)
            result.append(dict(preview=preview,error=None,warnings=list(preview['warnings'])))
        except Exception as exc:result.append(dict(preview=None,error=entry.get('error') or str(exc),warnings=[]))
    valid=[i for i,r in enumerate(result) if r['preview']]
    if len(valid)>=3:
        centres=np.array([[(result[i]['preview']['bounds'][0]+result[i]['preview']['bounds'][2])/2,(result[i]['preview']['bounds'][1]+result[i]['preview']['bounds'][3])/2] for i in valid])
        spans=np.array([math.hypot(result[i]['preview']['bounds'][2]-result[i]['preview']['bounds'][0],result[i]['preview']['bounds'][3]-result[i]['preview']['bounds'][1]) for i in valid])
        for j,i in enumerate(valid):
            distance=np.linalg.norm(centres-centres[j],axis=1);distance[j]=np.inf
            if distance.min()>max(2000.,float(np.median(spans))*8):result[i]['warnings'].append('Isolated from the other files: inspect its CRS or confirm that this is a separate survey area.')
            if spans[j]>max(10000.,float(np.median(spans))*10):result[i]['warnings'].append('Unusually large extent: inspect units/axis order or confirm a long cross-line.')
    return result


def apply_source_crs(entries,indices,crs,override=False,evidence=''):
    short_crs(crs)
    if override and not evidence.strip():raise ValueError('State the metadata/control evidence for ignoring stored CRS labels.')
    for i in indices:
        opts=ImportOptions(**entries[i]['options'])
        embedded=entries[i]['metadata'].get('crs')
        if embedded and not override and not CRS(embedded).equals(CRS(crs),ignore_axis_order=True):continue
        opts.declared_crs=crs;opts.override_embedded_crs=override;opts.evidence=evidence;entries[i]['options']=asdict(opts)


def validated_inputs(entries,target_crs,identity_confirmed=False):
    diagnostics=batch_diagnostics(entries,target_crs)
    errors=[f'{Path(e["path"]).name}: {r["error"]}' for e,r in zip(entries,diagnostics) if r['error']]
    if errors:raise ValueError('\n'.join(errors[:12]))
    if not identity_confirmed:raise ValueError('Confirm the file / source-ID grouping before importing swaths.')
    output=[]
    for e in entries:
        opts=ImportOptions(**e['options']);opts.identity_confirmed=True;output.append((e['path'],opts))
    return output
