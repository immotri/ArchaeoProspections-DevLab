"""Guided, map-first workspace with bounded background work."""
from dataclasses import replace
from pathlib import Path
import json
import math
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore,QtGui,QtWidgets as W
from .project import Project,atomic_json,utc_now
from .views import query_points,query_points_full,hillshade
from .mapcache import cached_raster_view,prepare_maps,MapCache,raster_estimate,automatic_resolution,CacheNotReady
from .overview import swath_footprints
from .display import STYLE_HELP,style_levels
from .targets import TargetOptions,search_targets,candidate_rows,review_candidate,areas,save_area


class WorkspaceMixin:
    def build_workspace(self,layout):
        self._fit_display=True;self._keep_view=False;self._setting_map=False;self.manual_levels={};self.background_metres=5.;self.illumination=(315.,40.);self.auto_min_pixel=.25;self.target_rows=[];self.target_run=None
        self.map_worker=None;self.map_request_epoch=0
        old=layout.itemAt(1).layout()
        while old.count():
            item=old.takeAt(0)
            if item.widget():item.widget().hide();item.widget().deleteLater()
        panel=W.QFrame();panel.setObjectName('card');box=W.QVBoxLayout(panel);box.setContentsMargins(9,7,9,7);row=W.QHBoxLayout();box.addLayout(row)
        project=W.QPushButton('Project ▾');menu=W.QMenu(project)
        for title,fn in [('New project…',self.new_project),('Open project…',self.open_project),('Review / import LAS or FAU…',self.import_sources),('Undo latest coordinate repair',self.undo_coordinate_repair),('Open separate geometry checker',self.open_checker),('Synthetic example…',self.make_demo),('OPALS assessment',self.show_opals)]:menu.addAction(title,fn)
        project.setMenu(menu);row.addWidget(project);self.workflow_buttons=[]
        for i,title in enumerate(('1  Check positions','2  Explore maps','3  Match swaths','4  Review targets','5  Export and report')):
            b=W.QPushButton(title);b.setCheckable(True);b.clicked.connect(lambda checked=False,index=i:self.workflow_stage(index));row.addWidget(b,1);self.workflow_buttons.append(b)
        bottom=W.QHBoxLayout();self.workflow_note=W.QLabel();self.workflow_note.setWordWrap(True);bottom.addWidget(self.workflow_note,1);self.workflow_action=W.QPushButton();bottom.addWidget(self.workflow_action);self.workflow_action.clicked.connect(self.workflow_primary);box.addLayout(bottom);layout.insertWidget(1,panel)
        self.correction_controls=W.QWidget();correction_row=W.QHBoxLayout(self.correction_controls);correction_row.setContentsMargins(0,0,0,0)
        for title,fn in [('Show correction QC',self.leveling_qc),('Accept inspected correction',self.apply_candidate),('Restore original data',self.restore_raw)]:
            b=W.QPushButton(title);b.clicked.connect(fn);correction_row.addWidget(b)
        box.addWidget(self.correction_controls)
        for value in self.metrics.values():value.setStyleSheet('font-size:17px; font-weight:600')
        center=self.splitter.widget(1);cv=center.layout()
        self.corrected.setText('Show corrected data');self.state_badge=W.QLabel('Original data');cv.itemAt(0).layout().insertWidget(3,self.state_badge)
        self.tabs.setTabText(0,'Bathymetry maps');self.tabs.setTabText(3,'Swath positions')
        for b in self.splitter.widget(0).findChildren(W.QPushButton):
            if b.text()=='Inspect / repair coordinates':b.hide()
            elif b.text()=='All':b.setText('Show all')
            elif b.text()=='Isolate':b.setText('Show selected')
            elif b.text()=='All':b.setText('Show all')
            elif b.text()=='Isolate':b.setText('Show selected')
        self.style_help=W.QLabel();self.style_help.setWordWrap(True);self.style_help.setStyleSheet('color:#9eb6c7');cv.insertWidget(1,self.style_help)
        self.layer.currentTextChanged.connect(self.update_style_help)
        advanced=W.QGroupBox('Optional 3D inspection');advanced.setCheckable(True);advanced.setChecked(False);self.three_d_controls=W.QWidget();adv=W.QHBoxLayout(self.three_d_controls);adv.setContentsMargins(3,3,3,3)
        for widget in (self.quality_view,self.detail,self.cloud_colour,self.zfactor):adv.addWidget(widget)
        for b in center.findChildren(W.QPushButton):
            if b.text() in ('3D orbit','Top view'):adv.addWidget(b)
        group=W.QVBoxLayout(advanced);group.setContentsMargins(3,3,3,3);group.addWidget(self.three_d_controls);self.three_d_controls.hide();advanced.toggled.connect(self.three_d_controls.setVisible);cv.insertWidget(3,advanced);self.three_d_group=advanced;advanced.hide()
        self.grid_resolution.setToolTip('Map pixel size in metres. Zero chooses detail automatically as you zoom. Every map cell uses all original accepted observations; there is no point-cloud sampling.')
        self.grid_resolution.setSpecialValueText('Pixels: automatic');self.detail.setToolTip('This option changes only 3D observation loading. Maps always read all source observations at the displayed pixel size.')
        self.detail_status.setSizePolicy(W.QSizePolicy.Policy.Ignored,W.QSizePolicy.Policy.Preferred)
        detail_layout=cv.itemAt(2).layout()
        self.auto_detail=W.QCheckBox('Load map detail as I zoom');self.auto_detail.setChecked(True)
        settings=W.QPushButton('Map settings…');settings.clicked.connect(self.map_settings)
        if detail_layout:
            detail_layout.insertWidget(0,W.QLabel('Map pixels:'));detail_layout.addWidget(self.auto_detail);detail_layout.addWidget(settings)
        self.swath_search=W.QLineEdit();self.swath_search.setPlaceholderText('Find swath name / ID…');self.swath_search.setToolTip('Filters the list only; checked swaths remain visible in maps.');self.swath_search.textChanged.connect(self.filter_swaths)
        left=self.splitter.widget(0).layout();left.insertWidget(0,self.swath_search)
        self.position_action=W.QPushButton('Check / repair selected source CRS…');self.position_action.clicked.connect(self.repair_coordinates);left.insertWidget(1,self.position_action)
        self.area_box=W.QComboBox();self.area_box.addItem('Saved areas of interest…',None);self.area_box.activated.connect(self.open_area)
        save=W.QPushButton('Save visible area…');save.clicked.connect(self.capture_area);left.addWidget(self.area_box);left.addWidget(save)
        target=W.QWidget();tv=W.QVBoxLayout(target);row=W.QHBoxLayout();tv.addLayout(row)
        for title,fn in [('Search target maps…',self.target_search),('View on map',self.target_preview),('Pick contact here',self.target_pick),('Mark reviewed',lambda:self.target_status('reviewed')),('Reject candidate',lambda:self.target_status('rejected'))]:
            b=W.QPushButton(title);b.clicked.connect(fn);row.addWidget(b)
        self.target_summary=W.QLabel('No target search yet. Search uses a stated analysis pixel size, independently of the display overview.');self.target_summary.setWordWrap(True);tv.addWidget(self.target_summary)
        self.target_table=W.QTableWidget(0,6);self.target_table.setHorizontalHeaderLabels(['Candidate','Relief (m)','Easting','Northing','Swaths','Review']);self.target_table.horizontalHeader().setSectionResizeMode(W.QHeaderView.ResizeMode.Stretch);self.target_table.setSelectionBehavior(W.QAbstractItemView.SelectionBehavior.SelectRows);self.target_table.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers);self.target_table.cellDoubleClicked.connect(self.target_preview);tv.addWidget(self.target_table)
        self.target_widget=target;self.bottom.addTab(target,'Target review');self.candidate_markers=pg.ScatterPlotItem(symbol='o',size=12,pen=pg.mkPen('#ffce76',width=2),brush=None);self.candidate_markers.setZValue(90);self.map.addItem(self.candidate_markers,ignoreBounds=True)
        self.target_offset=0
        original_left=self.splitter.widget(0);self.left_pages=W.QStackedWidget();self.splitter.replaceWidget(0,self.left_pages);self.left_pages.addWidget(original_left)
        target_side=W.QWidget();side=W.QVBoxLayout(target_side);side.setContentsMargins(0,0,5,0)
        title=W.QLabel('TARGET CANDIDATES');title.setObjectName('section');side.addWidget(title)
        self.target_side_summary=W.QLabel('Run a target search to build the review list.');self.target_side_summary.setWordWrap(True);side.addWidget(self.target_side_summary)
        search=W.QPushButton('Search target maps…');search.clicked.connect(self.target_search);side.addWidget(search)
        page=W.QHBoxLayout();side.addLayout(page)
        for text,direction in [('Previous page',-1),('Next page',1)]:
            b=W.QPushButton(text);b.clicked.connect(lambda checked=False,d=direction:self.target_page(d));page.addWidget(b)
        self.target_tree=W.QTreeWidget();self.target_tree.setHeaderLabels(['Candidate / relief','Review']);self.target_tree.setRootIsDecorated(False);self.target_tree.header().setSectionResizeMode(0,W.QHeaderView.ResizeMode.Stretch);side.addWidget(self.target_tree,2)
        self.target_details=W.QTextBrowser();self.target_details.setMaximumHeight(180);side.addWidget(self.target_details,1)
        for text,fn in [('View selected target on map',self.target_preview),('Pick contact at target',self.target_pick),('Mark reviewed',lambda:self.target_status('reviewed')),('Reject candidate',lambda:self.target_status('rejected'))]:
            b=W.QPushButton(text);b.clicked.connect(fn);side.addWidget(b)
        self.left_pages.addWidget(target_side);self.target_tree.itemSelectionChanged.connect(self.select_target_tree)
        self.inspection_panels=W.QCheckBox('Show sections / contacts / log');self.inspection_panels.toggled.connect(self.bottom.setVisible)
        if detail_layout:detail_layout.addWidget(self.inspection_panels)
        self.bottom.hide()
        self.detail_timer=QtCore.QTimer(self);self.detail_timer.setSingleShot(True);self.detail_timer.timeout.connect(self.smart_zoom)
        for plot in (self.map,self.before,self.after):plot.plotItem.vb.sigRangeChangedManually.connect(lambda *_:self.detail_timer.start(350) if self.auto_detail.isChecked() and not self._setting_map else None)
        self.tabs.currentChanged.connect(self.view_requested);self.quality_view.currentIndexChanged.connect(self.view_requested)
        self.workflow_stage(1);self.update_style_help()

    def undo_coordinate_repair(self):
        if not self.require() or self.worker:return
        try:
            result=self.project.undo_coordinate_repair();self.set_project(Project(self.project.root));self.workflow_stage(0);self.log_message(f'Restored source groups {result["restored"]}; contacts require review.')
        except Exception as exc:self.error(str(exc))

    def open_checker(self):
        from .checker_gui import CheckerWindow
        self.checker_window=CheckerWindow();self.checker_window.show()

    def workflow_stage(self,index):
        self.workflow_index=index
        for i,b in enumerate(self.workflow_buttons):b.setChecked(i==index)
        notes=(
            ('Review source CRS labels and positions before processing. Wrong labels are repaired separately from swath height matching.','Review / import files…'),
            ('Use bathymetry, shade and local-relief maps. Zoom for detail; pixel size is always shown. Prepare reusable maps once for frequent inspection.','Prepare survey maps…'),
            ('Estimate a relative correction, inspect paired maps and sections, then accept it. Original observations remain available.','Estimate swath correction…'),
            ('Search full-data maps at an explicit resolution. Review candidates on detailed maps and resolve contacts against original soundings.','Search target maps…'),
            ('Export the whole survey or a saved inspection area at a chosen pixel size, then create a processing/contact report.','Export products…'))
        self.workflow_note.setText(notes[index][0]);self.workflow_action.setText(notes[index][1]);self.tabs.setCurrentIndex(3 if index==0 else (2 if index==2 else 0));self.quality_view.setCurrentIndex(0)
        self.correction_controls.setVisible(index==2)
        self.left_pages.setCurrentIndex(1 if index==3 else 0);self.inspection_panels.setChecked(index==2)
        for value in self.metrics.values():value.parentWidget().setVisible(index!=3)
        self.mode.setCurrentText('Pick contact' if index==3 else 'Navigate')
        if index==3:
            self.bottom.setCurrentWidget(self.target_widget);self.layer.setCurrentText('Local relief')
            if self.project:self.refresh_targets(self.target_run['id'] if self.target_run else None)
    def workflow_primary(self):
        (self.import_sources,self.prepare_survey_maps,self.adjust,self.target_search,self.export_menu)[self.workflow_index]()
    def update_style_help(self,*_):
        self.style_help.setText(STYLE_HELP.get(self.layer.currentText(),''))
    def filter_swaths(self,text):
        for i in range(self.swaths.count()):
            item=self.swaths.item(i);item.setHidden(text.casefold() not in item.text().casefold())
    def view_requested(self,*_):
        cloud=self.tabs.currentIndex()==1 or (self.tabs.currentIndex()==0 and self.quality_view.currentIndex()!=0)
        self.three_d_group.setVisible(cloud)
        if cloud:self.three_d_group.setChecked(True)
        if not self.project or self.frame is None:return
        compare=self.tabs.currentIndex()==2
        if (cloud and not len(self.loaded_points)) or (compare and self.rawframe is None):self.timer.start(10)
    def smart_zoom(self):
        if not self.project or not self.auto_detail.isChecked() or self.tabs.currentIndex() not in (0,2):return
        plot=self.before if self.tabs.currentIndex()==2 else self.map;xr,yr=plot.viewRange();self._keep_view=True;self.render((xr[0],yr[0],xr[1],yr[1]))

    def render_maps(self,bbox=None):
        if not self.project or not self.project.swaths():return
        if self.worker:
            self.render_pending=True;self.pending_bbox=bbox;self.render_cached_during_job(bbox);return
        self.map_request_epoch+=1
        ids=self.selected_ids()
        if not ids:self.message.setText('Check at least one swath in the list to display its data.');return
        project=self.project;solution=(self.candidate or project.active_solution()) if self.corrected.isChecked() else None;area=bbox or project.bounds(ids)
        pixel=self.grid_resolution.value() or automatic_resolution(area,min_resolution=self.auto_min_pixel,max_pixels=min(800000,project.config.memory_budget_mb*1024**2//768));cloud_needed=self.tabs.currentIndex()==1 or (self.tabs.currentIndex()==0 and self.quality_view.currentIndex()!=0);compare=self.tabs.currentIndex()==2;full=cloud_needed and self.detail.currentIndex()==1
        scale=self.background_metres;known=getattr(self,'footprints',[]);keep_view=self._keep_view;self._keep_view=False
        def work(progress,cancel):
            frame=cached_raster_view(project,area,ids,solution,pixel,scale_metres=scale,progress=lambda f,m:progress(.65*f,m),cancel=cancel)
            raw=cached_raster_view(project,area,ids,resolution=frame.resolution,scale_metres=scale,progress=lambda f,m:progress(.65+.25*f,m),cancel=cancel) if solution and compare else (frame if not solution else None)
            points=np.empty((0,10))
            if cloud_needed:points=query_points_full(project,area,ids,solution,cancel) if full else query_points(project,area,ids,solution,budget=project.config.display_points,cancel=cancel)
            return raw,frame,points,known or swath_footprints(project,cancel=cancel)
        def done(value):
            if self.project is not project:return
            self.rawframe,self.frame,points,self.footprints=value;self.loaded_points=points;self.loaded_full=full;self.loaded_solution=solution;self.inspection_bbox=area
            self.cloud.set_points(points,full_resolution=full);self.quality_cloud.set_points(points,full_resolution=full);self._fit_display=not keep_view;self._setting_map=True
            try:self.display_frame();self.draw_overview()
            finally:self._setting_map=False
            info=getattr(self.frame,'cache_info',{});state='Original' if not solution else ('UNACCEPTED PREVIEW' if self.candidate else 'Accepted correction')
            self.state_badge.setText(state);self.state_badge.setStyleSheet('color:'+('#ffce76' if self.candidate and solution else '#66d5c6'))
            self.detail_status.setText(f'Map: {self.frame.resolution:g} m pixels · all source soundings · {state}')
            self.log_message(f'{state} map · {self.frame.resolution:g} m pixels · {info.get("hits",0)} cached / {info.get("misses",0)} new map tiles'+(f' · {len(points):,} 3D observations' if cloud_needed else ' · 3D loading idle'))
            self.update_section_line()
            if self.section_geometry is not None:self.request_section_refresh()
        self.task('Preparing observed-data maps; completed tiles are reusable…',work,done,quiet=True)

    def render_cached_during_job(self,bbox=None):
        # One additional read-only renderer, capped at 64 MiB of planned working
        # arrays. It may only read completed map tiles, never source soundings.
        if self.map_worker or self.frame is None or self.tabs.currentIndex() not in (0,2):return
        from .gui import Worker
        from .views import ResolutionLimit
        ids=self.selected_ids();project=self.project;area=bbox or project.bounds(ids)
        if area is None:return
        solution=(self.candidate or project.active_solution()) if self.corrected.isChecked() else None
        compare=self.tabs.currentIndex()==2;scale=self.background_metres;requested=self.grid_resolution.value() or automatic_resolution(area,min_resolution=self.auto_min_pixel,max_pixels=100000)
        epoch=self.map_request_epoch=self.map_request_epoch+1
        def work(progress,cancel):
            pixel=requested
            for _ in range(12):
                try:
                    cache=MapCache(project,ids,solution,cache_only=True,pixel_limit=64*1024**2//640)
                    frame=cache.frame(area,pixel,scale_metres=scale,cancel=cancel)
                    raw=MapCache(project,ids,cache_only=True,pixel_limit=64*1024**2//640).frame(area,pixel,scale_metres=scale,cancel=cancel) if solution and compare else (frame if not solution else None)
                    return raw,frame
                except (CacheNotReady,ResolutionLimit):pixel*=2
            return None
        worker=Worker(work,self);self.map_worker=worker;self.workers.append(worker)
        def done(value):
            self.map_worker=None
            if not value or self.project is not project or epoch!=self.map_request_epoch:return
            self.rawframe,self.frame=value;self.loaded_solution=solution;self.inspection_bbox=area;self._fit_display=not self._keep_view;self._keep_view=False;self._setting_map=True
            try:self.display_frame()
            finally:self._setting_map=False
            self.detail_status.setText(f'Cached {self.frame.resolution:g} m map while processing · requested detail stays queued')
        def failed(message):self.map_worker=None
        worker.done.connect(done);worker.failed.connect(failed);worker.finished.connect(lambda:self.workers.remove(worker) if worker in self.workers else None);worker.finished.connect(worker.deleteLater);worker.start()

    def batch_import_sources(self):
        if not self.require() or self.worker:return
        from .preflight import inspect_batch
        from .preflight_gui import PreflightDialog
        from .ingest import import_file
        paths,_=W.QFileDialog.getOpenFileNames(self,'Review all survey files before import','','Point clouds (*.las *.laz *.fau *.fau1 *.fu2)')
        if not paths:return
        project=self.project
        def ready(entries):
            dialog=PreflightDialog(entries,project.config.crs,self)
            if dialog.exec()!=W.QDialog.DialogCode.Accepted:dialog.deleteLater();return
            inputs=dialog.inputs();review=dict(created=utc_now(),project_crs=project.config.crs,entries=dialog.entries,diagnostics=dialog.diagnostics);dialog.deleteLater()
            review_path=project.root/'reports'/('import_review_'+utc_now().replace(':','-')+'.json');atomic_json(review_path,review)
            project.record('review_import_coordinates',dict(path=str(review_path.relative_to(project.root)),files=len(inputs)))
            def work(progress,cancel):
                failures=[]
                for i,(path,opts) in enumerate(inputs):
                    from .project import Cancelled
                    try:import_file(project,path,opts,lambda f,m:progress((i+f)/len(inputs),m),cancel)
                    except Cancelled:raise
                    except Exception as exc:failures.append(dict(source=path,error=str(exc)))
                if failures:project.record('batch_import_failures',dict(failures=failures))
                return Project(project.root),failures
            def imported(value):
                self.set_project(value[0]);self.workflow_stage(0)
                if value[1]:self.error(f'{len(value[1])} files failed; completed swaths are retained.\n'+ '\n'.join(Path(f['source']).name+': '+f['error'] for f in value[1][:8]))
            self.task('Import reviewed sources; completed files can be resumed…',work,imported)
        self.task('Inspect file headers and approximate positions before full import…',lambda p,c:inspect_batch(paths,project.config.crs,p,c),ready)

    def prepare_survey_maps(self):
        if not self.require() or self.worker:return
        resolution,ok=W.QInputDialog.getDouble(self,'Prepare reusable survey maps','Map pixel size (m). 0.5 m is a starting overview; use finer pixels for small targets. Existing tiles are reused:',.5,.025,32,3)
        if not ok:return
        project=self.project;solution=project.active_solution();ids=self.selected_ids();cache=MapCache(project,ids,solution);count=len(cache.coordinates(resolution))
        estimate=count*256**2*4*11*(2 if solution else 1)
        message=f'{count:,} occupied map blocks at {resolution:g} m.\nUp to {estimate/1024**3:.2f} GiB before compression; accepted and original maps.\nThe first preparation reads source data. Completed tiles survive cancellation. Continue?'
        if W.QMessageBox.question(self,'Map preparation estimate',message)!=W.QMessageBox.StandardButton.Yes:return
        self.task('Prepare reusable survey maps…',lambda p,c:prepare_maps(project,resolution,ids,solution,progress=p,cancel=c),lambda result:self.log_message(f'Maps ready: {result["new_blocks"]} new / {result["hits"]} reused blocks at {resolution:g} m'))

    def map_settings(self):
        if self.worker:return self.error('Finish or cancel the current task before changing map/resource settings.')
        dialog=W.QDialog(self);dialog.setWindowTitle('Map appearance and processing resources');form=W.QFormLayout(dialog)
        note=W.QLabel('Appearance changes do not change source soundings or the accepted correction.');note.setWordWrap(True);form.addRow(note)
        low,high=self.manual_levels.get(self.layer.currentText(),getattr(self,'current_map_levels',(0.,1.)))
        manual=W.QCheckBox('Use a fixed colour range for this style');manual.setChecked(self.layer.currentText() in self.manual_levels);form.addRow(manual)
        fields=[]
        for title,value,lo,hi in [('Colour minimum',low,-1e9,1e9),('Colour maximum',high,-1e9,1e9),('Light azimuth (degrees)',self.illumination[0],0,360),('Light elevation (degrees)',self.illumination[1],1,89),('Local background scale (m)',self.background_metres,.25,100),('Minimum automatic map pixels (m)',self.auto_min_pixel,.025,4)]:
            box=W.QDoubleSpinBox();box.setDecimals(3);box.setRange(lo,hi);box.setValue(value);form.addRow(title,box);fields.append(box)
        memory=W.QSpinBox();memory.setRange(64,65536);memory.setSuffix(' MiB');memory.setValue(self.project.config.memory_budget_mb if self.project else 512);form.addRow('Working-array memory budget',memory)
        note=W.QLabel('The local background supports relief interpretation only. Shoalest return retains proud features and spikes. Automatic pixels increase when viewing a large area; use a smaller region for fine inspection.');note.setWordWrap(True);form.addRow(note)
        buttons=W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Ok|W.QDialogButtonBox.StandardButton.Cancel);buttons.accepted.connect(dialog.accept);buttons.rejected.connect(dialog.reject);form.addRow(buttons)
        if dialog.exec()!=W.QDialog.DialogCode.Accepted:dialog.deleteLater();return
        if manual.isChecked() and fields[1].value()<=fields[0].value():dialog.deleteLater();return self.error('Colour maximum must exceed its minimum.')
        if manual.isChecked():self.manual_levels[self.layer.currentText()]=(fields[0].value(),fields[1].value())
        else:self.manual_levels.pop(self.layer.currentText(),None)
        self.illumination=(fields[2].value(),fields[3].value());self.background_metres=fields[4].value();self.auto_min_pixel=fields[5].value()
        if self.project and memory.value()!=self.project.config.memory_budget_mb:
            cfg=replace(self.project.config,memory_budget_mb=memory.value(),chunk_points=min(self.project.config.chunk_points,max(1000,memory.value()*1024**2//(50*12))))
            cfg.validate()
            with self.project.lock():atomic_json(self.project.root/'project.json',cfg.__dict__);self.project.config=cfg
            self.project.record('configure_resources',dict(memory_budget_mb=cfg.memory_budget_mb,chunk_points=cfg.chunk_points))
        if self.project:
            settings=dict(background_metres=self.background_metres,illumination=list(self.illumination),min_pixel=self.auto_min_pixel,manual_levels=self.manual_levels)
            with self.project.lock():atomic_json(self.project.root/'view_settings.json',settings)
            self.project.record('configure_map_appearance',settings)
        dialog.deleteLater();self.timer.start(10)

    def refresh_workspace(self):
        if not self.project:return
        path=self.project.root/'view_settings.json'
        settings=json.loads(path.read_text()) if path.exists() else {}
        self.background_metres=settings.get('background_metres',5.);self.illumination=tuple(settings.get('illumination',[315.,40.]));self.auto_min_pixel=settings.get('min_pixel',.25);self.manual_levels=settings.get('manual_levels',{});self.target_offset=0
        self.area_box.blockSignals(True);self.area_box.clear();self.area_box.addItem('Saved areas of interest…',None)
        for area in areas(self.project):self.area_box.addItem(area['name'],area)
        self.area_box.blockSignals(False);self.refresh_targets()
    def capture_area(self):
        if not self.project or self.frame is None:return
        name,ok=W.QInputDialog.getText(self,'Save area of interest','Area name:')
        if ok and name.strip():
            xr,yr=self.map.viewRange();save_area(self.project,name,(xr[0],yr[0],xr[1],yr[1]));self.refresh_workspace()
    def open_area(self,*_):
        a=self.area_box.currentData()
        if a:self.tabs.setCurrentIndex(0);self.quality_view.setCurrentIndex(0);self.render((a['xmin'],a['ymin'],a['xmax'],a['ymax']))
    def target_search(self):
        if not self.require() or self.worker:return
        dialog=W.QDialog(self);dialog.setWindowTitle('Search accepted bathymetry maps for target candidates');form=W.QFormLayout(dialog);fields=[]
        for title,value,low,high in [('Analysis pixel size (m)',.25,.025,8),('Local background scale (m)',5.,.5,100),('Minimum proud relief (m)',.2,.01,20),('Minimum candidate spacing (m)',1.,.05,100)]:
            b=W.QDoubleSpinBox();b.setDecimals(3);b.setRange(low,high);b.setValue(value);form.addRow(title,b);fields.append(b)
        extent=W.QComboBox();extent.addItems(['All checked swaths','Current map area']);form.addRow('Search extent',extent)
        note=W.QLabel('This search reads every accepted sounding at the chosen map pixel size. It is independent of a coarse overview. Results are candidates for manual review; positive relief can also be noise, swath seams or vegetation. It uses the accepted correction, never an unaccepted preview.');note.setWordWrap(True);form.addRow(note)
        buttons=W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Ok|W.QDialogButtonBox.StandardButton.Cancel);buttons.accepted.connect(dialog.accept);buttons.rejected.connect(dialog.reject);form.addRow(buttons)
        if dialog.exec()!=W.QDialog.DialogCode.Accepted:dialog.deleteLater();return
        options=TargetOptions(*(b.value() for b in fields));bbox=self.inspection_bbox if extent.currentIndex() else None;dialog.deleteLater();project=self.project;ids=self.selected_ids();solution=project.active_solution()
        self.task('Searching full-data target maps; completed map tiles are reusable…',lambda p,c:search_targets(project,options,ids,solution,bbox,p,c),self.show_target_results)
    def show_target_results(self,result):
        self.workflow_stage(3);self.refresh_targets(result['id'])
    def refresh_targets(self,run=None):
        if not self.project:return
        if run is not None and (not self.target_run or self.target_run['id']!=run):self.target_offset=0
        self.target_run,self.target_rows=candidate_rows(self.project,run,offset=self.target_offset);self.target_table.setRowCount(len(self.target_rows))
        for i,c in enumerate(self.target_rows):
            for j,value in enumerate((str(i+1),f'{c["relief"]:.3f}',f'{c["x"]:.3f}',f'{c["y"]:.3f}',str(int(c['swaths'] or 0)),c['status'])):self.target_table.setItem(i,j,W.QTableWidgetItem(value))
        if self.target_run:
            current=MapCache(self.project,self.target_run['ids'],self.project.active_solution()).key;stale=current!=self.target_run['state_key']
            self.target_summary.setText(f'{self.target_run["saved"]:,} candidates · {self.target_run["options"]["resolution"]:g} m analysis pixels · rows {self.target_offset+1:,}–{self.target_offset+len(self.target_rows):,}'+(' · SEARCH CAP REACHED: strongest candidates retained; use smaller areas for further searches' if self.target_run['truncated'] else '')+(' · DATA/CORRECTION CHANGED: rerun before picking' if stale else ' · accepted-state candidates'))
        self.target_tree.blockSignals(True);self.target_tree.clear()
        for i,c in enumerate(self.target_rows):
            item=W.QTreeWidgetItem([f'{i+1} · {c["relief"]:.3f} m',c['status']]);item.setData(0,QtCore.Qt.ItemDataRole.UserRole,i);item.setToolTip(0,f'X {c["x"]:.3f}, Y {c["y"]:.3f}; {c["swaths"] or 0:g} contributing swaths');self.target_tree.addTopLevelItem(item)
        self.target_tree.blockSignals(False);self.target_side_summary.setText(self.target_summary.text())
        self.candidate_markers.setData(x=[c['x'] for c in self.target_rows if c['status']!='rejected'],y=[c['y'] for c in self.target_rows if c['status']!='rejected'])
    def selected_target(self):
        index=self.target_table.currentRow();return self.target_rows[index] if 0<=index<len(self.target_rows) else None
    def target_page(self,direction):
        if self.target_run:
            self.target_offset=max(0,min(max(0,(self.target_run['saved']-1)//1000*1000),self.target_offset+direction*1000));self.refresh_targets(self.target_run['id'])
    def select_target_tree(self):
        item=self.target_tree.currentItem()
        if item is None:return
        index=item.data(0,QtCore.Qt.ItemDataRole.UserRole);self.target_table.selectRow(index);c=self.target_rows[index]
        self.target_details.setPlainText(f'Candidate {index+1}\nRelief: {c["relief"]:.3f} m\nX: {c["x"]:.3f} m\nY: {c["y"]:.3f} m\nElevation: {c["z"]:.3f} m\nContributing swaths: {c["swaths"] or 0:g}\nStatus: {c["status"]}\n\nObserved anomaly candidate. Interpretation requires review against the detailed map and original observations.')
        self.target_preview()
    def target_preview(self,*_):
        c=self.selected_target()
        if c:
            self.tabs.setCurrentIndex(0);self.quality_view.setCurrentIndex(0);self.layer.setCurrentText('Local relief');self.grid_resolution.setValue(self.target_run['options']['resolution']);aspect=max(1.,min(4.,self.map.width()/max(1,self.map.height())));self.render((c['x']-10*aspect,c['y']-10,c['x']+10*aspect,c['y']+10))
    def target_pick(self):
        c=self.selected_target()
        if not c:return
        if MapCache(self.project,self.target_run['ids'],self.project.active_solution()).key!=self.target_run['state_key']:return self.error('The source selection or correction has changed. Rerun the target search before creating contacts from these candidates.')
        self.pick_at(c['x'],c['y'],source_ids=self.target_run['ids'],candidate_id=c['id'])
    def target_status(self,status):
        c=self.selected_target()
        if c:
            index=self.target_table.currentRow();review_candidate(self.project,c['id'],status);self.refresh_targets(self.target_run['id'])
            if self.target_rows:self.target_tree.setCurrentItem(self.target_tree.topLevelItem(min(index+1,len(self.target_rows)-1)))

    def export_product_dialog(self):
        if not self.require() or self.worker:return
        from .product_gui import ProductDialog
        from .visual_export import export_visualisation
        dialog=ProductDialog(self)
        if dialog.exec()!=W.QDialog.DialogCode.Accepted:dialog.deleteLater();return
        style=dialog.style.currentText();pixel=dialog.pixel.value();bbox=dialog.extent.currentData();state=dialog.state.currentData();interpolation=('none','linear','nearest')[dialog.fill.currentIndex()];distance=dialog.distance.value();rendered=dialog.mode.currentIndex()==1;overviews=dialog.overviews.isChecked();dialog.deleteLater()
        solution=self.candidate if state=='preview' else (None if state=='raw' else self.project.active_solution())
        path,_=W.QFileDialog.getSaveFileName(self,'Save one-band '+style,style.replace(' ','_')+'.tif','GeoTIFF (*.tif)')
        if not path:return
        project=self.project;ids=self.selected_ids();levels=self.manual_levels.get(style,getattr(self,'current_map_levels',None) if style==self.layer.currentText() else None);background=self.background_metres;illumination=self.illumination
        self.task(f'Export {style}: {pixel:g} m pixels, {state} data…',lambda p,c:export_visualisation(project,path,style,pixel,ids,solution,interpolation,distance,rendered,levels,bbox,p,c,build_overviews=overviews,background_metres=background,illumination=illumination),lambda result:self.log_message('Saved one-band map, coverage mask and provenance: '+result))
