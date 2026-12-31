<!-- Sections between BEGIN/END GENERATED markers are produced by scripts — do not edit by hand. -->

# Third-Party Notices

This file lists third-party open-source software bundled into EpicStaff. It covers **production** npm dependencies of the Angular frontend (declared in `frontend/package.json`, resolved via `frontend/package-lock.json`), **main** Python dependencies of the backend microservices under `src/`, and the third-party model and data files that our Dockerfiles download.

Development-only dependencies (test runners, linters, build tooling) are out of scope — they are not shipped to users.

The EpicStaff project itself is licensed under the terms found in [LICENSE](./LICENSE.md). Nothing in this notices file modifies or supersedes that license.

---

<!-- BEGIN GENERATED: frontend -->

<!-- END GENERATED: frontend -->

<!-- BEGIN GENERATED: backend -->

<!-- END GENERATED: backend -->

---

## How to refresh this file

Each half of this file is regenerated independently. A frontend dependency change does not need the Python toolchain, and a backend change does not need Node.

### Frontend (npm)

Whenever frontend production dependencies change (additions, version bumps, removals in `frontend/package.json`):

```powershell
cd frontend
npm install
node scripts/generate-third-party-notices.mjs
```

The generator reads the production tree from `package-lock.json` and each installed package's own `package.json`; it downloads and runs no third-party tool. It stops, naming the package, when a licence is missing, not an SPDX expression, or uses an identifier outside `scripts/license-policy.json`. It rewrites ONLY the `frontend` region of this file.

### What the frontend refresh covers

- Walks every package reachable from `frontend/package.json` `dependencies` (not `devDependencies`) via `npm` resolution.
- Reads each package's SPDX license identifier from its installed `package.json` and the verbatim text from its shipped LICENSE / COPYING / NOTICE file when present.
- Sorts entries alphabetically and groups them by SPDX identifier in the summary table.

### Backend (Python)

Whenever a backend dependency changes: any `src/<service>/pyproject.toml` / `uv.lock`, or `src/sandbox_new/system-venv-requirements/*.txt` / `src/sandbox_new/predefined-requirements.txt` (the lockfiles whose wheels ship in the sandbox image). Also when a Dockerfile starts to download another model or data file, or changes a pinned one: first change `DATA_FILES` in the script (licence texts are in `scripts/data-file-licenses/`):

```bash
python scripts/generate-python-notices.py
```

**Run it on Linux**, the platform CI and the shipped images use. The output depends on the platform it runs on: the script records what is actually installed in each service's venv, so on Windows Linux-only packages (such as `uvloop`) drop out, Windows-only ones appear, and a wheel whose metadata lists its files with Windows-style paths can lose its licence text. `--check` compares only the lockfile hashes and the model and data files section, so it does not catch a file generated on Windows. On Windows, run it in WSL or a Linux container against a separate copy of the repository, not your working tree: the script syncs every `src/*/.venv` and would replace your Windows venvs.

Stdlib only. For each service it syncs `src/<service>/.venv` from the lockfile (dev and test groups excluded), installs `pip-licenses` into it for the scan and removes it afterwards. Each sandbox requirements lockfile is installed into a throwaway venv in a temporary directory and scanned the same way. Every LGPL or MPL package gets a **Source** link, looked up on PyPI. When a wheel ships no licence file, or an Apache-2.0 wheel ships no NOTICE file, the text is taken from the source distribution of that exact version on PyPI, or else from the code repository at that version's tag; the entry then says where its text came from. So the run needs network access. `uv` must be on `PATH`. It stops without writing when a service or lockfile cannot be scanned, when an LGPL or MPL package has no source location, when a licence text is found neither in the wheel, the source distribution nor the repository tag, or when a lookup fails with anything but "not found". A missing NOTICE file is not an error. It rewrites ONLY the `backend` region of this file.

### Licence policy

After regenerating either half, run `node scripts/check-licenses.mjs`. It checks every package listed in this file against `scripts/license-policy.json` and names each one whose licence we may not ship; a pull request that fails it cannot merge, and a daily run on `main` (`.github/workflows/license-scan.yml`) emails the team when it finds one. A Python package whose metadata names no clear SPDX licence is pinned in `SPDX_OVERRIDES` in `scripts/generate-python-notices.py` after reading the licence text it ships.

## Manual overrides applied

- The EpicStaff frontend project itself (`epicstaff-frontend`) is filtered out of the npm list — this notices file only covers third-party code.
- Vendored code (copied into the repository rather than installed) is maintained by hand in the frontend generator, under `## Vendored code`. The backend vendors no code; if it ever does, its section belongs in `scripts/generate-python-notices.py`.
