from __future__ import annotations
from dataclasses import asdict
import json
from pathlib import Path
import shutil
import hashlib
import os
import laspy
import numpy as np
from .project import (Project, POINT_DTYPE, CELL_DTYPE, check_cancel, utc_now)
from .readers import ImportOptions, inspect_source, validate_reference, iter_source


def _save_array(path, array):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp = path.with_suffix('.tmp')
    with temp.open('wb') as f:
        np.save(f,array,allow_pickle=False)
    temp.replace(path)


def summarise_tile(project, sid, tx, ty, cancel=None):
    cfg = project.config
    side = round(cfg.tile_size/cfg.qc_cell)
    moments = np.zeros((10,side*side),dtype=np.float64)
    z0 = None
    with project.raw_path(sid,tx,ty).open('rb') as f:
        while True:
            check_cancel(cancel)
            p = np.fromfile(f,dtype=POINT_DTYPE,count=cfg.chunk_points)
            if not len(p):
                break
            p=p[~p['rejected']]
            if not len(p):
                continue
            if z0 is None:
                z0 = float(p['z'][0])
            ix = np.clip(np.floor((p['x']-tx*cfg.tile_size)/cfg.qc_cell).astype(int),0,side-1)
            iy = np.clip(np.floor((p['y']-ty*cfg.tile_size)/cfg.qc_cell).astype(int),0,side-1)
            key = iy*side+ix
            x = p['x']-(tx*cfg.tile_size+(ix+.5)*cfg.qc_cell)
            y = p['y']-(ty*cfg.tile_size+(iy+.5)*cfg.qc_cell)
            z = p['z']-z0
            for i,values in enumerate((None,x,y,z,x*x,x*y,y*y,x*z,y*z,z*z)):
                moments[i] += np.bincount(key,weights=values,minlength=side*side)
    keys = np.flatnonzero(moments[0])
    n = moments[0,keys]
    out = np.zeros(len(keys),dtype=CELL_DTYPE)
    out['key'],out['n'] = keys,n.astype(np.uint64)
    mx,my,mz = moments[1:4,keys]/n
    xx = moments[4,keys]/n-mx*mx
    xy = moments[5,keys]/n-mx*my
    yy = moments[6,keys]/n-my*my
    xz = moments[7,keys]/n-mx*mz
    yz = moments[8,keys]/n-my*mz
    zz = np.maximum(0,moments[9,keys]/n-mz*mz)
    det = xx*yy-xy*xy
    eigmin = .5*(xx+yy-np.sqrt(np.maximum(0,(xx-yy)**2+4*xy*xy)))
    fit = ((n>=6) & (eigmin>cfg.qc_cell**2*1e-4)
           & (abs(mx)<.4*cfg.qc_cell) & (abs(my)<.4*cfg.qc_cell))
    sx,sy = np.zeros(len(keys)),np.zeros(len(keys))
    sx[fit] = (xz[fit]*yy[fit]-yz[fit]*xy[fit])/det[fit]
    sy[fit] = (yz[fit]*xx[fit]-xz[fit]*xy[fit])/det[fit]
    out['z'] = mz + (z0 or 0) - sx*mx - sy*my
    out['rms'] = np.sqrt(np.maximum(0,zz-sx*xz-sy*yz)*n/np.maximum(n-3,1))
    out['sx'],out['sy'],out['fit'] = sx,sy,fit
    _save_array(project.cell_path(sid,tx,ty,0),out)
    # Precompute spatial LOD, so opening a lake never scans all soundings.
    level = 0
    while side>1:
        check_cancel(cancel)
        keys = (out['key']//side//2)*(side//2) + (out['key']%side//2)
        unique,inv = np.unique(keys,return_inverse=True)
        coarse = np.zeros(len(unique),dtype=CELL_DTYPE)
        coarse['key'] = unique
        count = np.bincount(inv,weights=out['n'])
        coarse['n'] = count.astype(np.uint64)
        coarse['z'] = np.bincount(inv,weights=out['n']*out['z'])/count
        coarse['rms'] = np.sqrt(np.maximum(0,
            np.bincount(inv,weights=out['n']*(out['rms']**2+out['z']**2))/count
            - coarse['z']**2))
        coarse['sx'] = np.bincount(inv,weights=out['n']*out['sx'])/count
        coarse['sy'] = np.bincount(inv,weights=out['n']*out['sy'])/count
        level += 1
        _save_array(project.cell_path(sid,tx,ty,level),coarse)
        out,side = coarse,side//2


def import_file(project: Project, path, options=None, progress=None, cancel=None, replacement_ids=()):
    options = options or ImportOptions()
    path = Path(path).resolve()
    meta = inspect_source(path,options)
    validate_reference(meta,options,project.config.crs)
    stat = path.stat()
    required=stat.st_size+meta['point_count']*(POINT_DTYPE.itemsize+8)
    if shutil.disk_usage(project.root).free<required:
        raise ValueError(f'Insufficient free disk space: initial estimate {required/1e9:.2f} GB.')
    digest=hashlib.sha256()
    with path.open('rb') as f:
        read=0
        while data:=f.read(4*1024*1024):
            check_cancel(cancel); digest.update(data); read+=len(data)
            if progress:
                progress(.05*read/max(stat.st_size,1),f'Fingerprint source: {read/1e6:.1f} MB')
    sha=digest.hexdigest()
    meta['sha256']=sha
    meta['snapshot']=f'headers/{sha}{path.suffix.lower()}'
    meta['attribute_policy']='Original source bytes retained verbatim; canonical spatial cache adds stable source record indices.'
    encoded = json.dumps(asdict(options),sort_keys=True)
    created = []
    groups = {}
    accepted = 0
    with project.lock():
        with project.db() as db:
            prior = [dict(r) for r in db.execute('SELECT * FROM swaths WHERE source=?',(str(path),))]
            complete = [r for r in prior if r['status']=='complete' and r['id'] not in replacement_ids]
            if complete:
                if all(r['source_size']==stat.st_size and r['source_mtime']==stat.st_mtime_ns
                       and r['options']==encoded for r in complete):
                    if progress:
                        progress(1,f'Already imported: {path.name}')
                    return [r['id'] for r in complete]
                raise ValueError('This source was already imported with different contents/options. Use a new project.')
            for row in db.execute("SELECT * FROM swaths WHERE status='complete'"):
                if row['id'] not in replacement_ids and json.loads(row['metadata']).get('sha256')==sha:
                    raise ValueError('An identical source is already present. Duplicate input blocked by SHA-256.')
            for row in [r for r in prior if r['status'] in ('importing','incomplete')]:
                for sub in ('raw','cells'):
                    shutil.rmtree(project.root/sub/str(row['id']),ignore_errors=True)
                db.execute('DELETE FROM tiles WHERE sid=?',(row['id'],))
                db.execute('DELETE FROM swaths WHERE id=?',(row['id'],))
        try:
            snapshot=project.root/meta['snapshot']
            if not snapshot.exists():
                temp=snapshot.with_suffix(snapshot.suffix+'.partial')
                try:
                    copied_digest=hashlib.sha256()
                    with path.open('rb') as src,temp.open('wb') as dst:
                        while data:=src.read(4*1024*1024):
                            check_cancel(cancel);dst.write(data);copied_digest.update(data)
                        dst.flush();os.fsync(dst.fileno())
                    if copied_digest.hexdigest()!=sha:
                        raise ValueError('Source changed between fingerprinting and snapshot copy; retry after acquisition has stopped.')
                    os.replace(temp,snapshot)
                finally:
                    temp.unlink(missing_ok=True)
            sample_signature=None
            for points,sourceids in iter_source(snapshot,options,meta,project.config.chunk_points,cancel,project.config.crs):
                check_cancel(cancel)
                if not len(points):
                    continue
                if sample_signature is None:
                    sample=points[::max(1,len(points)//1024)][:1024]
                    xyz=np.round(np.column_stack([sample[k] for k in ('x','y','z')]),2)
                    sample_signature=hashlib.sha256(xyz.astype('<f8').tobytes()).hexdigest()
                    meta['geometry_sample_sha256']=sample_signature
                    with project.db() as db:
                        for r in db.execute("SELECT * FROM swaths WHERE status='complete'"):
                            if r['id'] in replacement_ids: continue
                            other=json.loads(r['metadata'])
                            if other.get('point_count')==meta['point_count'] and other.get('geometry_sample_sha256')==sample_signature:
                                raise ValueError('Possible duplicate FAU/LAS export: matching count and sampled geometry. Import into a separate project to review.')
                labels = np.unique(sourceids) if options.split_source and meta['format']=='LAS' else [None]
                with project.db() as db:
                    for label in labels:
                        selector = int(label) if label is not None else None
                        a = points[sourceids==selector] if selector is not None else points
                        if selector not in groups:
                            name = path.stem + (f' [source {selector}]' if selector is not None else '')
                            cur = db.execute('''INSERT INTO swaths(name,source,source_size,source_mtime,
                              selector,options,status,metadata,created) VALUES(?,?,?,?,?,?,?,?,?)''',
                              (name,str(path),stat.st_size,stat.st_mtime_ns,selector,encoded,
                               'importing',json.dumps(meta),utc_now()))
                            sid = cur.lastrowid
                            groups[selector] = sid
                            created.append(sid)
                            (project.root/'raw'/str(sid)).mkdir()
                        sid = groups[selector]
                        if np.max(np.abs(a['x']))>1e8 or np.max(np.abs(a['y']))>1e8:
                            raise ValueError('Implausible projected XY coordinates; check scale and CRS.')
                        tiles = np.column_stack((np.floor(a['x']/project.config.tile_size).astype(np.int64),
                                                 np.floor(a['y']/project.config.tile_size).astype(np.int64)))
                        unique,inv = np.unique(tiles,axis=0,return_inverse=True)
                        order = np.argsort(inv,kind='stable')
                        starts = np.r_[0,np.cumsum(np.bincount(inv))]
                        for i,(tx,ty) in enumerate(unique):
                            check_cancel(cancel)
                            subset = a[order[starts[i]:starts[i+1]]]
                            with project.raw_path(sid,int(tx),int(ty)).open('ab') as f:
                                subset.tofile(f)
                            db.execute('''INSERT INTO tiles VALUES(?,?,?,?) ON CONFLICT(sid,tx,ty)
                              DO UPDATE SET n=n+excluded.n''',(sid,int(tx),int(ty),len(subset)))
                        bounds = [float(a[k].min()) for k in ('x','y')]+[float(a[k].max()) for k in ('x','y')]
                        old = db.execute('SELECT n,xmin,ymin,xmax,ymax,zmin,zmax FROM swaths WHERE id=?',(sid,)).fetchone()
                        if old['n']:
                            bounds = [min(bounds[0],old['xmin']),min(bounds[1],old['ymin']),
                                      max(bounds[2],old['xmax']),max(bounds[3],old['ymax'])]
                        zmin = min(float(a['z'].min()), old['zmin'] if old['n'] else float('inf'))
                        zmax = max(float(a['z'].max()), old['zmax'] if old['n'] else -float('inf'))
                        db.execute('UPDATE swaths SET n=n+?,xmin=?,ymin=?,xmax=?,ymax=?,zmin=?,zmax=? WHERE id=?',
                                   (len(a),*bounds,zmin,zmax,sid))
                accepted += len(points)
                if progress:
                    progress(min(.7,.05+.65*accepted/max(meta['point_count'],1)),f'Import {path.name}: {accepted:,} observations retained')
            if not created:
                raise ValueError('No accepted soundings in this source.')
            after = path.stat()
            if after.st_size!=stat.st_size or after.st_mtime_ns!=stat.st_mtime_ns:
                raise ValueError('Source changed during import; retry after acquisition has stopped.')
            with project.db() as db:
                rows = [dict(r) for r in db.execute('SELECT * FROM tiles WHERE sid IN ('+
                        ','.join('?' for _ in created)+')',created)]
            for i,row in enumerate(rows):
                summarise_tile(project,row['sid'],row['tx'],row['ty'],cancel)
                if progress:
                    progress(.7+.3*(i+1)/len(rows),f'Build LOD: {i+1:,}/{len(rows):,} tiles')
            with project.db() as db:
                db.executemany("UPDATE swaths SET status='complete' WHERE id=?",[(sid,) for sid in created])
                db.executemany("UPDATE swaths SET status='superseded' WHERE id=?",[(sid,) for sid in replacement_ids])
                if replacement_ids:
                    db.execute('UPDATE contacts SET needs_review=1')
            active = project.root/'active_solution.json'
            if active.exists():
                active.replace(project.root/'reports'/f'previous_active_{created[0]}.json')
            project.record('replace_source' if replacement_ids else 'import',
                           dict(source=str(path),sha256=sha,swath_ids=created,replaced=list(replacement_ids),options=asdict(options)))
            return created
        except BaseException:
            with project.db() as db:
                db.executemany("UPDATE swaths SET status='incomplete' WHERE id=?",[(sid,) for sid in created])
            raise
