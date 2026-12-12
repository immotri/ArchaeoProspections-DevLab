# Lacus 0.6 — large-survey workflow, review and user guide

This release makes **observed-data maps the main interpretation surface**. It adds reusable multiresolution map tiles, a batch coordinate review before full import, a guided interface, map-based target search and a simpler export form. The existing global swath adjustment, original-point sections, contacts and PDF reports remain available.

The source is in `app.py` and `lacus/`. Start the main application with `Start_Lacus.cmd`, or the initial geometry checker with `Start_Swath_Checker.cmd`. The archive contains source and Windows setup/build scripts, rather than a prebuilt Windows executable.

## Update an existing installation

1. Close Lacus. Copy the application files into your current application folder, retaining `.venv` and every survey-project folder.
2. Start `Start_Lacus.cmd` and open your existing project. Project schema 2 remains supported; the new target/area tables are added as needed.
3. If you already installed 0.5's PDF dependencies, 0.6 adds no further runtime packages. Otherwise rerun `Install_Windows.cmd`, which reuses an existing environment, or install the reporting packages once:

```powershell
.\.venv\Scripts\python.exe -m pip install reportlab==4.4.9 pillow==13.0.0
```

There is no need to reinstall Python or reimport an existing survey merely to use these changes. New map tiles are built when needed. Existing source observations and accepted correction models are retained.

## 1. Check positions before processing

Choose **Project > Review / import LAS or FAU**. The first background step reads LAS header extents and a distributed, bounded sample of FAU records. It displays all files together **before** copying/indexing the complete survey. LAS headers are not a verification of every sounding; sampled FAU outlines are approximate.

The batch table shows the recorded CRS label, the source CRS you intend to use, Z convention and position checks. The preview uses project coordinates and also reports WGS84 longitude/latitude. Outlying lines, implausible positions, unavailable transformations and missing metadata require review. The optional OpenStreetMap button checks the selected location online; the processing workflows otherwise remain local/offline.

For missing CRS metadata, enter the actual source CRS and use **Apply to all rows** or **Apply to selected rows**. Different embedded CRS labels remain unchanged unless explicitly overridden. The dialog reports that distinction.

For a wrong label:

1. Select the affected rows and enter the CRS that actually describes their stored coordinate numbers.
2. Tick **Ignore incorrect CRS labels**, record the acquisition-log/control evidence and apply the setting.
3. Check the proposed locations. The application interprets the original numbers in that source CRS and then transforms them to the project CRS.

This differs from transforming coordinates that already have a correct CRS. A translation improving overlap is not evidence of the correct CRS. All files can share a wrong label without appearing as relative outliers; acquisition metadata or independent control remain necessary.

Z **up** means elevation; Z **down** means positive depth. Swapping X/Y changes their order before horizontal reprojection. Horizontal CRS repair does not establish a vertical datum or water level. Missing transformation grids are reported rather than silently substituted with a lower-accuracy operation.

Confirm whether each file represents a swath or whether actual LAS `point_source_id` groups define swaths. A file is not automatically assumed to equal one survey line. Headerless FAU needs its explicit byte order/layout. Unsupported layouts remain blocked.

For complete occupied-cell footprints and per-swath polygon shapefiles, use the separate **Swath Geometry Checker**. Its full geometry scan retains coverage holes and avoids the main application's immutable source snapshots and processing cache. A completed checker workspace can be reopened. Keep each shapefile's SHP/SHX/DBF/PRJ/CPG files together.

Already imported incorrectly positioned data can be selected in **Check positions** and repaired with **Check / repair selected source CRS**. The proposed outline is shown against existing project coverage. All groups from that source are replaced together, with original snapshots/previous geometry retained. **Project > Undo latest coordinate repair** restores the earlier source groups when subsequent changes have not made the reversal ambiguous. The active adjustment is cleared and contacts are flagged for review.

## 2. Explore maps efficiently

The main view is **Bathymetry maps**. Maps use every accepted original sounding that contributes to each displayed pixel. A 3D display sample does not limit map analysis resolution. Three-dimensional observation loading stays idle until a 3D view is requested.

- Pan/zoom and pause briefly: automatic detail loads in the background. The actual map pixel size is always shown.
- Leave **Map pixels** automatic for general navigation. Enter a pixel size to inspect a sufficiently small region at exactly that resolution.
- **Prepare survey maps** builds reusable tiles for the checked swaths at a chosen pixel size. It previews block count/storage and retains completed tiles after cancellation.
- Revisit a prepared view without rereading the raw soundings. Changes to source geometry, selection or correction parameters select a different cache.
- During a long task, a separate cache-only renderer can display completed tiles. It cannot start another source-data scan. A temporary coarser view is labelled, and the requested detail stays queued. An uncached area may need to wait for the current task.

For 14 km², a 0.25 m model contains roughly **224 million cells** before bounding-box margins; a 0.10 m model contains about **1.4 billion**. These are product-size estimates, not inferred sounding counts. Fine survey-wide maps therefore need preparation time and disk space even when navigation is fast. Use detailed regions for interpretation and larger pixels for survey overviews.

