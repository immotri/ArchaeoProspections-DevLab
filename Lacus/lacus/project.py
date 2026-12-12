from __future__ import annotations

import contextlib
import json
import math
import os
from pathlib import Path
import sqlite3
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
import numpy as np
from pyproj import CRS,Transformer


POINT_DTYPE = np.dtype([('x','<f8'), ('y','<f8'), ('z','<f8'),
                        ('intensity','<f4'), ('flag','u1'), ('rejected','?'),
                        ('index','<u8'), ('time','<f8'), ('angle','<f4')])
CELL_DTYPE = np.dtype([('key','<i4'), ('n','<u8'), ('z','<f8'),
                       ('rms','<f4'), ('sx','<f4'), ('sy','<f4'), ('fit','?')])


class Cancelled(RuntimeError):
    pass


def check_cancel(cancel=None):
    if cancel is not None and cancel.is_set():
        raise Cancelled('Operation cancelled; existing completed swaths remain available.')


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def atomic_json(path: Path, value):
    path = Path(path)
    temp = path.with_name(path.name + '.tmp')
    with temp.open('w', encoding='utf-8') as f:
        json.dump(value, f, indent=2, allow_nan=False)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp, path)


@dataclass(frozen=True)
class Config:
    name: str = 'Lake survey'
    crs: str = 'EPSG:32633'
    vertical_datum: str = 'UNSPECIFIED — set before scientific use'
    tile_size: float = 128.0
    qc_cell: float = 2.0
    chunk_points: int = 250_000
    memory_budget_mb: int = 512
    display_points: int = 100_000
    schema: int = 2

    def validate(self):
        crs = CRS(self.crs)
        if not crs.is_projected or any(abs(a.unit_conversion_factor - 1) > 1e-9
                                       for a in crs.axis_info[:2]):
            raise ValueError('Use a projected horizontal CRS in metres. Reproject inputs first.')
        ratio = self.tile_size / self.qc_cell
        if (not math.isfinite(ratio) or self.qc_cell <= 0 or ratio < 4
                or ratio > 512 or not math.isclose(ratio, round(ratio))
                or (int(round(ratio)) & (int(round(ratio))-1))):
            raise ValueError('tile_size / qc_cell must be a power of two between 4 and 512.')
        if not 1_000 <= self.chunk_points <= 2_000_000:
            raise ValueError('chunk_points must be between 1,000 and 2,000,000.')
        if not 64<=self.memory_budget_mb<=65536 or self.chunk_points*POINT_DTYPE.itemsize*12>self.memory_budget_mb*1024**2:
            raise ValueError('Chunk working-array estimate exceeds the configured memory budget; lower chunk_points or raise memory_budget_mb.')
        if not 1000<=self.display_points<=500000:
            raise ValueError('Display point budget must be between 1,000 and 500,000.')
        if self.schema != 2:
            raise ValueError('Unsupported project schema.')


