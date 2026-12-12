# Lacus 0.4 — linked A–B sections and before/after QC

This update adds a visible, shared section line and paired vertical sections. Existing geometry-checker, matching, import and export workflows remain available. No application dependencies or project schema changes are needed. The update ZIP excludes project data; copy its application files into your existing application folder while retaining `.venv` and all survey-project folders.

## Draw the section

1. Select **Profile: two clicks** in the main view's interaction selector.
2. Click the start **A** in the bathymetry map. A appears in all three maps. Moving the pointer previews the line.
3. Click endpoint **B**. You may place this point in the bathymetry map or either **Before / after** map. The yellow A–B line and endpoint labels remain visible in the bathymetry, original and corrected maps.
4. The bottom **Section QC • before / after** frame opens with two vertical sections. Each swath keeps the same colour on both sides. Horizontal distance runs from A towards B; both panels share horizontal and vertical scales, with elevation in metres, Z up. Section heights are not vertically exaggerated.

Drag the horizontal divider above the QC frame upwards to enlarge the sections. The **Leveling QC** dialog also has a **Vertical section • before / after** tab; it shows the same drawn section and updates with the main frame. When a section is already available, this tab opens directly.

The line remains when changing visualisation style, map tab, visibility or correction state. **Clear section** removes it from every map and clears the section panels. Starting a new two-point section replaces the previous section. Changing interaction mode while choosing the second point cancels the incomplete section. Opening another project clears the previous project's section. Sections are session view state; they are not saved as a permanent project feature.

## Before and after

**Before** shows the original accepted soundings inside the A–B corridor, before the displayed swath correction and its optional outer-beam cutoff. Original importer rejection flags remain respected.

**After** shows those same source observations after the displayed correction, retaining only observations passing its beam cutoff. A cutoff does not silently remove points from the before panel. Counts state how many soundings remain on each side. The same source ID and original record index link each before/after observation. If **Adjusted / preview** is off, or there is no active/preview solution, the after panel is explicitly labelled as original/no correction displayed.

The section uses **every original accepted sounding in its corridor**, independent of map LOD, raster pixels and the overview point sample. There is no gridding, beam averaging, smoothing or interpolation in a section. A configurable memory/display planning limit rejects an oversized section rather than silently decimating it; reduce corridor width, shorten the line or select fewer swaths. A wide corridor combines lateral relief into a vertical section, so use a narrow corridor to inspect fine swath mismatches.

Use **Section corridor width** (default 1 m) to control inclusion distance. The section refreshes when width, checked swaths or the displayed correction/filter state changes. **Refresh section** repeats extraction on demand. Updates use background workers. Results from superseded section requests are discarded so they cannot replace a newer line or correction state.

Point hovering identifies source swath, distance, elevation and original source record. Clicking a sounding resolves contact creation against that exact source/record in the accepted project state; viewing an unaccepted correction preview does not accept it.

## Swath matching QC dialog

**Leveling QC** retains its existing residual plots and coefficient table in **Residuals & coefficients**. Its new **Vertical section • before / after** tab displays the same drawn section and updates while the dialog is open. Draw A–B in the main window first; the tab provides instructions when no section is selected. Width and line endpoints are controlled in the main window.

## Validation

The release record is `upgrade_0_4_tests.xml`. Tests cover paired source identity and known corrections, more than 100,000 original section observations without the old sampling cap, reversed endpoint distance, corridor width, explicit memory limits, empty selection, malformed geometry, cancellation, raw/corrected beam-cutoff counts, point tooltips and stable source picking. GUI tests draw across map windows, verify the A–B overlay on all maps, switch styles/correction states, refresh width, clear overlays and open the same section in the matching QC dialog.

All 59 automated tests passed, including six new section checks. The Qt software-rendering path is exercised on Linux/offscreen Qt. Native Windows/OpenGL and real Mondsee processing remain unvalidated in this environment. This update makes no new survey-scale performance claim.
