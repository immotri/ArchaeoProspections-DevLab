# Architecture, data model and scientific safeguards

## Stack decision

| Choice | Benefits here | Trade-offs / decision |
| --- | --- | --- |
| Python + Qt/PySide6, NumPy/SciPy, laspy, pyproj, rasterio | Native desktop workflow, compiled numerical/geodetic/format kernels, rapid reproducible scientific implementation, Windows wheels | Selected for 0.1; Python coordinates chunks, not loops over individual soundings |
| C++ + Qt + PDAL/GDAL/PROJ | More direct allocation/GPU control and mature point formats | Appropriate future baseline/optimisation; additional build/toolchain work; PDAL unavailable here |
| OPALS-backed processing | ODM and point/surface algorithms potentially reusable | Optional process interface; licence, runtime, MBES assumptions and comparative performance must be verified |
| Browser-only frontend | Easier hosted distribution | Not selected for a local offline Windows processing application |

The Qt main thread handles UI only. A cancellable QThread performs one processing task at a time, with progress and results delivered by signals. In 0.6, one additional cache-only renderer can read completed map tiles with a 64 MiB working-array reserve; it cannot trigger another source-data scan. SQLite connections are created in the using thread. CPU/array work happens through compiled library calls. The GL view is optional; a vectorised software renderer supports the same observation sample and pick lineage.

## Project store

| Item | Meaning |
| --- | --- |
| `project.json` | Name, horizontal CRS, declared vertical reference, tile/QC-cell sizes, chunk size, processing-array planning budget, display budget and schema |
| `catalog.sqlite / swaths` | Original source identity and metadata, explicit grouping/options, status, extent and retained observation count |
| `catalog.sqlite / tiles` | Indexed `(source group, tile X, tile Y)` entries and counts; no lake-wide point table |
| `headers/<sha256>.<format>` | Verbatim immutable original source snapshots; all source attributes and format headers remain available |
| `raw/<swath>/<tile>.bin` | Canonical double-precision XYZ, original source record index, quality/rejection state, intensity, time and available beam angle; 50 bytes per observation |
| `cells/<swath>/*_L*.npy` | Accepted-point cell statistics/local planes and display pyramid; grid centres are explicit |
| `active_solution.json` | Accepted empirical correction and reference/component/validation information; original coordinates remain unchanged |
| `catalog.sqlite / contacts` | Stable UUID and source record, observed coordinates, accepted solution, interpretation/review fields and saved view |
| `catalog.sqlite / exclusions, history` | Adjustment estimation masks and auditable changes |
| `reports`, `contact_images`, `opals` | Reports, contact context images and optional vendor workflow outputs |

LAS timestamps retain the source's encoding; FAU times are UNIX seconds plus centiseconds. The canonical LAS time column does not infer a survey week or convert unknown epochs. FAU v1 is 768 optional header bytes and 24-byte body records in the documented byte order; optional structured ping/beam counts are validated. The unmodified snapshot preserves all fields not used by the canonical cache.

## Bounded processing

Ingestion groups one configured chunk by tile and appends to binary tile files; vectorised reductions build local sufficient statistics in chunks. Import summaries fit local planes only with enough two-dimensional support and limited centroid extrapolation. Spatial pyramids are independent of source sampling.

Display rasters enforce both pixel and side-length limits. A per-pixel planning factor derives a further ceiling from the configured memory budget. Cloud queries memory-map tiles and slice before copying. Allocation is proportional to tile population; ROI/validity filtering may leave fewer samples than the requested budget. This is a display sample, not an exhaustive query.

Full-resolution picks scan relevant tile chunks while retaining only the closest candidates. Full-resolution raster export accumulates accepted soundings by bounded spatial tile. No complete survey is concatenated in RAM. Canonical/raw tile files themselves may exceed RAM.

The memory setting is a planning budget for working arrays, not a complete native-library/Qt/OS accounting guarantee. Defaults: 250k ingest points, 512 MiB working budget, 100k GL query budget and 50k software drawing budget. Smaller budgets require smaller chunks. Raster export limits each tile to 2,048² cells; exceptionally fine output needs smaller project tiles. Tile/swath catalogue metadata are held in memory for selected operations; extremely fragmented projects require separate profiling. Full observation-space proofs or OS hard-budget enforcement are not claimed.

