---
type: architecture-concept
title: "Text Extraction: Native Text Layer, docTR OCR, and the OCR Singleton"
description: "How pdf_text is produced per page: a PyMuPDF native-text probe first, docTR OCR only for image-only pages, an embedded-image bypass that skips pdfium re-rasterisation, subprocess-isolated PDFium rendering, and a thread/process-safe singleton predictor with CUDA-MPS-CPU device selection and CPU fallback."
tags: [ocr, doctr, pymupdf, pypdfium2, text-extraction, gpu, multiprocessing, caching]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-06T13:55:39.127Z
sources:
  - id: openwiki-source-23775c3de52f3ab95a13cb8b
    resource: repo://README.md
  - id: openwiki-source-15a20ab7b62c8d3ddaa0b753
    resource: repo://src/__init__.py
  - id: openwiki-source-8c87414da5c5215f2db87ba8
    resource: repo://src/nodes.py
  - id: openwiki-source-d49d9f1613e1b404af06a58f
    resource: repo://src/tests/test_parallel.py
generated: { by: "openwiki/0.9.0", at: "2026-12-06T13:55:39.127Z" }
---

# Text Extraction: Native Text Layer, docTR OCR, and the OCR Singleton

The text-extraction stage turns the downloaded PDF bytes (`state["pdf_content"]`)
into `state["pdf_text"]` — a single string that the extraction LLM consumes
verbatim. All of the logic lives in `src/nodes.py` behind two entry points:

- `extract_pdf_text(state)` — OCR-only node (used by the LangGraph path).
- `extract_pdf_and_photos(state)` — runs `_ocr_pdf` and
  `extract_property_photos` concurrently in a `ThreadPoolExecutor(max_workers=2)`;
  OCR is compute-bound (docTR/PyTorch), photo classification is I/O-bound
  (Ollama HTTP), and both open the PDF independently so they don't contend for
  PyMuPDF state.

The core function is `_ocr_pdf(content)`. Its design principle: **only pages
that need OCR pay for OCR**. Pages with a usable native text layer are read
directly (fast, lossless, no OCR errors on small glyphs); scanned/image-only
pages are OCR'd with docTR.

## Per-page decision flow

For each page, `_ocr_pdf` makes a three-way decision:

```mermaid
flowchart TD
    P["page i"] --> N["PyMuPDF get_text() and _is_native_text_useful()"]
    N -->|"native text layer useful"| V["use text verbatim (no OCR)"]
    N -->|"no usable text layer"| D["_dominant_page_image_bytes(doc, i)"]
    D -->|"dominant embedded image found"| E["pre-extract source image bytes via doc.extract_image(xref)"]
    D -->|"no dominant image"| R["_render_pages_with_pdfium: pdfium subprocess renders PNG at CARD_READER_OCR_RENDER_SCALE"]
    E --> M["recombine in page order"]
    R --> M
    M --> O["_ocr_page_images: docTR over DocumentFile.from_images"]
    V --> S["assemble final text"]
    O --> S
```

*Caption: Per-page routing inside `_ocr_pdf` — native text wins when usable;
otherwise the embedded-image bypass short-circuits pdfium re-rasterisation;
only the remainder renders through the pdfium subprocess. All OCR-bound pages
are batched into a single docTR call in document order.*

### 1. Native text probe: `_is_native_text_useful`

Each page's `page.get_text()` output is judged against two thresholds:

- `_NATIVE_TEXT_MIN_CHARS = 100` — the page must return at least 100 characters
  of text. Loose enough that a minimal cover-page text layer counts, tight
  enough that a few stray glyphs on a scan don't suppress OCR.
- `_NATIVE_TEXT_MIN_DIGIT_TOKEN_RATIO = 0.20` — at least 20% of
  whitespace-split tokens must contain a digit. This defends against
  *degenerate* text layers: the Henry County VA interactiveGIS cards place
  label boxes and value boxes as independent text objects, and PyMuPDF's
  reader-flow extraction silently drops entire value sections (HVAC, sale
  price). The result is text that is almost all label words — observed at
  ~15% digit-token ratio there, versus 29–37% on healthy cards (Wythe,
  Radford). Such pages are treated as image-only and re-OCR'd even though
  `get_text()` returned something.

The check is documented as necessary but not sufficient: a page with a
healthy digit ratio whose *values* were also dropped would slip through, but
no fixture exhibits that pattern (degenerate layouts tend to drop labels and
values together).

