"""Sonar metadata mapping, constrained model options, interactive residual QC."""
import json
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore,QtWidgets as W
from .attributes import available_mappings,save_mappings
from .leveling import LevelOptions,evaluate,PAIR
from .section_gui import SectionQC


class AttributeDialog(W.QDialog):
    def __init__(self,project,parent=None):
        super().__init__(parent);self.project=project;self.setWindowTitle('Map original sonar attributes');self.resize(850,540)
        self.swaths=project.swaths();self.mappings=available_mappings(project);self.current=None;self.loading=False
        layout=W.QVBoxLayout(self);note=W.QLabel('Select the actual sonar fields and units. LAS scan_angle is not automatically treated as beam angle. FAU v1 provides beam angle (0.01°) and timestamp; FU2 angle semantics are unsupported. Existing raw caches do not need reimporting.');note.setWordWrap(True);layout.addWidget(note)
        self.line=W.QComboBox();self.line.addItems([s['name'] for s in self.swaths]);layout.addWidget(self.line)
        form=W.QFormLayout();layout.addLayout(form);self.fields={}
        for key,label in [('angle','Signed beam angle dimension'),('across','Signed across-track distance dimension'),('along','Along-track ping or timestamp dimension')]:
            box=W.QComboBox();self.fields[key]=box;form.addRow(label,box)
        self.angle_scale=W.QDoubleSpinBox();self.angle_scale.setRange(-100000,100000);self.angle_scale.setDecimals(8);self.angle_scale.setValue(1);form.addRow('Beam units → degrees (multiplier)',self.angle_scale)
        self.across_scale=W.QDoubleSpinBox();self.across_scale.setRange(-100000,100000);self.across_scale.setDecimals(8);self.across_scale.setValue(1);form.addRow('Across units → metres (multiplier)',self.across_scale)
        self.kind=W.QComboBox();self.kind.addItems(['timestamp','ping']);form.addRow('Along-track units',self.kind)
        self.shared=W.QCheckBox('Apply this mapping to all LAS swaths with the same dimensions');self.shared.setChecked(True);layout.addWidget(self.shared)
        self.info=W.QLabel();self.info.setWordWrap(True);layout.addWidget(self.info)
        buttons=W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Save|W.QDialogButtonBox.StandardButton.Cancel);buttons.accepted.connect(self.save);buttons.rejected.connect(self.reject);layout.addWidget(buttons)
        self.line.currentIndexChanged.connect(self.switch);self.switch(0)
    def remember(self):
        if self.current is None:return
        swath=self.swaths[self.current];meta=json.loads(swath['metadata'])
        if meta['format']=='FAU':return
        self.mappings[str(swath['id'])]={key:box.currentData() for key,box in self.fields.items()}
        self.mappings[str(swath['id'])].update(angle_scale=self.angle_scale.value(),across_scale=self.across_scale.value(),along_kind=self.kind.currentText())
    def switch(self,index):
        self.remember();self.current=index
        if index<0:return
        swath=self.swaths[index];meta=json.loads(swath['metadata']);old=self.mappings.get(str(swath['id']),{});native=meta['format']=='FAU'
        for key,box in self.fields.items():
            box.clear();box.addItem('Unknown / not supplied',None)
            if not native:
                for name in meta['dimensions']:box.addItem(name,name)
                suggestion={'angle':'beam_angle','across':'across_track','along':'ping_id' if 'ping_id' in meta['dimensions'] else 'gps_time'}[key]
                pos=box.findData(old.get(key,suggestion));box.setCurrentIndex(max(0,pos))
            box.setEnabled(not native)
        self.angle_scale.setValue(old.get('angle_scale') or 1);self.across_scale.setValue(old.get('across_scale') or 1);self.kind.setCurrentText(old.get('along_kind') or ('ping' if self.fields['along'].currentData()=='ping_id' else 'timestamp'))
        for control in (self.angle_scale,self.across_scale,self.kind):control.setEnabled(not native)
        self.info.setText(('FAU v1: documented beam angle and timestamp are available.' if meta.get('variant')==1 else 'This FAU variant has no supported beam-angle field; degree-two beam correction is unavailable.') if native else f'{swath["name"]}: proposals based on dimension names require your confirmation. Across-track distance must remain signed; never substitute global easting or scan direction.')
    def save(self):
        self.remember()
        if self.shared.isChecked() and self.current is not None:
            swath=self.swaths[self.current];mapping=self.mappings.get(str(swath['id']))
            if mapping:
                for s in self.swaths:
                    meta=json.loads(s['metadata'])
                    if meta['format']=='LAS' and all(not mapping.get(key) or mapping[key] in meta['dimensions'] for key in self.fields):self.mappings[str(s['id'])]=dict(mapping)
        try:save_mappings(self.project,self.mappings)
        except Exception as exc:W.QMessageBox.warning(self,'Attribute mapping',str(exc));return
        self.accept()


