"""Strict and intentionally limited NMEA-GGA handling."""
from datetime import datetime,timezone

def nmea_degrees(s, hem):
    x=float(s)
    d=int(x/100)
    m=x-100*d
    if m>=60 or d<0: raise ValueError('invalid degrees/minutes')
    return (d+m/60)*(-1 if hem in ('S','W') else 1)

def parse_gga(line):
    s=line.strip()
    if not s.startswith('$') or len(s)>256: return None
    if '*' in s:
        body,hexsum=s[1:].split('*',1)
        try: provided=int(hexsum[:2],16)
        except ValueError:return None
        checksum=0
        for c in body: checksum^=ord(c)
        if checksum!=provided:return None
    else:body=s[1:]
    p=body.split(',')
    if not (len(p)>=10 and p[0][-3:]=='GGA' and p[2] and p[4]):return None
    try:
        lat=nmea_degrees(p[2],p[3]);lon=nmea_degrees(p[4],p[5]);quality=int(p[6]);hdop=float(p[8] or '0')
        if not(-90<=lat<=90 and -180<=lon<=180 and 0<=quality<=8): return None
        altitude=float(p[9] or '0'); geoid=float(p[11] or '0') if len(p)>11 else 0.0
        return {'lat':lat,'lon':lon,'quality':quality,'satellites':int(p[7] or '0'),
                'hdop':hdop,'altitude_m':altitude,'geoid_separation_m':geoid,
                'ellipsoid_height_m':altitude+geoid,
                'nmea_utc':p[1], 'recv_utc':datetime.now(timezone.utc).isoformat()}
    except (ValueError,IndexError):return None