Useful styles:

| Map | Interpretation |
| --- | --- |
| Bathymetry | Weighted mean elevation in each pixel; the accepted beam weights apply when configured. |
| Multidirectional shade | Relief illuminated from four directions, useful for wrecks and objects. |
| Local relief | Height relative to a separate local-background model. The displayed/source bathymetry is not smoothed. |
| Shoalest return | Highest accepted elevation per pixel; helps reveal proud targets diluted by a mean. It also preserves spikes. |
| Within-cell relief | Highest minus lowest accepted return; includes objects, slope and outliers. |
| Density / swath count | Observation support and contributing lines, rather than a display point sample. |
| Overlap spread | Empirical inter-line scatter, separate from measurement or absolute hydrographic uncertainty. |
| Pair difference | Signed common-pixel differences for exactly two checked swaths. |

Each style has a plain-language explanation beneath its selector. **Map settings** controls a fixed colour range, illumination, local-background scale, automatic detail and working-array memory. The appearance settings are saved and recorded. Changing a style retains the current map position.

Search the swath list by name/ID. This filters the list rather than changing checked visibility. Select several lines with Ctrl/Shift and **Show selected** to compare a group. Checked swaths control maps, target searches and product exports; the global adjustment uses all active project swaths. Removing/restoring a swath remains reversible.

Save useful regions with **Save visible area** and return through **Saved areas of interest**. Three-dimensional inspection remains available for overhangs, piles and wreck geometry a 2.5D raster cannot represent.

## 3. Match swaths and inspect the result

Choose the simplest justified model. Vertical offsets need fewer assumptions than tilt/curvature. Quadratic matching additionally requires actual signed sonar beam angles or across-track distances. LAS scan angles are not automatically treated as acoustic beam angles.

The existing solver fits inter-line residuals simultaneously across the overlap graph, with robust weighting, component references, magnitude limits and spatially withheld validation. It does not fit a polynomial to the raw bottom elevations. Optional along-track windows need real mapped ping/time attributes.

Inspect before/after bathymetry, shade, overlap spread and original-point sections before **Accept inspected correction**. The map clearly labels an unaccepted preview. **Restore original data** clears the active correction without deleting observations.

For a section, choose **Profile: two clicks** and draw A–B. The line appears on the maps and the paired original/corrected section opens below. Narrow the corridor if too many full-resolution observations exceed its declared memory limit. **Show sections / contacts / log** opens these panels whenever needed; they otherwise stay out of the map's way.

A degree-two cap alone does not prove feature preservation. Check target heights/shapes and raw sections after fitting. Low-frequency empirical correction and weighted gridding do not resolve an unknown CRS, prove absolute accuracy or replace acoustic sound-speed/attitude/timing reprocessing. Genuine coverage gaps stay empty unless an explicitly labelled interpolation product is requested.

## 4. Review target candidates and pick contacts

**Search target maps** processes all checked swaths or the current inspection area using an explicit analysis pixel size, background scale, minimum positive relief and candidate spacing. It is independent of the coarse map currently on screen. No interpolation or archaeological classification is applied.

Searches use bounded blocks with neighbourhood halos and deduplication across block boundaries. Candidate processing order is reproducible; a new run preserves previous review records. The default run cap is 5,000 strongest peaks, with a visible warning if reached. The review list pages through 1,000 entries at a time.

The **Review targets** stage puts the candidate list beside a large map. Select a row or use arrow keys to inspect it; **Pick contact at target** resolves the location against relevant original soundings and shows ambiguous alternatives. Marking a candidate reviewed/rejected advances the review. A data/correction change flags an old search and requires rerunning it before picking from it.

Relief candidates can be objects, vegetation, noise or residual seams. Low-relief objects and depressions may require manual inspection or additional products. This release does not provide a trained wreck classifier or a complete inventory of all objects.

Contacts retain source-record identity, accepted-state coordinates, interpretation, confidence, notes and review information. Length, width, height and orientation have normal measurement fields; JSON entry is no longer needed. Unmeasured dimensions remain unknown and other stored measurements are retained. Contacts can also be picked directly on maps or original-point sections.

## 5. Export bathymetry, maps, areas and reports

**Export products** opens the export menu. The primary one-band GeoTIFF form collects the product, correction state, extent, pixel size, gap treatment and output type together. It displays pixel dimensions and a storage estimate before export.

- **Numeric values**: one Float32 band, suitable for bathymetry and quantitative derived layers.
- **Map appearance**: one indexed-colour band preserving the chosen style/range. Its colour indices are not depth values.
- Select the whole checked survey, current inspection area or a saved area. The accepted correction is the default; original data and an explicit, labelled candidate preview are alternatives.
- Leave gaps empty, or request distance-limited nearest/linear interpolation. A separate, one-band `_coverage.tif` identifies measured support (1), interpolated support (2), and no output (0).
- Internal overview levels support faster GIS navigation. Native-resolution data remain the analytical product; overview resampling is documented.

