---
type: "Reference"
title: "LLM Server Integration: OpenAI-Compatible Endpoint and Vision Models"
openwiki_generated: true
verified:
  - by: openwiki/0.9.0
    at: 2026-12-06T13:55:39.127Z
sources:
  - id: openwiki-source-5f5b95b3d6a215fa02ceb945
    resource: repo://.env.example
  - id: openwiki-source-15a20ab7b62c8d3ddaa0b753
    resource: repo://src/__init__.py
  - id: openwiki-source-d502c275990c6476221bf080
    resource: repo://src/config.py
  - id: openwiki-source-8c87414da5c5215f2db87ba8
    resource: repo://src/nodes.py
  - id: openwiki-source-53d3ecb9906bf9d6b47598ef
    resource: repo://src/tests/conftest.py
  - id: openwiki-source-9bdb57410967d75a309acfa9
    resource: repo://src/tests/test_fixtures.py
  - id: openwiki-source-ca8a29dc9a0c4786409c38c9
    resource: repo://src/tests/test_html.py
generated: { by: "openwiki/0.9.0", at: "2026-12-06T13:55:39.127Z" }
---


# LLM Server Integration: OpenAI-Compatible Endpoint and Vision Models

The entire LLM surface of this project is one process-wide OpenAI SDK client
(`_get_llm_client` in `src/nodes.py`) pointed at an OpenAI-compatible
`/v1/chat/completions` endpoint. It serves three call types:

1. **Structured extraction** — streamed labelled-CSV generation using
   `CARD_READER_EXTRACTION_MODEL` (see [LLM Extraction](../architecture/llm-extraction.md)
   for the prompt/parsing side).
2. **Photo classification** — a non-streamed YES/NO vision check using
   `CARD_READER_PHOTO_CLASSIFICATION_MODEL` inside `extract_property_photos`.
3. **Photo-based field fill** — a non-streamed JSON vision call using
   `CARD_READER_EXTRACTION_MODEL` inside `fill_from_photo`.

```mermaid
flowchart TD
    CFG["src/config.py reads env: BASE_URL, API_KEY, model names"] --> CLI["_get_llm_client() double-checked singleton"]
    CLI --> EXT["_stream_llm: streamed extraction CSV, model EXTRACTION_MODEL"]
    CLI --> CLS["_is_property_photo: YES/NO vision, model CLASSIFICATION_MODEL"]
    CLI --> FILL["fill_from_photo: JSON vision, model EXTRACTION_MODEL"]
    EXT --> PARSE["chunked-CSV / JSON parsers (think blocks break parsing)"]
    CLS -->|"any exception returns False"| KEEP["photo dropped"]
    CLS -->|"YES"| KEEP2["photo kept for fill_from_photo"]
    FILL -->|"any exception returns data unchanged"| DATA["property_data (never overwrites)"]
```

The three call types through the shared singleton client; classification and
photo-fill failures degrade silently instead of aborting the pipeline.

## Configuration

`src/config.py` loads `.env` with `python-dotenv` and reads four variables at
import time:

| Variable | Default | Used for |
| --- | --- | --- |
| `CARD_READER_LLM_BASE_URL` | `http://graybase:8000/v1` | OpenAI client `base_url` |
| `CARD_READER_LLM_API_KEY` | `dummy` | OpenAI client `api_key` |
| `CARD_READER_EXTRACTION_MODEL` | `gemma4:26b-a4b-it-q8_0` | extraction + photo field fill |
| `CARD_READER_PHOTO_CLASSIFICATION_MODEL` | `gemma4:e2b` | YES/NO photo classification |

The default base URL points at a **self-hosted** server (`http://graybase:8000/v1`)
and the `dummy` API key is a convention: OpenAI-compatible shims (Ollama, vLLM,
sglang, TGI) typically ignore or accept any key, but the SDK requires a
non-empty one. Any server that speaks the `/v1/chat/completions` shape works —
Ollama's OpenAI-compat endpoint, vLLM, sglang, TGI, or OpenAI itself.

