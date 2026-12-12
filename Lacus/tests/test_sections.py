import time
import threading
import json
import numpy as np
import pytest
from PySide6 import QtCore,QtWidgets as W
from lacus.views import profile_comparison,ResolutionLimit
from lacus.adjustment import solve_adjustment,AdjustOptions
from lacus.project import Project,Config,Cancelled
from lacus.demo import write_fau
from lacus.readers import ImportOptions,fau_dtype
from lacus.ingest import import_file
from lacus.gui import MainWindow
from lacus.section_gui import SectionQC


def test_paired_full_resolution_has_same_original_records_and_correct_bias(demo):
    solution=solve_adjustment(demo,AdjustOptions(holdout_block=8))
    section=profile_comparison(demo,(400100,5300002),(400100,5300110),width=1,solution=solution)
    p=section.observations;assert len(p)>100 and len(np.unique(p['sid']))==6
    assert np.all(np.diff(p['distance'])>=0) and p['retained'].all()
    assert section.length==108 and section.width==1
    assert p.dtype['index']==np.dtype('uint64')
    for sid in np.unique(p['sid']):
        keep=p['sid']==sid;np.testing.assert_allclose(p['after'][keep]-p['before'][keep],solution['corrections'][str(sid)]['bias'],atol=1e-12)
    reversed_section=profile_comparison(demo,section.end,section.start,width=1,solution=solution)
    def by_record(a):return a[np.lexsort((a['index'],a['sid']))]
    q=by_record(reversed_section.observations);original=by_record(p)
    np.testing.assert_array_equal(q[['sid','index']],original[['sid','index']]);np.testing.assert_allclose(q['distance']+original['distance'],108,atol=1e-8)
    assert len(profile_comparison(demo,section.start,section.end,width=.2).observations)<len(p)


def test_section_exceeds_old_100000_sample_without_decimation(demo):
    frame=profile_comparison(demo,(400000,5300058),(400200,5300058),width=130)
    assert len(frame.observations)==sum(s['n'] for s in demo.swaths())>100000
    np.testing.assert_array_equal(frame.observations['before'],frame.observations['after'])
    assert frame.solution_id=='raw' and frame.model is None


def test_section_cutoff_preserves_before_and_hides_only_excluded_after(tmp_path):
    project=Project.create(tmp_path/'p',Config(qc_cell=1));x=400000+np.arange(11.)
    path=tmp_path/'line.fau';write_fau(path,x,np.full(11,5300000.),np.full(11,-20.))
    angles=np.linspace(-80,80,11)
    with path.open('r+b') as stream:
        stream.seek(768);records=np.fromfile(stream,dtype=fau_dtype());records['angle']=np.rint(angles*100).astype('i2');stream.seek(768);records.tofile(stream)
    sid=import_file(project,path,ImportOptions(identity_confirmed=True))[0]
    descriptors={str(sid):dict(kind='native_fau')}
    solution=dict(model='quadratic',created='TEST',attributes=descriptors,gridding=dict(beam_cutoff=65,attributes=descriptors),
        corrections={str(sid):dict(coordinate='angle',knots=[0.],coefficients=[[0.,0.,.25]])})
    frame=profile_comparison(project,(400000,5300000),(400010,5300000),solution=solution)
    assert len(frame.observations)==11
    np.testing.assert_array_equal(frame.observations['retained'],abs(angles)<=65)
    np.testing.assert_array_equal(frame.observations['before'],np.full(11,-20.))
    assert np.isnan(frame.observations['after'][[0,-1]]).all()
    np.testing.assert_array_equal(frame.observations['after'][1:-1],np.full(9,-19.75))
    qc=SectionQC();qc.set_section(frame);assert '11 before / 9 after' in qc.status.text()
    assert sum(len(item.data) for item in qc.scatter_items['before'])==11
    assert sum(len(item.data) for item in qc.scatter_items['after'])==9
    item=qc.scatter_items['before'][0];tip=item.opts['tip'](x=0,y=-20,data=0);assert 'Source record 0' in tip
    qc.close()


