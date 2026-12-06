---
type: "Reference"
title: "Pipeline Architecture: Public Surfaces and End-to-End Flow"
openwiki_generated: true
verified:
  - by: openwiki/0.9.0
    at: 2026-12-06T13:55:39.127Z
sources:
  - id: openwiki-source-05ccef8d4cf1698187f20464
    resource: repo://pyproject.toml
  - id: openwiki-source-15a20ab7b62c8d3ddaa0b753
    resource: repo://src/__init__.py
  - id: openwiki-source-d502c275990c6476221bf080
    resource: repo://src/config.py
  - id: openwiki-source-91eeb4c49f698320d444439b
    resource: repo://src/graph.py
  - id: openwiki-source-11b9d806fcc6dd6e7747ed87
    resource: repo://src/main.py
  - id: openwiki-source-8c87414da5c5215f2db87ba8
    resource: repo://src/nodes.py
  - id: openwiki-source-bb433869a180cbd678e4338e
    resource: repo://src/state.py
generated: { by: "openwiki/0.9.0", at: "2026-12-06T13:55:39.127Z" }
---


# Pipeline Architecture: Public Surfaces and End-to-End Flow

The card reader is a linear extraction pipeline over county property-card documents
(PDF or HTML). Every public surface — the two Python API functions, the CLI, and the
optional LangGraph — is a thin driver that composes the same node functions defined
in `src/nodes.py`:

1. `download_pdf` — fetch (or accept pre-fetched) PDF bytes, pre-flight-check that the
   content is plausibly a property card, convert HTML to PDF via pdfkit/wkhtmltopdf if needed.
2. `extract_pdf_and_photos` — run page-level OCR (`docTR`) and embedded-photo extraction
   with vision-model classification **in parallel**, merging `pdf_text` and
   `property_photos` into the state.
3. `extract_data` — run the extraction LLM over the OCR'd text, then apply a chain of
   deterministic post-extraction reconciliation passes.
4. `fill_from_photo` — optional vision pass that fills still-missing photo-inferable
   fields from the first property photo (API function only, opt-in via `analyze_photo=True`).

## The shared state contract: AgentState

`src/state.py` defines `AgentState` as a `TypedDict` — the single state contract shared
by all surfaces. It has eight keys:

| Key | Type | Populated by |
|---|---|---|
| `pdf_url` | `str` | caller |
| `pdf_bytes` | `bytes \| None` | caller (pre-downloaded content) |
| `pdf_content` | `bytes` | `download_pdf` |
| `pdf_text` | `str` | `extract_pdf_and_photos` / `extract_pdf_text` |
| `property_photos` | `list[dict[str, Any]]` | `extract_property_photos` (via `extract_pdf_and_photos`) |
| `property_data` | `dict[str, Any]` | `extract_data` |
| `result` | `str` | (legacy placeholder; kept in every initial state) |
| `context` | `str \| None` | caller (extra prompt instructions) |

The convention every surface follows: **node functions take the full state dict and
return a partial-update dict**, and the caller merges it with `state.update(node(state))`.
Nodes never mutate the state in place, which is also what lets LangGraph drive the same
functions as graph nodes (a LangGraph node's return value is merged into graph state the
same way). Each surface constructs its own initial state literal with all eight keys
(defaulting `pdf_content` to `b""`, `property_photos` to `[]`, etc.) before invoking the
first node.

## End-to-end flow

```mermaid
flowchart TD
    A["read_property_card(pdf_url, ...)"] --> DL
    B["read_property_card_from_url(url)"] -->|"fetches bytes, passes pdf_bytes"| A
    C["CLI: python -m ... main.py url"] --> DL
    DL["download_pdf: HTTP fetch or pdf_bytes, _check_is_property_card, HTML to PDF"]
    DL -->|"raises NotAPropertyCardError"| EARLY["caller catches and returns ({}, None)"]
    DL --> EPX["extract_pdf_and_photos (parallel)"]
    EPX --> OCR["OCR of page text via docTR"]
    EPX --> PH["extract_property_photos: size/aspect filter plus vision classification"]
    OCR --> ED["extract_data: extraction LLM plus reconciliation passes"]
    PH --> ED
    ED --> FILL{"analyze_photo and first photo present?"}
    FILL -->|yes| FP["fill_from_photo(data, image_bytes)"]
    FILL -->|no| OUT["return (property_data, first photo bytes or None)"]
    FP --> OUT
```