## The singleton client

`_get_llm_client(timeout=300.0)` lazily constructs one `openai.OpenAI` instance
and caches it in the module-level `_LLM_CLIENT`, guarded by double-checked
locking on `_LLM_CLIENT_LOCK`. The default timeout is 300 seconds; the photo
classifier overrides it to 60 seconds since a YES/NO verdict should not block
the pipeline for minutes. Reusing one client matters because the OpenAI SDK
pools HTTP connections internally — a fresh client per call would pay a
TLS handshake and connection setup for every image classified.

The client is created once per process at first use and never rebuilt, so
changing `CARD_READER_*` environment variables mid-process has no effect;
point the pipeline at a different server by restarting it.

## Streaming behavior (`_stream_llm`)

Extraction (and the parcel-id retry) goes through `_stream_llm`, which calls
`chat.completions.create` with `stream=True` and
`stream_options={"include_usage": True}`:

- Answer tokens accumulate in `chunks`; usage numbers are captured from the
  final event and logged as `prompt + output = total` tokens.
- **Reasoning tokens are separated.** Hybrid-reasoning backends (vLLM/sglang
  serving Qwen3, DeepSeek-R1, gemma4-thinking) emit a non-standard
  `reasoning_content` delta field. It is surfaced live to stderr but **never
  appended to the returned text** — the chunked-CSV and JSON parsers treat any
  extra prose as a hard parse failure.
- `CARD_READER_STREAM_TO_CONSOLE=1|true|yes` additionally mirrors every chunk
  to stderr in real time (reasoning dimmed via ANSI `\033[2m`), so generation
  can be watched without enabling module-wide DEBUG logging.
  `src/tests/conftest.py` sets this flag by default.

## Disabling "thinking": `_NO_THINK_EXTRA_BODY`

Every call — streamed or not — sends the same `extra_body`:

```python
_NO_THINK_EXTRA_BODY = {
    "chat_template_kwargs": {"enable_thinking": False},  # vLLM / sglang (Qwen3-style)
    "think": False,                                      # Ollama's OpenAI-compat shim
    "reasoning_effort": "none",                          # OpenAI-style servers
}
```

Different servers expose the same control under different names, so all three
spellings are sent and unknown fields are ignored. The reason it is mandatory:
the output parsers fail hard on a `<think>...</think>` block preceding the
structured payload, even when the answer itself is correct.

## Image encoding by magic bytes (`_image_data_url`)

Vision calls never upload files. Raw image bytes are base64-encoded into a
`data:{mime};base64,...` URL whose MIME subtype is sniffed from magic bytes:
PNG (`\x89PNG\r\n\x1a\n`), JPEG (`\xff\xd8\xff`), GIF (`GIF87a`/`GIF89a`), and
WEBP (`RIFF....WEBP`). Unrecognised formats fall back to `image/png` — most
servers sniff and decode anyway, but the declared type lets fast-path decoders
skip detection.

## Photo discovery and pre-filters (`extract_property_photos`)

Before any vision call, candidates are cheaply filtered out of the PDF with
PyMuPDF:

- Candidates are discovered per page via `page.get_image_info(xrefs=True)`.
- **Size filter:** images with either side below `MIN_DIM = 200` px are skipped.
- **Aspect filter:** aspect ratio above `MAX_ASPECT_RATIO = 4` is skipped
  (long banners, rules, logos).
- **Dedupe by xref:** repeated placements of the same embedded image (seen
  via `seen_xrefs`) are extracted and classified only once.
