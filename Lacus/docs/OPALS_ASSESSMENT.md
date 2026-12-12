# OPALS feasibility assessment

Assessment date: 25 November 2026. **Documentation assessed; OPALS is not installed in the development environment. No OPALS runtime, memory, accuracy, or comparative performance result is claimed.** No OPALS binaries, licence files, or MATLAB Runtime are redistributed.

The current application uses a replaceable Python/numerical processing core: NumPy/SciPy, laspy/lazrs, pyproj/PROJ, rasterio/GDAL, and Qt. Vendor processing is isolated in `lacus/opals_backend.py` as explicit external-process calls. This avoids coupling the app's Python ABI to OPALS' bundled Python and allows the GUI to remain usable without a vendor licence. PDAL itself is not installed or invoked in this release.

## Evidence and recommendations

| Task | OPALS module | Required inputs / assumptions | MBES suitability | Necessary adaptation | Licence / runtime implications | Benchmark result | Alternative / decision |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Indexed storage | Import, Export, ODM | Coordinate geometry and supported attributes; tile sizing reflects actual density | Promising for large georeferenced point clouds | Verify FAU conversion, stable source IDs, every needed LAS extra field, rejected flags and extreme local density; measure import/storage overhead | OPALS licence appropriate to dataset; verify redistribution separately | Not run | Current tiled cache + immutable source snapshots; ODM remains a candidate backend |
| Overlap graph | Bounds, Overlap | Correctly georeferenced footprints | Useful geometric task | Preserve line identity; footprint intersection alone is insufficient evidence of usable bottom overlap | Check installed module/version | Not run | Current indexed tile intersections and local-surface support checks |
| Relative alignment | ICP | Initially approximately aligned clouds and sufficient surface geometry; point-to-plane metric | Strong candidate for an MBES trial | Explicitly select zShift or rigid as justified; freeze unsupported parameters; protect features; test simultaneous block solve and reference constraints | Documentation requires MATLAB Runtime; matching installation and licence needed | Not run | Current robust sparse global vertical/planar network; do not use OPALS default affine model blindly |
| Raster matching | LSM, GeorefApprox | Rasterized surfaces with recoverable texture/relief; affine model | Conditional; flat or repetitive bottom is weak | Constrain degrees of freedom, match scales and masks, hold out spatial patches; account for gridding's loss of 3D information | Confirm selected-version availability/dependencies | Not run | Current local-plane comparisons; evaluate against a constrained geometric registration baseline |
| Surfaces / statistics | Grid, Cell | Neighbourhood/interpolation or cell-statistic choices and valid coverage | Promising | Match horizontal grid origin, estimator, rejection mask, nodata and gap policy; compare feature heights as well as speed | Verify API/licence and output options | Not run | Current streaming mean/shoalest/deepest GeoTIFF products; vendor Cell adapter provided |
| Local geometry / visualisation | Normals, PointStats, GridFeature, Openness, Shade | Meaningful neighbourhood size and sufficient sampling | Promising | Select physical scales from beam footprint/density; account for gaps, seams, anisotropy and edge effects | Verify version and memory controls | Not run | NumPy/SciPy bounded-region relief, slope, roughness, curvature and shading are implemented; full OPALS openness/normals are future comparisons |
| Candidate segmentation | Segmentation | Local homogeneity; model depends on geometry | Conditional | Validate piles/wreck fragments, record thresholds, retain uncertain clusters and original observations | Verify module/licence | Not run | Current explainable local-relief candidates and manual contact review; no automatic archaeological classification |
| Terrain separation | RobFilter, TerrainFilter | Definitions of terrain and off-terrain fitted to airborne/topographic use | Risk of removing archaeological targets | Keep background-bottom and object layers separate; quantify deletion of small objects with synthetic and real controls | Verify module/licence | Not run | Original flags preserved; no automatic off-terrain removal in current app |
| Rigorous sensor adjustment | StripAdjust, DirectGeoref | Original laser-scanner observations, trajectories, mounting/calibration and compatible sensor equation | **Not directly applicable to arbitrary exported MBES points** | A sound MBES observation equation and actual travel-time/angle/navigation/calibration data would be needed; this is new sensor-model work | StripAdjust requires MATLAB Runtime; licence and adaptation rights require verification | Not run | Retain object-space relative alignment; use a hydrographic raw-data processing chain for physical recalibration |
| Refraction | Snellius | Raw laser bathymetry and optical air/water refraction geometry | **Not a substitute for acoustic ray tracing** | Requires a separate sound-speed profile / acoustic travel-time model for MBES | No direct MBES adoption recommended | Not run | Flag unresolved refraction signatures and request appropriate raw observations for reprocessing |