### 2. Embedded-image bypass: `_dominant_page_image_bytes`

For pages that failed the probe, `_ocr_pdf` first checks whether the page is
*just a wrapped scan image* — the shape produced by the ingestion stage's
image-scan path (`_images_to_pdf` embeds each fetched JPEG verbatim as one
PDF page, e.g. Richmond County VA cards). The bypass returns the embedded
image's raw bytes only when all of these hold:

- the page has at least one embedded raster image;
- the largest image (sorted by pixel area, largest first) has a bbox covering
  ≥ 70% of the page area — so a small inline figure can't be mistaken for the
  page. If the top image doesn't dominate, the function bails with `None`;
- the image has a real `xref` (inline images, `xref == 0`, can't be extracted
  with `doc.extract_image`, so the candidate loop skips to the next image);
- `doc.extract_image(xref)` succeeds and yields bytes.

The point is fidelity and speed: for a native-resolution scan embedded into a
same-size page, rendering the PDF page through pdfium at scale 4 (~288 DPI,
see below) inflates the OCR input by ~16× pixel count with zero added detail,
which dominates wall time. docTR accepts the extracted JPEG bytes directly via
`DocumentFile.from_images`, so the bytes are handed over verbatim — the main
reason wrapped-scan cards now finish in seconds instead of minutes.

### 3. pdfium subprocess rendering: `_render_pages_with_pdfium` / `_pdfium_render_worker`

Pages with no usable text layer and no dominant embedded image are rendered to
PNG in an **isolated subprocess**:

- `_pdfium_render_worker(content, page_indices, scale)` is the module-level
  entry point (defined at module level so the spawn context can pickle it into
  the child). It renders each requested page via `pdf[i].render(scale=scale)
  .to_pil()` and serialises it to PNG bytes.
- `_render_pages_with_pdfium` submits one such task to a single-worker
  `ProcessPoolExecutor` built on `multiprocessing.get_context("spawn")` and
  passes `_OCR_RENDER_SCALE`.

Two failure modes motivate out-of-process rendering:

1. **Thread safety.** PDFium's C API is not thread-safe, and the pipeline runs
   `_ocr_pdf` and `extract_property_photos` concurrently. A fresh subprocess
   is the only PDFium caller in its interpreter, so nothing can race.
