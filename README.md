<p align="center">
  <img src="assets/banner.svg" alt="Violet Evergarden: an Auto Memory Doll for your Discord server" width="100%">
</p>

<p align="center">
  <a href="https://github.com/Stephanie0i/violet-evergarden-bot/actions/workflows/tests.yml"><img alt="tests" src="https://github.com/Stephanie0i/violet-evergarden-bot/actions/workflows/tests.yml/badge.svg"></a>
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-7c5cd6?logo=python&logoColor=white">
  <img alt="discord.py 2.7" src="https://img.shields.io/badge/discord.py-2.7-5865F2?logo=discord&logoColor=white">
  <img alt="MIT license" src="https://img.shields.io/badge/license-MIT-b79df0">
  <img alt="Runs on free hosting" src="https://img.shields.io/badge/runs%20on-a%20free%20512%20MB%20host-4fb99f">
</p>

<p align="center">
  <b>A Discord bot that behaves like a thoughtful member of your community, not a menu of commands.</b><br>
  She writes letters, keeps people company, welcomes and verifies newcomers, and quietly looks after the server.
</p>

<p align="center">
  <a href="#-quick-start">Quick start</a> ·
  <a href="#-two-halves-one-bot">Features</a> ·
  <a href="#-she-reads-the-room">Personality</a> ·
  <a href="#-commands">Commands</a> ·
  <a href="docs/DEPLOY.md">Deploy</a> ·
  <a href="docs/ARCHITECTURE.md">Architecture</a>
</p>

---

## ✨ Two halves, one bot

<table>
<tr>
<td width="50%" valign="top">

### 💌 Violet, the companion
- **Chats like a member.** Say her name, mention her or reply to her. She follows the conversation and remembers the last few turns.
- **Ghostwrites letters** for people who find the words hard, sealed in an envelope and delivered to a friend or kept in a letterbox.
- **Helps with games, PCs and phones**: troubleshooting plans, screenshots, release news, with live facts from free public sources (Steam, AniList, Wikipedia) and optional web search.
- **Community life**: game nights with a waitlist, reminders written as letters to your future self, a weekly letter with a theme and a question, a ⭐ Memory Book of saved moments, a community dictionary, birthdays, polls and giveaways.
- **Understands how Algerians write**: Darija in Arabic script, Arabizi, French, English and mixes of them. She replies in the language of the *current* message, knows that a bare `saha`, `ma3lich`, `mli7` or `ok` ends a conversation (and stays quiet), answers *assalamu alaykum* properly, and learns new expressions from members, kept per server and per member until confirmed.
- **`/explain`**: a short explanation with a photo for a manga, anime, character, film, PC part or phone. Category is optional; she tolerates spelling by ear (*chi no wadadhi*), avoids spoilers, and links the source (AniList, Wikipedia, Wikimedia Commons).
- **Multi-provider AI with automatic failover and racing**: Gemini, Groq, NVIDIA, OpenRouter, or any OpenAI-compatible service. If one service is merely *slow*, the next is asked in parallel and the first answer wins (`LLM_HEDGE_SECONDS`).

</td>
<td width="50%" valign="top">

### 🛡️ Evergarden, the caretaker
- **Verification letters**: newcomers write a short letter, staff approve or reject it with one click. A quarantine role until then.
- **Welcome cards**, fully themeable.
- **Role requests** through a single button, reviewed by staff.
- **Moderation panel** (`/admin`): warn, timeout, kick, ban, unban, clear messages, with hierarchy checks.
- **Auto-moderation**: invites, blocked words, floods, repeats, mass pings, raid alerts, and warnings that escalate.
- **24/7 voice channel** with a self-healing reconnect.
- **Interactive `/setup`** for channels and the Verified / Unverified roles, built on the same checks as the `/setup-check` doctor.
- **Two logs**: a staff/moderation log, and a plain bot log (`LOG_CHANNEL_ID`) for failed replies, `/explain` misses and unexpected errors. Daily backups and usage counters too.

</td>
</tr>
</table>

## 🫶 She reads the room

Most bots answer the words. Violet tries to answer the *person*. Her prompt teaches her to work out what someone actually wants (a fix, to vent, to share good news, company, something fun, a decision, courage), and a small pattern-based reader in `violet/mood.py` gives the model a hint in English, Arabic and Arabic written in Latin letters. It only hints; the model keeps its own judgement.

