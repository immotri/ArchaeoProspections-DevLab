from __future__ import annotations
import csv
import json
import math
import sqlite3
import struct
import uuid
from pathlib import Path
import numpy as np
from pyproj import CRS,Transformer
from .project import POINT_DTYPE,check_cancel,correction,utc_now
from .attributes import point_correction


def nearest_observations(project,x,y,radius=.5,ids=None,solution=None,limit=12,cancel=None,target_z=None):
    """Search original-resolution tiled observations, keeping only the best candidates."""
    if not all(math.isfinite(v) for v in (x,y,radius)) or radius<=0:
        raise ValueError('A finite positive pick radius is required.')
    bbox=(x-radius,y-radius,x+radius,y+radius)
    found=[]
    for row in project.tile_rows(bbox,ids):
        with project.raw_path(row['sid'],row['tx'],row['ty']).open('rb') as f:
            while True:
                check_cancel(cancel)
                p=np.fromfile(f,dtype=POINT_DTYPE,count=project.config.chunk_points)
                if not len(p):break
                distance=(p['x']-x)**2+(p['y']-y)**2
                good=(distance<=radius**2)&~p['rejected']
                p,distance=p[good],distance[good]
                if not len(p):continue
                z=p['z']+point_correction(project,solution,row['sid'],p)
                if target_z is not None:distance=distance+(z-target_z)**2
                take=np.argsort(distance)[:limit]
                for j in take:
                    found.append(dict(sid=int(row['sid']),point_index=int(p['index'][j]),x=float(p['x'][j]),
                                      y=float(p['y'][j]),z=float(z[j]),distance=math.sqrt(float(distance[j])),
                                      time=float(p['time'][j]) if np.isfinite(p['time'][j]) else None))
                found=sorted(found,key=lambda r:r['distance'])[:limit]
    return sorted(found,key=lambda r:r['distance'])[:limit]


def create_contact(project,observation,interpretation='Uninterpreted anomaly',confidence='Uncertain',
                   notes='',reviewer='',dimensions=None,view=None):
    source={s['id']:s for s in project.swaths()}.get(observation['sid'])
    if source is None:raise ValueError('Pick belongs to an inactive source; inspect current observations.')
    sid=observation['sid']
    # Resolve the stable source index against the full-resolution cache.
    candidates=nearest_observations(project,observation['x'],observation['y'],.002,[sid],project.active_solution(),limit=128)
    if not any(c['point_index']==observation['point_index'] for c in candidates):
        raise ValueError('Observation could not be verified against the current full-resolution cache.')
    contact=dict(id=str(uuid.uuid4()),sid=sid,point_index=observation['point_index'],x=observation['x'],
                 y=observation['y'],z=observation['z'],interpretation=interpretation,confidence=confidence,notes=notes,
                 reviewer=reviewer,dimensions=json.dumps(dimensions or {}),created=utc_now(),
                 view=json.dumps(view or {}),solution_id=(project.active_solution() or {}).get('created','raw'),needs_review=0)
    with project.lock(),project.db() as db:
        prior=db.execute('SELECT id FROM contacts WHERE sid=? AND point_index=?',(sid,contact['point_index'])).fetchone()
        if prior:raise ValueError(f'This observation already has contact {prior[0]}.')
        columns=','.join(contact);db.execute(f'INSERT INTO contacts({columns}) VALUES({",".join("?" for _ in contact)})',tuple(contact.values()))
    project.record('create_contact',contact)
    return contact


def list_contacts(project):
    with project.db() as db:return [dict(r) for r in db.execute('SELECT * FROM contacts ORDER BY created')]


def update_contact(project,contact_id,**fields):
    allowed={'interpretation','confidence','notes','reviewer','dimensions','needs_review','view'}
    if not fields or not set(fields)<=allowed:raise ValueError('Only contact review fields may be changed.')
    with project.lock(),project.db() as db:
        if not db.execute('SELECT id FROM contacts WHERE id=?',(contact_id,)).fetchone():raise ValueError('Unknown contact.')
        db.execute('UPDATE contacts SET '+','.join(f'{key}=?' for key in fields)+' WHERE id=?',(*fields.values(),contact_id))
    project.record('review_contact',dict(id=contact_id,fields=fields))


def refresh_contact(project,contact_id):
    """Recalculate position from source record, including superseded CRS repairs."""
    from .readers import ImportOptions,iter_source
    contact=next(c for c in list_contacts(project) if c['id']==contact_id)
    with project.db() as db:old=dict(db.execute('SELECT * FROM swaths WHERE id=?',(contact['sid'],)).fetchone())
    current=next((s for s in project.swaths() if s['source']==old['source'] and s['selector']==old['selector']),None)
    if not current:raise ValueError('No active matching source; remap this contact manually.')
    meta=json.loads(current['metadata']); options=ImportOptions(**json.loads(current['options']))
    for points,_ in iter_source(project.root/meta['snapshot'],options,meta,project.config.chunk_points,project_crs=project.config.crs):
        match=points['index']==contact['point_index']
        if np.any(match):
            selected=points[match];p=selected[0];z=float(p['z']+point_correction(project,project.active_solution(),current['id'],selected)[0])
            with project.lock(),project.db() as db:
                db.execute('UPDATE contacts SET sid=?,x=?,y=?,z=?,solution_id=?,needs_review=1 WHERE id=?',
                           (current['id'],float(p['x']),float(p['y']),z,(project.active_solution() or {}).get('created','raw'),contact_id))
            project.record('recalculate_contact',dict(id=contact_id));return
    raise ValueError('Source record is missing.')


