"""Offline geometry association for timestamped MIRA mcor and generic magnetometry CSV.

Research prototype. DOES NOT implement loop closure or PPS clock calibration.
Use exported optimized trajectory for post-loop-closure coordinates.
"""
import argparse, csv, json, math
from pathlib import Path
from geometry import PROFILES, Instrument, parse_time, interpolate_pose, channel_position


def load_poses(path):
    """Read live ArchaeoSLAM JSONL or optimized-pose CSV.

    CSV header: utc,x_m,y_m,z_m,yaw_deg
    JSONL: utc,x_m,y_m,z_m,yaw_deg (or yaw_rad).
    """
    path=Path(path)
    if path.suffix.lower()=='.csv':
        with path.open(encoding='utf-8-sig', newline='') as f:
            data=list(csv.DictReader(f))
    else:
        with path.open(encoding='utf-8-sig') as f:
            data=[json.loads(s) for s in f if s.strip()]
    out=[]
    for row in data:
        if 'yaw_rad' in row and row['yaw_rad'] not in (None,''):
            yaw=float(row['yaw_rad'])
        elif 'yaw_deg' in row and row['yaw_deg'] not in (None,''):
            yaw=math.radians(float(row['yaw_deg']))
        else:
            # Absence of a tested orientation is not an excuse for assuming forward bearing.
            continue
        out.append({'epoch_s':parse_time(row['utc']),
                    'x_m':float(row['x_m']),'y_m':float(row['y_m']),
                    'z_m':float(row['z_m']),'yaw_rad':yaw})
    out.sort(key=lambda r:r['epoch_s'])
    return out


def load_mcor(path):
    """Actual MIRA Controller .mcor documented GeoJSON PositionTime+TraceNumber.
    PositionTime is used here; coordinate geometry is retained separately by MIRA.
    """
    with open(path,encoding='utf-8-sig') as f: doc=json.load(f)
    if doc.get('type')!='FeatureCollection':
        raise ValueError('Expected GeoJSON FeatureCollection in .mcor')
    for feat in doc.get('features',[]):
        p=feat.get('properties',{})
        if 'TraceNumber' not in p or 'PositionTime' not in p:
            continue
        yield {'utc':p['PositionTime'], 'trace_id':p['TraceNumber'], 'channel':None,
               'value':None}


def load_magnetometry(path):
    """Generic CSV, not an assumed proprietary logger format.
    Accepts utc, sample_id, channel, value (channel is 1-based).
    """
    with open(path,encoding='utf-8-sig',newline='') as f:
        for r in csv.DictReader(f):
            yield {'utc':r['utc'], 'trace_id':r.get('sample_id',''),
                   'channel':int(r['channel'])-1, 'value':r.get('value','')}


def main():
    ap=argparse.ArgumentParser(description='Reproject survey samples onto a timestamped local SLAM trajectory')
    ap.add_argument('--instrument',choices=tuple(PROFILES),required=True)
    ap.add_argument('--poses',required=True,help='Live JSONL or optimized-pose CSV, UTC timestamps')
    src=ap.add_mutually_exclusive_group(required=True)
    src.add_argument('--mcor',help='MIRA Controller native swath .mcor GeoJSON')
    src.add_argument('--samples',help='Generic magnetometer CSV; fields utc,sample_id,channel,value')
    ap.add_argument('--out',required=True)
    ap.add_argument('--forward',type=float,required=True,help='Camera origin to instrument line, metres forward')
    ap.add_argument('--left',type=float,required=True,help='Camera origin to instrument centre, metres left')
    ap.add_argument('--up',type=float,default=0.,help='Camera origin to instrument measurement height, metres up')
    ap.add_argument('--max-gap',type=float,default=.5,help='Do not interpolate across pose gaps exceeding this many seconds')
    ap.add_argument('--timing-offset-ms',type=float,default=0.,help='Measured geophysics -> camera clock offset, ms; sign: add to sample UTC')
    args=ap.parse_args()
    cfg=PROFILES[args.instrument]
    cfg=Instrument(cfg.name,cfg.spacing_m,cfg.count,args.forward,args.left,args.up)
    poses=load_poses(args.poses)
    if not poses: raise RuntimeError('No poses with valid orientation; exported live pose must contain yaw')
    samples=load_mcor(args.mcor) if args.mcor else load_magnetometry(args.samples)
    produced=0; missing=0
    with open(args.out,'w',newline='',encoding='utf8') as f:
        w=csv.writer(f)
        w.writerow(['utc','trace_or_sample_id','instrument','channel_1based','x_local_m','y_local_m','z_local_m','value','quality'])
        for obs in samples:
            epoch=parse_time(obs['utc'])+args.timing_offset_ms*.001
            pose=interpolate_pose(poses,epoch,max_gap_s=args.max_gap)
            chs=range(cfg.count) if obs['channel'] is None else [obs['channel']]
            for ch in chs:
                if pose is None or not (0<=ch<cfg.count):
                    xyz=('','','');q='NO_INTERPOLATED_POSE';missing+=1
                else:
                    xyz=channel_position(pose['x_m'],pose['y_m'],pose['z_m'],pose['yaw_rad'],cfg,ch)
                    q='LOCAL_UNVALIDATED';produced+=1
                w.writerow([obs['utc'],obs['trace_id'],args.instrument,ch+1,*xyz,obs['value'],q])
    print(f'Export: {args.out}; coordinate rows: {produced}; missing: {missing}')
    print('NOTE: LOCAL metric positions only; no absolute georeferencing, hardware clock calibration or production 6DoF corrections.')

if __name__=='__main__':main()
