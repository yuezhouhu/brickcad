"""File names that Windows takes. A model may be called "Block A: ground"; there a colon in a file's name writes a
hidden stream of a file "Block A" that looks empty, and < > " | ? * are refused."""
from __future__ import annotations

import os
import re

_DEVICES = re.compile(r"(con|prn|aux|nul|com[1-9]|lpt[1-9])\s*(\.|$)", re.I)


def writable_name(path) -> str:
    """`path` with its last part made a name Windows can write (- for a character it cannot); elsewhere as it is."""
    s = str(path)
    if os.name != "nt" or s.startswith("\\\\?\\"):
        return s
    drive = s[:2] if re.match(r"[A-Za-z]:[\\/]", s) else ""
    cut = max(s.rfind("/"), s.rfind("\\"), len(drive) - 1) + 1
    last = s[cut:]
    if not last.strip(". "):
        return s                                       # (a folder: "", ".", "..")
    last = re.sub(r'[<>:"|?*\x00-\x1f]', "-", last).rstrip(". ")
    return s[:cut] + ("_" if _DEVICES.match(last) else "") + last
