import unittest,math
from archaeoslam.nmea import parse_gga
from archaeoslam.geo import enu,enu_to_geodetic
from archaeoslam.align import fit_alignment,transform
from archaeoslam.graph import rel,graph_optimize,interpolate_corrections

class CoreTests(unittest.TestCase):
    def test_nmea_valid(self):
        s='$GPGGA,123519,4807.038,N,01131.000,E,4,08,0.9,545.4,M,46.9,M,,*40'
        # Compute checksum to avoid reliance on an example with changed fix quality
        body=s.split('*')[0][1:];chk=0
        for c in body:chk^=ord(c)
        f=parse_gga('$'+body+'*%02X'%chk)
        self.assertEqual(f['quality'],4)
        self.assertAlmostEqual(f['lat'],48.1173,5)
        self.assertAlmostEqual(f['ellipsoid_height_m'],592.3,5)
        self.assertIsNone(parse_gga('$'+body+'*00'))
    def test_geo_roundtrip(self):
        lat,lon,h=48.22,16.35,244
        e,n,u=enu(lat+0.0001,lon+0.00012,h+2,lat,lon,h)
        la,lo,hh=enu_to_geodetic(e,n,u,lat,lon,h)
        self.assertAlmostEqual(la,lat+0.0001,7)
        self.assertAlmostEqual(lo,lon+0.00012,7)
        self.assertAlmostEqual(hh,h+2,3)
    def test_alignment(self):
        theta=.3;tx=80;ty=-15
        pairs=[]
        for i in range(12):
            x=i*0.7;y=math.sin(i/3)*4
            e=math.cos(theta)*x-math.sin(theta)*y+tx
            n=math.sin(theta)*x+math.cos(theta)*y+ty
            pairs.append((x,y,e,n))
        a=fit_alignment(pairs)
        self.assertIsNotNone(a)
        self.assertLess(a['rmse'],0.0001)
        xx,yy,_=transform(a,1,2)
        self.assertAlmostEqual(xx,math.cos(theta)-2*math.sin(theta)+tx,4)
        self.assertAlmostEqual(yy,math.sin(theta)+2*math.cos(theta)+ty,4)
    def test_loop_closure_reduces_station_error(self):
        poses=[]
        for i in range(81):
            theta=i/80*2*math.pi
            poses.append((4*math.cos(theta)+.75*i/80,4*math.sin(theta),theta+math.pi/2))
        optimized,report=graph_optimize(poses,[(0,80)])
        before=math.hypot(poses[-1][0]-poses[0][0],poses[-1][1]-poses[0][1])
        after=math.hypot(*(optimized[-1,:2]-optimized[0,:2]))
        self.assertTrue(report['optimized'])
        self.assertLess(after,before*.6)
        full=interpolate_corrections(poses,list(range(81)),optimized)
        self.assertEqual(full.shape,(81,3))
    def test_no_fake_loop(self):
        out,info=graph_optimize([(0,0,0),(1,0,0),(2,0,0)],[])
        self.assertFalse(info['optimized'])
if __name__=='__main__':unittest.main()
