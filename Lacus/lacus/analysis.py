"""Bounded-region derived products; input frames explicitly carry display resolution."""
import numpy as np
from scipy.ndimage import gaussian_filter,maximum_filter,label,find_objects,binary_erosion
from .views import hillshade


def derived_layers(frame,scale_metres=5.0):
    z=frame.layers['Bathymetry'].astype(float);good=np.isfinite(z)
    sigma=max(.5,scale_metres/frame.resolution)
    weights=gaussian_filter(good.astype(float),sigma,mode='constant')
    background=gaussian_filter(np.where(good,z,0),sigma,mode='constant')/np.maximum(weights,1e-12)
    relief=np.where(good & (weights>.5),z-background,np.nan)
    frame.layers['Local relief']=relief.astype('f4')
    frame.layers['_Local background']=np.where(good,background,np.nan).astype('f4')
    curvature=np.full_like(z,np.nan)
    if min(z.shape)>2:
        interior=binary_erosion(good,iterations=1)
        lap=(np.roll(z,1,0)+np.roll(z,-1,0)+np.roll(z,1,1)+np.roll(z,-1,1)-4*z)/frame.resolution**2
        curvature[interior]=lap[interior]
    frame.layers['Curvature']=curvature.astype('f4')
    shades=np.array([hillshade(z,frame.resolution,azimuth=a)[0] for a in (225,270,315,360)])
    shade=np.sum(np.where(np.isfinite(shades),shades,0),axis=0)/4
    shade[~good]=np.nan
    frame.layers['Multidirectional shade']=shade.astype('f4')
    return frame


def anomaly_candidates(frame,threshold=.20,min_separation=1.0,cap=500):
    if threshold<=0 or min_separation<=0:raise ValueError('Candidate thresholds must be positive.')
    if 'Local relief' not in frame.layers:derived_layers(frame)
    relief=frame.layers['Local relief'];valid=np.isfinite(relief)
    radius=max(1,int(np.ceil(min_separation/frame.resolution)))
    safe=np.where(valid,relief,-np.inf)
    maxima=(safe==maximum_filter(safe,size=radius*2+1,mode='constant',cval=-np.inf))&(safe>=threshold)
    groups,n=label(maxima);candidates=[]
    for slices in find_objects(groups):
        if slices is None:continue
        local=safe[slices];j,i=np.unravel_index(np.argmax(local),local.shape)
        row,col=j+slices[0].start,i+slices[1].start
        candidates.append(dict(x=frame.extent[0]+(col+.5)*frame.resolution,
                               y=frame.extent[1]+(row+.5)*frame.resolution,
                               z=float(frame.layers['Bathymetry'][row,col]),relief=float(relief[row,col]),
                               resolution=frame.resolution,status='Candidate; requires full-resolution review'))
    return sorted(candidates,key=lambda c:-c['relief'])[:cap]
