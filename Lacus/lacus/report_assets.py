"""Bounded, reproducible report illustrations; no desktop screenshot required."""
from pathlib import Path
from dataclasses import asdict
import hashlib
import json
import math
import shutil
import uuid
from functools import lru_cache
import numpy as np
from PIL import Image,ImageDraw,ImageFont
from .views import raw_raster_view,profile_comparison
from .mapcache import cached_raster_view
from .analysis import derived_layers
from .display import colorize,style_levels,style_lut,PALETTE,CATEGORICAL
from .project import atomic_json,check_cancel,utc_now


@lru_cache(maxsize=16)
def font(size=15):
    import reportlab
    return ImageFont.truetype(str(Path(reportlab.__file__).parent/'fonts'/'Vera.ttf'),size)


def digest(path):
    h=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''):h.update(chunk)
    return h.hexdigest()


def render_map(frame,path,style='Bathymetry',title='',levels=None,marker=None,markers=None):
    values=frame.layers.get(style)
    if values is None or not np.isfinite(values).any():
        values=frame.layers['Bathymetry'];style='Bathymetry'
    levels=levels or style_levels(style,values);rgba=colorize(values,style,levels)
    rgba[~np.isfinite(values)]=[233,238,242,255]
    image=Image.new('RGB',(900,690),'white');draw=ImageDraw.Draw(image);dark='#183449';muted='#5d7181'
    draw.text((25,16),title[:72],fill=dark,font=font(26))
    x0,y0,x1,y1=frame.extent;span_x=x1-x0;span_y=y1-y0
    ratio=min(680/max(span_x,1e-12),440/max(span_y,1e-12));w=max(1,round(span_x*ratio));h=max(1,round(span_y*ratio));left=170+(680-w)//2;top=70+(440-h)//2
    raster=Image.fromarray(rgba[::-1]).convert('RGB').resize((w,h),resample=Image.Resampling.NEAREST);image.paste(raster,(left,top));draw.rectangle((left,top,left+w,top+h),outline='#73899a',width=1)
    for fraction in (0,.5,1):
        xx=left+fraction*w;yy=top+(1-fraction)*h
        draw.line((xx,top+h,xx,top+h+5),fill=muted);draw.text((xx,top+h+8),f'{x0+fraction*span_x:.2f}',fill=dark,font=font(22),anchor='mt')
        draw.line((left-5,yy,left,yy),fill=muted);draw.text((left-9,yy),f'{y0+fraction*span_y:.2f}',fill=dark,font=font(22),anchor='rm')
    draw.text((left+w/2,top+h+35),'Easting (m)',fill=muted,font=font(21),anchor='mt')
    draw.text((14,45),'Northing (m)',fill=muted,font=font(20));draw.text((left+w-25,top+12),'N',fill=dark,font=font(24));draw.line((left+w-18,top+70,left+w-18,top+42),fill=dark,width=2);draw.polygon([(left+w-18,top+34),(left+w-24,top+46),(left+w-12,top+46)],fill=dark)
    def mark(x,y,label):
        px=left+(x-x0)/span_x*w;py=top+(y1-y)/span_y*h
        if not (left<=px<=left+w and top<=py<=top+h):return
        draw.ellipse((px-7,py-7,px+7,py+7),outline='white',width=4);draw.ellipse((px-7,py-7,px+7,py+7),outline='#cb255a',width=2)
        for line in ((px-19,py,px-9,py),(px+9,py,px+19,py),(px,py-19,px,py-9),(px,py+9,px,py+19)):draw.line(line,fill='#cb255a',width=2)
        if label:draw.text((px+17,py-27),str(label),fill='#a01242',font=font(24),stroke_width=2,stroke_fill='white')
    if marker:mark(*marker)
    for item in markers or []:mark(*item)
    if style not in CATEGORICAL:
        lut=style_lut(style,700)[None,:,:];bar=Image.fromarray(np.repeat(lut,15,axis=0));image.paste(bar,(100,588))
        draw.text((100,609),f'{levels[0]:.5g}',fill=dark,font=font(22));draw.text((800,609),f'{levels[1]:.5g}',fill=dark,font=font(22),anchor='rt')
    draw.text((450,647),f'{style} | {frame.resolution:.4g} m pixels | no interpolation',fill=muted,font=font(22),anchor='mt')
    image.save(path)
    return dict(path=str(path),style=style,resolution=frame.resolution,extent=list(frame.extent),levels=list(levels),valid_cells=int(np.isfinite(values).sum()),sha256=digest(path))


