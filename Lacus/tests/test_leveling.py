import json
import struct
import threading
from pathlib import Path
import numpy as np
import pytest
import laspy
import rasterio
from pyproj import CRS
from lacus.project import Cancelled,POINT_DTYPE,correction
from lacus.leveling import solve_leveling,LevelOptions,evaluate
from lacus.leveling_demo import create_leveling_demo,bottom
from lacus.attributes import prepare_attributes,point_correction,beam_weights,processing_mask
from lacus.views import query_points_full,raw_raster_view,iter_region,raster_view
from lacus.exporters import export_las,export_geotiff
from lacus.visual_export import export_visualisation
from lacus.contacts import nearest_observations,create_contact,refresh_contact,list_contacts
from lacus.geometry_check import scan_geometry,coverage_polygons,export_footprints,write_shapefile
from lacus.readers import ImportOptions
from lacus.demo import write_fau


@pytest.fixture(scope='module')
def quad(tmp_path_factory):return create_leveling_demo(tmp_path_factory.mktemp('quad')/'p')


@pytest.fixture(scope='module')
def solution(quad):return solve_leveling(quad,LevelOptions(holdout_block=8,max_observations=100000))


def test_quadratic_recovers_offsets_and_bends_without_flattening_slope(quad,solution):
    assert solution['safe_to_apply'] and solution['meets_tolerance']
    assert solution['holdout']['after']['rmse']<.004
    assert solution['holdout']['after']['mae']<.004
    assert solution['holdout']['before']['rmse']>.1
    truth=json.loads((quad.root/'quadratic_truth.json').read_text())['swaths']
    for sid,t in truth.items():np.testing.assert_allclose(solution['corrections'][sid]['coefficients'][0],-np.array(t['error_coefficients']),atol=.0006)
    points=query_points_full(quad,ids=[3],solution=solution);expected=bottom(points[:,0]-400000,points[:,1]-5300000)
    np.testing.assert_allclose(points[:,2],expected,atol=.008)
    assert abs(np.median(points[points[:,0]>400035,2])-np.median(points[points[:,0]<400005,2]))>.4


def test_piles_wreck_edges_and_observation_identity_survive(quad,solution):
    raw=query_points_full(quad,ids=[3]);fixed=query_points_full(quad,ids=[3],solution=solution)
    np.testing.assert_array_equal(raw[:,:2],fixed[:,:2]);np.testing.assert_array_equal(raw[:,6],fixed[:,6])
    x=fixed[:,0]-400000;y=fixed[:,1]-5300000
    pile=(abs(x-12.5)<.35)&(abs(y-18.5)<.35);base=-15+.018*x-.009*y+.03*np.sin(x/6)*np.cos(y/9)
    assert np.median(fixed[pile,2]-base[pile])==pytest.approx(.7,abs=.004)
    wreck=(abs(x-28)<2)&(abs(y-31)<.7)
    assert np.median(fixed[wreck,2]-base[wreck])==pytest.approx(.4,abs=.004)
    assert np.quantile(abs(fixed[:,2]-bottom(x,y)),.99)<.005


def test_attribute_mapping_is_required_and_scan_angle_not_assumed(quad):
    with pytest.raises(ValueError,match='missing mapped'):solve_leveling(quad,LevelOptions(),mappings={})


def test_unidentifiable_coordinate_blocks_and_limits(quad,solution):
    with pytest.raises(ValueError,match='requires original sonar attributes'):correction(solution,1,np.array([1]),np.array([1]))
    bad=solve_leveling(quad,LevelOptions(max_correction=.01,holdout_block=8,max_observations=100000))
    assert not bad['safe_to_apply']
    with pytest.raises(ValueError,match='safeguards'):quad.activate(bad)
    from lacus.attributes import available_mappings
    mapping=available_mappings(quad)
    for item in mapping.values():item['across']='point_source_id'
    with pytest.raises(ValueError,match='not identifiable'):solve_leveling(quad,LevelOptions(coordinate='across',beam_cutoff=None,weighted_grid=False,max_observations=100000),mappings=mapping)


