"""MADAURE SYNOESIS."""

import io
import sys

# A Windows console in another code page (cp949, cp1252...) stops at the first accent.
for _stream in (sys.stdout, sys.stderr):
    if isinstance(_stream, io.TextIOWrapper) and (_stream.encoding or "").lower() != "utf-8":
        _stream.reconfigure(encoding="utf-8", errors="replace")
