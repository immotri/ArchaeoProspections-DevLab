# Lacus 0.5 - PDF processing reports and contact catalogue

## Upgrade once

Close Lacus and copy this package's application files over your existing application folder, preserving `.venv` and all survey-project folders. This update adds **ReportLab and Pillow** for offline PDF generation. From the application folder in PowerShell run:

```powershell
.\.venv\Scripts\python.exe -m pip install reportlab==4.4.9 pillow==13.0.0
```

Alternatively, rerun `Install_Windows.cmd`; it reuses the existing environment and checks the complete dependency constraints. No Python reinstall or survey-data reimport is needed. If these packages are not installed yet, the existing application workflows still open and PDF export provides the installation command. First-time dependency installation needs network access; report generation subsequently works locally/offline. No Word, browser printing or external PDF application is required to create the report.

## Generate the PDF

Choose **Export > Processing report (PDF / HTML)** and save a `.pdf` file. The options dialog provides title, author, notes, report state, current inspection area, visualisation style, saved examples, the current A-B section, contact catalogue, historical pick screenshots, image pixel size and contact/context widths. HTML export remains available separately.

The default is the **accepted project state**. An available unaccepted candidate can be selected explicitly; every PDF page then carries **UNACCEPTED PREVIEW**. Original/raw data can also be selected. Creating a report never activates a correction, changes a contact, or modifies source observations.

The PDF contains:

- Project summary, horizontal CRS, vertical reference, source counts and a contact-marked survey overview.
- Shared-colour-range **before/after bathymetry**, model parameters and supported holdout RMS, MAE, NMAD and P95 statistics. Statistics absent from an older model are marked unavailable.
- A representative before/after inspection area. Choose the current area, or use the automatic overlap-scatter/density example; the automatic selection is explicitly illustrative, not a statistically representative sample.
- The current **A-B vertical section**, recomputed from original soundings in the selected report state, with a shared elevation scale and per-swath colours. No section averaging or smoothing is introduced.
- All saved report examples, preserving each example's historical correction state, captured images and checksums.
- Every picked contact, including contacts flagged for review and contacts whose source was removed or superseded.
- Complete source lineage, source SHA-256 values, import/coordinate settings, saved adjustment stages and per-swath/window coefficients.
- Every recorded processing-history event, including parameters, and a software/dependency inventory. New estimates and data exports are now recorded automatically for future reports.

The PDF is self-contained: its images are embedded. An accompanying **`.processing.json`** file contains the full machine-readable snapshot, models, metadata, contacts, history, figure checksums and final PDF checksum. Keep it with the PDF for reproducibility; opening the PDF does not require it.

## Save representative examples during interpretation

Zoom/load a useful inspection area, select the desired visualisation and choose **Export > Save current area as report example**. Give the example a title. Lacus saves both original and corrected images and, when available, the current section under `reports/examples/` in the project.

These are data illustrations, not cropped UI screenshots. Their bounds, pixel size, style, colour range, source hashes and correction parameters are stored with them. Future reports retain their original processing state, even after later corrections. Missing or altered saved images are reported explicitly. Examples are not silently regenerated using a different model.

## Contact pages: location, elevation, depth and images

Each contact page contains its stable ID, projected XY/CRS, transformed WGS84 location when available, stored pick elevation, report-state elevation, source swath/record, vertical reference, interpretation, confidence, review status, reviewer/date, dimensions/orientation as entered, and notes.

The report locates the original source record without editing the contact. A stored pick and its current report-state elevation can differ after correction; both values remain visible. Missing, removed, superseded or filtered source observations are labelled. If a contact cannot be verified, its stored location is retained and the images are explicitly described as surroundings at an unverified location, not a newly verified target.

Two new data views show the **contact close-up** and its **surrounding bottom**, with coordinate axes, north indicator, colour scale, pixel size and contact marker. The default widths are 12 m and 48 m. An original pick screenshot is additionally included on its own page when one was stored at contact creation; it is labelled historical because its displayed state may differ from the current report.

For **depth below the water surface**, enable that option and enter the water-surface elevation **in the same vertical reference as the project**, together with a reference/measurement note. Depth is calculated as `water-surface elevation - sounding elevation`. A zero value is appropriate only when zero genuinely represents that water surface in the project reference. If no water level is supplied, the report preserves elevation and labels water depth unknown. It never assumes that a geodetic elevation can simply be negated into water depth. A contact excluded by the selected cutoff is not assigned a fabricated current depth.

## Resolution, scale and processing boundaries

Report figures read original accepted observations in bounded regions and use explicit raster illustration pixels. Before images are unweighted/original; after images use the chosen correction, beam cutoff and gridding weights. Illustration pixels may be enlarged to satisfy the figure-memory plan; the actual pixel size is printed. This is a display product, not a change to analytical/source resolution. Gaps remain NoData; no interpolation is performed for the report. Full original-point sections retain their existing explicit memory limit.

The report runs in a background task and supports cancellation. Partial output is removed on cancellation/failure; existing PDFs are not overwritten. A very large contact catalogue naturally produces a large PDF; image work is limited per figure, while the PDF engine retains compressed document resources until saving.

Reports can describe only **recorded** processing. Older releases did not log every estimate or export; saved solver reports supplement those earlier histories. Operations performed in other programs or deleted processing records cannot be reconstructed. Input measurement uncertainty is not inferred from overlap scatter. Empirical swath matching remains distinct from acoustic recalibration and absolute hydrographic validation.

## Reproducible commands and example

```powershell
.\.venv\Scripts\python.exe -m lacus report D:\Mondsee_project D:\reports\processing.pdf --author "Your name"
.\.venv\Scripts\python.exe -m lacus report D:\Mondsee_project D:\reports\processing_depth.pdf --water-surface 480.125 --water-note "Measured water level in the project datum; replace this example value"
.\.venv\Scripts\python.exe scripts\make_report_example.py D:\tests\synthetic_report_project --pdf D:\reports\synthetic_example.pdf
.\.venv\Scripts\python.exe -m pytest -q
```

The water level above is an example only, not a measured Mondsee value. The bundled **Lacus_Example_Processing_Report.pdf** uses artificial swaths, known quadratic errors, a synthetic pile-like target and a rectangular target. It includes an actual GUI capture of that synthetic example and is not a report on real survey data.

All **65 automated tests passed**, including GUI cleanup after closing the window. The release validation records are `upgrade_0_5_tests.xml` and `upgrade_0_5_validation.json`. PDF tests check embedded images, full history/source/solver fields, accepted/preview labels, contact positions and depth arithmetic, unknown depth, missing/filtered observations, unchanged contact records, historical-image checksums, no-overwrite behaviour, cancellation cleanup and GUI export options. PDF pages are additionally rendered and reviewed visually.

The development environment is Linux/offscreen Qt. Windows-native installation/OpenGL and real Mondsee-scale acceptance remain to be validated. Windows packaging includes the new PDF engine, image codecs and font assets; source installation uses the tested pins in `requirements-tested.txt`.
