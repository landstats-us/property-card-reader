---
type: "Reference"
title: "Integration tests"
openwiki_generated: true
verified:
  - by: openwiki/0.9.0
    at: 2026-12-06T13:55:39.127Z
sources:
  - id: openwiki-source-5f5b95b3d6a215fa02ceb945
    resource: repo://.env.example
  - id: openwiki-source-8037e2358a2c4f9b2c722a11
    resource: repo://AGENTS.md
  - id: openwiki-source-05ccef8d4cf1698187f20464
    resource: repo://pyproject.toml
  - id: openwiki-source-d502c275990c6476221bf080
    resource: repo://src/config.py
  - id: openwiki-source-8c87414da5c5215f2db87ba8
    resource: repo://src/nodes.py
  - id: openwiki-source-53d3ecb9906bf9d6b47598ef
    resource: repo://src/tests/conftest.py
  - id: openwiki-source-27dcb91d8e7774e5a801ccb9
    resource: repo://src/tests/test_arlington_va.py
  - id: openwiki-source-9bdb57410967d75a309acfa9
    resource: repo://src/tests/test_fixtures.py
  - id: openwiki-source-fc68574b4ffbe3adda641f0e
    resource: repo://src/tests/test_henry_va_163930006.py
  - id: openwiki-source-73386edeb92de4e3ce08ffdd
    resource: repo://src/tests/test_henry_va_hcama.py
  - id: openwiki-source-ca8a29dc9a0c4786409c38c9
    resource: repo://src/tests/test_html.py
  - id: openwiki-source-d49d9f1613e1b404af06a58f
    resource: repo://src/tests/test_parallel.py
  - id: openwiki-source-b43292e95c97c82991b86bd2
    resource: repo://src/tests/test_radford.py
  - id: openwiki-source-fb439c7371457cd99a6a9548
    resource: repo://src/tests/test_richmond_va_837.py
generated: { by: "openwiki/0.9.0", at: "2026-12-06T13:55:39.127Z" }
---


The tests in `src/tests` are **integration tests, not unit tests**. Every test
that touches extraction exercises the full pipeline — PDF download/OCR, photo
extraction, and LLM-powered data extraction — against a live, OpenAI-compatible
LLM server. There is no mocking of the model. If the server is unreachable,
the tests **skip automatically** rather than fail, so a developer without the
LLM running can still run the suite (it will report skips).

This page covers the test suite's structure, the skip mechanism, the
fixture-driven assertions, the per-county behavioral specs, the thread-safety
stress test, and the logging/streaming configuration that makes LLM round-trips
visible during test runs.

## Running the tests