For a contact map, open that contact/target, choose its surrounding extent, save the area if useful, and export the desired shade/relief/bathymetry style. Contacts export to GeoPackage, CSV and transformed WGS84 GeoJSON. Corrected LAS/LAZ export remains per source; this release merges checked swaths into raster models/maps rather than claiming a new consolidated COPC writer.

**Processing report (PDF / HTML)** retains the 0.5 report workflow: recorded processing/coordinate history, before/after examples, sections, source provenance and contact close-up/context images. The current background/illumination settings are used for new examples. Enter a water-surface elevation in the project vertical reference when actual depth below water is needed. An elevation is not silently negated into water depth.

## Measured performance and practical limits

The reproducible `scripts/benchmark_maps.py` test used **330 synthetic FAU swaths, 5,940,000 observations and a 13.944 km² bounding extent**. Soundings were spaced about 2.12 m across track and 3.50 m along track, much more sparsely than high-resolution MBES. The known injected quadratic correction was evaluated; this test does not measure solver performance or real Mondsee accuracy.

| Operation | Measured time |
| --- | ---: |
| Source ingestion, immutable snapshots and indexing | 14.58 s |
| Header/sample inspection of 330 sources | 0.194 s |
| Corrected 8 m overview, first preparation | 3.71 s |
| Same overview reopened from map tiles | 0.061 s |
| Direct uncached original-sounding gridding, same grid | 6.25 s |
| 64 × 64 m inspection at 0.5 m pixels, first / repeated load | 0.131 / 0.024 s |

The cached/direct elevations matched exactly at stored Float32 precision and the overview accounted for all 5,940,000 soundings. A warm overview performed **zero raw-grid calls**. Measured process peak RSS was about **215 MiB** on this Linux host (9 logical CPUs, about 10 GB host RAM); this is not a Windows/GPU/FPS benchmark. Raw caches were 297 MB; map-cache size was about 2.6 MB for the tested resolutions/region, not for a full fine-resolution survey.

The working-memory setting plans operation arrays rather than enforcing an OS-wide RSS cap. Normal processing uses one worker. The additional interactive renderer reads completed cache tiles only, with a separate 64 MiB working-array reserve. The map cache is disposable derived data; old correction states can accumulate disk usage. Close the application before manually clearing `cache/maps` if rebuilding is preferable to retaining old views.

The automated suite and release validation record accompany the source. Tests cover original-data/cached equivalence, tile-boundary relief, small proud targets, cache invalidation, corrupted tiles, cancellation, source CRS overrides, coordinate-repair undo, target review history, export masks/overviews, typed contact measurements and cache-only browsing during processing, alongside the earlier import/solver/section/report tests.

### What remains to validate or extend

| Priority | Remaining work |
| --- | --- |
| Real survey acceptance | Inspect representative SeaBat LAS/FAU headers, attributes, density and calibrated reference information; then benchmark the actual 330-swath survey. |
| Native Windows delivery | Clean Windows 11 installation, driver/OpenGL checks and an appropriately signed distributable. Source/build configuration is supplied; native validation remains outstanding. |
| Very large inputs | Measure point counts, temporary space, disk throughput and cold preparation on actual high-density files, including data larger than physical RAM. The area/count benchmark above cannot establish those limits. |
| Geodesy/control | Independent evidence is needed when source labels or vertical references are wrong or unknown. Relative overlap alone cannot supply it. |
| Target detection | Validate detection/false-positive rates on real piles, wrecks and low-relief targets; add additional explainable/multiscale methods where demonstrated. |
| Optional backends | OPALS/ODM and compiled point-cloud backends remain replaceable candidates. OPALS is not installed here; the existing module assessment and unrun comparative plan remain explicit. Native COG/COPC workflows require their own implementation/benchmarks. |

## Reproducible batch commands

```powershell
.\.venv\Scripts\python.exe -m lacus preflight D:\survey\line01.las D:\survey\line02.las --crs EPSG:32633
.\.venv\Scripts\python.exe -m lacus prepare-maps D:\Mondsee_project --resolution 0.5
.\.venv\Scripts\python.exe -m lacus targets D:\Mondsee_project --resolution 0.25 --relief 0.2 --background 5
.\.venv\Scripts\python.exe scripts\benchmark_maps.py D:\synthetic_maps_test --report D:\benchmark_maps.json
.\.venv\Scripts\python.exe -m pytest -q
```

The EPSG code is an example rather than a statement about your source CRS. Benchmark inputs are synthetic. All usual LAS/FAU import, adjustment, contact and PDF CLI commands remain available.

Technical references checked for this review: [Rasterio windowed I/O](https://rasterio.readthedocs.io/en/stable/topics/windowed-rw.html), [Rasterio overviews](https://rasterio.readthedocs.io/en/stable/topics/overviews.html), and [PROJ/pyproj transformer conventions](https://pyproj4.github.io/pyproj/stable/api/transformer.html). The OPALS assessment is in `docs/OPALS_ASSESSMENT.md`. Synthetic interface examples are in `docs/workspace_0_6.png`, `docs/coordinate_review_0_6.png` and `docs/export_0_6.png`.
