import argparse
import json
from .project import Project,Config
from .readers import ImportOptions,inspect_source
from .ingest import import_file
from .adjustment import solve_adjustment,AdjustOptions
from .exporters import export_las,export_geotiff
from .opals_backend import discover,benchmark_grid


def main(argv=None):
    p=argparse.ArgumentParser(description='Lacus MBES Studio — desktop application and reproducible batch tools')
    sub=p.add_subparsers(dest='command')
    report=sub.add_parser('report');report.add_argument('project');report.add_argument('file');report.add_argument('--title',default='Processing and contact report');report.add_argument('--author',default='');report.add_argument('--water-surface',type=float);report.add_argument('--water-note',default='');report.add_argument('--detail-resolution',type=float,default=.25);report.add_argument('--raw',action='store_true')
    maps=sub.add_parser('prepare-maps');maps.add_argument('project');maps.add_argument('--resolution',type=float,default=.5);maps.add_argument('--raw',action='store_true')
    targets=sub.add_parser('targets');targets.add_argument('project');targets.add_argument('--resolution',type=float,default=.25);targets.add_argument('--relief',type=float,default=.2);targets.add_argument('--background',type=float,default=5.);targets.add_argument('--separation',type=float,default=1.)
    preview=sub.add_parser('preflight');preview.add_argument('files',nargs='+');preview.add_argument('--crs',required=True)
    demo=sub.add_parser('demo');demo.add_argument('folder');demo.add_argument('--spacing',type=float,default=.4)
    level_demo=sub.add_parser('level-demo');level_demo.add_argument('folder');level_demo.add_argument('--spacing',type=float,default=.25);level_demo.add_argument('--varying',action='store_true')
    checker=sub.add_parser('check-swaths');checker.add_argument('files',nargs='+');checker.add_argument('--workspace',required=True);checker.add_argument('--crs',required=True);checker.add_argument('--source-crs');checker.add_argument('--cell-size',type=float,default=2.);checker.add_argument('--split-source',action='store_true');checker.add_argument('--output');checker.add_argument('--z-mode',choices=['auto','up','down'],default='auto');checker.add_argument('--headerless-endian',choices=['little','big'])
    level=sub.add_parser('level');level.add_argument('project');level.add_argument('--coordinate',choices=['angle','across'],default='angle');level.add_argument('--beam-angle');level.add_argument('--across-track');level.add_argument('--along-track');level.add_argument('--along-kind',choices=['ping','timestamp'],default='timestamp');level.add_argument('--angle-scale',type=float,default=1.);level.add_argument('--across-scale',type=float,default=1.);level.add_argument('--beam-cutoff',type=float,default=65.);level.add_argument('--angle-power',type=float,default=4.);level.add_argument('--no-weighted-grid',action='store_true');level.add_argument('--window-size',type=float);level.add_argument('--match-cell',type=float,default=1.);level.add_argument('--reference',type=int);level.add_argument('--activate',action='store_true')
    inspect=sub.add_parser('inspect');inspect.add_argument('file')
    create=sub.add_parser('create');create.add_argument('folder');create.add_argument('--crs',required=True);create.add_argument('--vertical-reference',required=True)
    ingest=sub.add_parser('import');ingest.add_argument('project');ingest.add_argument('file');ingest.add_argument('--source-crs');ingest.add_argument('--split-source',action='store_true');ingest.add_argument('--confirm-swaths',action='store_true');ingest.add_argument('--z-mode',choices=['auto','up','down'],default='auto')
    adjust=sub.add_parser('adjust');adjust.add_argument('project');adjust.add_argument('--model',choices=['bias','plane'],default='bias');adjust.add_argument('--activate',action='store_true');adjust.add_argument('--tolerance',type=float,default=.05)
    export=sub.add_parser('export');export.add_argument('project');export.add_argument('file');export.add_argument('--swath',type=int);export.add_argument('--resolution',type=float,default=1);export.add_argument('--estimator',choices=['mean','shoalest','deepest'],default='mean')
    opals=sub.add_parser('opals');opals.add_argument('--root');opals.add_argument('--benchmark-las');opals.add_argument('--output')
    args=p.parse_args(argv)
    progress=lambda fraction,msg:print(f'{fraction*100:5.1f}% {msg}',flush=True)
    if args.command is None:
        from .gui import launch
        launch();return
    if args.command=='report':
        from .pdf_report import write_pdf_report,ReportOptions
        from .report import write_report
        project=Project(args.project)
        if args.file.lower().endswith('.html'):result=write_report(project,args.file,project.active_solution())
        else:result=write_pdf_report(project,args.file,options=ReportOptions(title=args.title,author=args.author,water_surface_elevation=args.water_surface,water_level_note=args.water_note,detail_resolution=args.detail_resolution,state='raw' if args.raw else 'accepted'),progress=progress)
    elif args.command=='prepare-maps':
        from .mapcache import prepare_maps
        project=Project(args.project);result=prepare_maps(project,args.resolution,solution=None if args.raw else project.active_solution(),progress=progress)
    elif args.command=='targets':
        from .targets import TargetOptions,search_targets
        project=Project(args.project);result=search_targets(project,TargetOptions(resolution=args.resolution,min_relief=args.relief,background_metres=args.background,min_separation=args.separation),solution=project.active_solution(),progress=progress)
    elif args.command=='preflight':
        from .preflight import inspect_batch,batch_diagnostics
        entries=inspect_batch(args.files,args.crs,progress);result=dict(entries=entries,diagnostics=batch_diagnostics(entries,args.crs),interpretation='Header/sampled preview only; not a verified source CRS or complete coverage scan.')
    elif args.command=='demo':
        from .demo import create_demo
        result=str(create_demo(args.folder,args.spacing,progress).root)
    elif args.command=='level-demo':
        from .leveling_demo import create_leveling_demo
        result=str(create_leveling_demo(args.folder,args.spacing,args.varying).root)
    elif args.command=='check-swaths':
        from .geometry_check import scan_geometry,export_footprints
        options=ImportOptions(declared_crs=args.source_crs,split_source=args.split_source,identity_confirmed=True,z_mode=args.z_mode,headerless_endian=args.headerless_endian)
        result=scan_geometry([(path,options) for path in args.files],args.crs,args.workspace,args.cell_size,progress=progress)
        if args.output:result['exports']=export_footprints(result,args.output,progress)
    elif args.command=='level':
        from .leveling import LevelOptions,solve_leveling,PAIR
        from .attributes import available_mappings,save_mappings
        project=Project(args.project);mapping=available_mappings(project)
        if any((args.beam_angle,args.across_track,args.along_track)):
            for swath in project.swaths():
                if json.loads(swath['metadata'])['format']=='LAS':
                    mapping[str(swath['id'])]=dict(angle=args.beam_angle,across=args.across_track,along=args.along_track,along_kind=args.along_kind,angle_scale=args.angle_scale,across_scale=args.across_scale)
            save_mappings(project,mapping)
        cap=min(200000,int(project.config.memory_budget_mb*1024**2*.5/(PAIR.itemsize*5)))
        options=LevelOptions(coordinate=args.coordinate,beam_cutoff=args.beam_cutoff or None,weighted_grid=not args.no_weighted_grid,angle_power=args.angle_power,window_size=args.window_size,match_cell=args.match_cell,anchor_ids=() if args.reference is None else (args.reference,),max_observations=cap)
        result=solve_leveling(project,options,progress=progress)
        if args.activate:project.activate(result)
    elif args.command=='inspect':result=inspect_source(args.file)
    elif args.command=='create':result=str(Project.create(args.folder,Config(crs=args.crs,vertical_datum=args.vertical_reference)).root)
    elif args.command=='import':result=import_file(Project(args.project),args.file,ImportOptions(declared_crs=args.source_crs,split_source=args.split_source,identity_confirmed=args.confirm_swaths,z_mode=args.z_mode),progress)
    elif args.command=='adjust':
        project=Project(args.project);result=solve_adjustment(project,AdjustOptions(model=args.model,tolerance=args.tolerance),progress)
        if args.activate:project.activate(result)
    elif args.command=='export':
        project=Project(args.project)
        if args.swath:result=export_las(project,args.swath,args.file,project.active_solution(),progress)
        else:result=export_geotiff(project,args.file,args.resolution,solution=project.active_solution(),progress=progress,estimator=args.estimator)
    elif args.command=='opals':
        if args.benchmark_las:
            if not args.output:p.error('--output is required with --benchmark-las')
            result=benchmark_grid(args.benchmark_las,args.output,args.root)
        else:result=discover(args.root)
    print(json.dumps(result,indent=2))
