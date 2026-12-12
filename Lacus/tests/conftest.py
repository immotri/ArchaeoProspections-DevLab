from pathlib import Path
import sys
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
os.environ.setdefault('LACUS_SOFTWARE_RENDERER','1')
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import pytest
from lacus.demo import create_demo

@pytest.fixture(scope='session',autouse=True)
def qt_application():
    # A single QApplication lifetime also matches the real desktop executable.
    from PySide6 import QtCore,QtWidgets
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    yield app
    app.closeAllWindows();app.processEvents()
    QtCore.QCoreApplication.sendPostedEvents(None,QtCore.QEvent.Type.DeferredDelete)
    app.processEvents()

@pytest.fixture(scope='module')
def demo(tmp_path_factory):
    return create_demo(tmp_path_factory.mktemp('survey')/'project',spacing=.6)