def test_windowed_global_coefficients_and_linear_transitions(tmp_path):
    project=create_leveling_demo(tmp_path/'varying',spacing=.3,varying=True,outliers=False)
    sol=solve_leveling(project,LevelOptions(window_size=192,holdout_block=8,max_observations=100000,smoothness=.01))
    assert sol['safe_to_apply'];assert sol['holdout']['after']['rmse']<.005
    assert len(sol['corrections']['2']['knots'])>=3
    p=sol['corrections']['2'];knots=np.asarray(p['knots'])
    for t in knots[1:-1]:assert np.ptp(evaluate(p,np.array([25.,25.]),np.array([t-1e-6,t+1e-6])))<1e-6
    xyz=query_points_full(project,ids=[2],solution=sol);np.testing.assert_allclose(xyz[:,2],bottom(xyz[:,0]-400000,xyz[:,1]-5300000),atol=.01)


def test_weighted_grid_formula_cutoff_and_no_spatial_spreading(quad,solution):
    sid,p=next(iter_region(quad,ids=[2]));subset=p[:3].copy();descriptor=solution['attributes']['2']
    w=beam_weights(quad,solution,2,subset)
    from lacus.attributes import values
    angles=values(quad,descriptor,subset)['angle'];np.testing.assert_allclose(w,np.cos(np.radians(angles))**4)
    frame=raw_raster_view(quad,ids=[2],solution=solution,resolution=.25)
    assert np.count_nonzero(np.isfinite(frame.layers['Bathymetry']))==quad.swaths()[1]['n']
    # No neighbouring-cell smoothing: the flat top of a synthetic pile stays proud.
    iy=int((5300018.5-frame.extent[1])/.25);ix=int((400012.5-frame.extent[0])/.25)
    assert frame.layers['Bathymetry'][iy,ix]>-14.3
    narrow=dict(solution,gridding=dict(solution['gridding'],beam_cutoff=20),options=dict(solution['options'],beam_cutoff=20))
    clipped=query_points_full(quad,ids=[2],solution=narrow);assert np.max(abs(clipped[:,8]))<=20
    assert len(clipped)<quad.swaths()[1]['n']
    # A single cell independently recomputes the weighted mean from original points.
    area=(400010.,5300010.,400011.,5300011.);numerator=0.;denominator=0.
    for sid,p in iter_region(quad,area):
        p=p[(p['x']<area[2])&(p['y']<area[3])];weight=beam_weights(quad,solution,sid,p)
        numerator+=np.sum(weight*(p['z']+point_correction(quad,solution,sid,p)));denominator+=weight.sum()
    single=raw_raster_view(quad,area,solution=solution,resolution=1.)
    assert single.layers['Bathymetry'][0,0]==pytest.approx(numerator/denominator,abs=1e-6)


def test_quadratic_exports_and_contact_recalculation(quad,solution,tmp_path):
    quad.activate(solution);source=quad.swaths()[2];out=tmp_path/'fixed.las';export_las(quad,source['id'],out,solution)
    original=laspy.read(quad.root/json.loads(source['metadata'])['snapshot']);fixed=laspy.read(out)
    assert len(fixed.points)==len(original.points);np.testing.assert_array_equal(fixed['beam_angle'],original['beam_angle'])
    np.testing.assert_allclose(fixed.z,bottom(np.asarray(fixed.x)-400000,np.asarray(fixed.y)-5300000),atol=.009)
    for path,exporter in ((tmp_path/'qa.tif',export_geotiff),(tmp_path/'one.tif',export_visualisation)):
        if exporter is export_geotiff:exporter(quad,path,.3,solution=solution)
        else:exporter(quad,path,resolution=.3,solution=solution,rendered=False)
        with rasterio.open(path) as r:assert r.count==(3 if exporter is export_geotiff else 1);assert np.isfinite(r.read(1,masked=True)).any()
    pick=nearest_observations(quad,400012.625,5300018.625,.1,[3],solution)[0];contact=create_contact(quad,pick)
    quad.deactivate();refresh_contact(quad,contact['id']);updated=next(c for c in list_contacts(quad) if c['id']==contact['id']);assert updated['needs_review'] and abs(updated['z']-pick['z'])>.04