def map_pair(project,folder,name,bbox=None,ids=None,solution=None,style='Hillshade',pixel=None,max_side=700,marker=None,markers=None,cancel=None,background_metres=5.,illumination=(315.,40.),levels=None):
    bounds=bbox or project.bounds(ids)
    if bounds is None:raise ValueError('No active soundings are available for report figures.')
    max_side=min(max_side,max(32,int(math.sqrt(project.config.memory_budget_mb*1024**2/2048))-3))
    resolution=max(pixel if pixel is not None else project.config.qc_cell,
                   (bounds[2]-bounds[0])/max_side,(bounds[3]-bounds[1])/max_side,.001)
    bounds=(bounds[0],bounds[1],bounds[2]+resolution*.25,bounds[3]+resolution*.25)
    # Report figure pixels are explicitly bounded; analytical/source resolution is unchanged.
    before=cached_raster_view(project,bounds,ids,resolution=resolution,cancel=cancel,scale_metres=background_metres)
    after=cached_raster_view(project,bounds,ids,solution,resolution,cancel=cancel,scale_metres=background_metres) if solution else before
    if style=='Hillshade':
        from .views import hillshade
        for frame in (before,after):frame.layers['Hillshade']=hillshade(frame.layers['Bathymetry'],resolution,*illumination)[0]
    chosen=style if style in before.layers and style in after.layers and np.isfinite(before.layers[style]).any() and np.isfinite(after.layers[style]).any() else 'Bathymetry'
    if chosen!=style:levels=None
    finite=[f.layers[chosen][np.isfinite(f.layers[chosen])] for f in (before,after)]
    levels=levels or style_levels(chosen,np.concatenate(finite));folder=Path(folder);folder.mkdir(parents=True,exist_ok=True)
    first=render_map(before,folder/(name+'_before.png'),chosen,'Before: original accepted observations',levels,marker,markers)
    second=render_map(after,folder/(name+'_after.png'),chosen,'After: selected correction / beam filtering' if solution else 'After: original (no correction selected)',levels,marker,markers)
    return first,second,before,after


