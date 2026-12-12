import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen');os.environ.setdefault('LACUS_SOFTWARE_RENDERER','1')
from dataclasses import replace
from pathlib import Path
import time
import json
import numpy as np
import pytest
import laspy
import rasterio
from PySide6 import QtWidgets
from pyproj import CRS
from lacus.project import Project,Config
from lacus.readers import ImportOptions
from lacus.ingest import import_file
from lacus.views import query_points_full,raw_raster_view,ResolutionLimit,raster_view
from lacus.analysis import derived_layers
from lacus.display import point_values,colorize,MAP_STYLES
from lacus.cloud import SoftwareCloud
from lacus.batch import subsequent_options
from lacus.visual_export import interpolate_pixels,export_visualisation
from lacus.overview import swath_footprints
from lacus.demo import write_fau
from lacus.gui import MainWindow,ImportDialog


def plane_project(tmp_path):
    project=Project.create(tmp_path/'plane',Config(tile_size=32,qc_cell=1))
    x,y=np.meshgrid(np.arange(3.),np.arange(3.));source=tmp_path/'plane.fau'
    write_fau(source,400000+x.ravel(),5300000+y.ravel(),(-20+.2*x+.3*y).ravel())
    import_file(project,source,ImportOptions(identity_confirmed=True));return project


def test_batch_options_reuse_missing_crs_and_stop_on_conflicts(tmp_path):
    header=laspy.LasHeader(point_format=1,version='1.2');header.offsets=np.array([400000,5300000,0]);header.scales=np.array([.001]*3)
    data=laspy.LasData(header);data.x=np.array([400000.]);data.y=np.array([5300000.]);data.z=np.array([-20.]);missing=tmp_path/'missing.las';data.write(missing)
    first=ImportOptions(declared_crs='EPSG:32633',identity_confirmed=True)
    reused=subsequent_options(first,missing,'EPSG:32633');assert reused.declared_crs==first.declared_crs
    data.header.add_crs(CRS(32632));other=tmp_path/'conflict.las';data.write(other)
    with pytest.raises(ValueError,match='conflicts'):subsequent_options(first,other,'EPSG:32633')
    assert not first.override_embedded_crs


def test_import_dialog_checkbox_and_one_dialog_for_batch(demo,tmp_path,monkeypatch):
    import threading
    from lacus.preflight_gui import PreflightDialog
    from lacus.preflight import apply_source_crs
    app=QtWidgets.QApplication.instance();paths=[]
    for i in range(3):
        header=laspy.LasHeader(point_format=1,version='1.2');header.offsets=np.array([400000,5300000,0]);header.scales=np.array([.001]*3)
        data=laspy.LasData(header);data.x=np.array([400000.+i]);data.y=np.array([5300000.]);data.z=np.array([-20.]);p=tmp_path/f'line{i}.las';data.write(p);paths.append(str(p))
    calls=[]
    def accept(dialog):
        calls.append(len(dialog.entries));apply_source_crs(dialog.entries,range(3),'EPSG:32633');dialog.populate();dialog.confirm.setChecked(True);return QtWidgets.QDialog.DialogCode.Accepted
    monkeypatch.setattr(PreflightDialog,'exec',accept)
    monkeypatch.setattr(QtWidgets.QFileDialog,'getOpenFileNames',lambda *a,**k:(paths,''))
    window=MainWindow();window.project=demo;scheduled=[]
    def task(label,fn,done=None,**kwargs):
        scheduled.append(label)
        if len(scheduled)==1:done(fn(lambda *args:None,threading.Event()))
    monkeypatch.setattr(window,'task',task)
    window.import_sources();assert calls==[3] and len(scheduled)==2;window.close();app.processEvents()


def test_full_query_retains_every_original_record_above_old_cap(demo):
    result=query_points_full(demo);assert len(result)==sum(s['n'] for s in demo.swaths()) and len(result)>50000
    for sid in np.unique(result[:,3]):
        records=np.sort(result[result[:,3]==sid,6].astype(int));np.testing.assert_array_equal(records,np.arange(len(records)))
    with pytest.raises(ResolutionLimit,match='No observations'):query_points_full(demo,max_points=100)