class LevelDialog(W.QDialog):
    def __init__(self,project,parent=None):
        super().__init__(parent);self.project=project;self.setWindowTitle('Empirical quadratic swath matching');self.resize(650,590)
        layout=W.QVBoxLayout(self);note=W.QLabel('Fit only inter-line residuals: Cᵢ(u) = aᵢu² + bᵢu + cᵢ. Each component has a fixed reference. Corrections remain separate from raw data.');note.setWordWrap(True);layout.addWidget(note);form=W.QFormLayout();layout.addLayout(form)
        self.coordinate=W.QComboBox();self.coordinate.addItem('Signed sonar beam angle (degrees)','angle');self.coordinate.addItem('Signed distance from nadir (metres)','across');form.addRow('Across-swath correction coordinate',self.coordinate)
        self.anchor=W.QComboBox();self.anchor.addItem('First swath in each connected component',None)
        for s in project.swaths():self.anchor.addItem(s['name'],s['id'])
        form.addRow('Fixed reference line',self.anchor)
        self.cutoff_enabled=W.QCheckBox('Exclude outer beams from matching and products');self.cutoff_enabled.setChecked(True);form.addRow('',self.cutoff_enabled)
        self.cutoff=W.QDoubleSpinBox();self.cutoff.setRange(1,89);self.cutoff.setValue(65);self.cutoff.setSuffix(' degrees');form.addRow('Maximum |beam angle|',self.cutoff)
        self.weighted=W.QCheckBox('Use beam-angle weighted mean (no spatial smoothing)');self.weighted.setChecked(True);form.addRow('',self.weighted)
        self.power=W.QDoubleSpinBox();self.power.setRange(0,20);self.power.setValue(4);form.addRow('cos(angle) exponent n',self.power)
        self.cell=W.QComboBox();self.cell.addItems(['0.25','0.5','1','2','4','8']);self.cell.setCurrentText('1');form.addRow('Matching cell size (m; estimation only)',self.cell)
        self.rough=W.QDoubleSpinBox();self.rough.setRange(.005,5);self.rough.setDecimals(3);self.rough.setValue(.15);form.addRow('Maximum local plane roughness (m)',self.rough)
        self.limit=W.QDoubleSpinBox();self.limit.setRange(.01,20);self.limit.setValue(2);form.addRow('Maximum permitted correction (m)',self.limit)
        self.tolerance=W.QDoubleSpinBox();self.tolerance.setRange(.001,5);self.tolerance.setDecimals(3);self.tolerance.setValue(.05);form.addRow('Spatial holdout P95 target (m)',self.tolerance)
        self.advanced=W.QCheckBox('Advanced: varying coefficients along mapped ping/time');form.addRow('',self.advanced)
        self.window=W.QDoubleSpinBox();self.window.setRange(.01,10000000);self.window.setValue(200);form.addRow('Window length (ping numbers or timestamp seconds)',self.window)
        self.smooth=W.QDoubleSpinBox();self.smooth.setRange(.001,10);self.smooth.setDecimals(3);self.smooth.setValue(.05);form.addRow('Coefficient regularisation',self.smooth)
        foot=W.QLabel('Windows overlap by 50%; coefficients interpolate linearly. All windows/lines are solved together. True coverage gaps remain NoData. Inspect small targets after fitting and at the chosen grid size.');foot.setWordWrap(True);layout.addWidget(foot)
        buttons=W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Ok|W.QDialogButtonBox.StandardButton.Cancel);buttons.accepted.connect(self.checked);buttons.rejected.connect(self.reject);layout.addWidget(buttons)
    def options(self):
        cap=min(200000,int(self.project.config.memory_budget_mb*1024**2*.5/(PAIR.itemsize*5)))
        anchor=self.anchor.currentData()
        return LevelOptions(coordinate=self.coordinate.currentData(),beam_cutoff=self.cutoff.value() if self.cutoff_enabled.isChecked() else None,
            weighted_grid=self.weighted.isChecked(),angle_power=self.power.value(),match_cell=float(self.cell.currentText()),max_roughness=self.rough.value(),
            max_correction=self.limit.value(),tolerance=self.tolerance.value(),anchor_ids=() if anchor is None else (anchor,),
            window_size=self.window.value() if self.advanced.isChecked() else None,smoothness=self.smooth.value(),max_observations=cap)
    def checked(self):
        try:self.options().validate(self.project)
        except Exception as exc:W.QMessageBox.warning(self,'Matching options',str(exc));return
        self.accept()