- **Inline images (`xref == 0`)** have no standalone object to extract. They
  are batched as `(page, bbox, native_width)` clips and rasterised by
  `_clip_pdf_regions` in a **spawned subprocess** — mupdf's `get_pixmap(clip=...)`
  has reproducibly segfaulted on wkhtmltopdf-generated PDFs, and a crash in the
  subprocess is contained: the parent just logs a warning and continues with
  no inline photos. The per-clip DPI is computed from the source image's native
  pixel width (clamped to `[_INLINE_CLIP_MIN_DPI=150, _INLINE_CLIP_MAX_DPI=600]`)
  because a fixed 150 DPI render would downsample a 2000+ px photo embedded in a
  3–4 inch region ~4×, and the vision classifier then rejects it.

Surviving candidates are classified in parallel with a
`ThreadPoolExecutor(max_workers=min(8, len(candidates)))`; `pool.map` preserves
order. The extra concurrency does not speed up inference (the server serializes
GPU work) but removes per-request network/scheduling overhead between
candidates.

## Classification: `_is_property_photo`

Each candidate's bytes are sent as one user message (text prompt + `image_url`
data URL) to `CARD_READER_PHOTO_CLASSIFICATION_MODEL` — a small vision model —
with `stream=False` and a 60 s timeout. The prompt demands a one-word YES or
NO: YES only for photographs of buildings, houses, structures, or land/lots;
NO for sketches, floorplans, maps, diagrams, logos, and charts. The verdict is
`answer.strip().upper().startswith("YES")`, so any affirmative-prefixed answer
counts.

**Failure semantics:** any exception from the endpoint (server down, timeout,
malformed response) logs a warning and returns `False` — a photo the pipeline
cannot verify is treated as *not a photo* and dropped, never as a hard
pipeline failure.

## Photo-based field fill (`fill_from_photo`)

`fill_from_photo(data, image_bytes)` is invoked by the public
`read_property_card` API (and tests) on the **first** property photo, and only
when `analyze_photo=True`. It:

- Computes the missing fields as `PHOTO_INFERABLE_FIELDS - set(data.keys())`
  (~20 photo-visible fields: `bldgtype`, `numfloors`, `architecture`, `extwall`,
  `roofstyle`, `roofcover`, `siding`, `pool`, `gazebo`, `carport`, `shed`,
  docks/boats, `solarium`, `hottub`, `patio`, `wooddeck`, porches, etc.) and
  skips the call entirely if none are missing.
- Calls the **extraction** model (not the classification model) with
  `PHOTO_ANALYSIS_PROMPT` listing the missing field names and the image data
  URL, demanding a bare JSON object.
- Parses with `_parse_json_response` and `_coerce_types`, then merges: a field
  is written only if it is in `PHOTO_INFERABLE_FIELDS`, not already present in
  `data`, and not a null/empty/zero value. **Fields already populated are
  never overwritten** — the photo can only add information.
- **Failure semantics:** any exception (including JSON decode errors) logs a
  warning and returns `data` unchanged.

## Tests: liveness probing and skipping

Integration tests do not mock the LLM server. Each test module defines a
`_ollama_reachable()` probe that issues `GET {CARD_READER_LLM_BASE_URL}/models`
through `httpx` with a 3 s timeout and marks the whole module
`pytest.mark.skipif` when the endpoint does not return HTTP 200. This lets the
suite run (and silently skip LLM-dependent tests) on machines with no LLM
server, while CI or local runs against a live server exercise the full
extraction, classification, and photo-fill paths end to end (see
`src/tests/test_fixtures.py` and `src/tests/test_html.py`).

## Extension points

- **Swapping servers:** change `CARD_READER_LLM_BASE_URL` /
  `CARD_READER_LLM_API_KEY` — anything speaking `/v1/chat/completions` works.
- **Model selection:** the extraction and classification models are
  independently configurable, so a cheap small model can handle YES/NO
  classification while a stronger one does extraction and photo fill.
- **Adding vision call types:** reuse `_get_llm_client()`, `_image_data_url()`,
  and `_NO_THINK_EXTRA_BODY`; follow the existing convention of degrading to a
  no-op on failure so one bad image cannot abort a run.
