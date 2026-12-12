# Validation record and acceptance boundaries

Date: 25 November 2026. Application: Lacus MBES Studio 0.1. Python 3.12.14 / Linux x64. The development runtime reports 9 logical CPUs and about 9.7 GiB physical memory. It is not the proposed 64 GB Windows workstation. All supplied survey-like input is **synthetic**.

## Automated validation

**27 tests passed.** The sole warning comes from the environment's anyio/pytest compatibility plugin; it is not a failed application test. Full test sources are included and can be rerun with `python -m pytest -q`.

Coverage includes documented FAU byte orders, centimetre units and depth sign, record identity/time, rejection/flag semantics, malformed/headerless inputs, explicit CRS choice and override evidence, geographic-to-projected import/export, original source snapshots and LAS extra-field/VLR/EVLR fidelity, exact/possible duplicate detection, swath identity requirements, known global height offsets, coherent unflagged outlier patches, absent overlaps, collinear fitting geometry, correction limits, planar support, spatial holdout, contact source verification/recalculation and exported coordinate references, GeoPackage binary metadata/geometry, GeoTIFF geocoding/NoData/estimators, display caps, cancellation/restart, retained superseded geometry, coordinate plausibility flags and actual asynchronous GUI rendering.

The Qt interface was opened, rendered and captured in offscreen/software mode. Before/after maps use a shared colour range. Screenshots in this folder show the implemented application with synthetic observations, not a mock-up or a real Mondsee survey.

## Measured synthetic scaling

Values below are individual wall-clock runs with the included harness. OS/file cache, storage and hardware affect timings; these are not statistical throughput guarantees. The 330-swath benchmark and final six-million-point benchmark ran as separate processing jobs. Generation is excluded from ingestion/indexing time.

| Metric | 330-line scaling case | Dense-point streaming case |
| --- | ---: | ---: |
| Swaths | 330 | 2 |
| Original observations | 1,900,800 | 6,000,000 |
| Ingestion + tiled index/pyramid preparation | 9.23 s | 6.75 s |
| Global relative adjustment | 3.55 s | 0.016 s |
| Display raster generation | 0.79 s | 0.011 s |
| Capped original-point display query | 0.15 s | 0.038 s |
| Mean GeoTIFF export from original observations | 0.33 s | 0.46 s |
| Process peak resident memory, sampled every 20 ms | 134.6 MiB | 174.6 MiB |
| Raw spatial point cache | 90.6 MiB | 286.1 MiB |
| Total generated project | approximately 231 MiB | approximately 675 MiB |
| Declared working-array planning budget | 512 MiB | 256 MiB |
| Holdout overlap RMSE before → after | 54.35 → 4.80 mm | 76.26 → 0.174 mm |
| Holdout P95 absolute residual after | 9.34 mm | 0.318 mm |
| Connected components | 2 | 1 |

The 330-line case covers a narrow synthetic strip of roughly 0.47 km². The dense case occupies about 0.0043 km² with many observations per cell. Its small number of fitted cells explains its short solve time and very small cell-averaged residuals. Neither resembles the full spatial extent, acoustic footprint, noise structure, surface complexity or point count of Mondsee.

The 330-line geometry has no redundant network cycles and two components after support/holdout screening. The app reports both conditions. Maximum error against each component's known *relative* synthetic truth is about 4.64 mm; error against a single global truth reaches about 72.94 mm because the second component has its own arbitrary fixed reference. This is an explicit demonstration of why low overlap residuals cannot establish inter-component or absolute heights. Independent cross-lines/distributed control are needed for stronger survey-scale constraints.

The six-million-point cache exceeds both the configured 256 MiB planning budget and measured process peak RSS. This demonstrates bounded processing in this test; it is not a test of input exceeding the machine's physical RAM or a proof that every future native library allocation is hard-capped. Source files, directory fragmentation, raster resolution and catalogue size need separate full-survey measurements.

Detailed raw records:

- `benchmark_330_swaths.json`
- `benchmark_6million_points.json`
- `software_render_benchmark.json`

## Display measurement

The implemented software 3D renderer redrew a 50,000-observation sample at a median of approximately **79 FPS** over 35 redraws of a 1,248 × 460 pixel widget; P95 frame time was about 15.7 ms. This is a narrow CPU redraw test, not a complete interactive Windows/GPU frame-rate guarantee. The 25 FPS provisional navigation target is therefore demonstrated only for that stated software redraw scenario. The native Windows OpenGL path is present in code but was not executed here.

## Acceptance status

| Criterion | Current evidence | Status |
| --- | --- | --- |
| Working LAS/FAU-to-indexed-viewer path | Format fixtures, source/attribute checks, running Qt screenshots | Demonstrated on synthetic inputs/Linux |
| Reliable known vertical corrections with holdout | Six-line object demo and the scaling cases | Demonstrated under tested models/data |
| Preserve original observations and source attributes | Exact source snapshots, rejected-point tests, LAS dimension/VLR/EVLR tests | Demonstrated in tested formats |
| Preserve object geometry | Constant bias preserves within-line relative geometry; shoalest versus mean raster checks; synthetic piles/wreck-like shapes visible | Demonstrated narrowly; real-feature review needed |
| Projection inspection and repair | Explicit CRS operations, override evidence, plausibility flags, retained superseded data, geographic export regression | Demonstrated on fixtures |
| Contact workflow and GIS products | Stable source IDs, contact recalculation, CSV/GeoJSON/GeoPackage and GeoTIFF checks | Demonstrated on synthetic inputs |
| Entire Mondsee dataset | No real inputs supplied | Not tested |
| Real producer-specific FAU/FU2 variants | No representative T50-P export supplied | Not tested beyond documented fixtures |
| OPALS performance superiority / accuracy | Official documentation assessment and callable process adapter | Not tested; OPALS unavailable |
| Clean Windows executable / installer | Source launcher, setup/build script and CI workflow provided | Not built or executed here |
| Native Windows OpenGL | Conditional GL view implemented | Not tested |
| Physical acoustic recalibration / absolute uncertainty | Original observation/sensor model absent | Not implemented or claimed |

## Extensions not included in 0.1

Full raw-sonar processing, a calibrated hydrographic sensor error model, full rigid/nonrigid adjustment, formal propagated uncertainty, complete 3D segmentation, rich object-outline editing, deletion/editing of exclusion masks in the GUI, full-resolution derived-feature/contour/openness export, full COG/overview generation, automated contact classification and advanced measurement tools are outside this release. Basic height annotation, profiles and contact dimension fields should not be mistaken for those capabilities.

Before accepting scientific output from your survey, run the supplied validation workflow on representative real files with known coordinate/vertical references, trusted lines/control, steep and flat overlap, small piles/wreck detail, and the intended Windows hardware. Retain unresolved residual signatures rather than interpreting a cleaner rendering as proof of corrected physical observations.
