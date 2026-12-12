# Lacus 0.3 — swath geometry checker and empirical matching

This release adds a **separate Swath Geometry Checker** and a **quadratic swath-matching module** in the main application. Both run locally, share the installed Python environment and use the existing LAS/FAU readers. No new application dependencies are required. Existing schema-2 projects open without reimporting raw data. The update ZIP excludes all project data.

## Install the update

Close Lacus. Copy the contents of the ZIP's `Lacus_Mbes_Studio` folder over your existing application folder. Retain `.venv`, `sample_project` and every survey/checker workspace. Do not replace or delete project folders. This update does not include an installer or signed executable.

Start the first tool using **Start_Swath_Checker.cmd**. Alternatively, run from the application folder in PowerShell:

```powershell
.\.venv\Scripts\python.exe .\swath_checker.py
```

Start the main tool as before with **Start_Lacus.cmd**, **Start_Lacus_Software.cmd**, or:

```powershell
.\.venv\Scripts\python.exe .\app.py
```

## First tool: check all swath geometry

1. Choose **Load LAS / FAU…** and select all input files. LAS, LAZ and the supported FAU/FU2 variants are available.
2. Enter the projected map CRS in metres and choose a coverage cell size (default 2 m). Smaller coverage cells trace finer gaps but cost more indexing time and disk space.
3. Choose a checker workspace. It stores occupied coverage cells and source metadata in SQLite, plus `geometry_scan.json`; it does not copy soundings or build the main application's raw/LOD cache.
4. Review source coordinates in the first import dialog. **Apply this CRS and import settings to all subsequent files in this import** avoids repeated entry. Conflicting embedded CRS metadata returns for review. Headerless FAU needs an explicit byte order and Z convention.
5. Confirm swath grouping. A file may be one line when you explicitly confirm that, or LAS can be split by `point_source_id`. A missing line identifier is not inferred from timestamps or filenames.
6. Inspect the map. Coloured coverage outlines and optional labels identify each swath. Click an outline or list row to inspect its name, extents and source path; WGS84 display is available. Pan/zoom and **Fit all** support position checks.
7. Choose **Export polygon shapefiles…** and an empty output folder. The tool writes an individual shapefile for every swath and a combined `all_swaths.shp` with one multipart polygon feature per swath. Retain every `.shp`, `.shx`, `.dbf`, `.prj` and `.cpg` file together. UTF-8 names and the output CRS accompany the geometry. Full source paths remain in the JSON report because DBF text fields have length limits.

Polygons follow **occupied cells**, retaining holes and disconnected parts; a convex hull is not used. They are approximate coverage footprints at the declared cell size, not exact beam-footprint boundaries. They do not bridge unsupported gaps or establish that a CRS assignment is correct. Reopening a workspace reuses completed source scans after checking file size, modification time and import settings. Changing CRS or coverage resolution requires a different workspace. No cryptographic source identity is claimed for this lightweight cache.

Geometry scanning reads original files once in bounded chunks. It remains off the GUI thread, supports cancellation and reports malformed/failed files. Completed sources are retained; incomplete sources are rescanned on retry. Polygonisation has an explicit 32-million-pixel mask and two-million-vertex cap per swath; choose coarser coverage cells when necessary. No survey-scale throughput is promised without measurements on that survey.

## Main tool: map actual sonar attributes

Open/import your processing project, confirm line identities, then choose **Sonar attributes**. Existing source snapshots preserve LAS extra dimensions even when the old raw cache did not expose them. The new mapping creates a disk-backed, source-record-indexed attribute sidecar; it does not alter original files or change raw-cache layout.

| Required quantity | LAS mapping | FAU support | Units |
| --- | --- | --- | --- |
| Signed beam angle | Explicit original dimension, e.g. `beam_angle` | Documented FAU v1 angle | Degrees, with an explicit LAS multiplier |
| Signed across-track distance | Explicit original dimension, e.g. `across_track` | Not reconstructed from FAU XYZ | Metres, with an explicit LAS multiplier |
| Along-track coordinate | Explicit `ping_id`, timestamp or other verified dimension | Stored timestamp | Ping number or seconds, selected explicitly |
| Swath/line ID | Imported project group, optionally split by `point_source_id` | Confirmed source group | Stable project ID |

Dimension names provide suggestions for review, not proof of units or semantics. LAS `scan_angle` is **not** automatically treated as the acoustic beam angle. Map it only if the producer's documentation establishes that interpretation. **Apply this mapping to all LAS swaths with the same dimensions** avoids repetitive setup. FU2 is not assigned a beam angle because its corresponding field has different semantics.