def test_geometry_scan_las_fau_reuse_and_true_shapefile_parts(quad,tmp_path):
    las=Path(quad.swaths()[0]['source']);fau=tmp_path/'one.fau'
    # A coverage ring with a genuine central hole, plus an isolated island.
    xx,yy=np.meshgrid(np.arange(6)+400000.2,np.arange(6)+5300000.2);keep=~((xx>=400002)&(xx<400004)&(yy>=5300002)&(yy<5300004))
    x=np.r_[xx[keep],400010.2];y=np.r_[yy[keep],5300010.2];write_fau(fau,x,y,np.full(len(x),-10.))
    items=[(las,ImportOptions(identity_confirmed=True)),(fau,ImportOptions(identity_confirmed=True))];workspace=tmp_path/'check'
    report=scan_geometry(items,'EPSG:32633',workspace,1.,chunk_points=3000)
    assert len(report['swaths'])==2 and not report['failures'];assert not (workspace/'raw').exists()
    again=scan_geometry(items,'EPSG:32633',workspace,1.);assert [s['id'] for s in again['swaths']]==[s['id'] for s in report['swaths']]
    polygons=coverage_polygons(workspace,report['swaths'][1]['id']);assert len(polygons)==2 and any(len(p)>1 for p in polygons)
    outputs=export_footprints(report,tmp_path/'shapes');assert len(outputs)==3
    for path in outputs:
        path=Path(path);data=path.read_bytes();index=path.with_suffix('.shx').read_bytes();dbf=path.with_suffix('.dbf').read_bytes()
        assert struct.unpack_from('>i',data)[0]==9994;assert struct.unpack_from('<i',data,32)[0]==5
        assert struct.unpack_from('>i',data,24)[0]*2==len(data)
        count=struct.unpack_from('<I',dbf,4)[0];assert len(index)==100+count*8
        for i in range(count):
            offset,length=struct.unpack_from('>2i',index,100+i*8);assert struct.unpack_from('>i',data,offset*2+4)[0]==length
            record=data[offset*2+8:offset*2+8+length*2];parts,points=struct.unpack_from('<2i',record,36);starts=struct.unpack_from('<'+'i'*parts,record,44);xy=np.frombuffer(record,dtype='<f8',offset=44+parts*4).reshape(points,2)
            for lo,hi in zip(starts,(*starts[1:],points)):np.testing.assert_array_equal(xy[lo],xy[hi-1])
        assert CRS.from_wkt(path.with_suffix('.prj').read_text()).to_epsg()==32633
        assert path.with_suffix('.cpg').read_text()=='UTF-8'
    with pytest.raises(ValueError,match='empty output'):export_footprints(report,tmp_path/'shapes')


def test_checker_reports_malformed_files_and_cancellation(quad,tmp_path):
    invalid=tmp_path/'bad.fau';invalid.write_bytes(b'bad')
    good=Path(quad.swaths()[0]['source']);report=scan_geometry([(invalid,ImportOptions()),(good,ImportOptions())],'EPSG:32633',tmp_path/'check')
    assert len(report['failures'])==1 and len(report['swaths'])==1
    cancel=threading.Event();cancel.set()
    with pytest.raises(Cancelled):scan_geometry([(good,ImportOptions())],'EPSG:32633',tmp_path/'cancelled',cancel=cancel)


def test_new_qt_surfaces(quad,solution):
    from PySide6 import QtWidgets as W
    from lacus.checker_gui import CheckerWindow
    from lacus.leveling_gui import AttributeDialog,LevelDialog,LevelQC
    app=W.QApplication.instance() or W.QApplication([])
    checker=CheckerWindow();mapping=AttributeDialog(quad);config=LevelDialog(quad);qc=LevelQC(solution)
    assert config.options().beam_cutoff==65 and config.options().angle_power==4
    assert qc.table.rowCount()==3
    qc.line.setCurrentIndex(1);qc.draw();app.processEvents()
    for window in (checker,mapping,config,qc):window.close()


