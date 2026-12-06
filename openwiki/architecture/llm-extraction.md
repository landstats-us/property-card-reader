---
type: architecture
title: "LLM Extraction: Chunked CSV Format, Prompt, and Response Parsing"
description: "How _run_extraction_llm turns OCR'd property-card text into structured data: the ~14-chunk positional CSV output schema (EXTRACTION_CHUNKS), the EXTRACTION_PROMPT field-mapping guide, streaming via _stream_llm, and the defensive _parse_chunked_csv plus _coerce_types pipeline."
tags: [llm-extraction, chunked-csv, prompt-engineering, response-parsing, structured-output, property-cards]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-06T13:55:39.127Z
sources:
  - id: openwiki-source-8c87414da5c5215f2db87ba8
    resource: repo://src/nodes.py
  - id: openwiki-source-dade31cc37d9ff85e1516942
    resource: repo://src/tests/test_carroll_va_0000033118.py
generated: { by: "openwiki/0.9.0", at: "2026-12-06T13:55:39.127Z" }
---

# LLM Extraction: Chunked CSV Format, Prompt, and Response Parsing

The core LLM contract of this pipeline lives in [src/nodes.py](../../src/nodes.py):
`_run_extraction_llm` takes the OCR'd property-card text, prompts the model to
emit one **labelled CSV row per chunk** instead of one giant record, streams the
response, and parses it back into a typed dict. This page documents that
contract: the `EXTRACTION_CHUNKS` positional schema, the import-time drift
assert, the prompt's field-mapping guide, the streaming transport, and the
defenses baked into `_parse_chunked_csv` and `_coerce_types`.

For the surrounding node ordering (which extraction happens before/after the
LLM call), see [Pipeline Overview](pipeline-overview.md); for the value-repair
pass that runs immediately after extraction, see
[Post-Extraction Reconciliation](post-extraction-reconciliation.md).

## The chunked-CSV output schema

The model is asked to answer with one line per chunk of the form
`LABEL:cell1,cell2,...`, where the cells are values **positional within the
chunk** — the only ordering the model must get right.

`EXTRACTION_CHUNKS` defines 14 chunks covering the ~94 columns of
`combine.reftable_enriched` that the pipeline may populate. Each chunk caps
out at ≤ 10 cells:

| Chunk | Cells | Example columns |
|---|---|---|
| `IDS` | 4 | parcelid, parcelid2, taxacctnum, taxyear |
| `ZONE` | 7 | usecode, usedesc, zoningcode, zoningdesc, landusecode, landusedesc, taxdistrict |
| `BUILD` | 10 | yearbuilt, yearremodel, bldgsqft, livingarea, numfloors, ... |
| `ROOMS` | 6 | bedrooms, halfbaths, fullbaths, totalrooms, fireplaces, architecture |
| `HVAC` | 3 | heating, heatfuel, cooling |
| `STRUCT` | 8 | foundation, attic, atticsqft, ..., roofheight |
| `EXTERIOR` | 7 | fsagpfeet, siding, framing, basementsqft, ..., garagestalls |
| `VALUE` | 9 | imprvalue, landvalue, agvalue, totalvalue, ..., taxacres |
| `OWNER` | 5 | ownername, owneraddr, ownercity, ownerstate, ownerzip |
| `PARCEL` | 6 | parceladdr, parcelcity, ..., situsaddress, legaldesc |
| `LEGAL` | 4 | book, page, block, lot |
| `LOC` | 7 | house, category, near, house_number, road, unit, level |
| `FEAT1` | 9 | boatlift, boatdock, ..., carport |
| `FEAT2` | 9 | greenhouse, openporch, ..., workshop |

The source comment explains why chunking beats a single 94-cell row:

- A long-row positional format is brittle — the model would have to count to
  94 commas with most cells empty, and one missed comma shifts every
  subsequent field, corrupting the entire extraction.
- Chunking caps each row at ~10 cells, so the model only counts within a short,
  comprehensible block.
