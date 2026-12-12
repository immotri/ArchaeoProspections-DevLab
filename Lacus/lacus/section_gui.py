"""Linked original/corrected vertical sections with stable observation picking."""
import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore,QtWidgets as W
from .display import PALETTE


class SectionQC(W.QWidget):
    observationPicked=QtCore.Signal(object)

    def __init__(self,parent=None):
        super().__init__(parent);self.frame=None;self.scatter_items={};layout=W.QVBoxLayout(self);layout.setContentsMargins(3,3,3,3)
        self.status=W.QLabel('Choose Profile: two clicks, then draw A–B on the bathymetry or before/after maps.');self.status.setWordWrap(True);layout.addWidget(self.status)
        split=W.QSplitter(QtCore.Qt.Orientation.Horizontal);layout.addWidget(split,1)
        self.before=pg.PlotWidget();self.after=pg.PlotWidget()
        for plot in (self.before,self.after):
            plot.addLegend(offset=(8,8),colCount=3);plot.showGrid(x=True,y=True,alpha=.2)
            plot.setLabel('bottom','Distance from A towards B',units='m');plot.setLabel('left','Elevation (Z up)',units='m')
            for axis in ('left','bottom'):plot.getAxis(axis).enableAutoSIPrefix(False)
            split.addWidget(plot)
        self.after.setXLink(self.before);self.after.setYLink(self.before);self.clear()

    def clear(self,message=None):
        self.frame=None;self.scatter_items={}
        for plot,title in ((self.before,'Before • original accepted observations'),(self.after,'After • displayed correction / filtering')):
            plot.clear();plot.getPlotItem().setTitle(title,color='#91b6c8',size='10pt')
        self.status.setText(message or 'Choose Profile: two clicks, then draw A–B on the bathymetry or before/after maps.')

    def set_section(self,frame,names=None):
        self.clear();self.frame=frame;names=names or {};data=frame.observations;sids=np.unique(data['sid']);after_count=int(data['retained'].sum())
        reference='Corrected / preview' if frame.model else 'Original (no correction displayed)'
        self.before.getPlotItem().setTitle(f'Before • original • {len(data):,} soundings',color='#91b6c8',size='10pt')
        self.after.getPlotItem().setTitle(f'After • {reference} • {after_count:,} soundings',color='#91b6c8',size='10pt')
        for plot,column,stage in ((self.before,'before','before'),(self.after,'after','after')):
            self.scatter_items[stage]=[]
            for sid in sids:
                indices=np.flatnonzero((data['sid']==sid)&np.isfinite(data[column]))
                if not len(indices):continue
                records=data[indices];name=names.get(int(sid),f'Line {sid}')
                item=pg.ScatterPlotItem(x=records['distance'],y=records[column],data=indices,size=4,
                    brush=tuple(map(int,PALETTE[int(sid)%len(PALETTE)])),pen=None,
                    hoverable=True,tip=lambda x,y,data,n=name,records=data:f'{n}\nDistance {x:.3f} m\nElevation {y:.4f} m\nSource record {int(records["index"][int(data)])}')
                plot.addItem(item)
                if len(sids)<=12:plot.plotItem.legend.addItem(item,name if len(name)<=24 else name[:21]+'…')
                item.sigClicked.connect(lambda scatter,points,event:self._picked(points));self.scatter_items[stage].append(item)
        self.before.setXRange(0,max(frame.length,.001),padding=.02)
        heights=np.r_[data['before'],data['after']];heights=heights[np.isfinite(heights)]
        if len(heights):
            lo,hi=float(heights.min()),float(heights.max());pad=max(.01,(hi-lo)*.08);self.before.setYRange(lo-pad,hi+pad,padding=0)
        self.status.setText(f'A → B: {frame.length:.2f} m · corridor {frame.width:g} m · {len(sids)} swaths · '
            f'{len(data):,} before / {after_count:,} after · full original soundings · linked horizontal and vertical scales · '
            f'{len(data)-after_count:,} excluded by the displayed beam cutoff')
        self.setToolTip('Vertical reference: use the project declaration. No gridding, smoothing or vertical exaggeration is applied to these sections.')

    def _picked(self,points):
        if points and self.frame is not None:
            index=int(points[0].data());self.observationPicked.emit(self.frame.observations[index])

    def closeEvent(self,event):
        # Use pyqtgraph's native cleanup before Qt destroys linked graph widgets.
        if self.after.plotItem is not None:
            self.after.setXLink(None);self.after.setYLink(None)
        for plot in (self.before,self.after):
            if plot.plotItem is not None:plot.close()
        event.accept()
