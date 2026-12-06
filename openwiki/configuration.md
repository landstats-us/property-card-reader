---
type: "Reference"
title: "Configuration and Runtime Requirements"
openwiki_generated: true
verified:
  - by: openwiki/0.9.0
    at: 2026-12-06T13:55:39.127Z
sources:
  - id: openwiki-source-5f5b95b3d6a215fa02ceb945
    resource: repo://.env.example
  - id: openwiki-source-05ccef8d4cf1698187f20464
    resource: repo://pyproject.toml
  - id: openwiki-source-15a20ab7b62c8d3ddaa0b753
    resource: repo://src/__init__.py
  - id: openwiki-source-d502c275990c6476221bf080
    resource: repo://src/config.py
  - id: openwiki-source-91eeb4c49f698320d444439b
    resource: repo://src/graph.py
  - id: openwiki-source-8c87414da5c5215f2db87ba8
    resource: repo://src/nodes.py
  - id: openwiki-source-53d3ecb9906bf9d6b47598ef
    resource: repo://src/tests/conftest.py
  - id: openwiki-source-9bdb57410967d75a309acfa9
    resource: repo://src/tests/test_fixtures.py
  - id: openwiki-source-73386edeb92de4e3ce08ffdd
    resource: repo://src/tests/test_henry_va_hcama.py
generated: { by: "openwiki/0.9.0", at: "2026-12-06T13:55:39.127Z" }
---


# Configuration and Runtime Requirements

All environment-driven behavior of `landrecords-card-reader` flows through one module: [`src/config.py`](../src/config.py). It loads `.env` via `python-dotenv`, reads the `CARD_READER_*` environment variables once at import time, and runs the hard OS-dependency check. Other modules (`src/nodes.py`, the CLI, the tests) consume the values either as imported module constants or by re-reading `os.environ` at call time. Because most values are frozen into module constants at import, changing an env var after the package is imported has no effect until the process (or test session) restarts.

```mermaid
flowchart TD
    A["import landrecords_card_reader.config"] --> B["load_dotenv() reads .env"]
    B --> C["os.getenv for LLM_BASE_URL, API_KEY, models"]
    C --> D["check_os_dependencies()"]
    D -->|"CARD_READER_SKIP_DEP_CHECK set"| E["skip check"]
    D -->|"wkhtmltopdf on PATH"| F["import OK"]
    D -->|"wkhtmltopdf missing"| G["RuntimeError with install hints"]
    F --> H["nodes.py import starts eager OCR warm thread"]
    H -->|"CARD_READER_NO_EAGER_WARM=1 or child process"| I["no background warm"]
    H --> J["docTR model loads in background daemon thread"]
```

*Configuration resolution at package import time: dotenv load, env reads, the wkhtmltopdf gate, and the background OCR warm thread.*

## Environment variables

| Variable | Default | Subsystem | Effect |
|---|---|---|---|
| `CARD_READER_LLM_BASE_URL` | `http://graybase:8000/v1` | LLM client | OpenAI-compatible chat-completions endpoint used by `_get_llm_client()` for both extraction and photo classification. |
| `CARD_READER_LLM_API_KEY` | `dummy` | LLM client | API key for the OpenAI SDK client; local servers (e.g. Ollama) typically accept any value. |
| `CARD_READER_EXTRACTION_MODEL` | `gemma4:26b-a4b-it-q8_0` | LLM extraction | Model used for structured-data extraction and reasoning streams. |
| `CARD_READER_PHOTO_CLASSIFICATION_MODEL` | `gemma4:e2b` | Photo filtering | Lightweight vision model that answers YES/NO on whether an embedded image is a photograph of the property. |
| `CARD_READER_SKIP_DEP_CHECK` | unset | Import-time dep check | If set (any value), `check_os_dependencies()` returns without checking for `wkhtmltopdf`. |
| `DOCTR_CACHE_DIR` | `~/.cache/doctr/` | OCR | Directory where docTR model weights (~100MB) are downloaded and cached; set to a persistent/shared path so multiple workers reuse one download. |
| `CARD_READER_OCR_DET_ARCH` | `db_resnet50` | OCR | docTR detection architecture. |
| `CARD_READER_OCR_RECO_ARCH` | `parseq` | OCR | docTR recognition architecture (transformer-based; slower and heavier than CRNN but far better on dense small-glyph table cells). |
| `CARD_READER_OCR_RENDER_SCALE` | `4` (~288 DPI) | OCR | pypdfium2 render scale for pages that need OCR; scale 2 (~144 DPI) makes adjacent table glyphs touch and corrupts recognition. |
| `CARD_READER_DISABLE_MPS` | unset | OCR device selection | `1` skips the Apple Silicon Metal (MPS) backend even when available, avoiding overhead from docTR ops with missing MPS kernels. |
| `CARD_READER_NO_EAGER_WARM` | unset | OCR startup | `1` suppresses the background daemon thread that eagerly loads the docTR model at `src/nodes.py` import. |
| `CARD_READER_STREAM_TO_CONSOLE` | unset | Debugging | `1`/`true`/`yes` writes each LLM response chunk to stderr as it arrives, decoupled from log level. |

