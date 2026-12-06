---
type: "Reference"
title: "Packaging and Release Process"
description: "How landrecords-card-reader is built and published: the src/ -> landrecords_card_reader setuptools package-dir mapping, the console-script entry point, and the publish.sh clean-tree/build/twine upload flow to PyPI or TestPyPI."
tags: ["packaging", "release", "setuptools", "pypi", "publishing", "cli"]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-06T13:55:39.127Z
sources:
  - id: openwiki-source-44556fe9d4e9f904fa84ea9e
    resource: repo://publish.sh
  - id: openwiki-source-05ccef8d4cf1698187f20464
    resource: repo://pyproject.toml
  - id: openwiki-source-11b9d806fcc6dd6e7747ed87
    resource: repo://src/main.py
  - id: openwiki-source-53d3ecb9906bf9d6b47598ef
    resource: repo://src/tests/conftest.py
  - id: openwiki-source-9bdb57410967d75a309acfa9
    resource: repo://src/tests/test_fixtures.py
generated: { by: "openwiki/0.9.0", at: "2026-12-06T13:55:39.127Z" }
---

# Packaging and Release Process

The distribution is named `landrecords-card-reader` and is built with plain setuptools driven entirely from [`pyproject.toml`](../../pyproject.toml) (`build-system` requires `setuptools>=68.0`, backend `setuptools.build_meta`). Releases are cut by [`publish.sh`](../../publish.sh), a short bash script that refuses to run on a dirty working tree, derives the version from `pyproject.toml`, builds sdist + wheel, validates them with `twine check`, and uploads to PyPI (or TestPyPI with `--test`).

## Package layout: `src/` maps onto the import name `landrecords_card_reader`

The source tree is *not* laid out as the conventional `src/landrecords_card_reader/` package directory. Instead, `pyproject.toml` remaps the repository directories to the installed package via `[tool.setuptools.package-dir]`:

```toml
[tool.setuptools]
packages = ["landrecords_card_reader", "landrecords_card_reader.tests"]

[tool.setuptools.package-dir]
"landrecords_card_reader" = "src"
"landrecords_card_reader.tests" = "src/tests"
```

The mapping in effect:

| Installed package | Repository directory |
|---|---|
| `landrecords_card_reader` | `src/` |
| `landrecords_card_reader.tests` | `src/tests/` |

Two consequences matter operationally:

1. **The tests ship inside the installed package.** `src/tests` (including `conftest.py`, `fixtures/`, and `extracted_images/`) is declared as the subpackage `landrecords_card_reader.tests`, so a `pip install` of the distribution carries the test suite and fixtures. This is deliberate: the integration tests use package-relative imports such as `from ..config import CARD_READER_LLM_BASE_URL` (see `src/tests/test_fixtures.py`), which only resolve when the tests live inside the installed package namespace.
2. **Renaming or moving `src/` or `src/tests/` requires editing two tables in `pyproject.toml`.** The package names live in `[tool.setuptools] packages` and the directory mapping lives in `[tool.setuptools.package-dir]`; changing one without the other produces a package that builds but installs the wrong modules (or fails to build). Any path refactor touching `src/` must update both.

Because the import name is `landrecords_card_reader` while the directory is `src`, editors and tools that infer package location from directory names will be confused; the `[tool.setuptools.package-dir]` block is the single source of truth for where the package lives.

## Console-script entry point

```toml
[project.scripts]
landrecords-card-reader = "landrecords_card_reader.main:main"
```

`pip install` therefore creates a `landrecords-card-reader` executable that calls `main()` in `src/main.py` (imported as `landrecords_card_reader.main`). That entry point is deliberately thin: it parses a positional `url` argument plus `-v/--verbose`, configures logging, seeds the pipeline state dict, and runs the three pipeline stages in sequence — `download_pdf`, `extract_pdf_and_photos`, `extract_data` (imported from `.nodes`) — then prints the extracted `property_data` as JSON. The runtime behavior of those stages is documented on the [architecture pages](../architecture/pipeline-overview.md); this page only owns the packaging wiring that exposes them as a CLI.

## The `publish.sh` release flow

Usage:

```bash
./publish.sh          # publish to PyPI
./publish.sh --test   # publish to TestPyPI
```

The script runs under `set -euo pipefail` and first `cd`s to its own directory so it can be invoked from anywhere. The sequence, in order:

```mermaid
flowchart TD
    A["parse --test flag"] --> B{"git status --porcelain empty?"}
    B -->|"dirty"| C["print error, exit 1"]
    B -->|"clean"| D["extract VERSION from pyproject.toml"]
    D --> E["pip install --upgrade build twine"]
    E --> F["rm -rf dist build ./*.egg-info"]
    F --> G["python -m build (sdist + wheel)"]
    G --> H["python -m twine check dist/*"]
    H --> I["python -m twine upload (PyPI or TestPyPI)"]
    I --> J["print manual git tag reminder"]
```

*Release flow in `publish.sh`: clean-tree gate, version extraction, build, twine check, upload, and the manual tagging reminder.*

Step by step:

1. **Clean-tree gate.** If `git status --porcelain` is non-empty, the script prints `Error: working tree has uncommitted changes. Commit or stash first.` to stderr and exits 1. Nothing is built or uploaded from an uncommitted state, so a published version always corresponds to a committed tree — but note this means you must commit the version bump *before* running the script.
2. **Version extraction.** The version is scraped from `pyproject.toml` with a grep/sed one-liner (`grep -E '^version = ' pyproject.toml | head -1 | sed ...`) and echoed. There is no version bump automation: you edit `version` under `[project]` yourself, and the same string is what setuptools embeds in the artifacts and what the script announces.
3. **Toolchain.** `python -m pip install --quiet --upgrade build twine` ensures both tools are present and current (the script header documents the same requirement plus the credentials note below).
4. **Clean build.** `rm -rf dist build ./*.egg-info` then `python -m build` produces a fresh sdist and wheel — no stale artifacts can leak into the upload.
5. **Validation.** `python -m twine check dist/*` verifies the metadata and long-description rendering before anything is uploaded; a failure here aborts before the network step because of `set -euo pipefail`.
6. **Upload.** `python -m twine upload "${REPO_ARGS[@]}" dist/*` where `REPO_ARGS` is `--repository testpypi` when `--test` was passed and empty otherwise (defaulting to PyPI). Credentials come from `~/.pypirc` or the `TWINE_USERNAME` / `TWINE_PASSWORD` environment variables; for token auth use `__token__` as the username and the PyPI API token as the password (per the script header).
7. **Manual tagging.** Tagging is *not* automated. On success the script only prints `Done. Tag this release with:  git tag v${VERSION} && git push origin v${VERSION}` — the maintainer runs that by hand after confirming the upload.

## Test invocation caveat: `testpaths` points at the installed package path

`[tool.pytest.ini_options]` in `pyproject.toml` sets:

```toml
testpaths = ["landrecords_card_reader/tests"]
```

That is the *installed package* path (`landrecords_card_reader.tests`), not the repository path `src/tests`. A bare `pytest` run in the repository relies on the same package-dir mapping used for building: the `landrecords_card_reader` package (and its `tests` subpackage) must be importable from the working tree — e.g. the project installed in editable mode — for test discovery to find anything. The rest of the pytest config assumes this setup too: `addopts = "-s"` is required so the LLM streaming output written via raw `sys.stderr.write` in `_stream_llm` reaches the terminal unbuffered, and `src/tests/conftest.py` promotes `src`, `landrecords_card_reader`, and related loggers to DEBUG. Before changing test invocation (for example, switching to `pytest src/tests` or a `src`-rooted layout), verify how discovery and the relative test imports behave, since both depend on the package-dir mapping described above.

## Checklist for a release

1. Bump `version` in `pyproject.toml` (`[project] version`).
2. Run the test suite against a live LLM server (see the [integration tests](../testing/integration-tests.md) page) and the [configuration](../configuration.md) page for required env vars.
3. Commit everything — `publish.sh` exits 1 on any uncommitted change.
4. `./publish.sh` (or `./publish.sh --test` first if you want a TestPyPI dry run).
5. After a successful upload, tag manually: `git tag v<version> && git push origin v<version>`.
