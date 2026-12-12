from __future__ import annotations
from dataclasses import asdict
from pathlib import Path
from . import __version__
from itertools import groupby
import copy
import json
import math
import numpy as np
import laspy
import rasterio
from rasterio.transform import from_origin
from rasterio.windows import Window
from pyproj import CRS
from .project import POINT_DTYPE, check_cancel, correction, atomic_json, utc_now
from .readers import ImportOptions, inspect_source, validate_reference, z_sign, fau_records, iter_source
from .attributes import point_correction,processing_mask


def _check_destination(project,path):
    path = Path(path).resolve()
    if path.exists():
        raise FileExistsError(f'Output already exists: {path.name}. Choose a new filename.')
    if any(path==Path(s['source']) for s in project.swaths()):
        raise ValueError('Output must differ from every source file.')
    path.parent.mkdir(parents=True,exist_ok=True)
    return path


def _source_unchanged(swath):
    source = Path(swath['source'])
    if not source.exists():
        raise FileNotFoundError(f'Original source required for lossless attribute export: {source}')
    stat = source.stat()
    if stat.st_size!=swath['source_size'] or stat.st_mtime_ns!=swath['source_mtime']:
        raise ValueError('Original source changed since import. Export refused to protect provenance.')


def export_las(project,sid,path,solution=None,progress=None,cancel=None):
    """Stream from original to preserve LAS dimensions, flags, VLRs and EVLRs.

    Original source snapshots preserve ancillary attributes. FAU rejected points
    are retained with LAS withheld set and their original quality byte as an extra field.
    """
    s = next(s for s in project.swaths() if s['id']==sid)
    stored_meta=json.loads(s['metadata'])
    source=project.root/stored_meta['snapshot']
    if not source.exists():raise FileNotFoundError('Source snapshot is missing.')
    path = _check_destination(project,path)
    temp = path.with_name(path.stem+'.partial'+path.suffix)
    if temp.exists():
        raise FileExistsError(f'Incomplete export exists: {temp.name}. Remove it after checking.')
    options = ImportOptions(**json.loads(s['options']))
    meta = inspect_source(source,options)
    validate_reference(meta,options,project.config.crs)
    sign = z_sign(meta,options)
    processed = 0
    try:
        if meta['format']=='LAS':
            with laspy.open(source) as reader:
                header = copy.deepcopy(reader.header)
                # Rebase Z offset after sign changes to keep LAS integer coordinates in range.
                header.offsets = np.array(header.offsets,copy=True)
                header.offsets=np.array([(s['xmin']+s['xmax'])/2,(s['ymin']+s['ymax'])/2,(s['zmin']+s['zmax'])/2])
                spans=np.array([s['xmax']-s['xmin'],s['ymax']-s['ymin'],s['zmax']-s['zmin']+20.0])
                header.scales=np.maximum(np.minimum(header.scales,.001),spans/2e9)
                header.add_crs(CRS(project.config.crs))
                provenance = dict(application='Lacus MBES Studio '+__version__,vertical_datum=project.config.vertical_datum,
                                  source=str(s['source']),import_options=asdict(options),
                                  sonar_attributes=(solution or {}).get('attributes',{}).get(str(sid)),
                                  correction=(solution or {}).get('corrections',{}).get(str(sid)))
                header.vlrs.append(laspy.VLR(user_id='MBES_STUDIO',record_id=1,
                                          description='Height correction provenance',
                                          record_data=json.dumps(provenance).encode('utf-8')))
                with laspy.open(temp,mode='w',header=header) as writer:
                    canonical=iter_source(source,options,meta,project.config.chunk_points,cancel,project.config.crs)
                    for p,(a,sourceids) in zip(reader.chunk_iterator(project.config.chunk_points),canonical,strict=True):
                        check_cancel(cancel)
                        processed += len(p)
                        if s['selector'] is not None:
                            mask=sourceids==s['selector'];p,a=p[mask],a[mask]
                        if len(p):
                            target_z = a['z']+point_correction(project,solution,sid,a)
                            # Reinterpret the record with the target encoding before assigning
                            # XYZ. Rescaling old geographic coordinates into metric offsets can overflow.
                            p=laspy.ScaleAwarePointRecord(p.array.copy(),header.point_format,header.scales,header.offsets)
                            p.x,p.y=a['x'],a['y']
                            p.z = target_z
                            p.withheld=np.asarray(p.withheld,dtype=bool)|~processing_mask(project,solution,sid,a)
                            writer.write_points(p)
                        if progress:
                            progress(processed/max(meta['point_count'],1),f'Export {s["name"]}: {processed:,} source records')
                    if reader.header.evlrs:
                        writer.write_evlrs(reader.header.evlrs)
        else:
            header = laspy.LasHeader(version='1.4',point_format=6)
            header.scales = np.array([.001,.001,.001])
            header.offsets = np.array([(s['xmin']+s['xmax'])/2,(s['ymin']+s['ymax'])/2,(s['zmin']+s['zmax'])/2])
            header.add_crs(CRS(project.config.crs))
            fields = [('fau_record','u8'),('unix_time','f8'),('fau_quality','u1'),('fau_amplitude','i1'),
                      ('fau_beam_raw','i2'),('fau_heave_raw','i1'),('fau_roll_raw','i1'),('fau_pitch_raw','i1')]
            for name,dtype in fields:
                header.add_extra_dim(laspy.ExtraBytesParams(name=name,type=dtype))
            header.vlrs.append(laspy.VLR(user_id='MBES_STUDIO',record_id=1,
                description='FAU geometry and extra fields',record_data=json.dumps(dict(
                    original_metadata=meta,import_options=asdict(options),
                    vertical_datum=project.config.vertical_datum,
                    correction=(solution or {}).get('corrections',{}).get(str(sid)),
                    note='unix_time is UTC UNIX time, NOT LAS GPS time; fau_beam_raw semantics depend on variant; amplitude units unspecified.'
                )).encode('utf-8')))
            with laspy.open(temp,mode='w',header=header) as writer:
                canonical=iter_source(source,options,meta,project.config.chunk_points,cancel,project.config.crs)
                for (start,a),(canonical_points,_) in zip(fau_records(source,meta,project.config.chunk_points,cancel),canonical,strict=True):
                    processed += len(a)
                    records = np.arange(start,start+len(a),dtype=np.uint64)
                    if len(a):
                        p = laspy.ScaleAwarePointRecord.zeros(len(a),header=header)
                        p.x,p.y = canonical_points['x'],canonical_points['y']
                        p.z = canonical_points['z']+point_correction(project,solution,sid,canonical_points)
                        p.withheld=canonical_points['rejected']|~processing_mask(project,solution,sid,canonical_points)
                        p.intensity = np.maximum(0,a['amplitude']).astype(np.uint16)
                        p.return_number,p.number_of_returns = np.ones(len(a),dtype=np.uint8),np.ones(len(a),dtype=np.uint8)
                        p.point_source_id = np.full(len(a),min(sid,65535),dtype=np.uint16)
                        p['fau_record'] = records
                        p['unix_time'] = a['sec'].astype(float)+a['centisec']*.01
                        for target,source in [('fau_quality','quality'),('fau_amplitude','amplitude'),
                                              ('fau_beam_raw','angle'),('fau_heave_raw','heave'),
                                              ('fau_roll_raw','roll'),('fau_pitch_raw','pitch')]:
                            p[target] = a[source]
                        writer.write_points(p)
                    if progress:
                        progress(processed/max(meta['point_count'],1),f'Export FAU to LAS: {processed:,} records')
        temp.replace(path)
        atomic_json(path.with_suffix(path.suffix+'.provenance.json'),dict(
            exported=utc_now(),swath=s,project=asdict(project.config),solution=solution))
        project.record_output('LAS/LAZ',path,dict(swath=sid,correction_created=(solution or {}).get('created','raw')))
        return str(path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def export_geotiff(project,path,resolution=1.0,ids=None,solution=None,progress=None,cancel=None,estimator='mean'):
    """Full-resolution sounding means, streamed by spatial tile, never from display LOD.

    Bands: elevation (m, Z up), accepted count, within-cell elevation stddev (m).
    Band 3 is empirical scatter, not a propagated hydrographic uncertainty estimate.
    """
    if not math.isfinite(resolution) or resolution<=0:
        raise ValueError('Resolution must be positive.')
    if estimator not in ('mean','shoalest','deepest'):
        raise ValueError('Estimator must be mean, shoalest, or deepest.')
    if (solution or {}).get('model')=='quadratic' and estimator=='mean':
        return _export_leveling_qa(project,path,resolution,ids,solution,progress,cancel)
    pixels = round(project.config.tile_size/resolution)
    if pixels<1 or not math.isclose(pixels*resolution,project.config.tile_size,rel_tol=1e-8):
        raise ValueError('Choose a resolution that divides the project tile size (e.g. 0.1, 0.25, 0.5, 1, 2 m for 128 m tiles).')
    if pixels>2048:
        raise ValueError('Resolution exceeds the per-tile memory cap. Use smaller project tiles or a coarser export.')
    rows = project.tile_rows(ids=ids)
    if not rows:
        raise ValueError('No swaths selected.')
    path = _check_destination(project,path)
    temp = path.with_name(path.stem+'.partial.tif')
    if temp.exists():
        raise FileExistsError(f'Incomplete export exists: {temp.name}.')
    txmin,txmax = min(r['tx'] for r in rows),max(r['tx'] for r in rows)
    tymin,tymax = min(r['ty'] for r in rows),max(r['ty'] for r in rows)
    width,height = (txmax-txmin+1)*pixels,(tymax-tymin+1)*pixels
    nodata = -9999.0
    groups = [(key,list(v)) for key,v in groupby(rows,key=lambda r:(r['tx'],r['ty']))]
    try:
        with rasterio.open(temp,'w',driver='GTiff',width=width,height=height,count=3,dtype='float32',
             crs=project.config.crs,transform=from_origin(txmin*project.config.tile_size,
             (tymax+1)*project.config.tile_size,resolution,resolution),nodata=nodata,
             tiled=True,blockxsize=256,blockysize=256,compress='deflate',predictor=3,
             BIGTIFF='YES',SPARSE_OK='TRUE',NUM_THREADS='2') as dst:
            for band,description in enumerate((f'Elevation Z up (m; {estimator})','Accepted sounding count',
                                              'Within-cell elevation stddev (m; not TVU)'),1):
                dst.set_band_description(band,description)
            dst.update_tags(vertical_datum=project.config.vertical_datum,application='Lacus MBES Studio '+__version__,
                            estimator=estimator,
                            correction_created=(solution or {}).get('created','raw'),
                            interpolation='none; empty cells remain nodata')
            for index,((tx,ty),tiles) in enumerate(groups):
                check_cancel(cancel)
                sums = np.zeros((3,pixels*pixels),dtype=np.float64)
                extremes=np.full(pixels*pixels,-np.inf if estimator=='shoalest' else np.inf)
                z0 = None
                for row in tiles:
                    with project.raw_path(row['sid'],tx,ty).open('rb') as f:
                        while True:
                            check_cancel(cancel)
                            p = np.fromfile(f,dtype=POINT_DTYPE,count=project.config.chunk_points)
                            if not len(p):
                                break
                            p=p[~p['rejected']]
                            if not len(p):continue
                            p=p[processing_mask(project,solution,row['sid'],p)]
                            if not len(p):continue
                            z = p['z']+point_correction(project,solution,row['sid'],p)
                            if z0 is None:
                                z0 = float(z[0])
                            ix = np.clip(np.floor((p['x']-tx*project.config.tile_size)/resolution).astype(int),0,pixels-1)
                            iy = np.clip(np.floor((p['y']-ty*project.config.tile_size)/resolution).astype(int),0,pixels-1)
                            key = (pixels-1-iy)*pixels+ix
                            dz = z-z0
                            if estimator=='shoalest':np.maximum.at(extremes,key,z)
                            elif estimator=='deepest':np.minimum.at(extremes,key,z)
                            for target,values in zip(sums,(None,dz,dz*dz)):
                                target += np.bincount(key,weights=values,minlength=pixels*pixels)
                good = sums[0]>0
                bands = np.full_like(sums,nodata,dtype=np.float32)
                bands[0,good] = sums[1,good]/sums[0,good]+(z0 or 0) if estimator=='mean' else extremes[good]
                bands[1,good] = sums[0,good]
                bands[2,good] = np.sqrt(np.maximum(0,sums[2,good]/sums[0,good]-(sums[1,good]/sums[0,good])**2))
                dst.write(bands.reshape(3,pixels,pixels),window=Window((tx-txmin)*pixels,(tymax-ty)*pixels,pixels,pixels))
                if progress:
                    progress((index+1)/len(groups),f'GeoTIFF: {index+1}/{len(groups)} tiles at {resolution:g} m')
        temp.replace(path)
        atomic_json(path.with_suffix('.tif.provenance.json'),dict(exported=utc_now(),project=asdict(project.config),
                    resolution=resolution,swath_ids=ids,solution=solution))
        project.record_output('GeoTIFF bathymetry/QA',path,dict(resolution=resolution,swaths=ids,estimator=estimator,correction_created=(solution or {}).get('created','raw')))
        return str(path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _export_leveling_qa(project,path,resolution,ids,solution,progress,cancel):
    from .views import raw_raster_view
    bounds=project.bounds(ids)
    if bounds is None:raise ValueError('No swaths selected.')
    path=_check_destination(project,path);temp=path.with_name(path.stem+'.partial.tif')
    if temp.exists():raise FileExistsError('Incomplete export already exists.')
    xmin=math.floor(bounds[0]/resolution+1e-7)*resolution;ymin=math.floor(bounds[1]/resolution+1e-7)*resolution
    width=math.floor((bounds[2]-xmin)/resolution+1e-7)+1;height=math.floor((bounds[3]-ymin)/resolution+1e-7)+1;top=ymin+height*resolution
    try:
        with rasterio.open(temp,'w',driver='GTiff',width=width,height=height,count=3,dtype='float32',crs=project.config.crs,
            transform=from_origin(xmin,top,resolution,resolution),nodata=np.nan,tiled=True,blockxsize=256,blockysize=256,compress='deflate',BIGTIFF='IF_SAFER') as dst:
            for i,label in enumerate(('Beam-angle weighted elevation (m, Z up)','Accepted count after beam cutoff','Weighted empirical within-cell spread (m; not TVU)'),1):dst.set_band_description(i,label)
            dst.update_tags(application='Lacus '+__version__,estimator='cos(angle)^n weighted mean',angle_power=str(solution['gridding']['angle_power']),beam_cutoff=str(solution['gridding']['beam_cutoff']),interpolation='none',vertical_datum=project.config.vertical_datum,correction_created=solution['created'])
            blocks=math.ceil(width/256)*math.ceil(height/256);number=0
            for row in range(0,height,256):
                for col in range(0,width,256):
                    check_cancel(cancel);w=min(256,width-col);h=min(256,height-row);left=xmin+col*resolution;bottom=top-(row+h)*resolution
                    frame=raw_raster_view(project,(left,bottom,left+w*resolution,bottom+h*resolution),ids,solution,resolution,cancel=cancel)
                    data=np.stack([frame.layers['Bathymetry'],frame.layers['Sounding density']*resolution**2,frame.layers['Local roughness']])[:,::-1,:]
                    dst.write(data,window=Window(col,row,w,h));number+=1
                    if progress:progress(number/blocks,f'Weighted DTM/QA: {number}/{blocks} blocks')
        temp.replace(path);atomic_json(path.with_suffix('.tif.provenance.json'),dict(exported=utc_now(),resolution=resolution,solution=solution,swath_ids=ids,interpolation='none'))
        project.record_output('GeoTIFF weighted bathymetry/QA',path,dict(resolution=resolution,swaths=ids,gridding={k:v for k,v in solution['gridding'].items() if k!='attributes'},correction_created=solution['created']));return str(path)
    except BaseException:temp.unlink(missing_ok=True);raise
