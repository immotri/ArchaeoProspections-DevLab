"""Separate, lightweight geometry-checking application; no processing project."""
from pathlib import Path
from types import SimpleNamespace
from dataclasses import replace
import json
import sys
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore,QtGui,QtWidgets as W
from pyproj import CRS,Transformer
from .gui import STYLE,Worker,ImportDialog,button,MetreAxis
from .readers import ImportOptions,inspect_source
from .batch import subsequent_options
from .display import PALETTE
from .geometry_check import scan_geometry,coverage_polygons,export_footprints


class CheckerWindow(W.QMainWindow):
    def __init__(self):
        super().__init__();self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose,True);self.setWindowTitle('Lacus • Swath Geometry Checker');self.resize(1400,900)
        self.worker=None;self.workers=[];self.report=None;self.polygons={};self.labels=[]
        root=W.QWidget();self.setCentralWidget(root);layout=W.QVBoxLayout(root)
        brand=W.QLabel('LACUS  /  SWATH GEOMETRY CHECKER');brand.setObjectName('brand');layout.addWidget(brand)
        note=W.QLabel('1 · Load LAS/FAU   →   2 · Check footprint positions   →   3 · Export one polygon shapefile per swath');layout.addWidget(note)
        row=W.QHBoxLayout();row.addWidget(button('Load LAS / FAU…',self.load_files,True));row.addWidget(button('Open checker workspace…',self.open_workspace));row.addWidget(button('Export polygon shapefiles…',self.export));row.addWidget(button('Fit all',lambda:self.draw(True)))
        self.labels_toggle=W.QCheckBox('Labels');self.labels_toggle.setChecked(True);self.labels_toggle.toggled.connect(lambda:self.draw(False));row.addWidget(self.labels_toggle)
        self.geographic=W.QCheckBox('WGS84 location');self.geographic.toggled.connect(lambda:self.draw(True));row.addWidget(self.geographic);row.addStretch();layout.addLayout(row)
        splitter=W.QSplitter();layout.addWidget(splitter,1);self.lines=W.QTreeWidget();self.lines.setHeaderLabels(['Swath / file','Soundings']);self.lines.setMinimumWidth(300);self.lines.itemSelectionChanged.connect(self.select_line);splitter.addWidget(self.lines)
        self.lines.header().setSectionResizeMode(0,W.QHeaderView.ResizeMode.Stretch);self.lines.header().setSectionResizeMode(1,W.QHeaderView.ResizeMode.ResizeToContents)
        self.map=pg.PlotWidget(axisItems={'left':MetreAxis(orientation='left'),'bottom':MetreAxis(orientation='bottom')});self.map.setAspectLocked(True);self.map.showGrid(x=True,y=True,alpha=.2);splitter.addWidget(self.map);splitter.setSizes([330,1050])
        for axis in ('left','bottom'):self.map.getAxis(axis).enableAutoSIPrefix(False)
        self.log=W.QPlainTextEdit();self.log.setReadOnly(True);self.log.setMaximumHeight(130);layout.addWidget(self.log)
        footer=W.QHBoxLayout();self.status=W.QLabel('Geometry only · Original files remain unchanged · No depth adjustment');footer.addWidget(self.status,1);self.progress=W.QProgressBar();self.progress.setRange(0,1000);footer.addWidget(self.progress);footer.addWidget(button('Cancel',self.cancel_task));layout.addLayout(footer)

    def error(self,text):self.log.appendPlainText(text);W.QMessageBox.warning(self,'Geometry checker',text.split('\n\n')[0])
    def task(self,fn,done):
        if self.worker:return self.error('Wait for the current scan/export or cancel it.')
        worker=Worker(fn,self);self.worker=worker;self.workers.append(worker)
        worker.progress.connect(lambda value,message:(self.progress.setValue(int(value*1000)),self.status.setText(message)))
        def complete(result):self.worker=None;self.progress.setValue(1000);done(result)
        def failed(text):self.worker=None;self.error(text)
        worker.done.connect(complete);worker.failed.connect(failed);worker.finished.connect(lambda:self.workers.remove(worker));worker.finished.connect(worker.deleteLater);worker.start()
    def cancel_task(self):
        if self.worker:self.worker.cancel.set()
    def load_files(self):
        if self.worker:return
        paths,_=W.QFileDialog.getOpenFileNames(self,'Select all survey swaths','','Sonar clouds (*.las *.laz *.fau *.fau1 *.fu2)')
        if not paths:return
        default=''
        try:
            crs=inspect_source(paths[0]).get('crs');authority=CRS(crs).to_authority() if crs else None;default=':'.join(authority) if authority else (crs or '')
        except ValueError:pass
        target,ok=W.QInputDialog.getText(self,'Map coordinates','Output map CRS (projected, metres; source CRS is reviewed next):',text=default)
        if not ok:return
        try:
            reference=CRS(target)
            if not reference.is_projected:raise ValueError('Map CRS must be projected.')
        except Exception as exc:return self.error(str(exc))
        cell,ok=W.QInputDialog.getDouble(self,'Footprint detail','Coverage cell size (m). Smaller pixels retain finer gaps but increase scan/index cost:',2.,.05,100,2)
        if not ok:return
        folder=W.QFileDialog.getExistingDirectory(self,'Choose a checker workspace for the reusable geometry index')
        if not folder:return
        from .preflight import inspect_batch
        from .preflight_gui import PreflightDialog
        def ready(entries):
            dialog=PreflightDialog(entries,target,self)
            if dialog.exec()!=W.QDialog.DialogCode.Accepted:dialog.deleteLater();return
            inputs=dialog.inputs();dialog.deleteLater()
            def work(progress,cancel):
                report=scan_geometry(inputs,target,folder,cell,progress=lambda f,msg:progress(.75*f,msg),cancel=cancel)
                polygons={}
                for i,s in enumerate(report['swaths']):
                    polygons[s['id']]=coverage_polygons(folder,s['id'],cancel=cancel);progress(.75+.25*(i+1)/max(1,len(report['swaths'])),f'Outline: {s["name"]}')
                return report,polygons
            self.task(work,self.accept_scan)
        self.task(lambda p,c:inspect_batch(paths,target,p,c),ready)

    def accept_scan(self,value):
        self.report,self.polygons=value;self.lines.clear()
        for swath in self.report['swaths']:
            item=W.QTreeWidgetItem([swath['name'],f'{swath["n"]:,}']);item.setData(0,QtCore.Qt.ItemDataRole.UserRole,swath['id']);item.setToolTip(0,swath['path']);self.lines.addTopLevelItem(item)
        self.draw(True);self.log.appendPlainText(f'{len(self.report["swaths"])} swaths · {self.report["cell_size"]:g} m coverage cells · {self.report["seconds"]:.2f} s scan. Outlines retain coverage holes; their precision is the coverage cell size.')
        for failed in self.report['failures']:self.log.appendPlainText('FAILED: '+failed['source']+' — '+failed['error'])
        self.status.setText(f'{len(self.report["swaths"])} swaths · {len(self.report["failures"])} failed files · {self.report["crs"]}')
    def open_workspace(self):
        if self.worker:return
        folder=W.QFileDialog.getExistingDirectory(self,'Open checker workspace')
        if not folder:return
        try:report=json.loads((Path(folder)/'geometry_scan.json').read_text('utf-8'));report['workspace']=folder
        except Exception as exc:return self.error(str(exc))
        self.task(lambda progress,cancel:(report,{s['id']:coverage_polygons(folder,s['id'],cancel=cancel) for s in report['swaths']}),self.accept_scan)
    def draw(self,fit=False):
        if not self.report:return
        bounds=self.map.viewRange();self.map.clear();self.labels=[]
        transform=Transformer.from_crs(self.report['crs'],4326,always_xy=True) if self.geographic.isChecked() else None
        self.map.setAspectLocked(not bool(transform));self.map.setLabel('bottom','Longitude' if transform else 'Easting',units='deg' if transform else 'm');self.map.setLabel('left','Latitude' if transform else 'Northing',units='deg' if transform else 'm')
        for swath in self.report['swaths']:
            color=PALETTE[swath['id']%len(PALETTE)]
            for polygon in self.polygons.get(swath['id'],[]):
                for ring in polygon:
                    a=np.asarray(ring);x,y=a[:,0],a[:,1]
                    if transform:x,y=transform.transform(x,y,errcheck=True)
                    curve=pg.PlotCurveItem(x,y,pen=pg.mkPen(tuple(map(int,color)),width=1.5),clickable=True);curve.setClickable(True,width=8);curve.sigClicked.connect(lambda *_,sid=swath['id']:self.choose(sid));self.map.addItem(curve)
            if self.labels_toggle.isChecked():
                x,y=(swath['xmin']+swath['xmax'])/2,(swath['ymin']+swath['ymax'])/2
                if transform:x,y=transform.transform(x,y)
                label=pg.TextItem(swath['name'],color=tuple(map(int,color)),anchor=(.5,.5));label.setPos(x,y);self.map.addItem(label);self.labels.append(label)
        if fit:self.map.autoRange(padding=.05)
        else:self.map.setRange(xRange=bounds[0],yRange=bounds[1],padding=0)
    def choose(self,sid):
        for i in range(self.lines.topLevelItemCount()):
            if self.lines.topLevelItem(i).data(0,QtCore.Qt.ItemDataRole.UserRole)==sid:self.lines.setCurrentItem(self.lines.topLevelItem(i));return
    def select_line(self):
        selected=self.lines.selectedItems()
        if not selected or not self.report:return
        sid=selected[0].data(0,QtCore.Qt.ItemDataRole.UserRole);s=next(s for s in self.report['swaths'] if s['id']==sid)
        self.status.setText(f'{s["name"]} · X {s["xmin"]:.2f} … {s["xmax"]:.2f} · Y {s["ymin"]:.2f} … {s["ymax"]:.2f} · {s["path"]}')
    def export(self):
        if not self.report or self.worker:return
        folder=W.QFileDialog.getExistingDirectory(self,'Choose an empty output folder for shapefiles')
        if folder:self.task(lambda progress,cancel:export_footprints(self.report,folder,progress,cancel),lambda result:self.log.appendPlainText(f'Exported {len(result)-1} individual shapefiles plus all_swaths.shp. Keep .shp/.shx/.dbf/.prj/.cpg together.'))
    def closeEvent(self,event):
        if any(worker.isRunning() for worker in self.workers):self.cancel_task();event.ignore();self.status.setText('Cancelling; close again after the worker stops.');return
        from .qt_cleanup import close_plots
        close_plots(self)
        event.accept()


def launch():
    app=W.QApplication.instance() or W.QApplication(sys.argv);app.setStyle('Fusion');app.setStyleSheet(STYLE);window=CheckerWindow();window.show();sys.exit(app.exec())
