# Lacus MBES Studio — publication status

Version **0.6.0**, published to ArchaeoProspections DevLab on **12 December 2026**.

This directory contains the complete source package, documentation, tests, Windows setup/build scripts and synthetic examples. The original source ZIP is included as a convenient download. Its package manifest covers the original 0.6 distribution; this publication adds this status note and a Git ignore file.

## Run on Windows

1. Download and extract `Lacus_Mbes_Studio_0_6_Source.zip`.
2. Open the extracted `Lacus_Mbes_Studio` folder.
3. Run `Install_Windows.cmd`, then `Start_Lacus.cmd`.
4. Use `Start_Swath_Checker.cmd` for the separate geometry-only checker.

A supported Python x64 installation is required; the setup script uses Python 3.12. Existing users should preserve `.venv` and their survey-project folders when updating. Core processing runs locally and does not require an AI service or an AI subscription.

## Validation and limitations

The package retains its original release records: 77 tests passed on Linux/offscreen Qt and a reproducible synthetic 330-swath map-cache benchmark. Those are historical release results, not a new native Windows acceptance test. Native Windows installation/OpenGL, high-density real Mondsee performance and OPALS execution remain to be validated. The screenshots and bundled report use synthetic data.

No real survey soundings or project databases are included. This is a Windows desktop source prototype, not a browser application or a prebuilt signed executable. Build configuration is retained under `.github/workflows/windows.yml` inside this project; a workflow nested here is not an active root-level DevLab Actions workflow.

See [Start here](START_HERE.md), the [workflow/review guide](docs/UPDATE_0_6.md), the [OPALS assessment](docs/OPALS_ASSESSMENT.md) and [third-party notices](THIRD_PARTY_NOTICES.md).