Angle-based matching needs beam angle. Distance-based matching needs signed across-track distance; angle cutoff and weighted gridding additionally need beam angles. If a required field is absent or invalid, the operation explains what is missing. Disable angle-dependent options when appropriate, or retain the existing bias/plane models. GPS time and beam geometry are not invented from XYZ. Advanced windows require an actual mapped along-track coordinate.

## Quadratic matching

Choose **Adjust swaths → quadratic swath matching**. Defaults are a ±65° outer-beam cutoff, angle coordinate, a fixed reference, 1 m matching cells and beam-weighted gridding with exponent 4. The dialog also exposes reference line, cutoff, matching-cell size, plane-roughness limit, maximum correction and validation tolerance.

For each line, the additive elevation correction is:

\[
C_i(u)=a_i u^2+b_i u+c_i.
\]

Here `u` is the signed beam angle in degrees or signed across-track distance in metres. Positive correction increases elevation (reduces depth); coefficients for upward-bent edges normally have a negative quadratic term. Units are printed in the QC coefficient table. No polynomial of degree above two is available.

The pipeline:

1. Reads accepted original soundings in bounded spatial tiles and applies the optional angle cutoff reversibly.
2. Identifies common XY matching cells across distinct survey lines. It compares local plane heights at the **same XY cell centre**, avoiding spurious height differences from unequal point centroids on sloping terrain. Plane count, scatter, slope and user exclusion masks select reliable patches. The same local evaluation operator is applied to the polynomial basis.
3. Builds equations **only from inter-line height differences**: `d_ij + C_i - C_j = 0`. Bottom elevations are not fitted with an across-track polynomial. Inner/outer complementary observations receive extra weight; every supported line pair enters the global solve.
4. Solves all free coefficients simultaneously using sparse LSMR and Huber IRLS. Per-pair budgets, deterministic spatial sampling and bounded observation counts constrain working memory. The reference line has `a=b=c=0`. Each disconnected component receives its own reference; relative heights between disconnected components remain unknown. Choose the most trustworthy line as reference: an empirical reference can itself contain errors.
5. Checks rank/conditioning, robust convergence, maximum correction magnitude and pairwise spatial-holdout degradation. Unsupported quadratic geometry is blocked rather than stabilised by an unrestricted warp. The existing bias and planar models remain available for simpler cases. This release caps dense identifiability analysis at 2,048 free coefficients.
6. Stores a reviewable candidate with parameters, source mappings, validation, exclusions, provenance and warnings. **Apply preview** is still required to activate it; **Restore original** removes activation. Original source points and dimensions remain unchanged. Contacts are flagged for review and can be recalculated against the accepted model.

The reported safe-to-apply flag indicates that these safeguards passed, not that absolute hydrographic accuracy or complete seam removal has been proved. Discrepancies exceeding the chosen tolerance remain visible in the report. Common-mode bottom deformation cannot be recovered from overlap residuals alone.

### Advanced along-track windows

Enable **Advanced: varying coefficients along mapped ping/time**. Enter a window length in **the mapped units**: 200 means 200 ping numbers for a ping coordinate, or 200 seconds for a timestamp. Do not interchange those quantities. Coefficient knots have 50% window overlap; degree-two corrections interpolate **linearly** along-track. All line/window coefficients are solved simultaneously with first-difference regularisation. No cubic overshoot is introduced.

Matching cells use their mean along-track coordinate for window interpolation. Choose windows much longer than the time span of an individual matching cell. This is an empirical approximation, not a thermocline inversion. Regularisation supports weak intervals, so inspect transitions and references carefully. Very short windows or inadequate overlaps can exceed the parameter cap or fail identifiability. No missing ping/time sequence is reconstructed.

## Object-preserving products and QC

The accepted model is evaluated on **each accepted sounding's own sonar coordinate**. XY, stable observation identity and original attributes are preserved. Cut-off and rejected beams remain in the raw cache; point-cloud export retains them with a withheld flag and their original elevation. Fitting exclusions do not remove observations from the corrected product.

With beam weighting enabled, each output cell uses:

\[
z_{cell}=\frac{\sum_k \cos^n(\theta_k)\,[z_k+C_{line(k)}(u_k)]}{\sum_k\cos^n(\theta_k)},\qquad n=4\text{ by default}.
\]

Only soundings **inside the same output cell** contribute. No neighbouring-cell spatial smoothing, seam blending, object filtering or gap filling is applied. The raw and corrected QC rasters use the same cutoff and weights so changes can be attributed to the corrections. Original observations are used for corrected raster preparation, not an approximate correction of cached cell centroids. This first preparation may take longer than an uncorrected cached-LOD view.

