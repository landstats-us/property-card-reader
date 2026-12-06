---
type: data-model
title: "Data Model: Property Fields, Chunks, and Pipeline State"
description: "Reference for the pipeline's two data contracts: the 94-column VALID_COLUMNS schema for combine.reftable_enriched, grouped into 14 extraction chunks by an import-time bijection assert, and the AgentState TypedDict carried across pipeline nodes including the property_photos dict shape."
tags: [data-model, extraction-schema, agent-state, chunked-csv, property-card]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-06T13:55:39.127Z
sources:
  - id: openwiki-source-15a20ab7b62c8d3ddaa0b753
    resource: repo://src/__init__.py
  - id: openwiki-source-11b9d806fcc6dd6e7747ed87
    resource: repo://src/main.py
  - id: openwiki-source-8c87414da5c5215f2db87ba8
    resource: repo://src/nodes.py
  - id: openwiki-source-bb433869a180cbd678e4338e
    resource: repo://src/state.py
generated: { by: "openwiki/0.9.0", at: "2026-12-06T13:55:39.127Z" }
---

# Data Model: Property Fields, Chunks, and Pipeline State

This page documents the two data contracts that structure the
[card reader pipeline](../architecture/pipeline-overview.md):

1. **The extraction schema** — `VALID_COLUMNS` (the 94 columns of
   `combine.reftable_enriched` the pipeline may populate) and
   `EXTRACTION_CHUNKS`, which groups those columns into 14 short,
   labelled chunks for the LLM's positional-CSV output format.
2. **`AgentState`** — the `TypedDict` handed from node to node as the
   PDF is downloaded, OCR'd, photographed, and extracted.

Both live in `src/nodes.py` and `src/state.py`. The chunk/column
relationship is what the [LLM extraction](../architecture/llm-extraction.md)
page describes at runtime; this page is the field-level reference.

## AgentState

`AgentState` (`src/state.py`) is the single state contract of the
LangGraph pipeline. Every field is initialized by callers (the CLI in
`src/main.py` and the `read_property_card` API in `src/__init__.py`)
and then filled incrementally: each node receives the full state and
returns a partial dict that the caller merges with `state.update(...)`.

| Field | Type | Written by | Purpose |
|---|---|---|---|
| `pdf_url` | `str` | caller | Source URL; used by `download_pdf` and the non-card content checks |
| `pdf_bytes` | `bytes \| None` | caller | Optional pre-downloaded PDF; skips the HTTP fetch |
| `pdf_content` | `bytes` | `download_pdf` | PDF bytes (HTML pages are converted via pdfkit first) |
| `pdf_text` | `str` | `extract_pdf_and_photos` | OCR'd markdown text of the PDF |
| `property_photos` | `list[dict]` | `extract_property_photos` | Classified property photos (dict shape below) |
| `property_data` | `dict[str, Any]` | `extract_data` | Extracted property fields keyed by `VALID_COLUMNS` name |
| `result` | `str` | — | Declared and initialized by callers, but no current pipeline node writes it |
| `context` | `str \| None` | caller | Extra caller-supplied instructions appended to the extraction prompt |

`extract_pdf_and_photos` merges two parallel results into one update —
page-level OCR (docTR, CPU/GPU-bound) and photo classification (Ollama
vision model, I/O-bound) run concurrently in a two-worker
`ThreadPoolExecutor`, each opening the PDF independently so they never
share PyMuPDF state. The compiled LangGraph in `src/graph.py` wires
`download_pdf → extract_pdf_text → extract_data`; the API path in
`src/__init__.py` uses `extract_pdf_and_photos` instead.

```mermaid
flowchart TD
    CALLER["caller initializes state"] --> DL["download_pdf"]
    DL -->|"pdf_content"| OCR["OCR + photo classification (parallel)"]
    OCR -->|"pdf_text + property_photos"| EXT["extract_data"]
    EXT -->|"property_data"| OUT["read_property_card returns data + first photo bytes"]
```

*State lifecycle: which nodes write which AgentState fields, in order.*

## VALID_COLUMNS: the 94-column target schema

