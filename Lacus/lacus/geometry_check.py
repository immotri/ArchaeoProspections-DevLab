"""Fast, geometry-only swath scans and genuine ESRI Polygon shapefiles.

Only occupied coverage cells are indexed, not individual soundings. Polygon
boundaries follow occupied cells (including holes), never a convex hull across
a curved line or a gap. Precision of the outline is declared by cell size.
"""
from pathlib import Path
from dataclasses import asdict
import datetime
import json
import math
import re
import sqlite3
import struct
import time
import unicodedata
import numpy as np
from pyproj import CRS
from rasterio.features import shapes
from rasterio.transform import from_origin
from .project import check_cancel,atomic_json,utc_now,Cancelled
from .readers import inspect_source,validate_reference,iter_source


def scan_geometry(items,crs,workspace,cell_size=2.,chunk_points=250_000,progress=None,cancel=None):
    reference=CRS(crs)
    if not reference.is_projected or any(abs(a.unit_conversion_factor-1)>1e-9 for a in reference.axis_info[:2]):raise ValueError('Choose a projected map CRS in metres.')
    if not math.isfinite(cell_size) or cell_size<=0:raise ValueError('Coverage cell size must be positive.')
    workspace=Path(workspace);workspace.mkdir(parents=True,exist_ok=True);start=time.perf_counter();failures=[]
    with sqlite3.connect(workspace/'geometry.sqlite') as db:
        db.executescript('''PRAGMA journal_mode=WAL;
          CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
          CREATE TABLE IF NOT EXISTS sources(id INTEGER PRIMARY KEY,path TEXT UNIQUE,signature TEXT,status TEXT,metadata TEXT);
          CREATE TABLE IF NOT EXISTS swaths(id INTEGER PRIMARY KEY,source_id INTEGER,selector INTEGER,name TEXT,n INTEGER DEFAULT 0,xmin REAL,ymin REAL,xmax REAL,ymax REAL);
          CREATE TABLE IF NOT EXISTS cells(sid INTEGER,gx INTEGER,gy INTEGER,PRIMARY KEY(sid,gx,gy));''')
        current=dict(db.execute('SELECT key,value FROM settings'));settings=dict(crs=reference.to_wkt(),cell_size=str(cell_size))
        if current and current!=settings:raise ValueError('Checker workspace uses different CRS/coverage pixels. Choose a new workspace.')
        db.executemany('INSERT OR REPLACE INTO settings VALUES(?,?)',settings.items());db.commit()
        for number,(path,options) in enumerate(items):
            check_cancel(cancel);path=Path(path).resolve();source_id=None
            try:
                meta=inspect_source(path,options);validate_reference(meta,options,crs);stat=path.stat()
                signature=json.dumps([stat.st_size,stat.st_mtime_ns,asdict(options)],sort_keys=True)
                existing=db.execute('SELECT id,signature,status FROM sources WHERE path=?',(str(path),)).fetchone()
                if existing and existing[1:]==(signature,'complete'):
                    if progress:progress((number+1)/len(items),f'Reuse completed geometry: {path.name}')
                    continue
                if existing:
                    source_id=existing[0];db.execute('DELETE FROM cells WHERE sid IN (SELECT id FROM swaths WHERE source_id=?)',(source_id,));db.execute('DELETE FROM swaths WHERE source_id=?',(source_id,));db.execute('DELETE FROM sources WHERE id=?',(source_id,))
                cur=db.execute('INSERT INTO sources(path,signature,status,metadata) VALUES(?,?,?,?)',(str(path),signature,'incomplete',json.dumps(meta)));source_id=cur.lastrowid;db.commit()
                groups={};count=0
                for points,source_ids in iter_source(path,options,meta,chunk_points,cancel,crs):
                    check_cancel(cancel);count+=len(points)
                    labels=np.unique(source_ids) if options.split_source and meta['format']=='LAS' else [None]
                    for label in labels:
                        selector=int(label) if label is not None else None;p=points[source_ids==selector] if selector is not None else points;p=p[~p['rejected']]
                        if not len(p):continue
                        if selector not in groups:
                            name=path.stem+(f' [source {selector}]' if selector is not None else '')
                            sid=db.execute('INSERT INTO swaths(source_id,selector,name,n,xmin,ymin,xmax,ymax) VALUES(?,?,?,0,?,?,?,?)',(source_id,selector,name,float(p['x'].min()),float(p['y'].min()),float(p['x'].max()),float(p['y'].max()))).lastrowid;groups[selector]=sid
                        sid=groups[selector]
                        cells=np.unique(np.column_stack([np.floor(p['x']/cell_size+1e-8).astype(np.int64),np.floor(p['y']/cell_size+1e-8).astype(np.int64)]),axis=0)
                        db.executemany('INSERT OR IGNORE INTO cells VALUES(?,?,?)',((sid,int(x),int(y)) for x,y in cells))
                        db.execute('UPDATE swaths SET n=n+?,xmin=min(xmin,?),ymin=min(ymin,?),xmax=max(xmax,?),ymax=max(ymax,?) WHERE id=?',(len(p),float(p['x'].min()),float(p['y'].min()),float(p['x'].max()),float(p['y'].max()),sid))
                    db.commit()
                    if progress:progress((number+count/max(meta['point_count'],1))/max(len(items),1),f'Geometry only: {path.name} · {count:,}/{meta["point_count"]:,}')
                after=path.stat()
                if (after.st_size,after.st_mtime_ns)!=(stat.st_size,stat.st_mtime_ns):raise ValueError('Source changed during scan.')
                if not groups:raise ValueError('No accepted observations.')
                db.execute("UPDATE sources SET status='complete' WHERE id=?",(source_id,));db.commit()
            except Cancelled:raise
            except Exception as exc:
                db.rollback();failures.append(dict(source=str(path),error=str(exc)))
                if source_id is not None:db.execute("UPDATE sources SET status='failed' WHERE id=?",(source_id,));db.commit()
        db.row_factory=sqlite3.Row
        swaths=[dict(r) for r in db.execute("SELECT w.*,s.path FROM swaths w JOIN sources s ON s.id=w.source_id WHERE s.status='complete' ORDER BY w.id")]
        sources=[dict(r) for r in db.execute('SELECT * FROM sources ORDER BY id')]
    report=dict(created=utc_now(),crs=crs,cell_size=cell_size,workspace=str(workspace.resolve()),swaths=swaths,sources=sources,failures=failures,seconds=time.perf_counter()-start,
        interpretation='Occupied-cell coverage; no source snapshots, raw processing cache, depth adjustment or LOD are built. File/source grouping is explicit.')
    atomic_json(workspace/'geometry_scan.json',report);return report


