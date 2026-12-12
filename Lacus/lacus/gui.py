from __future__ import annotations
from dataclasses import asdict,replace
from pathlib import Path
import html
import json
import os
import sys
import threading
import traceback
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore,QtGui,QtWidgets as W
from pyproj import CRS
from .project import Project,Config,Cancelled,POINT_DTYPE,atomic_json,correction
from .readers import ImportOptions,inspect_source,iter_source,validate_reference
from .ingest import import_file
from .views import raster_view,query_points,profile,query_points_full,raw_raster_view,profile_comparison,hillshade
from .section_gui import SectionQC
from .analysis import derived_layers,anomaly_candidates
from .adjustment import AdjustOptions,solve_adjustment
from .contacts import nearest_observations,create_contact,list_contacts,update_contact,refresh_contact,export_contacts
from .exporters import export_las,export_geotiff
from .cloud import make_cloud,PALETTE
from .display import MAP_STYLES,POINT_STYLES,point_values,style_levels,style_lut,CATEGORICAL
from .batch import subsequent_options
from .visual_export import export_visualisation
from .overview import swath_footprints
from .workspace_gui import WorkspaceMixin

pg.setConfigOptions(imageAxisOrder='row-major',background='#0b1725',foreground='#9fb4c8',antialias=False)

STYLE='''
QWidget {background:#101c2b;color:#d7e6f4;font-family:"Segoe UI","DejaVu Sans";font-size:12px;}
QMainWindow {background:#091421;} QLabel#brand {font-size:26px;font-weight:750;letter-spacing:3px;color:#6ce5d5;}
QLabel#subtle {color:#7e9ab2;} QLabel#section {color:#7c9bb5;font-size:10px;font-weight:700;letter-spacing:2px;}
QLabel#metric {font-size:25px;font-weight:650;color:#e5f2fb;}
QFrame#card {background:#142438;border:1px solid #24394e;border-radius:7px;}
QPushButton {background:#1b3045;border:1px solid #304b62;border-radius:5px;padding:8px 11px;}
QPushButton:hover {background:#294b63;border-color:#54c6c0;} QPushButton:disabled {color:#526777;background:#132334;}
QPushButton#primary {background:#147b79;border-color:#20b6a8;color:white;font-weight:600;}
QLineEdit,QComboBox,QDoubleSpinBox,QSpinBox,QPlainTextEdit,QTextBrowser,QListWidget,QTableWidget {background:#0b1725;border:1px solid #2b4055;border-radius:4px;padding:5px;selection-background-color:#23536a;}
QTabWidget::pane {border:1px solid #243a50;} QTabBar::tab {background:#101e30;padding:9px 15px;color:#8ca6bc;} QTabBar::tab:selected {background:#1b3448;color:#68e5d4;}
QHeaderView::section {background:#183045;color:#9bb7ce;border:0;padding:6px;}
QProgressBar {background:#102438;border:0;border-radius:3px;text-align:center;} QProgressBar::chunk {background:#23a99e;}
QSplitter::handle {background:#1c3045;} QToolTip {background:#24475c;color:#fff;border:1px solid #4fcbbb;}
'''


class MetreAxis(pg.AxisItem):
    def tickStrings(self,values,scale,spacing):
        decimals=max(0,min(4,int(np.ceil(-np.log10(max(spacing,1e-6))))))
        return [f'{v:.{decimals}f}' for v in values]


class Worker(QtCore.QThread):
    progress=QtCore.Signal(float,str);done=QtCore.Signal(object);failed=QtCore.Signal(str)
    def __init__(self,fn,parent=None):super().__init__(parent);self.fn=fn;self.cancel=threading.Event()
    def run(self):
        try:self.done.emit(self.fn(lambda n,msg:self.progress.emit(n,msg),self.cancel))
        except BaseException as e:self.failed.emit(str(e)+'\n\n'+traceback.format_exc())


def button(text,slot,primary=False):
    b=W.QPushButton(text);b.clicked.connect(slot)
    if primary:b.setObjectName('primary')
    return b


class ImportDialog(W.QDialog):
    def __init__(self,project,path,old=None,parent=None):
        super().__init__(parent);self.setWindowTitle('Inspect source & coordinate operation');self.resize(720,600);self.project=project;self.path=Path(path)
        layout=W.QVBoxLayout(self)
        try:self.meta=inspect_source(path,old or ImportOptions(fau_variant=2 if self.path.suffix.lower()=='.fu2' else 1))
        except ValueError as e:
            if 'Headerless' not in str(e):raise
            self.meta=dict(format='FAU',crs=None,note='Headerless input: explicitly choose byte order, source CRS and Z convention below.')
        self.summary=W.QTextBrowser();self.summary.setMaximumHeight(140);self.summary.setPlainText(json.dumps(self.meta,indent=2));layout.addWidget(self.summary)
        form=W.QFormLayout();layout.addLayout(form)
        crs=self.meta.get('crs') or (old.declared_crs if old else '')
        if crs:
            auth=CRS(crs).to_authority();crs=':'.join(auth) if auth else crs
        self.crs=W.QLineEdit(crs);form.addRow('Source horizontal CRS',self.crs)
        self.apply_remaining=W.QCheckBox('Apply this CRS and import settings to all subsequent files in this import')
        self.apply_remaining.setToolTip('Reuse settings within this batch only. Conflicting embedded CRS metadata prompts for review.');form.addRow('',self.apply_remaining)
        self.override=W.QCheckBox('Override an incorrect embedded CRS label');self.override.setChecked(old.override_embedded_crs if old else False);form.addRow('',self.override)
        self.swap=W.QCheckBox('Swap input X/Y before transformation');self.swap.setChecked(old.swap_xy if old else False);form.addRow('',self.swap)
        self.zmode=W.QComboBox();self.zmode.addItems(['auto','up','down']);self.zmode.setCurrentText(old.z_mode if old else 'auto');form.addRow('Source Z convention',self.zmode)
        self.offset=W.QDoubleSpinBox();self.offset.setRange(-20000,20000);self.offset.setDecimals(3);self.offset.setValue(old.z_offset if old else 0);form.addRow('Explicit vertical offset (m)',self.offset)
        self.split=W.QCheckBox('Split by LAS point_source_id');self.split.setChecked(old.split_source if old else False);form.addRow('',self.split)
        self.confirm=W.QCheckBox('I confirm that each resulting group is one survey line/swath');self.confirm.setChecked(old.identity_confirmed if old else False);form.addRow('',self.confirm)
        self.reason=W.QLineEdit(old.evidence if old else '');self.reason.setPlaceholderText('Source metadata, survey log, or control used to establish this operation');form.addRow('Coordinate evidence / reason',self.reason)
        self.endian=W.QComboBox();self.endian.addItems(['Use header','little','big']);form.addRow('Headerless FAU byte order',self.endian)
        if old and old.headerless_endian:self.endian.setCurrentText(old.headerless_endian)
        self.variant=W.QComboBox();self.variant.addItems(['1 — documented FAU v1','2 — historical FU2 (angle field has other semantics)']);self.variant.setCurrentIndex((old.fau_variant if old else (2 if self.path.suffix.lower()=='.fu2' else 1))-1);form.addRow('FAU layout interpretation',self.variant)
        self.preview=W.QLabel('Preview reports coordinates in the project CRS; a vertical offset does not establish a vertical datum.');self.preview.setWordWrap(True);layout.addWidget(self.preview)
        layout.addWidget(button('Preview coordinate operation',self.show_preview))
        self.approved=False
        controls=W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Ok|W.QDialogButtonBox.StandardButton.Cancel);controls.accepted.connect(self.accept_checked);controls.rejected.connect(self.reject);layout.addWidget(controls)
    def options(self):
        return ImportOptions(declared_crs=self.crs.text().strip() or None,z_mode=self.zmode.currentText(),z_offset=self.offset.value(),
                             split_source=self.split.isChecked(),override_embedded_crs=self.override.isChecked(),swap_xy=self.swap.isChecked(),
                             identity_confirmed=self.confirm.isChecked(),evidence=self.reason.text(),headerless_endian=None if self.endian.currentIndex()==0 else self.endian.currentText(),fau_variant=self.variant.currentIndex()+1)
    def show_preview(self):
        try:
            opts=self.options();opts.validate();meta=inspect_source(self.path,opts);validate_reference(meta,opts,self.project.config.crs)
            p,_=next(iter_source(self.path,opts,meta,2048,project_crs=self.project.config.crs))
            self.preview.setText(f'Preview of {len(p):,} source records → {self.project.config.crs}\nX {p["x"].min():.3f} … {p["x"].max():.3f} m\nY {p["y"].min():.3f} … {p["y"].max():.3f} m\nElevation {p["z"].min():.3f} … {p["z"].max():.3f} m\nProject vertical reference: {self.project.config.vertical_datum}')
            self.approved=True
        except Exception as e:W.QMessageBox.warning(self,'Coordinate preview',str(e));self.approved=False
    def accept_checked(self):
        self.show_preview()
        if self.approved:self.accept()


