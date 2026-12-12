import json
import threading
from pathlib import Path
from dataclasses import replace
import numpy as np
import pytest
from PIL import Image
from pypdf import PdfReader
from lacus.leveling_demo import create_leveling_demo
from lacus.leveling import solve_leveling,LevelOptions
from lacus.contacts import nearest_observations,create_contact,list_contacts,export_contacts
from lacus.pdf_report import write_pdf_report,ReportOptions,contact_evidence
from lacus.report_assets import save_example,digest
from lacus.project import Cancelled


@pytest.fixture(scope='module')
def report_project(tmp_path_factory):
    project=create_leveling_demo(tmp_path_factory.mktemp('pdf')/'project')
    solution=solve_leveling(project,LevelOptions(holdout_block=8,max_observations=100000));project.activate(solution)
    for x,y,sid,label in ((400012.625,5300018.625,2,'Pile-like anomaly'),(400028.125,5300031.125,3,'Rectangular anomaly')):
        observation=nearest_observations(project,x,y,.01,[sid],solution)[0]
        create_contact(project,observation,interpretation=label,confidence='Possible',reviewer='Müller',notes='Synthetic test: observed anomaly & <unconfirmed interpretation>.',dimensions={'length_m':.7})
    return project,solution


def pdf_text(path):return '\n'.join(page.extract_text() or '' for page in PdfReader(path).pages)


def test_pdf_embeds_before_after_contacts_history_and_consistent_depth(report_project,tmp_path):
    project,solution=report_project;contacts=list_contacts(project);first=contacts[0];images=project.root/'contact_images';images.mkdir(exist_ok=True)
    Image.new('RGB',(320,180),(30,90,140)).save(images/(first['id']+'.png'))
    example=save_example(project,'Representative pile example',(400007,5300014,400018,5300024),solution=solution,style='Bathymetry')
    export_contacts(project,tmp_path/'contacts.csv')
    path=tmp_path/'Report_Müller.pdf';options=ReportOptions(author='Müller',water_surface_elevation=0.,water_level_note='Synthetic water surface; same project reference',section_start=(400001,5300018.5),section_end=(400039,5300018.5),section_width=.5)
    write_pdf_report(project,path,options=options);text=pdf_text(path);reader=PdfReader(path)
    assert len(reader.pages)>=7
    for term in ('Before:','After:','Contact catalogue','Pile-like anomaly','Rectangular anomaly','Müller','Complete recorded processing chronology','estimate_adjustment','export_output','Representative pile example','Original saved pick screenshot','Source lineage'):
        assert term.lower() in text.lower(),term
    assert sum(len(page.images) for page in reader.pages)>=8
    audit=json.loads(path.with_suffix('.processing.json').read_text());assert audit['output']['sha256']==digest(path)
    assert audit['selected_solution']['created']==solution['created']
    for item in audit['contact_evidence']:assert item['depth']==pytest.approx(-item['report_z']) and item['located']
    assert list_contacts(project)==contacts
    assert any(e['action']=='export_output' for e in audit['history'])
    assert len(audit['figures'])>=8 and all('sha256' in image for image in audit['figures'])
    assert json.loads(Path(example).read_text())['state']=='accepted'
    with pytest.raises(FileExistsError):write_pdf_report(project,path,options=options)


def test_unknown_depth_and_preview_are_explicit(report_project,tmp_path):
    project,solution=report_project;preview=dict(solution,created='UNACCEPTED-TEST-PREVIEW')
    path=tmp_path/'preview.pdf';write_pdf_report(project,path,preview,ReportOptions(state='preview',include_saved_examples=False,include_saved_contact_images=False))
    text=pdf_text(path);assert 'UNACCEPTED PREVIEW' in text and 'water surface not specified' in text
    audit=json.loads(path.with_suffix('.processing.json').read_text());assert all(c['depth'] is None for c in audit['contact_evidence'])
    assert audit['active_solution']['created']!=audit['selected_solution']['created']
    assert any(s['solution']['created']=='UNACCEPTED-TEST-PREVIEW' for s in audit['adjustment_stages'])
    assert project.active_solution()['created']==solution['created']


def test_report_cancel_and_invalid_water_reference_leave_no_partial_output(report_project,tmp_path):
    project,solution=report_project;path=tmp_path/'cancelled.pdf';cancel=threading.Event();cancel.set()
    with pytest.raises(Cancelled):write_pdf_report(project,path,cancel=cancel)
    assert not path.exists() and not list(tmp_path.glob('*.partial*')) and not list(tmp_path.glob('lacus_report_*'))
    with pytest.raises(ValueError,match='water elevation'):ReportOptions(water_surface_elevation=0).validate()
    with pytest.raises(ValueError,match='context'):ReportOptions(context_half_width=3).validate()
    with pytest.raises(ValueError,match='finite'):ReportOptions(detail_resolution=np.nan).validate()
    with pytest.raises(ValueError,match='preview'):write_pdf_report(project,tmp_path/'missing.pdf',options=ReportOptions(state='preview'))


def test_contact_evidence_flags_missing_sources_and_filtered_observations(report_project):
    project,solution=report_project;contact=dict(list_contacts(project)[0],sid=99999)
    evidence=contact_evidence(project,contact,solution,ReportOptions());assert not evidence['located'] and evidence['depth'] is None
    contact=list_contacts(project)[0];cut=dict(solution,gridding=dict(solution['gridding'],beam_cutoff=.001))
    evidence=contact_evidence(project,contact,cut,ReportOptions(water_surface_elevation=0,water_level_note='Synthetic'))
    assert evidence['located'] and not evidence['retained'] and evidence['report_z'] is None and evidence['depth'] is None


def test_saved_example_integrity_failure_is_reported(report_project,tmp_path):
    project,solution=report_project;path=save_example(project,'Checksum test',(400010,5300016,400015,5300021),solution=solution)
    info=json.loads(Path(path).read_text());image=project.root/info['before']['path'];original=image.read_bytes();image.write_bytes(original+b'changed')
    try:
        pdf=tmp_path/'integrity.pdf';write_pdf_report(project,pdf,options=ReportOptions(include_contacts=False));text=pdf_text(pdf)
        assert 'checksum changed' in text.lower()
    finally:image.write_bytes(original)


def test_report_gui_options_and_background_export(report_project,tmp_path,monkeypatch):
    from PySide6 import QtWidgets as W
    from lacus.gui import MainWindow
    from lacus.report_gui import ReportDialog
    project,solution=report_project;w=MainWindow();w.project=project;w.candidate=solution
    dialog=ReportDialog(w);assert dialog.options().state=='accepted';assert dialog.options().water_surface_elevation is None
    dialog.depth.setChecked(True);dialog.water.setValue(480);dialog.water_note.setText('Measured in project datum');assert dialog.options().water_surface_elevation==480
    output=tmp_path/'gui.pdf';monkeypatch.setattr(W.QFileDialog,'getSaveFileName',lambda *a,**k:(str(output),'PDF (*.pdf)'))
    monkeypatch.setattr(ReportDialog,'exec',lambda self:W.QDialog.DialogCode.Accepted);calls=[];monkeypatch.setattr(w,'task',lambda *a,**k:calls.append(a))
    w.export_report();assert calls and 'PDF' in calls[0][0]
    dialog.close();w.close();W.QApplication.processEvents()
