"""Conservative weighted 2D rigid alignment of VIO map to GNSS ENU.
Uses successive matched host-receipt timestamps ONLY as an unverified approximation.
"""
import math
from collections import deque
import numpy as np

def fit_alignment(pairs, min_baseline_m=4, max_rmse_m=0.4):
    """pairs list of (local_x,local_y,east,north), geometry must span > 4m.
    Returns alignment or None; no false accuracy estimates.
    """
    if len(pairs)<5:return None
    a=np.asarray(pairs,dtype=float)
    p,q=a[:,:2],a[:,2:]
    if np.ptp(p,axis=0).max()<min_baseline_m:return None
    def fit(p,q):
        pc=p.mean(axis=0);qc=q.mean(axis=0)
        u,s,vt=np.linalg.svd((p-pc).T@(q-qc))
        d=np.linalg.det(u@vt)
        R=u@np.diag([1,d])@vt
        # p@R -> q, equivalent to world column R.T @ vector
        t=qc-pc@R
        pred=p@R+t
        err=np.linalg.norm(pred-q,axis=1)
        return R,t,err
    r,t,err=fit(p,q)
    # Coarse outlier suppression, not a formal robust estimator.
    mask=err<max(0.18, 2.5*np.median(err)+0.07)
    if mask.sum()>=5 and mask.sum()>=0.7*len(mask):
        r,t,err=fit(p[mask],q[mask])
    rmse=float(np.sqrt(np.mean(err**2)))
    if rmse>max_rmse_m:return None
    return {'r':r,'t':t,'rmse':rmse,'count':int(len(err)),'theta_rad':math.atan2(r[0,1],r[0,0])}

def transform(a,x,y,yaw=None):
    v=np.array([x,y])@a['r']+a['t']
    return float(v[0]),float(v[1]), (None if yaw is None else yaw+a['theta_rad'])
