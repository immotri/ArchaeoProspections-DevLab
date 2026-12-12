# Working with a survey

## First project

Use **New project** and an empty, writable folder with ample space. Choose a projected horizontal CRS whose units are metres and state the actual vertical reference. An explicit `UNKNOWN` reference is allowed for exploratory work and stays visible; it is not silently converted to a known datum.

The app stores a verbatim copy of each input plus a 50-byte canonical cache per observation, tile summaries, reports and contact images. For LAS/LAZ this may substantially exceed input size. The import performs an initial disk-space check; leave extra headroom for summaries/exports. The input file is never edited.

Use **Import sources**. The import dialog reports point count, available dimensions and coordinate metadata. Confirm the source CRS or explicitly override a wrong label and state the supporting evidence. Select `down` for positive depths where appropriate; `auto` accepts the documented FAU depth label, while LAS defaults to its stored Z orientation. Horizontal reprojection uses the explicitly identified source and project CRS. Vertical offsets/sign changes are recorded separately and are not a vertical datum transformation.

Select **Split by LAS point_source_id** only if those values actually identify your survey lines. Otherwise explicitly confirm each file/group's meaning. Unconfirmed groups can be viewed; they cannot be used in adjustment.

For headerless FAU choose byte order, source CRS and Z convention explicitly. The app does not guess these. FU2's historical field semantics differ from FAU v1; choose the correct interpretation and verify it against the generating software.

## Explore and diagnose

Checkboxes control visible sources. **Isolate** shows the selected line; **All** restores visibility. The inspector reports source identity, vertical reference and candidate relative correction.

Select a quality layer above the map. **Fit survey** renders visible sources at a bounded resolution; **Inspect visible region** regenerates that region and its 3D sample. Panning itself does not automatically stream a new cloud; use that button after navigating to another area. The plot title reports display-cell resolution and colour range. Raw/adjusted comparison panes share the same range and pan/zoom axes.

The 3D view uses actual source observations sampled within the display budget. Drag to orbit, wheel to zoom, choose elevation/swath colour, and change `Z ×` for vertical exaggeration. In software mode the viewer caps itself at 50,000 points for responsiveness; analysis/export retain original resolution. Higher density does not imply a smaller acoustic footprint.

In **Profile: two clicks** mode, click the start and end in the map. The section uses a 1 m corridor and colours soundings by contributing swath. It is a capped original-observation sample; a narrow ROI can be inspected separately at full available density.

## Correct a projection issue

Isolate the source, choose **Inspect / repair coordinates**, and use metadata/control evidence to specify the correct source reference and operation. Preview transformed coordinate ranges. Repair replaces all current groups derived from that source, retains the previous geometry for history, clears active adjustment, and flags contacts for recalculation/review. A coordinate operation should be based on reference information; an overlap improvement does not prove the CRS.

Unsupported/missing accurate horizontal transformation grids cause a clear failure. Full vertical grid transformations are outside 0.1; use an appropriate verified external geodetic workflow if they are needed.

## Adjust overlapping lines

Start with **bias**. Use **plane** only if data and independent validation support an empirical height trend; it is not an estimated roll/pitch calibration. The default fixed reference is the lowest-ID swath in each connected component; code/API users can supply reference IDs through `AdjustOptions.anchor_ids`.

In **Exclude fit area: two clicks** mode draw a rectangle around objects or unstable surfaces that should not influence estimation. Exclusion affects estimation only; data remain available in the point store and products. New exclusions invalidate earlier candidates. Exclusion deletion/editing is not exposed in the 0.1 GUI; use a new project or the documented SQLite/API model if a mask was added in error.

The solver uses comparable local planes in overlapping cells, robust estimation, per-pair sampling budgets, and spatial block holdout. Review each seam as well as pooled metrics. Check disconnected components, excluded/weak overlaps, correction limits and requested P95 tolerance. Low relative scatter does not establish absolute height accuracy or relate disconnected blocks.

The checkmark **Adjusted / preview** changes the displayed candidate. **Apply preview** explicitly activates a candidate that passes safeguards. **Restore original** clears active corrections without changing source data. Export always uses the accepted active state. Contacts are resolved against that state; do not interpret their accepted-state elevations as an unaccepted candidate's final coordinates.

## Contacts and candidates

Choose **Pick contact** and click the map, double-click the 3D cloud, or click a displayed section observation. The app searches original-resolution records near the pick and shows alternatives from overlapping lines. Select the supporting observation and record interpretation, confidence, reviewer and notes. Dimensions/orientation are an explicit JSON object, for example `{"length_m": 4.8, "width_m": 0.6, "orientation_deg": 40}`. Metric measurement of an object's extent should be established from the source geometry; it is not inferred from that annotation alone.

The saved contact carries an observation ID, coordinates/reference, accepted solution ID and saved view. A screenshot is stored under `contact_images`. The contact table supports review, position recalculation and returning to a 24 m neighbourhood. Position recalculation retains the review flag until a human reviews the result.

**Find relief candidates** finds local high points in the displayed relief product. Set an interpretable threshold and inspect candidates against original observations. This is a bounded raster candidate aid; small objects below display resolution may be absent. A candidate is neither a confirmed object nor a cultural interpretation.

## Export and reproducibility

- **Selected swath LAS/LAZ:** source dimensions, original flags and ancillary attributes are preserved. Corrected XYZ and horizontal reference are explicit. FAU extra bytes retain ancillary values and rejected records remain withheld. Output quantisation follows chosen LAS scales and spans; no source precision is created.
- **Bathymetry GeoTIFF:** original accepted soundings, tiled BigTIFF and no interpolation. Choose mean, shoalest (maximum elevation) or deepest. Shoalest preserves upper object returns and also unrejected spikes; review quality before using it. Bands are elevation, count and empirical within-cell scatter. Empty cells are NoData.
- **Contacts:** GeoPackage (3D point geometry in project CRS), CSV (explicit coordinate/reference fields), or GeoJSON (WGS84 longitude/latitude; stored project elevation stays in properties because its datum may not be ellipsoidal).
- **Processing report:** a self-contained HTML report of project settings, source hashes, adjustment/holdout results, contacts and history. LAS/raster exports also get JSON provenance sidecars.

Existing output files are never silently overwritten. Imported project sources are embedded, so source-attribute export still works after the project moves. Completed imports are checkpoints; a cancelled source is restarted on retry. Only one writer may modify a project at a time. Cancellation takes effect at bounded processing boundaries; source copying and hashing are also cancellable.