## Licensing and installation findings

TU Wien documents Windows and Unix installations and command-line, Python, and C++ access. Its published FAQ describes a demo limit of one million points for private noncommercial use and a licence requirement for other use. It also describes trial/student options. A University of Vienna project should confirm an appropriate project/institutional licence; academic affiliation does not itself establish unrestricted use or redistribution permission. Matching MATLAB Runtime is documented for ICP, StripAdjust and View. This assessment is informational; no licence has been obtained or tested.

The command below checks executable availability; it does not certify licensing, runtime readiness, or module-version compatibility:

```powershell
python -m lacus opals --root "C:\OPALS"
```

The optional adapter runs Import and Cell as separate timed processes:

```powershell
python -m lacus opals --root "C:\OPALS" --benchmark-las "D:\survey\representative.las" --output "D:\tests\opals_run_01"
```

Review the selected OPALS version's `-help` before running the adapter. Its command templates have not been validated against an installed OPALS executable. Failures and vendor diagnostics are surfaced; results are never silently replaced by the open backend.

## Reproducible comparison plan

1. Select the same real MBES observations for both backends: a flat overlap, a steep overlap, a cross-line, an object/pile area, and an uneven-density area. Record file checksums, point counts, source swath identities, CRS, vertical reference, rejection masks and installed versions.
2. Process 1 M, 10 M, and 100 M points, then the full intended survey when licences/hardware permit. Separate source conversion, indexing, neighbourhood preparation, processing, and final export. Record cold and warm runs and disk read/write volume.
3. For each backend record elapsed time, process-tree peak RAM, VRAM where applicable, index size, temporary space, output resolution and point/display budgets. Use the same machine, storage and comparable CPU/thread settings. Include conversion to ODM in end-to-end cost.
4. For registration use the same stable-bottom masks, reference lines, parameter bounds and spatial holdout patches. Compare bias/RMSE/NMAD/P95, weak/disconnected components, parameter identifiability and independent cross-lines/control. No backend is permitted unrestricted affine/nonrigid deformation simply to lower residuals.
5. Measure pile/wreck relative heights, dimensions, edge sharpness and retention against original observations. Compare density and nodata masks. An apparently smoother raster is not evidence of better bathymetric geometry.
6. Test the real Windows GPU/driver/installer environment independently. Retain vendor logs, all command arguments, licences/version details appropriate for disclosure and output checksums. Populate the "Benchmark result" column only after actual execution.

## Official references

- [OPALS modules](https://opals.geo.tuwien.ac.at/html/stable/ref_moduleTable.html)
- [Import and ODM tiling](https://opals.geo.tuwien.ac.at/html/stable/ModuleImport.html)
- [ICP: parameter models, datum fixing and prerequisites](https://opals.geo.tuwien.ac.at/html/stable/ModuleICP.html)
- [Grid: interpolation, tile processing and extrapolation](https://opals.geo.tuwien.ac.at/html/stable/ModuleGrid.html)
- [Cell](https://opals.geo.tuwien.ac.at/html/stable/ModuleCell.html)
- [StripAdjust: explicit ALS restriction](https://opals.geo.tuwien.ac.at/html/stable/ModuleStripAdjust.html)
- [Installation, APIs and MATLAB Runtime](https://opals.geo.tuwien.ac.at/html/stable/usr_install.html)
- [Licensing FAQ](https://opals.geo.tuwien.ac.at/html/stable/usr_faq.html)

The downloadable specification from the [Danish Geodata Agency FAU page](https://eng.gst.dk/danish-hydrographic-office/hydrographic-surveying/the-fau-format), version 1 of 18 November 2021, was retrieved and read for the implemented FAU parser. It is published under CC BY 4.0. Parser code is original; no vendor parser code is bundled.
