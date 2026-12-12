import json
import math
import sqlite3
import struct
import threading
from pathlib import Path
import numpy as np
import laspy
import pytest
import rasterio
from pyproj import CRS,Transformer
from lacus.project import Project,Config,POINT_DTYPE,Cancelled,correction
from lacus.readers import ImportOptions,inspect_source,iter_source,fau_header,fau_records
from lacus.ingest import import_file
from lacus.adjustment import solve_adjustment,AdjustOptions
from lacus.views import query_points,raster_view,profile
from lacus.analysis import derived_layers,anomaly_candidates
from lacus.demo import write_fau
from lacus.contacts import nearest_observations,create_contact,list_contacts,refresh_contact,export_contacts
from lacus.exporters import export_las,export_geotiff


@pytest.mark.parametrize('endian',['<','>'])
def test_fau_documented_endian_units_flags_and_time(tmp_path,endian):
    source=tmp_path/'test.fau';write_fau(source,np.array([400001.,400002.,400003.]),np.array([5300000.,5300001.,5300002.]),np.array([-20.,-21.,-22.]),[1],endian)
    meta=inspect_source(source);points,ids=next(iter_source(source,ImportOptions(),meta,project_crs='EPSG:32633'))
    assert meta['endian']==endian and meta['point_count']==3
    np.testing.assert_allclose(points['z'],[-20,-21,-22]);assert points['rejected'].tolist()==[False,True,False]
    assert points['index'].tolist()==[0,1,2];assert points['time'][1]-points['time'][0]==pytest.approx(.01,abs=1e-6)


def test_fau_truncated_and_headerless_are_not_guessed(tmp_path):
    path=tmp_path/'bad.fau';path.write_bytes(b'not FAU')
    with pytest.raises(ValueError,match='Headerless'):inspect_source(path)
    write_fau(path,np.array([400000.]),np.array([5300000.]),np.array([-10.]))
    path.write_bytes(path.read_bytes()[:-1])
    with pytest.raises(ValueError,match='truncated'):inspect_source(path)


def test_las_metadata_and_original_attribute_snapshot(demo):
    swath=demo.swaths()[0];meta=json.loads(swath['metadata']);snapshot=demo.root/meta['snapshot']
    assert meta['scales']==[.001,.001,.001];assert 'survey_quality' in meta['dimensions']
    assert snapshot.read_bytes()==Path(swath['source']).read_bytes()
    p=query_points(demo,ids=[swath['id']],budget=117)
    assert len(p)<=117 and p.shape[1]==10


def test_duplicate_exact_and_semantic_exports_blocked(demo,tmp_path):
    swath=demo.swaths()[0];source=Path(swath['source']);copy=tmp_path/'duplicate.las';copy.write_bytes(source.read_bytes())
    with pytest.raises(ValueError,match='identical'):import_file(demo,copy,ImportOptions(identity_confirmed=True))
    las=laspy.read(source);different=tmp_path/'reexport.las';las.header.generating_software='another exporter';las.write(different)
    with pytest.raises(ValueError,match='Possible duplicate'):import_file(demo,different,ImportOptions(identity_confirmed=True))


def test_global_bias_recovery_on_spatial_holdout(demo):
    solution=solve_adjustment(demo,AdjustOptions(holdout_block=8))
    truth=json.loads((demo.root/'synthetic_truth.json').read_text())['corrections']
    for sid,bias in truth.items():assert solution['corrections'][sid]['bias']==pytest.approx(bias,abs=.008)
    assert solution['holdout']['after']['rmse']<.01
    assert solution['holdout']['after']['n']>50
    assert solution['safe_to_apply'];assert solution['meets_tolerance']


def test_correction_limit_blocks_activation(demo):
    solution=solve_adjustment(demo,AdjustOptions(max_correction=.01,holdout_block=8))
    assert not solution['safe_to_apply']
    with pytest.raises(ValueError,match='safeguards'):demo.activate(solution)


def test_independent_reference_components_reported(demo):
    solution=solve_adjustment(demo,AdjustOptions(holdout_block=8,anchor_ids=(1,6)))
    assert solution['anchors']==[1,6]
    assert not solution['safe_to_apply'] or not solution['meets_tolerance']


