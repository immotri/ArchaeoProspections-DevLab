import hashlib
import json
import threading
import time
from pathlib import Path
from dataclasses import replace
import numpy as np
import pytest
import laspy
import rasterio
from pyproj import CRS
from PySide6 import QtCore,QtWidgets as W
from lacus.project import Project,Config,Cancelled
from lacus.demo import write_fau
from lacus.ingest import import_file
from lacus.readers import ImportOptions
from lacus.views import raw_raster_view,ResolutionLimit
from lacus.mapcache import MapCache,cached_raster_view,state_key,prepare_maps
from lacus.preflight import inspect_batch,apply_source_crs,batch_diagnostics,validated_inputs
from lacus.targets import TargetOptions,search_targets,candidate_rows,review_candidate,save_area,areas
from lacus.visual_export import export_visualisation


@pytest.fixture(scope='module')
def small_survey(tmp_path_factory):
    root=tmp_path_factory.mktemp('map_survey');project=Project.create(root/'project',Config(tile_size=32,qc_cell=1,chunk_points=10000))
    x,y=np.meshgrid(400048+np.arange(128)*.25,5300016+np.arange(96)*.25)
    bottom=-20+.003*(x-400048)+.004*(y-5300016);bottom+=np.where((x-400064)**2+(y-5300032)**2<.6**2,.7,0)
    for i,bias in enumerate((0.,.15,-.2)):
        source=root/f'line{i}.fau';write_fau(source,x.ravel(),y.ravel(),(bottom+bias).ravel());import_file(project,source,ImportOptions(identity_confirmed=True))
    return project


def offset_model(project,amount=.4):
    return dict(model='bias',created='synthetic-cache-test',corrections={str(s['id']):dict(bias=amount,sx=0.,sy=0.,x0=0.,y0=0.) for s in project.swaths()})


def test_cached_maps_equal_direct_original_data_and_reopen_without_raw_reads(small_survey,monkeypatch):
    import lacus.mapcache as module
    project=small_survey;bbox=(400056,5300024,400072,5300040);solution=offset_model(project)
    direct=raw_raster_view(project,bbox,solution=solution,resolution=.25)
    cached=cached_raster_view(project,bbox,solution=solution,resolution=.25)
    for name in ('Bathymetry','Sounding density','Swath count','Overlap spread','Shoalest return','Within-cell relief','Height correction'):
        np.testing.assert_allclose(cached.layers[name],direct.layers[name],atol=3e-6,equal_nan=True)
    monkeypatch.setattr(module,'raw_raster_view',lambda *a,**k:(_ for _ in ()).throw(AssertionError('Warm map must not scan raw observations')))
    again=cached_raster_view(Project(project.root),bbox,solution=solution,resolution=.25)
    assert again.cache_info['misses']==0 and again.cache_info['hits']>0
    np.testing.assert_array_equal(cached.layers['Bathymetry'],again.layers['Bathymetry'])


def test_cache_identity_and_small_object_geometry_are_preserved(small_survey):
    p=small_survey;before=cached_raster_view(p,(400060,5300028,400068,5300036),resolution=.25)
    solution=offset_model(p);after=cached_raster_view(p,(400060,5300028,400068,5300036),solution=solution,resolution=.25)
    assert state_key(p)!=state_key(p,solution=solution)
    assert state_key(p,[p.swaths()[0]['id']])!=state_key(p)
    changed=offset_model(p,.5);assert state_key(p,solution=changed)!=state_key(p,solution=solution)
    np.testing.assert_allclose(after.layers['Bathymetry']-before.layers['Bathymetry'],.4,atol=3e-6)
    assert np.nanmax(after.layers['Local relief'])>.6
    assert np.nanmax(after.layers['Shoalest return'])-np.nanmedian(after.layers['Shoalest return'])>.6


def test_tile_boundary_relief_and_coverage_are_consistent(small_survey):
    p=small_survey;full=cached_raster_view(p,(400056,5300024,400072,5300040),resolution=.25)
    left=cached_raster_view(p,(400056,5300024,400064,5300040),resolution=.25)
    right=cached_raster_view(p,(400064,5300024,400072,5300040),resolution=.25)
    for name in ('Bathymetry','Local relief','Multidirectional shade','Swath count'):
        np.testing.assert_allclose(np.concatenate([left.layers[name],right.layers[name]],axis=1),full.layers[name],atol=3e-6,equal_nan=True)


def test_corrupt_tile_rebuild_cancel_and_explicit_map_memory_limit(small_survey):
    p=small_survey;cache=MapCache(p);cache.tile(1,1562,20703)
    path=cache.path(1,1562,20703);path.write_bytes(b'broken cache')
    cache.tile(1,1562,20703);assert path.stat().st_size>20
    cancel=threading.Event();cancel.set()
    with pytest.raises(Cancelled):cache.frame(p.bounds(),.25,cancel=cancel)
    assert not list((p.root/'cache').rglob('*.partial'))
    with pytest.raises(ResolutionLimit,match='No source observations were sampled'):
        cache.frame((400000,5300000,404000,5303500),.025)