def section_image(frame,path,names=None):
    data=frame.observations;image=Image.new('RGB',(1400,620),'white');draw=ImageDraw.Draw(image);names=names or {};heights=np.r_[data['before'],data['after']];heights=heights[np.isfinite(heights)]
    lo,hi=(float(heights.min()),float(heights.max())) if len(heights) else (0.,1.)
    pad=max(.02,(hi-lo)*.1);lo-=pad;hi+=pad;sids=np.unique(data['sid'])
    for panel,column,title in ((0,'before','Before: original'),(1,'after','After: corrected / retained')):
        left=85+panel*700;top=70;w=580;h=400
        draw.text((left,22),title,fill='#17364b',font=font(20))
        for f in np.linspace(0,1,5):
            x=left+w*f;y=top+h*(1-f);draw.line((x,top,x,top+h),fill='#e2e9ed');draw.line((left,y,left+w,y),fill='#e2e9ed')
            draw.text((x,top+h+8),f'{frame.length*f:.2f}',fill='#40596c',font=font(14),anchor='mt');draw.text((left-8,y),f'{lo+(hi-lo)*f:.3f}',fill='#40596c',font=font(14),anchor='rm')
        dots=np.zeros((h+1,w+1,4),dtype='u1')
        for sid in sids:
            p=data[(data['sid']==sid)&np.isfinite(data[column])];color=(*map(int,PALETTE[int(sid)%len(PALETTE)]),255)
            px=np.rint(p['distance']/max(frame.length,1e-9)*w).astype(int);py=np.rint((hi-p[column])/(hi-lo)*h).astype(int)
            for dx,dy in ((0,0),(-1,0),(1,0),(0,-1),(0,1)):
                dots[np.clip(py+dy,0,h),np.clip(px+dx,0,w)]=color
        layer=Image.fromarray(dots);image.paste(layer,(left,top),layer);draw=ImageDraw.Draw(image)
        draw.rectangle((left,top,left+w,top+h),outline='#638097');draw.text((left+w/2,top+h+34),'Distance from A towards B (m)',fill='#40596c',font=font(16),anchor='mt')
    draw.text((25,558),f'Original soundings; corridor {frame.width:g} m; common elevation scale {lo:.3f} to {hi:.3f} m (Z up). No smoothing.',fill='#40596c',font=font(16))
    legend=' | '.join(f'{int(sid)}: {names.get(int(sid),"source swath")}' for sid in sids[:8]);draw.text((25,590),legend[:160],fill='#40596c',font=font(14));image.save(path)
    return dict(path=str(path),sha256=digest(path),before_count=len(data),after_count=int(data['retained'].sum()),width=frame.width,start=list(frame.start),end=list(frame.end),solution_id=frame.solution_id)


def save_example(project,name,bbox,ids=None,solution=None,style='Hillshade',pixel=.25,section=None,progress=None,cancel=None,background_metres=5.,illumination=(315.,40.),levels=None):
    key=str(uuid.uuid4());folder=project.root/'reports'/'examples'/key;folder.mkdir(parents=True,exist_ok=False)
    try:
        with project.lock():
            check_cancel(cancel)
            if progress:progress(.1,'Capture reproducible before/after report example')
            first,second,_,_=map_pair(project,folder,'example',bbox,ids,solution,style,pixel,cancel=cancel,background_metres=background_metres,illumination=illumination,levels=levels)
            active=project.active_solution();state='raw' if not solution else ('accepted' if (active or {}).get('created')==solution.get('created') else 'unaccepted preview')
            if solution and state=='unaccepted preview':
                with project.db() as db:
                    prior=[json.loads(r[0]) for r in db.execute("SELECT details FROM history WHERE action='activate_adjustment'")]
                if any(item.get('created')==solution.get('created') for item in prior):state='accepted previously'
            selected=[s for s in project.swaths() if ids is None or s['id'] in ids]
            result=dict(id=key,name=name,created=utc_now(),bbox=list(bbox),ids=ids,state=state,solution_created=(solution or {}).get('created'),
                solution_model=(solution or {}).get('model'),before=first,after=second,background_metres=background_metres,illumination=list(illumination),
                solution_parameters={k:v for k,v in (solution or {}).items() if k in ('created','model','corrections','attributes','gridding','options','safe_to_apply')},
                sources=[dict(id=s['id'],name=s['name'],sha256=json.loads(s['metadata']).get('sha256')) for s in selected])
            for image in (first,second):image['path']=str(Path(image['path']).relative_to(project.root))
            if section is not None:
                if section.solution_id!=(solution or {}).get('created','raw'):
                    section=profile_comparison(project,section.start,section.end,section.width,ids,solution,cancel=cancel)
                item=section_image(section,folder/'section.png',{s['id']:s['name'] for s in selected});item['path']=str(Path(item['path']).relative_to(project.root));result['section']=item
            atomic_json(folder/'example.json',result);project.record('save_report_example',dict(id=key,name=name,path=str((folder/'example.json').relative_to(project.root)),state=state,bbox=list(bbox)))
            if progress:progress(1,'Report example saved with its correction state and image checksums')
            return str(folder/'example.json')
    except BaseException:shutil.rmtree(folder,ignore_errors=True);raise