2. **Segfault containment.** mupdf (PyMuPDF's backend) — and occasionally
   PDFium itself — have segfaulted on wkhtmltopdf-generated PDFs. A SIGSEGV in
   C code is fatal process-wide; in a subprocess it is fatal only to the
   subprocess, and the parent surfaces a clean `BrokenProcessPool` / exit code
   as an ordinary Python exception.

The **spawn** context (not fork) is deliberate: the child inherits no
copy-on-write state from the parent, avoiding the fork-after-threads deadlocks
docTR/PyTorch can trigger. (The photo path's `_clip_pdf_regions` uses the same
spawn/isolation pattern, but treats a crashed subprocess as "no inline photos"
rather than propagating — that path is covered in [Document
Ingestion](document-ingestion.md).)

Why pdfium rather than the already-open PyMuPDF document: mupdf has segfaulted
reproducibly on wkhtmltopdf-generated PDFs, while Chromium's PDFium handles
them cleanly and is the same renderer docTR uses natively, so output quality
is identical.

### Render scale: `CARD_READER_OCR_RENDER_SCALE`

`_OCR_RENDER_SCALE` defaults to **4** (`CARD_READER_OCR_RENDER_SCALE` env
override), i.e. ~288 DPI. The default scale 2 (~144 DPI) was rejected because
dense table grids on county cards make adjacent cell glyphs touch in the
rasterised image, causing the recogniser to emit spurious characters ("511E
BROWNTOWNF" for "511 BROWNTOWN"). Scale 4 is the tuned quality/cost balance;
raise it for cards with very small fonts.

### 4. OCR: `_ocr_page_images`

All OCR-bound pages — bypass-extracted bytes and freshly rendered PNGs alike —
are recombined in original page order (the render future only covers the
pdfium-rendered pages, which are consumed in sequence) and passed to
`_ocr_page_images`, which builds one `DocumentFile.from_images(images)` doc and
runs the singleton model over the whole batch in a single call. Per result
page, words are joined into lines and blocks are joined into a text block; one
string per page, in document order.

## Output format: `=== Page N ===` headers

`_ocr_pdf` assembles the final string from per-page texts:

- Empty pages are dropped.
- When **more than one page is populated**, every section gets a
  `=== Page N ===` header (1-based page number) followed by the text, and
  sections are joined with blank lines.
- When exactly one page is populated, the text is returned bare with no header.

The headers flow verbatim into the extraction prompt: `extract_data` passes
`pdf_text` as `document_text` into `EXTRACTION_PROMPT`, which tells the model
it is reading "raw OCR output ... layout artifacts" — the page markers are part
of that contract, not decoration. `extract_data` also skips the LLM entirely
when the text has fewer than 50 characters.

## The OCR singleton: `_get_ocr_model`

The docTR predictor is a process-wide singleton with layered locking
(`_OCR_MODEL` module global + `_OCR_MODEL_LOCK`):

```mermaid
flowchart TD
    C["caller: _get_ocr_model()"] --> F{"_OCR_MODEL set?"}
    F -->|yes| RET["return cached predictor (lock-free fast path)"]
    F -->|no| L1["acquire threading.Lock, re-check under lock"]
    L1 --> FL["flock exclusive lock on DOCTR_CACHE_DIR/.pcr-loader.lock (best-effort)"]
    FL --> BUILD["ocr_predictor(det_arch, reco_arch, pretrained, assume_straight_pages)"]
    BUILD --> DEV{"device selection: CUDA, else MPS unless disabled, else CPU"}
    DEV -->|"model.to(device) raises"| FB["move back to CPU, rebuild predictor on CPU if cleanup fails, empty CUDA cache, proceed on CPU"]
    FB --> STORE["store in _OCR_MODEL, release file lock"]
    DEV -->|"success"| STORE
```

*Caption: Lazy init of the shared docTR predictor — fast path, then
in-process lock, then cross-process file lock around the weight
download/load, with CPU fallback on any device-move failure.*

Key properties:

- **Lock-free fast path** once loaded. Without the lock, N threads racing on
  first use would all see `_OCR_MODEL is None`, all invoke docTR's downloader,
  and clobber each other writing the same weights file (manifests as
  "corrupted download, the hash of ... does not match its expected value").
- **Cross-process `fcntl.flock`** on `.pcr-loader.lock` inside the docTR cache
  dir guards the weight download for *separate processes* sharing a filesystem
  (e.g. Ray workers on one node). It is best-effort: if `fcntl` is unavailable
  (Windows), only the in-process lock applies. The lock is held for the entire
  `ocr_predictor()` call so docTR sees a stable filesystem while verifying /
  downloading weights; later processes find the file present and docTR's hash
  check makes their download a no-op.
- **Model architectures.** Detection uses `db_resnet50` and recognition
  `parseq` — docTR's highest-accuracy published options, chosen because a
  single misread character in dense small-glyph assessor cells (WYTHEVILLE →
  WYTHVILLE) can flip a field. Both are overridable via
  `CARD_READER_OCR_DET_ARCH` / `CARD_READER_OCR_RECO_ARCH`.
- **`assume_straight_pages=True`** skips docTR's rotation-correction/skew
  estimation pass — county cards are always upright, so the pass is pure
  overhead.

### Device selection and GPU memory behavior

Device resolution order: **CUDA → Apple-Silicon MPS → CPU**.

- `CARD_READER_DISABLE_MPS=1` is the escape hatch that forces CPU over MPS.
  Some docTR ops have historically lacked MPS kernels and silently fall back
  to CPU anyway, so MPS can add overhead instead of removing it — this flag
  opts out.
- If `model.to(device)` raises for **any** reason (not just OOM — the handler
  catches broad `Exception` to cover `CUDNN_STATUS_NOT_INITIALIZED`, driver
  mismatches, and MPS missing-op errors), the predictor may be left in a
  mixed-device state that silently corrupts inference. Recovery: force every
  parameter back to CPU; if even that move fails, rebuild the predictor from
  scratch on CPU; release CUDA cache (`torch.cuda.empty_cache()`) when the
  failed device was CUDA; then proceed on CPU with a warning.
- The README documents a further operational behavior: on an **NVIDIA H200
  the predictor caps its CUDA memory share at 80%** so a co-located LLM can
  use the rest of the GPU (the OCR and extraction models share one GPU in the
  reference deployment). Note this cap is not implemented in `src/` — it is a
  documented deployment-level behavior of the reference environment.

## Warming the model: eager daemon thread and `warm_ocr_cache()`

Model loading is lazy by default, but importing `nodes.py` also starts a
**background daemon thread** (`docTR-ocr-warm`) that calls `_eager_warm_ocr_model()`
→ `_get_ocr_model()` immediately:

- **Why:** when many threads / Ray actors call `read_property_card` shortly
  after import, they would otherwise all pile onto the first-call lock, and
  on a cache miss multiple *processes* would race on the same `.pt` path.
  Starting the load before any caller arrives means the download finishes
  once and later callers hit the populated singleton on the lock-free fast
  path.
- **Why a thread, not a blocking import-time call:** importing the module
  stays fast for code paths that never OCR (tests, dry runs). Errors are
  swallowed and logged — the lazy lock-protected path remains the fallback.
- **Spawn children skip it.** The pdfium render subprocesses re-import this
  module (to unpickle `_pdfium_render_worker`) but never need OCR; without a
  gate, every child would kick off a full docTR load before exiting. The gate
  is `multiprocessing.parent_process() is None` (true only in the main
  process) plus an opt-out env var `CARD_READER_NO_EAGER_WARM=1`.

The public `warm_ocr_cache()` (in `src/__init__.py`) is the explicit, blocking
version for deployment pre-warming: useful in short-lived workers (Ray,
Lambda, Celery) where per-process startup latency is visible, and to fail
fast on first deploy if weights can't be fetched (e.g. strict egress
firewalls). It is idempotent — re-uses an already-loaded predictor.
`src/tests/test_parallel.py` calls it before its 10-thread concurrency stress
test so the model-load tax doesn't contaminate the parallelism measurement.

## Cache directory: `DOCTR_CACHE_DIR`

Weights (~100 MB+) live in `_doctr_cache_dir()`: `$DOCTR_CACHE_DIR` if set,
otherwise `~/.cache/doctr/` (created on demand). Point `DOCTR_CACHE_DIR` at a
persistent/shared path so multiple workers on one host (or a pre-baked image)
share one downloaded copy — the loader file lock lives there too.

## Configuration reference

| Variable | Default | Effect |
|---|---|---|
| `CARD_READER_OCR_RENDER_SCALE` | `4` (~288 DPI) | pdfium render scale for OCR-bound pages |
| `CARD_READER_OCR_DET_ARCH` | `db_resnet50` | docTR detection architecture |
| `CARD_READER_OCR_RECO_ARCH` | `parseq` | docTR recognition architecture |
| `CARD_READER_DISABLE_MPS` | unset | `1` forces CPU instead of Apple-Silicon MPS |
| `CARD_READER_NO_EAGER_WARM` | unset | `1` disables the import-time warm thread |
| `DOCTR_CACHE_DIR` | `~/.cache/doctr/` | docTR weights + loader-lock directory |

## Tests worth knowing

- `src/tests/test_parallel.py` — 10 fixture cards processed concurrently in
  one process; verifies subprocess-isolated pdfium rendering doesn't race,
  pymupdf survives concurrent use, and the singleton serialises gracefully.
  Asserts no failures and wall time < sum of per-card times (i.e. real
  overlap, no global serialisation).
- `src/tests/test_fixtures.py` — drives `download_pdf` → parallel
  (`extract_property_photos`, `extract_pdf_text`) → `extract_data` over local
  fixture PDFs, asserting known facts per card.
- `src/tests/test_richmond_va_837.py` — the HTML-wrapped JPEG scan card that
  exercises the embedded-image bypass end to end (assertions deliberately
  lenient because OCR over fax-scanned grids is noisy).
- `src/tests/test_henry_va_interactivegis.py` — the degenerate-text-layer
  card whose digit-ratio probe sends it to OCR despite `get_text()` output.

## Related pages

- [Pipeline Overview](pipeline-overview.md) — where text extraction sits in
  the end-to-end flow and the import-time side effects.
- [Document Ingestion](document-ingestion.md) — how scan-image HTML becomes a
  one-image-per-page PDF (the shape the embedded-image bypass optimises for).
- [LLM Extraction](llm-extraction.md) — how `pdf_text` is consumed by the
  chunked extraction prompt.
- [Configuration](../configuration.md) — full environment-variable reference.
