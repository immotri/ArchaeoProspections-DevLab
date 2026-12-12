# ArchaeoSLAM prototype changelog

## 0.3.0 (2026-11-19)

- New live CF-33-friendly dashboard and instrument profile selection.
- Device pose ingestion: T265 or external pose UDP; demo mode.
- Receiver NMEA GGA TCP and UDP input; WGS84 ENU conversion.
- Experimental 2D rigid alignment between the local camera pose stream and GNSS RTK points.
- Recording of raw observations to session JSONL; optional T265 fisheye frames plus ORB features.
- Operator-confirmed return-to-station position-only loop constraints and sparse SE(2) pose-graph optimizer, export of locally corrected trajectory CSV.
- Optional wheel encoder UDP event logging; planned Guideline Geo API interface.
- Keeps MIRA `.mcor` and generic magnetometer CSV position exporter, including synthetic example files.
- Eleven unit tests.

### Not in 0.3

Autonomous stereo visual loop closure, calibrated camera/GNSS/IMU factors, precise PPS alignment, dense 3D mapping, direct GGA output to MIRAsoft, validated positioning precision.
