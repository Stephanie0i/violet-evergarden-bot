"""Download screenshots posted in chat and turn them into model-ready image parts."""
from __future__ import annotations

import base64
import logging
from dataclasses import dataclass

import aiohttp

log = logging.getLogger("violet.vision")

ALLOWED_TYPES = {"image/png", "image/jpeg", "image/webp"}
MAX_IMAGES = 2
MAX_BYTES = 4 * 1024 * 1024


@dataclass(frozen=True)
class ImageRef:
    url: str
    content_type: str
    size: int


def pick_images(attachments) -> list[ImageRef]:
    """Choose usable screenshots from a message's attachments (png/jpeg/webp, up to 4 MB, at most 2)."""
    out: list[ImageRef] = []
    for a in attachments or []:
        ctype = (getattr(a, "content_type", "") or "").split(";")[0].strip().lower()
        size = int(getattr(a, "size", 0) or 0)
        if ctype in ALLOWED_TYPES and 0 < size <= MAX_BYTES:
            out.append(ImageRef(a.url, ctype, size))
        if len(out) >= MAX_IMAGES:
            break
    return out


async def to_parts(session: aiohttp.ClientSession, refs: list[ImageRef]) -> list[dict]:
    """Returns OpenAI-style image parts (base64 data URLs). Images that fail to download are skipped."""
    parts: list[dict] = []
    for ref in refs[:MAX_IMAGES]:
        try:
            async with session.get(ref.url, timeout=aiohttp.ClientTimeout(total=15)) as resp:
                if resp.status != 200:
                    continue
                # StreamReader.read(n) returns only what has arrived so far, which would cut the image short:
                # read chunk by chunk until the end (or until it is clearly too big).
                buf = bytearray()
                async for chunk in resp.content.iter_chunked(65536):
                    buf.extend(chunk)
                    if len(buf) > MAX_BYTES:
                        break
                raw = bytes(buf)
        except (aiohttp.ClientError, TimeoutError):
            log.info("Could not download an image for vision", exc_info=True)
            continue
        if not raw or len(raw) > MAX_BYTES:
            continue
        b64 = base64.b64encode(raw).decode("ascii")
        parts.append({"type": "image_url", "image_url": {"url": f"data:{ref.content_type};base64,{b64}"}})
    return parts