## Adjustment

Comparable local cell planes reduce slope/sampling artefacts relative to arbitrary nearest-neighbour heights. Candidate observations are filtered for point count, fitting support, slope, roughness, plausible difference and user estimation exclusions. Deterministic sampling is bounded per pair and globally. Holdout assignment operates on spatial blocks, not a random split of interleaved adjacent soundings. It remains internal validation of the same observations; it is not independent survey control.

A sparse simultaneous system estimates per-line vertical offsets, or scaled planar terms where identifiable. Robust iterations reduce outlier influence; per-pair weighting avoids raw-density domination. A fixed reference defines each component's relative datum. The release deliberately caps identifiability analysis at 2,048 free parameters; 330 lines fit within this limit. Dense normalized Gram eigenspectrum analysis checks supported degrees of freedom; it is not full absolute sensor uncertainty propagation.

The solution records empirical weights, component/reference IDs, cycle count, per-pair and pooled training/holdout metrics, magnitude bounds and warnings. Activation checks source IDs, project path, exclusions and safeguards. Source repair changes group IDs and invalidates existing solutions. Contact coordinates are flagged when reference/correction geometry changes.

Constant offsets preserve every within-line relative height. Planar trends are constrained empirical fields; their effect over small objects is bounded by the tilt limit, but needs validation. No refraction/attitude/timing correction is inferred from these parameters. No arbitrary deformation or seam smoothing is used to conceal discrepancies.

## Milestone status

The runnable path includes ingestion/indexing, linked inspection, relative bias/plane correction, contacts and core exports. Format tests use documented synthetic FAU and LAS fixtures. OPALS documentation assessment and a process adapter are provided; no vendor execution is claimed. Windows packaging configuration is supplied; real Windows/GPU/driver acceptance is pending. Additional raw-sensor calibration, rich 3D segmentation/outline editing, COG/contours/openness and a formal uncertainty model require later validated extensions.


## Version 0.6 map and review architecture

`mapcache.py` grids each requested map resolution directly from all eligible original observations. It stores compressed, globally aligned 256 × 256 pixel tiles. Cache identity includes active source geometry/options, the horizontal/vertical references and correction/beam-gridding parameters. It excludes cosmetic and memory-budget settings that do not change the source-derived values. Cached levels are not upsampled from coarser rasters.

The base tile layers include mean bathymetry, local spread, density, swath count, overlap scatter, dominant swath, applied correction, intensity, shoalest return and within-cell relief. Neighbourhood halos are assembled before computing local relief and other derivatives. Float32 map values follow double-precision coordinate/correction accumulation; original XYZ remain doubles. Full-source map gridding and source/line identity are independent of optional point-cloud display budgets.

The GUI loads 3D observations only when requested. Automatic map detail is debounced and background tasks keep the existing map interactive. A read-only cache renderer may use an available coarser level during a processing task, clearly labelled; the requested uncached detail remains queued. Main job completion invalidates stale concurrent display results.

`preflight.py` separates header/sampled coordinate hypotheses from full import. LAS preview extents come from headers; FAU previews use distributed record samples. `preflight_gui.py` exposes batch settings, evidence-based CRS-label overrides and geographic/relative-position checks. Correctness of a CRS is not inferred from relative agreement.

`targets.py` scans full-data map blocks at an explicit analysis scale and retains manual review lineage in `candidate_runs` / `target_candidates`. Contacts retain original observation linkage; target IDs distinguish runs while position-based tie-breaking is deterministic. Named areas are stored in the `areas` table. These tables are additive within schema 2. The detector searches positive local relief and is not a trained object/archaeological classifier.

`workspace_gui.py` coordinates the five stages, paged target review and saved areas. `product_gui.py` collects raster export choices together. `visual_export.py` uses bounded original-data map blocks, halo-supported derivatives and an explicit measured/interpolated mask; the main product and companion mask each have one band. Internal raster overviews are display aids, not a substitute for analytical resolution. Scientific exports still identify correction state and parameters.

See `UPDATE_0_6.md` for the measured synthetic workload, practical limits and native Windows/real-density acceptance work. Earlier benchmark records describe their own workload and release; they do not establish a full high-density Mondsee performance claim.
