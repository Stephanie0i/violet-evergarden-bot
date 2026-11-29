# First-run checklist

The logic is covered by unit tests; the buttons, forms and menus can only be proven in Discord. Run this list on a **test server with a test bot** whenever you change something in `violet/evergarden/*_ui.py`, `violet/cogs/` or the persistent buttons.

Use two accounts: yours (staff) and a plain member.

## Basics
- [ ] The bot starts and the console says it is online, with no `Could not load violet.cogs.…` lines
- [ ] `/setup-check` runs; every red line is something you really have not set up yet
- [ ] `/help` opens, including the **Server care** page
- [ ] `/health` shows ping, uptime and memory
- [ ] `/setup`: both pages open, the channel pickers save, **Configure verification roles** saves two different roles, **Run health check** answers
- [ ] With `LOG_CHANNEL_ID` and `MOD_LOG_CHANNEL_ID` set, the bot log shows a *Violet is online* message and `/setup-check` lists both channels

## Verification and welcome
- [ ] `/verify-setup #channel` posts the portal; the button opens the three-question form
- [ ] Sending the form posts a card in the review channel with a **Status: waiting** line
- [ ] **Approve** gives the verified role, removes the unverified role, updates the card with who and how long it took, and writes to the staff log
- [ ] **Reject** works and logs
- [ ] A second account joining gets the welcome card and the unverified role
- [ ] **Restart the bot**, then press Approve/Reject on an old card and the portal button: they must still work

## Role requests
- [ ] `/roles`: choosing an admin-level role is refused; choosing a normal role works; choose the review channel; **Post portal here**
- [ ] The member presses the single button, fills the form; staff approve one request and reject another with a note
- [ ] Restart and press a button on an old card

## Moderation
- [ ] `/admin`: select a member, then Warn, Timeout (`10m`), Untimeout, Warnings, Kick, Ban, Unban
- [ ] Clear messages deletes the **newest** messages
- [ ] A non-staff member posting `discord.gg/abc` is removed and logged; staff are not touched
- [ ] Eight quick messages from a non-staff account: removed, timed out, logged
- [ ] Three warnings on a test member: the third one times them out automatically

## Everyday features
- [ ] `/poll start` with two options: vote from two accounts, change a vote, end it; restart mid-poll and vote again
- [ ] `/giveaway start duration:1m`: enter, wait a minute, a winner is announced; `/giveaway reroll` picks someone else
- [ ] `/birthday set` for today with a birthday channel configured: one wish appears at the chosen hour
- [ ] `/backup now` creates a zip; `/backup download` sends it privately
- [ ] `/letter`, saying "Violet, hello", `/remind` still work
- [ ] `/explain` with a manga title, a character, a GPU and a phone: one photo and a short explanation each; a nonsense subject gives a clear "nothing found" and an entry in the bot log

## Voice (optional)
- [ ] With `VOICE_CHANNEL_ID` set, the bot joins and stays
- [ ] Move it to another channel by hand: it returns within about a minute
- [ ] Disconnect it: it returns; `/health` shows *Connected*

## Her personality
Say each of these to her and check the reply fits:
- [ ] "Violet, how are you"
- [ ] "I'm bored"
- [ ] "I finally built my first PC!"
- [ ] "I'm so tired today"
- [ ] "which should I buy, A or B?"
- [ ] something rude, then something sad: the tone must change between them
- [ ] "assalamu alaykum" is answered "وعليكم السلام"; "saha", "ok" and "hhh" get no reply; "machi m3ak" makes her stop following the conversation
- [ ] Stop the first AI service (wrong key): a slow or failing provider no longer holds a question for a minute; the failure appears in the bot log