`VALID_COLUMNS` (`src/nodes.py`) is a set of every column of
`combine.reftable_enriched` the pipeline may populate for a parcel —
parcel identifiers, zoning, building attributes, rooms, HVAC,
structure, exterior, valuations, owner, parcel address, legal
description, location descriptors, and outbuilding features. It is the
authoritative field vocabulary: keys in `property_data` are drawn from
this set, and downstream reconciliation functions
(see [post-extraction reconciliation](../architecture/post-extraction-reconciliation.md))
operate on these exact names.

## EXTRACTION_CHUNKS and the bijection invariant

Rather than asking the LLM for one 94-cell positional row (brittle: a
single missed comma shifts every subsequent field), the extraction
prompt requests **one labelled CSV row per chunk**:

```text
LABEL:cell1,cell2,...
```

Each chunk caps a row at ≤10 cells, so the model only counts within a
short block, an off-by-one corrupts at most ~10 fields, and per-chunk
parsing is independent.

`EXTRACTION_CHUNKS` is a tuple of `(label, columns)` pairs. The
chunk-to-column mapping is exactly:

| Chunk | Cells | Columns (in output order) |
|---|---|---|
| `IDS` | 4 | parcelid, parcelid2, taxacctnum, taxyear |
| `ZONE` | 7 | usecode, usedesc, zoningcode, zoningdesc, landusecode, landusedesc, taxdistrict |
| `BUILD` | 10 | yearbuilt, yearremodel, bldgsqft, livingarea, numfloors, numbldgs, numunits, bldgtype, bldgquality, bldgcondition |
| `ROOMS` | 6 | bedrooms, halfbaths, fullbaths, totalrooms, fireplaces, architecture |
| `HVAC` | 3 | heating, heatfuel, cooling |
| `STRUCT` | 8 | foundation, attic, atticsqft, intwall, extwall, roofstyle, roofcover, roofheight |
| `EXTERIOR` | 7 | fsagpfeet, siding, framing, basementsqft, attgaragesqft, detgaragesqft, garagestalls |
| `VALUE` | 9 | imprvalue, landvalue, agvalue, totalvalue, appraisedvalue, assessedvalue, saleamt, saledate, taxacres |
| `OWNER` | 5 | ownername, owneraddr, ownercity, ownerstate, ownerzip |
| `PARCEL` | 6 | parceladdr, parcelcity, parcelstate, parcelzip, situsaddress, legaldesc |
| `LEGAL` | 4 | book, page, block, lot |
| `LOC` | 7 | house, category, near, house_number, road, unit, level |
| `FEAT1` | 9 | boatlift, boatdock, boathouse, pool, gazebo, irrigation, riprap, solarium, carport |
| `FEAT2` | 9 | greenhouse, openporch, enclporch, sauna, wooddeck, hottub, patio, shed, workshop |

Immediately after the definition, an **import-time assert** enforces a
strict bijection between the flattened chunk columns and
`VALID_COLUMNS`:

```python
assert set(_chunk_columns) == VALID_COLUMNS and len(_chunk_columns) == len(VALID_COLUMNS)
```

The assertion checks set equality *and* length, so it fails on missing
columns, extra (unknown) columns, **and** duplicates, with an error
message naming each category. The module cannot import if the two
structures drift — the schema is verified before any request runs.

The prompt itself does not duplicate the schema by hand: the `CHUNKS`
section (`_CHUNK_SPEC`) and the worked output example
(`_CHUNK_EXAMPLE`) are both **generated from `EXTRACTION_CHUNKS`** at
import time, so the spec and example always match the data structure.
The example is built from a real verified extraction and shows empty
cells explicitly, teaching the model the all-empty pattern. Column
*order* within a chunk, however, is prompt-visible only: reordering a
chunk's columns without regenerating the prompt would silently
mis-attribute fields, which is why the code comments mark it a
do-not-do.

## Parsing, placeholders, and type coercion

`_run_extraction_llm` streams the model response, then:

1. **`_parse_chunked_csv`** turns the labelled-CSV text into a raw
   dict. Defenses: strips `<think>` blocks and markdown fences, skips
   lines without a colon or with an unknown label, uses `csv.reader`
   for RFC-4180 quoting, **pads/truncates** short or long rows (with a
   WARNING) rather than dropping the chunk, collapses internal
   whitespace, and applies first-write-wins on key collisions. Empty
   cells and placeholder strings from `_CSV_PLACEHOLDER_VALUES`
   (`""`, `N/A`, `NA`, `UNKNOWN`, `UNK`, `NULL`, `-`, `--`) are
   filtered here — **absent means absent, never a fake value**. It
   raises `ValueError` only when the entire response yields zero
   recognised fields, so the caller can retry.
2. **`_coerce_types`** types the values for downstream use:
   - Integer fields (counts, years, square footages — `taxyear`,
     `yearbuilt`, `bldgsqft`, `bedrooms`, `garagestalls`, etc.) and
     money fields (`imprvalue`, `landvalue`, `totalvalue`, `saleamt`,
     `appraisedvalue`, `assessedvalue`, `agvalue`) are cast to `int`
     after stripping `,` and `$` artifacts.
   - `taxacres` is cast to `float`.
   - `saledate` stays a stripped string.
   - Other string values are uppercased; `YES`/`TRUE` become `True`
     and `NO`/`FALSE` become `False`.
   - `_PLACEHOLDER_STRINGS` (`N/A`, `NA`, `UNKNOWN`, `UNK`, `NULL`,
     `-`, `--`) are dropped again as a second line of defense, and any
     value that fails coercion is skipped with a warning.

So after `_run_extraction_llm`, `property_data` values are `str`
(uppercased), `int`, `float`, or `bool` — never placeholder text.
`_reconcile_value_totals` and the rest of the reconciliation chain then
run before `extract_data` returns `{"property_data": data}`.

## property_photos: dict shape and selection

`extract_property_photos` returns
`{"property_photos": photos}`, where each surviving photo is:

```python
{"page": int, "width": int, "height": int, "ext": str, "bytes": bytes}
```

- **Discovery:** candidate images come from `page.get_image_info` and
  are filtered by size and aspect ratio — smallest side ≥ 200 px,
  long/short side ratio ≤ 4 (long banners are skipped). Embedded
  images are deduplicated by xref; inline images (xref == 0) are
  rasterized via clipped page regions in an isolated subprocess so a
  mupdf segfault is contained rather than fatal.
- **Classification:** candidates are classified in parallel (up to 8
  threads) by the Ollama vision model (`_is_property_photo`); only
  actual photographs of properties/buildings/land survive. A
  classification failure is treated as "not a photo", never as an
  error.

`read_property_card` consumes this contract directly: it returns the
`bytes` of the first photo (or `None`), and with `analyze_photo=True`
sends that image to the extraction model to fill visually inferable
fields.

## Adding a new field safely

The drift assert makes schema extension a four-step, self-checking
procedure:

1. Add the column name to `VALID_COLUMNS`.
2. Add it to the correct chunk in `EXTRACTION_CHUNKS` (chunks are
   capped near 10 cells; prefer the semantically nearest chunk).
3. Add a `field type -- guidance` entry to the field mapping guide in
   `EXTRACTION_PROMPT`.
4. If the field is numeric, add it to the appropriate
   int/bigint/float set in `_coerce_types`.

The `_CHUNK_SPEC` and `_CHUNK_EXAMPLE` prompt sections regenerate
automatically from `EXTRACTION_CHUNKS`, so no prompt-fragment edits
are needed for steps 1–2. If you add the column to `VALID_COLUMNS`
but forget the chunk (or vice versa), the import-time assert fails
loudly with the missing/extra/duplicate column names — the omission is
caught at import, not at 3 a.m. in production. Do **not** reorder
columns within an existing chunk relative to the prompt's guidance
without re-checking extraction behavior; positional drift within a
chunk is invisible to the assert.

## Related pages

- [Pipeline Overview](../architecture/pipeline-overview.md)
- [LLM Extraction](../architecture/llm-extraction.md)
- [Post-Extraction Reconciliation](../architecture/post-extraction-reconciliation.md)