def test_planar_model_identifiability_and_feature_relative_geometry(demo):
    solution=solve_adjustment(demo,AdjustOptions(model='plane',holdout_block=8))
    assert solution['rank_ratio']>1e-10
    p=query_points(demo,ids=[2],budget=2000)
    dz=correction(solution,2,p[:,0],p[:,1]);coef=solution['corrections']['2']
    assert np.max(np.abs(dz-coef['bias']))<.02
    bias=solve_adjustment(demo,AdjustOptions(holdout_block=8))
    q=query_points(demo,ids=[2],solution=bias,budget=2000)
    np.testing.assert_allclose(q[:,2]-q[0,2],p[:,2]-p[0,2],atol=1e-12)


def test_swath_identity_must_be_confirmed(tmp_path):
    project=Project.create(tmp_path/'unknown');src=tmp_path/'one.fau'
    x=np.arange(12.)+400000;write_fau(src,x,np.full(12,5300000.),np.full(12,-20.))
    import_file(project,src)
    src2=tmp_path/'two.fau';write_fau(src2,x,np.full(12,5300000.),np.full(12,-20.1));import_file(project,src2)
    with pytest.raises(ValueError,match='identities'):solve_adjustment(project)


def test_unknown_crs_blocks_import_and_explicit_transform_is_correct(tmp_path):
    h=laspy.LasHeader(point_format=1,version='1.2');h.scales=[1e-7,1e-7,.001];h.offsets=[13.,47.,0]
    data=laspy.LasData(h);data.x=np.array([13.4,13.401]);data.y=np.array([47.85,47.851]);data.z=np.array([-20,-21]);source=tmp_path/'geographic.las';data.write(source)
    project=Project.create(tmp_path/'p')
    with pytest.raises(ValueError,match='CRS'):import_file(project,source)
    ids=import_file(project,source,ImportOptions(declared_crs='EPSG:4326',identity_confirmed=True))
    p=query_points(project,ids=ids,budget=10);expected=np.array(Transformer.from_crs(4326,32633,always_xy=True).transform(data.x,data.y)).T
    np.testing.assert_allclose(p[:,:2],expected,atol=.001)
    export_las(project,ids[0],tmp_path/'reprojected.las');exported=laspy.read(tmp_path/'reprojected.las')
    np.testing.assert_allclose(np.column_stack([exported.x,exported.y]),expected,atol=.001)
    assert exported.header.parse_crs().to_epsg()==32633


def test_las_vlr_evlr_and_rejected_flags_survive_export(tmp_path):
    from laspy.vlrs.vlrlist import VLRList
    h=laspy.LasHeader(point_format=6,version='1.4');h.offsets=np.array([400000,5300000,0]);h.scales=np.array([.001]*3);h.add_crs(CRS(32633))
    h.vlrs.append(laspy.VLR(user_id='SYNTHETIC',record_id=77,record_data=b'original metadata'))
    data=laspy.LasData(h);data.x=np.array([400000.,400001.]);data.y=np.array([5300000.,5300001.]);data.z=np.array([-20.,-20.1]);data.withheld=np.array([0,1],dtype='u1')
    data.evlrs=VLRList([laspy.VLR(user_id='SYNTHETIC',record_id=78,record_data=b'E'*100000)])
    source=tmp_path/'extended.las';data.write(source);project=Project.create(tmp_path/'p');sid=import_file(project,source,ImportOptions(identity_confirmed=True))[0]
    export_las(project,sid,tmp_path/'out.las');out=laspy.read(tmp_path/'out.las')
    assert any(v.user_id=='SYNTHETIC' and v.record_id==77 and v.record_data_bytes()==b'original metadata' for v in out.header.vlrs)
    assert out.evlrs[0].record_data_bytes()==b'E'*100000
    np.testing.assert_array_equal(out.withheld,[0,1])


def test_coordinate_plausibility_flags_are_review_only(tmp_path):
    project=Project.create(tmp_path/'p');source=tmp_path/'wrong.fau'
    write_fau(source,np.array([100.,101.]),np.array([100.,101.]),np.array([-20.,-20.]))
    ids=import_file(project,source,ImportOptions(identity_confirmed=True))
    assert project.coordinate_diagnostics()[ids[0]]