| You say | She notices | Roughly how she answers *(illustrative)* |
|---|---|---|
| "I finally built my first PC!" | good news | Acknowledges the specific detail in one short sentence, no forced follow-up question |
| "ugh, it keeps crashing on startup" | frustration | One line of sympathy, then the most likely fix |
| "I'm so tired today" | needs to be heard | Acknowledges the specific thing before offering anything |
| "i'm bored" | wants company | Offers one concrete idea: a would-you-rather, a game, a tiny quiz |
| "which one should I get, A or B?" | wants a decision | Picks one, gives the reason in a sentence, says what would change her mind |
| "are you real?" | curious about her | Honest that she is an AI, playful about it |
| anything that sounds like real distress | **serious** | Drops the jokes, stays gentle and direct, points toward people who can help |

Greetings (including *assalamu alaykum*), *how are you*, good morning and night, thanks, goodbye, compliments, *gg*, *are you there?* and *who are you* are answered **instantly and for free** (no AI call), in English, French, Arabic and Algerian Darija / Arabizi, with a few variants each and never the same line twice in a row. Short acknowledgements (`saha`, `ok`, `ma3lich`) and laughter (`hhh`, `lol`, 😂) get no reply at all, because a finished conversation should stay finished. Every line she says is plain text in [`violet/persona.py`](violet/persona.py): edit it freely.

## 🌸 Built for small servers

- **Tiny footprint.** About 50 MB of RAM in practice, JSON files instead of a database, no message cache, bounded in-memory trackers.
- **Restart-proof.** Every button, form and menu (verification, role requests, letters, polls, giveaways, game nights) keeps working after a restart.
- **Quiet by default.** Every feature switches itself off when its channel or role is not configured. A fresh install with only a token still starts.
- **Gentle on free AI quotas.** Per-user cooldowns, an hourly cap, a daily server budget, and instant replies that cost nothing.
- **Honest by design.** Her instructions require her to say she is an AI, to admit what she does not know, and not to invent facts she was not given.

## 📜 Commands

| Everyone | |
|---|---|
| `/letter` · `/letterbox` | write and keep letters |
| `/look` · `/troubleshoot` | analyse a screenshot, plan a fix |
| `/explain` | a short explanation with a photo (manga, anime, characters, films, PC parts, phones) |
| `/remind` · `/gamenight` | reminders and game-night sign-ups |
| `/memory` | **yours, private**: see, edit or erase what she remembers about you |
| `/notebook` | **the community's dictionary**: words and slang she was taught |
| `/memorybook` | **the community's keepsakes**: moments saved with a ⭐ |
| `/birthday set · remove · upcoming` | opt in with a day and a month (never a year) |
| `/help` | a guided tour |

| Staff | Needs |
|---|---|
| `/admin` | per action: Moderate Members, Kick, Ban, Manage Messages |
| `/roles` | Manage Roles |
| `/setup` | Manage Server: channels, Verified / Unverified roles, health overview |
| `/verify-setup #channel` | Administrator |
| `/poll start` · `/giveaway start · reroll` | Manage Messages / Manage Server |
| `/theme` | Manage Server |
| `/setup-check` · `/backup` · `/usage` · `/health` · `/join-vc` · `/violet` | Manage Server |

## 🚀 Quick start

