"""Options for a reproducible processing PDF; no PDF dependency at GUI startup."""
import numpy as np
import weakref
from PySide6 import QtWidgets as W
from .pdf_report import ReportOptions
from .display import MAP_STYLES


class ReportDialog(W.QDialog):
    def __init__(self,window):
        super().__init__(window);self._owner=weakref.ref(window);self.setWindowTitle('PDF processing report and contact catalogue');self.resize(760,760)
        layout=W.QVBoxLayout(self);note=W.QLabel('The PDF embeds survey images, before/after examples, recorded processing history and a contact catalogue. It also writes a complete .processing.json snapshot. Original observations and contact records are not changed.');note.setWordWrap(True);layout.addWidget(note)
        scroll=W.QScrollArea();scroll.setWidgetResizable(True);content=W.QWidget();form=W.QFormLayout(content);scroll.setWidget(content);layout.addWidget(scroll,1)
        self.title=W.QLineEdit('Processing and contact report');form.addRow('Report title',self.title)
        self.author=W.QLineEdit();form.addRow('Prepared by',self.author)
        self.notes=W.QPlainTextEdit();self.notes.setMaximumHeight(85);form.addRow('Report notes',self.notes)
        self.state=W.QComboBox();self.state.addItem('Accepted project state (default)','accepted')
        if window.candidate:self.state.addItem('Unaccepted preview - clearly labelled','preview')
        self.state.addItem('Original observations','raw');form.addRow('Correction state for figures',self.state)
        bounds=window.project.bounds();area=window.inspection_bbox
        smaller=area is not None and bounds is not None and not np.allclose(area,bounds,rtol=0,atol=1e-6)
        self.area=W.QCheckBox('Include current inspection area');self.area.setChecked(smaller);self.area.setEnabled(area is not None and bool(window.selected_ids()));form.addRow('',self.area)
        self.style=W.QComboBox();self.style.addItems(MAP_STYLES);self.style.setCurrentText(window.layer.currentText());form.addRow('Example visualisation style',self.style)
        self.saved=W.QCheckBox('Include all saved report examples');self.saved.setChecked(True);form.addRow('',self.saved)
        self.section=W.QCheckBox('Include the current A-B section, recomputed in the report state');self.section.setEnabled(window.section_geometry is not None and bool(window.selected_ids()));self.section.setChecked(self.section.isEnabled());form.addRow('',self.section)
        self.contacts=W.QCheckBox('Include every picked contact');self.contacts.setChecked(True);form.addRow('',self.contacts)
        self.screenshots=W.QCheckBox('Also include original pick screenshots when available');self.screenshots.setChecked(True);form.addRow('',self.screenshots)
        self.pixel=W.QDoubleSpinBox();self.pixel.setRange(.01,20);self.pixel.setDecimals(3);self.pixel.setValue(.25);self.pixel.setSuffix(' m');form.addRow('Detail/contact illustration pixels',self.pixel)
        self.close_width=W.QDoubleSpinBox();self.close_width.setRange(1,500);self.close_width.setValue(12);self.close_width.setSuffix(' m');form.addRow('Contact close-up width',self.close_width)
        self.context_width=W.QDoubleSpinBox();self.context_width.setRange(2,5000);self.context_width.setValue(48);self.context_width.setSuffix(' m');form.addRow('Contact surroundings width',self.context_width)
        self.depth=W.QCheckBox('Calculate water depth from a stated water-surface elevation');form.addRow('',self.depth)
        self.water=W.QDoubleSpinBox();self.water.setRange(-20000,20000);self.water.setDecimals(3);self.water.setSuffix(' m');self.water.setEnabled(False);form.addRow('Water surface in the PROJECT vertical reference',self.water)
        self.water_note=W.QLineEdit();self.water_note.setPlaceholderText('Reference, water-level measurement/date; confirms the same vertical reference');self.water_note.setEnabled(False);form.addRow('Water-level reference / measurement note',self.water_note)
        self.depth.toggled.connect(self.water.setEnabled);self.depth.toggled.connect(self.water_note.setEnabled)
        note=W.QLabel('Without a stated water surface, contacts retain their elevation and vertical reference; depth below water is marked unknown. Illustration pixels may be enlarged to keep figures bounded; the actual pixel size is printed. No gap interpolation is used.');note.setWordWrap(True);layout.addWidget(note)
        buttons=W.QDialogButtonBox(W.QDialogButtonBox.StandardButton.Ok|W.QDialogButtonBox.StandardButton.Cancel);buttons.accepted.connect(self.checked);buttons.rejected.connect(self.reject);layout.addWidget(buttons)
    def options(self):
        w=self._owner()
        if w is None:raise RuntimeError('The project window has closed.')
        geometry=w.section_geometry if self.section.isChecked() else None
        return ReportOptions(title=self.title.text().strip() or 'Processing and contact report',author=self.author.text().strip(),notes=self.notes.toPlainText(),state=self.state.currentData(),
            include_contacts=self.contacts.isChecked(),include_saved_contact_images=self.screenshots.isChecked(),include_saved_examples=self.saved.isChecked(),
            area_bbox=tuple(w.inspection_bbox) if self.area.isChecked() else None,area_ids=tuple(w.selected_ids()) if self.area.isChecked() or geometry else None,
            section_start=geometry[0] if geometry else None,section_end=geometry[1] if geometry else None,section_width=w.section_width.value(),
            detail_resolution=self.pixel.value(),example_style=self.style.currentText(),contact_half_width=self.close_width.value()/2,context_half_width=self.context_width.value()/2,
            background_metres=w.background_metres,illumination=w.illumination,example_levels=w.manual_levels.get(self.style.currentText()),
            water_surface_elevation=self.water.value() if self.depth.isChecked() else None,water_level_note=self.water_note.text().strip())
    def checked(self):
        try:self.options().validate()
        except Exception as exc:W.QMessageBox.warning(self,'Report options',str(exc));return
        self.accept()
