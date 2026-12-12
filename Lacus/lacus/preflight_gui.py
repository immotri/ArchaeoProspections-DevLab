"""One batch review for hundreds of swaths; explicit source-label overrides."""
from dataclasses import asdict
from pathlib import Path
import json
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore,QtGui,QtWidgets as W
from .preflight import (short_crs,inspect_geometry,batch_diagnostics,
                        apply_source_crs,validated_inputs)
from .readers import ImportOptions


class PreflightDialog(W.QDialog):
    def __init__(self,entries,target_crs,parent=None,context=None):
        super().__init__(parent);self.entries=entries;self.target_crs=target_crs;self.updating=False;self.diagnostics=[];self.context=context or []
        self.setWindowTitle('1 · Check file positions and coordinate systems before import');self.resize(1280,850)
        outer=W.QVBoxLayout(self)
        text=W.QLabel(f'Project / output CRS: {target_crs}. Review all files together before the full import. The source CRS must describe the numbers actually stored in each file. A stored label can be wrong. No CRS is guessed or corrected automatically.');text.setWordWrap(True);outer.addWidget(text)
        split=W.QSplitter();outer.addWidget(split,1)
        self.table=W.QTableWidget(len(entries),7);self.table.setHorizontalHeaderLabels(['File / soundings','Stored CRS label','Actual source CRS','Z convention','Split LAS IDs','Swap X / Y','Position / review']);self.table.setSelectionBehavior(W.QAbstractItemView.SelectionBehavior.SelectRows);self.table.setSelectionMode(W.QAbstractItemView.SelectionMode.ExtendedSelection);split.addWidget(self.table)
        self.table.horizontalHeader().setSectionResizeMode(W.QHeaderView.ResizeMode.ResizeToContents);self.table.horizontalHeader().setSectionResizeMode(0,W.QHeaderView.ResizeMode.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(0,W.QHeaderView.ResizeMode.Interactive);self.table.setColumnWidth(0,220)
        right=W.QWidget();rv=W.QVBoxLayout(right);self.map=pg.PlotWidget();self.map.setAspectLocked(True);self.map.showGrid(x=True,y=True,alpha=.2);self.map.setLabel('bottom','Project easting',units='m');self.map.setLabel('left','Project northing',units='m');rv.addWidget(self.map,2)
        self.details=W.QTextBrowser();rv.addWidget(self.details,1);split.addWidget(right);split.setSizes([850,430])
        for axis in ('left','bottom'):self.map.getAxis(axis).enableAutoSIPrefix(False)
        row=W.QHBoxLayout();outer.addLayout(row);self.crs=W.QLineEdit();self.crs.setPlaceholderText('e.g. EPSG:32633 — use the survey records');row.addWidget(W.QLabel('Source CRS:'));row.addWidget(self.crs,1)
        row.addWidget(self._button('Apply to selected rows',lambda:self.apply_crs(False)));row.addWidget(self._button('Apply to all rows',lambda:self.apply_crs(True)))
        self.override=W.QCheckBox('Ignore incorrect CRS labels stored in the selected files');outer.addWidget(self.override)
        self.reason=W.QLineEdit();self.reason.setPlaceholderText('Evidence / reason for a label correction, e.g. acquisition log, original survey CRS or control points');outer.addWidget(self.reason)
        self.bulk_result=W.QLabel();self.bulk_result.setWordWrap(True);outer.addWidget(self.bulk_result)
        row=W.QHBoxLayout();outer.addLayout(row)
        self.z=W.QComboBox();self.z.addItems(['auto','up','down']);row.addWidget(W.QLabel('Z convention:'));row.addWidget(self.z)
        row.addWidget(self._button('Apply Z to selected rows',self.apply_z));self.split_ids=W.QCheckBox('Separate swaths by LAS point_source_id');row.addWidget(self.split_ids)
        row.addWidget(self._button('Apply grouping to all LAS',self.apply_grouping));row.addWidget(self._button('FAU byte order / layout…',self.fau_options));row.addWidget(self._button('Fit positions',lambda:self.draw(True)));row.addStretch()
        rv.addWidget(self._button('Check location in OpenStreetMap (online)',self.open_location))
        note=W.QLabel('Z: up = elevation; down = positive depth. Swapping X/Y changes axis order before reprojection. The position map uses LAS header extents or a distributed FAU sample; exact coverage is built during import. A plausible location does not prove the CRS or vertical datum.');note.setWordWrap(True);outer.addWidget(note)
        self.confirm=W.QCheckBox('I confirm that each file, or each selected LAS source-ID group, represents one swath.');outer.addWidget(self.confirm)
        self.review=W.QCheckBox('I have reviewed any position warnings; disconnected areas may be intentional.');outer.addWidget(self.review)
        self.status=W.QLabel();outer.addWidget(self.status)
        buttons=W.QDialogButtonBox();self.import_button=buttons.addButton('Import reviewed files',W.QDialogButtonBox.ButtonRole.AcceptRole);buttons.addButton(W.QDialogButtonBox.StandardButton.Cancel);buttons.accepted.connect(self.checked);buttons.rejected.connect(self.reject);outer.addWidget(buttons)
        self.timer=QtCore.QTimer(self);self.timer.setSingleShot(True);self.timer.timeout.connect(self.refresh)
        self.populate();self.table.itemChanged.connect(lambda *_:self.timer.start(250));self.table.itemSelectionChanged.connect(lambda:self.draw(False));self.refresh()
        if entries:self.table.selectRow(0)

    def _button(self,text,slot):
        b=W.QPushButton(text);b.clicked.connect(slot);return b

    def populate(self):
        self.updating=True;self.table.blockSignals(True)
        for row,entry in enumerate(self.entries):
            meta=entry['metadata'];opts=ImportOptions(**entry['options'])
            values=[Path(entry['path']).name+f'\n{meta.get("point_count",0):,} soundings',short_crs(meta.get('crs')),opts.declared_crs or '',opts.z_mode,None,None,'']
            for col,value in enumerate(values):
                item=W.QTableWidgetItem(value or '')
                if col in (0,1,6):item.setFlags(item.flags()&~QtCore.Qt.ItemFlag.ItemIsEditable)
                if col in (4,5):
                    item.setFlags((item.flags()|QtCore.Qt.ItemFlag.ItemIsUserCheckable)&~QtCore.Qt.ItemFlag.ItemIsEditable)
                    item.setCheckState(QtCore.Qt.CheckState.Checked if (opts.split_source if col==4 else opts.swap_xy) else QtCore.Qt.CheckState.Unchecked)
                self.table.setItem(row,col,item)
        self.table.blockSignals(False);self.updating=False

    def sync(self):
        for row,entry in enumerate(self.entries):
            opts=ImportOptions(**entry['options']);opts.declared_crs=self.table.item(row,2).text().strip() or None;opts.z_mode=self.table.item(row,3).text().strip()
            opts.split_source=self.table.item(row,4).checkState()==QtCore.Qt.CheckState.Checked;opts.swap_xy=self.table.item(row,5).checkState()==QtCore.Qt.CheckState.Checked
            entry['options']=asdict(opts)

    def rows(self,all_rows=False):return list(range(len(self.entries))) if all_rows else sorted({item.row() for item in self.table.selectedItems()})
    def apply_crs(self,all_rows):
        try:
            self.sync();indices=self.rows(all_rows);before=[json.dumps(self.entries[i]['options'],sort_keys=True) for i in indices]
            apply_source_crs(self.entries,indices,self.crs.text().strip(),self.override.isChecked(),self.reason.text());updated=sum(json.dumps(self.entries[i]['options'],sort_keys=True)!=old for i,old in zip(indices,before));self.populate();self.refresh()
            self.bulk_result.setText(f'{updated} row settings changed. Different stored CRS labels are retained unless you explicitly enable the label override and state its evidence. Review each row’s source CRS and location.')
        except Exception as exc:W.QMessageBox.warning(self,'Source CRS',str(exc))
    def apply_z(self):
        self.sync()
        for i in self.rows():self.entries[i]['options']['z_mode']=self.z.currentText()
        self.populate();self.refresh()
    def apply_grouping(self):
        self.sync()
        for entry in self.entries:
            if entry['metadata'].get('format')=='LAS':entry['options']['split_source']=self.split_ids.isChecked()
        self.populate();self.refresh()
    def fau_options(self):
        rows=self.rows()
        order,ok=W.QInputDialog.getItem(self,'FAU layout','For selected FAU files: byte order if no recognised header exists',['Use recognised header','little','big'],editable=False)
        if not ok:return
        variant,ok=W.QInputDialog.getItem(self,'FAU variant','Documented FAU1, or historical FU2 (different angle semantics)',['FAU1','FU2'],editable=False)
        if not ok:return
        self.sync()
        for i in rows:
            e=self.entries[i]
            if Path(e['path']).suffix.lower() not in ('.fau','.fau1','.fu2'):continue
            opts=ImportOptions(**e['options']);opts.headerless_endian=None if order.startswith('Use') else order;opts.fau_variant=1 if variant=='FAU1' else 2
            try:e['metadata']=inspect_geometry(e['path'],opts);e['error']=None;e['options']=asdict(opts)
            except Exception as exc:e['error']=str(exc)
        self.populate();self.refresh()
    def refresh(self):
        self.sync();self.diagnostics=batch_diagnostics(self.entries,self.target_crs);errors=warnings=0;self.table.blockSignals(True)
        for i,item in enumerate(self.diagnostics):
            errors+=bool(item['error']);warnings+=bool(item['warnings']);p=item['preview']
            text='ERROR: '+item['error'] if item['error'] else ('REVIEW: '+item['warnings'][0] if item['warnings'] else f'{p["lon"]:.5f}°, {p["lat"]:.5f}° — check against survey location')
            self.table.item(i,6).setText(text);self.table.item(i,6).setToolTip(text)
            self.table.item(i,6).setForeground(QtGui.QColor('#f29b82' if item['error'] else ('#f0cc78' if item['warnings'] else '#71d9c6')))
        self.table.blockSignals(False);count=sum(e['metadata'].get('point_count',0) for e in self.entries);source_bytes=sum(e.get('size_bytes',0) for e in self.entries);self.status.setText(f'{len(self.entries)} files · {count:,} soundings · {errors} blocked · {warnings} position warnings\nMinimum processing storage: {(source_bytes+count*50)/1024**3:.2f} GiB for snapshots and raw observations before deduplication; indexes and maps need additional space.');self.import_button.setEnabled(errors==0);self.draw(True)
    def draw(self,fit):
        self.map.clear();selected=set(self.rows());details=[]
        for s in self.context:
            x0,y0,x1,y1=(s[k] for k in ('xmin','ymin','xmax','ymax'))
            self.map.plot([x0,x1,x1,x0,x0],[y0,y0,y1,y1,y0],pen=pg.mkPen('#64788b',width=1,style=QtCore.Qt.PenStyle.DashLine))
        for i,(entry,check) in enumerate(zip(self.entries,self.diagnostics)):
            if not check['preview']:
                if i in selected:details.append(Path(entry['path']).name+': '+str(check['error']))
                continue
            p=check['preview'];a=np.asarray(p['outline']);color='#ffce76' if i in selected else ('#ef8c80' if check['warnings'] else '#4bbcb7')
            self.map.plot(a[:,0],a[:,1],pen=pg.mkPen(color,width=2 if i in selected else 1))
            centre=np.mean(a,axis=0);self.map.plot([centre[0]],[centre[1]],pen=None,symbol='o',symbolSize=9 if i in selected else 6,symbolBrush=color,symbolPen=None)
            if i in selected:details.append(f'{Path(entry["path"]).name}\nSource: {p["source_crs"]} → project: {p["target_crs"]}\nLocation: {p["lon"]:.6f}°, {p["lat"]:.6f}°\n{p["preview_method"]}\n{p["operation"]}\n'+ '\n'.join(check['warnings']+p.get('notes',[])))
        self.details.setPlainText('\n\n'.join(details[:8]))
        if fit:self.map.autoRange(padding=.06)
    def inputs(self):self.sync();return validated_inputs(self.entries,self.target_crs,self.confirm.isChecked())
    def open_location(self):
        selected=self.rows()
        if selected and self.diagnostics[selected[0]]['preview']:
            p=self.diagnostics[selected[0]]['preview'];QtGui.QDesktopServices.openUrl(QtCore.QUrl(f'https://www.openstreetmap.org/#map=15/{p["lat"]:.7f}/{p["lon"]:.7f}'))
    def checked(self):
        try:
            self.refresh();self.inputs()
            if any(r['warnings'] for r in self.diagnostics) and not self.review.isChecked():raise ValueError('Review the flagged positions, then acknowledge the position warnings.')
        except Exception as exc:W.QMessageBox.warning(self,'Import review',str(exc));return
        self.accept()
