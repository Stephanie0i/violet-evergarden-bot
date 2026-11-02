# Deploying Violet Evergarden

This guide gets the bot online, keeps it healthy, and shows how to update a live one without losing anything.

## What you need

| | |
|---|---|
| **Python** | 3.11 or newer |
| **Memory** | 512 MB is plenty (about 50 MB in normal use) |
| **Disk** | a folder that survives restarts, for `data/` (letters, settings, backups) |
| **Network** | outbound HTTPS to Discord and to your AI provider |
| **AI key** | at least one of Gemini, Groq, NVIDIA, OpenRouter, or any OpenAI-compatible service |

## 1. The Developer Portal

*Applications → your application → Bot*

| Setting | Value | Why |
|---|---|---|
| **Message Content Intent** | on | she hears her name, the word filter and repeat detection work |
| **Server Members Intent** | on | welcome cards and the quarantine role |
| Presence Intent | off | not used |
| **Requires OAuth2 Code Grant** | **off** | when on, the normal invite link is refused |
| Public Bot | off (recommended) | otherwise anyone can add her to other servers and spend your AI quota |

If an intent is requested by the bot but not enabled here, startup stops with a message that says which one.

## 2. Invite and permissions

```
https://discord.com/oauth2/authorize?client_id=YOUR_APPLICATION_ID&scope=bot%20applications.commands&permissions=1374659111942
```

| Permission | Used for |
|---|---|
| View Channels, Send Messages, Send Messages in Threads, Embed Links, Read Message History | talking, cards, clearing messages |
| Manage Messages | auto-moderation and `/admin` clear messages |
| Manage Roles | verification and role requests |
| Kick Members, Ban Members, Moderate Members | `/admin`, spam timeouts, warning escalation |
| Connect | the optional 24/7 voice channel |

**Role order matters.** In *Server Settings → Roles*, drag the bot's role **above** every role it must hand out (verified, unverified, the requestable role) and above members it should be able to moderate. Discord never lets a bot manage a role at or above its own.

## 3. Configure

Copy `.env.example` to `.env`. A minimal start:

```ini
DISCORD_TOKEN=your-bot-token
GUILD_ID=your-server-id            # slash commands then appear instantly
ENABLE_MESSAGE_CONTENT=true
GEMINI_API_KEY=your-key            # or the LLM_* trio, GROQ_, NVIDIA_, OPENROUTER_
MOD_LOG_CHANNEL_ID=a-private-staff-channel
```

Add the rest feature by feature (see the comments in `.env.example`). Right-click a channel or role and choose *Copy ID*; turn on *Developer Mode* under *Settings → Advanced* first. **Keep one line per variable:** with a duplicated key, the last one wins silently.

## 4. Run it

```bash
pip install -r requirements.txt
python main.py
```

On a free panel such as Wispbyte:

1. Upload `main.py`, `requirements.txt` and the `violet/` folder (use SFTP for folders). **Never upload your `.env` into a public place, and never commit it.**
2. Set the variables in the panel, or put the `.env` next to `main.py` on the host.
3. Startup command: `python main.py`.
4. Free hosts often want an occasional login or renewal; check your provider's rules.

Some panels run `pip install -r requirements.txt` on every start (you will see "Requirement already satisfied" lines in the console). If yours does not, install the requirements once from its console or SFTP tooling.

## 5. Optional: the 24/7 voice channel

Set `VOICE_CHANNEL_ID`. Voice needs `PyNaCl` and, on discord.py 2.7+, the `davey` package; both are in `requirements.txt`. If they cannot be installed on your host, leave `VOICE_CHANNEL_ID` empty and everything else keeps working; `/setup-check` says which package is missing.

## 6. Updating a live bot

1. Stop the bot. Take a snapshot or run `/backup download` first.
2. Replace `main.py` and the `violet/` folder. **Do not touch `.env` or `data/`.**
3. Compare your `.env` with the new `.env.example` for new settings; every new feature is off until you configure it.
4. Start it and read the console: you want a line saying the bot is online and **no** `Could not load violet.cogs.…` lines. One broken part never stops the others.
5. Run `/setup-check` in Discord.

New commands are synced automatically when they change (`SYNC_COMMANDS=auto`). With `GUILD_ID` set they appear instantly; globally it can take up to an hour.

## Troubleshooting

| You see | Usually means | Fix |
|---|---|---|
| *A privileged intent is requested but not enabled* | an intent is off in the Portal | switch it on, or set `ENABLE_MESSAGE_CONTENT=false` / `ENABLE_MEMBERS_INTENT=false` |
| New members get no role or welcome | Server Members Intent off, or the bot's role is below the target role | see sections 1 and 2; `/setup-check` shows which |
| Verification approves but no role is given | role order, or the role is managed by an integration | move the bot's role up |
| *Could not load violet.cogs.x* | a bug or missing setting in that one part | read the traceback below it; everything else still works |
| She never answers by name | Message Content Intent off | section 1, and `ENABLE_MESSAGE_CONTENT=true` |
| *I couldn't reach any of my language services* | keys, quota or provider outage | `/violet` shows each provider's health |
| *Slash commands unchanged — skipping sync* | nothing to do | normal: commands only sync when they change |
| Everything is posted twice | two copies of the bot are running | stop the old one |
| Voice stays *Disconnected* | PyNaCl or davey missing, or no Connect permission | `/setup-check` |
