"""One-band visualisation GeoTIFFs from original data, with bounded interpolation."""
from pathlib import Path
from . import __version__
import math
import json
import shutil
from itertools import product
import numpy as np
import rasterio
from rasterio.transform import from_origin
from rasterio.windows import Window
from scipy.ndimage import distance_transform_edt
from scipy.interpolate import LinearNDInterpolator
from scipy.spatial import QhullError
from .views import raw_raster_view,hillshade
from .mapcache import cached_raster_view
from .analysis import derived_layers
from .display import style_lut,style_levels,CATEGORICAL
from .project import check_cancel,atomic_json,utc_now
from .exporters import _check_destination


def interpolate_pixels(array,resolution,method='linear',max_distance=2.0):
    """Preserve measured cells; fill only supported missing pixels within a distance limit."""
    out=np.asarray(array,dtype=float).copy();valid=np.isfinite(out)
    if method=='none' or not valid.any() or valid.all():return out
    if method not in ('linear','nearest'):raise ValueError('Interpolation must be none, linear or nearest.')
    if not math.isfinite(max_distance) or max_distance<=0:raise ValueError('Maximum interpolation distance must be positive.')
    distance,nearest=distance_transform_edt(~valid,return_indices=True)
    fill=(~valid)&(distance*resolution<=max_distance)
    if not fill.any():return out
    if method=='nearest':out[fill]=out[nearest[0][fill],nearest[1][fill]];return out
    yy,xx=np.nonzero(valid);target_y,target_x=np.nonzero(fill)
    if len(xx)<3:return out
    try:
        model=LinearNDInterpolator(np.column_stack([xx,yy])*resolution,out[valid],fill_value=np.nan)
        out[fill]=model(np.column_stack([target_x,target_y])*resolution)
    except QhullError:pass
    return out


def _render_indices(values,style,levels):
    valid=np.isfinite(values);out=np.zeros(values.shape,dtype='u1')
    if style in CATEGORICAL:out[valid]=(np.mod(values[valid].astype(np.int64),8)+1).astype('u1')
    else:
        low,high=levels;out[valid]=(1+np.rint(np.clip((values[valid]-low)/max(high-low,1e-12),0,1)*254)).astype('u1')
    return out


