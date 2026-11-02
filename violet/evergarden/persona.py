"""The server-care phrases (automod notices, errors) in the Auto Memory Doll voice. Edit freely: they are plain text."""
from __future__ import annotations

import random
from typing import Sequence

PHRASES: dict[str, tuple[str, ...]] = {
    "automod_invite": (
        "Invitations to other places cannot be delivered here.",
        "Please keep invitations to other servers out of our letters.",
    ),
    "automod_keyword": (
        "That word has been struck from our letters.",
        "Please choose gentler words — your message was removed.",
    ),
    "automod_spam": (
        "Whoa, that was a lot of messages at once! I tidied up. Take a short breather.",
        "That was quick, even for me. I cleared the pile and gave you a short pause.",
    ),
    "automod_mentions": (
        "That is a lot of people to ping in one go. I removed it. Ask one person at a time, please.",
        "Pinging half the server is too loud for a quiet garden. I took the message down.",
    ),
    "generic_error": (
        "Forgive me, something went wrong. Please try again in a moment.",
        "My apologies — I could not finish that letter. Please try once more.",
    ),
}


def pick(items: Sequence[str]) -> str:
    return random.choice(list(items))


def signature(brand: str) -> str:
    return f"\n\n*— {brand}, Auto Memory Doll*"