- An off-by-one in one chunk corrupts only that chunk's ~10 fields; per-chunk
  parsing is independent, so a malformed chunk doesn't poison neighbours.
- No per-field key strings are emitted (the original token-saving reason for
  going positional) — only ~14 short chunk labels per response.

> [!WARNING]
> **Do not reorder columns within a chunk, and do not add a chunk, without
> updating the prompt's CHUNKS section (driven by `EXTRACTION_CHUNKS`).** The
> LLM cannot recover from column-order drift: there are no key strings, so a
> shifted cell is silently mis-attributed to the wrong column. Per the source
> comment, adding a new chunk also requires updating the prompt's CHUNKS list.

### The drift assert

At import time, `src/nodes.py` flattens `EXTRACTION_CHUNKS` and asserts that
its columns are exactly `VALID_COLUMNS` — same set, no duplicates, same count:

```python
_chunk_columns = [c for _, cols in EXTRACTION_CHUNKS for c in cols]
assert set(_chunk_columns) == VALID_COLUMNS and len(_chunk_columns) == len(VALID_COLUMNS), (...)
del _chunk_columns
```

`VALID_COLUMNS` is the set of every reftable column the pipeline might
populate (parcel identifiers, valuation, owner, physical attributes, feature
booleans, etc.). The assert makes any drift between the positional schema and
the accepted-column vocabulary a hard import-time failure with a diagnostic
message listing missing/extra/duplicate columns, rather than a silent
mis-mapping at runtime. The property-card column vocabulary itself is
described in the [Property Card Data Model](../concepts/property-card-data-model.md).

## The extraction prompt

`EXTRACTION_PROMPT` is a single template with three render-time slots —
`{chunk_spec}`, `{chunk_example}`, and `{document_text}` — filled from the
precomputed module-level `_CHUNK_SPEC` / `_CHUNK_EXAMPLE` strings:

- `_build_chunk_spec` renders the CHUNKS section as one bullet per chunk:
  `- LABEL (N cells): col1, col2, ...`. The cell count is spelled out so the
  model has a single number to count toward.
- `_build_chunk_example` renders an illustrative full output using values from
  a real, verified Carroll County VA card (0000033118). Fields absent from
  that card appear as empty cells so the model sees the all-empty
  `,,,,` pattern explicitly rather than being tempted to invent placeholders.

The prompt also carries Rules (one line per chunk, every chunk present in
order even if all cells are empty; RFC-4180 quoting for cells containing
commas or quotes; single-line cells; bare commas for missing data with no
`N/A`/`0`/`-` substitutions; `NONE` only when literally shown on the card;
monetary integers without `$`/thousands separators; `YYYY-MM-DD` dates; no
JSON, markdown, fences, or commentary) and a per-field mapping guide.

### Field-mapping guide highlights (summary)

The authoritative guidance is the prompt text in [src/nodes.py](../../src/nodes.py);
the highlights below are why each rule exists:

- **Value invariants.** The prompt tells the model that
  `landvalue + imprvalue == totalvalue` MUST hold, that `imprvalue` covers
  improvements only (never land, never a per-building sub-row when a parcel
  total exists), and that land/improvement/total must all come from the same
  (most recent) assessment year. Downstream, `_reconcile_value_totals`
  enforces the sum arithmetically when the model still breaks it — see
  [Post-Extraction Reconciliation](post-extraction-reconciliation.md).
- **Zoning code preference.** When several short candidates appear near a
  "Zoning" label, prefer the longer, more specific code (e.g. `SF-2` over a
  bare `R`); on Travis County TX cards a bare single-letter code is a property
  *type* class, not the zoning classification.
- **yearbuilt vs effective year.** When multiple year fields exist (YrBlt,
  YrEff, Year Effective, ...), always use the original build year — the
  "effective year" is depreciation-adjusted and never the build year.