def test_fau_quadratic_uses_documented_angle_and_preserves_cut_beams(tmp_path):
    from lacus.project import Project,Config
    from lacus.readers import fau_dtype
    from lacus.ingest import import_file
    project=Project.create(tmp_path/'fau_project',Config(qc_cell=1,chunk_points=10000))
    x,y=np.meshgrid(np.arange(.125,20,.25),np.arange(.125,24,.25));x=x.ravel();y=y.ravel();u=(x-10)*4
    for i in (1,2):
        path=tmp_path/f'{i}.fau';error=.00015*u*u+.08 if i==2 else 0
        write_fau(path,400000+x,5300000+y,-20+.01*x-.02*y+error)
        with path.open('r+b') as stream:
            stream.seek(768);records=np.fromfile(stream,dtype=fau_dtype());records['angle']=np.rint(u*100).astype('i2');stream.seek(768);records.tofile(stream)
        import_file(project,path,ImportOptions(identity_confirmed=True))
    sol=solve_leveling(project,LevelOptions(holdout_block=4,max_observations=100000))
    assert sol['attributes']['2']['kind']=='native_fau' and sol['safe_to_apply']
    assert sol['holdout']['after']['rmse']<.006
    np.testing.assert_allclose(sol['corrections']['2']['coefficients'][0],[ -.00015,0,-.08],atol=.003)
    narrow=dict(sol,gridding=dict(sol['gridding'],beam_cutoff=20));out=tmp_path/'cut.las';export_las(project,2,out,narrow)
    exported=laspy.read(out);assert len(exported.points)==len(x)
    np.testing.assert_array_equal(np.asarray(exported.withheld,dtype=bool),abs(u)>20)


def test_disconnected_swath_has_its_own_fixed_datum(tmp_path):
    from lacus.ingest import import_file
    from lacus.attributes import available_mappings
    project=create_leveling_demo(tmp_path/'separate',spacing=.25,outliers=False)
    data=laspy.read(project.swaths()[2]['source']);data.x=np.asarray(data.x)+500;path=tmp_path/'isolated.las';data.write(path)
    sid=import_file(project,path,ImportOptions(identity_confirmed=True))[0];mapping=available_mappings(project);mapping[str(sid)]=dict(mapping['3'])
    sol=solve_leveling(project,LevelOptions(holdout_block=8,max_observations=100000),mapping)
    assert len(sol['components'])==2 and sol['corrections'][str(sid)]['fixed']
    np.testing.assert_array_equal(sol['corrections'][str(sid)]['coefficients'],[[0,0,0]])
    assert any('disconnected' in warning for warning in sol['warnings'])


def test_main_quad_before_after_and_full_points(quad,solution,monkeypatch):
    import time
    from PySide6 import QtWidgets as W
    from lacus.gui import MainWindow
    app=W.QApplication.instance();window=MainWindow();errors=[];monkeypatch.setattr(window,'error',errors.append)
    window.set_project(quad);window.candidate=solution;window.tabs.setCurrentIndex(2);window.grid_resolution.setValue(.25);window.layer.setCurrentText('Hillshade');window.show()
    end=time.monotonic()+10
    while (window.frame is None or window.worker is not None) and not errors and time.monotonic()<end:app.processEvents();time.sleep(.005)
    assert not errors and window.frame is not None and window.worker is None
    assert len(window.loaded_points)==0
    assert window.loaded_solution['model']=='quadratic'
    assert np.nanmean(window.frame.layers['Overlap spread'])<np.nanmean(window.rawframe.layers['Overlap spread'])
    window.tabs.setCurrentIndex(1);window.detail.setCurrentIndex(1);end=time.monotonic()+10
    while (not window.loaded_full or window.worker is not None) and not errors and time.monotonic()<end:app.processEvents();time.sleep(.005)
    assert len(window.loaded_points)==sum(s['n'] for s in quad.swaths())
    window.timer.stop();window.close();app.processEvents()