The first four variables are read once in `src/config.py` and become module constants imported by `src/nodes.py` (e.g. the OpenAI client is constructed with `base_url=CARD_READER_LLM_BASE_URL, api_key=CARD_READER_LLM_API_KEY`). The OCR arch/render-scale constants are likewise read once at `src/nodes.py` import, while `CARD_READER_STREAM_TO_CONSOLE`, `CARD_READER_DISABLE_MPS`, `CARD_READER_NO_EAGER_WARM`, `CARD_READER_SKIP_DEP_CHECK`, and `DOCTR_CACHE_DIR` are consulted via `os.environ` at the point of use.

## dotenv loading and `.env.example`

`src/config.py` calls `load_dotenv()` as its first action, so a `.env` file in the working directory is merged into the environment before any `CARD_READER_*` variable is read. The repository ships [`.env.example`](../.env.example) with exactly the four LLM-related variables:

```bash
CARD_READER_LLM_BASE_URL=http://graybase:8000/v1
CARD_READER_LLM_API_KEY=dummy

CARD_READER_EXTRACTION_MODEL=gemma4:26b-a4b-it-q8_0
CARD_READER_PHOTO_CLASSIFICATION_MODEL=gemma4:e2b
```

Its values match the defaults baked into `config.py`, so a fresh checkout works against a local server at `http://graybase:8000/v1` with no configuration at all.

## System dependencies

### wkhtmltopdf (hard requirement, checked at import)

The pipeline shells out to `wkhtmltopdf` through `pdfkit` whenever a property URL returns HTML rather than PDF (`_html_to_pdf` in `src/nodes.py`). Because the pip-installed `pdfkit` wrapper is useless without the binary, `check_os_dependencies()` in `src/config.py` runs **at package import time** and raises a `RuntimeError` if `wkhtmltopdf` is not on `PATH`. The error message is platform-aware — it prints `brew install --cask wkhtmltopdf` on macOS and `apt-get install -y wkhtmltopdf` otherwise, plus the project URL — and mentions the `CARD_READER_SKIP_DEP_CHECK=1` escape hatch. Setting that variable to any value bypasses the check entirely, intended only for sandboxed environments that process pre-fetched PDFs.

### docTR weights (~100MB download on first OCR call)

OCR (docTR + PyTorch) is a Python dependency (`python-doctr[torch]`), but the model weights (~100MB) are downloaded to `$DOCTR_CACHE_DIR` (default `~/.cache/doctr/`) on the first OCR call and reused afterward. `_get_ocr_model()` in `src/nodes.py` protects this with layered locking: an in-process `threading.Lock` makes the initializer idempotent across threads, and an advisory `fcntl.flock` file lock inside the cache directory serializes the download across processes (e.g. Ray workers sharing a filesystem), which would otherwise corrupt the `.pt` file ("corrupted download, the hash of ... does not match"). On non-Unix systems the file lock is skipped and only the in-process lock applies.

