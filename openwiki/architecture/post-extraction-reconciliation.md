---
type: architecture
title: "Post-Extraction Reconciliation and Recovery Passes"
description: "The deterministic post-pass pipeline extract_data runs after the LLM returns: value-total reconciliation, parcelid retry, label-anchored field recoveries, misplacement stripping, state/HVAC inference, and unverified-NONE dropping — plus the fill_from_photo vision fill."
tags: [post-extraction, reconciliation, data-recovery, ocr-heuristics, property-cards, llm-extraction]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-06T13:55:39.127Z
sources:
  - id: openwiki-source-15a20ab7b62c8d3ddaa0b753
    resource: repo://src/__init__.py
  - id: openwiki-source-8c87414da5c5215f2db87ba8
    resource: repo://src/nodes.py
  - id: openwiki-source-4c5b0311be74bbf5a9b695f1
    resource: repo://src/tests/test_charles_city_va.py
  - id: openwiki-source-fc68574b4ffbe3adda641f0e
    resource: repo://src/tests/test_henry_va_163930006.py
  - id: openwiki-source-1ef38d72bb57035ff11d30d7
    resource: repo://src/tests/test_henry_va_interactivegis.py
  - id: openwiki-source-fb439c7371457cd99a6a9548
    resource: repo://src/tests/test_richmond_va_837.py
generated: { by: "openwiki/0.9.0", at: "2026-12-06T13:55:39.127Z" }
---

# Post-Extraction Reconciliation and Recovery Passes

The chunked-CSV extraction described in [LLM Extraction](llm-extraction.md)
is powerful but noisy: on fax-scanned grid cards the model fragments
multi-word cells, drops values whose labels sit far from their values in the
OCR reading order, and occasionally substitutes `NONE` for missing data.
Everything in this page is the deterministic cleanup that runs **after** the
LLM returns, inside `extract_data` ([src/nodes.py](../../src/nodes.py)).
The passes are pure dict→dict functions anchored on regexes over the OCR
text — no additional model calls except two deliberate LLM re-queries
(`_retry_parcelid` and `fill_from_photo`).

Two cross-cutting conventions:

- **Every pass logs when it fires.** Recoveries log at `INFO`, overrides of
  LLM output and arithmetic corrections log at `WARNING`. These log lines
  ("heatfuel recovered from … label", "Value mismatch: land=… recomputing
  …", "Dropped N unverified 'NONE' value(s)") are the primary debugging
  signal for why a field holds the value it does.
- **Recoveries never overwrite good values.** Each pass fires only when the
  target field is missing, or holds a value the pass can prove wrong (a
  cover material in `roofstyle`, a fuel name in `cooling`).

## Short-circuit: fewer than 50 characters of text

Before anything runs, `extract_data` checks the input text:

```python
text = state.get("pdf_text", "") or ""
if len(text.strip()) < 50:
    logger.info("PDF yielded %d chars of text — skipping extraction", ...)
    return {"property_data": {}}
```

A card that yields under 50 non-whitespace characters (blank scan, wrong
PDF, OCR failure) returns empty `property_data` immediately — the extraction
LLM is never invoked and no post-pass runs. Downstream callers must handle
an empty dict.

## The pass ordering

The sequence in `extract_data` is deliberate, not cosmetic:

```mermaid
flowchart TD
    LLM["_run_extraction_llm (chunked CSV)"] --> RV["_reconcile_value_totals"]
    RV --> RP["_retry_parcelid (LLM re-query)"]
    RP --> HC["_recover_heatfuel_from_hvac_chunk"]
    HC --> HF["_post_extract_heatfuel (label-anchored)"]
    HF --> CH["_post_extract_heating_cooling_codes (C-HEAT / C-AIR)"]
    CH --> IA["_infer_heating_from_central_air"]
    IA --> ZN["_post_extract_zoning"]
    ZN --> RF["_post_extract_roof (roofstyle / roofcover)"]
    RF --> MS["_strip_misplaced_struct_values"]
    MS --> EW["_post_extract_extwall"]
    EW --> TA["_post_extract_taxacres"]
    TA --> BS["_post_extract_bldgsqft"]
    BS --> SZ["_infer_state_from_zip (ZIP prefix, county header)"]
    SZ --> DN["_drop_unverified_none"]
    DN --> OUT["property_data"]
```

The exact post-pass chain, in source order, is:
`_reconcile_value_totals` → `_retry_parcelid` →
`_recover_heatfuel_from_hvac_chunk` → `_post_extract_heatfuel` →
`_post_extract_heating_cooling_codes` → `_infer_heating_from_central_air` →
`_post_extract_zoning` → `_post_extract_roof` →
`_strip_misplaced_struct_values` → `_post_extract_extwall` →
`_post_extract_taxacres` → `_post_extract_bldgsqft` → `_infer_state_from_zip`
→ `_drop_unverified_none`, followed by an `INFO` "Extracted %d fields from
PDF text" summary.

Why specific pairs must stay adjacent and ordered:

- **Value reconciliation before parcelid retry.** `_reconcile_value_totals`
  only touches numbers; `_retry_parcelid` may spend a full LLM round-trip.
  Fixing the cheap deterministic invariant first means the (more expensive)
  retry prompt sees the corrected context, and value logic never runs on
  fields a retry could disturb.
- **Strip misplaced STRUCT values *before* extwall recovery.** The comment
  in `extract_data` states it directly: `_strip_misplaced_struct_values`
  removes an extwall value that is obviously a roof token ("GABLE",
  "COMP SHGLS") or a numeric/1-char artifact, *because* `_post_extract_extwall`
  returns immediately when extwall is already populated — a contaminated
  value would block the text-driven recovery from a real "Exterior Walls"
  label. The strip pass's docstring mirrors this: it drops contaminated
  values precisely because `_post_extract_roof` can recover the roof fields
  from text, so the values are redundant.
- **`_infer_heating_from_central_air` runs after the cooling passes.** It
  copies `cooling` into `heating`, so it must observe the final cooling
  value produced by `_post_extract_heating_cooling_codes` (which sets
  `cooling=CENTRAL AIR` from a "C-AIR" signal) rather than whatever the LLM
  originally emitted.
- **`_drop_unverified_none` runs last.** It deletes every `NONE` string
  value the OCR text does not literally contain, so it must run after every
  recovery that might have (or might not have) relied on a `NONE` — a
  fabricated `NONE` surviving into a recovered field is exactly what the
  pass exists to catch.
- **`_recover_heatfuel_from_hvac_chunk` before `_post_extract_heatfuel`.**
  The chunk-realignment pass moves a canonical fuel out of a mis-slotted
  heating/cooling cell; the label-anchored pass then only does label-scan
  work if heatfuel is *still* missing or wrong.

## `_reconcile_value_totals` — the sum invariant

Enforces `landvalue + imprvalue == totalvalue` using only integer values
(the pass ignores non-int/absent fields):

- **Two of three present:** compute the missing one arithmetically
  (`total = land + impr`, `impr = total − land`, `land = total − impr`);
  logs INFO.
- **All three present but `land + impr < total`:** one component is a
  sub-row — the dominant LLM failure mode is picking a single building's
  value on a multi-building parcel. The *smaller* of land/impr is assumed
  wrong and re-derived as `total − other`; logs WARNING.
- **`land + impr > total`:** total is presumed stale (older assessment
  year) or double-counted; trust the components and recompute
  `totalvalue = land + impr`; logs WARNING.

This is the arithmetic backstop for the value-invariant rule the extraction
prompt tells the model to obey (see
[LLM Extraction](llm-extraction.md)). The per-county tests assert the
outcome rather than the mechanism, e.g. `test_richmond_va_837.py`'s
`test_value_consistency` and `test_henry_va_163930006.py`'s exact
`land + impr == total` check.

## `_retry_parcelid` — one targeted LLM re-query

If `parcelid` is a string shorter than 3 characters, the pass re-queries the
LLM once with `PARCELID_RETRY_PROMPT`, which re-states the bad value, lists
plausible parcel-ID labels (Parcel ID, APN, PIN, GPIN, Tax Map, …), and
forbids ZIPs / tax account numbers / sale prices. It parses the answer with
`_parse_json_response`; a corrected value ≥ 3 chars is written **uppercased
and stripped**, otherwise the original is kept. Non-JSON answers log a
WARNING and keep the original. This is the only post-pass that can add an
extra LLM call (streamed with label `parcelid-retry`).

## Label-anchored recoveries

These passes regex-scan the OCR text near a known label and fill or correct
a field. Windows are deliberately wide because grid-style cards (Richmond
County VA, Henry County VA InteractiveGIS) print label rows and value rows
on separate lines, and docTR's reading order can interleave values from
adjacent regions.

- **`_post_extract_heatfuel`** — anchors on "Heat Fuel" / "Heating Fuel" /
  "Fuel Type" labels (`_HEATFUEL_LABEL_RE`, deliberately *not* a bare
  "fuel", to avoid fireplace entries like "B-FIREPLACE GAS"). When heatfuel
  is missing, it scans a 500-char window (`_HEATFUEL_VALUE_WINDOW`) for the
  first canonical token in `_HEATFUEL_TOKEN_MAP` (ELECTRIC, PROPANE, GAS,
  OIL, WOOD, SOLAR, COAL, NONE). When heatfuel already holds a canonical
  value, a *tight 60-char* window override corrects it only if the label
  cell clearly disagrees — narrow enough that a stray "GAS RANGE" far from
  the label doesn't fire. Recovers/overrides `heatfuel`.
- **`_post_extract_heating_cooling_codes`** — anchors on bare HVAC codes
  `C-HEAT` / `C-AIR` (Richmond County VA BUILDING SECTIONS row). Sets
  `heating=CENTRAL` / `cooling=CENTRAL AIR`; overrides an existing value
  only when it is missing or is itself a canonical fuel name (a fuel in a
  heating/cooling slot is a known misalignment).
- **`_post_extract_roof`** — anchors on "Roof Type/Material/Style/Cover"
  labels and scans a 300-char window for style tokens (`_ROOF_STYLE_TOKENS`:
  GABLE, HIP, GAMBREL, …) and cover tokens (`_ROOF_COVER_TOKENS`, including
  county abbreviations like "COMP SHGLS"). It fills missing fields *and*
  swaps proven-bad values: a cover material sitting in `roofstyle` (or a
  style word in `roofcover`) is corrected, which is exactly what happens
  when the LLM fragments "GABLE COMP SHGLS".
- **`_post_extract_zoning`** — anchors on a "zoning" label, scans a 150-char
  window for a letter-digit code (`_ZONING_CODE_RE`, e.g. `A-1`, `SF-2`,
  `PUD`) while skipping lookalike column headers via `_ZONING_BLOCKLIST`
  (CLASS, CODE, DESC…). Falls back to plain-word classifications
  (AGRICULTURAL, RESIDENTIAL, …) for counties like Charles City VA that
  print no code. No-ops when `zoningcode` is already set.
- **`_post_extract_taxacres`** — anchors on Acres/Acreage/Tax Acres labels
  and takes the first *decimal* token in a 120-char window. Bare integers
  are rejected on purpose: real cards rarely print acreage as an integer,
  while ZIPs, vision IDs, and unit counts are full of them. Sanity band:
  0.01–10000 acres.
- **`_post_extract_bldgsqft`** — walks `_BLDGSQFT_LABELS` in preference
  order (Total Living Area > Living Area > Heated SF > … > Total Area),
  taking the first plausible 3–5-digit integer (comma-tolerant) within an
  80-char window; sanity band 200–50000 sqft. Handles HTML-rendered cards
  (Stafford County VA) where the area row prints "Total Area\n1,050 1,050".
- **`_post_extract_extwall`** — anchors on "Exterior Walls/Cover/Finish",
  "Ext Walls", "Wall Type", "Siding Type" labels and scans an 80-char
  window for canonical materials in `_EXTWALL_TOKENS` (order matters:
  HARDIPLANK before bare PLANK-style patterns, "ALUMINUM SIDING" before a
  bare ALUMINUM). A 16-char suffix check (`_EXTWALL_LABEL_SUFFIXES`)
  rejects matches that are the leading word of a *label* ("Frame Type")
  rather than a value — the Wythe County VA column-aligned-card failure.
  Returns immediately when extwall is already set, which is why the strip
  pass runs first.
- **`_recover_heatfuel_from_hvac_chunk`** — no text anchoring; a pure
  realignment of the 3-cell HVAC chunk. When `heatfuel` is missing and
  `cooling` or `heating` holds a canonical fuel name, that slot is almost
  certainly misaligned: the value moves to `heatfuel` and is deleted from
  its source slot (observed patterns: `HVAC:,,ELECTRIC` and
  `HVAC:ELECTRIC,ELECTRIC`).

## Misplacement stripping

`_strip_misplaced_struct_values` deletes values that cannot belong to their
slot: `attic` values found in `_NON_ATTIC_VALUES` (roof/foundation/wall
materials), `extwall` values in `_NON_EXTWALL_VALUES` (roof covers/styles),
and `extwall` values that are 1–2 characters or digit-only ("1", "2.5") —
column-shift artifacts. It logs INFO per deletion and exists so the
subsequent `_post_extract_extwall` recovery isn't blocked.

## Inference fills

- **`_infer_state_from_zip`** fills `parcelstate`/`ownerstate` from any
  reliable signal, in order: (1) USPS 3-digit ZIP-prefix map
  (`_ZIP_PREFIX_TO_STATE`, covering all states + DC + APO/FPO) matched
  against `parcelzip`/`ownerzip`; (2) as a *parcelstate-only* fallback, an
  "X County, \<state\>" header in the OCR text (`_COUNTY_STATE_HEADER_RE` +
  `_STATE_NAME_TO_ABBREV`, accepting full names or 2-letter abbrevs) — for
  cards whose address line is street+ZIP only. `ownerstate` is deliberately
  not taken from the county header because it is more reliably bound to
  `ownerzip`.
- **`_infer_heating_from_central_air`** copies a CENTRAL cooling value into
  `heating` only when all four conditions hold: heating empty, cooling
  contains "CENTRAL", the OCR text actually contains a "Central Air"/
  "Central A/C" token (don't trust an invented cooling value), and the AC
  percentage is *not* explicitly zero. The zero-suppression exists for
  Henry County VA mobile-home layouts printing "Central Air % 0" — the
  option row exists but no AC is installed.

## `_drop_unverified_none`

The prompt instructs the model to emit `NONE` only when the card literally
shows it, but the model sometimes fabricates it (especially for
heatfuel/cooling/basement). If no case-insensitive `none` token appears
anywhere in the OCR text, every field whose value is the string "NONE" is
deleted and the deletions are logged as an INFO list.

## `fill_from_photo` — the vision pass

`fill_from_photo(data, image_bytes)` runs **outside** `extract_data` — it is
invoked by `read_property_card(..., analyze_photo=True)`
([src/__init__.py](../../src/__init__.py)) on the first embedded property
photo, and directly by the fixture tests. It:

- computes `missing = PHOTO_INFERABLE_FIELDS − data.keys()` (the set covers
  visually plausible fields: bldgtype, numfloors, architecture, extwall,
  roofstyle, roofcover, siding, pool, carport, docks, decks, porches, …);
  skips entirely with an INFO log when nothing is missing;
- sends `PHOTO_ANALYSIS_PROMPT` plus the image (as a data URL) to the same
  `CARD_READER_EXTRACTION_MODEL` as a non-streaming chat call with the same
  no-think `extra_body`, asking for JSON only;
- parses via `_parse_json_response` + `_coerce_types`; any failure logs a
  WARNING and returns the data unchanged (photo analysis can never corrupt
  a good extraction);
- merges only fields that are in `PHOTO_INFERABLE_FIELDS`, not already
  present, and non-empty/non-zero — **fields already populated are never
  overwritten**.

Note it runs *after* all reconciliation: since it won't overwrite existing
keys, the post-pass output both protects the recovered values and defines
exactly which fields the photo is allowed to fill.

## Configuration and operations

| Knob | Effect on this page's passes |
|---|---|
| `CARD_READER_EXTRACTION_MODEL` | Model used by `_retry_parcelid` and the `fill_from_photo` vision call (both share the extraction model) |
| Python `logging` level for `src.nodes` | INFO/WARNING pass-fired lines are the debugging signal; raise the level to trace which heuristic fired on a card |

There are no env flags gating individual recovery passes — they are always
on, and their behavior is governed by the module-level regex/token tables
(`_HEATFUEL_TOKEN_MAP`, `_ROOF_STYLE_TOKENS`, `_EXTWALL_TOKENS`,
`_BLDGSQFT_LABELS`, `_ZIP_PREFIX_TO_STATE`, …). Tuning a heuristic means
editing those tables plus the corresponding county test.

## Testing: the per-county tests are the spec

Each heuristic's intended behavior is pinned by a per-county integration
test under `src/tests/` (they need a live Ollama endpoint and skip when it's
unreachable — see [Integration Tests](../testing/integration-tests.md)):

- `test_richmond_va_837.py` — label-vs-value-row cards: heating/cooling from
  C-HEAT/C-AIR codes, heatfuel from "FUEL TYPE ELECTRIC", roofstyle/roofcover
  from "Roof Type/Material", zoning A-1, and the value-sum invariant.
- `test_henry_va_interactivegis.py` — heating inferred as CENTRAL from the
  "Central Air" signal when no heating-delivery cell exists.
- `test_henry_va_163930006.py` — the negative case: "Central Air % 0" with
  no HVAC must *not* produce CENTRAL cooling or inferred heating (a stray
  "HP" district code must not become HEAT PUMP).
- `test_charles_city_va.py` — plain-word zoning fallback (`AGRICULTURAL`).
- `test_fixtures.py` — the fixture-matrix runner asserts `extwall`,
  `roofcover`, `heatfuel`, `taxacres`, and exact value sums across a dozen
  Virginia/Texas cards, and exercises `fill_from_photo` on extracted photos.

When changing a window size, token table, or firing condition, update the
matching county test first — it encodes the card layout the heuristic was
written for.

## Related pages

- [LLM Extraction](llm-extraction.md) — the chunked-CSV prompt/parse contract
  whose failure modes these passes repair.
- [Document Ingestion](document-ingestion.md) — how `pdf_text` (the anchor
  text every recovery scans) is produced.
- [Integration Tests](../testing/integration-tests.md) — how the per-county
  behavioral specs are run.