def test_full_data_target_search_at_tile_intersection_and_review_history(small_survey):
    p=small_survey;options=TargetOptions(resolution=.25,min_relief=.3,min_separation=1,max_candidates=100)
    result=search_targets(p,options,bbox=(400056,5300024,400072,5300040))
    info,rows=candidate_rows(p,result['id']);near=[r for r in rows if np.hypot(r['x']-400064,r['y']-5300032)<1.5]
    assert len(near)==1 and near[0]['relief']>.6
    assert info['options']['resolution']==.25 and all(r['density']>0 for r in rows)
    review_candidate(p,near[0]['id'],'reviewed')
    second=search_targets(p,options,bbox=(400056,5300024,400072,5300040))
    _,old=candidate_rows(p,result['id']);_,new=candidate_rows(p,second['id'])
    assert next(r for r in old if r['id']==near[0]['id'])['status']=='reviewed'
    assert not set(r['id'] for r in old)&set(r['id'] for r in new)
    assert {(r['x'],r['y'],r['relief']) for r in old}=={(r['x'],r['y'],r['relief']) for r in new}
    cancel=threading.Event();cancel.set()
    with pytest.raises(Cancelled):search_targets(p,options,cancel=cancel)
    assert candidate_rows(p)[0]['id']==second['id']


def test_header_only_crs_review_repairs_wrong_labels_without_modifying_sources(tmp_path,monkeypatch):
    paths=[];before=[]
    for i,epsg in enumerate((32633,32633,32632)):
        header=laspy.LasHeader(point_format=1,version='1.2');header.scales=np.array([.001]*3);header.offsets=np.array([400000,5300000,0]);header.add_crs(CRS(epsg))
        data=laspy.LasData(header);data.x=np.array([400000+i*10,400005+i*10]);data.y=np.array([5300000,5300005]);data.z=np.array([-20.,-20.]);path=tmp_path/f'line{i}.las';data.write(path);paths.append(path);before.append(hashlib.sha256(path.read_bytes()).hexdigest())
    monkeypatch.setattr(laspy.LasReader,'chunk_iterator',lambda *a,**k:(_ for _ in ()).throw(AssertionError('Preflight must read LAS headers, not point clouds')))
    entries=inspect_batch(paths,'EPSG:32633');checks=batch_diagnostics(entries,'EPSG:32633')
    assert any('Isolated' in s for s in checks[2]['warnings'])
    with pytest.raises(ValueError,match='evidence'):apply_source_crs(entries,[2],'EPSG:32633',override=True)
    apply_source_crs(entries,[2],'EPSG:32633',override=True,evidence='SYNTHETIC test: original survey CRS 32633; header intentionally wrong')
    checks=batch_diagnostics(entries,'EPSG:32633');assert checks[2]['preview']['bounds'][0]==pytest.approx(400020)
    with pytest.raises(ValueError,match='grouping'):validated_inputs(entries,'EPSG:32633')
    inputs=validated_inputs(entries,'EPSG:32633',True);assert inputs[2][1].override_embedded_crs
    assert before==[hashlib.sha256(p.read_bytes()).hexdigest() for p in paths]


def test_missing_crs_and_malformed_fau_remain_blocked(tmp_path):
    header=laspy.LasHeader(point_format=1,version='1.2');data=laspy.LasData(header);data.x=np.array([400000.]);data.y=np.array([5300000.]);data.z=np.array([-20.]);path=tmp_path/'missing.las';data.write(path)
    bad=tmp_path/'bad.fau';bad.write_bytes(b'fau__uaf'+b'broken')
    entries=inspect_batch([path,bad],'EPSG:32633');checks=batch_diagnostics(entries,'EPSG:32633');assert all(c['error'] for c in checks)
    apply_source_crs(entries,[0],'EPSG:32633');assert batch_diagnostics(entries,'EPSG:32633')[0]['error'] is None
    with pytest.raises(ValueError):validated_inputs(entries,'EPSG:32633',True)


def test_coordinate_repair_can_be_undone_without_reimport(tmp_path):
    p=Project.create(tmp_path/'p',Config(tile_size=32,qc_cell=1));source=tmp_path/'line.fau';write_fau(source,np.array([400001.,400002.]),np.array([5300001.,5300002.]),np.array([-20.,-20.]))
    old=import_file(p,source,ImportOptions(identity_confirmed=True));bounds=p.bounds()
    new=import_file(p,source,ImportOptions(identity_confirmed=True,swap_xy=True),replacement_ids=old)
    assert p.bounds()!=bounds
    result=p.undo_coordinate_repair();assert result['restored']==old and [s['id'] for s in p.swaths()]==old and p.bounds()==bounds
    assert next(s for s in p.swaths(False) if s['id']==new[0])['status']=='superseded'
    with pytest.raises(ValueError,match='no coordinate repair'):p.undo_coordinate_repair()