class ContactDialog(W.QDialog):
    def __init__(self,observation,existing=None,parent=None):
        super().__init__(parent);self.setWindowTitle('Picked contact / observed anomaly');self.resize(520,590);layout=W.QVBoxLayout(self)
        label=W.QLabel(f'Original observation • line {observation["sid"]} • record {observation["point_index"]}\nX {observation["x"]:.3f}   Y {observation["y"]:.3f}   Z {observation["z"]:.3f} m');label.setWordWrap(True);layout.addWidget(label)
        form=W.QFormLayout();layout.addLayout(form);data=existing or {}
        self.interpretation=W.QLineEdit(data.get('interpretation','Uninterpreted anomaly'));form.addRow('Interpretation',self.interpretation)
        self.confidence=W.QComboBox();self.confidence.addItems(['Uncertain','Possible','Probable','Confirmed']);self.confidence.setCurrentText(data.get('confidence','Uncertain'));form.addRow('Confidence',self.confidence)
        self.reviewer=W.QLineEdit(data.get('reviewer',''));form.addRow('Reviewer',self.reviewer)
        original=data.get('dimensions','{}')
        try:self.extra_dimensions=json.loads(original) if isinstance(original,str) else dict(original)
        except (ValueError,TypeError):self.extra_dimensions={'legacy_dimensions_text':str(original)}
        if not isinstance(self.extra_dimensions,dict):self.extra_dimensions={'legacy_dimensions':self.extra_dimensions}
        self.measure_fields={}
        for key,title in [('length_m','Length (m)'),('width_m','Width (m)'),('height_m','Measured height (m)'),('orientation_deg','Orientation from grid north (degrees)')]:
            box=W.QDoubleSpinBox();angle=key=='orientation_deg';box.setDecimals(1 if angle else 3);box.setRange(-.1 if angle else -.001,360 if angle else 10000);box.setSpecialValueText('Not measured');box.setSingleStep(1 if angle else .1)
            value=self.extra_dimensions.get(key);box.setValue(float(value) if isinstance(value,(int,float)) and np.isfinite(value) and value>=0 else box.minimum());form.addRow(title,box);self.measure_fields[key]=box
        self.notes=W.QPlainTextEdit(data.get('notes',''));form.addRow('Notes',self.notes)
        self.review=W.QCheckBox('Reviewed against current source observations');form.addRow('',self.review)
        buttons=W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Save|W.QDialogButtonBox.StandardButton.Cancel);buttons.accepted.connect(self.checked);buttons.rejected.connect(self.reject);layout.addWidget(buttons)
    def checked(self):
        self.accept()
    def values(self):
        dimensions=dict(self.extra_dimensions)
        for key,box in self.measure_fields.items():
            if box.value()>=0:dimensions[key]=box.value()
            else:dimensions.pop(key,None)
        return dict(interpretation=self.interpretation.text(),confidence=self.confidence.currentText(),reviewer=self.reviewer.text(),dimensions=dimensions,notes=self.notes.toPlainText())


