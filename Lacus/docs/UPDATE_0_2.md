# Lacus 0.2 — import, viewing and GeoTIFF update

This update uses the existing project format. Copy the new application files into the existing application folder, preserving `.venv` and your survey-project folders. The update archive intentionally excludes project data, so extracting it over the application does not replace an existing `sample_project` that you may have extended with real data. To create another synthetic project, use **Synthetic demo** in the app.

The `lazrs==0.8.0` installation correction remains included. No additional Python dependencies are required for these features.

## Batch CRS

Select multiple files with **Import sources**. In the first file's dialog enter its source CRS and tick **Apply this CRS and import settings to all subsequent files in this import**. The remaining files use those settings without another dialog when their metadata are missing or consistent. Conflicting embedded CRS information is shown for review rather than silently overwritten. The checkbox applies to this import operation only; it does not change later independent imports.

The shared settings include Z convention/offset, source grouping and the explicit swath-identity confirmation shown in that dialog. Only apply them to files from the corresponding survey setup.

## Bathymetry & quality: 2D and 3D

The view selector offers **2D map**, **3D data**, and **2D original points**. The last option is an orthographic top view of the actual point cloud, with north up and east right. **3D orbit** and **Top view** switch the point viewers directly. Mouse dragging orbits in 3D and pans in the top view; the wheel zooms.

The existing map remains available as a raster. **Map pixels: auto overview** uses the cached overview; setting a positive pixel size in metres instead grids the original accepted observations at exactly that cell size. Use **Load visible area** after zooming to an inspection area. If a grid would exceed the memory limit, the app reports that instead of silently making the pixels coarser.

## Full original resolution

Choose **Full original resolution** and **Load visible area**. Every accepted original observation in that 2D-map inspection area is then loaded into both point viewers. Neither the 100,000-point query sample nor the software renderer's 50,000-point overview cap applies in this mode. The footer explicitly identifies full resolution and shows the actual observation count.

For a large lake, first select an inspection area in the **2D map**, then load it at full resolution and switch to 3D/top view. A request exceeding the configured memory planning budget is rejected with an instruction to reduce the area; it is not silently decimated. This provides full original detail within the loaded area, not an unlimited promise to keep an entire billion-point lake in RAM/GPU memory at once. Rejected observations remain preserved in the project but do not enter the accepted-data display.

## Shared visualisation styles

The **3D: match map** option follows the map style. The adjacent selector also allows independent point-cloud styles: bathymetry, shading, local relief, roughness, slope, curvature, density, swath coverage, overlap spread, height correction, source swath and available intensity/time/angle fields.

Bathymetry, intensity, correction, source ID, time and angle use the original point values. Grid-derived products use the grid shown in the map; their attribute resolution remains that grid's pixel size. Local-relief colours use each original point's height relative to the local background. Full point density does not turn a coarse slope/roughness grid into a finer attribute measurement. Missing attributes are shown as unavailable, not invented.

## One-band GeoTIFF with interpolation

Choose **Export → Current visualisation GeoTIFF (one band)**. The app asks for:

1. Output pixel size in metres; it no longer has to divide the project's tile size.
2. No interpolation, linear interpolation, or nearest interpolation.
3. A maximum fill distance in metres when interpolating.
4. Rendered style or numeric values, each occupying exactly one band.
5. The whole selected survey or the current inspection area.

**Rendered style** writes one indexed-colour band with an embedded palette matching the selected style/range. Its pixel values are colour indices, not metric bathymetry. **Numeric values** writes one Float32 band containing the selected quantity, such as elevation, slope or relief; it is intended for quantitative GIS work. Numeric Float32 GeoTIFFs do not carry a TIFF palette.

Missing pixels are filled only within the selected support distance. Linear interpolation is confined to the local convex hull of valid pixels and preserves measured cells. Categorical swath colours use nearest interpolation. Derived shading/slope/curvature are calculated after surface interpolation, with spatial halos around output blocks. Export uses original accepted observations at the requested resolution, not the coarse display image.

The export records interpolation, resolution, style, colour range, vertical reference and displayed correction state in its tags/provenance. If an unaccepted adjustment candidate is displayed, the visual export includes that displayed candidate and records it; this is a visual export, not automatic acceptance of a calibration. LAS/LAZ export continues to use the accepted active solution. The old three-band bathymetry/count/scatter export remains separately available as **Bathymetry + QA GeoTIFF**.

Interpolation creates derived raster values, not additional acoustic observations or an improvement in the original sonar footprint/resolution.

## Remove and restore swaths

Select one or more rows in the source list (Ctrl-click for several) and choose **Remove selected**. The selected sources leave the active project, its views and subsequent adjustment/export. Original source snapshots and cached observations are retained. **Restore…** returns a removed source to the active project. Removal/restoration clears active adjustment and flags contacts for review.

## Positioning overview

The **Swath overview** tab shows coloured approximate coverage footprints and source labels. Click a footprint to select its source, or use **Zoom to selected line** to inspect its data. Toggle WGS84 longitude/latitude to check geographic location. **Open centre in OpenStreetMap (online)** opens the selected source centre in the normal browser when explicitly clicked; the in-app overview itself works offline.

Outlines are convex summaries of cached accepted coverage, not exact shorelines or proof of a correct CRS. Existing plausibility flags, source inspection and explicit projection-repair controls remain available.

## Validation

All 40 automated tests passed; the release test record is `upgrade_0_2_tests.xml`. Tests cover existing functionality plus batch CRS reuse/conflict handling, a single dialog for a multi-file batch, retention of more than 50,000 original points, full-resolution GUI loading, top-view/colour switching, fine-grid conservation of observations, interpolation bounds, one-band numeric/palette exports, arbitrary output pixel sizes and export-block continuity, reversible source removal and geographic footprint positions. An existing 0.1 project also opened successfully with all 270,000 original observations retained in both point viewers; the compatibility record is `upgrade_0_2_validation.json`.

The application and software-rendering path are tested in the supplied Linux/offscreen Qt environment. Native Windows/OpenGL acceptance and real Mondsee performance remain to be checked on the intended workstation/data; this update does not claim those tests have been run here.