A low-order correction and robust loss reduce the risk of object distortion; they do not mathematically guarantee preservation of every archaeological feature. Any raster mean can dilute a target smaller than its pixel. Select pixels from target size and density, inspect piles/wrecks in original-point 3D and profiles, and use estimation exclusions for important objects. Full-resolution original observations remain accessible. Intentionally unresolved objects/outliers are not silently removed.

The **Swath matching QC** dialog opens after fitting and can be reopened using **Leveling QC**:

- Per-line interactive scatter plots show inter-line residuals before/after. A separate fit plot overlays the degree-two correction on required corrections after accounting for the neighbouring line's fitted correction. This distinction prevents a misleading comparison of a one-line curve with a two-line residual.
- Select a line and, in advanced mode, move the along-track slider. Training and spatial-holdout points are distinguished. Plot dots are a labelled diagnostic subset; numerical metrics use the retained estimation/holdout sample.
- A coefficient table lists `(a,b,c)` for every line and window, coordinate units and fixed references. Global spatial-holdout RMS and MAE appear above the plots; the JSON report retains per-pair training/holdout RMS, MAE, median, NMAD and P95.
- The main app switches to **Before / after → Hillshade**. Change to **Slope**, relief or bathymetry for linked comparisons, then inspect original points/profiles at full resolution.

**Gap-free** means no unnecessary inter-line seams where observations support coverage. Real coverage gaps remain NoData. If desired, the existing one-band visualisation export provides explicitly labelled, distance-bounded interpolation as a separate derived product. Interpolation cannot create observations or guaranteed archaeological detail. LAS/LAZ, weighted bathymetry/QA GeoTIFF and single-band style exports evaluate the accepted/displayed correction state according to their documented export rules.

## Reproducibility and measured checks

Run from the application folder:

```powershell
.\.venv\Scripts\python.exe -m lacus check-swaths D:\survey\line01.las D:\survey\line02.fau --crs EPSG:32633 --workspace D:\tests\geometry --output D:\tests\polygons
.\.venv\Scripts\python.exe -m lacus level D:\Mondsee_project --beam-angle beam_angle --along-track ping_id --along-kind ping --reference 1
.\.venv\Scripts\python.exe -m lacus level D:\Mondsee_project --window-size 200
.\.venv\Scripts\python.exe -m lacus level-demo D:\tests\quadratic_demo
.\.venv\Scripts\python.exe scripts\benchmark_leveling.py D:\tests\quadratic_benchmark --output D:\tests\quadratic_benchmark.json
.\.venv\Scripts\python.exe -m pytest -q
```

CRS, dimension names and reference IDs above are examples, not a statement about your files. CLI matching saves a candidate; activation needs explicit `--activate`. GUI matching provides the richer inspection workflow. For distance-only data, select `--coordinate across --across-track YOUR_FIELD --beam-cutoff 0 --no-weighted-grid`. Existing mappings are retained when dimension flags are omitted.

The bundled `benchmark_0_3.json` records a **small synthetic** case: three overlapping lines, 92,160 soundings at 0.25 m spacing, a natural slope, known quadratic errors, random noise/outliers, a 0.70 m pile and a 0.40 m wreck-like rectangle. With spatial holdout, RMS reduced from 0.24357 m to 0.00052 m; recovered pile/wreck relief was 0.69986/0.40002 m. These are fixture results, not predictions of real-sonar accuracy. All 53 automated tests passed. The test record also covers varying coefficients, rank failure, angle filtering, weighted means, original-attribute export, contact recalculation, coverage holes, malformed inputs, reuse/cancellation and the new Qt surfaces. Individual and combined shapefiles were additionally opened with independent PyShp 2.3.1 (used for validation only; not an application dependency).

Native Windows/OpenGL, representative real LAS/FAU attributes, a 330-swath quadratic network and full Mondsee performance remain unvalidated here. The Windows build script now builds both application entry points, but a clean Windows build/runtime has not been executed in this Linux environment.

## Primary implementation references

- [Danish Geodata Agency: FAU format and open specification](https://eng.gst.dk/danish-hydrographic-office/hydrographic-surveying/the-fau-format)
- [ESRI Shapefile Technical Description](https://www.esri.com/content/dam/esrisites/sitecore-archive/Files/Pdfs/library/whitepapers/pdfs/shapefile.pdf)
- [SciPy LSMR documentation](https://docs.scipy.org/doc/scipy/reference/generated/scipy.sparse.linalg.lsmr.html)

The existing OPALS assessment remains applicable; this empirical degree-two backend does not depend on OPALS or reinterpret its ALS or laser-refraction sensor models as MBES corrections.
