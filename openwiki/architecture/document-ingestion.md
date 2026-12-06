---
type: "Reference"
title: "Document Ingestion: Download, Content Triage, and HTML-to-PDF Rendering"
openwiki_generated: true
verified:
  - by: openwiki/0.9.0
    at: 2026-12-06T13:55:39.127Z
sources:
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
  - id: openwiki-source-ca8a29dc9a0c4786409c38c9
    resource: repo://src/tests/test_html.py
  - id: openwiki-source-fb439c7371457cd99a6a9548
    resource: repo://src/tests/test_richmond_va_837.py
generated: { by: "openwiki/0.9.0", at: "2026-12-06T13:55:39.127Z" }
---


# Document Ingestion: Download, Content Triage, and HTML-to-PDF Rendering

Ingestion is the first pipeline stage (`download_pdf` in [src/nodes.py](repo://src/nodes.py)): it turns a URL (or pre-fetched bytes) into a single PDF blob in `state["pdf_content"]` that every downstream stage — text extraction, OCR, photo classification, LLM extraction — consumes. See [Pipeline Overview](pipeline-overview.md) for where this fits in the LangGraph, and [Text Extraction & OCR](text-extraction-ocr.md) for what happens to the bytes afterwards.

## Responsibilities

- **Fetch** the document over HTTP with permissive client settings (browser UA, redirects, `verify=False`) so county assessor sites with expired/broken TLS or naive anti-bot filters still download.
- **Triage** the downloaded bytes: pass real PDFs through, reject content that provably cannot contain a property card, and convert HTML pages to PDF.
- **Fail fast** with `NotAPropertyCardError` before any expensive OCR/LLM work when the URL is a GIS service endpoint, an XML/SOAP response, or a raw image.
- **Route HTML** through one of two conversion strategies depending on whether the page is an image-scan wrapper or a rich server-rendered assessor report.

Callers: the LangGraph in [src/graph.py](repo://src/graph.py) wires `download_pdf` as the entry node; the CLI ([src/main.py](repo://src/main.py)) and the public helpers `read_property_card` / `read_property_card_from_url` in [src/__init__.py](repo://src/__init__.py) call it (or its helpers) directly.

## Download: httpx with a browser UA and TLS verification off

`download_pdf` short-circuits when the caller supplied `state["pdf_bytes"]` (pre-downloaded content); otherwise it fetches `state["pdf_url"]` with:

- a 60-second timeout and `follow_redirects=True`;
- `verify=False` — county assessor sites frequently ship broken or expired certificates, and the module also silences the resulting `Unverified HTTPS request` / `InsecureRequestWarning` noise at import time so the logs stay readable. This is a deliberate security trade-off for ingestion breadth.
- the `_BROWSER_UA` header (a Chrome/macOS UA string). Sites like `propertysearch.arlingtonva.us` reject the default `python-httpx/X.Y.Z` UA with HTTP 403, so the pipeline spoofs a plausible browser instead of failing on basic anti-bot heuristics.

Any non-2xx response propagates as an httpx error via `resp.raise_for_status()` — only content-level dead ends become `NotAPropertyCardError`.

## Content sniffing

Three tiny predicates classify the bytes:

- `_is_pdf(content)` — `content[:5] == b"%PDF-"`. Magic-byte check only; no structural validation.
- `_looks_like_xml_service_response(content)` — the whitespace-stripped, lowercased first 512 bytes start with one of the `_NON_CARD_CONTENT_SIGNATURES` (`<?xml`, `<wms_capabilities`, `<wfs_capabilities`, `<wcs_capabilities`, `<servicedescription`, `<arcgis_rest_endpoint`, `<ogc:`, `<soap:`, `<soapenv:`).
- `_looks_like_html(content)` — the head starts with `<!doctype html` or `<html`, or (permissive fallback) starts with `<` without matching an XML-service signature.

## Pre-flight card check: `NotAPropertyCardError`

Immediately after download, `download_pdf` calls `_check_is_property_card(url, content)`, which raises `NotAPropertyCardError` (a `ValueError`) when the target cannot possibly hold extractable property data:

1. Real PDFs (`_is_pdf`) always pass.
2. URLs whose **path** matches `_NON_CARD_URL_PATH_RE` (`/geoserver/`, `/arcgis/rest/`, `/arcgis/services/`, `mapserver`, `featureserver`, `imageserver`, `/wms`, `/wfs`, `/wcs`, `/wmts`) raise. Matching is path-only, not host, so a county hostname that happens to contain such a substring is not blocked.
3. Bodies matching `_looks_like_xml_service_response` raise — GIS capabilities documents, SOAP envelopes, raw API XML have no card data.
4. Anything that is neither PDF nor HTML (a bare map tile, arbitrary binary) raises, with the first 32 bytes included in the message for debugging.

The point is fail-fast economics: these dead ends are detected in milliseconds instead of after a 30-second OCR + LLM pass that would return an empty extraction. Both public entry points (`read_property_card`, `read_property_card_from_url`) catch the error, log a warning, and return `({}, None)` — a "not a card" URL is treated as a benign skip, not a crash.

## HTML-to-PDF: two paths in `_html_to_pdf`

If the content is HTML (not a PDF), `download_pdf` converts it via `_html_to_pdf`, which chooses between two strategies:

### Path 1 — image-scan bypass (`_extract_scan_image_urls` + `_images_to_pdf`)

Some assessor sites (e.g. richmondcountypropertycards.com) serve the paper card as an HTML wrapper around one or more JPEG scans. Running those through wkhtmltopdf is destructive: wkhtmltopdf re-encodes the JPEG into the rendered PDF, then pypdfium2 re-rasterises that PDF for OCR — two lossy passes that wipe out thin glyphs (the "1" in an "A-1" zoning code, for example). So when the scan heuristic fires, the images are fetched **directly** and embedded into a PDF at native resolution.

`_extract_scan_image_urls(html, base_url)` returns resolved image URLs only when **both** conditions hold:

1. At least one `<img>` has a raster-scan `src` (`.jpg/.jpeg/.png/.tif/.tiff`, not a `data:` URI) that is not branding chrome — `_SCAN_IMG_BLACKLIST_RE` filters out `logo|icon|banner|spacer|pixel|favicon|sprite|background|placeholder`. This matters for rich-data pages like Arlington's property search, which embed a county logo: without the filter the logo would falsely qualify the page as image-only and route it through the scan bypass instead of wkhtmltopdf.
2. After stripping `<script>`, `<style>`, comments, and all tags, the body text is shorter than `_SCAN_IMG_TEXT_THRESHOLD = 1000` non-whitespace characters.

The threshold is calibrated on two known county sites: image-scan wrappers like Richmond County have only a few hundred characters of header/disclaimer boilerplate (~860 chars), while rich assessor pages like Arlington have thousands (~1467 chars) of real data text. 1000 sits between them. The heuristic is deliberately conservative — any uncertainty falls through to the wkhtmltopdf path.

`_images_to_pdf` then downloads each URL (same browser-UA, `verify=False` client settings), flattens non-RGB/L modes to RGB (PDF can't carry alpha), and writes them with `PIL`'s `save(format="PDF")` — PIL embeds JPEG data verbatim, so the later pypdfium2 render is a pure upsample with no extra quality loss vs. the source scan.

### Path 2 — rich HTML via wkhtmltopdf (`pdfkit`)

For server-rendered assessor reports with real text and tables, the HTML is handed to wkhtmltopdf through `pdfkit.from_string(html_str, False, options=...)` — the whole page goes in on stdin so wkhtmltopdf doesn't re-download it (which would lose session state and trip anti-bot measures):

- A `<base href="<url>">` tag is injected into `<head>` (or prepended if there is no head) so wkhtmltopdf can resolve relative and protocol-relative sub-resource URLs.
- `load-error-handling: ignore` and `load-media-error-handling: ignore` keep the render alive when sub-resources still fail to fetch.
- JavaScript stays **enabled** with `"javascript-delay": "4000"`. Several sites (Stafford County VA's PublicAccessNow cards, Tyler/Aumentum-rendered pages) populate value-history / sales-history tables via on-load JS; with JS disabled those tables render as bare headers and the LLM has nothing to extract. Stafford's `$.ajax` completes in ~1.2–1.8s; 4000 ms is stable in repeated runs while keeping render time acceptable. Tabbed detail panels (Floor Areas, Exterior Features) remain in the rendered flow because wkhtmltopdf prints the full document, not just the active tab.

## Decision flow

```mermaid
flowchart TD
    A["content (downloaded bytes or pdf_bytes)"] --> B{"_is_pdf?"}
    B -- yes --> P["pdf_content = bytes"]
    B -- no --> C["_check_is_property_card"]
    C -- "GIS URL path, XML/SOAP, or raw image" --> E["raise NotAPropertyCardError"]
    C -- "HTML passes" --> D["_extract_scan_image_urls"]
    D -- "scan candidate found" --> F["_images_to_pdf: fetch JPEGs, embed losslessly"]
    D -- "rich text over threshold or no scan images" --> G["inject base href, render via wkhtmltopdf with JS delay 4000ms"]
    F --> P
    G --> P
```

*Ingestion routing: PDF pass-through, card-check rejection, then the scan-embedding vs wkhtmltopdf choice.*

## Operational dependency: wkhtmltopdf

wkhtmltopdf is a required OS binary, enforced at package-import time by `config.check_os_dependencies()` in [src/config.py](repo://src/config.py): the function shells out `shutil.which` for each entry in `_REQUIRED_BINARIES` and raises `RuntimeError` with per-OS install hints (`brew install --cask wkhtmltopdf`, `apt-get install -y wkhtmltopdf`) if one is missing. The pip-installed wrapper (`pdfkit`) is useless without the binary, so failing loudly at import beats cryptic subprocess errors deep in a pipeline run. Setting `CARD_READER_SKIP_DEP_CHECK=1` bypasses the check — intended only for environments that never touch the HTML path (e.g. processing pre-fetched PDFs in a sandbox).

## Extension points and maintenance warning

- **Adding non-card URL patterns**: extend `_NON_CARD_URL_PATH_RE` (path-based only) or `_NON_CARD_CONTENT_SIGNATURES` (first-512-byte signatures). Both are cheap pre-flight additions that avoid wasted OCR.
- **Changing the scan heuristic**: `_SCAN_IMG_TEXT_THRESHOLD` and `_SCAN_IMG_BLACKLIST_RE` are tuned constants, not free parameters. Raising/lowering the threshold or loosening/tightening the blacklist changes which rendering path specific county sites take, and those routings are pinned by integration tests: `test_html.py` exercises the rich-HTML wkhtmltopdf path against Pulaski County VA, and per-county tests such as `test_richmond_va_837.py` exercise the scan-embedding path against a Richmond County HTML-wrapped JPEG card. If a change re-routes a county (scan page rendered through wkhtmltopdf, or vice versa), those tests will show OCR regressions first — treat any threshold/regex edit as a routing change requiring those tests to pass.
- **Async-table render timing**: sites whose data loads later than ~4s will silently lose tables; the fix is raising `javascript-delay`, not patching HTML.

For how tests drive these paths (network + wkhtmltopdf + Ollama skip conditions), see [Integration Tests](../testing/integration-tests.md); rendering-related tuning knobs live on [Configuration](../configuration.md).