class MainWindow(WorkspaceMixin,W.QMainWindow):
    def __init__(self):
        super().__init__();self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose,True);self.setWindowTitle('Lacus • Multibeam Studio');self.resize(1540,980)
        self.project=None;self.candidate=None;self.worker=None;self.workers=[];self.frame=None;self.rawframe=None;self.render_pending=False;self.profile_start=None;self.exclusion_start=None;self.loading=False;self.loaded_points=np.empty((0,10));self.inspection_bbox=None;self.loaded_full=False;self.loaded_solution=None
        self.section_geometry=None;self.section_results=None;self.section_epoch=0;self.section_pending=False;self.section_worker=None
        root=W.QWidget();layout=W.QVBoxLayout(root);layout.setContentsMargins(18,14,18,10);layout.setSpacing(12);self.setCentralWidget(root)
        brandrow=W.QHBoxLayout();brand=W.QLabel('LACUS');brand.setObjectName('brand');brandrow.addWidget(brand)
        subtitle=W.QLabel('MULTIBEAM STUDIO\nSurvey processing  /  Archaeological interpretation');subtitle.setObjectName('subtle');brandrow.addWidget(subtitle);brandrow.addStretch()
        status=W.QLabel('●  LOCAL PROCESSING  •  OFFLINE');status.setStyleSheet('color:#51d2b4;font-size:10px;letter-spacing:1px;');brandrow.addWidget(status);layout.addLayout(brandrow)
        row=W.QHBoxLayout();layout.addLayout(row)
        for text,fn,primary in [('New project',self.new_project,False),('Open project',self.open_project,False),('Synthetic demo',self.make_demo,False),('Import sources',self.import_sources,True),('Adjust swaths',self.adjust,True),('Apply preview',self.apply_candidate,False),('Restore original',self.restore_raw,False),('Export',self.export_menu,False)]:row.addWidget(button(text,fn,primary))
        row.addStretch();row.addWidget(button('OPALS',self.show_opals))
        metricrow=W.QHBoxLayout();self.metrics={}
        for name,value in [('SURVEY LINES','—'),('OBSERVATIONS','—'),('HOLDOUT RMSE','—'),('PROJECT','No survey open')]:
            card=W.QFrame();card.setObjectName('card');box=W.QVBoxLayout(card);title=W.QLabel(name);title.setObjectName('section');v=W.QLabel(value);v.setObjectName('metric');box.addWidget(title);box.addWidget(v);metricrow.addWidget(card,2 if name=='PROJECT' else 1);self.metrics[name]=v
        layout.addLayout(metricrow)
        self.splitter=W.QSplitter(QtCore.Qt.Orientation.Horizontal);layout.addWidget(self.splitter,1)
        left=W.QWidget();lv=W.QVBoxLayout(left);lv.setContentsMargins(0,0,4,0);title=W.QLabel('SURVEY LINES');title.setObjectName('section');lv.addWidget(title)
        self.swaths=W.QListWidget();self.swaths.itemChanged.connect(self.schedule_render);self.swaths.currentItemChanged.connect(self.inspect_swath);lv.addWidget(self.swaths,2)
        self.swaths.setSelectionMode(W.QAbstractItemView.SelectionMode.ExtendedSelection)
        lr=W.QHBoxLayout();lr.addWidget(button('All',self.show_all));lr.addWidget(button('Isolate',self.isolate));lv.addLayout(lr)
        lv.addWidget(button('Confirm swath identity',self.confirm_identity));lv.addWidget(button('Inspect / repair coordinates',self.repair_coordinates))
        attribute_row=W.QHBoxLayout();attribute_row.addWidget(button('Sonar attributes',self.sonar_attributes));attribute_row.addWidget(button('Leveling QC',self.leveling_qc));lv.addLayout(attribute_row)
        remove_row=W.QHBoxLayout();remove_row.addWidget(button('Remove selected',self.remove_sources));remove_row.addWidget(button('Restore…',self.restore_sources));lv.addLayout(remove_row)
        self.inspector=W.QTextBrowser();self.inspector.setOpenExternalLinks(False);lv.addWidget(self.inspector,2)
        self.splitter.addWidget(left)
        center=W.QWidget();cv=W.QVBoxLayout(center);cv.setContentsMargins(3,0,0,0)
        controls=W.QHBoxLayout();self.layer=W.QComboBox();self.layer.addItems(MAP_STYLES);self.layer.currentTextChanged.connect(self.display_frame);controls.addWidget(self.layer)
        self.corrected=W.QCheckBox('Adjusted / preview');self.corrected.setChecked(True);self.corrected.toggled.connect(self.schedule_render);controls.addWidget(self.corrected)
        self.mode=W.QComboBox();self.mode.addItems(['Navigate','Pick contact','Profile: two clicks','Exclude fit area: two clicks']);controls.addWidget(self.mode)
        self.cloud_colour=W.QComboBox();self.cloud_colour.addItems(['3D: match map']+['3D: '+name for name in POINT_STYLES]);self.cloud_colour.setMaximumWidth(195);self.cloud_colour.currentIndexChanged.connect(self.change_cloud);controls.addWidget(self.cloud_colour)
        self.zfactor=W.QDoubleSpinBox();self.zfactor.setRange(.1,30);self.zfactor.setSingleStep(.5);self.zfactor.setPrefix('Z × ');self.zfactor.setValue(3);self.zfactor.setFixedWidth(90);self.zfactor.valueChanged.connect(self.change_cloud);controls.addWidget(self.zfactor)
        controls.addStretch();controls.addWidget(button('Fit survey',self.fit_survey));controls.addWidget(button('Load visible area',self.render_region));cv.addLayout(controls)
        detail_row=W.QHBoxLayout();self.quality_view=W.QComboBox();self.quality_view.addItems(['2D map','3D data','2D original points']);self.quality_view.currentIndexChanged.connect(self.set_quality_view);detail_row.addWidget(self.quality_view)
        self.detail=W.QComboBox();self.detail.addItems(['Overview sample','Full original resolution']);self.detail.currentIndexChanged.connect(self.detail_changed);detail_row.addWidget(self.detail)
        self.grid_resolution=W.QDoubleSpinBox();self.grid_resolution.setRange(0,128);self.grid_resolution.setDecimals(3);self.grid_resolution.setSingleStep(.1);self.grid_resolution.setSpecialValueText('Map pixels: auto overview');self.grid_resolution.setSuffix(' m');self.grid_resolution.setToolTip('A nonzero pixel size grids all original observations at exactly this size. Select a smaller visible area for fine grids.');self.grid_resolution.valueChanged.connect(self.schedule_render);detail_row.addWidget(self.grid_resolution)
        detail_row.addWidget(button('3D orbit',lambda:self.set_cloud_top(False)));detail_row.addWidget(button('Top view',lambda:self.set_cloud_top(True)));detail_row.addStretch();self.detail_status=W.QLabel('Overview: display grid and point sample');self.detail_status.setObjectName('subtle');detail_row.addWidget(self.detail_status);cv.addLayout(detail_row)
        vertical=W.QSplitter(QtCore.Qt.Orientation.Vertical);cv.addWidget(vertical,1)
        self.tabs=W.QTabWidget();vertical.addWidget(self.tabs)
        self.map,self.image=self.map_widget();self.contact_markers=pg.ScatterPlotItem(symbol='t',size=11,brush='#f2c06f',pen='#fdf3ce');self.map.addItem(self.contact_markers)
        self.quality_stack=W.QStackedWidget();self.quality_stack.addWidget(self.map);self.quality_cloud=make_cloud();self.quality_cloud.pointPicked.connect(self.pick_cloud);self.quality_stack.addWidget(self.quality_cloud);self.tabs.addTab(self.quality_stack,'Bathymetry & quality')
        self.cloud=make_cloud();self.cloud.pointPicked.connect(self.pick_cloud);self.tabs.addTab(self.cloud,'3D observations')
        compare=W.QSplitter();self.before,self.before_image=self.map_widget();self.after,self.after_image=self.map_widget();compare.addWidget(self.before);compare.addWidget(self.after);self.after.setXLink(self.before);self.after.setYLink(self.before);self.tabs.addTab(compare,'Before / after')
        self.section_marks=[]
        for plot in (self.map,self.before,self.after):
            line=pg.PlotCurveItem(pen=pg.mkPen('#ffd16b',width=2));ends=pg.ScatterPlotItem(size=9,brush='#ffd16b',pen=pg.mkPen('#172536',width=1))
            a=pg.TextItem('A',color='#ffd16b',anchor=(1.2,1.2));b=pg.TextItem('B',color='#ffd16b',anchor=(-.2,-.2))
            for item in (line,ends,a,b):
                item.setZValue(100);item.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton);plot.addItem(item,ignoreBounds=True)
            a.hide();b.hide();self.section_marks.append((line,ends,a,b))
        self.mode.currentTextChanged.connect(self.section_mode_changed)
        overview_widget=W.QWidget();ov=W.QVBoxLayout(overview_widget);ov.setContentsMargins(4,4,4,4);ov_row=W.QHBoxLayout()
        self.overview_geographic=W.QCheckBox('WGS84 longitude / latitude');self.overview_geographic.toggled.connect(self.draw_overview);ov_row.addWidget(self.overview_geographic)
        self.overview_labels=W.QCheckBox('Line labels');self.overview_labels.setChecked(True);self.overview_labels.toggled.connect(self.draw_overview);ov_row.addWidget(self.overview_labels)
        ov_row.addWidget(button('Zoom to selected line',self.overview_zoom_source));ov_row.addWidget(button('Open centre in OpenStreetMap (online)',self.open_osm));ov_row.addStretch();ov.addLayout(ov_row)
        self.overview=pg.PlotWidget(axisItems={'left':MetreAxis(orientation='left'),'bottom':MetreAxis(orientation='bottom')});self.overview.showGrid(x=True,y=True,alpha=.2);ov.addWidget(self.overview,1)
        for axis in ('left','bottom'):self.overview.getAxis(axis).enableAutoSIPrefix(False)
        note=W.QLabel('Approximate coverage outlines · Click a footprint to select its source · Original observations and CRS are preserved');note.setObjectName('subtle');ov.addWidget(note);self.tabs.addTab(overview_widget,'Swath overview')
        self.bottom=W.QTabWidget();vertical.addWidget(self.bottom)
        self.section_widget=W.QWidget();section_layout=W.QVBoxLayout(self.section_widget);section_layout.setContentsMargins(3,3,3,3);section_controls=W.QHBoxLayout()
        section_controls.addWidget(W.QLabel('Section corridor width:'));self.section_width=W.QDoubleSpinBox();self.section_width.setRange(.01,100);self.section_width.setDecimals(2);self.section_width.setValue(1);self.section_width.setSuffix(' m');section_controls.addWidget(self.section_width)
        section_controls.addWidget(button('Refresh section',self.request_section_refresh));section_controls.addWidget(button('Clear section',self.clear_section));section_controls.addStretch();section_layout.addLayout(section_controls)
        self.section_qc=SectionQC();self.profile_plot=self.section_qc.after;section_layout.addWidget(self.section_qc,1);self.section_qc.observationPicked.connect(self.pick_section_observation)
        self.bottom.addTab(self.section_widget,'Section QC • before / after')
        contacts_widget=W.QWidget();cl=W.QVBoxLayout(contacts_widget);cl.setContentsMargins(6,6,6,6);cr=W.QHBoxLayout();cr.addWidget(button('Review selected',self.review_contact));cr.addWidget(button('Recalculate position',self.recalculate_contact));cr.addWidget(button('Find relief candidates',self.find_candidates));cr.addWidget(button('Return to selected',self.goto_contact));cr.addStretch();cl.addLayout(cr)
        self.contacts_table=W.QTableWidget(0,7);self.contacts_table.setHorizontalHeaderLabels(['Contact','Interpretation','X (m)','Y (m)','Elevation (m)','Confidence','Review']);self.contacts_table.horizontalHeader().setSectionResizeMode(W.QHeaderView.ResizeMode.Stretch);self.contacts_table.setSelectionBehavior(W.QAbstractItemView.SelectionBehavior.SelectRows);self.contacts_table.setEditTriggers(W.QAbstractItemView.EditTrigger.NoEditTriggers);self.contacts_table.cellDoubleClicked.connect(self.goto_contact);cl.addWidget(self.contacts_table);self.bottom.addTab(contacts_widget,'Contacts & candidates')
        self.log=W.QPlainTextEdit();self.log.setReadOnly(True);self.log.setMaximumBlockCount(600);self.bottom.addTab(self.log,'Processing log')
        self.splitter.addWidget(center);self.splitter.setSizes([245,1240]);vertical.setSizes([520,220])
        footer=W.QHBoxLayout();self.message=W.QLabel('Open a survey or create a synthetic demonstration project.');self.message.setObjectName('subtle');footer.addWidget(self.message,1);self.progress=W.QProgressBar();self.progress.setFixedWidth(200);self.progress.setRange(0,1000);footer.addWidget(self.progress);footer.addWidget(button('Cancel task',self.cancel_task));layout.addLayout(footer)
        self.pending_bbox=None;self.timer=QtCore.QTimer(self);self.timer.setSingleShot(True);self.timer.timeout.connect(self.render_current)
        self.section_timer=QtCore.QTimer(self);self.section_timer.setSingleShot(True);self.section_timer.timeout.connect(self.refresh_section);self.section_width.valueChanged.connect(self.request_section_refresh)
        self.log.appendPlainText('Lacus 0.6 • Guided map-first survey inspection, reusable full-data maps, batch coordinate review and target-map search.\nNative Windows, real survey formats and high-density Mondsee acceptance remain to be validated.')
        self.build_workspace(layout)
    def map_widget(self):
        plot=pg.PlotWidget(axisItems={'left':MetreAxis(orientation='left'),'bottom':MetreAxis(orientation='bottom')});plot.setAspectLocked(True);plot.showGrid(x=True,y=True,alpha=.15);plot.setLabel('bottom','Easting',units='m');plot.setLabel('left','Northing',units='m');plot.getPlotItem().setTitle('Survey surface',color='#8ca6bc',size='10pt')
        plot.getAxis('left').enableAutoSIPrefix(False);plot.getAxis('bottom').enableAutoSIPrefix(False)
        image=pg.ImageItem(axisOrder='row-major');plot.addItem(image);plot.scene().sigMouseClicked.connect(lambda event,p=plot:self.map_click(event,p));plot.scene().sigMouseMoved.connect(lambda position,p=plot:self.section_hover(position,p));return plot,image
    def log_message(self,text):self.log.appendPlainText(text);self.message.setText(text)
    def error(self,text):self.log_message(text.split('\n')[0]);W.QMessageBox.warning(self,'Lacus',text.split('\n\n')[0])
    def require(self):
        if self.project:return True
        self.error('Open or create a project first.');return False
    def task(self,label,fn,done=None,quiet=False):
        if self.worker:
            if quiet:self.render_pending=True
            else:self.error('A task is running. Wait for completion or cancel it.')
            return
        self.log_message(label);worker=Worker(fn,self);self.worker=worker;self.workers.append(worker)
        worker.progress.connect(lambda n,text:(self.progress.setValue(int(n*1000)),self.message.setText(text)))
        def complete(result):
            self.worker=None;self.progress.setValue(1000)
            if self.section_worker is worker:self.section_worker=None
            if done:done(result)
            if self.render_pending:self.render_pending=False;self.timer.start(60)
            elif self.section_pending and self.worker is None:self.section_timer.start(0)
        def failed(text):
            self.worker=None
            if self.section_worker is worker:
                self.section_worker=None;self.section_qc.clear('Section unavailable: '+text.split('\n')[0])
            if 'cancelled' in text.lower():self.log_message('Task cancelled; completed sources retained. Retry incomplete imports to restart that source.')
            else:self.error(text)
            if self.render_pending:self.render_pending=False;self.timer.start(60)
            elif self.section_pending:self.section_timer.start(0)
        worker.done.connect(complete);worker.failed.connect(failed);worker.finished.connect(lambda:self.workers.remove(worker) if worker in self.workers else None);worker.finished.connect(worker.deleteLater);worker.start()
    def cancel_task(self):
        if self.worker:self.worker.cancel.set();self.message.setText('Cancelling at the next bounded processing step…')
    def set_project(self,project):
        if self.project is None or self.project.root!=project.root:self.clear_section()
        self.project=project;self.candidate=None;self.loading=True;self.swaths.clear();self.diagnostics=project.coordinate_diagnostics();self.inspection_bbox=None;self.footprints=[]
        self.frame=None;self.rawframe=None;self.image.clear();self.before_image.clear();self.after_image.clear();self.loaded_points=np.empty((0,10));self.loaded_solution=None;self.cloud.set_points(self.loaded_points);self.quality_cloud.set_points(self.loaded_points);self.overview.clear();self.detail_status.setText('No original observations loaded')
        for s in project.swaths():
            flag='  ⚠ inspect coordinates' if self.diagnostics.get(s['id']) else ''
            item=W.QListWidgetItem(f'{s["name"]}{flag}\n{s["n"]:,} observations');item.setData(QtCore.Qt.ItemDataRole.UserRole,s['id']);item.setCheckState(QtCore.Qt.CheckState.Checked);item.setForeground(QtGui.QColor(*map(int,PALETTE[s['id']%len(PALETTE)])));self.swaths.addItem(item)
        self.loading=False;self.refresh_metrics();self.refresh_contacts();self.setWindowTitle(f'Lacus • {project.config.name}');self.timer.start(20)
        if self.swaths.count():self.swaths.setCurrentRow(0)
        self.refresh_workspace()
    def refresh_metrics(self):
        if not self.project:return
        swaths=self.project.swaths();self.metrics['SURVEY LINES'].setText(str(len(swaths)));self.metrics['OBSERVATIONS'].setText(f'{sum(s["n"] for s in swaths):,}');self.metrics['PROJECT'].setText(self.project.config.name[:32])
        sol=self.candidate or self.project.active_solution();self.metrics['HOLDOUT RMSE'].setText(f'{sol["holdout"]["after"]["rmse"]*1000:.1f} mm' if sol else 'Not evaluated')
    def selected_ids(self):return [self.swaths.item(i).data(QtCore.Qt.ItemDataRole.UserRole) for i in range(self.swaths.count()) if self.swaths.item(i).checkState()==QtCore.Qt.CheckState.Checked]
    def current_swath(self):
        if not self.project or not self.swaths.currentItem():return None
        sid=self.swaths.currentItem().data(QtCore.Qt.ItemDataRole.UserRole);return next(s for s in self.project.swaths() if s['id']==sid)
    def inspect_swath(self,*args):
        s=self.current_swath()
        if not s:return
        meta=json.loads(s['metadata']);options=json.loads(s['options']);sol=self.candidate or self.project.active_solution();corr=(sol or {}).get('corrections',{}).get(str(s['id']),{})
        correction_text=('Across-swath quadratic correction; '+str(len(corr.get('knots',[0])))+' coefficient window(s); see correction QC') if 'coefficients' in corr else (f'Vertical offset {corr.get("bias",0):+.4f} m' if corr else 'No correction model')
        self.inspector.setHtml(f'<h3>{html.escape(s["name"])}</h3><p>{s["n"]:,} observations · {meta["format"]}</p><p><b>Swath identity:</b> {"confirmed" if options.get("identity_confirmed") else "requires confirmation"}</p><p><b>Project CRS:</b> {html.escape(self.project.config.crs)}</p><p><b>Vertical reference:</b><br>{html.escape(self.project.config.vertical_datum)}</p><p><b>Elevation:</b> {s["zmin"]:.3f} … {s["zmax"]:.3f} m</p><p><b>Available correction:</b> {correction_text}</p><p>Original source snapshot and all attributes retained.<br>Display LOD is independent of export resolution.</p>')
        if getattr(self,'diagnostics',{}).get(s['id']):self.inspector.append('<p style="color:#f2c06f">'+html.escape(' '.join(self.diagnostics[s['id']]))+'</p>')
    def change_cloud(self,*args):
        if not hasattr(self,'cloud'):return
        style=self.layer.currentText() if self.cloud_colour.currentIndex()==0 else self.cloud_colour.currentText()[4:]
        for cloud,name in ((self.cloud,style),(self.quality_cloud,self.layer.currentText())):
            cloud.set_exaggeration(self.zfactor.value())
            values=point_values(self.loaded_points,self.frame,name)
            if len(values):cloud.set_values(values,name,style_levels(name,values))
    def set_quality_view(self,*args):
        if not hasattr(self,'quality_stack'):return
        mode=self.quality_view.currentIndex();self.quality_stack.setCurrentIndex(0 if mode==0 else 1)
        if mode:self.quality_cloud.set_top_view(mode==2)
    def set_cloud_top(self,enabled):
        self.cloud.set_top_view(enabled);self.quality_cloud.set_top_view(enabled)
        if self.tabs.currentIndex()==0:self.quality_view.setCurrentIndex(2 if enabled else 1)
    def detail_changed(self,*args):
        if not self.project:return
        self.render_region()
    def remove_sources(self):
        if not self.project or self.worker:return
        items=self.swaths.selectedItems()
        ids=[item.data(QtCore.Qt.ItemDataRole.UserRole) for item in items]
        if not ids:return self.error('Select the swaths to remove; use Ctrl-click for several lines.')
        answer=W.QMessageBox.question(self,'Remove swaths',f'Remove {len(ids)} selected swath(s) from the active project?\nOriginal source files and cached observations are retained for restoration. Active adjustment will be cleared.')
        if answer!=W.QMessageBox.StandardButton.Yes:return
        try:self.project.remove_swaths(ids);self.set_project(Project(self.project.root));self.log_message(f'Removed {len(ids)} swath(s); original observations retained.')
        except Exception as e:self.error(str(e))
    def restore_sources(self):
        if not self.project or self.worker:return
        rows=[r for r in self.project.swaths(complete=False) if r['status']=='removed']
        if not rows:return self.error('There are no removed swaths to restore.')
        labels=[f'{r["id"]}: {r["name"]}' for r in rows];choice,ok=W.QInputDialog.getItem(self,'Restore swath','Choose a retained source group:',labels,editable=False)
        if ok:
            try:self.project.restore_swaths([rows[labels.index(choice)]['id']]);self.set_project(Project(self.project.root))
            except Exception as e:self.error(str(e))
    def draw_overview(self,*args):
        if not hasattr(self,'overview'):return
        self.overview.clear();geographic=self.overview_geographic.isChecked()
        transform=__import__('pyproj').Transformer.from_crs(self.project.config.crs,4326,always_xy=True) if geographic and self.project else None
        for item in getattr(self,'footprints',[]):
            outline=item['outline'];centre=item['centre']
            if transform:
                x,y=transform.transform(outline[:,0],outline[:,1]);outline=np.column_stack([x,y]);centre=transform.transform(*centre)
            closed=np.vstack([outline,outline[0]]);color=tuple(map(int,PALETTE[item['id']%len(PALETTE)]))
            curve=pg.PlotCurveItem(closed[:,0],closed[:,1],pen=pg.mkPen(color,width=2),clickable=True);self.overview.addItem(curve)
            curve.sigClicked.connect(lambda *unused,sid=item['id']:self.select_overview_source(sid))
            if self.overview_labels.isChecked():
                label=pg.TextItem(str(item['id'])+': '+item['name'],color=color,anchor=(.5,.5));label.setPos(*centre);self.overview.addItem(label)
        self.overview.setLabel('bottom','Longitude' if geographic else 'Easting',units='°' if geographic else 'm');self.overview.setLabel('left','Latitude' if geographic else 'Northing',units='°' if geographic else 'm')
        for axis in ('left','bottom'):self.overview.getAxis(axis).enableAutoSIPrefix(False)
        self.overview.setAspectLocked(not geographic);self.overview.enableAutoRange()
        self.overview.getPlotItem().setTitle('WGS84 coverage locations' if geographic else f'Swath positioning overview / {self.project.config.crs if self.project else ""}',color='#91b6c8')
    def select_overview_source(self,sid):
        for i in range(self.swaths.count()):
            if self.swaths.item(i).data(QtCore.Qt.ItemDataRole.UserRole)==sid:self.swaths.setCurrentRow(i);break
    def overview_zoom_source(self):
        s=self.current_swath()
        if not s:return
        self.tabs.setCurrentIndex(0);self.quality_view.setCurrentIndex(0);self.render((s['xmin'],s['ymin'],s['xmax'],s['ymax']))
    def open_osm(self):
        s=self.current_swath()
        if not s:return
        from pyproj import Transformer
        lon,lat=Transformer.from_crs(self.project.config.crs,4326,always_xy=True).transform((s['xmin']+s['xmax'])/2,(s['ymin']+s['ymax'])/2,errcheck=True)
        QtGui.QDesktopServices.openUrl(QtCore.QUrl(f'https://www.openstreetmap.org/#map=15/{lat:.7f}/{lon:.7f}'))
    def show_all(self):
        self.loading=True
        for i in range(self.swaths.count()):self.swaths.item(i).setCheckState(QtCore.Qt.CheckState.Checked)
        self.loading=False;self.schedule_render()
    def isolate(self):
        items=self.swaths.selectedItems()
        if not items and self.swaths.currentItem():items=[self.swaths.currentItem()]
        if not items:return
        ids={item.data(QtCore.Qt.ItemDataRole.UserRole) for item in items};self.loading=True
        for i in range(self.swaths.count()):
            item=self.swaths.item(i);item.setCheckState(QtCore.Qt.CheckState.Checked if item.data(QtCore.Qt.ItemDataRole.UserRole) in ids else QtCore.Qt.CheckState.Unchecked)
        self.loading=False;self.schedule_render()

    def confirm_identity(self):
        s=self.current_swath()
        if not s:return
        with self.project.lock(),self.project.db() as db:
            options=json.loads(s['options']);options['identity_confirmed']=True;db.execute('UPDATE swaths SET options=? WHERE id=?',(json.dumps(options,sort_keys=True),s['id']))
        self.project.record('confirm_swath_identity',dict(sid=s['id']));self.inspect_swath()
    def new_project(self):
        if self.worker:return self.error('Finish the running task first.')
        folder=W.QFileDialog.getExistingDirectory(self,'Choose an empty project folder')
        if not folder:return
        crs,ok=W.QInputDialog.getText(self,'Project horizontal CRS','Projected horizontal CRS in metres:',text='EPSG:32633')
        if not ok:return
        vertical,ok=W.QInputDialog.getText(self,'Vertical reference','State the vertical datum / reference, or explicitly enter UNKNOWN:')
        if not ok or not vertical.strip():return
        try:self.set_project(Project.create(folder,Config(name=Path(folder).name,crs=crs,vertical_datum=vertical)))
        except Exception as e:self.error(str(e))
    def open_project(self):
        if self.worker:return self.error('Finish the running task first.')
        path=W.QFileDialog.getExistingDirectory(self,'Open a Lacus project')
        if path:
            try:self.set_project(Project(path))
            except Exception as e:self.error(str(e))
    def make_demo(self):
        if self.worker:return self.error('Finish the running task first.')
        parent=W.QFileDialog.getExistingDirectory(self,'Choose a parent folder for a new synthetic demo')
        if not parent:return
        from .demo import create_demo
        import time
        folder=Path(parent)/('Lacus_SYNTHETIC_'+str(int(time.time())))
        self.task('Creating synthetic lake, piles, pipe and wreck…',lambda progress,cancel:create_demo(folder,progress=progress,cancel=cancel),self.set_project)
    def import_sources(self):
        return self.batch_import_sources()

    def repair_coordinates(self):
        s=self.current_swath()
        if not s or self.worker:return
        from .preflight import inspect_geometry
        from .preflight_gui import PreflightDialog
        meta=json.loads(s['metadata']);snapshot=self.project.root/meta['snapshot'];old=ImportOptions(**json.loads(s['options']))
        try:entry=dict(path=str(snapshot),metadata=inspect_geometry(snapshot,old),options=asdict(old),error=None)
        except Exception as exc:return self.error(str(exc))
        dialog=PreflightDialog([entry],self.project.config.crs,self,context=self.project.swaths());dialog.setWindowTitle('Preview coordinate repair • all source groups are replaced');dialog.import_button.setText('Accept coordinate repair');dialog.confirm.setChecked(True)
        if dialog.exec()!=W.QDialog.DialogCode.Accepted:dialog.deleteLater();return
        opts=dialog.inputs()[0][1];dialog.deleteLater();ids=[r['id'] for r in self.project.swaths() if r['source']==s['source']];project=self.project
        def work(progress,cancel):
            result=import_file(project,snapshot,opts,progress,cancel,replacement_ids=ids)
            with project.lock(),project.db() as db:db.executemany('UPDATE swaths SET source=? WHERE id=?',[(s['source'],sid) for sid in result])
            return Project(project.root)
        self.task('Repair source coordinates; original snapshot and previous geometry retained…',work,self.set_project)

    def schedule_render(self,*args):
        if not self.loading:
            self.timer.start(150)
            if self.section_geometry is not None:self.request_section_refresh()
    def render_current(self):
        bbox=self.pending_bbox if self.pending_bbox is not None else self.inspection_bbox;self.pending_bbox=None;self.render(bbox)
    def fit_survey(self):
        self.render()
    def render_region(self):
        if not self.require():return
        if self.frame is None:self.render();return
        xr,yr=self.map.viewRange();self.render((xr[0],yr[0],xr[1],yr[1]))
    def render(self,bbox=None):
        return self.render_maps(bbox)

    def display_frame(self,*args):
        if self.frame is None:return
        name=self.layer.currentText()
        common=[]
        for frame in (self.rawframe,self.frame):
            if frame is not None:
                layer=frame.layers.get(name,np.full_like(frame.layers['Bathymetry'],np.nan));common.append(layer[np.isfinite(layer)])
        common=np.concatenate(common) if common else np.empty(0)
        shared_levels=self.manual_levels.get(name,style_levels(name,common))
        self.current_map_levels=shared_levels
        for image,frame,plot,title in [(self.image,self.frame,self.map,name),(self.before_image,self.rawframe,self.before,'Original'),(self.after_image,self.frame,self.after,'Adjusted / preview')]:
            if frame is None:continue
            if name=='Hillshade':frame.layers['Hillshade']=hillshade(frame.layers['Bathymetry'],frame.resolution,*self.illumination)[0]
            layer=frame.layers.get(name,np.full_like(frame.layers['Bathymetry'],np.nan));finite=layer[np.isfinite(layer)]
            if not len(finite):image.clear();plot.getPlotItem().setTitle(name+' unavailable at this resolution / selection',color='#d9b56b');continue
            levels=shared_levels;shown=np.mod(layer,8) if name in CATEGORICAL else layer
            image.setImage(shown,levels=levels,autoLevels=False);image.setLookupTable(style_lut(name));x0,y0,x1,y1=frame.extent;image.setRect(QtCore.QRectF(x0,y0,x1-x0,y1-y0))
            if self._fit_display:plot.setRange(xRange=(x0,x1),yRange=(y0,y1),padding=.03)
            plot.getPlotItem().setTitle(f'{title}   /   {frame.resolution:g} m display resolution   /   {levels[0]:.3f} … {levels[1]:.3f}',color='#91b6c8',size='10pt')
        self._fit_display=False;self.change_cloud();self.inspect_swath()
    def adjust(self):
        if not self.require() or self.worker:return
        models={'Quadratic matching — offsets, tilt and outer-edge bend':'quadratic swath matching','Vertical offsets only — no sonar beam fields required':'bias','Planar offset and tilt — advanced':'plane'}
        choice,ok=W.QInputDialog.getItem(self,'Relative swath adjustment','Correct ALL active project swaths (visibility checkboxes affect maps only). Choose a supported model:',list(models),editable=False)
        model=models.get(choice)
        if not ok:return
        if model=='quadratic swath matching':
            from .leveling_gui import AttributeDialog,LevelDialog
            from .leveling import solve_leveling
            from .attributes import available_mappings
            if any(json.loads(s['metadata'])['format']=='LAS' and str(s['id']) not in available_mappings(self.project) for s in self.project.swaths()):
                if AttributeDialog(self.project,self).exec()!=W.QDialog.DialogCode.Accepted:return
            dialog=LevelDialog(self.project,self)
            if dialog.exec()!=W.QDialog.DialogCode.Accepted:return
            options=dialog.options();project=self.project
            def ready(solution):
                self.candidate=solution;self.corrected.setChecked(True);self.refresh_metrics();self.inspect_swath();self.layer.setCurrentText('Hillshade');self.tabs.setCurrentIndex(2)
                b,a=solution['holdout']['before'],solution['holdout']['after'];self.log_message(f'Quadratic candidate • holdout RMS {b["rmse"]:.4f} → {a["rmse"]:.4f} m • MAE {b["mae"]:.4f} → {a["mae"]:.4f} m • safe: {solution["safe_to_apply"]}')
                self.leveling_qc();self.timer.start(30)
            self.task('Matching inter-line residuals and solving degree-two swath corrections…',lambda progress,cancel:solve_leveling(project,options,progress=progress,cancel=cancel),ready)
            return
        tolerance,ok=W.QInputDialog.getDouble(self,'Validation tolerance','Target holdout P95 absolute residual (m):',.05,.001,5,3)
        if not ok:return
        project=self.project
        def done(solution):
            self.candidate=solution;self.corrected.setChecked(True);self.refresh_metrics();self.inspect_swath()
            before=solution['holdout']['before']['rmse'];after=solution['holdout']['after']['rmse'];self.log_message(f'Candidate • holdout RMSE {before:.4f} → {after:.4f} m • safe to apply: {solution["safe_to_apply"]}')
            self.timer.start(30)
            report='\n'.join(solution['warnings'])+f'\n\nHoldout RMSE: {before:.4f} → {after:.4f} m\nMeets P95 tolerance: {solution["meets_tolerance"]}\nSafe to apply: {solution["safe_to_apply"]}\nInspect the Before / after view before applying.'
            W.QMessageBox.information(self,'Adjustment candidate',report)
        self.task('Estimating a robust global relative adjustment…',lambda progress,cancel:solve_adjustment(project,AdjustOptions(model=model,tolerance=tolerance,holdout_block=8),progress,cancel),done)
    def sonar_attributes(self):
        if not self.require() or self.worker:return
        from .leveling_gui import AttributeDialog
        AttributeDialog(self.project,self).exec()
    def leveling_qc(self):
        if not self.project:return
        solution=self.candidate or self.project.active_solution()
        if not solution:return self.error('Estimate a swath correction before opening its QC.')
        if solution.get('model')!='quadratic':
            b,a=solution['holdout']['before'],solution['holdout']['after'];self.tabs.setCurrentIndex(2);self.bottom.setCurrentWidget(self.section_widget)
            W.QMessageBox.information(self,'Relative correction QC',f'Spatial holdout RMSE: {b["rmse"]:.4f} → {a["rmse"]:.4f} m\nSafe to apply: {solution["safe_to_apply"]}\n\nDraw A–B across seams to compare original and corrected observations.\n'+ '\n'.join(solution['warnings']));return
        from .leveling_gui import LevelQC
        if hasattr(self,'qc_window'):self.qc_window.close();self.qc_window.deleteLater()
        self.qc_window=LevelQC(solution,{s['id']:s['name'] for s in self.project.swaths()},self,section=self.section_results);self.qc_window.section_qc.observationPicked.connect(self.pick_section_observation);self.qc_window.show()
    def apply_candidate(self):
        if not self.project or not self.candidate:return self.error('Compute and inspect an adjustment candidate first.')
        try:self.project.activate(self.candidate);self.candidate=None;self.refresh_contacts();self.refresh_metrics();self.refresh_targets();self.log_message('Adjustment activated; contact positions flagged for review.');self.schedule_render()
        except Exception as e:self.error(str(e))
    def restore_raw(self):
        if not self.require():return
        try:self.project.deactivate();self.candidate=None;self.refresh_contacts();self.refresh_metrics();self.refresh_targets();self.schedule_render()
        except Exception as e:self.error(str(e))
    def map_click(self,event,plot):
        if not self.project or event.button()!=QtCore.Qt.MouseButton.LeftButton or self.worker:return
        if not plot.sceneBoundingRect().contains(event.scenePos()):return
        pt=plot.plotItem.vb.mapSceneToView(event.scenePos());x,y=pt.x(),pt.y();mode=self.mode.currentText()
        if mode=='Pick contact':self.pick_at(x,y)
        elif mode=='Profile: two clicks':
            if self.profile_start is None:
                self.clear_section();self.profile_start=(x,y);self.update_section_line();self.message.setText('Section start A marked in all maps. Choose endpoint B.')
            else:
                start=self.profile_start;self.profile_start=None;self.show_profile(start,(x,y))
        elif mode=='Exclude fit area: two clicks':
            if self.exclusion_start is None:self.exclusion_start=(x,y);self.message.setText('Choose the opposite corner of the adjustment exclusion.')
            else:
                x0,y0=self.exclusion_start;self.exclusion_start=None
                try:self.project.add_exclusion((min(x0,x),min(y0,y),max(x0,x),max(y0,y)));self.log_message('Patch excluded from adjustment estimation; all observations retained.')
                except Exception as e:self.error(str(e))
    def show_profile(self,start,end):
        if not self.project:return
        start,end=np.asarray(start,dtype=float),np.asarray(end,dtype=float)
        if start.shape!=(2,) or end.shape!=(2,) or not np.isfinite(np.r_[start,end]).all() or np.linalg.norm(end-start)<=1e-9:
            self.error('Choose two different finite XY endpoints for section A–B.');return
        self.profile_start=None;self.section_geometry=(tuple(start),tuple(end));self.update_section_line();self.bottom.setCurrentWidget(self.section_widget);self.request_section_refresh()
        self.inspection_panels.setChecked(True)
        if hasattr(self,'qc_window') and self.qc_window.isVisible():self.qc_window.diagnostic_tabs.setCurrentIndex(1)
    def update_section_line(self,preview_end=None):
        geometry=([self.profile_start] if preview_end is None else [self.profile_start,preview_end]) if self.profile_start is not None else self.section_geometry
        points=np.asarray(geometry,dtype=float) if geometry is not None else np.empty((0,2))
        for line,ends,a,b in self.section_marks:
            line.setData(points[:,0],points[:,1]);ends.setData(x=points[:,0],y=points[:,1]);a.setVisible(len(points)>0);b.setVisible(len(points)>1)
            if len(points):a.setPos(*points[0])
            if len(points)>1:b.setPos(*points[1])
    def section_hover(self,position,plot):
        if self.profile_start is None or self.mode.currentText()!='Profile: two clicks' or self.worker:return
        if plot.plotItem.vb.sceneBoundingRect().contains(position):
            point=plot.plotItem.vb.mapSceneToView(position);self.update_section_line((point.x(),point.y()))
    def section_mode_changed(self,text):
        if text!='Profile: two clicks' and self.profile_start is not None:self.clear_section()
    def clear_section(self):
        self.profile_start=None;self.section_geometry=None;self.section_results=None;self.section_epoch+=1;self.section_pending=False
        if hasattr(self,'section_timer'):self.section_timer.stop()
        if hasattr(self,'section_qc'):self.section_qc.clear()
        if hasattr(self,'section_marks'):self.update_section_line()
        if hasattr(self,'qc_window') and self.qc_window.isVisible():self.qc_window.section_qc.clear()
    def request_section_refresh(self,*args):
        if not self.project or self.section_geometry is None:return
        self.section_epoch+=1;self.section_pending=True;self.section_results=None
        self.section_qc.clear('Updating the original / corrected section…')
        if hasattr(self,'qc_window') and self.qc_window.isVisible():self.qc_window.section_qc.clear('Updating the section in the main window…')
        self.section_timer.start(200)
    def refresh_section(self):
        if not self.project or self.section_geometry is None:self.section_pending=False;return
        if self.worker:self.section_pending=True;return
        self.section_pending=False;epoch=self.section_epoch;project=self.project;start,end=self.section_geometry;ids=self.selected_ids();width=self.section_width.value()
        solution=(self.candidate or project.active_solution()) if self.corrected.isChecked() else None
        def done(frame):
            if self.project is not project or epoch!=self.section_epoch:return
            self.section_results=frame;names={s['id']:s['name'] for s in project.swaths()};self.section_qc.set_section(frame,names)
            self.section_qc.setToolTip('Vertical reference: '+project.config.vertical_datum+'\nOriginal soundings; no gridding or smoothing.')
            if hasattr(self,'qc_window') and self.qc_window.isVisible():self.qc_window.section_qc.set_section(frame,names)
            self.log_message(f'Section A–B • {len(frame.observations):,} original / {int(frame.observations["retained"].sum()):,} after • {width:g} m corridor • colours identify swaths')
        self.task('Extracting paired original / corrected section…',lambda progress,cancel:profile_comparison(project,start,end,width,ids,solution,cancel,progress=progress),done)
        self.section_worker=self.worker
    def pick_section_observation(self,observation):
        if not self.project or self.worker:return
        self.pick_at(float(observation['x']),float(observation['y']),source_ids=[int(observation['sid'])],point_index=int(observation['index']))
    def pick_cloud(self,p):
        if self.worker or not self.project:return
        self.pick_at(float(p[0]),float(p[1]),float(p[2]))
    def pick_at(self,x,y,target_z=None,source_ids=None,point_index=None,candidate_id=None):
        project=self.project;ids=self.selected_ids() if source_ids is None else source_ids;solution=project.active_solution()
        # Persist contacts against accepted state; an unaccepted candidate is a preview only.
        radius=max(.25,min(2,self.frame.resolution if self.frame else .5))
        def done(observations):
            if point_index is not None:observations=[p for p in observations if p['point_index']==point_index]
            if not observations:return self.error('No accepted original observations near this pick. Inspect a finer region or a different swath.')
            labels=[f'Line {c["sid"]} · record {c["point_index"]} · elevation {c["z"]:.3f} m · distance {c["distance"]:.3f} m' for c in observations]
            choice,ok=W.QInputDialog.getItem(self,'Resolve contact observation','Select the original sounding supporting this contact:',labels,editable=False)
            if not ok:return
            observation=observations[labels.index(choice)];dialog=ContactDialog(observation,parent=self)
            if dialog.exec()!=W.QDialog.DialogCode.Accepted:return
            try:
                contact=create_contact(project,observation,**dialog.values(),view=dict(layer=self.layer.currentText(),resolution=self.frame.resolution if self.frame else None))
                images=project.root/'contact_images';images.mkdir(exist_ok=True);image=images/(contact['id']+'.png');self.grab().save(str(image))
                if candidate_id:
                    from .targets import review_candidate
                    review_candidate(project,candidate_id,'contact',contact['id']);self.refresh_targets(self.target_run['id'])
                self.refresh_contacts();self.inspection_panels.setChecked(True);self.bottom.setCurrentIndex(1);self.log_message(f'Contact {contact["id"][:8]} saved against original source record {contact["point_index"]}.')
            except Exception as e:self.error(str(e))
        self.task('Resolving pick against full-resolution source observations…',lambda progress,cancel:nearest_observations(project,x,y,radius,ids,solution,limit=128 if point_index is not None else 12,cancel=cancel,target_z=target_z),done)
    def refresh_contacts(self):
        self.contact_rows=list_contacts(self.project) if self.project else [];self.contacts_table.setRowCount(len(self.contact_rows))
        for i,c in enumerate(self.contact_rows):
            for j,value in enumerate([c['id'][:8],c['interpretation'],f'{c["x"]:.3f}',f'{c["y"]:.3f}',f'{c["z"]:.3f}',c['confidence'],'REVIEW' if c['needs_review'] else 'Current']):self.contacts_table.setItem(i,j,W.QTableWidgetItem(value))
        self.contact_markers.setData(x=[c['x'] for c in self.contact_rows],y=[c['y'] for c in self.contact_rows])
    def selected_contact(self):
        row=self.contacts_table.currentRow();return self.contact_rows[row] if 0<=row<len(self.contact_rows) else None
    def review_contact(self):
        c=self.selected_contact()
        if not c:return
        dialog=ContactDialog(c,c,self)
        if dialog.exec()==W.QDialog.DialogCode.Accepted:
            values=dialog.values();values['dimensions']=json.dumps(values['dimensions']);values['needs_review']=0 if dialog.review.isChecked() else c['needs_review']
            try:update_contact(self.project,c['id'],**values);self.refresh_contacts()
            except Exception as e:self.error(str(e))
    def recalculate_contact(self):
        c=self.selected_contact()
        if not c:return
        project=self.project
        self.task('Recalculating contact from its original source record…',lambda progress,cancel:refresh_contact(project,c['id']),lambda _:self.refresh_contacts())
    def goto_contact(self,*args):
        c=self.selected_contact()
        if c:self.render((c['x']-12,c['y']-12,c['x']+12,c['y']+12))
    def find_candidates(self):
        return self.target_search()

    def export_menu(self):
        if not self.require() or self.worker:return
        menu=W.QMenu(self)
        actions=[('Current visualisation GeoTIFF (one band)',self.export_raster),('Bathymetry + QA GeoTIFF (three bands)',self.export_qa_raster),('Selected swath LAS/LAZ',self.export_swath),('Contacts GeoPackage / CSV / GeoJSON',self.export_contact_file),('Save current area as report example',self.save_report_example),('Processing report (PDF / HTML)',self.export_report)]
        for label,fn in actions:menu.addAction(label,fn)
        menu.exec(QtGui.QCursor.pos())
    def export_raster(self):
        return self.export_product_dialog()

    def export_qa_raster(self):
        path,_=W.QFileDialog.getSaveFileName(self,'Export full-resolution bathymetry',filter='GeoTIFF (*.tif)')
        if not path:return
        resolution,ok=W.QInputDialog.getDouble(self,'Raster resolution','Cell size in metres (must divide project tile size):',.5,.02,128,3)
        if not ok:return
        estimator,ok=W.QInputDialog.getItem(self,'Surface estimator','Choose an estimator; shoalest preserves upper object returns and also spikes:',['mean','shoalest','deepest'],editable=False)
        if not ok:return
        project=self.project;ids=self.selected_ids()
        self.task('Exporting original-resolution observations to a tiled bathymetry raster…',lambda progress,cancel:export_geotiff(project,path,resolution,ids,project.active_solution(),progress,cancel,estimator),lambda p:self.log_message('Saved '+p))
    def export_swath(self):
        s=self.current_swath()
        if not s:return
        path,_=W.QFileDialog.getSaveFileName(self,'Export swath with original attributes',s['name']+'_corrected.laz','LAS/LAZ (*.las *.laz)')
        if not path:return
        project=self.project
        self.task('Exporting source attributes and accepted corrections…',lambda progress,cancel:export_las(project,s['id'],path,project.active_solution(),progress,cancel),lambda p:self.log_message('Saved '+p))
    def export_contact_file(self):
        path,_=W.QFileDialog.getSaveFileName(self,'Export contacts',filter='GeoPackage (*.gpkg);;CSV (*.csv);;GeoJSON (*.geojson)')
        if path:
            try:self.log_message('Saved '+export_contacts(self.project,path))
            except Exception as e:self.error(str(e))
    def export_report(self):
        if not self.require() or self.worker:return
        from .report import write_report
        path,selected=W.QFileDialog.getSaveFileName(self,'Save processing report','processing_report.pdf','PDF (*.pdf);;HTML (*.html)')
        if not path:return
        if Path(path).suffix.lower()=='.html' or selected.startswith('HTML'):
            try:write_report(self.project,path,self.candidate or self.project.active_solution());self.project.record_output('HTML processing report',path);self.log_message('Saved '+path)
            except Exception as e:self.error(str(e))
            return
        if not self.ensure_report_dependencies():return
        from .report_gui import ReportDialog
        from .pdf_report import write_pdf_report
        dialog=ReportDialog(self)
        if dialog.exec()!=W.QDialog.DialogCode.Accepted:dialog.deleteLater();return
        if not Path(path).suffix:path+='.pdf'
        options=dialog.options();dialog.deleteLater();project=self.project;solution=self.candidate if options.state=='preview' else project.active_solution()
        self.task('Generating PDF: processing history, data figures and contact catalogue…',lambda progress,cancel:write_pdf_report(project,path,solution,options,progress,cancel),lambda result:self.log_message('Saved PDF and processing snapshot: '+result))
    def ensure_report_dependencies(self):
        try:import reportlab;import PIL
        except ImportError:
            self.error('PDF reporting needs two additional packages. From your application folder run:\n.venv\\Scripts\\python.exe -m pip install reportlab==4.4.9 pillow==13.0.0\nThen restart Lacus.');return False
        return True
    def save_report_example(self):
        if not self.require() or self.worker:return
        if self.frame is None or not self.selected_ids():return self.error('Load an inspection area and select contributing swaths first.')
        if not self.ensure_report_dependencies():return
        name,ok=W.QInputDialog.getText(self,'Save representative report example','Example title:',text='Swath overlap inspection')
        if not ok or not name.strip():return
        from .report_assets import save_example
        project=self.project;bbox=self.inspection_bbox or project.bounds(self.selected_ids());ids=self.selected_ids();solution=self.loaded_solution;style=self.layer.currentText();pixel=self.grid_resolution.value() or .25;section=self.section_results
        background=self.background_metres;illumination=self.illumination;levels=self.manual_levels.get(style)
        self.task('Saving before/after data images for later PDF reports…',lambda progress,cancel:save_example(project,name.strip(),bbox,ids,solution,style,pixel,section,progress,cancel,background_metres=background,illumination=illumination,levels=levels),lambda result:self.log_message('Report example saved: '+result))
    def show_opals(self):
        from .opals_backend import discover
        result=discover();text='OPALS installation: '+('detected' if result['available'] else 'not detected')+'\n\nPromising: ODM, Grid/Cell, constrained ICP, feature analysis.\n\nStripAdjust requires original laser-scanner observations; Snellius models laser bathymetry, not acoustic refraction.\n\nICP and some vendor tools require MATLAB Runtime. A suitable licence is required for lake-scale processing.\n\nThe bundled docs/OPALS_ASSESSMENT.md contains the documented assessment and an unrun comparison plan. The command-line opals benchmark adapter can run after installing/licensing OPALS.'
        W.QMessageBox.information(self,'OPALS backend assessment',text)
    def closeEvent(self,event):
        if self.worker or any(worker.isRunning() for worker in self.workers):
            for worker in self.workers:worker.cancel.set()
            self.message.setText('Cancelling the active task. Close the window again after it finishes.');event.ignore()
        else:
            from .qt_cleanup import close_plots
            self.timer.stop();self.section_timer.stop();self.detail_timer.stop();close_plots(self);self.section_qc.close();event.accept()


def launch():
    app=W.QApplication.instance() or W.QApplication(sys.argv);app.setStyle('Fusion');app.setStyleSheet(STYLE)
    window=MainWindow()
    if len(sys.argv)>1 and Path(sys.argv[1]).is_dir():
        try:window.set_project(Project(sys.argv[1]))
        except Exception as e:window.error(str(e))
    window.show();sys.exit(app.exec())
