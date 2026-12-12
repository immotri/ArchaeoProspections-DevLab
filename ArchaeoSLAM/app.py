"""ArchaeoSLAM 0.3 research field console.
Windows/CF-33 friendly; standard-library HTTP dashboard.
Optional T265 SDK, optional OpenCV image archiving, NumPy/SciPy for optimization.
NO 2cm or 25cm accuracy guarantee. No raw PPS hardware timestamping yet.
"""
import argparse,csv,datetime,json,math,os,socket,threading,time,sys
from collections import deque
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
import numpy as np
from archaeoslam.nmea import parse_gga
from archaeoslam.geo import enu,enu_to_geodetic
from archaeoslam.align import fit_alignment,transform
from archaeoslam.graph import graph_optimize,interpolate_corrections
from geometry import PROFILES

ROOT=Path(__file__).resolve().parent
UTC=lambda:datetime.datetime.now(datetime.timezone.utc).isoformat(timespec='milliseconds')

def heading_t265(q):
    # T265 right-handed world: x right, y up, z backward. Prototype map x, -z.
    qx,qy,qz,qw=q
    fx=-2*(qx*qz+qw*qy)
    fz=-(1-2*(qx*qx+qy*qy))
    return math.atan2(-fz,fx)

class FieldSystem:
    def __init__(self,args):
        self.args=args;self.lock=threading.RLock()
        self.mode=args.mode;self.instrument='mira10'
        self.poses=[];self.pairs=deque(maxlen=180)
        self.gnss=None;self.gnss0=None;self.gnss_age=None
        self.alignment=None;self.optimized=None;self.loop_pairs=[]
        self.stations={};self.pending_station=None;self.camera_status='WAITING'
        self.message='Starting';self.last_vision=None;self.last_pose_utc=None
        self.recording=False;self.session=None;self.camera_archive=None
        self.last_loop_result=None;self.frame_count=0
        self.vision_archiving='OFF'
        self.last_gnss_seq=0
        self.last_preview_sample=0.0
        self.raw_poses_recorded=0
        self.encoder=None;self.encoder_events=0
    def state(self):
        with self.lock:
            raw=self.poses[-2200::max(1,len(self.poses[-2200:])//1000)]
            opt=self.optimized
            data={'mode':self.mode,'instrument':self.instrument,'tracking':self.camera_status,
                  'recording':self.recording,'session':str(self.session) if self.session else None,
                  'count':len(self.poses),'raw_poses_recorded':self.raw_poses_recorded,'loop_count':len(self.loop_pairs),'station_count':len(self.stations),
                  'message':self.message,'vision_archiving':self.vision_archiving,
                  'gnss':self.gnss,'geo_origin':self.gnss0,'last_loop_result':self.last_loop_result,
                  'pending_station':self.pending_station,'frame_count':self.frame_count,
                  'absolute_accuracy':'UNVALIDATED',
                  'alignment':None if self.alignment is None else {'rmse_m':round(self.alignment['rmse'],3),'n':self.alignment['count']},
                  'trace_positions':'NOT SYNCHRONIZED',
                  'encoder':self.encoder,'encoder_events':self.encoder_events,
                  'track':[[round(p['x'],3),round(p['y'],3),round(math.degrees(p['yaw']),1)] for p in raw]}
            if self.poses:
                p=self.poses[-1];x,y=p['x'],p['y'];yaw=p['yaw']
                data['current_local']=[round(x,3),round(y,3),round(p['z'],3)]
                data['yaw_deg']=round(math.degrees(yaw),1)
                if self.alignment and self.gnss0:
                    e,n,_=transform(self.alignment,x,y,yaw)
                    lat,lon,_=enu_to_geodetic(e,n,0,*self.gnss0)
                    data['current_global']={'east_m':round(e,3),'north_m':round(n,3),
                                            'lat':round(lat,9),'lon':round(lon,9),
                                            'status':'EXPERIMENTAL ALIGNMENT — NOT SURVEY-GRADE'}
                    data['track_aligned']=[[round(transform(self.alignment,t['x'],t['y'])[0],3),
                                             round(transform(self.alignment,t['x'],t['y'])[1],3)] for t in raw]
                else:data['current_global']=None;data['track_aligned']=[]
            else:data['current_local']=None;data['current_global']=None;data['yaw_deg']=None;data['track_aligned']=[]
            if opt is not None:
                data['track_optimized']=[[round(x,3),round(y,3)] for x,y,_ in opt[-2200::max(1,len(opt[-2200:])//1000)]]
            else:data['track_optimized']=[]
            return data
    def pose(self,x,y,z,yaw,tracking='TRACKING',camera_time_ms=None,host_recv=None):
        utc=host_recv or UTC()
        if not all(map(math.isfinite,[x,y,z,yaw])):return
        with self.lock:
            p={'utc':utc,'x':float(x),'y':float(y),'z':float(z),'yaw':float(yaw),
               'tracking':tracking,'camera_timestamp_ms':camera_time_ms,
               'gnss_seq':self.last_gnss_seq}
            # Keep the full-rate unaltered stream on disk. Working pose graph and
            # GUI retain a lower-rate representation (nominally 10 Hz) to avoid
            # enormous in-memory graphs during field surveys.
            self.raw_poses_recorded+=1
            if self.recording:self._log('pose',p)
            self.camera_status=tracking;self.last_pose_utc=utc
            tnow=time.monotonic()
            if tnow-self.last_preview_sample<0.09:return
            self.last_preview_sample=tnow
            self.poses.append(p)
            if len(self.poses)>120000:
                self.message='Working pose buffer reached 120000: start a new session before longer recording'
            if self.gnss and self.gnss['quality']==4 and self.gnss0:
                # Using receive timestamps only; high-rate timing alignment MUST be calibrated.
                age=time.monotonic()-self.gnss_age
                if age<0.28 and tracking not in ('LOST','OFFLINE'):
                    e,n,_=enu(self.gnss['lat'],self.gnss['lon'],self.gnss['ellipsoid_height_m'],*self.gnss0)
                    self.pairs.append((x,y,e,n))
                    if len(self.pairs)%8==0:
                        maybe=fit_alignment(list(self.pairs))
                        if maybe:self.alignment=maybe
    def gnss_fix(self,fix,receiver='RS3'):
        with self.lock:
            fix['receiver']=receiver
            self.gnss=fix;self.gnss_age=time.monotonic();self.last_gnss_seq+=1
            if fix['quality']==4 and self.gnss0 is None:
                self.gnss0=(fix['lat'],fix['lon'],fix['ellipsoid_height_m'])
            if self.recording:self._log('gga',fix)
    def encoder_event(self,record):
        # Encoder event pass-through only. No tick-to-metre calibration or wheel fusion yet.
        with self.lock:
            self.encoder=record
            self.encoder_events+=1
            if self.recording:self._log('encoder',record)
    def _log(self,kind,data):
        try:
            fn=str(self.session)+'.jsonl'
            with open(fn,'a',encoding='utf8') as f:f.write(json.dumps({'event':kind,**data},allow_nan=False)+'\n')
        except Exception as e:self.message='DATA LOG ERROR: '+str(e)
    def start(self):
        with self.lock:
            if self.recording:return 'Already recording'
            sess=ROOT/'sessions';sess.mkdir(exist_ok=True)
            self.session=sess/('survey_'+datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%d_%H%M%S'))
            self.recording=True
            self._log('config',{'mode':self.mode,'instrument':self.instrument,'version':'0.3.0',
                                'warning':'UNVALIDATED timestamps, lever arms, orientation and accuracy'})
            if self.args.save_images and self.mode=='t265':
                try:
                    from archaeoslam.vision import CameraArchive
                    self.camera_archive=CameraArchive(str(self.session)+'_images')
                    self.vision_archiving='ON, sampled infrared camera frames'
                except Exception as e:self.message='Camera archive unavailable: '+str(e)
            return f'Recording: {self.session.name}'
    def stop(self):
        with self.lock:
            self.recording=False;self.camera_archive=None;self.vision_archiving='OFF'
            return 'Recording stopped; session files preserved'
    def mark_station(self):
        with self.lock:
            if not self.poses:return 'No camera poses yet'
            ident='S'+str(len(self.stations)+1)
            self.stations[ident]=len(self.poses)-1
            self.pending_station=ident
            if self.recording:self._log('station_mark',{'id':ident,'pose_index':self.stations[ident],'utc':UTC()})
            return 'Marked reference station '+ident+'. Physically return to SAME rig reference point, then select Close loop.'
    def close_station(self):
        with self.lock:
            if not self.poses or not self.pending_station:return 'Mark a station first'
            idx=self.stations[self.pending_station];j=len(self.poses)-1
            if j-idx<20:return 'Move away and return before closing a loop (≥20 poses)'
            # Refuse to assume that proximity of estimated odometry is sufficient evidence.
            self.loop_pairs.append((idx,j))
            if self.recording:self._log('confirmed_same_station',{'station':self.pending_station,
                                    'first_index':idx,'second_index':j,'utc':UTC(),
                                    'assumption':'Operator confirms same physical rig reference point'})
            self.pending_station=None
            return f'Confirmed physically revisited station; {len(self.loop_pairs)} loop constraint(s). Use Optimize.'
    def optimize(self):
        with self.lock:
            if not self.loop_pairs:return 'No confirmed loop closures yet'
            if len(self.poses)<3:return 'Not enough poses'
            # Select original indices with max 400 nodes, ensuring loop indices retained
            mandatory=set([0,len(self.poses)-1])
            for i,j in self.loop_pairs:mandatory.update((i,j))
            if len(mandatory)>400:return 'Too many operator loop endpoints for prototype optimizer'
            grid=set(np.linspace(0,len(self.poses)-1,min(350,len(self.poses)),dtype=int).tolist())
            indices=sorted(grid|mandatory)
            if len(indices)>400:
                extras=sorted(grid-mandatory)
                keep=400-len(mandatory)
                grid=set(np.array(extras,dtype=int)[np.linspace(0,len(extras)-1,max(0,keep),dtype=int)].tolist()) if keep else set()
                indices=sorted(grid|mandatory)
            idxmap={j:i for i,j in enumerate(indices)}
            loops=[(idxmap[i],idxmap[j]) for i,j in self.loop_pairs]
            poses=np.asarray([[p['x'],p['y'],p['yaw']] for p in self.poses],float)
            try:
                corrected,report=graph_optimize(poses[indices],loops)
                self.optimized=interpolate_corrections(poses,indices,corrected)
                self.last_loop_result=report
                self._write_optimized()
                return f'Optimized {len(indices)} pose-graph nodes; {len(loops)} verified same-station constraints.'
            except Exception as e:
                self.message='OPTIMIZER ERROR '+str(e);return self.message
    def _write_optimized(self):
        output=(str(self.session)+'_optimized.csv') if self.session else str(ROOT/'optimized_preview.csv')
        with open(output,'w',newline='',encoding='utf8') as f:
            writer=csv.writer(f)
            writer.writerow(['utc','x_m','y_m','z_m','yaw_deg','position_reference','camera_timestamp_ms'])
            for p,o in zip(self.poses,self.optimized):
                writer.writerow([p['utc'],f'{o[0]:.8f}',f'{o[1]:.8f}',f'{p["z"]:.8f}',
                                 f'{math.degrees(o[2]):.7f}','LOCAL_LOOP_OPTIMIZED_NOT_GEOREFERENCED',
                                 p.get('camera_timestamp_ms')])
    def change_instrument(self,v):
        with self.lock:
            if v not in PROFILES:return 'Unknown instrument'
            self.instrument=v
            if self.recording:self._log('instrument',{'instrument':v,'utc':UTC()})
            return 'Instrument '+v

SYSTEM=None

def gga_tcp_worker(address):
    host,port=address.rsplit(':',1)
    while True:
        try:
            with socket.create_connection((host,int(port)),timeout=5) as sock:
                sock.settimeout(15)
                SYSTEM.message='NMEA TCP connected to '+address
                with sock.makefile('r',encoding='ascii',errors='replace') as stream:
                    for line in stream:
                        fix=parse_gga(line)
                        if fix:SYSTEM.gnss_fix(fix)
        except Exception as exc:
            SYSTEM.message='NMEA TCP reconnecting: '+str(exc)
            time.sleep(3)

def gga_udp_worker(port):
    sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);sock.bind(('127.0.0.1',int(port)))
    SYSTEM.message='NMEA UDP listener on localhost:'+str(port)
    while True:
        data,_=sock.recvfrom(4096)
        for line in data.decode('ascii',errors='replace').splitlines():
            fix=parse_gga(line)
            if fix:SYSTEM.gnss_fix(fix)

def simulate():
    # Synthetic per-row swaths; camera track slowly develops drift, with a return.
    t=0
    while True:
        t+=0.055
        row=int(t//12)%6
        u=(t%12)/12
        x=22*(u if row%2==0 else 1-u)
        y=row*1.2+0.025*t
        angle=0 if row%2==0 else math.pi
        SYSTEM.pose(x+0.004*t,y,0,angle,'SIMULATED')
        if int(t*10)%9==0:
            # Synthetic GNSS: local east/north well-defined baseline for interface testing.
            lat=48.2200+(y/111150);lon=16.3500+x/(111150*math.cos(math.radians(48.22)))
            SYSTEM.gnss_fix({'lat':lat,'lon':lon,'quality':4,'satellites':19,'hdop':0.7,
                             'altitude_m':187.,'ellipsoid_height_m':231.,'geoid_separation_m':44.,
                             'nmea_utc':'','recv_utc':UTC()},'SIMULATED')
        time.sleep(0.11)

def t265():
    try:
        import pyrealsense2 as rs
        config=rs.config();config.enable_stream(rs.stream.pose)
        if SYSTEM.args.save_images:
            config.enable_stream(rs.stream.fisheye,1)
        pipeline=rs.pipeline();pipeline.start(config)
        SYSTEM.message='T265 connected. Validate device axes and camera clock before survey.'
        last_image=0.0
        while True:
            frames=pipeline.wait_for_frames(timeout_ms=5000)
            recv=UTC()
            pose=frames.get_pose_frame()
            if pose:
                pd=pose.get_pose_data();tr=pd.translation;q=pd.rotation
                heading=heading_t265((q.x,q.y,q.z,q.w))
                status='TRACKING' if int(pd.tracker_confidence)>=2 else 'LOW CONFIDENCE'
                SYSTEM.pose(float(tr.x),-float(tr.z),float(tr.y),heading,status,pose.get_timestamp(),recv)
            if SYSTEM.camera_archive is not None and time.monotonic()-last_image>0.5:
                f=frames.get_fisheye_frame(1)
                if f:
                    try:
                        import numpy as np
                        im=np.asanyarray(f.get_data())
                        SYSTEM.camera_archive.add(im,float(f.get_timestamp()),recv)
                        SYSTEM.frame_count+=1;last_image=time.monotonic()
                    except Exception as exc:SYSTEM.message='Image archive error: '+str(exc)
    except Exception as exc:
        SYSTEM.camera_status='OFFLINE';SYSTEM.message='T265 error: '+repr(exc)

def encoder_udp_worker(port):
    """JSON event from future MIRA Controller/SyncBox plugin.
    E.g. {"left_ticks":1204,"right_ticks":1201,"trace_id":704,"utc":"..."}
    Input is RECORD-ONLY: no odometry fusion has yet been validated.
    """
    sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);sock.bind(('127.0.0.1',int(port)))
    while True:
        msg,_=sock.recvfrom(4096)
        try:
            d=json.loads(msg)
            if 'left_ticks' in d and 'right_ticks' in d:
                event={'left_ticks':int(d['left_ticks']),'right_ticks':int(d['right_ticks']),
                       'trace_id':d.get('trace_id'),'device_utc':d.get('utc'),
                       'host_receive_utc':UTC()}
                SYSTEM.encoder_event(event)
        except (ValueError,TypeError):pass

def pose_udp_worker(port):
    """Optional provider input: JSON line/datagram in local metres and radian yaw.
    Can be driven by ROS/RTAB-Map bridge AFTER camera/clock frame calibration.
    """
    sock=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);sock.bind(('127.0.0.1',int(port)))
    while True:
        msg,_=sock.recvfrom(4096)
        try:
            d=json.loads(msg)
            if d.get('type')=='pose':
                SYSTEM.pose(float(d['x_m']),float(d['y_m']),float(d.get('z_m',0)),
                            float(d['yaw_rad']),str(d.get('tracking','EXTERNAL')),
                            d.get('camera_timestamp_ms'),d.get('utc') or UTC())
        except (KeyError,TypeError,ValueError):pass

HTML=Path(__file__).with_name('dashboard.html').read_text(encoding='utf8')
class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path=urlparse(self.path).path
        if path=='/': data=HTML.encode('utf8');typ='text/html; charset=utf-8'
        elif path=='/api/state': data=json.dumps(SYSTEM.state()).encode();typ='application/json'
        else:self.send_error(404);return
        self.send_response(200);self.send_header('Content-Type',typ)
        self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(data)))
        self.end_headers();self.wfile.write(data)
    def do_POST(self):
        path=urlparse(self.path).path
        if path=='/api/start':result=SYSTEM.start()
        elif path=='/api/stop':result=SYSTEM.stop()
        elif path=='/api/station':result=SYSTEM.mark_station()
        elif path=='/api/close':result=SYSTEM.close_station()
        elif path=='/api/optimize':result=SYSTEM.optimize()
        elif path.startswith('/api/instrument/'):
            result=SYSTEM.change_instrument(path.rsplit('/',1)[-1])
        else:self.send_error(404);return
        data=json.dumps({'message':result}).encode()
        self.send_response(200);self.send_header('Content-Type','application/json')
        self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
    def log_message(self,*a):pass

def main():
    global SYSTEM
    parser=argparse.ArgumentParser(description='ArchaeoSLAM v0.3 experimental research instrument monitor')
    parser.add_argument('--mode',choices=['demo','t265','external'],default='demo')
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--bind',default='127.0.0.1',help='Localhost default; network binding exposes controls without authentication')
    parser.add_argument('--gnss-tcp',default=None,help='Example 192.168.1.40:9001; actual Emlid IP and port differ')
    parser.add_argument('--gnss-udp',type=int,default=None,help='Localhost NMEA input')
    parser.add_argument('--external-pose-udp',type=int,default=9989,help='Optional pre-calibrated external SLAM poses')
    parser.add_argument('--encoder-udp',type=int,default=None,help='JSON wheel counts/trace events; logging only')
    parser.add_argument('--save-images',action='store_true',help='Store sampled T265 fisheye images and ORB landmarks when recording')
    args=parser.parse_args();SYSTEM=FieldSystem(args)
    if args.gnss_tcp:threading.Thread(target=gga_tcp_worker,args=(args.gnss_tcp,),daemon=True).start()
    if args.gnss_udp:threading.Thread(target=gga_udp_worker,args=(args.gnss_udp,),daemon=True).start()
    if args.encoder_udp:threading.Thread(target=encoder_udp_worker,args=(args.encoder_udp,),daemon=True).start()
    if args.mode=='demo':threading.Thread(target=simulate,daemon=True).start()
    if args.mode=='t265':threading.Thread(target=t265,daemon=True).start()
    if args.mode=='external':threading.Thread(target=pose_udp_worker,args=(args.external_pose_udp,),daemon=True).start()
    print('ArchaeoSLAM 0.3 at http://localhost:%d (mode=%s)'%(args.port,args.mode))
    print('WARNING: LOCAL / UNVALIDATED. GNSS alignment uses host arrival times. Not 2 cm positioning.')
    ThreadingHTTPServer((args.bind,args.port),Handler).serve_forever()
if __name__=='__main__':main()
