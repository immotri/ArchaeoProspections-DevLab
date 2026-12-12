"""Streaming LAS/LAZ and DGA FAU v1 geometry readers.

FAU implementation follows Danish Geodata Agency, v1, 18 Nov 2021,
CC BY 4.0: https://eng.gst.dk/Media/637731723716700972/FAU%20Format%20Specs.v1.20211118.pdf
No third-party parser code is incorporated.
"""
from __future__ import annotations
from dataclasses import dataclass, asdict
from pathlib import Path
import re
import struct
import numpy as np
import laspy
from pyproj import CRS, Transformer
from pyproj.transformer import TransformerGroup
from .project import POINT_DTYPE, check_cancel


@dataclass
class ImportOptions:
    declared_crs: str | None = None
    z_mode: str = 'auto'  # LAS: up; FAU: read mini-label, otherwise require a choice
    z_offset: float = 0.0
    split_source: bool = False
    headerless_endian: str | None = None
    fau_variant: int = 1  # 2 changes angle semantics; never interpret it as an angle
    override_embedded_crs: bool = False
    swap_xy: bool = False
    identity_confirmed: bool = False
    evidence: str = ''

    def validate(self):
        if self.z_mode not in ('auto','up','down'):
            raise ValueError('z_mode must be auto, up, or down.')
        if not np.isfinite(self.z_offset):
            raise ValueError('Z offset must be finite.')
        if self.fau_variant not in (1,2):
            raise ValueError('FAU variant must be 1 or 2.')
        if self.headerless_endian not in (None,'little','big'):
            raise ValueError('Headerless endian must be little or big.')
        if self.override_embedded_crs and (not self.declared_crs or not self.evidence.strip()):
            raise ValueError('A CRS-label override requires the correct source CRS and a recorded reason/evidence.')


def fau_dtype(endian='<'):
    return np.dtype([(name,endian+fmt) for name,fmt in [
        ('n','i4'),('e','i4'),('depth','i4'),('sec','i4'),('angle','i2'),
        ('heave','i1'),('roll','i1'),('quality','u1'),('amplitude','i1'),
        ('pitch','i1'),('centisec','u1')]])


def fau_header(path, options=None):
    options = options or ImportOptions()
    path = Path(path)
    with path.open('rb') as f:
        header = f.read(768)
    signature = header[:8]
    if signature in (b'fau__uaf', b'_uaffau_'):
        endian = '<' if signature == b'fau__uaf' else '>'
        if len(header) != 768 or struct.unpack_from(endian+'i',header,64)[0] != 768:
            raise ValueError('Invalid or truncated FAU header: expected 768 bytes.')
        label = header[8:28].split(b'\0',1)[0].decode('ascii','replace').strip()
        m = re.fullmatch(r'#utm(\d{1,2})([ns])([A-Za-z])(wgs84|etrs89)',label, re.I)
        crs = None
        if m:
            zone, hemi, _, datum = m.groups()
            if 1 <= int(zone) <= 60:
                if datum.lower() == 'wgs84':
                    crs = f'EPSG:{(32600 if hemi.lower()=="n" else 32700)+int(zone)}'
                elif hemi.lower() == 'n':
                    crs = f'EPSG:{25800+int(zone)}'
        beams,pings = struct.unpack_from(endian+'ii',header,624)
        if beams<0 or pings<0:
            raise ValueError('FAU header beam/ping counts cannot be negative.')
        first_ping=struct.unpack_from(endian+'Q',header,68)[0]
        meta = dict(format='FAU',endian=endian,offset=768,minilabel=label,
                    crs=crs,beams=beams,pings=pings,
                    producer=header[28:60].split(b'\0',1)[0].decode('ascii','replace'),
                    z_down=(len(label)>7 and label[7]=='N'),first_ping=first_ping,
                    heading_degrees=struct.unpack_from(endian+'f',header,656)[0],
                    vertical_reduction_flags=struct.unpack_from(endian+'i',header,84)[0])
    else:
        if options.headerless_endian is None:
            raise ValueError('Headerless/unrecognised FAU. Select byte order explicitly; no layout guessing.')
        meta = dict(format='FAU',endian='<' if options.headerless_endian=='little' else '>',
                    offset=0,minilabel='',crs=None,z_down=None,beams=0,pings=0)
    payload = path.stat().st_size - meta['offset']
    if payload < 0 or payload % 24:
        raise ValueError('FAU body is truncated or is not a sequence of 24-byte records.')
    meta['point_count'] = payload//24
    if meta.get('beams',0)>0 and meta.get('pings',0)>0 and meta['beams']*meta['pings']!=meta['point_count']:
        raise ValueError('Structured FAU beam/ping counts conflict with body length.')
    meta['variant'] = options.fau_variant
    return meta