def test_one_band_export_has_overviews_and_measured_interpolated_mask(small_survey,tmp_path):
    p=small_survey;path=tmp_path/'map.tif'
    export_visualisation(p,path,'Bathymetry',.125,interpolation='nearest',max_distance=.2,rendered=False,bbox=(400048,5300016,400080,5300040))
    with rasterio.open(path) as r,rasterio.open(tmp_path/'map_coverage.tif') as m:
        assert r.count==m.count==1 and r.overviews(1)
        assert {1,2}.issubset(set(np.unique(m.read(1))))
        assert r.crs.to_epsg()==32633 and r.res[0]==.125
    provenance=json.loads(path.with_suffix('.tif.provenance.json').read_text());assert provenance['overviews'] and provenance['coverage_mask'].endswith('map_coverage.tif')


def test_guided_map_workspace_product_options_and_saved_area(small_survey,monkeypatch,tmp_path):
    from lacus.gui import MainWindow
    from lacus.product_gui import ProductDialog
    from lacus.preflight_gui import PreflightDialog
    from lacus.preflight import inspect_batch
    import lacus.workspace_gui as module
    monkeypatch.setattr(module,'query_points',lambda *a,**k:(_ for _ in ()).throw(AssertionError('2D map must not load a point cloud')))
    app=W.QApplication.instance();w=MainWindow();errors=[];monkeypatch.setattr(w,'error',errors.append);w.set_project(small_survey);w.show();end=time.monotonic()+15
    while (w.frame is None or w.worker is not None) and not errors and time.monotonic()<end:app.processEvents();time.sleep(.005)
    assert not errors and w.frame is not None and len(w.loaded_points)==0
    assert len(w.workflow_buttons)==5 and 'all source' in w.detail_status.text()
    xr,yr=w.map.viewRange();w.layer.setCurrentText('Local relief');np.testing.assert_allclose(w.map.viewRange(),[xr,yr])
    key=save_area(small_survey,'Synthetic target area',(400060,5300028,400068,5300036));w.refresh_workspace();assert any(a['id']==key for a in areas(Project(small_survey.root)))
    dialog=ProductDialog(w);assert dialog.state.currentData()=='accepted' and 'megapixels' in dialog.estimate.text();assert dialog.extent.count()>=3;dialog.deleteLater()
    entries=inspect_batch([small_survey.swaths()[0]['source']],'EPSG:32633');review=PreflightDialog(entries,'EPSG:32633',w);assert review.table.rowCount()==1 and review.diagnostics[0]['preview'];review.deleteLater()
    w.timer.stop();w.close();app.processEvents()


def test_cache_only_map_browsing_during_background_job(small_survey,monkeypatch):
    from lacus.gui import MainWindow
    import lacus.mapcache as module
    app=W.QApplication.instance();w=MainWindow();errors=[];monkeypatch.setattr(w,'error',errors.append);w.set_project(small_survey);w.show();end=time.monotonic()+10
    while (w.frame is None or w.worker is not None) and not errors and time.monotonic()<end:app.processEvents();time.sleep(.005)
    assert not errors and w.frame is not None
    gate=threading.Event();w.task('Synthetic background job',lambda p,c:gate.wait(5))
    monkeypatch.setattr(module,'raw_raster_view',lambda *a,**k:(_ for _ in ()).throw(AssertionError('Interactive cache renderer must not read raw data')))
    try:
        w.render(w.inspection_bbox);end=time.monotonic()+3
        while w.map_worker is not None and time.monotonic()<end:app.processEvents();time.sleep(.005)
        assert w.map_worker is None and w.worker is not None
        assert 'while processing' in w.detail_status.text()
    finally:
        gate.set();end=time.monotonic()+5
        while (w.worker is not None or any(t.isRunning() for t in w.workers) or w.timer.isActive()) and time.monotonic()<end:app.processEvents();time.sleep(.005)
        w.timer.stop();w.close();app.processEvents()


def test_contact_form_uses_measurement_fields_and_preserves_other_evidence():
    from lacus.gui import ContactDialog
    observation=dict(sid=1,point_index=3,x=400000.,y=5300000.,z=-20.)
    dialog=ContactDialog(observation,dict(dimensions=json.dumps(dict(length_m=2.1,nominal_fixture_relief_m=.7))))
    assert dialog.values()['dimensions']==dict(length_m=2.1,nominal_fixture_relief_m=.7)
    dialog.measure_fields['width_m'].setValue(.45);dialog.measure_fields['orientation_deg'].setValue(35)
    values=dialog.values()['dimensions'];assert values['width_m']==.45 and values['orientation_deg']==35
    assert 'height_m' not in values
    dialog.close();dialog.deleteLater();W.QApplication.processEvents()
