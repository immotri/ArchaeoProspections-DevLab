import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
os.environ.setdefault('LACUS_SOFTWARE_RENDERER','1')
import numpy as np
from PySide6 import QtCore,QtWidgets
from shiboken6 import isValid
from lacus.gui import MainWindow,STYLE,ImportDialog
from lacus.cloud import SoftwareCloud
from lacus.views import raster_view,query_points
from lacus.analysis import derived_layers


def test_desktop_surface_and_real_observation_cloud(demo,tmp_path):
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([]);app.setStyleSheet(STYLE)
    window=MainWindow();window.project=demo;window.frame=derived_layers(raster_view(demo));window.rawframe=window.frame
    window.refresh_metrics();window.refresh_contacts();window.display_frame();window.cloud.set_points(query_points(demo,budget=10000));window.show();app.processEvents()
    assert window.cloud.points.shape[1]==10
    assert window.metrics['SURVEY LINES'].text()=='6'
    assert not window.grab().isNull()
    assert window.cloud.screen is not None or isinstance(window.cloud,SoftwareCloud)
    window.grab().save(str(tmp_path/'gui.png'));window.close();app.processEvents()
    # Release the native parent while QApplication is alive; Python callback
    # cycles must not postpone graph/widget destruction until process shutdown.
    QtCore.QCoreApplication.sendPostedEvents(None,QtCore.QEvent.Type.DeferredDelete)
    assert not isValid(window)


def test_background_render_completes_and_provides_before_after(demo):
    import time
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    window=MainWindow();window.set_project(demo);window.show()
    end=time.monotonic()+10
    while window.frame is None and time.monotonic()<end:
        app.processEvents();time.sleep(.005)
    assert window.frame is not None
    assert window.rawframe is not None and window.worker is None
    assert len(window.cloud.points)==0  # map-only navigation does no 3D I/O
    assert np.isfinite(window.frame.layers['Bathymetry']).any()
    window.tabs.setCurrentIndex(1);end=time.monotonic()+10
    while not len(window.cloud.points) and time.monotonic()<end:app.processEvents();time.sleep(.005)
    assert 0<len(window.cloud.points)<=50000
    window.close();app.processEvents()


def test_headerless_fau_dialog_exposes_explicit_byte_order(demo,tmp_path):
    from lacus.demo import write_fau
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    path=tmp_path/'headerless.fau';write_fau(path,np.array([400000.]),np.array([5300000.]),np.array([-20.]))
    path.write_bytes(path.read_bytes()[768:]);dialog=ImportDialog(demo,path)
    dialog.endian.setCurrentText('little');dialog.crs.setText('EPSG:32633');dialog.zmode.setCurrentText('down');dialog.show_preview()
    assert dialog.approved
    dialog.close()
