# ArchaeoProspections DevLab

Independent, mobile-friendly research software project directory. The catalogue currently contains five projects covering GPR simulation, GPR attributes, sediment sonar visualisation, survey positioning and multibeam bathymetry processing. Application screenshots are shown where available; the ArchaeoSLAM illustration is conceptual.

## Publish on GitHub Pages

1. Create a public repository named `ArchaeoProspections-DevLab` on GitHub (under your personal account or a future shared organization).
2. Upload `index.html` and this README to its `main` branch.
3. In repository Settings → Pages → Build and deployment, choose **Deploy from a branch**, `main`, `/ (root)`, then Save.
4. Open the published URL displayed by GitHub Pages. Under `immotri`, the expected URL is `https://immotri.github.io/ArchaeoProspections-DevLab/`.

## Add or update a project

Edit the `projects` array near the end of `index.html` and copy an existing object. Set its name, category, area, version/status, developer, profile (optional), description, features, note, links and optional schematic art key. Projects may be hosted by any developer. The category buttons and project count update automatically. Use `art:''` for a neutral category panel. Check access and license terms, and include only material intended for public display.

No framework, build, backend, tracking or runtime AI is required. The site also opens locally in a normal browser. The submission-template copy button uses the browser clipboard where available and otherwise selects the text for manual copying.


## Lacus MBES Studio

Lacus 0.6 is published in [Lacus/](Lacus/), alongside the existing ArchaeoSLAM source. It is a Windows desktop Python source package for LAS/FAU import, coordinate checks, map-based bathymetry inspection, relative swath matching, target/contact review and GIS/PDF exports.

- [Download Lacus 0.6 source ZIP](https://github.com/immotri/ArchaeoProspections-DevLab/raw/refs/heads/main/Lacus/Lacus_Mbes_Studio_0_6_Source.zip)
- [Installation/start instructions](Lacus/START_HERE.md)
- [Workflow and review guide](Lacus/docs/UPDATE_0_6.md)
- [Publication status and validation limits](Lacus/PROJECT_STATUS.md)

Extract the ZIP, run `Install_Windows.cmd`, then `Start_Lacus.cmd`. A supported Python x64 runtime is required. This is source with Windows setup/build configuration; it is not a browser app or a prebuilt signed executable. The screenshots are synthetic and native Windows/real high-density survey acceptance remains outstanding.
