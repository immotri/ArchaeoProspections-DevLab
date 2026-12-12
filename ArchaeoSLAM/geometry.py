"""Instrument survey geometry and pose interpolation. Standard library only.

Conventions: local SLAM map X east-ish, Y north-ish, Z up (NOT georeferenced).
Body/rig: +X forward; +Y left; +Z up; yaw = CCW from map +X.
Calibrate every camera-to-array lever arm and channel numbering before field use.
"""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timezone
from math import cos, sin, pi, atan2
from typing import Sequence

@dataclass(frozen=True)
class Instrument:
    name: str
    spacing_m: float
    count: int
    axis_forward_m: float = 0.0
    axis_left_m: float = 0.0
    axis_up_m: float = 0.0

    def channels(self):
        # Template is symmetric: actual channel order and phase-center locations MUST be calibrated.
        return [((i-(self.count-1)/2)*self.spacing_m) for i in range(self.count)]

PROFILES = {
    'mira10': Instrument('MALA MIRA Compact 10 channel', 0.065, 10),
    'flux4': Instrument('Four-channel fluxgate cart', 0.50, 4),
}


def channel_position(x_m: float, y_m: float, z_m: float, yaw_rad: float,
                     instrument: Instrument, channel_index: int):
    """Rigid 2D yaw transform from rig origin to channel centre.

    The true system uses SE(3). This planar model is ONLY for level-ground proof of concept.
    """
    if not (0 <= channel_index < instrument.count):
        raise IndexError('channel_index outside profile')
    f = instrument.axis_forward_m
    l = instrument.axis_left_m + instrument.channels()[channel_index]
    return (x_m + cos(yaw_rad)*f - sin(yaw_rad)*l,
            y_m + sin(yaw_rad)*f + cos(yaw_rad)*l,
            z_m + instrument.axis_up_m)


def parse_time(t: str) -> float:
    """ISO8601 timestamp -> seconds epoch; reject naive local timestamps."""
    s = str(t).strip().replace('Z', '+00:00')
    d = datetime.fromisoformat(s)
    if d.tzinfo is None:
        raise ValueError('UTC or timezone-offset timestamps required: '+s)
    return d.timestamp()


def interpolate_pose(poses: Sequence[dict], epoch_s: float, max_gap_s: float = 0.5):
    """Linear xyz + unwrapped yaw interpolation. Inputs must be monotonic; no extrapolation.

    Use spline/IMU preintegration and quaternion slerp in production. 0.5 s gap guard is
    intentional: do not assign false coordinates across outages.
    """
    from bisect import bisect_left
    ts = [p['epoch_s'] for p in poses]
    j = bisect_left(ts, epoch_s)
    if j < len(ts) and abs(ts[j] - epoch_s) < 1.e-7:
        return poses[j]
    if j == 0 or j >= len(ts):
        return None
    a,b = poses[j-1],poses[j]
    dt=b['epoch_s']-a['epoch_s']
    if dt <= 0 or dt > max_gap_s:
        return None
    u=(epoch_s-a['epoch_s'])/dt
    # Wrap into [-pi,pi] before interpolating
    dy=atan2(sin(b['yaw_rad']-a['yaw_rad']),cos(b['yaw_rad']-a['yaw_rad']))
    return {'epoch_s':epoch_s,
            'x_m':a['x_m']+u*(b['x_m']-a['x_m']),
            'y_m':a['y_m']+u*(b['y_m']-a['y_m']),
            'z_m':a['z_m']+u*(b['z_m']-a['z_m']),
            'yaw_rad':a['yaw_rad']+u*dy}
