"""Settings, read once from environment variables (or a local .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from urllib.parse import urlparse

from dotenv import load_dotenv

from .timeparse import parse_duration  # noqa: E402

load_dotenv()  # harmless if there is no .env; real environment variables always win


def _int(name: str, default: int, *, minimum: int = 0) -> int:
    raw = os.getenv(name, "").strip()
    try:
        return max(minimum, int(raw)) if raw else default
    except ValueError:
        return default


def _float(name: str, default: float, *, minimum: float = 0.0) -> float:
    raw = os.getenv(name, "").strip()
    try:
        return max(minimum, float(raw)) if raw else default
    except ValueError:
        return default


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _ids(name: str) -> frozenset[int]:
    out: set[int] = set()
    for part in os.getenv(name, "").replace(";", ",").split(","):
        part = part.strip()
        if part.isdigit():
            out.add(int(part))
    return frozenset(out)


def _words(name: str, default: str) -> tuple[str, ...]:
    raw = os.getenv(name, "").strip() or default
    return tuple(w.strip() for w in raw.replace("،", ",").split(",") if w.strip())


# --------------------------------------------------------------------------- AI providers
@dataclass(frozen=True)
class ProviderSpec:
    """One OpenAI-compatible language service. Violet tries them in order and fails over automatically."""

    name: str
    base_url: str
    api_key: str
    model: str
    vision_model: str = ""  # empty = this provider is skipped for screenshots

    @property
    def chat_url(self) -> str:
        return f"{self.base_url.rstrip('/')}/chat/completions"

    @property
    def models_url(self) -> str:
        return f"{self.base_url.rstrip('/')}/models"

    @property
    def supports_vision(self) -> bool:
        return bool(self.vision_model)


# name -> (base URL, env prefix, default model). Model names change often: the startup check warns if one is gone.
PRESETS: dict[str, tuple[str, str, str]] = {
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai/", "GEMINI", "gemini-3.5-flash-lite"),
    "groq": ("https://api.groq.com/openai/v1", "GROQ", "llama-3.3-70b-versatile"),
    "nvidia": ("https://integrate.api.nvidia.com/v1", "NVIDIA", ""),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER", ""),
}


def provider_name_for(base_url: str) -> str:
    host = (urlparse(base_url).hostname or "").lower()
    if "generativelanguage.googleapis" in host:
        return "gemini"
    if "groq.com" in host:
        return "groq"
    if "nvidia.com" in host:
        return "nvidia"
    if "openrouter.ai" in host:
        return "openrouter"
    return "custom"


def build_providers() -> tuple[ProviderSpec, ...]:
    found: list[ProviderSpec] = []

    # 1) The classic three variables keep working exactly as before.
    key, url, model = (os.getenv(n, "").strip() for n in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"))
    if key and url and model:
        name = provider_name_for(url)
        vision = os.getenv("LLM_VISION_MODEL", "").strip() or (model if name == "gemini" else "")
        found.append(ProviderSpec(name, url, key, model, vision))

    # 2) Extra providers from their own variables, used as automatic fallbacks.
    for name, (base, prefix, default_model) in PRESETS.items():
        key = os.getenv(f"{prefix}_API_KEY", "").strip()
        model = os.getenv(f"{prefix}_MODEL", "").strip() or default_model
        if not (key and model):
            continue
        if any(p.api_key == key and p.base_url.rstrip("/") == base.rstrip("/") for p in found):
            continue  # same key already configured through LLM_*
        vision = os.getenv(f"{prefix}_VISION_MODEL", "").strip() or (model if name == "gemini" else "")
        spec = ProviderSpec(name, base, key, model, vision)
        if any(p.name == name for p in found):  # LLM_* already is this provider with another key: keep both, rename
            spec = ProviderSpec(f"{name}-2", base, key, model, vision)
        found.append(spec)

    order = [w.lower() for w in _words("PROVIDER_ORDER", "")]
    if order:
        rank = {n: i for i, n in enumerate(order)}
        found.sort(key=lambda p: rank.get(p.name.split("-")[0], len(order)))
    return tuple(found)


# --------------------------------------------------------------------------- server care (ex-Evergarden)
def _opt_id(name: str) -> int | None:
    raw = os.getenv(name, "").strip().strip("\"'")
    return int(raw) if raw.isdigit() else None


@dataclass(frozen=True)
class ServerSettings:
    """Everything Evergarden used to do: verification, welcome, role requests, moderation, 24/7 voice.

    Every feature switches itself off quietly when its channel or role is not configured, so a fresh install with
    only DISCORD_TOKEN still starts and behaves like plain Violet.
    """

    # --- where things happen (empty = that feature is off) ---
    verification_channel_id: int | None = None  # where the welcome card points new members
    admin_review_channel_id: int | None = None  # staff read verification letters here
    welcome_channel_id: int | None = None
    role_review_channel_id: int | None = None  # falls back to admin_review_channel_id
    verified_role_id: int | None = None
    unverified_role_id: int | None = None  # quarantine role given on join, removed on approval
    voice_channel_id: int | None = None  # 24/7 voice channel

    # --- 24/7 voice ---
    voice_self_deaf: bool = True  # saves bandwidth and CPU
    voice_self_mute: bool = False
    voice_reconnect_delay_ms: int = 2000

    # --- verification portal texts (editable later in the theme file) ---
    verification_portal_title: str = "💌 Letter of Introduction"
    verification_portal_desc: str = (
        "Every guest is welcomed with a letter. Tell us a little about yourself, and our staff will read it "
        "and open the doors of the server for you."
    )
    verification_btn_label: str = "Write your letter"
    verification_btn_emoji: str = "✉️"
    verify_q1_label: str = "What brings you to this server?"
    verify_q1_placeholder: str = "Tell us about your interests, projects, or goals..."
    verify_q2_label: str = "Do you agree to abide by all server rules?"
    verify_q2_placeholder: str = 'Type "Yes, I agree"'
    verify_q3_label: str = "How did you find this server? (Optional)"
    verify_q3_placeholder: str = "Friend invite, GitHub, Twitter, etc."
    auto_dm_on_approval: bool = True
    dm_approval_message: str = "Your letter has been read and approved. The doors of the server are now open to you — welcome."

    # --- welcome card ---
    welcome_title: str = "💌 A letter has arrived"
    welcome_description: str = (
        "Welcome to {server}, {user}. We are so glad you found us. One more step before the doors open: "
        "write a short letter of introduction in {verify}, and our staff will welcome you properly."
    )
    welcome_gif_url: str = ""
    welcome_show_member_count: bool = True
    welcome_voice: str = ""  # "" = point at the 24/7 voice room, a channel ID = another room, "off" = no voice line

    # --- moderation ---
    enable_anti_invite: bool = True
    blocked_keywords: tuple[str, ...] = ("discord.gg/", "telegram.me/", "t.me/", "free nitro", "crypto gift")
    mod_dm_enabled: bool = True  # tell members by private message when staff act on them

    # --- spam & raid protection (staff with Manage Messages are exempt) ---
    enable_spam_protection: bool = True
    spam_max_messages: int = 6  # more than this many messages …
    spam_window_seconds: int = 8  # … inside this many seconds = flood
    spam_duplicate_limit: int = 4  # the same text this many times in the window
    mass_mention_limit: int = 6  # this many different people/roles pinged in one message
    spam_timeout_minutes: int = 10
    raid_join_limit: int = 6  # this many joins …
    raid_window_seconds: int = 30  # … inside this many seconds = a raid
    raid_new_account_days: int = 7  # accounts younger than this are counted as "new"
    raid_mode_minutes: int = 10
    raid_action: str = "alert"  # alert = tell staff only | timeout = also time out the joiners until staff look

    # --- warning escalation: (number of warnings, timeout seconds) ---
    warn_escalation: tuple[tuple[int, int], ...] = ((3, 3600), (5, 86400))

    # --- backups of the data folder ---
    backup_hours: int = 24
    backup_keep: int = 7

    # --- birthdays (members opt in; day and month only) ---
    birthday_channel_id: int | None = None
    birthday_hour: int = 9
    birthday_utc_offset: int = 0

    # --- Discord intent for join events (privileged: must be enabled in the Developer Portal too) ---
    members_intent: bool = False

    @property
    def review_channel_for_roles(self) -> int | None:
        return self.role_review_channel_id or self.admin_review_channel_id


def _welcome_voice(raw: str) -> str:
    """Keep only a channel ID or the word off; anything else means 'use the default'."""
    value = (raw or "").strip().strip("\"'").lower()
    return value if value == "off" or value.isdigit() else ""


def parse_escalation(text: str, default: tuple[tuple[int, int], ...]) -> tuple[tuple[int, int], ...]:
    """'3:1h,5:1d' -> ((3, 3600), (5, 86400)). Bad pieces are skipped; empty/'off' disables it; nothing set = default."""
    raw = (text or "").strip()
    if not raw:
        return default
    if raw.lower() in ("off", "none", "no", "0"):
        return ()
    rules: dict[int, int] = {}
    for piece in raw.split(","):
        count, _, span = piece.partition(":")
        seconds = parse_duration(span)
        if count.strip().isdigit() and int(count) >= 1 and seconds:
            rules[int(count)] = min(seconds, 28 * 86400)
    return tuple(sorted(rules.items()))


def load_server_settings() -> ServerSettings:
    d = ServerSettings()  # the defaults live in one place only

    def text(name: str, default: str) -> str:
        return os.getenv(name, "").strip() or default

    welcome_channel = _opt_id("WELCOME_CHANNEL_ID")
    unverified = _opt_id("UNVERIFIED_ROLE_ID")
    return ServerSettings(
        verification_channel_id=_opt_id("VERIFICATION_CHANNEL_ID"),
        admin_review_channel_id=_opt_id("ADMIN_REVIEW_CHANNEL_ID"),
        welcome_channel_id=welcome_channel,
        role_review_channel_id=_opt_id("ROLE_REVIEW_CHANNEL_ID"),
        verified_role_id=_opt_id("VERIFIED_ROLE_ID"),
        unverified_role_id=unverified,
        voice_channel_id=_opt_id("VOICE_CHANNEL_ID"),
        voice_self_deaf=_bool("VOICE_SELF_DEAF", d.voice_self_deaf),
        voice_self_mute=_bool("VOICE_SELF_MUTE", d.voice_self_mute),
        voice_reconnect_delay_ms=_int("VOICE_RECONNECT_DELAY_MS", d.voice_reconnect_delay_ms, minimum=0),
        verification_portal_title=text("VERIFICATION_PORTAL_TITLE", d.verification_portal_title),
        verification_portal_desc=text("VERIFICATION_PORTAL_DESC", d.verification_portal_desc),
        verification_btn_label=text("VERIFICATION_BTN_LABEL", d.verification_btn_label),
        verification_btn_emoji=text("VERIFICATION_BTN_EMOJI", d.verification_btn_emoji),
        verify_q1_label=text("VERIFY_Q1_LABEL", d.verify_q1_label),
        verify_q1_placeholder=text("VERIFY_Q1_PLACEHOLDER", d.verify_q1_placeholder),
        verify_q2_label=text("VERIFY_Q2_LABEL", d.verify_q2_label),
        verify_q2_placeholder=text("VERIFY_Q2_PLACEHOLDER", d.verify_q2_placeholder),
        verify_q3_label=text("VERIFY_Q3_LABEL", d.verify_q3_label),
        verify_q3_placeholder=text("VERIFY_Q3_PLACEHOLDER", d.verify_q3_placeholder),
        auto_dm_on_approval=_bool("AUTO_DM_ON_APPROVAL", d.auto_dm_on_approval),
        dm_approval_message=text("DM_APPROVAL_MESSAGE", d.dm_approval_message),
        welcome_title=text("WELCOME_TITLE", d.welcome_title),
        welcome_description=text("WELCOME_DESCRIPTION", d.welcome_description),
        welcome_gif_url=os.getenv("WELCOME_GIF_URL", "").strip(),
        welcome_show_member_count=_bool("WELCOME_SHOW_MEMBER_COUNT", d.welcome_show_member_count),
        welcome_voice=_welcome_voice(os.getenv("WELCOME_VOICE_CHANNEL_ID", "")),
        enable_anti_invite=_bool("ENABLE_ANTI_INVITE", d.enable_anti_invite),
        blocked_keywords=_words("BLOCKED_KEYWORDS", ",".join(d.blocked_keywords)),
        mod_dm_enabled=_bool("MOD_DM_ENABLED", d.mod_dm_enabled),
        enable_spam_protection=_bool("ENABLE_SPAM_PROTECTION", d.enable_spam_protection),
        spam_max_messages=_int("SPAM_MAX_MESSAGES", d.spam_max_messages, minimum=2),
        spam_window_seconds=_int("SPAM_WINDOW_SECONDS", d.spam_window_seconds, minimum=2),
        spam_duplicate_limit=_int("SPAM_DUPLICATE_LIMIT", d.spam_duplicate_limit, minimum=2),
        mass_mention_limit=_int("MASS_MENTION_LIMIT", d.mass_mention_limit, minimum=2),
        spam_timeout_minutes=_int("SPAM_TIMEOUT_MINUTES", d.spam_timeout_minutes, minimum=1),
        raid_join_limit=_int("RAID_JOIN_LIMIT", d.raid_join_limit, minimum=3),
        raid_window_seconds=_int("RAID_WINDOW_SECONDS", d.raid_window_seconds, minimum=5),
        raid_new_account_days=_int("RAID_NEW_ACCOUNT_DAYS", d.raid_new_account_days, minimum=1),
        raid_mode_minutes=_int("RAID_MODE_MINUTES", d.raid_mode_minutes, minimum=1),
        raid_action="timeout" if os.getenv("RAID_ACTION", "").strip().lower() == "timeout" else "alert",
        warn_escalation=parse_escalation(os.getenv("WARN_ESCALATION", ""), d.warn_escalation),
        backup_hours=_int("BACKUP_HOURS", d.backup_hours, minimum=0),
        backup_keep=_int("BACKUP_KEEP", d.backup_keep, minimum=1),
        birthday_channel_id=_opt_id("BIRTHDAY_CHANNEL_ID"),
        birthday_hour=_int("BIRTHDAY_HOUR", d.birthday_hour, minimum=0),
        birthday_utc_offset=_int("BIRTHDAY_UTC_OFFSET", d.birthday_utc_offset, minimum=-12),
        # Join events need the privileged Server Members intent. Only ask for it when a feature uses it.
        members_intent=_bool("ENABLE_MEMBERS_INTENT", bool(welcome_channel or unverified)),
    )


# --------------------------------------------------------------------------- main settings
@dataclass(frozen=True)
class Settings:
    # --- Discord ---
    discord_token: str
    guild_id: int | None
    sync_mode: str  # "auto" (only when commands changed) | "always" | "never"
    enable_message_content: bool
    allowed_channel_ids: frozenset[int]  # initial value; staff can change it later with /violet
    allow_dms: bool
    name_aliases: tuple[str, ...]  # words that address her in chat, e.g. "Violet, ..."
    followup_seconds: int  # how long a back-and-forth continues without repeating her name
    mod_log_channel_id: int | None  # where reported letters are sent for staff

    # --- Language services ---
    providers: tuple[ProviderSpec, ...]
    llm_timeout: float
    llm_max_tokens: int
    llm_temperature: float
    llm_max_concurrent: int
    tavily_api_key: str  # optional: enables live web lookups

    # --- Fair use ---
    cooldown_seconds: float
    hourly_limit: int
    daily_limit: int
    letters_per_day: int
    letter_retention_days: int

    # --- Memory & presence ---
    memory_turns: int
    memory_ttl_seconds: int
    status_interval_minutes: int
    log_level: str

    # --- Server care (verification, welcome, role requests, moderation, 24/7 voice) ---
    server: ServerSettings = field(default_factory=load_server_settings)

    @property
    def llm_configured(self) -> bool:
        return bool(self.providers)


def load_settings() -> Settings:
    token = os.getenv("DISCORD_TOKEN", "").strip().strip("\"'")
    if not token:
        raise SystemExit("DISCORD_TOKEN is missing. Set it in your .env file or the host's variables panel.")
    if token.count(".") != 2:
        raise SystemExit(
            "DISCORD_TOKEN does not look like a bot token (it should have 3 parts separated by dots). "
            "Use the token from Developer Portal > Bot > Reset Token, not the Client ID or Client Secret."
        )

    guild_raw = os.getenv("GUILD_ID", "").strip()
    mod_raw = os.getenv("MOD_LOG_CHANNEL_ID", "").strip()
    sync_mode = os.getenv("SYNC_COMMANDS", "auto").strip().lower()
    if sync_mode not in {"auto", "always", "never"}:
        sync_mode = "auto"

    return Settings(
        discord_token=token,
        guild_id=int(guild_raw) if guild_raw.isdigit() else None,
        sync_mode=sync_mode,
        enable_message_content=_bool("ENABLE_MESSAGE_CONTENT", False),
        allowed_channel_ids=_ids("ALLOWED_CHANNEL_IDS"),
        allow_dms=_bool("ALLOW_DMS", True),
        name_aliases=_words("NAME_ALIASES", "Violet,فيوليت"),
        followup_seconds=_int("FOLLOWUP_SECONDS", 150, minimum=0),
        mod_log_channel_id=int(mod_raw) if mod_raw.isdigit() else None,
        providers=build_providers(),
        llm_timeout=_float("LLM_TIMEOUT_SECONDS", 45.0, minimum=5.0),
        llm_max_tokens=_int("LLM_MAX_TOKENS", 1200, minimum=100),
        llm_temperature=_float("LLM_TEMPERATURE", 0.6),
        llm_max_concurrent=_int("LLM_MAX_CONCURRENT", 2, minimum=1),
        tavily_api_key=os.getenv("TAVILY_API_KEY", "").strip(),
        cooldown_seconds=_float("USER_COOLDOWN_SECONDS", 6.0),
        hourly_limit=_int("USER_HOURLY_LIMIT", 40, minimum=1),
        daily_limit=_int("DAILY_REQUEST_LIMIT", 600, minimum=1),
        letters_per_day=_int("LETTERS_PER_DAY", 5, minimum=1),
        letter_retention_days=_int("LETTER_RETENTION_DAYS", 30, minimum=1),
        memory_turns=_int("MEMORY_TURNS", 6, minimum=0),
        memory_ttl_seconds=_int("MEMORY_TTL_SECONDS", 900, minimum=60),
        status_interval_minutes=_int("STATUS_INTERVAL_MINUTES", 5, minimum=1),
        log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO",
    )
