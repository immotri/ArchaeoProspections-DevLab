# Lacus MBES Studio 0.6 — start here

**New code:** `app.py` and the `lacus/` folder in this archive. This is a source update with Windows launch/build scripts.

For an existing installation, close Lacus and copy these application files into your application folder, preserving `.venv` and every survey-project folder. Start `Start_Lacus.cmd`. If you have not installed 0.5's reporting packages, rerun `Install_Windows.cmd`; it reuses your environment. No survey-data reimport is needed just to update the application.

For a first installation, install a supported Python x64 runtime (the setup script uses Python 3.12), run `Install_Windows.cmd` once, then `Start_Lacus.cmd`.

The interface follows five stages:

1. **Check positions:** review a complete batch before copying/indexing it. State the actual source CRS and explicitly override wrong stored labels when justified.
2. **Explore maps:** raster maps use all contributing soundings. Zoom for detail, choose the map style and prepare reusable tiles for frequent inspection.
3. **Match swaths:** estimate, inspect before/after maps and A–B sections, then accept a justified correction.
4. **Review targets:** search maps at a stated resolution, review the side list and resolve contacts against original observations.
5. **Export and report:** choose pixel size, product and extent in one form; export maps/models, contact layers or a PDF processing report.

For a geometry-only initial scan and per-swath shapefiles, start `Start_Swath_Checker.cmd`. The checker uses the same batch coordinate review and a reusable coverage workspace.

Read **[the 0.6 workflow and review guide](docs/UPDATE_0_6.md)** for the controls, recommended sequence, exact benchmark and remaining validation. Synthetic interface illustrations are in `docs/workspace_0_6.png`, `docs/coordinate_review_0_6.png` and `docs/export_0_6.png`.

Source and synthetic checks were run on Linux/offscreen Qt. A clean native Windows installation/GPU check and acceptance against the actual high-density Mondsee survey remain outstanding. Use `Start_Lacus_Software.cmd` for the optional software-rendering path.