def test_wrong_crs_label_requires_explicit_override_evidence(tmp_path):
    source=tmp_path/'badlabel.fau';write_fau(source,np.array([400000.]),np.array([5300000.]),np.array([-20.]))
    project=Project.create(tmp_path/'p')
    with pytest.raises(ValueError,match='conflicts'):import_file(project,source,ImportOptions(declared_crs='EPSG:32632'))
    with pytest.raises(ValueError,match='reason'):ImportOptions(declared_crs='EPSG:32632',override_embedded_crs=True).validate()


def test_contacts_are_original_observations_and_recalculate(demo,tmp_path):
    observations=nearest_observations(demo,400064,5300037,1,limit=5)
    assert observations
    contact=create_contact(demo,observations[0],notes='synthetic test')
    with pytest.raises(ValueError,match='already'):create_contact(demo,observations[0])
    solution=solve_adjustment(demo,AdjustOptions(holdout_block=8));demo.activate(solution)
    assert next(c for c in list_contacts(demo) if c['id']==contact['id'])['needs_review']==1
    refresh_contact(demo,contact['id']);updated=next(c for c in list_contacts(demo) if c['id']==contact['id'])
    assert updated['point_index']==contact['point_index']
    assert updated['z']==pytest.approx(contact['z']+solution['corrections'][str(contact['sid'])]['bias'])
    for ext in ['csv','geojson','gpkg']:export_contacts(demo,tmp_path/f'contacts.{ext}')
    with sqlite3.connect(tmp_path/'contacts.gpkg') as db:
        assert db.execute('PRAGMA application_id').fetchone()[0]==0x47504b47
        b=db.execute('SELECT geom FROM contacts').fetchone()[0];assert b[:2]==b'GP'
        assert struct.unpack('<I',b[9:13])[0]==1001
        np.testing.assert_allclose(struct.unpack('<3d',b[13:37]),[updated['x'],updated['y'],updated['z']])
    geojson=json.loads((tmp_path/'contacts.geojson').read_text());coord=geojson['features'][0]['geometry']['coordinates']
    assert -180<=coord[0]<=180 and -90<=coord[1]<=90 and len(coord)==2
    demo.deactivate()


def test_las_export_preserves_all_extra_fields_and_flags(demo,tmp_path):
    s=demo.swaths()[1];solution=solve_adjustment(demo,AdjustOptions(holdout_block=8));target=tmp_path/'corrected.laz'
    export_las(demo,s['id'],target,solution)
    original=laspy.read(s['source']);result=laspy.read(target)
    assert len(result.points)==len(original.points)
    for name in original.point_format.dimension_names:
        if name not in ('X','Y','Z'):np.testing.assert_array_equal(np.asarray(result[name]),np.asarray(original[name]))
    np.testing.assert_allclose(result.x,original.x,atol=.001);np.testing.assert_allclose(result.z,np.asarray(original.z)+solution['corrections'][str(s['id'])]['bias'],atol=.001)


def test_fau_rejected_observations_retained_but_excluded_from_products(tmp_path):
    project=Project.create(tmp_path/'p');source=tmp_path/'test.fau'
    write_fau(source,np.array([400001.,400001.,400001.]),np.array([5300001.,5300001.,5300001.]),np.array([-20.,50.,-21.]),[1])
    sid=import_file(project,source,ImportOptions(identity_confirmed=True))[0]
    assert len(query_points(project,budget=100))==2
    assert len(query_points(project,budget=100,include_rejected=True))==3
    path=tmp_path/'fau.las';export_las(project,sid,path);result=laspy.read(path)
    assert len(result.points)==3 and np.asarray(result.withheld).tolist()==[0,1,0]
    np.testing.assert_array_equal(result['fau_record'],[0,1,2])


def test_geotiff_geocoding_nodata_and_feature_preserving_estimator(demo,tmp_path):
    mean=tmp_path/'mean.tif';high=tmp_path/'shoalest.tif'
    export_geotiff(demo,mean,resolution=1);export_geotiff(demo,high,resolution=1,estimator='shoalest')
    with rasterio.open(mean) as a,rasterio.open(high) as b:
        av,bv=a.read(1,masked=True),b.read(1,masked=True)
        assert a.crs.to_epsg()==32633 and a.res==(1,1) and a.transform.e<0
        assert av.mask.any();assert np.all(bv.compressed()>=av.compressed()-1e-5)
        assert b.tags()['estimator']=='shoalest'


