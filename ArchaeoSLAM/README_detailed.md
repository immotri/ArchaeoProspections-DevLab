# ArchaeoSLAM 0.3 — Windows field-console research prototype

**Date:** 19 November 2026. **Status: experimental; NOT survey-grade.**

Designed for the **Panasonic Toughbook CF-33** as the live survey display and for initial testing with **Intel RealSense T265**, **Emlid Reach RS2/RS3** using EPOSA NTRIP corrections, **Guideline Geo MIRA Compact 10-channel 6.5 cm GPR**, and a **four-channel 50 cm fluxgate gradiometer cart**.

## What works in this build

- Touch-friendly **real-time 2D position/track monitor** accessible through a local browser; zoom/pan; GPR/fluxgate channel footprint overlays. Demo mode works without sensors.
- Optional **T265 live 6DoF tracking input** through `pyrealsense2` (only 2D pose and yaw shown on map; retains raw Z and device-reported timestamps).
- Optional **NMEA GGA from Emlid via TCP or UDP**, parser with checksums and RTK FIX/FLOAT status; record raw geodetic values in JSONL.
- Preliminary **2D alignment** of camera-local coordinates to WGS84 GNSS-relative East/North, after several paired RTK FIX samples and movement baseline. **This uses host receipt timestamps and ignores camera/GNSS lever arm. Its geographic estimates MUST NOT be used as survey positions.**
- Session recording of **all incoming poses at full device output rate** and GNSS data to append-only `sessions/*.jsonl`. The in-memory live display and graph are intentionally downsampled to approximately 10 Hz; the optimized CSV is a keyframed trajectory suitable for interpolation, not a one-row-per-raw-camera-sample file.
- If `--save-images` and OpenCV are installed: **sampled T265 fisheye frames**, ORB feature descriptors and original frame/device timestamps, archived without discarding the images. This is *not* dense stereo 3D reconstruction.
- **Confirmed return-to-station loop closure:** mark a physically identifiable point, return the exact instrument reference point there, click *Close loop* and *Optimize*. Optimizer adds a **position-only SE(2) factor**, optimizes recorded VIO keyframes, and outputs `*_optimized.csv` (local metres). Re-entering the same rough location or only recognizing a common scene is **not** sufficient to assert identical camera centres.
- MIRA and fluxgate nominal geometry; previous `survey_export.py` translates timestamped MIRA `.mcor` project coordinates (or timestamped sensor CSV) into individual channel positions, assuming level ground and calibrated offset, preserving raw source files.
- Optional localhost UDP feed of JSON encoder/trace events for recording (not yet incorporated into the estimator); optional external pose listener to integrate a standalone RTAB-Map/ROS/other VIO bridge in a future integration.
- Eleven unit tests pass in a standard Python environment without hardware.

## Explicitly not implemented yet

1. **Autonomous natural-image loop closure** with metrically validated stereo correspondences. Full RTAB-Map/ORB-SLAM3 backend and correction transform wiring are not yet operational. Current pose-graph optimization accepts **operator-confirmed same-station constraints**.
2. Full **GNSS / IMU / wheel-encoder factor-graph fusion**; dual-antenna heading; calibrated lever arm between camera, GNSS antenna, and radar channel phase centres; true 6DoF trace positioning; real-time per-trace position injection into MIRA Controller.
3. **Hardware PPS clock alignment** (MIRA PPS, GNSS PPS and camera exposure clocks). The source camera timestamp is preserved but not disciplined; computer reception timestamps are *not* a precision substitute.
4. Production native `.mtts` decoding, continuous magnetometer logger integration, dense 3D surface point cloud / mesh, and GIS-ready absolute coordinates. 2 cm MIRA and 25 cm magnetic accuracy **are research targets only**, not achieved or proven.
5. SBG Ekinox/Navsight, original ZED stereo, visual landmarks and all-frame image archives beyond the T265 experimental interface.

## Set up on a Windows Toughbook CF-33

Install Python 3.10 or 3.11 (64-bit); choose a version compatible with your T265 RealSense SDK. Extract this ZIP. Open PowerShell in the extracted folder:

```powershell
py -3 -m pip install -r requirements.txt
py -3 app.py --mode demo --port 8765
```

Open **http://localhost:8765** in Edge/Chrome. Or double-click `START_WINDOWS.bat`.

For your camera, first verify the T265 is recognized by RealSense Viewer. Install a matching `librealsense` / `pyrealsense2` build (the T265 is legacy hardware and support varies with SDK/Windows version). Then:

```powershell
py -3 app.py --mode t265 --port 8765
```

If you also want sampled, archived camera images and ORB keypoints, install `opencv-python` and use `--save-images`. Use this only with enough SSD space.

For GNSS, configure your **Reach RS3 in rover mode using EPOSA NTRIP** and set its position output to NMEA GGA over a reachable TCP stream. Substitute its *actual* IP/port:

```powershell
py -3 app.py --mode t265 --gnss-tcp 192.168.1.40:9001 --save-images
```

The IP above is **an example, not a factory Emlid setting**. An NTRIP connection only supplies corrections; the program needs an actual receiver **NMEA output** stream as well. This app does **not** log into EPOSA or control the Reach.

If a separate local program outputs GGA on UDP port 9998:

```powershell
py -3 app.py --mode t265 --gnss-udp 9998
```

Working trajectory memory is bounded operationally only by machine resources (a warning appears above 120,000 preview poses); for long multihour surveys, rotate sessions and process full-rate disk logs offline.

