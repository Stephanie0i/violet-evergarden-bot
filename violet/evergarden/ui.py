"""Small pure helpers shared by the server-care modules."""
from __future__ import annotations

import re
import time
from typing import Mapping

from ..timeparse import parse_duration  # noqa: F401  (re-exported: '10m', '2h30m', '3 days' …)
from ..utils import truncate  # noqa: F401  (re-exported for convenience)

MAX_TIMEOUT_SECONDS = 28 * 86400  # Discord's hard limit for member timeouts


def format_span(seconds: float) -> str:
    """Seconds -> '1d 2h 5m' (or '0s')."""
    seconds = int(max(0, seconds))
    d, rem = divmod(seconds, 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    parts = [f"{d}d" if d else "", f"{h}h" if h else "", f"{m}m" if m else "", f"{s}s" if s and not (d or h or m) else ""]
    return " ".join(p for p in parts if p) or "0s"


def stamp(when: float | None = None, style: str = "R") -> str:
    """Discord timestamp markup, e.g. <t:1700000000:R>. `when` is in seconds (default: now)."""
    return f"<t:{int(time.time() if when is None else when)}:{style}>"


_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def fill(template: str, values: Mapping[str, str]) -> str:
    """Replace {placeholders}; unknown ones are left untouched."""
    return _PLACEHOLDER.sub(lambda m: values.get(m.group(1), m.group(0)), template)


def one_line(text: str) -> str:
    return " ".join((text or "").split())