def test_full_software_view_has_no_50000_decimation_and_top_view(demo):
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([]);cloud=SoftwareCloud();p=query_points_full(demo)
    cloud.set_points(p,full_resolution=True);assert len(cloud.points)==len(p)
    cloud.set_values(p[:,3],'Source swath');rgb=cloud.rgb.copy();cloud.set_values(p[:,2],'Bathymetry');assert not np.array_equal(rgb,cloud.rgb)
    cloud.set_top_view(True);assert cloud.pitch==90 and cloud.yaw==0
    cloud.resize(800,450);cloud.show();app.processEvents();assert cloud.screen.shape==(len(p),2)
    cloud.close();app.processEvents()


def test_fine_raw_grid_uses_all_original_observations(demo):
    frame=raw_raster_view(demo,resolution=.25)
    assert frame.resolution==.25
    assert np.nansum(frame.layers['Sounding density'])*.25**2==pytest.approx(sum(s['n'] for s in demo.swaths()))
    assert frame.layers['Bathymetry'].shape[1]>500
    with pytest.raises(ResolutionLimit,match='not changed'):raw_raster_view(demo,resolution=.001,max_pixels=100)


def test_matching_point_styles_use_original_z_and_shared_raster_fields(demo):
    points=query_points_full(demo,max_points=500000);frame=derived_layers(raster_view(demo))
    np.testing.assert_array_equal(point_values(points,frame,'Bathymetry'),points[:,2])
    for style in MAP_STYLES:
        values=point_values(points,frame,style);assert len(values)==len(points);assert colorize(values,style).shape==(len(points),4)
    relief=point_values(points,frame,'Local relief');assert np.isfinite(relief).any()


def test_linear_interpolation_preserves_data_limits_support_and_hull():
    a=np.full((5,5),np.nan);a[0,0]=0;a[0,4]=4;a[4,0]=4;a[4,4]=8
    b=interpolate_pixels(a,1,'linear',4);assert b[2,2]==pytest.approx(4)
    np.testing.assert_equal(b[np.isfinite(a)],a[np.isfinite(a)])
    bounded=interpolate_pixels(a,1,'linear',1);assert np.isnan(bounded[2,2])
    triangle=np.full((5,5),np.nan);triangle[0,0]=0;triangle[0,4]=4;triangle[4,0]=4
    assert np.isnan(interpolate_pixels(triangle,1,'linear',10)[4,4])


def test_numeric_visual_geotiff_one_band_interpolation_resolution_and_style(tmp_path):
    project=plane_project(tmp_path);raw=tmp_path/'raw.tif';linear=tmp_path/'linear.tif';slope=tmp_path/'slope.tif'
    export_visualisation(project,raw,resolution=.25,rendered=False)
    export_visualisation(project,linear,resolution=.25,rendered=False,interpolation='linear',max_distance=2)
    export_visualisation(project,slope,style='Slope',resolution=.25,rendered=False,interpolation='linear',max_distance=2)
    with rasterio.open(raw) as a,rasterio.open(linear) as b,rasterio.open(slope) as c:
        assert a.count==b.count==c.count==1;assert b.res==(.25,.25) and b.crs.to_epsg()==32633
        av,bv=a.read(1,masked=True),b.read(1,masked=True);assert bv.count()>av.count()
        np.testing.assert_allclose(bv[~av.mask],av.compressed(),atol=1e-5)
        assert c.tags()['visualisation']=='Slope'
        assert c.read(1)[4,4]==pytest.approx(np.degrees(np.arctan(np.hypot(.2,.3))),abs=1e-3)