Configure the LLM server through the environment (see [.env.example](https://github.com/tjwebb/landrecords-card-reader/blob/main/.env.example)):

```bash
CARD_READER_LLM_BASE_URL=http://graybase:8000/v1
CARD_READER_LLM_API_KEY=dummy
CARD_READER_EXTRACTION_MODEL=gemma4:26b-a4b-it-q8_0
CARD_READER_PHOTO_CLASSIFICATION_MODEL=gemma4:e2b
```

`src/config.py` loads a `.env` file via `python-dotenv` and applies these same
defaults, so a local `.env` or exported environment variables are both picked
up. Then run:

```bash
pytest src/tests -v -s
```

**Warning: these tests are slow and cost LLM tokens.** Each fixture card
triggers multiple streaming LLM calls (photo classification plus the text
extraction pass). Per AGENTS.md guidance — "Prefer the narrowest quiet
validation that proves the changed behavior. Preserve complete failure
output." — run only the specific test module that exercises your change
(e.g. `pytest src/tests/test_fixtures.py -v -s`), not the whole suite, and do
not truncate failure output when debugging.

The test paths are registered in `pyproject.toml` via `testpaths =
["landrecords_card_reader/tests"]` (the package maps `src/` to
`landrecords_card_reader/`), so a bare `pytest` from the repo root collects
the same tests.

## The LLM-reachability skip mechanism

Each networked test module repeats the same availability probe before running:

```python
def _ollama_reachable() -> bool:
    try:
        with httpx.Client(timeout=3.0) as client:
            r = client.get(f"{CARD_READER_LLM_BASE_URL}/models")
            return r.status_code == 200
    except Exception:
        return False

pytestmark = pytest.mark.skipif(
    not _ollama_reachable(),
    reason=f"Ollama not reachable at {CARD_READER_LLM_BASE_URL}",
)
```

If `GET {CARD_READER_LLM_BASE_URL}/models` does not return 200 within a 3-second
timeout, the entire module is skipped. Modules that exercise the HTML→PDF path
add a second skip condition: `pdfkit.configuration()` must succeed, which
requires the `wkhtmltopdf` system binary on `PATH`. Note that `src/config.py`
already fails loudly at import time when `wkhtmltopdf` is missing (unless
`CARD_READER_SKIP_DEP_CHECK=1` is set), so the skip guard mainly covers the
case where the binary exists but pdfkit cannot configure it.

## conftest.py: forced streaming and DEBUG logging

`src/tests/conftest.py` shapes the observability of every test run:

- Sets `CARD_READER_STREAM_TO_CONSOLE=1` (via `os.environ.setdefault`) so the
  extraction model's token-by-token output streams to stderr as it is
  generated. The streaming itself is implemented in `nodes.py`'s
  `_stream_llm`, which writes each chunk to stderr with raw
  `sys.stderr.write` when the flag is on.
- Attaches a root-logger `StreamHandler` writing to stderr, marked with a
  `_pcr_test_handler` attribute so conftest never double-adds it. This
  guarantees logs land in the terminal even when pytest's `log_cli` integration
  silently no-ops (e.g. under `xdist` or `--capture=fd`).
- Promotes the `src`, `landrecords_card_reader`, `openai`, `httpx`, and
  `httpcore` loggers to DEBUG so prompts, response status, retries, and token
  counts are all visible.
- Writes a one-line banner to stderr explaining that if live tokens are not
  visible, the LLM server is buffering despite `stream=True`.

`pyproject.toml` complements this with `addopts = "-s"`. The rationale,
documented in the pyproject comment: without `-s`, pytest captures stderr at
the file-descriptor level, and both the streamed bytes and log records are
buffered until each test finishes — defeating the entire point of live
visibility. The pyproject also configures `log_cli = true` with a DEBUG level.

```mermaid
flowchart TD
    A["conftest.py import"] --> B["set CARD_READER_STREAM_TO_CONSOLE=1"]
    B --> C["attach root StreamHandler to stderr"]
    C --> D["promote src / openai / httpx loggers to DEBUG"]
    D --> E["pytest runs with addopts -s from pyproject.toml"]
    E --> F["_stream_llm writes tokens to stderr unbuffered"]
```

*Diagram: how conftest.py and pyproject's addopts combine to make LLM output live-visible.*

## test_fixtures.py: fixture-driven expected-fact assertions

`src/tests/test_fixtures.py` is the core of the suite. It runs the full
pipeline against **local PDF fixtures** in `src/tests/fixtures/` — no network
needed for the PDFs themselves, only for the LLM.

For each fixture PDF, a module-scoped parametrized fixture (`pipeline_result`)
runs the pipeline once per file:

1. Read the PDF bytes from disk and build the shared `state` dict.
2. `download_pdf(state)` (which accepts `file://` URLs and pre-supplied bytes).
3. `extract_property_photos` and `extract_pdf_text` (including docTR OCR) run
   **concurrently in a `ThreadPoolExecutor(max_workers=2)`**.
4. Extracted photos are written to disk by `_save_property_photos` into
   `src/tests/extracted_images/<pdf_name>/photo_<idx>.jpg` (previous outputs
   for that PDF are cleared first, so each run starts clean).
5. `extract_data(state)` performs the LLM extraction.
6. If photos were found, `fill_from_photo` sends the first photo back to the
   model to fill visually-inferable fields.

### The tests themselves

`TestPipeline` then asserts, per fixture:

- **Discovery integrity** — `test_discovered_fixtures_not_empty`, plus a
  sanity check inside `_discovered_pdfs()`: every PDF on disk in `fixtures/`
  must have an entry in the `FIXTURES` dict, otherwise the run fails loudly
  instead of silently skipping assertions.
- **Text extraction sanity** — `test_text_has_content` requires >50 chars of
  OCR text.
- **Expected facts** — `test_expected_fields` checks every declared
  expectation for that card using four flexible matchers:
  - `("substr", "text")` — case-insensitive substring containment (for names,
    addresses, zoning codes),
  - `("int", 12345)` — exact integer equality (values, year built, counts),
  - `("float", 1.094)` — `abs(actual - expected) <= 0.01` tolerance (acres),
  - `("any_of", [...])` — value membership, case-insensitive (state codes).

  Expectations deliberately cover only high-confidence facts readable directly
  from the card; wording-sensitive fields like `usedesc`/`zoningdesc` are
  omitted because the LLM may paraphrase them. On failure, the assertion
  collects **all** failed facts, prints them together with the complete
  extracted JSON, and raises once — matching AGENTS.md's "preserve complete
  failure output" guidance.
- **Photo expectations** — `test_property_photos_count` asserts the exact
  number of embedded photos per fixture (`EXPECTED_PHOTO_COUNTS`, manually
  confirmed), and `test_property_photos_have_valid_bytes` verifies each photo's
  bytes are non-empty and start with magic bytes matching their declared format
  (JPEG/PNG/GIF/BMP/TIFF).
- **Debug dump** — `test_print_data` prints the full extracted JSON per
  fixture (via `capsys.disabled()` so it appears even with capture on).

The `FIXTURES` dict also encodes historical OCR quirks: for example, the
taxacctnum assertion for `henry_va_143010001.pdf` is commented out because the
previous Tesseract backend reliably misread the rasterised account number as
"1438010001", with a note to re-enable it now that docTR is the OCR backend.

### Fixture PDFs and their coverage

Fifteen PDFs live in `src/tests/fixtures/` and every one has expected-fact
entries in `FIXTURES`:

| Fixture | Notes |
|---|---|
| `carroll_va_0000028365.pdf` | Carroll County VA |
| `henry_va_059800000.pdf`, `henry_va_116650000.pdf`, `henry_va_139290002.pdf`, `henry_va_143010001.pdf`, `henry_va_173760004.pdf`, `henry_va_216430002.pdf` | Henry County VA (six layouts) |
| `patrick_va_5012120A.pdf` | Patrick County VA; no embedded photos |
| `russell_va_230506.pdf` | Russell County VA; no embedded photos |
| `travis_tx_372462.pdf` | Travis County TX (out-of-state layout) |
| `manassas_va_33894.pdf` | Manassas City VA |
| `williamsburg_va_160.pdf` | Williamsburg VA; 2 photos, `any_of` parcelid matchers for dual-format IDs |
| `wythe_va_13436.pdf`, `wythe_va_4328.pdf` | Wythe County VA |
| `beacon_steuben_in.pdf` | Steuben County IN (non-VA non-TX layout); no embedded photos |

## test_html.py: the HTML→PDF network path

`src/tests/test_html.py` exercises the path where a county site serves an
**HTML** property card rather than a PDF: `download_pdf` fetches the page and
renders it to PDF via wkhtmltopdf/pdfkit before the normal OCR + LLM pipeline
runs. It targets a fixed Pulaski County (VA) card URL
(`https://www.webgis.net/LinkedFiles/va/pulaski/pc/cards/PC19961.htm`) and is
skipped unless **both** the LLM and wkhtmltopdf are available.

Two deliberate choices stand out:

- The module calls the node functions directly (`download_pdf`,
  `extract_pdf_and_photos`, `extract_data`, `fill_from_photo`) **instead of
  the top-level `read_property_card`**, so the raw OCR text can be logged in
  full. The docstring explains why: this card historically caused
  glyph-merging issues in the HTML→PDF→OCR path (e.g. "511E BROWNTOWNF RD"),
  and the raw OCR output is the single most useful debugging artifact.
- Assertions include a `test_value_consistency` invariant: when land,
  improvement, and total values are all ints, `land + impr == total` must hold.

The same direct-node-call pattern appears in the per-county Henry modules
`test_henry_va_hcama.py` and `test_henry_va_interactivegis.py`, which build the
state dict step by step through stacked module fixtures (`initial_state` →
`pdf_state` → `text_state` → `extracted_state`) and assert on both the OCR text
and the extracted fields.

## Per-county test modules as behavioral specs

The remaining modules — `test_arlington_va.py`, `test_carroll_va_0000033118.py`,
`test_charles_city_va.py`, `test_craig_va.py`, `test_henry_va_163930006.py`,
`test_radford.py`, `test_richmond_va_837.py`, `test_rockbridge_va.py`,
`test_spotsylvania_crz.py`, `test_spotsylvania_pv.py`, `test_stafford_va.py` —
each pin one real, site-specific card (usually by URL, some by fixture
behavior) as a **behavioral specification** for that site's quirks:

- `test_radford.py` — Radford City card where the heating label is
  "Primary Heat: Heat pump"; asserts `heating` reflects HEAT PUMP and cooling
  is present.
- `test_henry_va_163930006.py` — a mobile-home card with **no HVAC**; regression
  target asserting that a bare "HP" code appearing elsewhere on the card is
  *not* expanded to HEAT PUMP.
- `test_arlington_va.py` — county-owned tax-exempt vacant land; exercises
  browser-UA fetching (Arlington's Azure App Gateway 403s the default httpx
  UA) and asserts extraction handles a card with no improvements/values.
- `test_richmond_va_837.py` — an HTML page wrapping two JPEG **scans** of a
  paper card; assertions are deliberately lenient because OCR over fax-scanned
  grids is noisy.
- `test_spotsylvania_crz.py` / `test_spotsylvania_pv.py` — Spotsylvania HTML
  cards with different heating systems (direct-vented gas vs heat pump).
- `test_craig_va.py`, `test_rockbridge_va.py`, `test_stafford_va.py`,
  `test_charles_city_va.py`, `test_carroll_va_0000033118.py` — similar
  per-site specs (webgis.net HTML cards, ArcGIS attachment PDFs,
  PublicAccessNow cards, interactiveGIS PDFs).

Most of these call `read_property_card(url)` (the top-level API), unlike the
fixture tests and the glyph-merging-focused modules. **When adding a
county-specific heuristic to the extraction or download logic, adding a matching
test module that pins that county's card is the expected artifact** — that is
the convention this suite follows.

## test_parallel.py: thread-safety stress test

`src/tests/test_parallel.py` verifies the pipeline is safe to call from
multiple threads in one process. It fans out **10 fixture PDFs** (a deliberate
mix of Henry, Wythe, Patrick, Russell, Carroll, and Travis layouts) across 10
threads, each running the full `read_property_card` pipeline, and asserts:

1. All 10 complete without exceptions, segfaults, or deadlocks.
2. Every result is a non-empty dict (guards against silent concurrency-induced
   state corruption).
3. **Parallelism actually happened** — wall-clock time must be less than the
   sum of per-card times; if a hidden global lock serialised everything, wall
   time would equal the sum. The threshold is loose because the LLM server may
   serialize GPU work internally.

Before the run it calls `warm_ocr_cache()` to pre-load the docTR model in the
parent process, so the first thread doesn't pay the model-load tax and
contaminate the timing measurement. The module docstring enumerates the
specific concurrency risks under test: pypdfium2 page rendering (isolated in a
subprocess via `_render_pages_with_pdfium`), concurrent pymupdf text/photo
extraction, the photo-classifier ThreadPoolExecutor inside
`extract_property_photos`, and serialization of the extraction LLM call.

This module needs the LLM (extraction calls it) but **not** wkhtmltopdf, since
all inputs are local fixture PDFs.

## How the pieces relate

```mermaid
flowchart TD
    subgraph skip["Skip guards (every module)"]
        G1["GET base-url/models reachable?"]
        G2["wkhtmltopdf available? (HTML-path modules)"]
    end
    subgraph suites["Test modules"]
        F["test_fixtures.py — 15 local PDFs, expected-fact matchers"]
        H["test_html.py + per-county modules — live URLs"]
        P["test_parallel.py — 10 cards, 10 threads"]
    end
    subgraph pipeline["Pipeline nodes called directly or via read_property_card"]
        N1["download_pdf"]
        N2["extract_property_photos + extract_pdf_text (parallel)"]
        N3["extract_data (streaming LLM)"]
        N4["fill_from_photo"]
    end
    skip --> suites
    F --> pipeline
    H --> pipeline
    P --> pipeline
    N3 --> S["_stream_llm: tokens to stderr when CARD_READER_STREAM_TO_CONSOLE=1"]
```

*Diagram: skip gates, suite families, and the shared pipeline nodes they drive.*

Related pages: [Document Ingestion](../architecture/document-ingestion.md) for
the `download_pdf` behavior these tests exercise, and
[LLM Extraction](../architecture/llm-extraction.md) for the extraction model
contract the assertions validate against.
