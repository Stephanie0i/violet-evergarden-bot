# Contributing

Thank you for helping. This is a small project; a few simple habits keep it healthy.

## Run the tests

```bash
python -m unittest discover -s tests -t .
```

They need no Discord token, no network and no discord.py install (they use a small stand-in). Please keep them green.

## How the code is organised

- **Logic goes in plain modules** with no Discord objects (rules, stores, parsers, detectors). Those get unit tests.
- **Discord-facing code stays thin** (`*_ui.py` files and `violet/cogs/`): it asks the logic what to do and shows the result.
- **Buttons must survive restarts.** Use a `discord.ui.DynamicItem` whose `custom_id` carries what it needs (see `violet/evergarden/engage_ui.py`).
- **Stay light.** The bot targets a 512 MB free host: no databases, no unbounded caches, no message cache.
- **Her words are plain text** in `violet/persona.py` and `violet/evergarden/persona.py`. Keep her honest, warm and specific; avoid stock assistant phrases.

## Before opening a pull request

1. Add or update tests for any logic you change.
2. If you touched buttons, forms or menus, run the relevant part of [docs/FIRST-RUN-CHECKLIST.md](docs/FIRST-RUN-CHECKLIST.md) on a test server.
3. Never commit `.env`, `data/` or real server IDs.

Bug reports are most useful with the console lines around the error (remove any token or key first).
