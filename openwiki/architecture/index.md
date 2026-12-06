# Files

- [Document Ingestion: Download, Content Triage, and HTML-to-PDF Rendering](document-ingestion.md)
- [LLM Extraction: Chunked CSV Format, Prompt, and Response Parsing](llm-extraction.md) - How _run_extraction_llm turns OCR'd property-card text into structured data: the ~14-chunk positional CSV output schema (EXTRACTION_CHUNKS), the EXTRACTION_PROMPT field-mapping guide, streaming via _stream_llm, and the defensive _parse_chunked_csv plus _coerce_types pipeline.
- [Pipeline Architecture: Public Surfaces and End-to-End Flow](pipeline-overview.md)
- [Post-Extraction Reconciliation and Recovery Passes](post-extraction-reconciliation.md) - The deterministic post-pass pipeline extract_data runs after the LLM returns: value-total reconciliation, parcelid retry, label-anchored field recoveries, misplacement stripping, state/HVAC inference, and unverified-NONE dropping — plus the fill_from_photo vision fill.
- [Text Extraction: Native Text Layer, docTR OCR, and the OCR Singleton](text-extraction-ocr.md) - How pdf_text is produced per page: a PyMuPDF native-text probe first, docTR OCR only for image-only pages, an embedded-image bypass that skips pdfium re-rasterisation, subprocess-isolated PDFium rendering, and a thread/process-safe singleton predictor with CUDA-MPS-CPU device selection and CPU fallback.