class Project:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.config = Config(**json.loads((self.root / 'project.json').read_text('utf-8')))
        self.config.validate()
        if not (self.root / 'catalog.sqlite').exists():
            raise ValueError('Project catalogue is missing.')

    @classmethod
    def create(cls, root, config=None):
        config = config or Config()
        config.validate()
        root = Path(root).resolve()
        if root.exists() and any(root.iterdir()):
            raise ValueError('Choose an empty folder for a new project.')
        root.mkdir(parents=True, exist_ok=True)
        for sub in ('raw', 'cells', 'reports', 'opals', 'headers'):
            (root / sub).mkdir()
        atomic_json(root / 'project.json', asdict(config))
        with sqlite3.connect(root / 'catalog.sqlite') as db:
            db.executescript('''
            PRAGMA journal_mode=WAL;
            CREATE TABLE swaths (
              id INTEGER PRIMARY KEY, name TEXT, source TEXT, source_size INTEGER,
              source_mtime INTEGER, selector INTEGER, options TEXT, status TEXT,
              n INTEGER DEFAULT 0, xmin REAL, ymin REAL, xmax REAL, ymax REAL,
              zmin REAL, zmax REAL, metadata TEXT, created TEXT);
            CREATE TABLE tiles (
              sid INTEGER, tx INTEGER, ty INTEGER, n INTEGER,
              PRIMARY KEY(sid,tx,ty));
            CREATE INDEX tiles_location ON tiles(tx,ty);
            CREATE TABLE contacts (
              id TEXT PRIMARY KEY, sid INTEGER, point_index INTEGER,
              x REAL,y REAL,z REAL,interpretation TEXT,confidence TEXT,notes TEXT,
              dimensions TEXT,reviewer TEXT,created TEXT,view TEXT,
              solution_id TEXT,needs_review INTEGER DEFAULT 0);
            CREATE TABLE exclusions(id INTEGER PRIMARY KEY,xmin REAL,ymin REAL,xmax REAL,ymax REAL);
            CREATE TABLE history(id INTEGER PRIMARY KEY,created TEXT,action TEXT,details TEXT);
            ''')
        return cls(root)

    @contextlib.contextmanager
    def db(self):
        db = sqlite3.connect(self.root / 'catalog.sqlite', timeout=30)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @contextlib.contextmanager
    def lock(self):
        """Advisory process lock; released by the OS even after a crash."""
        file = (self.root / 'writer.lock').open('a+b')
        try:
            file.seek(0)
            if file.read(1) == b'':
                file.write(b'0')
                file.flush()
            file.seek(0)
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as e:
                raise RuntimeError('Another operation has this project open for writing.') from e
            try:
                yield
            finally:
                file.seek(0)
                if os.name == 'nt':
                    msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(file, fcntl.LOCK_UN)
        finally:
            file.close()

    def swaths(self, complete=True):
        with self.db() as db:
            return [dict(r) for r in db.execute(
                'SELECT * FROM swaths' + (" WHERE status='complete'" if complete else '') +
                ' ORDER BY id')]

    def tile_rows(self, bbox=None, ids=None):
        sql = "SELECT t.* FROM tiles t JOIN swaths s ON s.id=t.sid WHERE s.status='complete'"
        args = []
        if bbox is not None:
            size = self.config.tile_size
            sql += ' AND tx BETWEEN ? AND ? AND ty BETWEEN ? AND ?'
            args += [math.floor(bbox[0]/size), math.floor(bbox[2]/size),
                     math.floor(bbox[1]/size), math.floor(bbox[3]/size)]
        if ids is not None:
            if not ids:
                return []
            sql += ' AND t.sid IN (' + ','.join('?' for _ in ids) + ')'
            args += list(ids)
        sql += ' ORDER BY tx,ty,sid'
        with self.db() as db:
            return [dict(r) for r in db.execute(sql, args)]

    def bounds(self, ids=None):
        swaths = [s for s in self.swaths() if ids is None or s['id'] in ids]
        if not swaths:
            return None
        return (min(s['xmin'] for s in swaths), min(s['ymin'] for s in swaths),
                max(s['xmax'] for s in swaths), max(s['ymax'] for s in swaths))

    def coordinate_diagnostics(self):
        """Review flags only; geographic plausibility never proves a source CRS."""
        swaths=self.swaths();result={s['id']:[] for s in swaths}
        if not swaths:return result
        reference=CRS(self.config.crs);area=reference.area_of_use
        transformer=Transformer.from_crs(reference,4326,always_xy=True)
        centers=np.array([[(s['xmin']+s['xmax'])/2,(s['ymin']+s['ymax'])/2] for s in swaths])
        spans=np.array([math.hypot(s['xmax']-s['xmin'],s['ymax']-s['ymin']) for s in swaths])
        for i,s in enumerate(swaths):
            lon,lat=transformer.transform(*centers[i],errcheck=False)
            if not math.isfinite(lon) or not math.isfinite(lat) or abs(lat)>90:
                result[s['id']].append('Coordinates cannot be mapped to a plausible geographic position; inspect source CRS, units and axis order.')
            elif area and (lat<area.south or lat>area.north or (area.west<=area.east and not area.west<=lon<=area.east)):
                result[s['id']].append('Source centre falls outside the project CRS area of use; verify its reference and coordinate operation.')
            if len(swaths)>=3:
                distance=np.linalg.norm(centers-centers[i],axis=1);distance[i]=np.inf
                if np.min(distance)>max(2000.,10*float(np.median(spans))):
                    result[s['id']].append('Source is far from the other survey lines; inspect projection/reference or confirm a separate survey area.')
                if spans[i]>max(10000.,10*float(np.median(spans))):
                    result[s['id']].append('Source extent is unusually large; inspect units, mixed coordinates or confirm a long cross-line.')
        return result

    def raw_path(self, sid, tx, ty):
        return self.root / 'raw' / str(sid) / f'{tx}_{ty}.bin'

    def cell_path(self, sid, tx, ty, level=0):
        return self.root / 'cells' / str(sid) / f'{tx}_{ty}_L{level}.npy'

    def cells(self, row, level=0):
        return np.load(self.cell_path(row['sid'],row['tx'],row['ty'],level),
                       mmap_mode='r', allow_pickle=False)

    def cell_xy(self, row, cells, level=0):
        cell = self.config.qc_cell * 2**level
        side = round(self.config.tile_size / cell)
        return ((cells['key'] % side + .5)*cell + row['tx']*self.config.tile_size,
                (cells['key'] // side + .5)*cell + row['ty']*self.config.tile_size)

    def active_solution(self):
        path = self.root / 'active_solution.json'
        return json.loads(path.read_text('utf-8')) if path.exists() else None

    def activate(self, solution):
        with self.lock():
            if not solution.get('safe_to_apply'):
                raise ValueError('Solution failed safeguards; inspect its report.')
            if solution['swath_ids'] != [s['id'] for s in self.swaths()]:
                raise ValueError('Project swaths changed. Recompute the solution.')
            if solution['project_root'] != str(self.root):
                raise ValueError('Solution belongs to another project path. Recompute after moving it.')
            if solution.get('excluded_patches',[])!=self.exclusions():
                raise ValueError('Estimation exclusions changed. Recompute the solution before activation.')
            atomic_json(self.root / 'active_solution.json', solution)
            with self.db() as db:
                db.execute('UPDATE contacts SET needs_review=1')
            self.record('activate_adjustment',{'created':solution['created']})

    def deactivate(self):
        with self.lock():
            path=self.root/'active_solution.json'
            if path.exists():
                path.unlink()
            with self.db() as db:
                db.execute('UPDATE contacts SET needs_review=1')
            self.record('restore_original',{})

    def record(self, action, details):
        with self.db() as db:
            db.execute('INSERT INTO history(created,action,details) VALUES(?,?,?)',
                       (utc_now(),action,json.dumps(details)))

    def record_output(self,kind,path,parameters=None):
        path=Path(path).resolve();stat=path.stat()
        self.record('export_output',dict(kind=kind,path=str(path),bytes=stat.st_size,mtime_ns=stat.st_mtime_ns,parameters=parameters or {}))

    def exclusions(self):
        with self.db() as db:
            return [dict(r) for r in db.execute('SELECT * FROM exclusions')]

    def add_exclusion(self,bbox):
        if len(bbox)!=4 or not all(math.isfinite(float(v)) for v in bbox) or bbox[2]<=bbox[0] or bbox[3]<=bbox[1]:
            raise ValueError('Exclusion must have finite, ordered bounds.')
        with self.lock(),self.db() as db:
            db.execute('INSERT INTO exclusions(xmin,ymin,xmax,ymax) VALUES(?,?,?,?)',tuple(bbox))
        self.record('exclude_estimation_patch',list(bbox))

    def remove_swaths(self,ids):
        """Remove from the active survey; retain original snapshots/cache for undo."""
        ids=sorted(set(map(int,ids)))
        if not ids:return
        with self.lock(),self.db() as db:
            active={r['id'] for r in db.execute("SELECT id FROM swaths WHERE status='complete'")}
            if not set(ids)<=active:raise ValueError('Select active swaths to remove.')
            db.executemany("UPDATE swaths SET status='removed' WHERE id=?",[(sid,) for sid in ids])
            db.execute('UPDATE contacts SET needs_review=1')
            path=self.root/'active_solution.json'
            if path.exists():path.replace(self.root/'reports'/('removed_swaths_'+utc_now().replace(':','-')+'.json'))
        self.record('remove_swaths',dict(ids=ids,policy='Original sources and cached observations retained for restoration.'))

    def restore_swaths(self,ids):
        ids=sorted(set(map(int,ids)))
        with self.lock(),self.db() as db:
            candidates={r['id']:dict(r) for r in db.execute("SELECT * FROM swaths WHERE status='removed'")}
            if not set(ids)<=set(candidates):raise ValueError('Select removed swaths to restore.')
            active=[dict(r) for r in db.execute("SELECT * FROM swaths WHERE status='complete'")]
            for sid in ids:
                candidate=candidates[sid];digest=json.loads(candidate['metadata']).get('sha256')
                if any(json.loads(a['metadata']).get('sha256')==digest and a['selector']==candidate['selector'] for a in active):
                    raise ValueError('An equivalent source group is already active; restoring would duplicate it.')
            db.executemany("UPDATE swaths SET status='complete' WHERE id=?",[(sid,) for sid in ids]);db.execute('UPDATE contacts SET needs_review=1')
            path=self.root/'active_solution.json'
            if path.exists():path.replace(self.root/'reports'/('restored_swaths_'+utc_now().replace(':','-')+'.json'))
        self.record('restore_swaths',dict(ids=ids))

    def undo_coordinate_repair(self):
        with self.lock(),self.db() as db:
            undone={json.loads(r[0])['history_id'] for r in db.execute("SELECT details FROM history WHERE action='undo_coordinate_repair'")}
            event=next((dict(r) for r in db.execute("SELECT * FROM history WHERE action='replace_source' ORDER BY id DESC") if r['id'] not in undone),None)
            if event is None:raise ValueError('There is no coordinate repair to undo.')
            details=json.loads(event['details']);new=details['swath_ids'];old=details['replaced']
            current={r['id']:r['status'] for r in db.execute('SELECT id,status FROM swaths')}
            if not all(current.get(sid)=='complete' for sid in new) or not all(current.get(sid)=='superseded' for sid in old):raise ValueError('Later edits changed the affected source groups; restore them explicitly before undoing this repair.')
            db.executemany("UPDATE swaths SET status='superseded' WHERE id=?",[(sid,) for sid in new]);db.executemany("UPDATE swaths SET status='complete' WHERE id=?",[(sid,) for sid in old]);db.execute('UPDATE contacts SET needs_review=1')
            active=self.root/'active_solution.json'
            if active.exists():active.replace(self.root/'reports'/('undo_repair_'+utc_now().replace(':','-')+'.json'))
            payload=dict(history_id=event['id'],restored=old,superseded=new)
            db.execute('INSERT INTO history(created,action,details) VALUES(?,?,?)',(utc_now(),'undo_coordinate_repair',json.dumps(payload)))
        return payload


def correction(solution, sid, x, y):
    if not solution:
        return np.zeros_like(x, dtype=np.float64)
    if solution.get('model')=='quadratic':
        raise ValueError('Quadratic correction requires original sonar attributes; use point_correction rather than XY-only evaluation.')
    p = solution.get('corrections',{}).get(str(sid))
    if not p:
        return np.zeros_like(x, dtype=np.float64)
    return p['bias'] + p['sx']*(x-p['x0']) + p['sy']*(y-p['y0'])
