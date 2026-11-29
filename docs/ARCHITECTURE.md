# Architecture

Violet Evergarden is one discord.py bot made of two halves that share a process, a token and a look:

- **Violet** (`violet/`) is the companion: conversation, letters, memory, tools, community life.
- **Evergarden** (`violet/evergarden/`) is the caretaker: verification, roles, moderation, protection, voice, backups, theme.

## Design rules

1. **Logic is separate from Discord.** Rules, stores, parsers and detectors are plain Python with no Discord objects, so they are unit-tested. The `*_ui.py` files and `violet/cogs/` are thin: they ask the logic what to do and render the answer.
2. **Everything survives a restart.** Buttons are `discord.ui.DynamicItem`s whose `custom_id` carries what they need; state lives in small JSON files written atomically.
3. **Stay small.** No database, no message cache, no unbounded dictionaries. The shield caps how many users it tracks; chat memory is RAM-only and short-lived.
4. **Fail quietly, never loudly.** A feature whose channel or role is not configured switches itself off. A failing part (one cog, one AI provider, a log write) never takes the rest down.
5. **One attempt at a time.** The voice keeper is single-flight with backoff and a watchdog, because an earlier design looped join/leave.

## How a chat message flows

```
Discord message
  └─ cogs/chat.py            is she being addressed? (address.py: mention, name, reply, follow-up window)
       ├─ address.quick_reply   greeting, thanks, how-are-you ... answered instantly, no AI call
       ├─ mood.read             what does this message seem to want? (a hint, never a decision)
       ├─ limits.py             cooldown, hourly cap, daily budget
       └─ responder.py          builds the prompt:
            persona.py            her voice, plus the hint, memory, notebook, live lookups
            memory.py             the last few turns (RAM only)
            lookups.py / vision.py  optional live facts and screenshots
            llm.py                provider chain with automatic failover
            renderers.py          model output → a card or plain text
```

## Module map

### Companion: `violet/`

| Module | Role |
|---|---|
| `bot.py` | the bot: lean intents, one shared HTTP session, safe command sync, global error handling |
| `config.py` | all settings, read once from the environment (or `.env`) |
| `persona.py` | her voice: system prompts, instant replies, errors, statuses, weekly letter, birthday wishes |
| `address.py` | when a message is meant for her (name, reply, follow-up window, "I'm not talking to you"), the small things she answers without any AI, and conversation closers (`saha`, `ok`, laughter) |
| `mood.py` | cheap pattern read of what a message wants (vent, celebrate, bored, decide, rude, distress ...) |
| `responder.py` | guard → memory → language service → reply |
| `llm.py` | one client per provider plus a failover chain that **races** a slow provider against the next one (first answer wins, loser cancelled) |
| `limits.py` | fair-use protection for free AI quotas |
| `member_memory.py` · `dialect_learning.py` · `dialect_reference.py` | what she gradually learns about a member and about Algerian expressions, scoped per server and per member, inspectable and erasable with `/memory` |
| `visual_search.py` | the `/explain` pipeline: AniList (anime, manga, characters), Wikipedia and Wikimedia Commons, with spelling variants and strict matching |
| `guild_setup.py` | per-server channel and role choices saved by `/setup` |
| `memory.py` · `profiles.py` · `notebook.py` · `memorybook.py` | short-lived chat memory, opt-in profiles, community dictionary, saved ⭐ moments |
| `letters.py` · `letters_ui.py` | ghostwritten letters, envelopes, the letterbox |
| `reminders.py` · `gamenights.py` · `timeparse.py` | reminders as letters, game-night sign-ups, human durations |
| `lookups.py` · `vision.py` | live facts from free public sources; screenshots to model input |
| `renderers.py` · `views.py` · `theme.py` | turning output into embeds, buttons, Violet's palette |
| `runtime.py` · `store.py` · `utils.py` | settings changeable live with `/violet`, atomic JSON storage, small helpers |

### Caretaker: `violet/evergarden/`