def test_display_caps_and_quality_layers(demo):
    frame=derived_layers(raster_view(demo,max_side=120,max_pixels=10000))
    assert frame.layers['Bathymetry'].size<=10000
    assert {'Local relief','Curvature','Overlap spread','Multidirectional shade'}<=set(frame.layers)
    assert len(query_points(demo,budget=777))<=777
    points=profile(demo,(400010,5300030),(400190,5300030),width=2,budget=5000)
    assert np.all((points[:,0]>=0)&(points[:,0]<=180))


def test_cancellation_and_restart_incomplete_source(tmp_path):
    project=Project.create(tmp_path/'p');source=tmp_path/'test.fau';n=3000
    write_fau(source,400000+np.arange(n)*.01,np.full(n,5300000.),np.full(n,-20.))
    event=threading.Event()
    def callback(fraction,msg):
        if 'Import ' in msg:event.set()
    with pytest.raises(Cancelled):import_file(project,source,ImportOptions(identity_confirmed=True),callback,event)
    assert not project.swaths()
    event.clear();ids=import_file(project,source,ImportOptions(identity_confirmed=True));assert ids and project.swaths()[0]['n']==n


def test_reprojection_replacement_preserves_old_cache(demo):
    s=demo.swaths()[-1];meta=json.loads(s['metadata']);source=demo.root/meta['snapshot'];opts=ImportOptions(**json.loads(s['options']))
    opts.z_offset=.1;opts.evidence='Synthetic source-repair test'
    ids=import_file(demo,source,opts,replacement_ids=[s['id']])
    with demo.lock(),demo.db() as db:db.execute('UPDATE swaths SET source=? WHERE id=?',(s['source'],ids[0]))
    assert s['id'] not in [r['id'] for r in demo.swaths()]
    assert list((demo.root/'raw'/str(s['id'])).glob('*.bin'))
    assert any(r['status']=='superseded' for r in demo.swaths(complete=False))


def test_robust_adjustment_resists_coherent_unflagged_patch(tmp_path):
    project=Project.create(tmp_path/'p',Config(tile_size=32,qc_cell=1))
    x,y=np.meshgrid(np.arange(.125,32,.25),np.arange(.125,24,.25));x,y=x.ravel(),y.ravel()
    rng=np.random.default_rng(45)
    for i,bias in enumerate([0,.18]):
        z=-20+.01*x+.02*y+bias+rng.normal(0,.002,len(x))
        if i:z[(x>6)&(x<11)&(y>6)&(y<10)]+=.35
        header=laspy.LasHeader(point_format=1,version='1.2');header.offsets=np.array([400000,5300000,0]);header.scales=np.array([.001]*3);header.add_crs(CRS(32633))
        data=laspy.LasData(header);data.x=x+400000;data.y=y+5300000;data.z=z;source=tmp_path/f'line{i}.las';data.write(source)
        import_file(project,source,ImportOptions(identity_confirmed=True))
    solution=solve_adjustment(project,AdjustOptions(holdout_block=4))
    assert solution['corrections']['2']['bias']==pytest.approx(-.18,abs=.005)
    assert solution['holdout']['after']['rmse']<solution['holdout']['before']['rmse']


def test_nonoverlapping_sources_have_no_invented_correction(tmp_path):
    project=Project.create(tmp_path/'p')
    for i in range(2):
        x,y=np.meshgrid(np.arange(0,12,.25),np.arange(0,12,.25));source=tmp_path/f'line{i}.fau'
        write_fau(source,400000+i*1000+x.ravel(),5300000+y.ravel(),np.full(x.size,-20.+i*.1))
        import_file(project,source,ImportOptions(identity_confirmed=True))
    with pytest.raises(ValueError,match='No overlaps'):solve_adjustment(project)


def test_collinear_cell_geometry_cannot_support_local_planes(tmp_path):
    project=Project.create(tmp_path/'p')
    for i in range(2):
        x=np.arange(0,100,.02)+400000;source=tmp_path/f'line{i}.fau'
        write_fau(source,x,np.full(len(x),5300000.5),np.full(len(x),-20.+i*.1))
        import_file(project,source,ImportOptions(identity_confirmed=True))
    with pytest.raises(ValueError,match='local planes'):solve_adjustment(project)