def export_contacts(project,path):
    path=Path(path)
    if path.exists():raise FileExistsError('Choose a new export filename.')
    contacts=list_contacts(project)
    rows=[dict(c,crs=project.config.crs,vertical_reference=project.config.vertical_datum) for c in contacts]
    if path.suffix.lower()=='.csv':
        with path.open('w',newline='',encoding='utf-8-sig') as f:
            writer=csv.DictWriter(f,fieldnames=list(rows[0]) if rows else ['id','x','y','z','crs','vertical_reference'])
            writer.writeheader();writer.writerows(rows)
    elif path.suffix.lower() in ('.geojson','.json'):
        transform=Transformer.from_crs(project.config.crs,4326,always_xy=True)
        features=[]
        for c in rows:
            lon,lat=transform.transform(c['x'],c['y'],errcheck=True)
            features.append(dict(type='Feature',geometry=dict(type='Point',coordinates=[lon,lat]),properties=c))
        path.write_text(json.dumps(dict(type='FeatureCollection',features=features),indent=2),encoding='utf-8')
    elif path.suffix.lower()=='.gpkg':
        _gpkg(project,path,rows)
    else:raise ValueError('Choose CSV, GeoJSON, or GeoPackage (.gpkg).')
    project.record_output('Contact vectors',path,dict(contact_count=len(contacts),format=path.suffix.lower()))
    return str(path)


def _gpkg(project,path,rows):
    crs=CRS(project.config.crs); epsg=crs.to_epsg();srs=epsg or 100000
    with sqlite3.connect(path) as db:
        db.executescript('''PRAGMA application_id=1196444487;PRAGMA user_version=10300;
        CREATE TABLE gpkg_spatial_ref_sys(srs_name TEXT NOT NULL,srs_id INTEGER PRIMARY KEY,organization TEXT NOT NULL,organization_coordsys_id INTEGER NOT NULL,definition TEXT NOT NULL,description TEXT);
        CREATE TABLE gpkg_contents(table_name TEXT PRIMARY KEY,data_type TEXT NOT NULL,identifier TEXT UNIQUE,description TEXT DEFAULT '',last_change DATETIME NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),min_x DOUBLE,min_y DOUBLE,max_x DOUBLE,max_y DOUBLE,srs_id INTEGER);
        CREATE TABLE gpkg_geometry_columns(table_name TEXT NOT NULL,column_name TEXT NOT NULL,geometry_type_name TEXT NOT NULL,srs_id INTEGER NOT NULL,z TINYINT NOT NULL,m TINYINT NOT NULL,PRIMARY KEY(table_name,column_name));
        CREATE TABLE contacts(fid INTEGER PRIMARY KEY AUTOINCREMENT,geom POINT,contact_id TEXT,source_swath INTEGER,source_record INTEGER,interpretation TEXT,confidence TEXT,notes TEXT,vertical_reference TEXT,needs_review INTEGER);
        ''')
        for row in [('Undefined Cartesian',-1,'NONE',-1,'undefined',''),('Undefined geographic',0,'NONE',0,'undefined',''),('WGS84',4326,'EPSG',4326,CRS(4326).to_wkt('WKT1_GDAL'),''),(crs.name,srs,'EPSG' if epsg else 'NONE',epsg or srs,crs.to_wkt('WKT1_GDAL'),'')]:
            db.execute('INSERT OR IGNORE INTO gpkg_spatial_ref_sys VALUES(?,?,?,?,?,?)',row)
        db.execute('INSERT INTO gpkg_contents(table_name,data_type,identifier,description,srs_id) VALUES(?,?,?,?,?)',('contacts','features','contacts','Archaeological anomaly contacts; Z as project elevation; review flags retained',srs))
        db.execute('INSERT INTO gpkg_geometry_columns VALUES(?,?,?,?,?,?)',('contacts','geom','POINT',srs,1,0))
        for c in rows:
            geom=b'GP'+bytes([0,1])+struct.pack('<i',srs)+struct.pack('<BI3d',1,1001,c['x'],c['y'],c['z'])
            db.execute('INSERT INTO contacts(geom,contact_id,source_swath,source_record,interpretation,confidence,notes,vertical_reference,needs_review) VALUES(?,?,?,?,?,?,?,?,?)',
                       (geom,c['id'],c['sid'],c['point_index'],c['interpretation'],c['confidence'],c['notes'],c['vertical_reference'],c['needs_review']))
        if rows:
            db.execute('UPDATE gpkg_contents SET min_x=?,min_y=?,max_x=?,max_y=?',
                       (min(c['x'] for c in rows),min(c['y'] for c in rows),max(c['x'] for c in rows),max(c['y'] for c in rows)))