The app defaults to binding its web console to `127.0.0.1`, not an open network interface. On the same Toughbook this is preferable. Port settings and Windows Firewall must be configured before connecting an external computer.

## Field loop-closure procedure (operator verified)

1. Place an identifiable **physical mark** and determine the repeatable cart reference point; click **Mark station** and photograph the setup.
2. Survey some lines / a loop and **return the same rig reference point to the same physical mark** (preferably with independent measured control); click **Close loop**. The closure constrains **position**, not heading (you may return facing another way).
3. Click **Optimize trajectory**. A locally corrected XY/yaw trajectory is exported to the current session `*_optimized.csv` (if no recording session was started, `optimized_preview.csv`). Original measurements remain untouched.
4. Review closure residuals and validate against independent RTK control before any scientific use.

**Warning:** Confirming an incorrect station match introduces serious systematic trajectory distortion. The UI does not yet perform independent geometric verification or outlier robustification of a clicked station constraint. Do not use this to claim 2 cm precision.

## Guideline Geo encoder-event interface (requested development)

Ask for a timestamped output of **both cumulative wheel counters**, event timestamp in device time or PPS-disciplined UTC, trace ID, and diagnostics (slip/invalid encoder). If a small bridge sends JSON messages to UDP localhost port 9997, start the app with:

```powershell
py -3 app.py --mode t265 --gnss-tcp 192.168.1.40:9001 --encoder-udp 9997
```

Expected UDP JSON datagram:

```json
{"left_ticks": 12043, "right_ticks": 12038, "trace_id": 7805, "utc": "2026-11-19T13:25:07.123456Z"}
```

These are recorded as *encoder* events in the session log, **not yet used as wheel-odometry constraints**. Timestamp quality must be measured, never assumed.

## External pose bridge (future RTAB-Map and additional camera testing)

The `--mode external` listener accepts JSON datagrams on localhost UDP 9989:

```json
{"type":"pose","x_m":2.5,"y_m":1.25,"z_m":0.1,"yaw_rad":0.18,"camera_timestamp_ms":17231.4,"utc":"2026-11-19T13:25:07.123456Z","tracking":"EXTERNAL"}
```

**Do not send a pose until its axes, units, timestamp domain and rigid camera-to-rig transform are verified.** This is *not* a complete RTAB-Map bridge. Current actual visual SLAM backend has its own sensor integration; RTAB-Map can do appearance-based loops but is not automatically installed by this package.

## Experimental channel-coordinate export

This tool is inherited from the previous MVP and is still **planar/local-frame only**:

```powershell
py -3 survey_export.py --instrument mira10 --poses samples/demo_poses.csv --mcor samples/demo_mira.mcor --forward 0 --left 0 --out mira_positions.csv
py -3 survey_export.py --instrument flux4 --poses samples/demo_poses.csv --samples samples/demo_fluxgate.csv --forward 0 --left 0 --out magnetic_positions.csv
```

Replace synthetic sample paths and offsets with genuinely time-synchronized files and measured extrinsic geometry. The 10 MIRA channels have nominal **6.5 cm** spacing (58.5 cm centre-to-centre span); the four magnetic sensors nominally **50 cm** spacing (1.5 m span). **MIRA phase-centre positions and channel order must be verified.**

## Validation checklist

- Open-sky traverses with RTK FIX versus independent surveyed control; log GNSS stream rate, age and multipath outliers.
- Camera-orientation convention verified by rotating mounted cart and comparing tracked yaw to a surveyed heading.
- Hardware UTC mapping between RealSense device clock and MIRA trace timestamps, not merely USB arrival time.
- Lever arms and 3D orientation of all 10 GPR channel centres and 4 fluxgate heads.
- Time series of wheel encoders and radar trace trigger IDs exposed by Guideline Geo.
- Forest test with forced GNSS dropouts, independent checkpoints and mapped return loops; quantify absolute error, line-to-line relative error, and 95th percentile—not just internal covariance.
- For 2 cm precision, explicitly test timing bias, camera-antenna rotation, wheel slip, GNSS heading if two rovers are mounted, and camera degradation under foliage.

## Run tests

```powershell
py -3 -m unittest discover -s tests -v
```

## Relevant projects / hardware documentation

- [RTAB-Map](https://introlab.github.io/rtabmap/): future validated natural-image loop closure backend.
- [rtabmap_ros](https://github.com/introlab/rtabmap_ros): ROS 2 stereo and multi-sensor integration.
- [RealSense T265 example](https://github.com/IntelRealSense/librealsense/blob/master/wrappers/python/examples/t265_example.py).
- [Guideline Geo MIRA Controller documentation](https://guidelinegeo.com/wp-content/uploads/2024/02/MIRA-Controller-User-Guide-October-2025.pdf).
- [Emlid Reach RS3](https://docs.emlid.com/reachrs3/specifications/specs/).
- [Emlid Reach RS2](https://docs.emlid.com/reachrs2/specifications/specs/).

### Development and safety notes

Source code provided for engineering inspection; no bundled hardware driver binaries. Keep original `.rd8`, `.mtts`, `.mcor`, `.mpos`, sensor logger data, raw NMEA and captured image files unchanged. The app displays an empirical 2D GNSS alignment with **unknown absolute accuracy** and must not inject fabricated GNSS FIX claims into Guideline Geo data collection. Only a validated and calibrated downstream positioning pipeline should replace real RTK input.