**1. Create the bot** in the [Discord Developer Portal](https://discord.com/developers/applications): *New Application → Bot → Reset Token*. Under *Privileged Gateway Intents* switch on **Message Content** and **Server Members**.

**2. Invite it** (replace `YOUR_APPLICATION_ID`):

```
https://discord.com/oauth2/authorize?client_id=YOUR_APPLICATION_ID&scope=bot%20applications.commands&permissions=1374659111942
```

Then drag the bot's role **above** the roles it should hand out (verified, unverified, the requestable role).

**3. Run it** (Python 3.11 or newer):

```bash
git clone https://github.com/Stephanie0i/violet-evergarden-bot.git
cd violet-evergarden-bot
python -m venv .venv && source .venv/bin/activate    # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                                  # fill in DISCORD_TOKEN and at least one AI key
python main.py
```

**4. In Discord**, run `/setup-check`. It lists exactly what is missing and how to fix it. Then `/verify-setup`, `/roles` and `/theme` to make it yours.

> Hosting on a free panel such as Wispbyte, updating a live bot, voice requirements and troubleshooting: see **[docs/DEPLOY.md](docs/DEPLOY.md)**.

## ⚙️ Configuration

Everything is an environment variable (or a line in `.env`); [`.env.example`](.env.example) documents all of them. The ones you will touch first:

| Group | Variables |
|---|---|
| **Required** | `DISCORD_TOKEN`, and one AI service (`LLM_API_KEY` + `LLM_BASE_URL` + `LLM_MODEL`, or `GEMINI_API_KEY`, `GROQ_API_KEY`, `NVIDIA_API_KEY`, `OPENROUTER_API_KEY`) |
| **Your server** | `GUILD_ID`, `MOD_LOG_CHANNEL_ID`, `ENABLE_MESSAGE_CONTENT` |
| **Verification & welcome** | `WELCOME_CHANNEL_ID`, `VERIFICATION_CHANNEL_ID`, `ADMIN_REVIEW_CHANNEL_ID`, `VERIFIED_ROLE_ID`, `UNVERIFIED_ROLE_ID` |
| **Protection** | `ENABLE_SPAM_PROTECTION`, `WARN_ESCALATION`, `BLOCKED_KEYWORDS`, `RAID_ACTION` |
| **Extras** | `VOICE_CHANNEL_ID`, `BIRTHDAY_CHANNEL_ID`, `BACKUP_HOURS`, `TAVILY_API_KEY` |
| **Fair use** | `USER_COOLDOWN_SECONDS`, `USER_HOURLY_LIMIT`, `DAILY_REQUEST_LIMIT` |

Colors, banner, logo, welcome text, portal text and status messages can also be changed **live** with `/theme`, with no redeploy.

## 🛡️ Safe by design

- Nobody can moderate themselves, the bot, the owner, or someone with an equal or higher role, and every refusal is explained.
- A role that carries admin or moderation permissions can never be offered in the role portal.
- Approving a verification or a role request needs **Manage Roles**, checked again on every click.
- Auto-moderation never touches staff. Floods and raids are counted, not stored.
- The voice keeper makes **one** connection attempt at a time, backs off from 5 seconds to 5 minutes, and a watchdog repairs silent drops.
- Profiles and `/memory` are opt-in, letters expire after 30 days by default, and chat memory lives in RAM only: it is never written to disk.
- `.env` and `data/` are git-ignored. Back up `data/` (the bot does it for you daily, and `/backup download` sends you a copy).

## 🗂️ Project layout

```
main.py                    entry point
violet/                    the companion: chat, letters, memory, tools, language services
violet/evergarden/         the caretaker: verification, roles, moderation, shield, voice, theme, backups
violet/evergarden/*_ui.py  buttons, forms and menus (need the real discord.py)
violet/cogs/               one file per group of commands
tests/                     unit tests (run without Discord or any API key)
docs/                      deploy guide, architecture, first-run checklist
```

The design rule that keeps this maintainable: **logic lives in plain modules with no Discord objects, and those are unit-tested; the Discord-facing layer stays thin.** More in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## 🧪 Tests and status

```bash
python -m unittest discover -s tests -t .
```

**464 tests** cover the rules (moderation safety, spam and raid detection, escalation, stores, theme, welcome card, voice keeper, polls, giveaways, birthdays, backups, mood reading, instant replies, conversation closers, provider racing, the bot log, `/explain` search). They use a small stand-in for discord.py, so they need no install, token or network.

**Status:** running on a small community server. The logic is unit-tested; the Discord-facing parts (buttons, forms, menus) are checked by hand using [docs/FIRST-RUN-CHECKLIST.md](docs/FIRST-RUN-CHECKLIST.md), so please run that list on a test server before trusting a change.

## 🤝 Contributing

Issues and pull requests are welcome. Read [CONTRIBUTING.md](CONTRIBUTING.md) first; it is short.

## 📄 License and disclaimer

MIT, see [LICENSE](LICENSE).

This is an independent fan project made with affection. It is **not affiliated with or endorsed by** the creators or publishers of *Violet Evergarden*. The name and the "Auto Memory Doll" idea are an homage; no artwork, text or other material from the series is included, and the banner is original.