| Module | Role |
|---|---|
| `moderation.py` | warnings, timeouts, kicks, bans, escalation; the safety rules are pure functions |
| `automod.py` · `shield.py` | invite and word rules; flood, repeat, mass-ping and raid detection |
| `verification.py` · `verification_ui.py` | review cards, portal, form, Approve / Reject |
| `roles.py` · `roles_ui.py` | the one requestable role, request form, review, `/roles` setup |
| `welcome.py` · `theme.py` · `theme_ui.py` | welcome card, live-editable look, the `/theme` studio |
| `panel_ui.py` · `modlog.py` · `botlog.py` | the `/admin` panel, the staff log, and the plain bot log (deduplicated, rate-limited, never raises) |
| `voice.py` | the 24/7 voice keeper (no Discord inside: it talks to an adapter) |
| `engage.py` · `engage_ui.py` | polls and giveaways: rules and stores, then cards and buttons |
| `birthdays.py` · `backup.py` · `usage.py` · `doctor.py` | birthday dates, rotating zip backups, command counters, the `/setup-check` judge |

### Commands: `violet/cogs/`

One file per group of commands (`chat`, `letters`, `community`, `moderation`, `verification`, `rolerequests`, `engage`, `birthdays`, `housekeeping`, `setupcheck`, `theme`, `voicekeeper`, `general`, `admin`, ...). Each is loaded independently, so a failure in one is logged and the rest keep working.

## Persistent buttons

Each prefix belongs to one feature, so they never collide:

| Prefix | Feature |
|---|---|
| `vl:` | letters (open, reply, keep, burn, retract, report) |
| `gn:` | game nights (join, maybe, leave, cancel) |
| `verify_` | verification portal and staff decisions |
| `rol:` | role request button and staff decisions |
| `poll:` | poll votes and ending a poll |
| `gv:` | giveaway enter, leave, end |

## Data

Everything is a small JSON file in `data/` (git-ignored), written atomically.

| File | Holds |
|---|---|
| `letters.json` · `profiles.json` · `reminders.json` · `gamenights.json` | Violet's side |
| `notebook.json` · `memorybook.json` | the community dictionary and saved moments |
| `settings.json` | settings changed live with `/violet` |
| `theme.json` · `roles.json` | the look; the requestable role, review channel, portal and pending requests |
| `warnings.json` · `birthdays.json` · `polls.json` · `giveaways.json` · `usage.json` | moderation, birthdays, polls, giveaways, command counters |
| `backups/` | rotating zips of all of the above |

## The voice keeper

`voice.py` is the same state machine whatever Discord does. Every trigger (startup, `/join-vc`, the voice-state guard, the 60-second watchdog) goes through `ensure_connected()`, which does nothing while an attempt or a scheduled retry exists. Retries back off from 5 seconds to 5 minutes and never give up. A recovery is written to the staff log at most once per 10 minutes. Because the logic knows nothing about Discord it is tested with a fake adapter; only `cogs/voicekeeper.py` touches the real voice API.

## Tests

`tests/__init__.py` installs a tiny stand-in for `discord` and `aiohttp` when they are missing, so the suite runs anywhere in about a second. It covers logic, not Discord rendering; for that use [FIRST-RUN-CHECKLIST.md](FIRST-RUN-CHECKLIST.md). When you add logic, a good habit is to also break it on purpose and confirm a test fails.

## Recipes

**Add a feature.** Put the rules and the store in a plain module under `violet/evergarden/` with tests; put the buttons in a `*_ui.py`; add a cog under `violet/cogs/`; list the cog in `EXTENSIONS` and any `DynamicItem`s in `bot.py`; document its settings in `.env.example`.

**Change how she sounds.** Edit `violet/persona.py` (voice, instant replies, errors, statuses) and `violet/evergarden/persona.py` (moderation notices). The tests keep everyday lines free of ink-and-paper clichés and check that every pool formats cleanly, so they will tell you if a line breaks those. The rest of her style (no stock assistant phrases, one emoji at most) is guidance in her prompt, so read a few replies after a change.

**Add an instant reply.** Add a pattern to `_QUICK` in `address.py`, and a pool for it in both `QUICK_EN` and `QUICK_AR` in `persona.py`; the tests require both languages to have every kind.
