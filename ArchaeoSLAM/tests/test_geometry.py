import json, math, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from geometry import PROFILES,Instrument,channel_position,interpolate_pose,parse_time
from survey_export import load_mcor

class GeometryTests(unittest.TestCase):
    def test_mira_channel_positions(self):
        p=PROFILES['mira10'];o=p.channels()
        self.assertEqual(len(o),10)
        self.assertAlmostEqual(o[-1]-o[0],0.585)
        self.assertAlmostEqual(o[0]+o[-1],0)
    def test_magnetometer_span(self):
        p=PROFILES['flux4'];o=p.channels()
        self.assertEqual(o,[-0.75,-0.25,0.25,0.75])
    def test_translation_heading(self):
        p=Instrument('test',.5,4,1,0,0)
        self.assertAlmostEqual(channel_position(10,20,5,0,p,3)[0],11)
        self.assertAlmostEqual(channel_position(10,20,5,0,p,3)[1],20.75)
        x,y,_=channel_position(10,20,5,math.pi/2,p,3)
        self.assertAlmostEqual(x,9.25);self.assertAlmostEqual(y,21)
    def test_interpolation_yaw_wrap(self):
        poses=[{'epoch_s':0.,'x_m':0,'y_m':0,'z_m':0,'yaw_rad':math.radians(179)},
               {'epoch_s':.2,'x_m':1,'y_m':0,'z_m':0,'yaw_rad':math.radians(-179)}]
        p=interpolate_pose(poses,.1)
        self.assertAlmostEqual(p['x_m'],.5)
        self.assertAlmostEqual(abs(p['yaw_rad']),math.pi,places=5)
        self.assertIsNone(interpolate_pose(poses,.5))
    def test_time_UTC(self):
        self.assertEqual(parse_time('2026-11-18T12:00:00Z'),parse_time('2026-11-18T13:00:00+01:00'))
        with self.assertRaises(ValueError):parse_time('2026-11-18T12:00:00')
    def test_mcor(self):
        p=Path(__file__).resolve().parents[1]/'samples'/'demo_mira.mcor'
        self.assertEqual(len(list(load_mcor(p))),3)
if __name__=='__main__':unittest.main()
