---
type: "Reference"
title: "Quickstart: Navigating the landrecords-card-reader Wiki"
openwiki_generated: true
verified:
  - by: openwiki/0.9.0
    at: 2026-12-06T13:55:39.127Z
sources:
  - id: openwiki-source-8037e2358a2c4f9b2c722a11
    resource: repo://AGENTS.md
  - id: openwiki-source-05ccef8d4cf1698187f20464
    resource: repo://pyproject.toml
  - id: openwiki-source-23775c3de52f3ab95a13cb8b
    resource: repo://README.md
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
  - id: openwiki-source-53d3ecb9906bf9d6b47598ef
    resource: repo://src/tests/conftest.py
  - id: openwiki-source-9bdb57410967d75a309acfa9
    resource: repo://src/tests/test_fixtures.py
generated: { by: "openwiki/0.9.0", at: "2026-12-06T13:55:39.127Z" }
---


# Quickstart: Navigating the landrecords-card-reader Wiki

## What this repo is

`landrecords-card-reader` is a Python package (`src/` is packaged as
`landrecords_card_reader`, with `src/tests/` shipped inside the package as
`landrecords_card_reader.tests`) that turns county assessment card
PDFs — and HTML pages from county assessor sites — into a dict of ~94
property fields plus a photo. Public entry points in
`src/__init__.py` are `read_property_card(pdf_url, pdf_bytes=…,
analyze_photo=…, context=…)`, `read_property_card_from_url(url, …)`
(fetches the URL, sniffs PDF vs HTML, converts HTML to PDF),
`warm_ocr_cache()`, the `landrecords-card-reader` CLI in `src/main.py`,
and an optional LangGraph wiring in `src/graph.py`. All four surfaces
drive the same node functions in `src/nodes.py`:
`download_pdf` → `extract_pdf_and_photos` (per-page native-text probe or
docTR OCR, plus vision-classified photos) → `extract_data` (chunked-CSV
LLM extraction plus deterministic reconciliation/recovery post-passes) →
optional `fill_from_photo` vision pass. The shared state contract is the
`AgentState` TypedDict in `src/state.py`.

> **Authoritative sources:** per `AGENTS.md`, treat the source code and
> tests as authoritative; the wiki is just-in-time context. When source
> and wiki disagree, fix or update the wiki against the source.

## End-to-end flow at a glance

```mermaid
flowchart TD
    URL["URL or PDF bytes"] --> DL["download_pdf: httpx fetch, PDF vs HTML triage, HTML to PDF via wkhtmltopdf or embedded-scan images"]
    DL --> EP["extract_pdf_and_photos: per page native text probe or docTR OCR, plus photo extraction and vision classification"]
    EP --> ED["extract_data: chunked CSV LLM extraction, then deterministic reconciliation and recovery post-passes"]
    ED --> FP["fill_from_photo: optional vision pass when analyze_photo is True"]
    FP --> OUT["property_data dict of ~94 fields plus first photo bytes"]
```

Caption: The four-stage pipeline shared by the Python API, CLI, and LangGraph surfaces.

## Task-routing map

Find your change request, read the page that owns the mechanism:

| If you're asked to… | Read first | Then check |
|---|---|---|
| **Add or change an extraction field** | [LLM Extraction](architecture/llm-extraction.md) — `EXTRACTION_CHUNKS` chunk assignment, `EXTRACTION_PROMPT` field-mapping guide, chunk spec/example rendering | [Data Model](concepts/property-card-data-model.md) |
| **Fix a wrong extracted value** (wrong owner name, bad total value, dropped zoning, …) | [Post-Extraction Reconciliation](architecture/post-extraction-reconciliation.md) — value-total invariant, label-anchored recoveries, inference fills | [LLM Extraction](architecture/llm-extraction.md) if the LLM itself is mis-reading the card |
| **Add or fix a source-site handling** (new county HTML layout, GIS endpoints, image-scan wrappers) | [Document Ingestion](architecture/document-ingestion.md) — content sniffing, `NotAPropertyCardError` pre-flight, the two HTML-to-PDF paths | [Pipeline Overview](architecture/pipeline-overview.md) for where ingestion sits |
| **Tune OCR quality or speed** (slow scans, bad glyphs, memory use) | [Text Extraction / OCR](architecture/text-extraction-ocr.md) — native-text probe, embedded-image bypass, pdfium render scale, OCR singleton | [Configuration](configuration.md) for the `CARD_READER_OCR_*` knobs |
| **Change prompts or the LLM contract** (CSV format, streaming, model choice) | [LLM Extraction](architecture/llm-extraction.md) — `_parse_chunked_csv` defenses, `CARD_READER_STREAM_TO_CONSOLE` | [LLM Server Integration](integrations/llm-server.md) for endpoint/model env vars |
| **Point the pipeline at a different LLM server or vision model** | [LLM Server Integration](integrations/llm-server.md) | [Configuration](configuration.md) |
| **Understand what a field means or where it lands** | [Data Model](concepts/property-card-data-model.md) — `VALID_COLUMNS`, chunk-column bijection, `AgentState` | — |
| **Run or extend tests** | [Testing](testing/integration-tests.md) — fixture-driven integration tests, per-county behavioral specs | `src/tests/` |
| **Ship a release** | [Packaging and Release](operations/packaging-and-release.md) | — |

### Adding a field: the drift assert you will hit

`VALID_COLUMNS` (the ~94 target columns for `combine.reftable_enriched`)
and `EXTRACTION_CHUNKS` (~14 chunks of ≤10 cells) are checked against
each other **at import time**: if a column is missing from a chunk,
extra, or duplicated, the package raises an `EXTRACTION_CHUNKS drift`
`AssertionError` on `import`. So a new field must be added to
`VALID_COLUMNS`, assigned to exactly one chunk, reflected in the
prompt's CHUNKS section (chunk order is positional — reordering columns
within a chunk silently mis-attributes values), and type-coerced in
`_coerce_types` if it should be an int or float. Never reorder columns
inside an existing chunk without updating the prompt in the same change.

## The five pages you'll use most

- **[Pipeline Overview](architecture/pipeline-overview.md)** — the four public surfaces, node ordering, `AgentState` flow, and which nodes the optional LangGraph wires (photo extraction is commented out in `graph.py`).
- **[Configuration](configuration.md)** — every environment variable: LLM endpoint/keys/models, the import-time `wkhtmltopdf` PATH check (`CARD_READER_SKIP_DEP_CHECK`), OCR knobs, and debug knobs.
- **[Testing: Integration Tests](testing/integration-tests.md)** — tests require a reachable OpenAI-compatible LLM server and auto-skip without one; `conftest.py` forces streaming and DEBUG logging, and `pyproject.toml` sets `addopts = "-s"` for that reason.

## Ground rules from AGENTS.md

- Source and tests win: verify behavior in `src/` and `src/tests/` before changing it, and don't treat review notes as requirements without checking.
- Prefer the narrowest quiet validation that proves a changed behavior; preserve complete failure output when something breaks.
- The `openwiki/` index is generated context — retrieve pages just-in-time rather than preloading everything.

## Fast orientation: the config knobs that matter first

```bash
export CARD_READER_LLM_BASE_URL="http://your-server:8000/v1"   # OpenAI-compatible endpoint
export CARD_READER_LLM_API_KEY="dummy"                          # any non-empty string for self-hosted
export CARD_READER_EXTRACTION_MODEL="your-text-model"           # structured extraction
export CARD_READER_PHOTO_CLASSIFICATION_MODEL="your-vision-model"
# wkhtmltopdf must be on PATH unless you set CARD_READER_SKIP_DEP_CHECK=1
```

Defaults live in `src/config.py`, which also `load_dotenv()`s a `.env`
file at import and fails loudly at import time if `wkhtmltopdf` is
missing. OCR model weights download to `~/.cache/doctr/` on first call
(override with `DOCTR_CACHE_DIR`). See [Configuration](configuration.md)
for the full list.