def coverage_polygons(workspace,sid,max_pixels=32_000_000,cancel=None):
    with sqlite3.connect(Path(workspace)/'geometry.sqlite') as db:
        cell=float(dict(db.execute('SELECT key,value FROM settings'))['cell_size'])
        xmin,ymin,xmax,ymax=db.execute('SELECT min(gx),min(gy),max(gx),max(gy) FROM cells WHERE sid=?',(sid,)).fetchone()
        if xmin is None:return []
        width=xmax-xmin+1;height=ymax-ymin+1
        if width*height>max_pixels:raise ValueError(f'Swath {sid} coverage mask needs {width*height:,} pixels. Rescan with larger coverage pixels; the geometry was not silently coarsened.')
        mask=np.zeros((height,width),dtype='u1')
        for rows in _batches(db.execute('SELECT gx,gy FROM cells WHERE sid=?',(sid,)),100000):
            check_cancel(cancel);a=np.asarray(rows,dtype='i8');mask[ymax-a[:,1],a[:,0]-xmin]=1
    transform=from_origin(xmin*cell,(ymax+1)*cell,cell,cell)
    polygons=[];vertices=0
    for geometry,value in shapes(mask,mask=mask.astype(bool),connectivity=4,transform=transform):
        check_cancel(cancel);vertices+=sum(len(ring) for ring in geometry['coordinates'])
        if vertices>2_000_000:raise ValueError('Coverage polygon exceeds two million vertices. Increase coverage pixel size to simplify the footprint.')
        polygons.append(geometry['coordinates'])
    return polygons


def _batches(cursor,size):
    while True:
        rows=cursor.fetchmany(size)
        if not rows:return
        yield rows


def _ring(ring,clockwise):
    a=np.asarray(ring,dtype='f8')
    if not np.array_equal(a[0],a[-1]):a=np.vstack([a,a[0]])
    # Local origin prevents catastrophic cancellation for projected northings.
    b=a-a[0];area=np.sum(b[:-1,0]*b[1:,1]-b[1:,0]*b[:-1,1])/2
    if (area<0)!=clockwise:a=a[::-1]
    return a


def _shape_record(polygons):
    rings=[_ring(ring,j==0) for polygon in polygons for j,ring in enumerate(polygon)]
    if not rings:return struct.pack('<i',0),None
    points=np.concatenate(rings);bounds=(*points.min(axis=0),*points.max(axis=0));parts=np.r_[0,np.cumsum([len(r) for r in rings[:-1]])].astype('<i4')
    content=struct.pack('<i4d2i',5,*bounds,len(rings),len(points))+parts.tobytes()+points.astype('<f8').tobytes()
    return content,bounds


