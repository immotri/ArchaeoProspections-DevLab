# Lacus MBES Studio 0.6

A local desktop application for MBES positioning checks, observed-data maps, relative swath matching, contact interpretation and GIS products.

Read **[Start here](START_HERE.md)** and the **[0.6 review and workflow guide](docs/UPDATE_0_6.md)**. The main source is `app.py` and the `lacus/` package. `Start_Lacus.cmd` starts the main application; `Start_Swath_Checker.cmd` starts the separate geometry checker.

## Current workflow

1. **Check positions** — batch LAS/FAU header/sample review before a full import; source-CRS overrides require an actual source reference and a reason. Preview source repair against existing project coverage; undo a coordinate repair when its source groups remain reversible.
2. **Explore maps** — raster maps use all contributing original soundings. Automatic detail, reusable per-resolution map tiles, style explanations, fixed colour ranges, illumination, local relief, shoalest returns, density and overlap products. Point clouds are optional and load when requested.
3. **Match swaths** — simultaneous robust vertical/planar or degree-two across-track adjustment on inter-line differences, with references, limits, optional mapped along-track windows and spatially withheld validation. Inspect maps and original-point A–B sections before accepting a correction.
4. **Review targets** — tiled, full-data map searches at an explicit analysis resolution; manual review, paging, stable per-run records and original-observation contact picking. Normal fields capture dimensions/orientation; other stored evidence is preserved.
5. **Export and report** — one-band numeric or indexed-colour GeoTIFFs, explicit pixel sizes/extents, measured/interpolated coverage masks and GIS overviews; saved areas; contact GIS export; per-source corrected LAS/LAZ; PDF processing/contact reports.

The immutable source snapshots, double-precision raw geometry, adjustment models, rejection masks, contacts and processing history remain separate. Cached maps are disposable derived products. No change to project schema 2 is required.

## Installation/update

On Windows 11 x64, run `Install_Windows.cmd`, then `Start_Lacus.cmd`. An existing installation can be updated by copying application files while retaining `.venv` and all survey-project folders. Version 0.6 adds no packages beyond 0.5. The tested dependency constraints retain `lazrs==0.8.0` with `laspy==2.7.0`.

Use `Start_Lacus_Software.cmd` if the optional OpenGL view is unavailable. The delivered package contains source and Windows build configuration, rather than a signed native Windows executable. Native Windows installation/graphics validation is outstanding; development checks use Linux/offscreen Qt.

## Validation and performance

The test and benchmark records are `docs/upgrade_0_6_tests.xml`, `docs/upgrade_0_6_validation.json` and `docs/benchmark_maps_0_6.json`. `scripts/benchmark_maps.py` recreates the synthetic 330-line benchmark.

That test used 5.94 million observations over a 13.944 km² bounding extent, at much coarser spacing than high-resolution MBES. Corrected overview preparation took 3.71 s and a cached reload 0.061 s, with zero raw-grid calls on reload. Direct uncached gridding of the same grid took 6.25 s, with identical stored Float32 elevations. These measurements establish this synthetic workload, rather than Mondsee-scale sounding density, Windows performance, GPU FPS or absolute hydrographic accuracy.

One background processing worker performs source/solver/export work. One additional cache-only renderer can browse completed map tiles with a 64 MiB working-array reserve. Unprepared detail stays queued. The configured memory budget is an array-planning budget rather than an OS-wide RSS guarantee.

## Batch tools

```powershell
.\.venv\Scripts\python.exe -m lacus preflight D:\survey\line01.las D:\survey\line02.las --crs EPSG:32633
.\.venv\Scripts\python.exe -m lacus prepare-maps D:\survey_project --resolution 0.5
.\.venv\Scripts\python.exe -m lacus targets D:\survey_project --resolution 0.25 --relief 0.2
.\.venv\Scripts\python.exe -m lacus report D:\survey_project D:\reports\processing.pdf
.\.venv\Scripts\python.exe -m pytest -q
```

The CRS above is an example. Use the actual source/project references. Contact water depth needs a stated water surface in the project vertical reference. Unknown sonar attributes remain unknown. Empirical matching does not substitute for sound-speed or original sensor-observation reprocessing.

## Optional processing backends

The [OPALS assessment](docs/OPALS_ASSESSMENT.md) covers ODM/Import, Grid/Cell, ICP and geometric products, with an explicitly unrun comparative plan. OPALS is not installed here. StripAdjust's ALS sensor assumptions and Snellius's laser-bathymetry model do not establish MBES applicability. The application currently uses NumPy/SciPy, laspy, GDAL/rasterio and PROJ/pyproj; map preparation is isolated behind `mapcache.py` so another backend can be evaluated independently.

See [architecture and scientific safeguards](docs/ARCHITECTURE.md), [dependency notices](THIRD_PARTY_NOTICES.md), and the release guide for limitations and acceptance work on representative real files. Earlier update guides/results remain archived in `docs/`.
