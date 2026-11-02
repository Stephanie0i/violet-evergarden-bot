"""Test doubles. Used for real (and also with real discord.py/aiohttp installed) except the three stand-ins that are
only registered when those packages are missing (see tests/__init__.py)."""
from __future__ import annotations

import asyncio
import types
from typing import Any


# --------------------------------------------------------------------------- discord.Embed stand-in
class _Proxy:
    """Mirrors discord.embeds.EmbedProxy: unknown attributes read as None."""

    def __init__(self, **kw: Any) -> None:
        self.__dict__.update(kw)

    def __getattr__(self, name: str) -> Any:
        return None


class FakeEmbed:
    """Same observable behaviour as discord.Embed for what Violet uses (len() counts like Discord's 6000 rule)."""

    def __init__(self, *, title=None, description=None, color=None, colour=None, **_ignored) -> None:
        self.title = title
        self.description = description
        self.color = color if color is not None else colour
        self._fields: list[_Proxy] = []
        self._footer = _Proxy()
        self._author = _Proxy()

    @property
    def fields(self) -> list[_Proxy]:
        return list(self._fields)

    @property
    def footer(self) -> _Proxy:
        return self._footer

    @property
    def author(self) -> _Proxy:
        return self._author

    def set_footer(self, *, text=None, icon_url=None):
        self._footer = _Proxy(text=text, icon_url=icon_url)
        return self

    def set_author(self, *, name, url=None, icon_url=None):
        self._author = _Proxy(name=name, url=url, icon_url=icon_url)
        return self

    def set_thumbnail(self, *, url):
        self._thumbnail = _Proxy(url=url)
        return self

    def set_image(self, *, url):
        self._image = _Proxy(url=url)
        return self

    @property
    def thumbnail(self) -> _Proxy:
        return getattr(self, "_thumbnail", _Proxy())

    @property
    def image(self) -> _Proxy:
        return getattr(self, "_image", _Proxy())

    def add_field(self, *, name, value, inline=True):
        self._fields.append(_Proxy(name=str(name), value=str(value), inline=inline))
        return self

    def remove_field(self, index: int) -> None:
        try:
            del self._fields[index]
        except IndexError:
            pass

    def __len__(self) -> int:
        total = len(self.title or "") + len(self.description or "")
        total += len(self._footer.text or "") + len(self._author.name or "")
        total += sum(len(f.name) + len(f.value) for f in self._fields)
        return total


def install_discord_stub() -> types.ModuleType:
    mod = types.ModuleType("discord")
    mod.Embed = FakeEmbed
    return mod


def install_aiohttp_stub() -> types.ModuleType:
    mod = types.ModuleType("aiohttp")

    class ClientError(Exception):
        pass

    class ClientTimeout:
        def __init__(self, total=None, **_kw) -> None:
            self.total = total

    class ClientSession:  # only ever used as a type annotation in the modules under test
        pass

    mod.ClientError, mod.ClientTimeout, mod.ClientSession = ClientError, ClientTimeout, ClientSession
    return mod


# --------------------------------------------------------------------------- scripted HTTP
class FakeContent:
    """Like aiohttp's StreamReader: read(n) returns only what has 'arrived' (here 16 bytes), so code that assumes
    read(n) returns the whole body is caught. iter_chunked() yields everything."""

    ARRIVED = 16

    def __init__(self, raw: bytes) -> None:
        self._raw = raw

    async def read(self, n: int = -1) -> bytes:
        return self._raw if n < 0 else self._raw[: min(n, self.ARRIVED)]

    async def iter_chunked(self, n: int):
        for i in range(0, len(self._raw), n):
            yield self._raw[i : i + n]


class FakeResponse:
    def __init__(self, status=200, payload=None, *, text=None, headers=None, raw=None, bad_json=False) -> None:
        self.status = status
        self._payload = payload
        self._text = text
        self.headers = headers or {}
        self.content = FakeContent(raw if raw is not None else b"")
        self._bad_json = bad_json

    async def json(self, content_type=None):
        if self._bad_json:
            raise ValueError("not json")
        return self._payload

    async def text(self):
        if self._text is not None:
            return self._text
        return "" if self._payload is None else str(self._payload)


class _Ctx:
    def __init__(self, outcome) -> None:
        self._outcome = outcome

    async def __aenter__(self):
        if isinstance(self._outcome, BaseException):
            raise self._outcome
        return self._outcome

    async def __aexit__(self, *exc) -> bool:
        return False


class FakeSession:
    """Scripted HTTP. ``script`` maps a URL substring to an outcome or a list of outcomes (consumed in order; the last
    one repeats). An outcome is a FakeResponse or an exception instance (raised on entry). Every call is recorded."""

    def __init__(self, script: dict[str, Any] | None = None) -> None:
        self.script = script or {}
        self.calls: list[dict[str, Any]] = []

    def _outcome(self, url: str):
        for needle, outcome in self.script.items():
            if needle in url:
                if isinstance(outcome, list):
                    return outcome.pop(0) if len(outcome) > 1 else outcome[0]
                return outcome
        return FakeResponse(404, text="no script for " + url)

    def _call(self, method: str, url: str, kw: dict[str, Any]) -> _Ctx:
        self.calls.append({"method": method, "url": url, **kw})
        return _Ctx(self._outcome(url))

    def get(self, url: str, **kw) -> _Ctx:
        return self._call("GET", url, kw)

    def post(self, url: str, **kw) -> _Ctx:
        return self._call("POST", url, kw)

    def count(self, needle: str = "") -> int:
        return sum(1 for c in self.calls if needle in c["url"])


def chat_ok(text: str) -> FakeResponse:
    return FakeResponse(200, {"choices": [{"message": {"content": text}}]})


class Sleeper:
    """Replacement for asyncio.sleep that records delays and returns instantly."""

    def __init__(self) -> None:
        self.delays: list[float] = []

    async def __call__(self, delay: float) -> None:
        self.delays.append(delay)
        await asyncio.sleep(0)
