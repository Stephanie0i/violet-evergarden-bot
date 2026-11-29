from __future__ import annotations

import logging
import os
import unittest

os.environ.setdefault("DISCORD_TOKEN", "A" * 24 + "." + "B" * 6 + "." + "C" * 27)

from tests import HAVE_DISCORD  # noqa: E402
from violet.config import ProviderSpec, Settings  # noqa: E402

logging.disable(logging.CRITICAL)  # stdout/stderr noise corrupts some test runners

requires_discord = unittest.skipUnless(HAVE_DISCORD, "needs the real discord.py (not installed here)")


def make_provider(name: str = "test", **overrides) -> ProviderSpec:
    base = dict(name=name, base_url="http://127.0.0.1:0/v1", api_key="test-key", model="test-model", vision_model="")
    base.update(overrides)
    return ProviderSpec(**base)


def make_settings(**overrides) -> Settings:
    base = dict(
        discord_token="A" * 24 + "." + "B" * 6 + "." + "C" * 27,
        guild_id=None,
        sync_mode="never",
        enable_message_content=False,
        allowed_channel_ids=frozenset(),
        allow_dms=True,
        name_aliases=("Violet", "فيوليت"),
        followup_seconds=150,
        mod_log_channel_id=None,
        log_channel_id=None,
        providers=(make_provider(),),
        llm_timeout=5.0,
        llm_max_tokens=500,
        llm_temperature=0.5,
        llm_max_concurrent=2,
        tavily_api_key="",
        cooldown_seconds=0.0,
        hourly_limit=100,
        daily_limit=1000,
        letters_per_day=5,
        letter_retention_days=30,
        memory_turns=4,
        memory_ttl_seconds=600,
        status_interval_minutes=5,
        log_level="WARNING",
    )
    base.update(overrides)
    return Settings(**base)