def inspect_source(path, options=None):
    options = options or ImportOptions()
    options.validate()
    suffix = Path(path).suffix.lower()
    if suffix in ('.las','.laz'):
        with laspy.open(path) as r:
            crs = r.header.parse_crs()
            return dict(format='LAS',point_count=r.header.point_count,
                        crs=crs.to_wkt() if crs else None,
                        las_version=str(r.header.version),offsets=list(map(float,r.header.offsets)),
                        bounds=[*map(float,r.header.mins[:2]),*map(float,r.header.maxs[:2])],
                        point_format=r.header.point_format.id,
                        scales=list(map(float,r.header.scales)),
                        dimensions=list(r.header.point_format.dimension_names))
    if suffix in ('.fau','.fau1','.fu2'):
        if suffix == '.fu2' and options.fau_variant != 2:
            raise ValueError('A .fu2 file requires FAU variant 2 in the import options.')
        return fau_header(path,options)
    raise ValueError('Supported input extensions: LAS, LAZ, FAU, FAU1, FU2.')


def validate_reference(meta, options, project_crs):
    input_crs = options.declared_crs if options.override_embedded_crs else (meta.get('crs') or options.declared_crs)
    if input_crs is None:
        raise ValueError('No usable CRS in the source. Explicitly declare the source CRS before import.')
    if options.declared_crs and meta.get('crs') and not options.override_embedded_crs and not CRS(meta['crs']).equals(
            CRS(options.declared_crs),ignore_axis_order=True):
        raise ValueError('Declared source CRS conflicts with the embedded CRS.')
    if meta['format']=='FAU' and options.z_mode=='auto' and meta.get('z_down') is not True:
        raise ValueError('Unknown FAU Z convention. Explicitly select Z up or depth down.')
    if not CRS(input_crs).equals(CRS(project_crs),ignore_axis_order=True):
        group=TransformerGroup(input_crs,project_crs,always_xy=True,allow_ballpark=False)
        if not group.best_available or not group.transformers:
            raise ValueError('An accurate CRS operation is unavailable; check datum transformation grids.')
    return input_crs


def z_sign(meta, options):
    down = options.z_mode=='down' or (options.z_mode=='auto' and meta['format']=='FAU'
                                     and meta.get('z_down'))
    return -1.0 if down else 1.0


def fau_records(path, meta, chunk_points=250_000, cancel=None):
    with Path(path).open('rb') as f:
        f.seek(meta['offset'])
        start = 0
        while True:
            check_cancel(cancel)
            a = np.fromfile(f, dtype=fau_dtype(meta['endian']),count=chunk_points)
            if not len(a):
                break
            if np.any(a['centisec']>99):
                raise ValueError('Invalid FAU centisecond values. Check variant, endian and header.')
            yield start,a
            start += len(a)


def iter_source(path, options, meta, chunk_points=250_000, cancel=None, project_crs=None):
    """Yield canonical points and source IDs; retain rejected observations and stable source indices."""
    sign = z_sign(meta, options)
    input_crs=options.declared_crs if options.override_embedded_crs else (meta.get('crs') or options.declared_crs)
    transform=None
    if project_crs and input_crs and not CRS(input_crs).equals(CRS(project_crs),ignore_axis_order=True):
        transform=Transformer.from_crs(input_crs,project_crs,always_xy=True,allow_ballpark=False,only_best=True)
    def xy(a):
        if options.swap_xy:
            a['x'],a['y']=a['y'].copy(),a['x'].copy()
        if transform:
            a['x'],a['y']=transform.transform(a['x'],a['y'],errcheck=True)
        if not np.all(np.isfinite(a['x']) & np.isfinite(a['y']) & np.isfinite(a['z'])):
            raise ValueError('Non-finite coordinates found; source rejected without silently discarding observations.')
    if meta['format']=='LAS':
        with laspy.open(path) as r:
            start=0
            for p in r.chunk_iterator(chunk_points):
                check_cancel(cancel)
                valid = (~np.asarray(p.withheld,dtype=bool)
                         & ~np.isin(np.asarray(p.classification),[7,18]))
                a = np.zeros(len(p), dtype=POINT_DTYPE)
                a['x'], a['y'] = np.asarray(p.x), np.asarray(p.y)
                a['z'] = sign*np.asarray(p.z) + options.z_offset
                a['intensity'] = np.asarray(p.intensity)
                a['flag'] = np.asarray(p.classification)
                a['rejected']=~valid
                a['index']=np.arange(start,start+len(p),dtype=np.uint64)
                a['time']=np.asarray(p.gps_time) if 'gps_time' in meta['dimensions'] else np.nan
                a['angle']=np.nan
                ids = np.asarray(p.point_source_id).astype(np.int64)
                xy(a); start+=len(p)
                yield a, ids
    else:
        for start,p in fau_records(path,meta,chunk_points,cancel):
            a = np.zeros(len(p),dtype=POINT_DTYPE)
            a['x'],a['y'] = p['e']*.01,p['n']*.01
            a['z'] = sign*p['depth']*.01 + options.z_offset
            a['intensity'] = p['amplitude']
            a['flag'] = p['quality']
            a['rejected']=(p['quality'] & 128)!=0
            a['index']=np.arange(start,start+len(p),dtype=np.uint64)
            a['time']=p['sec'].astype(np.float64)+p['centisec']*.01
            a['angle']=p['angle']*.01 if meta['variant']==1 else np.nan
            xy(a)
            yield a,np.zeros(len(a),dtype=np.int64)

