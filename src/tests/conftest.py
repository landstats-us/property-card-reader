"""Pytest config for the fixture-driven integration tests.

Forces full visibility into every LLM round-trip:

* Token-by-token streaming (``CARD_READER_STREAM_TO_CONSOLE=1``) so the
  extraction model's output appears on stderr as it's generated.
* DEBUG-level logging on the card-reader package, the OpenAI SDK, and
  httpx — so prompts, response status, retries, and token counts all
  surface in the test output.
* A root-logger ``StreamHandler`` to stderr so logs reach the terminal
  even if pytest's ``log_cli`` integration isn't picking them up
  (e.g. when running under ``xdist`` or with ``--capture=fd``).

Requires ``addopts = "-s"`` (set in pyproject.toml's pytest config) so
pytest does not capture stderr at the file-descriptor level — without
it, both the streaming bytes and the log records are buffered until
the test finishes, defeating live visibility.
"""

import logging
import os
import sys

os.environ.setdefault("CARD_READER_STREAM_TO_CONSOLE", "1")

# Attach a StreamHandler to the root logger that writes to stderr.
# pytest's log_cli does this too, but only when its own capture is
# happy — under -s + xdist + various plugin combinations, log_cli can
# silently no-op. An explicit handler guarantees output lands somewhere.
_root = logging.getLogger()
_root.setLevel(logging.DEBUG)
if not any(
    isinstance(h, logging.StreamHandler) and getattr(h, "_pcr_test_handler", False)
    for h in _root.handlers
):
    _h = logging.StreamHandler(sys.stderr)
    _h._pcr_test_handler = True  # type: ignore[attr-defined]
    _h.setLevel(logging.DEBUG)
    _h.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    ))
    _root.addHandler(_h)

# Promote the noisy-but-relevant loggers so prompt+response cycles are
# fully visible. httpx logs each outbound request line at INFO; the
# openai SDK logs request id / retry decisions at DEBUG.
for _name in (
    "src",
    "landrecords_card_reader",
    "landrecords_card_reader.nodes",
    "openai",
    "httpx",
    "httpcore",
):
    logging.getLogger(_name).setLevel(logging.DEBUG)

sys.stderr.write(
    "[pcr-conftest] streaming=on, log level=DEBUG; if you don't see live "
    "tokens, the LLM server is buffering its response despite stream=True\n"
)
sys.stderr.flush()
