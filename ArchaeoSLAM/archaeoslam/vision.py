"""Stores sampled camera imagery and ORB keypoints for future dense/visual SLAM.
Scene similarity is *not* accepted as metric loop closure without 3D geometry.
"""
from pathlib import Path
from datetime import datetime,timezone
import json

class CameraArchive:
    def __init__(self,root):
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        self.count=0;self.orb=None
    def add(self,img,source_time_ms,host_time_utc):
        import cv2,numpy as np
        if self.orb is None:self.orb=cv2.ORB_create(nfeatures=1800)
        points,descriptors=self.orb.detectAndCompute(img,None)
        stem=f'frame_{self.count:06d}';self.count+=1
        cv2.imwrite(str(self.root/(stem+'.png')),img)
        np.savez_compressed(str(self.root/(stem+'.npz')),
                            xy=np.asarray([kp.pt for kp in points],dtype=np.float32).reshape(-1,2),
                            descriptors=(descriptors if descriptors is not None else np.zeros((0,32),np.uint8)))
        record={'index':self.count-1,'image':stem+'.png','features':stem+'.npz',
                'host_receive_utc':host_time_utc,'camera_timestamp_ms':source_time_ms,
                'orb_features':len(points)}
        with (self.root/'frames.jsonl').open('a',encoding='utf8') as f:f.write(json.dumps(record)+'\n')
        return record
