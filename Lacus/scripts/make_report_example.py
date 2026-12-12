"""Create a fresh, clearly synthetic project and a complete example PDF report."""
from pathlib import Path
from dataclasses import asdict,replace
import argparse
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from lacus.project import Project,atomic_json
from lacus.leveling_demo import create_leveling_demo
from lacus.leveling import solve_leveling,LevelOptions
from lacus.contacts import nearest_observations,create_contact,export_contacts
from lacus.views import profile_comparison
from lacus.visual_export import export_visualisation
from lacus.report_assets import save_example
from lacus.pdf_report import write_pdf_report,ReportOptions


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('project',type=Path);parser.add_argument('--pdf',type=Path,required=True);args=parser.parse_args()
    p=create_leveling_demo(args.project)
    atomic_json(p.root/'project.json',asdict(replace(p.config,vertical_datum='SYNTHETIC local elevation; water surface Z=0.000 m. Not a real survey datum.')));p=Project(p.root)
    solution=solve_leveling(p,LevelOptions(holdout_block=8,max_observations=100000));p.activate(solution)
    for x,y,sid,label,relief in ((400012.625,5300018.625,2,'Pile-like anomaly',.7),(400028.125,5300031.125,3,'Rectangular anomaly',.4)):
        observation=nearest_observations(p,x,y,.01,[sid],solution)[0]
        create_contact(p,observation,interpretation=label,confidence='Possible',reviewer='Synthetic validation fixture',notes='Artificial test target; no real archaeological claim.',dimensions=dict(nominal_fixture_relief_m=relief))
    folder=p.root/'example_outputs';folder.mkdir();export_contacts(p,folder/'contacts.csv');export_visualisation(p,folder/'corrected_bathymetry.tif',resolution=.25,solution=solution,rendered=False)
    section=profile_comparison(p,(400001,5300018.5),(400039,5300018.5),.5,solution=solution)
    save_example(p,'Pile and overlapping-swath correction',(400006,5300012,400020,5300025),solution=solution,style='Bathymetry',section=section)
    options=ReportOptions(title='SYNTHETIC EXAMPLE - Processing and contact report',author='Lacus validation fixture',notes='Artificial observations only; no real Mondsee or SeaBat data.',water_surface_elevation=0.,water_level_note='Synthetic water surface in the same synthetic local reference.',area_bbox=(400006,5300012,400020,5300025),section_start=section.start,section_end=section.end,section_width=.5)
    print(write_pdf_report(p,args.pdf,options=options,progress=lambda f,msg:print(f'{f:5.0%} {msg}',flush=True)))


if __name__=='__main__':main()
