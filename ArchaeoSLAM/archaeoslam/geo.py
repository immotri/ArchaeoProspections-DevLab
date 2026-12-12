"""WGS84 ECEF/ENU transformations (metres), small survey-scale.
No projection to Austrian grid; use tested geodetic coordinate workflows for GIS.
"""
import math
A=6378137.0
F=1/298.257223563
E2=F*(2-F)

def ecef(lat, lon, height):
    p,l=math.radians(lat),math.radians(lon)
    s,c=math.sin(p),math.cos(p)
    n=A/math.sqrt(1-E2*s*s)
    return ((n+height)*c*math.cos(l),(n+height)*c*math.sin(l),(n*(1-E2)+height)*s)

def enu(lat,lon,h,lat0,lon0,h0):
    x,y,z=ecef(lat,lon,h);x0,y0,z0=ecef(lat0,lon0,h0)
    dx,dy,dz=x-x0,y-y0,z-z0
    p,l=math.radians(lat0),math.radians(lon0)
    return (-math.sin(l)*dx+math.cos(l)*dy,
            -math.sin(p)*math.cos(l)*dx-math.sin(p)*math.sin(l)*dy+math.cos(p)*dz,
            math.cos(p)*math.cos(l)*dx+math.cos(p)*math.sin(l)*dy+math.sin(p)*dz)

def enu_to_geodetic(e,n,u,lat0,lon0,h0):
    # For horizontal navigation display only. mm-level use a geodetic projection.
    p,l=math.radians(lat0),math.radians(lon0)
    dx=-math.sin(l)*e-math.sin(p)*math.cos(l)*n+math.cos(p)*math.cos(l)*u
    dy= math.cos(l)*e-math.sin(p)*math.sin(l)*n+math.cos(p)*math.sin(l)*u
    dz=math.cos(p)*n+math.sin(p)*u
    x0,y0,z0=ecef(lat0,lon0,h0)
    x,y,z=x0+dx,y0+dy,z0+dz
    lon=math.atan2(y,x);r=math.hypot(x,y)
    lat=math.atan2(z,r*(1-E2))
    for _ in range(7):
        s=math.sin(lat);v=A/math.sqrt(1-E2*s*s)
        lat=math.atan2(z+E2*v*s,r)
    h=r/math.cos(lat)-A/math.sqrt(1-E2*math.sin(lat)**2)
    return math.degrees(lat),math.degrees(lon),h
