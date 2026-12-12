"""Self-contained PDF processing reports, contact catalogues and audit snapshots."""
from pathlib import Path
from dataclasses import dataclass,asdict
from xml.sax.saxutils import escape
import importlib.metadata
import json
import math
import tempfile
import numpy as np
from pyproj import CRS,Transformer
from . import __version__
from .project import POINT_DTYPE,check_cancel,utc_now
from .attributes import point_correction,processing_mask
from .contacts import list_contacts


@dataclass
class ReportOptions:
    title:str='Processing and contact report'
    author:str=''
    notes:str=''
    state:str='accepted'
    include_contacts:bool=True
    include_saved_contact_images:bool=True
    include_saved_examples:bool=True
    area_bbox:tuple|None=None
    area_ids:tuple|None=None
    section_start:tuple|None=None
    section_end:tuple|None=None
    section_width:float=1.
    detail_resolution:float=.25
    example_style:str='Hillshade'
    background_metres:float=5.
    illumination:tuple=(315.,40.)
    example_levels:tuple|None=None
    contact_half_width:float=6.
    context_half_width:float=24.
    water_surface_elevation:float|None=None
    water_level_note:str=''

    def validate(self):
        if self.state not in ('accepted','preview','raw'):raise ValueError('Choose accepted, preview or raw report state.')
        for key in ('detail_resolution','contact_half_width','context_half_width','section_width','background_metres'):
            if not math.isfinite(getattr(self,key)) or getattr(self,key)<=0:raise ValueError(f'{key} must be positive and finite.')
        if self.context_half_width<=self.contact_half_width:raise ValueError('Contact context must be wider than its close-up.')
        if len(self.illumination)!=2 or not np.isfinite(self.illumination).all() or not 0<self.illumination[1]<90:raise ValueError('Invalid map illumination.')
        if self.water_surface_elevation is not None:
            if not math.isfinite(self.water_surface_elevation) or not self.water_level_note.strip():raise ValueError('Depth calculation requires a finite water elevation and its reference/measurement note.')
        if self.area_bbox is not None and (len(self.area_bbox)!=4 or not np.isfinite(self.area_bbox).all() or self.area_bbox[2]<=self.area_bbox[0] or self.area_bbox[3]<=self.area_bbox[1]):raise ValueError('Invalid report inspection area.')


def _json(text):
    try:return json.loads(text)
    except (ValueError,TypeError):return dict(unparsed_text=str(text))


def collect_audit(project,solution,options):
    with project.db() as db:
        history=[dict(r) for r in db.execute('SELECT * FROM history ORDER BY id')]
    for event in history:event['parameters']=_json(event.pop('details'))
    sources=project.swaths(complete=False)
    for source in sources:
        source['metadata']=_json(source['metadata']);source['options']=_json(source['options'])
    stages=[];issues=[]
    for path in sorted((project.root/'reports').glob('*.json')):
        if not path.name.startswith(('adjustment_','leveling_','previous_active','removed_swaths_','restored_swaths_','undo_repair_')):continue
        try:
            item=json.loads(path.read_text('utf-8'))
            if 'corrections' in item:stages.append(dict(file=str(path.relative_to(project.root)),solution=item))
        except (OSError,ValueError) as exc:issues.append(f'{path.name}: {exc}')
    if solution and not any(s['solution'].get('created')==solution.get('created') for s in stages):
        stages.append(dict(file='Selected in-memory / active solution (archive not available)',solution=solution))
    packages={}
    for name in ('numpy','scipy','laspy','lazrs','pyproj','rasterio','PySide6','reportlab','pillow'):
        try:packages[name]=importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:packages[name]='unavailable'
    return dict(schema=1,created=utc_now(),application_version=__version__,project=asdict(project.config),
                project_root=str(project.root),options=asdict(options),selected_solution=solution,
                active_solution=project.active_solution(),sources=sources,history=history,
                adjustment_stages=stages,contacts=list_contacts(project),dependencies=packages,issues=issues)