- Other notable rules: owner names printed across multiple lines are ONE
  `ownername` cell; `parceladdr*` is the property's physical location, not the
  owner's mailing address; heating-type abbreviations are expanded only when
  adjacent to a heating-system label, never from bare two-letter codes found
  elsewhere on the card; and heating/heatfuel can never equal each other.

### Caller-supplied context and no-think mode

`_run_extraction_llm(source_text, context)` accepts an optional
caller-supplied `context` string (carried in `AgentState["context"]`, see
[src/state.py](../../src/state.py)) and appends it to the rendered prompt as
an "Additional instructions:" block, letting callers steer the extraction
without touching the template.

The chat call always sends `_NO_THINK_EXTRA_BODY` as `extra_body`:

```python
_NO_THINK_EXTRA_BODY = {
    "chat_template_kwargs": {"enable_thinking": False},  # vLLM / sglang (Qwen3-style)
    "think": False,                                      # Ollama OpenAI-compat shim
    "reasoning_effort": "none",                           # some o-series / R1 templates
}
```

Different servers expose the same "no chain-of-thought" control under
different names, so all three are sent (unknown fields are ignored). This
matters because the chunked-CSV parser treats any prose before the structured
payload as noise: a model that emits a long ``<think>...</think>`` block
followed by a correct answer would still be fragile. The same flag is reused
on the non-streaming photo-analysis call in `fill_from_photo`.

## Streaming via `_stream_llm`

`_stream_llm(messages, label=...)` wraps
`_get_llm_client().chat.completions.create(...)` — a process-wide singleton
OpenAI client (double-checked locking, so extraction, parcelid-retry, and
photo-analysis calls share pooled HTTP connections and skip per-call TLS
handshakes) — with `stream=True`, `stream_options={"include_usage": True}`,
and the no-think `extra_body`. It returns the concatenated `content` deltas.

Reasoning tokens, when the server emits them, arrive as the non-standard
`reasoning_content` field on the delta. The function surfaces them live but
never includes them in the returned text — the parsers only ever see the
final answer.

The `CARD_READER_STREAM_TO_CONSOLE` environment variable (accepting
`1`/`true`/`yes`) additionally echoes each chunk to stderr as it arrives,
with reasoning tokens dimmed via ANSI escape codes. The flag is deliberately
decoupled from the log level, so watching live output doesn't also enable
verbose DEBUG logging elsewhere in the module. In all cases the call logs a
one-line INFO summary (prompt/output token counts, response chars, reasoning
chars). The server URL, API key, and model come from the `CARD_READER_LLM_*`
environment settings described in [LLM Server](../integrations/llm-server.md).

## Parsing defenses: `_parse_chunked_csv`

`_parse_chunked_csv(text, chunks)` converts the labelled-CSV response into a
dict of column → string value. Its defenses, in order:

1. **Think-block stripping** — `re.sub(r"<think>[\s\S]*?</think>", "", text)`.
2. **Code-fence stripping** — the first ```` ```...``` ```` block's contents are
   used if present.
3. **Line filtering** — lines without a colon, lines starting with JSON syntax
   (`{`, `}`, `[`), and lines whose label is not one of the known chunk labels
   are skipped silently. Labels are matched case-insensitively after stripping.
4. **RFC-4180 quoting** — the CSV portion of each line is parsed with
   `csv.reader` (delimiter `,`, quotechar `"`), so cells containing commas,
   quotes, or embedded newlines survive.
5. **Per-chunk pad/truncate** — a row with the wrong cell count is padded with
   empty strings or truncated to the expected length and logged as a WARNING;
   the whole chunk is never dropped.
6. **Whitespace collapse** — internal whitespace (including leaked newlines)
   in every cell is collapsed to single spaces.
7. **Placeholder filtering** — empty values and `_CSV_PLACEHOLDER_VALUES`
   (`N/A`, `NA`, `UNKNOWN`, `UNK`, `NULL`, `-`, `--`) are dropped rather than
   stored.
8. **First-write-wins** — on a key collision across chunks, the first value
   seen wins; later duplicates are ignored.