def test_section_validation_empty_selection_cancellation_and_memory_limit(demo):
    start=(400100,5300002);end=(400100,5300110)
    with pytest.raises(ResolutionLimit,match='No soundings were silently sampled'):profile_comparison(demo,start,end,max_points=1)
    with pytest.raises(ValueError,match='different'):profile_comparison(demo,start,start)
    with pytest.raises(ValueError,match='finite'):profile_comparison(demo,start,(np.nan,2))
    with pytest.raises(ValueError,match='positive'):profile_comparison(demo,start,end,width=0)
    assert not len(profile_comparison(demo,start,end,ids=[]).observations)
    cancel=threading.Event();cancel.set()
    with pytest.raises(Cancelled):profile_comparison(demo,start,end,cancel=cancel)


def wait(app,predicate,errors=None):
    end=time.monotonic()+12
    while not predicate() and not errors and time.monotonic()<end:app.processEvents();time.sleep(.005)
    assert not errors and predicate(),errors


class Click:
    def __init__(self,plot,xy):self.pos=plot.plotItem.vb.mapViewToScene(QtCore.QPointF(*xy))
    def button(self):return QtCore.Qt.MouseButton.LeftButton
    def scenePos(self):return self.pos


def test_drawn_section_visible_on_every_map_and_refreshes_with_corrections(demo,monkeypatch):
    app=W.QApplication.instance();w=MainWindow();errors=[];monkeypatch.setattr(w,'error',errors.append)
    w.set_project(demo);w.show();wait(app,lambda:w.frame is not None and w.worker is None,errors);w.timer.stop()
    w.candidate=solve_adjustment(demo,AdjustOptions(holdout_block=8));w.mode.setCurrentText('Profile: two clicks')
    start=(400100.,5300002.);end=(400100.,5300110.)
    w.map_click(Click(w.map,start),w.map)
    assert w.profile_start is not None
    for line,ends,a,b in w.section_marks:assert len(ends.data)==1 and a.isVisible() and not b.isVisible()
    w.tabs.setCurrentIndex(2);app.processEvents();w.map_click(Click(w.after,end),w.after)
    wait(app,lambda:w.section_results is not None and w.worker is None and not w.section_pending,errors)
    for line,ends,a,b in w.section_marks:
        x,y=line.getData();np.testing.assert_allclose(np.column_stack([x,y]),[start,end],atol=1e-6);assert len(ends.data)==2
    frame=w.section_results;assert frame.model=='bias' and w.bottom.currentWidget() is w.section_widget
    w.layer.setCurrentText('Slope');app.processEvents()
    for line,_,_,_ in w.section_marks:assert len(line.getData()[0])==2
    w.corrected.setChecked(False)
    wait(app,lambda:w.section_results is not None and w.section_results.model is None and w.worker is None and not w.section_pending,errors)
    np.testing.assert_array_equal(w.section_results.observations['before'],w.section_results.observations['after'])
    w.section_width.setValue(.5);wait(app,lambda:w.section_results is not None and w.section_results.width==.5 and w.worker is None,errors)
    selected=[];monkeypatch.setattr(w,'pick_at',lambda *args,**kwargs:selected.append((args,kwargs)))
    p=w.section_results.observations[0];w.pick_section_observation(p)
    assert selected[0][1]['source_ids']==[int(p['sid'])] and selected[0][1]['point_index']==int(p['index'])
    w.clear_section();assert w.section_results is None
    for line,_,a,b in w.section_marks:assert len(line.getData()[0])==0 and not a.isVisible() and not b.isVisible()
    w.close();app.processEvents()


def test_quad_qc_dialog_contains_the_same_vertical_section(tmp_path):
    from lacus.leveling_demo import create_leveling_demo
    from lacus.leveling import solve_leveling,LevelOptions
    from lacus.leveling_gui import LevelQC
    project=create_leveling_demo(tmp_path/'q');solution=solve_leveling(project,LevelOptions(holdout_block=8,max_observations=100000))
    frame=profile_comparison(project,(400001,5300024),(400039,5300024),solution=solution)
    dialog=LevelQC(solution,section=frame);dialog.show();W.QApplication.processEvents()
    assert dialog.diagnostic_tabs.count()==2 and dialog.section_qc.frame is frame
    assert len(dialog.section_qc.scatter_items['after'])==3
    dialog.diagnostic_tabs.setCurrentIndex(1);W.QApplication.processEvents()
    before=dialog.section_qc.before.viewRange();after=dialog.section_qc.after.viewRange()
    np.testing.assert_allclose(before[1],after[1],atol=1e-8)
    dialog.close()