def contact_evidence(project,contact,solution,options,cancel=None):
    """Resolve a stored contact by stable source index without editing its record."""
    result=dict(stored=contact,located=False,report_x=None,report_y=None,report_z=None,retained=None,depth=None,
                status='Stored location only; the active source observation could not be verified.')
    source=next((s for s in project.swaths() if s['id']==contact['sid']),None)
    if source:
        tx=math.floor(contact['x']/project.config.tile_size);ty=math.floor(contact['y']/project.config.tile_size);path=project.raw_path(source['id'],tx,ty)
        if path.exists():
            with path.open('rb') as stream:
                while True:
                    check_cancel(cancel);p=np.fromfile(stream,dtype=POINT_DTYPE,count=project.config.chunk_points)
                    if not len(p):break
                    match=p[p['index']==contact['point_index']]
                    if len(match):
                        try:
                            retained=bool(not match['rejected'][0] and processing_mask(project,solution,source['id'],match)[0]);dz=point_correction(project,solution,source['id'],match)
                            result.update(located=True,report_x=float(match['x'][0]),report_y=float(match['y'][0]),report_z=float(match['z'][0]+dz[0]) if retained else None,retained=retained,
                                status='Original source record verified in the report state.' if retained else 'Source record exists but is excluded by current rejection/cutoff flags.')
                        except Exception as exc:result['status']='Source record found; correction unavailable: '+str(exc)
                        break
    if result['report_z'] is not None and options.water_surface_elevation is not None:
        result['depth']=options.water_surface_elevation-result['report_z']
    try:
        x=result['report_x'] if result['located'] else contact['x'];y=result['report_y'] if result['located'] else contact['y']
        lon,lat=Transformer.from_crs(project.config.crs,4326,always_xy=True).transform(x,y,errcheck=True)
        result.update(longitude=lon,latitude=lat)
    except Exception:result.update(longitude=None,latitude=None)
    return result


def _project_image(project,value):
    path=(project.root/value).resolve()
    if project.root not in path.parents:raise ValueError('Image path lies outside this project.')
    if not path.is_file():raise FileNotFoundError(path.name)
    return path


