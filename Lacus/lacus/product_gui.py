"""One self-explanatory form for a single-band map or bathymetry export."""
from PySide6 import QtWidgets as W
from .display import MAP_STYLES,STYLE_HELP
from .mapcache import raster_estimate
from .targets import areas


class ProductDialog(W.QDialog):
    def __init__(self,window):
        super().__init__(window);self.setWindowTitle('Export bathymetry or a styled map');self.resize(650,570);form=W.QFormLayout(self)
        self.style=W.QComboBox();self.style.addItems(MAP_STYLES);self.style.setCurrentText(window.layer.currentText());form.addRow('Map / data product',self.style)
        self.help=W.QLabel();self.help.setWordWrap(True);form.addRow(self.help)
        self.mode=W.QComboBox();self.mode.addItems(['Numeric values — one Float32 band','Map appearance — one indexed-colour band']);form.addRow('GeoTIFF contents',self.mode)
        self.extent=W.QComboBox();self.extent.addItem('Whole checked survey',window.project.bounds(window.selected_ids()));self.extent.addItem('Current inspection area',window.inspection_bbox)
        for a in areas(window.project):self.extent.addItem('Saved area: '+a['name'],(a['xmin'],a['ymin'],a['xmax'],a['ymax']))
        form.addRow('Export extent',self.extent)
        self.pixel=W.QDoubleSpinBox();self.pixel.setDecimals(3);self.pixel.setRange(.01,128);self.pixel.setValue(window.grid_resolution.value() or .25);self.pixel.setSuffix(' m');form.addRow('Output pixel size',self.pixel)
        self.state=W.QComboBox();self.state.addItem('Accepted project correction','accepted');self.state.addItem('Original observations','raw')
        if window.candidate:self.state.addItem('UNACCEPTED PREVIEW — explicitly labelled','preview')
        form.addRow('Correction state',self.state)
        self.fill=W.QComboBox();self.fill.addItems(['Leave gaps empty','Linear — only within stated distance','Nearest — only within stated distance']);form.addRow('Missing pixels',self.fill)
        self.distance=W.QDoubleSpinBox();self.distance.setRange(.01,1000);self.distance.setValue(2);self.distance.setSuffix(' m');self.distance.setEnabled(False);self.fill.currentIndexChanged.connect(lambda i:self.distance.setEnabled(i>0));form.addRow('Maximum fill distance',self.distance)
        self.overviews=W.QCheckBox('Build overview levels for fast navigation in GIS');self.overviews.setChecked(True);form.addRow(self.overviews)
        self.estimate=W.QLabel();self.estimate.setWordWrap(True);form.addRow(self.estimate)
        note=W.QLabel('The main GeoTIFF always has one band. A separate coverage TIFF identifies measured pixels (1) and interpolated pixels (2); 0 means no output. Original point data are unchanged. Pixel size is independent of the overview currently on screen.');note.setWordWrap(True);form.addRow(note)
        buttons=W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Ok|W.QDialogButtonBox.StandardButton.Cancel);buttons.accepted.connect(self.checked);buttons.rejected.connect(self.reject);form.addRow(buttons)
        for signal in (self.pixel.valueChanged,self.extent.currentIndexChanged,self.mode.currentIndexChanged,self.style.currentIndexChanged):signal.connect(self.update_estimate)
        self.update_estimate()
    def update_estimate(self,*_):
        self.help.setText(STYLE_HELP.get(self.style.currentText(),''))
        try:
            e=raster_estimate(self.extent.currentData(),self.pixel.value(),bytes_per_sample=4 if self.mode.currentIndex()==0 else 1)
            self.estimate.setText(f'{e["width"]:,} × {e["height"]:,} pixels · {e["pixels"]/1e6:.2f} megapixels · main-band data {e["uncompressed_bytes"]/1024**3:.2f} GiB before compression; coverage, overviews and temporary output use additional space. Export runs in bounded blocks.')
        except Exception as exc:self.estimate.setText(str(exc))
    def checked(self):
        if self.extent.currentData() is None:W.QMessageBox.warning(self,'Export extent','Load an area or check survey swaths first.');return
        self.accept()
