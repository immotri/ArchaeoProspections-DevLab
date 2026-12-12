# Installation dependency fix — 26 November 2026

The original constraints file incorrectly combined `laspy==2.7.0` with `lazrs==0.9.0`. The published `laspy[lazrs]` 2.7.0 metadata requires `lazrs>=0.8.0,<0.9.0`.

The corrected constraint is **`lazrs==0.8.0`**. Keep `laspy==2.7.0`.

For an already extracted copy, edit that one line in `requirements-tested.txt`, save, and rerun `Install_Windows.cmd`. There is no need to delete a project, source data, or the existing virtual environment. pip will select the compatible backend version from the corrected constraint.

The setup script now runs `pip check` after installation. The Windows CI workflow installs using the same constraints as the Windows setup script, so future dependency-conflict failures can be detected by CI instead of being bypassed by an unconstrained install.

Published release metadata used to diagnose this conflict: https://pypi.org/pypi/laspy/2.7.0/json . The `lazrs` 0.8.0 release includes a CPython 3.12 Windows x64 wheel: https://pypi.org/project/lazrs/0.8.0/ .

The original functional test results used a preinstalled development environment. They did not establish that the original constraints could resolve in a fresh installation. Dependency-resolution and clean-environment checks for this fix are recorded in the accompanying installation validation file; native Windows execution remains a separate validation item.