### Failure semantics

A malformed chunk loses **only its own fields**. If every line is skipped or
unrecognised, the dict comes back empty and the function raises `ValueError`
with a 500-char excerpt of the response — so the caller can retry. Partial
recognitions always return what was parsed; there is no all-or-nothing parse.

The prompt's "NONE is a real value" rule is enforced separately downstream:
`_drop_unverified_none` deletes any `NONE` string value whose token does not
actually appear in the OCR text, since the model occasionally substitutes
`NONE` for missing data despite instructions.

## Type coercion: `_coerce_types`

`_coerce_types` maps the string dict into the reftable's value types:

- Integer fields (taxyear, yearbuilt, bldgsqft, bedrooms, ...) and bigint
  money fields (imprvalue, landvalue, agvalue, totalvalue, saleamt,
  appraisedvalue, assessedvalue) are stripped of `$` and thousands commas and
  converted via `int(float(v))`.
- `taxacres` becomes a float.
- `saledate` is kept as a stripped string (dates are handled downstream).
- Other strings are upper-cased; `YES`/`TRUE` and `NO`/`FALSE` become Python
  booleans; placeholder strings are dropped; non-string non-None values pass
  through.
- Any field that raises `ValueError`/`TypeError` during coercion is logged as
  a WARNING and skipped — coercion failures never take down the extraction.

`_coerce_types` is also reused by the photo-analysis path (`fill_from_photo`),
which parses a JSON response and coerces the result the same way.

## End-to-end flow

```mermaid
flowchart TD
    ED["extract_data node"] --> RL["_run_extraction_llm(pdf_text, context)"]
    RL --> P["render EXTRACTION_PROMPT (chunk_spec, chunk_example, document_text, optional context)"]
    P --> SL["_stream_llm (streamed chat call, no-think extra_body)"]
    SL --> PC["_parse_chunked_csv (strip think/fences, pad/truncate, first-write-wins)"]
    PC -->|zero recognised fields| V["ValueError -> caller retries"]
    PC --> CT["_coerce_types"]
    CT --> RE["post-passes in extract_data (value reconciliation, parcelid retry, zoning/roof/extwall recovery, _drop_unverified_none)"]
```

The extraction request/response lifecycle: prompt assembly, streaming, parse,
and coercion before the reconciliation post-passes run.

`extract_data` invokes `_run_extraction_llm` once per property card, then
chains its repair passes (`_reconcile_value_totals`, `_retry_parcelid`,
`_recover_heatfuel_from_hvac_chunk`, and the zoning/roof/extwall/heatfuel
recoveries). A few of those passes exist precisely because a 3-cell chunk like
`HVAC:heating,heatfuel,cooling` is the most misalignment-prone one — e.g.
`_recover_heatfuel_from_hvac_chunk` moves a canonical fuel name out of a
neighbouring heating/cooling slot when heatfuel is missing.

## Configuration and operations

| Setting | Effect |
|---|---|
| `CARD_READER_LLM_BASE_URL` | OpenAI-compatible server URL (default `http://graybase:8000/v1`) |
| `CARD_READER_LLM_API_KEY` | API key (default `dummy` for local servers) |
| `CARD_READER_EXTRACTION_MODEL` | Model used for extraction, parcelid retry, and photo analysis |
| `CARD_READER_STREAM_TO_CONSOLE=1` | Echo streamed tokens (and dimmed reasoning) to stderr |

Timeouts: the singleton client is constructed with a 300-second default
timeout shared by all LLM calls.

## Testing

The per-county integration tests (e.g.
`src/tests/test_carroll_va_0000033118.py`) exercise the full contract end to
end — they fetch a real card PDF, run it through the graph against a live
model, and assert on extracted fields such as `ownername`, `parceladdr`, and
the value totals — and are skipped when the LLM server is unreachable. The
Carroll County card is also the source of the `_CHUNK_EXAMPLE` values embedded
in the prompt, so that test doubles as a guard that the example stays a valid
extraction.