def write_shapefile(path,features,crs):
    """Write SHP/SHX/DBF/PRJ/CPG; one multipart polygon record per swath."""
    path=Path(path).with_suffix('.shp');path.parent.mkdir(parents=True,exist_ok=True)
    extensions=('.shp','.shx','.dbf','.prj','.cpg')
    if any(path.with_suffix(ext).exists() for ext in extensions):raise FileExistsError(f'Shapefile already exists: {path.stem}')
    records=[_shape_record(f['polygons']) for f in features];valid=[b for _,b in records if b is not None]
    bounds=(min(b[0] for b in valid),min(b[1] for b in valid),max(b[2] for b in valid),max(b[3] for b in valid)) if valid else (0.,0.,0.,0.)
    def header(words):return struct.pack('>7i',9994,0,0,0,0,0,words)+struct.pack('<2i8d',1000,5,*bounds,0.,0.,0.,0.)
    created=[]
    try:
        with path.open('wb') as shp,path.with_suffix('.shx').open('wb') as shx:
            created.extend([path,path.with_suffix('.shx')]);length=100+sum(8+len(content) for content,_ in records)
            if length>=2**31:raise ValueError('Shapefile exceeds the portable 2 GB limit; split the selection.')
            shp.write(header(length//2));shx.write(header((100+8*len(records))//2));offset=50
            for number,(content,_) in enumerate(records,1):
                shp.write(struct.pack('>2i',number,len(content)//2));shp.write(content);shx.write(struct.pack('>2i',offset,len(content)//2));offset+=4+len(content)//2
        fields=[('SWATH_ID','N',12,0),('NAME','C',120,0),('SOURCE','C',200,0),('SELECTOR','C',24,0),('POINTS','N',18,0),('CELL_M','N',16,5)]
        now=datetime.date.today();header_len=33+32*len(fields);record_len=1+sum(f[2] for f in fields)
        dbf=path.with_suffix('.dbf');created.append(dbf)
        with dbf.open('wb') as f:
            f.write(struct.pack('<4BIHH20x',3,now.year-1900,now.month,now.day,len(features),header_len,record_len))
            for name,kind,width,decimals in fields:f.write(name.encode().ljust(11,b'\0')+kind.encode()+b'\0'*4+bytes([width,decimals])+b'\0'*14)
            f.write(b'\r')
            for feature in features:
                f.write(b' ')
                for value,(_,kind,width,decimals) in zip((feature['id'],feature['name'],Path(feature['path']).name,feature.get('selector') if feature.get('selector') is not None else '',feature['n'],feature['cell_size']),fields):
                    text=f'{value:.{decimals}f}' if kind=='N' and decimals else str(value)
                    data=text.encode('utf-8')[:width].decode('utf-8','ignore').encode('utf-8')
                    if kind=='N' and len(text)>width:raise ValueError('DBF numeric field overflow.')
                    f.write(data.rjust(width,b' ') if kind=='N' else data.ljust(width,b' '))
            f.write(b'\x1a')
        for ext,text in (('.prj',CRS(crs).to_wkt('WKT1_ESRI')),('.cpg','UTF-8')):
            dest=path.with_suffix(ext);created.append(dest);dest.write_text(text,encoding='utf-8')
    except BaseException:
        for item in created:item.unlink(missing_ok=True)
        raise
    return str(path)


def export_footprints(report,folder,progress=None,cancel=None):
    folder=Path(folder)
    if folder.exists() and any(folder.iterdir()):raise ValueError('Choose an empty output folder; existing shapefiles are never overwritten.')
    folder.mkdir(parents=True,exist_ok=True);features=[];outputs=[]
    for number,swath in enumerate(report['swaths']):
        check_cancel(cancel);polygons=coverage_polygons(report['workspace'],swath['id'],cancel=cancel)
        feature=dict(swath,polygons=polygons,cell_size=report['cell_size']);features.append(feature)
        name=re.sub(r'[^a-zA-Z0-9_-]+','_',unicodedata.normalize('NFKD',swath['name']).encode('ascii','ignore').decode()).strip('_')[:60] or 'swath'
        outputs.append(write_shapefile(folder/f'{swath["id"]:04d}_{name}.shp',[feature],report['crs']))
        if progress:progress((number+1)/max(len(report['swaths']),1),f'Polygon {number+1}/{len(report["swaths"])} · {swath["name"]}')
    outputs.append(write_shapefile(folder/'all_swaths.shp',features,report['crs']))
    atomic_json(folder/'swath_footprints.json',dict(created=utc_now(),crs=report['crs'],cell_size=report['cell_size'],swaths=report['swaths'],failures=report['failures'],outputs=outputs,
        interpretation='Occupied-cell footprints; precision is the stated coverage cell size. Holes/gaps are retained. All five files per shapefile must travel together.'))
    return outputs