Device selection is CUDA first, then Apple Silicon MPS (unless `CARD_READER_DISABLE_MPS=1`), then CPU. If moving the predictor to a GPU fails — OOM, driver mismatch, missing MPS kernels — the code forces parameters back to CPU, frees the partial allocation with `torch.cuda.empty_cache()`, and proceeds on CPU, so inference never runs in a mixed-device state.

To avoid everyone racing on the first call, `src/nodes.py` starts a background daemon thread (`docTR-ocr-warm`) at import that eagerly loads the model. The thread is skipped when `CARD_READER_NO_EAGER_WARM=1` or when running in a spawned/fork child of a `multiprocessing` parent (`multiprocessing.parent_process()` is not `None`), because `_render_pages_with_pdfium` spawn-children re-import the module but never need OCR. The public `warm_ocr_cache()` function in `src/__init__.py` gives hosts with short-lived workers the same pre-warm explicitly. Failures of the eager warm are logged and swallowed; the lazy lock path remains the fallback.

## Debug knobs

`CARD_READER_STREAM_TO_CONSOLE=1` makes `_stream_llm` in `src/nodes.py` write every response chunk to stderr live (with dim ANSI styling for `reasoning_content` tokens from hybrid-reasoning models, which are never included in the returned text). The flag is deliberately decoupled from log level so streaming does not also enable verbose DEBUG logging.

The test suite relies on this: `src/tests/conftest.py` sets `CARD_READER_STREAM_TO_CONSOLE=1` via `os.environ.setdefault` and attaches a root `StreamHandler`, while `[tool.pytest.ini_options]` in `pyproject.toml` sets `addopts = "-s"` so pytest does not capture stderr at the file-descriptor level (without `-s`, the streaming bytes and logs would be buffered until each test finishes). The fixture-driven integration tests also probe `CARD_READER_LLM_BASE_URL/models` before running and skip themselves automatically when the LLM server is unreachable.

<!-- openwiki: broken internal link [../architecture/text-extraction-ocr.md] file "../architecture/text-extraction-ocr.md" does not exist. Fix the href or restore the target, then delete this comment. -->
<!-- openwiki: broken internal link [../architecture/pipeline-overview.md] file "../architecture/pipeline-overview.md" does not exist. Fix the href or restore the target, then delete this comment. -->
See [Text Extraction & OCR](../architecture/text-extraction-ocr.md) for how the OCR knobs feed the page-rendering pipeline, and [Pipeline Overview](../architecture/pipeline-overview.md) for where extraction runs in the graph.

## Package layout quirk: `src/` is published as `landrecords_card_reader`

The repository keeps its modules under a top-level `src/` directory, but `pyproject.toml` publishes that directory under the distribution name `landrecords_card_reader` via an explicit setuptools mapping:

```toml
[tool.setuptools]
packages = ["landrecords_card_reader", "landrecords_card_reader.tests"]

[tool.setuptools.package-dir]
"landrecords_card_reader" = "src"
"landrecords_card_reader.tests" = "src/tests"
```

Consequences worth knowing when navigating the repo:

- End users import `from landrecords_card_reader import read_property_card`, but inside the repository the same code lives at `src/`.
- The tests under `src/tests/` use relative imports that traverse the package parent — e.g. `from ..config import CARD_READER_LLM_BASE_URL` and `from ..nodes import download_pdf, extract_data, extract_pdf_text` — because when installed, `src/` is *inside* the `landrecords_card_reader` package. Pytest discovers them via `testpaths = ["landrecords_card_reader/tests"]`.
- The console script is wired the same way: `landrecords-card-reader = "landrecords_card_reader.main:main"`.

## Install extras

| Extra | Installs | When needed |
|---|---|---|
| (base) | `httpx`, `openai`, `pdfkit`, `Pillow`, `PyMuPDF`, `python-doctr[torch]`, `python-dotenv` | Everything the CLI and the callable API do. |
| `graph` | `langgraph>=0.2.0` | Only `src/graph.py` (the compiled LangGraph wiring) imports LangGraph; the plain function API and CLI do not need it. |
| `all` | `graph` | Convenience alias. |
| `dev` | `all` + `pytest>=8.0` | Running the test suite. |

Install with e.g. `pip install landrecords-card-reader[graph]` for the graph node, or `pip install -e '.[dev]'` for development.
