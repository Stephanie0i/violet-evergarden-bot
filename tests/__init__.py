"""Test package.

Sandbox convenience: when ``discord`` / ``aiohttp`` are not installed (e.g. an offline build container), small
stand-ins from ``tests/fakes.py`` are registered (a faithful ``discord.Embed``; bare ``aiohttp`` names) so the logic
modules can be imported and tested. With the real packages installed, as on any normal machine, this does nothing and
the same tests run against the real libraries. Views, modals and cogs are NOT covered here (they need real discord.py).
"""
import sys

try:  # pragma: no cover - environment dependent
    import discord  # noqa: F401
    HAVE_DISCORD = True
except ImportError:  # pragma: no cover
    HAVE_DISCORD = False
    from tests.fakes import install_discord_stub

    sys.modules["discord"] = install_discord_stub()  # only Embed is faithful; everything else needs the real package

try:  # pragma: no cover - environment dependent
    import aiohttp  # noqa: F401
except ImportError:  # pragma: no cover
    from tests.fakes import install_aiohttp_stub

    sys.modules["aiohttp"] = install_aiohttp_stub()  # the tests inject a FakeSession, so only the names are needed