*Caption: All three non-graph surfaces drive the same node chain; only
`read_property_card` can invoke the optional `fill_from_photo` step. The graph path
(bottom of page) uses a slightly different node decomposition.*

### `read_property_card` (src/__init__.py)

The core function. It accepts `pdf_url`, optional pre-downloaded `pdf_bytes`,
`analyze_photo`, and `context`, and returns `(property_data, image_bytes)` where
`image_bytes` is the raw bytes of the first classified photo (or `None`). Control flow:

- `state.update(download_pdf(state))` — wrapped in `try/except NotAPropertyCardError`,
  which logs a warning and returns `({}, None)` immediately.
- `state.update(extract_pdf_and_photos(state))`
- `state.update(extract_data(state))`
- If `analyze_photo=True` and a photo exists: `data = fill_from_photo(data, image_bytes)`.

### `read_property_card_from_url` (src/__init__.py)

A pre-fetch wrapper for URLs that may be either a PDF or an HTML property page. It
downloads with `httpx` (browser User-Agent, `verify=False`, redirects followed),
runs the same `_check_is_property_card` pre-flight (again early-returning `({}, None)`
on `NotAPropertyCardError`), converts HTML to PDF via `_html_to_pdf`, then delegates
to `read_property_card` with the bytes in `pdf_bytes` — so the download step inside
`download_pdf` is skipped.

### CLI (src/main.py)

The CLI builds the same eight-key initial state literal, calls the same three node
functions (`download_pdf`, `extract_pdf_and_photos`, `extract_data`) with the
`state.update(...)` merge convention, and prints `state["property_data"]` as
indented JSON. It has no photo-analysis step and never returns photo bytes. It is
installed as the `landrecords-card-reader` console script (pointing at
`landrecords_card_reader.main:main`; the `src/` directory is packaged as the
`landrecords_card_reader` import name per `pyproject.toml`).

### LangGraph graph (src/graph.py) — optional, divergent path

`build_graph()` compiles a `StateGraph(AgentState)` exposing a module-level `app`.
It requires the optional `[graph]` extra (`langgraph>=0.2.0`). Currently wired nodes:

```
START -> download_pdf -> extract_pdf_text -> extract_data -> END
```

Two important divergences from the function path:

- **`extract_property_photos` is commented out** — the node and its edges are present
  in the source but disabled (`#graph.add_node("extract_property_photos", ...)`), so
  **the graph path never populates `state.property_photos`**.
- The graph uses the single-purpose `extract_pdf_text` node (OCR only) instead of the
  parallel `extract_pdf_and_photos` node, and has no photo-analysis step at all.

## Failure semantics: NotAPropertyCardError

`NotAPropertyCardError` (a `ValueError`) is the pipeline's early-exit signal. It is
raised by `_check_is_property_card`, a cheap pre-flight run right after download and
before the expensive HTML→PDF conversion, OCR, and LLM passes. It fires for GIS
service endpoints (URL paths matching `/geoserver/`, `/wms`, `/arcgis/rest|services/`,
etc.), XML/SOAP/GIS-capabilities response bodies, and content that is neither PDF nor
HTML. Both `read_property_card` and `read_property_card_from_url` catch it and return
the sentinel `({}, None)` — a clearly "no data" result rather than an exception or an
empty dict produced at the end of a 30-second pipeline. Note the CLI and the graph do
**not** catch this error; it propagates there.

## Node-level behavior worth knowing