def write_pdf_report(project,path,solution=None,options=None,progress=None,cancel=None):
    """Create a standalone PDF plus a complete machine-readable audit sidecar."""
    try:
        import reportlab
        from reportlab.lib import colors
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.styles import ParagraphStyle
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont
        from reportlab.platypus import SimpleDocTemplate,Paragraph,Spacer,Table,LongTable,TableStyle,Image as PDFImage,PageBreak,KeepTogether
        from PIL import Image as PILImage
    except ImportError as exc:
        raise RuntimeError('PDF export needs ReportLab and Pillow. Run .venv\\Scripts\\python.exe -m pip install reportlab==4.4.9 pillow==13.0.0, then restart Lacus.') from exc
    from .report_assets import map_pair,render_map,section_image,digest
    from .views import profile_comparison
    options=options or ReportOptions();options.validate();path=Path(path).resolve()
    if path.suffix.lower()!='.pdf':raise ValueError('Choose a PDF (.pdf) filename.')
    audit_path=path.with_suffix('.processing.json');temp=path.with_name(path.stem+'.partial.pdf');audit_temp=path.with_name(path.stem+'.partial.processing.json')
    if any(p.exists() for p in (path,audit_path,temp,audit_temp)):raise FileExistsError('Report/output already exists; choose a new filename.')
    if not project.swaths():raise ValueError('Import at least one active swath before generating a report.')
    path.parent.mkdir(parents=True,exist_ok=True)
    if options.state=='raw':solution=None
    elif options.state=='accepted':solution=project.active_solution()
    elif solution is None:raise ValueError('No preview solution is available.')
    assets=[];contact_results=[];warnings=[]
    with project.lock(),tempfile.TemporaryDirectory(prefix='lacus_report_',dir=path.parent) as scratch:
        folder=Path(scratch);snapshot=collect_audit(project,solution,options);stamp=snapshot['created'];state_label='UNACCEPTED PREVIEW' if options.state=='preview' else ('ACCEPTED CORRECTION' if solution else 'ORIGINAL OBSERVATIONS')
        font_root=Path(reportlab.__file__).parent/'fonts'
        for name,file in (('LacusReport','Vera.ttf'),('LacusReportBold','VeraBd.ttf')):
            if name not in pdfmetrics.getRegisteredFontNames():pdfmetrics.registerFont(TTFont(name,str(font_root/file)))
        pdfmetrics.registerFontFamily('LacusReport',normal='LacusReport',bold='LacusReportBold',italic='LacusReport',boldItalic='LacusReportBold')
        styles={
            'body':ParagraphStyle('ReportBody',fontName='LacusReport',fontSize=9,leading=13,spaceAfter=6,textColor=colors.HexColor('#243e51')),
            'small':ParagraphStyle('ReportSmall',fontName='LacusReport',fontSize=7.4,leading=10,spaceAfter=4,textColor=colors.HexColor('#536b7a')),
            'title':ParagraphStyle('ReportTitle',fontName='LacusReportBold',fontSize=23,leading=29,spaceAfter=12,textColor=colors.HexColor('#087e80')),
            'h1':ParagraphStyle('ReportH1',fontName='LacusReportBold',fontSize=15,leading=20,spaceBefore=10,spaceAfter=9,keepWithNext=True,textColor=colors.HexColor('#087e80')),
            'h2':ParagraphStyle('ReportH2',fontName='LacusReportBold',fontSize=11,leading=15,spaceBefore=8,spaceAfter=6,keepWithNext=True,textColor=colors.HexColor('#193c54'))}
        def text(value):
            return escape(str(value)).replace('\u2011','-').replace('\u2013','-').replace('\u2014','-').replace('\n','<br/>')
        def p(value,kind='body'):return Paragraph(text(value),styles[kind])
        def fmt(value,digits=3):return f'{value:.{digits}f}' if value is not None and isinstance(value,(float,int)) and math.isfinite(value) else 'not available'
        def table(rows,widths,header=True):
            cells=[[p(v,'small') for v in row] for row in rows];item=LongTable(cells,colWidths=widths,repeatRows=1 if header else 0,hAlign='LEFT',splitInRow=1)
            item.setStyle(TableStyle([('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),6),('RIGHTPADDING',(0,0),(-1,-1),6),('TOPPADDING',(0,0),(-1,-1),5),('BOTTOMPADDING',(0,0),(-1,-1),5),('LINEBELOW',(0,0),(-1,0),.7,colors.HexColor('#7eabb7')),('ROWBACKGROUNDS',(0,1),(-1,-1),[colors.white,colors.HexColor('#f0f5f7')])]))
            return item
        def image(path,width):
            with PILImage.open(path) as im:w,h=im.size
            return PDFImage(str(path),width=width,height=width*h/w)
        def pair(first,second,caption,labels=('Before: original','After: selected report state')):
            assets.extend([dict(first),dict(second)])
            return [Table([[p(labels[0],'h2'),p(labels[1],'h2')],[image(first['path'],245),image(second['path'],245)]],colWidths=[252,252],style=[('VALIGN',(0,0),(-1,-1),'TOP'),('LEFTPADDING',(0,0),(-1,-1),0),('RIGHTPADDING',(0,0),(-1,-1),0)]),p(caption,'small')]
        story=[]
        class ReportDoc(SimpleDocTemplate):
            def afterFlowable(self,flowable):
                if isinstance(flowable,Paragraph) and flowable.style.name=='ReportH1':
                    self._bookmark_counter=getattr(self,'_bookmark_counter',0)+1;key=f'section{self._bookmark_counter}'
                    self.canv.bookmarkPage(key);self.canv.addOutlineEntry(flowable.getPlainText(),key,level=0,closed=False)
        doc=ReportDoc(str(temp),pagesize=A4,rightMargin=39,leftMargin=39,topMargin=54,bottomMargin=46,title=options.title,author=options.author or 'Lacus MBES Studio')
        def page(canvas,document):
            check_cancel(cancel);canvas.saveState();canvas.setStrokeColor(colors.HexColor('#1aa7a2'));canvas.line(45,808,550,808)
            canvas.setFont('LacusReportBold',8);canvas.setFillColor(colors.HexColor('#19536a'));canvas.drawString(45,820,'LACUS / '+state_label)
            canvas.setFont('LacusReport',7);canvas.drawString(45,27,f'Lacus {__version__} | {stamp[:19]} UTC');canvas.drawRightString(550,27,f'Page {document.page}');canvas.restoreState()
        published=False
        try:
            check_cancel(cancel)
            if progress:progress(.02,'Collect recorded processing history and report state')
            story+=[p(options.title,'title'),p(project.config.name,'h1'),p('Generated '+stamp+' (UTC)'),p('Prepared by: '+(options.author or 'not specified')),p('Report state: '+state_label)]
            active=project.swaths();story.append(table([['Survey','Reference'],[f'{len(active)} active swaths; {sum(s["n"] for s in active):,} original records',project.config.crs],['Vertical reference',project.config.vertical_datum],['Water surface used for depth',('Not specified; no water-depth value is inferred from elevation.' if options.water_surface_elevation is None else f'{options.water_surface_elevation:.3f} m; {options.water_level_note}')]], [225,279]))
            if options.notes:story+=[p('Report notes','h2'),p(options.notes)]
            story.append(p('This report documents recorded operations and the stated correction state. Relative overlap agreement does not establish absolute hydrographic accuracy. Contact interpretation and confidence are recorded opinions, distinct from the observed anomaly.','small'))
            marker_list=[(c['x'],c['y'],i+1 if len(snapshot['contacts'])<=30 else '') for i,c in enumerate(snapshot['contacts'])]
            first,second,overview,_=map_pair(project,folder,'overview',solution=solution,style='Bathymetry',markers=marker_list,cancel=cancel)
            story.append(image(second['path'],430));assets.append(second);story.append(p(f'Survey overview: selected report state, {second["resolution"]:.4g} m illustration pixels. Contact markers use stored picks; review flags are detailed in the catalogue. Figures are raster illustrations, not additional measurements.','small'))
            story+=[PageBreak(),p('Processing state and before/after overview','h1')]
            story.append(p('Colour limits are display ranges (normally 2nd-98th percentiles), not the minimum/maximum observations. Saturated targets can exceed the colour scale; contact elevations and source observations retain their actual values.','small'))
            story+=pair(first,second,f'Original accepted soundings versus the selected correction/filtering state. Shared bathymetry colour range {first["levels"][0]:.4g} to {first["levels"][1]:.4g} m (Z up). No interpolation. Pixel size {first["resolution"]:.4g} m. The before image is unweighted; the after image follows the selected gridding/beam settings.')
            if solution:
                rows=[['Spatial holdout','Before','After']]
                for key,label in (('rmse','RMS (m)'),('mae','Mean absolute error (m)'),('nmad','NMAD (m)'),('p95_abs','P95 absolute residual (m)')):
                    rows.append([label,fmt(solution.get('holdout',{}).get('before',{}).get(key),5),fmt(solution.get('holdout',{}).get('after',{}).get(key),5)])
                story.append(table(rows,[240,132,132]));story.append(p('Model: '+solution.get('model','unknown')+'; created '+solution.get('created','unknown')+'; safe to apply: '+str(solution.get('safe_to_apply'))+'; meets tolerance: '+str(solution.get('meets_tolerance'))))
                story.append(p('Solver/filter parameters: '+json.dumps(solution.get('options',{}),ensure_ascii=False,sort_keys=True)))
                for warning in solution.get('warnings',[]):story.append(p(warning,'small'))
            else:story.append(p('No correction model was selected. Before/after data are identical unless a separately recorded example states otherwise.'))
            if progress:progress(.16,'Create representative original/corrected data images')
            bounds=options.area_bbox
            if bounds is None:
                a=overview.layers.get('Overlap spread');good=np.isfinite(a) if a is not None else np.zeros_like(overview.layers['Bathymetry'],dtype=bool)
                score=np.where(good,a,-np.inf) if good.any() else np.where(np.isfinite(overview.layers['Bathymetry']),overview.layers.get('Sounding density',np.zeros_like(good)), -np.inf)
                row,col=np.unravel_index(np.argmax(score),score.shape);x=overview.extent[0]+(col+.5)*overview.resolution;y=overview.extent[1]+(row+.5)*overview.resolution;r=max(12.,min(40.,max(overview.extent[2]-overview.extent[0],overview.extent[3]-overview.extent[1])*.15));bounds=(x-r,y-r,x+r,y+r);example_label='Automatic overlap/density example (illustrative, not a statistical sample)'
            else:example_label='Selected inspection area'
            first,second,_,_=map_pair(project,folder,'detail',bounds,options.area_ids,solution,options.example_style,options.detail_resolution,cancel=cancel,background_metres=options.background_metres,illumination=options.illumination,levels=options.example_levels)
            story+=[PageBreak(),p('Representative data example','h1'),p(example_label)]
            story+=pair(first,second,f'Shared {first["style"]} colour scale; {first["resolution"]:.4g} m illustration pixels; bounds '+', '.join(f'{v:.3f}' for v in first['extent'])+' m. Original sources remain at their native resolution.')
            if options.section_start is not None and options.section_end is not None:
                try:
                    section=profile_comparison(project,options.section_start,options.section_end,options.section_width,options.area_ids,solution,cancel=cancel)
                    item=section_image(section,folder/'section.png',{s['id']:s['name'] for s in active});assets.append(item);story.append(image(item['path'],504));story.append(p(f'Current A-B section: {item["before_count"]:,} original / {item["after_count"]:,} after, {item["width"]:g} m corridor. Common elevation scale; no averaging or smoothing.','small'))
                except Exception as exc:
                    check_cancel(cancel);warnings.append('Section illustration unavailable: '+str(exc));story.append(p(warnings[-1]))
            if options.include_saved_examples:
                for example_path in sorted((project.root/'reports'/'examples').glob('*/example.json')):
                    check_cancel(cancel)
                    try:
                        example=json.loads(example_path.read_text('utf-8'));b=dict(example['before']);a=dict(example['after'])
                        for item in (b,a):
                            resolved=_project_image(project,item['path'])
                            if digest(resolved)!=item['sha256']:raise ValueError('Saved image checksum changed.')
                            item['path']=str(resolved)
                        story+=[PageBreak(),p('Saved processing example','h1'),p(example['name'],'h2'),p(f'{example["created"]}; state: {example["state"]}; model: {example.get("solution_model")}; correction: {example.get("solution_created")}')]
                        story+=pair(b,a,f'Historical captured example, {b["resolution"]:.4g} m pixels. It retains its original correction state and is not regenerated from the current model.')
                        snapshot.setdefault('saved_examples',[]).append(example)
                        if example.get('section'):
                            item=dict(example['section']);item['path']=str(_project_image(project,item['path']))
                            if digest(item['path'])!=item['sha256']:raise ValueError('Saved section checksum changed.')
                            story.append(image(item['path'],504));assets.append(item)
                    except Exception as exc:warnings.append('Saved example '+example_path.parent.name+': '+str(exc));story.append(p(warnings[-1]))
            if options.include_contacts:
                story+=[PageBreak(),p('Contact catalogue','h1'),p(f'{len(snapshot["contacts"])} picked contacts. All are listed, including picks requiring review or belonging to removed/superseded sources.')]
                if not snapshot['contacts']:story.append(p('No contacts have been picked in this project.'))
                for number,contact in enumerate(snapshot['contacts'],1):
                    check_cancel(cancel)
                    if progress:progress(.3+.45*number/max(1,len(snapshot['contacts'])),f'Contact {number}/{len(snapshot["contacts"])}: images and source evidence')
                    if number>1:story.append(PageBreak())
                    evidence=contact_evidence(project,contact,solution,options,cancel);contact_results.append(evidence)
                    story+=[p(f'Contact {number}: {contact["interpretation"]}','h2'),p('Stable ID: '+contact['id'],'small')]
                    x=evidence['report_x'] if evidence['located'] else contact['x'];y=evidence['report_y'] if evidence['located'] else contact['y']
                    rows=[['Field','Recorded evidence'],['Location (projected m)',f'X {x:.3f}; Y {y:.3f}; {project.config.crs}'],['WGS84 location',f'Longitude {fmt(evidence.get("longitude"),7)}; latitude {fmt(evidence.get("latitude"),7)}'],['Stored pick elevation (m, Z up)',fmt(contact['z'])],['Report-state elevation (m, Z up)',fmt(evidence['report_z'])],['Depth below stated water surface (m)',fmt(evidence['depth']) if options.water_surface_elevation is not None else 'Unknown - water surface not specified'],['Vertical reference',project.config.vertical_datum],['Source observation',f'Swath {contact["sid"]}; original record {contact["point_index"]}'],['Interpretation / confidence / review',f'{contact["interpretation"]}; {contact["confidence"]}; '+('REVIEW REQUIRED' if contact['needs_review'] else 'review flag clear')],['Recorded by / date',f'{contact.get("reviewer") or "not specified"}; {contact["created"]}'],['Dimensions / orientation (as entered)',contact.get('dimensions','{}')]]
                    story.append(table(rows,[174,330]));story.append(p(evidence['status'],'small'))
                    if contact.get('notes'):story.append(p('Notes: '+contact['notes']))
                    marker=(x,y,str(number));r=options.contact_half_width;area=(x-r,y-r,x+r,y+r)
                    try:
                        before,close,_,_=map_pair(project,folder,f'contact_{number}_close',area,solution=solution,style='Bathymetry',pixel=options.detail_resolution,marker=marker,cancel=cancel)
                        r=options.context_half_width;_,context,_,_=map_pair(project,folder,f'contact_{number}_context',(x-r,y-r,x+r,y+r),solution=solution,style='Bathymetry',pixel=options.detail_resolution,marker=marker,cancel=cancel)
                        story+=pair(close,context,'Left: contact close-up. Right: surrounding bottom. Both show the selected report state, north up, with a marked contact location; illustration pixels '+f'{close["resolution"]:.4g} / {context["resolution"]:.4g} m. No gap interpolation.',labels=('Contact close-up','Surrounding bottom'))
                        if close['valid_cells']==0:story.append(p('No retained observations occur in the close-up. The marker is a stored location, not a newly imaged object.'))
                        if not evidence['located']:story.append(p('These images are centred on the stored, unverified location. They are not a newly verified relocation of the contact.'))
                    except Exception as exc:
                        check_cancel(cancel);warnings.append(f'Contact {number} data images unavailable: {exc}');story.append(p(warnings[-1]))
                    if options.include_saved_contact_images:
                        try:
                            saved=_project_image(project,f'contact_images/{contact["id"]}.png')
                            story+=[PageBreak(),p(f'Contact {number}: original saved pick screenshot','h2'),p(contact['id'],'small'),image(saved,400),p('Historical UI screenshot saved when this contact was created; its displayed state can differ from the report state.','small')]
                            assets.append(dict(path=str(saved),sha256=digest(saved),role='historical contact screenshot'))
                        except FileNotFoundError:story.append(p('No original pick screenshot was stored. The data views above were generated for this report.','small'))
                        except Exception as exc:warnings.append(f'Contact {number} saved screenshot: {exc}');story.append(p(warnings[-1]))
            story+=[PageBreak(),p('Source lineage and coordinate operations','h1')]
            for s in snapshot['sources']:
                meta=s['metadata'];opts=s['options'];declared=opts.get('declared_crs')
                try:declared=CRS(declared).to_string() if declared else None
                except Exception:pass
                story.append(p(f'{s["id"]}: {s["name"]} ({s["status"]})','h2'))
                story.append(p(f'{s["n"]:,} records; {meta.get("format","unknown")} input; source group {s.get("selector")}; created {s.get("created")}'))
                story.append(p('Source: '+s['source'],'small'));story.append(p('SHA-256: '+str(meta.get('sha256','not recorded')),'small'))
                printable=dict(opts,declared_crs=declared);story.append(p('Import / coordinate options: '+json.dumps(printable,ensure_ascii=False,sort_keys=True),'small'))
            story+=[PageBreak(),p('Adjustment stages and per-swath coefficients','h1')]
            activated={e['parameters'].get('created') for e in snapshot['history'] if e['action']=='activate_adjustment' and isinstance(e['parameters'],dict)}
            for stage in snapshot['adjustment_stages']:
                item=stage['solution'];created=item.get('created');status='currently accepted' if (snapshot['active_solution'] or {}).get('created')==created else ('accepted previously' if created in activated else 'candidate / acceptance not recorded')
                story.append(p(f'{item.get("model")} | {created} | {status}','h2'))
                h=item.get('holdout',{});story.append(p(f'Holdout RMS {fmt(h.get("before",{}).get("rmse"),5)} to {fmt(h.get("after",{}).get("rmse"),5)} m; safe to apply {item.get("safe_to_apply")}; file {stage["file"]}','small'))
                story.append(p('Parameters: '+json.dumps(item.get('options',{}),sort_keys=True),'small'))
                rows=[['Swath','Knot / origin','Coefficients','Reference']]
                for sid,coef in item.get('corrections',{}).items():
                    if 'coefficients' in coef:
                        for knot,abc in zip(coef['knots'],coef['coefficients']):rows.append([sid,f'{knot:.8g} ({coef.get("along_kind","along units")})',f'a={abc[0]:.8g}; b={abc[1]:.8g}; c={abc[2]:.8g}; u in {coef.get("units")}',coef.get('fixed')])
                    else:rows.append([sid,f'X0 {coef.get("x0")}; Y0 {coef.get("y0")}',f'bias={coef.get("bias")}; sx={coef.get("sx")}; sy={coef.get("sy")}',coef.get('fixed')])
                story.append(table(rows,[42,126,284,52]))
            if not snapshot['adjustment_stages']:story.append(p('No saved adjustment stages were found.'))
            story+=[PageBreak(),p('Complete recorded processing chronology','h1'),p('Every recorded project event is listed below. Older releases did not record every export or preview. Operations performed outside Lacus cannot be reconstructed. Saved solver files supplement the chronology above.')]
            for event in snapshot['history']:
                story.append(p(f'{event["id"]} | {event["created"]} | {event["action"]}','h2'))
                story.append(p(json.dumps(event['parameters'],ensure_ascii=False,sort_keys=True),'small'))
            story+=[p('Software and reproducibility','h1'),p(json.dumps(snapshot['dependencies'],sort_keys=True),'small'),p('A complete processing snapshot accompanies this PDF as '+audit_path.name+'. It contains full source metadata, selected/accepted models, stored contacts, event parameters and image checksums. Contact records were not altered during report generation.')]
            story.append(table([['Project configuration','Value']]+[[k,v] for k,v in snapshot['project'].items()],[190,314]))
            for warning in snapshot['issues']+warnings:story.append(p('Report note: '+warning,'small'))
            if progress:progress(.82,'Lay out and embed report figures, contacts and processing records')
            doc.build(story,onFirstPage=page,onLaterPages=page);check_cancel(cancel)
            snapshot['contact_evidence']=contact_results;snapshot['report_warnings']=warnings;snapshot['figures']=[{k:v for k,v in item.items() if k!='path'} for item in assets]
            snapshot['output']=dict(pdf=str(path),sha256=digest(temp),bytes=temp.stat().st_size)
            audit_temp.write_text(json.dumps(snapshot,indent=2,ensure_ascii=False,allow_nan=False)+'\n',encoding='utf-8')
            if not temp.read_bytes()[:8].startswith(b'%PDF-'):raise RuntimeError('PDF generation did not produce a valid PDF header.')
            temp.replace(path);published=True;audit_temp.replace(audit_path)
            project.record('export_pdf_report',dict(path=str(path),audit=str(audit_path),sha256=snapshot['output']['sha256'],state=options.state,solution_created=(solution or {}).get('created'),contacts=len(contact_results),figure_count=len(assets)))
            if progress:progress(1,'PDF report and complete processing snapshot saved')
            return str(path)
        except BaseException:
            temp.unlink(missing_ok=True);audit_temp.unlink(missing_ok=True)
            if published:path.unlink(missing_ok=True);audit_path.unlink(missing_ok=True)
            raise
