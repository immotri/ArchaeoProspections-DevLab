"""Shared quantitative styling for raster maps, original points and one-band exports."""
import numpy as np

PALETTE=np.array([[56,189,248],[251,191,36],[45,212,191],[167,139,250],[251,113,133],[96,165,250],[217,249,157],[244,114,182]],dtype=np.uint8)
MAP_STYLES=['Bathymetry','Multidirectional shade','Hillshade','Local relief','Shoalest return','Within-cell relief','Local roughness','Slope','Curvature','Sounding density','Swath count','Overlap spread','Dominant swath','Height correction','Pair difference','Intensity']
POINT_STYLES=MAP_STYLES+['Source swath','Acquisition time','Beam angle']
CATEGORICAL={'Dominant swath','Source swath'}

STYLE_HELP={
    'Bathymetry':'Mean elevation from every accepted sounding in each pixel; beam weights apply when enabled. Pixel size controls map detail.',
    'Multidirectional shade':'Four illumination directions reveal objects and relief with less directional bias. Uses the observed bathymetry; gaps stay empty.',
    'Hillshade':'A shaded relief view of the observed bathymetry. Change illumination under Map settings.',
    'Local relief':'Height relative to a separate local background model. Positive values highlight proud targets; the source bathymetry is never smoothed.',
    'Shoalest return':'Highest accepted elevation in each pixel. Reveals small proud objects that a mean can dilute; spikes and noise are also retained.',
    'Within-cell relief':'Highest minus lowest accepted return within each pixel. Highlights vertical target geometry, slope and outliers; interpret together with density.',
    'Local roughness':'Weighted vertical spread inside a pixel. This includes slope and objects and is not a measurement-uncertainty estimate.',
    'Slope':'Local slope in degrees where neighbouring measured pixels support a derivative.',
    'Curvature':'Local second derivative, sensitive to small geometry and noise. Inspect at an appropriate pixel size.',
    'Sounding density':'Number of accepted original soundings per square metre; no display point sampling.',
    'Swath count':'Number of distinct contributing swaths in each pixel. One file is a swath only if its grouping was confirmed.',
    'Overlap spread':'Empirical spread of contributing swath mean elevations; separate from observation or absolute hydrographic uncertainty.',
    'Dominant swath':'Swath with the largest gridding weight in each pixel. Colours repeat; isolate a line to identify it.',
    'Height correction':'Mean applied empirical vertical correction in metres; original coordinates remain unchanged.',
    'Pair difference':'Signed elevation difference for exactly two selected swaths in common pixels. Select only two swaths.',
    'Intensity':'Stored source intensity when supplied. It is not assumed to be calibrated acoustic backscatter.'}


def style_lut(style,count=256):
    if style in CATEGORICAL:return PALETTE[np.arange(count)%len(PALETTE)]
    if style in ('Hillshade','Multidirectional shade'):anchors=np.array([[15,24,32],[235,242,247]])
    elif style in ('Local relief','Height correction','Pair difference','Curvature'):anchors=np.array([[40,85,170],[242,246,240],[190,48,53]])
    else:anchors=np.array([[15,43,83],[24,111,159],[42,194,187],[181,221,144],[255,213,111]])
    return np.column_stack([np.interp(np.linspace(0,1,count),np.linspace(0,1,len(anchors)),anchors[:,i]) for i in range(3)]).astype('u1')


def style_levels(style,values):
    a=np.asarray(values);a=a[np.isfinite(a)]
    if style in CATEGORICAL:return (0.,7.)
    if style in ('Hillshade','Multidirectional shade'):return (0.,1.)
    low,high=map(float,np.percentile(a,[2,98])) if len(a) else (0.,1.)
    if style in ('Local relief','Height correction','Pair difference','Curvature'):
        extent=max(abs(low),abs(high),1e-6);return (-extent,extent)
    if high<=low:high=low+.01
    return low,high


def colorize(values,style,levels=None):
    values=np.asarray(values);good=np.isfinite(values);rgba=np.empty((*values.shape,4),dtype='u1');rgba[:]=[94,108,120,255]
    low,high=levels or style_levels(style,values)
    if style in CATEGORICAL:indices=np.mod(np.nan_to_num(values,nan=0).astype(np.int64),8)
    else:indices=np.rint(np.clip((np.nan_to_num(values,nan=low)-low)/max(high-low,1e-12),0,1)*255).astype(int)
    rgba[good,:3]=style_lut(style)[indices[good]]
    return rgba


def grid_at_points(points,frame,key):
    values=np.full(len(points),np.nan)
    if frame is None or key not in frame.layers:return values
    a=frame.layers[key];ix=np.floor((points[:,0]-frame.extent[0])/frame.resolution).astype(int);iy=np.floor((points[:,1]-frame.extent[1])/frame.resolution).astype(int)
    good=(ix>=0)&(ix<a.shape[1])&(iy>=0)&(iy<a.shape[0]);values[good]=a[iy[good],ix[good]]
    return values


def point_values(points,frame,style):
    direct={'Bathymetry':2,'Height correction':5,'Intensity':4,'Source swath':3,'Acquisition time':7,'Beam angle':8}
    if style in direct:return points[:,direct[style]]
    if style=='Local relief' and frame is not None and '_Local background' in frame.layers:
        return points[:,2]-grid_at_points(points,frame,'_Local background')
    return grid_at_points(points,frame,style)
