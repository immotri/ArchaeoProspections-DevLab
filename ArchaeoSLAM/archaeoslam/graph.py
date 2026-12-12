"""Experimental local SE(2) pose-graph optimizer with verified same-station loop factors.
NOT visual appearance loop closure. Uses relative VIO motion and operator-confirmed
co-location constraints only. GNSS constraints deliberately not included here.
"""
import math
import numpy as np
from scipy.optimize import least_squares
from scipy.sparse import lil_matrix

def wrap(a):return math.atan2(math.sin(a),math.cos(a))

def rel(a,b):
    dx,dy=b[0]-a[0],b[1]-a[1];c=math.cos(a[2]);s=math.sin(a[2])
    return (c*dx+s*dy,-s*dx+c*dy,wrap(b[2]-a[2]))

def graph_optimize(poses, loop_pairs, sigma_odo_xy=0.06,sigma_odo_yaw=0.04,sigma_loop=0.04):
    """poses: raw (x,y,yaw) in camera-local map; loop_pairs: indices
    corresponding to physically identical reference stations. Sigma values are
    tuning weights only, NOT measured uncertainties.
    """
    n=len(poses)
    if not loop_pairs or n<3: return np.asarray(poses,float),{'optimized':False,'reason':'no loops'}
    if n>400: raise ValueError('over 400 graph nodes: downsample before optimization')
    raw=np.asarray(poses,dtype=float)
    if raw.shape!=(n,3) or not np.isfinite(raw).all():raise ValueError('invalid pose graph input')
    for i,j in loop_pairs:
        if i==j or min(i,j)<0 or max(i,j)>=n:raise ValueError('invalid loop indices')
    edge=np.array([rel(raw[i],raw[i+1]) for i in range(n-1)])
    def residual(flat):
        q=np.vstack((raw[:1],flat.reshape(-1,3)))
        d=q[1:,:2]-q[:-1,:2]
        c=np.cos(q[:-1,2]);s=np.sin(q[:-1,2])
        dx=c*d[:,0]+s*d[:,1];dy=-s*d[:,0]+c*d[:,1]
        yaw=np.arctan2(np.sin(np.diff(q[:,2])-edge[:,2]),np.cos(np.diff(q[:,2])-edge[:,2]))
        od=np.column_stack(((dx-edge[:,0])/sigma_odo_xy,(dy-edge[:,1])/sigma_odo_xy,yaw/sigma_odo_yaw)).ravel()
        loops=np.array([(q[j,:2]-q[i,:2])/sigma_loop for i,j in loop_pairs]).ravel()
        return np.r_[od,loops]
    # Sparse Jacobian pattern: odometry factors touch adjacent keyframes,
    # position-only revisit factors touch only the two station locations.
    m=3*(n-1)+2*len(loop_pairs)
    sparsity=lil_matrix((m,3*(n-1)),dtype=np.int8)
    for k in range(n-1):
        for node in (k,k+1):
            if node>0:sparsity[3*k:3*k+3,3*(node-1):3*node]=1
    for k,(i,j) in enumerate(loop_pairs):
        for node in (i,j):
            if node>0:sparsity[3*(n-1)+2*k:3*(n-1)+2*k+2,3*(node-1):3*(node-1)+2]=1
    result=least_squares(residual,raw[1:].ravel(),method='trf',jac_sparsity=sparsity.tocsr(),
                         loss='linear',max_nfev=65,ftol=1e-5,xtol=1e-5,gtol=1e-5)

    optimized=np.vstack((raw[:1],result.x.reshape(-1,3)))
    return optimized,{'optimized':True,'success':bool(result.success),'cost':float(result.cost),
                      'n_nodes':n,'loops':len(loop_pairs),'message':str(result.message)}

def interpolate_corrections(poses, node_indices, corrected):
    """Apply piecewise smooth SE2 pose delta field to dense trajectory samples."""
    allpose=np.asarray(poses,float)
    if len(node_indices)<2:return allpose
    raw_nodes=allpose[node_indices]
    delta_xy=corrected[:,:2]-raw_nodes[:,:2]
    delta_yaw=np.unwrap(corrected[:,2])-np.unwrap(raw_nodes[:,2])
    xi=np.arange(len(allpose))
    out=allpose.copy()
    for k in range(2):out[:,k]+=np.interp(xi,node_indices,delta_xy[:,k])
    out[:,2]+=np.interp(xi,node_indices,delta_yaw)
    return out
