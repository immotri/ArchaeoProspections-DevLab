"""Tiled map-based candidate search; manual interpretation remains authoritative."""
from dataclasses import dataclass,asdict
import hashlib
import heapq
import json
import math
import uuid
import numpy as np
from .project import check_cancel,atomic_json,utc_now
from .mapcache import MapCache,BLOCK,state_key
from .analysis import anomaly_candidates


@dataclass
class TargetOptions:
    resolution:float=.25
    background_metres:float=5.
    min_relief:float=.20
    min_separation:float=1.
    max_candidates:int=5000
    def validate(self):
        if any(not math.isfinite(v) or v<=0 for v in (self.resolution,self.background_metres,self.min_relief,self.min_separation)):raise ValueError('Pixel size, background scale, relief and separation must be positive and finite.')
        if not 10<=self.max_candidates<=100000:raise ValueError('Candidate limit must be between 10 and 100,000.')


def _schema(db):
    db.executescript('''CREATE TABLE IF NOT EXISTS candidate_runs(id TEXT PRIMARY KEY,created TEXT,metadata TEXT);
      CREATE TABLE IF NOT EXISTS target_candidates(id TEXT PRIMARY KEY,run TEXT,x REAL,y REAL,z REAL,relief REAL,density REAL,swaths REAL,scatter REAL,status TEXT,contact_id TEXT);
      CREATE INDEX IF NOT EXISTS target_run ON target_candidates(run,relief);
      CREATE TABLE IF NOT EXISTS areas(id TEXT PRIMARY KEY,name TEXT,xmin REAL,ymin REAL,xmax REAL,ymax REAL,created TEXT);''')


def search_targets(project,options=None,ids=None,solution=None,bbox=None,progress=None,cancel=None):
    options=options or TargetOptions();options.validate();cache=MapCache(project,ids,solution);run=uuid.uuid4().hex
    coords=cache.coordinates(options.resolution,bbox);heap=[];total=0;span=BLOCK*options.resolution
    with project.lock():
        for n,(tx,ty) in enumerate(coords):
            check_cancel(cancel);x0,y0=tx*span,ty*span;x1,y1=x0+span,y0+span
            if bbox:x0,y0,x1,y1=max(x0,bbox[0]),max(y0,bbox[1]),min(x1,bbox[2]),min(y1,bbox[3])
            halo=options.min_separation+2*options.resolution
            frame=cache.frame((x0-halo,y0-halo,x1+halo,y1+halo),options.resolution,True,options.background_metres,cancel=cancel)
            candidates=anomaly_candidates(frame,options.min_relief,options.min_separation,cap=frame.layers['Bathymetry'].size)
            for c in candidates:
                if not (x0<=c['x']<x1 and y0<=c['y']<y1):continue
                total+=1;row=int(math.floor((c['y']-frame.extent[1])/frame.resolution));col=int(math.floor((c['x']-frame.extent[0])/frame.resolution))
                for name,layer in (('density','Sounding density'),('swaths','Swath count'),('scatter','Overlap spread')):
                    value=float(frame.layers[layer][row,col]);c[name]=value if math.isfinite(value) else None
                spatial_key=hashlib.sha256(f'{cache.key}:{options.resolution}:{c["x"]:.8f}:{c["y"]:.8f}'.encode()).hexdigest()[:24]
                c['id']=hashlib.sha256(f'{run}:{spatial_key}'.encode()).hexdigest()[:24];entry=(c['relief'],spatial_key,c)
                if len(heap)<options.max_candidates:heapq.heappush(heap,entry)
                elif entry[:2]>heap[0][:2]:heapq.heapreplace(heap,entry)
            if progress:progress((n+1)/max(len(coords),1),f'Target maps: {n+1}/{len(coords)} occupied blocks · {total:,} candidate peaks · {options.resolution:g} m analysis pixels')
        # Global, distance-based deduplication includes neighbours across tile boundaries.
        keep=[];bins={};sep=options.min_separation
        for _,_,c in sorted(heap,reverse=True):
            gx,gy=math.floor(c['x']/sep),math.floor(c['y']/sep)
            nearby=[p for dx in (-1,0,1) for dy in (-1,0,1) for p in bins.get((gx+dx,gy+dy),[])]
            if any(math.hypot(p['x']-c['x'],p['y']-c['y'])<sep for p in nearby):continue
            keep.append(c);bins.setdefault((gx,gy),[]).append(c)
        metadata=dict(id=run,created=utc_now(),options=asdict(options),state_key=cache.key,solution_created=(solution or {}).get('created','raw'),ids=ids,bbox=bbox,
            blocks=len(coords),peaks_found=total,saved=len(keep),truncated=total>options.max_candidates,
            interpretation='Candidates from all source observations at the stated map pixel size. No interpolation. Manual review and original-sounding resolution are required; no archaeological classification is inferred.')
        check_cancel(cancel)
        with project.db() as db:
            _schema(db);db.execute('INSERT INTO candidate_runs VALUES(?,?,?)',(run,metadata['created'],json.dumps(metadata)))
            db.executemany('INSERT OR REPLACE INTO target_candidates VALUES(?,?,?,?,?,?,?,?,?,?,?)',[(c['id'],run,c['x'],c['y'],c['z'],c['relief'],c['density'],c['swaths'],c['scatter'],'unreviewed',None) for c in keep])
        project.record('search_target_maps',metadata)
        return metadata


def candidate_rows(project,run=None,limit=1000,offset=0):
    with project.db() as db:
        _schema(db)
        if run is None:
            latest=db.execute('SELECT id FROM candidate_runs ORDER BY created DESC LIMIT 1').fetchone()
            if latest is None:return None,[]
            run=latest['id']
        info=db.execute('SELECT metadata FROM candidate_runs WHERE id=?',(run,)).fetchone()
        if info is None:return None,[]
        rows=[dict(r) for r in db.execute('SELECT * FROM target_candidates WHERE run=? ORDER BY relief DESC LIMIT ? OFFSET ?',(run,limit,offset))]
        return json.loads(info['metadata']),rows


def review_candidate(project,key,status,contact_id=None):
    if status not in ('unreviewed','reviewed','rejected','contact'):raise ValueError('Unsupported candidate status.')
    with project.lock(),project.db() as db:
        _schema(db)
        if not db.execute('SELECT 1 FROM target_candidates WHERE id=?',(key,)).fetchone():raise ValueError('Unknown candidate.')
        db.execute('UPDATE target_candidates SET status=?,contact_id=? WHERE id=?',(status,contact_id,key))
    project.record('review_target_candidate',dict(id=key,status=status,contact_id=contact_id))


def areas(project):
    with project.db() as db:
        _schema(db);return [dict(r) for r in db.execute('SELECT * FROM areas ORDER BY created')]


def save_area(project,name,bbox):
    if not name.strip() or len(bbox)!=4 or not np.isfinite(bbox).all() or bbox[2]<=bbox[0] or bbox[3]<=bbox[1]:raise ValueError('Give this area a name and valid map bounds.')
    key=uuid.uuid4().hex
    with project.lock(),project.db() as db:
        _schema(db);db.execute('INSERT INTO areas VALUES(?,?,?,?,?,?,?)',(key,name.strip(),*map(float,bbox),utc_now()))
    project.record('save_area',dict(id=key,name=name,bbox=list(bbox)));return key