- **`download_pdf`** honors `pdf_bytes` when provided (skips HTTP); otherwise downloads
  with `httpx` (60s timeout, redirects, `verify=False`, `_BROWSER_UA`). Always runs the
  card check, then converts non-PDF content via `_html_to_pdf`.
- **`extract_pdf_and_photos`** opens the PDF twice concurrently in a
  `ThreadPoolExecutor(max_workers=2)` — OCR (compute-bound, `docTR`/PyTorch) and photo
  classification (I/O-bound, Ollama HTTP) — deliberately avoiding contention over
  PyMuPDF state, then merges `{"pdf_text": ..., "property_photos": [...]}`.
- **`extract_data`** short-circuits with `{"property_data": {}}` when the extracted
  text has fewer than 50 non-whitespace characters (nothing worth an LLM call);
  otherwise it runs the extraction LLM followed by a deterministic chain of
  reconciliation passes (value totals, parcel-id retry, heating/cooling codes, zoning,
  roof, exterior walls, tax acres, building sqft, state-from-ZIP, dropping unverified
  nulls). See [LLM Extraction](llm-extraction.md) and
  [Post-Extraction Reconciliation](post-extraction-reconciliation.md).
- **`fill_from_photo`** never overwrites populated fields and only considers fields in
  `PHOTO_INFERABLE_FIELDS`; a failed vision call returns the input data unchanged
  (warn-and-continue, not fatal).

## Import-time side effects (src/nodes.py)

Importing `nodes.py` has deliberate side effects that operational teams should know
about:

1. **`MPLCONFIGDIR` redirection** — `os.environ.setdefault("MPLCONFIGDIR", <tmpdir>/matplotlib)`
   before any import that might pull in matplotlib (transitively via `docTR`), because
   matplotlib mkdir's its cache at import time and `$HOME` is often read-only on Ray
   workers / sandboxed containers. A caller-supplied `MPLCONFIGDIR` still wins (`setdefault`).
2. **Warning suppression** — filters for `Unverified HTTPS request` and SSL
   `DeprecationWarning`s, `urllib3` insecure-request warnings disabled, and the
   `matplotlib.font_manager` logger pinned to WARNING (font-parse INFO noise on workers).
3. **Eager OCR warm daemon thread** — unless `CARD_READER_NO_EAGER_WARM=1`, a daemon
   thread named `docTR-ocr-warm` starts `_get_ocr_model()` at import time so concurrent
   callers hit the populated singleton on the lock-free fast path instead of piling up
   on the first-call lock (and racing on the weight download). The thread is skipped in
   multiprocessing children (`multiprocessing.parent_process() is None` gates it to the
   main process), since the short-lived pdfium render subprocesses re-import this module
   but never need OCR. Warm failures are swallowed and logged — the lazy
   lock-protected `_get_ocr_model()` path remains the fallback.
4. Related: `src/config.py` runs `check_os_dependencies()` at import time, failing loudly
   if `wkhtmltopdf` is missing from PATH, overridable with `CARD_READER_SKIP_DEP_CHECK=1`.

The public helper `warm_ocr_cache()` (in `src/__init__.py`) is the explicit, blocking
version of the eager warm for deployment-time pre-warming; weights cache in
`$DOCTR_CACHE_DIR` (default `~/.cache/doctr/`).

## Related pages

- [Document Ingestion](document-ingestion.md) — download, HTML→PDF conversion, and the
  card pre-flight in detail.
- [Text Extraction / OCR](text-extraction-ocr.md) — the `docTR` model choices, render
  scale, and locking design inside `_get_ocr_model`.
- [LLM Extraction](llm-extraction.md) — chunked positional output schema and prompt.
- [Post-Extraction Reconciliation](post-extraction-reconciliation.md) — the deterministic
  repair passes run after the LLM.
- [Property Card Data Model](../concepts/property-card-data-model.md) — the `VALID_COLUMNS`
  field vocabulary that `property_data` conforms to.