def export_visualisation(project,path,style='Bathymetry',resolution=.25,ids=None,solution=None,
                         interpolation='none',max_distance=2.0,rendered=True,levels=None,bbox=None,progress=None,cancel=None,
                         build_overviews=True,background_metres=5.,illumination=(315.,40.)):
    if not math.isfinite(resolution) or resolution<=0:raise ValueError('Output pixel size must be positive.')
    if interpolation not in ('none','linear','nearest'):raise ValueError('Unsupported interpolation method.')
    if style in ('Source swath','Acquisition time','Beam angle'):raise ValueError('Choose a raster-compatible visualisation style for GeoTIFF export.')
    bounds=bbox or project.bounds(ids)
    if bounds is None:raise ValueError('No active swaths selected.')
    path=_check_destination(project,path);temp=path.with_name(path.stem+'.partial.tif')
    mask_path=_check_destination(project,path.with_name(path.stem+'_coverage.tif'));mask_temp=mask_path.with_name(mask_path.stem+'.partial.tif')
    if temp.exists() or mask_temp.exists():raise FileExistsError('An incomplete export with this name exists; choose another output.')
    xmin=math.floor(bounds[0]/resolution)*resolution;ymin=math.floor(bounds[1]/resolution)*resolution
    width=max(1,math.floor((bounds[2]-xmin)/resolution)+1);height=max(1,math.floor((bounds[3]-ymin)/resolution)+1);top=ymin+height*resolution
    if width>2**31-1 or height>2**31-1:raise ValueError('Output dimensions exceed GeoTIFF limits; use a smaller extent or larger pixels.')
    if rendered and levels is None:
        overview=cached_raster_view(project,bbox,ids,solution,scale_metres=background_metres,cancel=cancel)
        if style not in overview.layers:raise ValueError('This style needs an explicit colour range or a supported raster layer.')
        levels=style_levels(style,overview.layers[style])
    method='nearest' if style in CATEGORICAL and interpolation!='none' else interpolation
    derived=style in ('Hillshade','Multidirectional shade','Slope','Curvature','Local relief')
    halo_m=max(max_distance if method!='none' else 0,4*background_metres if style=='Local relief' else (3*resolution if derived else 0))
    halo=int(math.ceil(halo_m/resolution))+2;block=256
    max_pixels=project.config.memory_budget_mb*1024**2//256
    if (block+2*halo)**2>max_pixels:
        raise ValueError('Interpolation/derivative neighbourhood exceeds the memory budget at this pixel size. Use larger pixels, a smaller fill distance or more memory.')
    dtype='uint8' if rendered else 'float32';nodata=0 if rendered else np.nan
    estimate=width*height*((1 if rendered else 4)+1)*(1.4 if build_overviews else 1)+64*1024**2
    if shutil.disk_usage(path.parent).free<estimate:raise ValueError(f'Insufficient output space for the conservative uncompressed estimate ({estimate/1024**3:.2f} GiB including coverage/overviews). Choose a smaller area or larger pixels.')
    try:
        with rasterio.open(temp,'w',driver='GTiff',width=width,height=height,count=1,dtype=dtype,
                           crs=project.config.crs,transform=from_origin(xmin,top,resolution,resolution),nodata=nodata,
                           tiled=True,blockxsize=256,blockysize=256,compress='deflate',BIGTIFF='IF_SAFER') as dst, rasterio.open(mask_temp,'w',driver='GTiff',width=width,height=height,count=1,dtype='uint8',crs=project.config.crs,transform=from_origin(xmin,top,resolution,resolution),nodata=0,tiled=True,blockxsize=256,blockysize=256,compress='deflate',BIGTIFF='IF_SAFER') as mask_dst:
            dst.set_band_description(1,style+(' (indexed colour)' if rendered else ' (numeric values)'))
            mask_dst.set_band_description(1,'Coverage: 0 no output, 1 measured support, 2 interpolated support')
            dst.update_tags(application='Lacus MBES Studio '+__version__,visualisation=style,output_mode='indexed_palette' if rendered else 'numeric',
                            interpolation=method,max_interpolation_distance_m=str(max_distance),
                            vertical_reference=project.config.vertical_datum,color_levels=json.dumps(levels),
                            interpretation='Interpolated pixels are derived display values; original observations are unchanged.',
                            correction_created=(solution or {}).get('created','raw'),
                            gridding=json.dumps({k:v for k,v in (solution or {}).get('gridding',{}).items() if k!='attributes'}))
            if rendered:
                lut=style_lut(style,255);table={0:(0,0,0,0)}
                for i,color in enumerate(lut,1):table[i]=(*map(int,color),255)
                dst.write_colormap(1,table)
            windows=product(range(0,height,block),range(0,width,block));window_count=math.ceil(height/block)*math.ceil(width/block)
            for number,(row,col) in enumerate(windows):
                check_cancel(cancel);w=min(block,width-col);h=min(block,height-row)
                left=xmin+(col-halo)*resolution;bottom=top-(row+h+halo)*resolution
                area=(left,bottom,left+(w+2*halo)*resolution,bottom+(h+2*halo)*resolution)
                frame=cached_raster_view(project,area,ids,solution,resolution,derive=False,cancel=cancel)
                measured=np.isfinite(frame.layers['Bathymetry'])
                # Original-cell values anchor interpolation. Derivatives are calculated afterwards.
                if derived:
                    z=interpolate_pixels(frame.layers['Bathymetry'],resolution,method,max_distance)
                    frame.layers['Bathymetry']=z.astype('f4');frame.layers['Hillshade'],frame.layers['Slope']=hillshade(z,resolution,*illumination)
                    derived_layers(frame,background_metres)
                    values=frame.layers[style]
                else:
                    if style not in frame.layers:raise ValueError(f'No original-resolution raster product is available for {style}.')
                    values=interpolate_pixels(frame.layers[style],resolution,method,max_distance)
                tile=values[halo:halo+h,halo:halo+w][::-1]
                dst.write(_render_indices(tile,style,levels) if rendered else tile.astype('f4'),1,window=Window(col,row,w,h))
                coverage=np.where(np.isfinite(values),np.where(measured,1,2),0).astype('u1')[halo:halo+h,halo:halo+w][::-1]
                mask_dst.write(coverage,1,window=Window(col,row,w,h))
                if progress:progress((number+1)/window_count,f'GeoTIFF {style}: {number+1}/{window_count} blocks at {resolution:g} m, one band')
            if build_overviews:
                from rasterio.enums import Resampling
                check_cancel(cancel)
                factors=[f for f in (2,4,8,16,32,64) if min(width,height)//f>=32]
                if factors:
                    method_overview=Resampling.nearest if rendered or style in CATEGORICAL else (Resampling.max if style in ('Shoalest return','Within-cell relief') else Resampling.average)
                    dst.build_overviews(factors,method_overview);mask_dst.build_overviews(factors,Resampling.nearest)
                    dst.update_tags(ns='rio_overview',resampling=method_overview.name)
            check_cancel(cancel)
        temp.replace(path);mask_temp.replace(mask_path)
        atomic_json(path.with_suffix(path.suffix+'.provenance.json'),dict(created=utc_now(),style=style,pixel_size=resolution,
            interpolation=method,max_distance=max_distance,rendered=rendered,levels=levels,swaths=ids,solution=solution,coverage_mask=str(mask_path),overviews=build_overviews,background_metres=background_metres,illumination=list(illumination)))
        project.record_output('GeoTIFF visualisation',path,dict(style=style,pixel_size=resolution,interpolation=method,max_distance=max_distance,rendered=rendered,levels=levels,swaths=ids,correction_created=(solution or {}).get('created','raw')))
        project.record_output('GeoTIFF coverage mask',mask_path,dict(parent_output=str(path),legend={'0':'No output','1':'Measured support','2':'Interpolated support'}))
        return str(path)
    except BaseException:
        temp.unlink(missing_ok=True);mask_temp.unlink(missing_ok=True);raise