def test_rendered_geotiff_has_one_palette_band(tmp_path):
    project=plane_project(tmp_path);path=tmp_path/'style.tif'
    export_visualisation(project,path,style='Bathymetry',resolution=.25,rendered=True,levels=(-20,-19),interpolation='linear',max_distance=2)
    with rasterio.open(path) as ds:
        assert ds.count==1 and ds.dtypes==('uint8',);assert ds.nodata==0;assert len(ds.colormap(1))==256
        assert ds.tags()['output_mode']=='indexed_palette';assert np.max(ds.read(1))>1


def test_arbitrary_pixel_size_and_interpolation_are_continuous_across_export_blocks(tmp_path):
    project=Project.create(tmp_path/'wide',Config(tile_size=32,qc_cell=1))
    x,y=np.meshgrid(np.arange(80.),np.arange(8.));source=tmp_path/'wide.fau'
    write_fau(source,400000+x.ravel(),5300000+y.ravel(),(-20+.2*x+.3*y).ravel())
    import_file(project,source,ImportOptions(identity_confirmed=True));path=tmp_path/'arbitrary.tif'
    export_visualisation(project,path,resolution=.3,rendered=False,interpolation='linear',max_distance=2)
    with rasterio.open(path) as ds:
        assert ds.width>256 and ds.count==1 and ds.res==(.3,.3)
        bounds=ds.bounds;frame=raw_raster_view(project,(bounds.left,bounds.bottom,bounds.right,bounds.top),resolution=.3)
        expected=interpolate_pixels(frame.layers['Bathymetry'],.3,'linear',2)[::-1]
        np.testing.assert_allclose(ds.read(1),expected,atol=1e-4,equal_nan=True)


def test_removed_sources_are_excluded_and_reversible_without_data_loss(demo):
    source=demo.swaths()[0];before=query_points_full(demo);paths=list((demo.root/'raw'/str(source['id'])).glob('*.bin'))
    demo.remove_swaths([source['id']]);after=query_points_full(demo)
    assert len(before)-len(after)==source['n'] and all(p.exists() for p in paths)
    assert not any(s['id']==source['id'] for s in demo.swaths())
    demo.restore_swaths([source['id']]);assert len(query_points_full(demo))==len(before)


def test_swath_overview_provides_source_selection_and_geographic_positions(demo):
    native=swath_footprints(demo);geographic=swath_footprints(demo,True)
    assert len(native)==len(demo.swaths());assert all(len(s['outline'])>=3 for s in native)
    assert all(12<s['centre'][0]<18 and 45<s['centre'][1]<50 for s in geographic)


def test_gui_quality_switch_full_detail_and_shared_colour_controls(demo):
    app=QtWidgets.QApplication.instance() or QtWidgets.QApplication([]);w=MainWindow();w.set_project(demo);w.show()
    end=time.monotonic()+12
    while w.frame is None and time.monotonic()<end:app.processEvents();time.sleep(.005)
    assert w.frame is not None
    w.quality_view.setCurrentIndex(1);end=time.monotonic()+12
    while not len(w.loaded_points) and time.monotonic()<end:app.processEvents();time.sleep(.005)
    assert len(w.loaded_points)>0
    assert w.quality_stack.currentWidget()==w.quality_cloud and not w.quality_cloud.top_view
    w.set_cloud_top(True);assert w.quality_cloud.top_view and w.quality_view.currentIndex()==2
    w.layer.setCurrentText('Local relief');assert w.quality_cloud.style_label=='Local relief'
    w.cloud_colour.setCurrentText('3D: Slope');assert w.cloud.style_label=='Slope'
    w.detail.setCurrentIndex(1);end=time.monotonic()+12
    while not w.loaded_full and time.monotonic()<end:app.processEvents();time.sleep(.005)
    assert w.loaded_full and len(w.cloud.points)==sum(s['n'] for s in demo.swaths())
    assert len(w.quality_cloud.points)==len(w.cloud.points)
    w.quality_view.setCurrentIndex(0);assert w.quality_stack.currentWidget()==w.map
    assert len(w.footprints)==6 and w.tabs.count()==4;w.close();app.processEvents()