class LevelQC(W.QDialog):
    def __init__(self,solution,names=None,parent=None,section=None):
        super().__init__(parent);self.solution=solution;self.names=names or {};self.setWindowTitle('Swath matching • residual and coefficient QC');self.resize(1120,820)
        outer=W.QVBoxLayout(self);self.diagnostic_tabs=W.QTabWidget();outer.addWidget(self.diagnostic_tabs)
        residual_widget=W.QWidget();layout=W.QVBoxLayout(residual_widget);self.diagnostic_tabs.addTab(residual_widget,'Residuals & coefficients')
        self.section_qc=SectionQC();self.diagnostic_tabs.addTab(self.section_qc,'Vertical section • before / after')
        if section is not None:self.section_qc.set_section(section,self.names);self.diagnostic_tabs.setCurrentIndex(1)
        before=solution['holdout']['before'];after=solution['holdout']['after']
        summary=W.QLabel(f'SPATIAL HOLDOUT   RMS {before["rmse"]:.4f} → {after["rmse"]:.4f} m   |   MAE {before["mae"]:.4f} → {after["mae"]:.4f} m   |   safe to apply: {solution["safe_to_apply"]}');layout.addWidget(summary)
        row=W.QHBoxLayout();self.line=W.QComboBox()
        for sid in solution['corrections']:self.line.addItem(self.names.get(int(sid),f'Line {sid}'),sid)
        row.addWidget(self.line,2);row.addWidget(W.QLabel('Along-track location'));self.position=W.QSlider(QtCore.Qt.Orientation.Horizontal);self.position.setRange(0,1000);self.position.setValue(500);row.addWidget(self.position,2);self.along_label=W.QLabel();row.addWidget(self.along_label);layout.addLayout(row)
        self.plot=pg.PlotWidget();self.plot.addLegend();self.plot.showGrid(x=True,y=True,alpha=.2);self.plot.setLabel('left','Required / fitted vertical correction',units='m');layout.addWidget(self.plot,2)
        self.residuals=pg.PlotWidget();self.residuals.addLegend();self.residuals.showGrid(x=True,y=True,alpha=.2);self.residuals.setLabel('left','Inter-line residual',units='m');layout.addWidget(self.residuals,2)
        note=W.QLabel('Fit dots = correction required after accounting for the neighbour’s fitted correction. Lower plot = original and corrected signed inter-line differences. Holdout points are independent XY patches; drag/zoom plots to inspect targets and outliers.');note.setWordWrap(True);layout.addWidget(note)
        self.table=W.QTableWidget(0,7);self.table.setHorizontalHeaderLabels(['Line','Along knot','a (m/unit²)','b (m/unit)','c (m)','Fixed','Coordinate']);self.table.horizontalHeader().setSectionResizeMode(W.QHeaderView.ResizeMode.Stretch);layout.addWidget(self.table,1)
        for sid,p in solution['corrections'].items():
            for knot,coef in zip(p['knots'],p['coefficients']):
                row=self.table.rowCount();self.table.insertRow(row)
                for col,text in enumerate((self.names.get(int(sid),sid),f'{knot:.6g}',*(f'{v:.8g}' for v in coef),str(p['fixed']),p['units'])):self.table.setItem(row,col,W.QTableWidgetItem(text))
        self.line.currentIndexChanged.connect(self.draw);self.position.valueChanged.connect(self.draw);self.draw()
    def draw(self,*_):
        sid=self.line.currentData()
        if sid is None:return
        p=self.solution['corrections'][sid];data=np.asarray(self.solution.get('diagnostics',{}).get(sid,[]));self.plot.clear();self.residuals.clear()
        low,high=p['knots'][0],p['knots'][-1];t=low+(high-low)*self.position.value()/1000;self.position.setEnabled(high>low);self.along_label.setText(f'{t:.5g} ({p["along_kind"]})' if high>low else 'Whole line')
        if data.size:
            keep=np.ones(len(data),dtype=bool)
            if high>low:keep=abs(data[:,1]-t)<=self.solution['options']['window_size']/2
            for held,label,color in ((False,'Training','#8294a8'),(True,'Spatial holdout','#43d4cb')):
                a=data[keep&(data[:,5].astype(bool)==held)]
                if len(a):self.plot.plot(a[:,0],a[:,4],pen=None,symbol='o',symbolSize=4,symbolBrush=color,symbolPen=None,name=label)
            a=data[keep]
            if len(a):
                self.residuals.plot(a[:,0],a[:,2],pen=None,symbol='o',symbolSize=3,symbolBrush='#c98e73',symbolPen=None,name='Before Δz')
                self.residuals.plot(a[:,0],a[:,3],pen=None,symbol='o',symbolSize=3,symbolBrush='#45ccab',symbolPen=None,name='After Δz')
        u=np.linspace(*p['domain'],250);self.plot.plot(u,evaluate(p,u,np.full(len(u),t)),pen=pg.mkPen('#f2c36c',width=2),name='Degree-two correction')
        for plot in (self.plot,self.residuals):plot.setLabel('bottom','Beam angle' if p['coordinate']=='angle' else 'Signed across-track distance',units='deg' if p['coordinate']=='angle' else 'm');plot.addLine(y=0,pen=pg.mkPen('#718092',style=QtCore.Qt.PenStyle.DashLine))
    def closeEvent(self,event):
        from .qt_cleanup import close_plots
        close_plots(self);self.section_qc.close();event.accept()
