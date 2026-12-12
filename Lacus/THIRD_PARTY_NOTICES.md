# Dependency and format notices

This source distribution contains application code and generated synthetic data, not bundled vendor processing binaries. Installation obtains dependencies separately. Inspect the exact installed package licences and bundled sublibraries before preparing a binary distribution; this inventory is a starting record, not an assertion of universal redistribution permission.

| Dependency | Role | Published/installed licence family |
| --- | --- | --- |
| NumPy | Chunked/vectorised numerical processing | BSD-3-Clause plus included third-party notices |
| SciPy | Sparse/robust solves, numerical analysis and image operations | BSD-3-Clause plus included numerical-library notices |
| laspy | LAS/LAZ metadata and record I/O | BSD-2-Clause |
| lazrs | LAZ compression backend | MIT |
| pyproj / PROJ | Horizontal CRS operations | MIT; preserve PROJ/data notices as applicable |
| rasterio / GDAL | Tiled geospatial raster I/O | rasterio BSD-3-Clause; GDAL permissive licences with dependency notices |
| PySide6 / Qt / shiboken6 | Desktop GUI | LGPL/GPL/commercial options; Qt module and binary-distribution obligations require review |
| pyqtgraph | Plots, linked maps, profiles and optional GL UI | MIT |
| PyOpenGL | Optional OpenGL bindings | BSD-style; inspect installed distribution notices |
| psutil | Benchmark memory measurements | BSD-3-Clause |
| ReportLab | Offline PDF layout, text, tables and embedded figures | BSD-style; preserve its included licence and font notices |
| Pillow | Report illustrations and image encoding | MIT-CMU / included image-codec notices |
| Bitstream Vera (through ReportLab) | Embedded PDF text and figure labels | Bitstream Vera licence supplied with the ReportLab font assets |
| pypdf | Development-only PDF validation | BSD-3-Clause |
| pytest | Development validation | MIT |
| PyInstaller | Optional Windows packaging | GPL with its distribution exception; inspect exact version |
| OPALS | Optional external backend; **not bundled** | Proprietary TU Wien terms; appropriate licence and redistribution permission required |
| MATLAB Runtime | Prerequisite of some optional OPALS modules; **not bundled** | MathWorks terms |

Tested versions are recorded in `requirements-tested.txt`. A frozen distribution must include the applicable package/runtime licence texts, including library copies brought in by packaging tools. Application source licensing may be selected by its owner/institution before public redistribution; no institutional licence is asserted here.

FAU parser attribution: Danish Geodata Agency, **FAU Format Specifications, Version 1, 18 November 2021**, published under **Creative Commons CC BY 4.0**. [Official source page](https://eng.gst.dk/danish-hydrographic-office/hydrographic-surveying/the-fau-format). The source is credited for format definitions and semantics; the parser implementation is original. The generated fixture files are synthetic and do not represent surveyed cultural heritage.
