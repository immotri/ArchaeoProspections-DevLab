# ArchaeoSLAM — Windows field positioning prototype (v0.3)

**Status: experimental research software, not survey-grade.** Developed for GNSS-limited archaeological prospection with the Panasonic Toughbook CF-33, Intel RealSense T265, Emlid Reach RS2/RS3 with EPOSA NTRIP, Guideline Geo MALÅ MIRA Compact (10 channels, 6.5 cm spacing) and a 4-channel fluxgate magnetometer cart (50 cm spacing).

## Run the application

1. Download the v0.3 source archive from this folder, and extract the `ArchaeoSLAM_v0_3` directory.
2. Install 64-bit Python 3.10/3.11.
3. Run `py -3 -m pip install -r requirements.txt` from the extracted directory.
4. Run `py -3 app.py --mode demo --port 8765` and open <http://localhost:8765> on the Toughbook.
5. For a T265, install a compatible legacy Intel RealSense SDK and run `py -3 app.py --mode t265`. See the detailed README included in the archive.

## Available in v0.3

- Browser-based real-time field dashboard, survey track, RTK status and camera pose stream.
- Optional T265 live input, Emlid NMEA GGA input over TCP/UDP and raw session recording.
- Nominal per-channel MIRA Compact and fluxgate-cart geometry, synthetic example files and CSV exporter.
- Experimental 2D GNSS/camera alignment and an operator-confirmed, position-only loop-closure pose-graph demonstration.
- Optional UDP event log for future wheel-encoder/trace synchronization, plus unit tests.

## Not implemented or validated

- **No automatic visual loop recognition, RTAB-Map integration or full sensor-factor-graph fusion yet.**
- No PPS-disciplined camera/GPR synchronization, calibrated 6DoF channel geometry, validated NMEA output into MIRA Controller, dense 3D surface mapping or LiDAR integration.
- The **2 cm GPR** and **25 cm magnetic-survey** accuracy requirements are *research targets*, not performance claims.
- This prototype must **not** substitute for RTK survey positioning or be used as evidence of centimetre-accurate georeferencing.

Keep raw MIRA trace, camera, wheel-encoder and GNSS files unmodified. Inspect the full packaged `README.md` and `CHANGELOG.md` before field testing.

Part of [ArchaeoProspections DevLab](../README.md).