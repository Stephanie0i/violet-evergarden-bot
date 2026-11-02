"""Deciding when a message is meant for Violet, and the small things she answers without any AI."""
from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass

from .persona import QUICK_AR, QUICK_EN
from .timeparse import parse_duration

_ARABIC = re.compile(r"[\u0600-\u06FF]")
_PUNCT = ",:;!?،؟-–—"

_GREET = (
    r"(?:hey|hi|hello|yo|ok|okay|so|oh|dear|good\s+(?:morning|evening|afternoon|night)|"
    r"مرحبا|مرحباً|اهلا|أهلا|هلا|سلام|يا|صباح\s+الخير|مساء\s+الخير)"
)
_CUE = (
    r"(?:can|could|would|will|do|does|did|what|whats|what's|why|how|when|where|who|which|please|pls|help|tell|"
    r"explain|show|give|write|remind|remember|should|any|i|my|me|we|let's|lets|recommend|suggest|check|look|"
    r"thoughts|are\s+you|you|is\s+it|"
    r"وش|ما|ماذا|كيف|هل|لماذا|متى|اين|أين|ممكن|ساعدني|ساعديني|ساعدينا|اشرح|اشرحي|قل|قولي|اكتب|اكتبي|ذكرني|ذكريني|تذكر|عندي|انا|أنا)"
)


@dataclass(frozen=True)
class Detector:
    aliases: tuple[str, ...]

    def _names(self) -> str:
        return "|".join(re.escape(a) for a in sorted(self.aliases, key=len, reverse=True))

    def by_name(self, text: str) -> tuple[bool, str]:
        """(addressed?, text with her name removed). Only direct address counts: 'Violet, ...' / 'hey Violet ...' /
        '... Violet?'. A colour or a name in the middle of a sentence does not."""
        text = text or ""
        if not self.aliases or not text.strip():
            return False, text
        names = self._names()
        flags = re.IGNORECASE | re.DOTALL

        m = re.match(rf"^\s*(?P<pre>(?:{_GREET}\s*[,!:،]?\s+){{0,3}})(?:{names})(?![\w])(?P<rest>.*)$", text, flags)
        if m:
            rest = m.group("rest")
            stripped = rest.strip()
            if (
                not stripped
                or re.search(r"(?:^|\s)يا\s*$", m.group("pre"))  # Arabic vocative "يا فيوليت"
                or (rest[:1] in _PUNCT and not (rest[:1] in "-–—" and rest[1:2].strip()))  # 'Violet-coloured' is not address
                or re.match(r"\s+[-–—]\s", rest)  # 'Violet - can you…' / 'Violet — hello'
                or re.match(rf"\s+{_CUE}(?![\w])", rest, flags)
                or text.rstrip().endswith(("?", "؟"))
            ):
                return True, rest.lstrip(" " + _PUNCT).strip()

        end = re.search(rf"(?:[,،:;-]\s*|\s)(?:{names})\s*[?؟!.]*\s*$", text, flags)
        if end and (text[end.start()] in ",،:;-" or "?" in text[end.start():] or "؟" in text[end.start():] or "!" in text[end.start():]):
            return True, text[: end.start()].strip()

        inline = re.search(rf"(?:^|[.!?؟\n]\s*)(?:{names})\s*[,:،]", text, flags)
        if inline:
            cleaned = (text[: inline.start()] + " " + text[inline.end():]).strip(" \n")
            return True, re.sub(r"\s{2,}", " ", cleaned)
        return False, text


class FollowupTracker:
    """Lets a one-to-one conversation continue without repeating her name, until someone else joins in."""

    def __init__(self, window_seconds: float, *, clock=time.monotonic) -> None:
        self.window = window_seconds
        self._clock = clock
        self._state: dict[int, dict] = {}

    def note_message(self, channel_id: int, user_id: int) -> None:
        """Call for every human message: another person speaking ends the one-to-one stretch."""
        st = self._state.get(channel_id)
        if st and st["user"] != user_id:
            st["interrupted"] = True

    def note_reply(self, channel_id: int, user_id: int) -> None:
        self._state[channel_id] = {"user": user_id, "at": self._clock(), "interrupted": False}
        if len(self._state) > 500:
            cutoff = self._clock() - self.window
            for cid in [c for c, s in self._state.items() if s["at"] < cutoff]:
                self._state.pop(cid, None)

    def is_followup(self, channel_id: int, user_id: int) -> bool:
        st = self._state.get(channel_id)
        if not st or self.window <= 0:
            return False
        return st["user"] == user_id and not st["interrupted"] and self._clock() - st["at"] <= self.window


# --------------------------------------------------------------------------- no-AI replies
def _q(pattern: str) -> re.Pattern:
    """A whole-message pattern: the message must be nothing but this, plus optional punctuation or emoji."""
    return re.compile(rf"^(?:{pattern})[\W_]*$", re.I)


# Order matters: the first pattern that matches the whole message wins.
_QUICK: tuple[tuple[str, re.Pattern], ...] = (
    ("night", _q(r"good\s*night|gn|night\s*night|nighty|sweet\s+dreams|nite|تصبح\s+على\s+خير|تصبحين\s+على\s+خير|ليلة\s+سعيدة|bonne\s+nuit")),
    ("morning", _q(r"good\s*morning|gm|morning|top\s+of\s+the\s+morning|صباح\s+الخير|صباح\s+النور|sbah\s+el\s+khir|sabah\s+el\s*kh?eir|bonjour")),
    ("evening", _q(r"good\s*evening|evening|مساء\s+الخير|مساء\s+النور|bonsoir")),
    ("how_are_you", _q(
        r"(?:(?:hi|hello|hey|yo)[,!.\s]+)?(?:how\s*(?:are|r)\s*(?:you|u|ya)(?:\s+(?:doing|today|going))?|how'?s\s+it\s+going|how\s+is\s+it\s+going|what'?s\s*up|whats\s*up|wassup|how\s+have\s+you\s+been|how\s+do\s+you\s+do)|"
        r"كيف\s+حالك|كيف\s+حالكِ|كيفك|كيف\s+الحال|شلونك|شخبارك|اخبارك|أخبارك|لاباس|labas|wach\s+rak|wesh\s+rak|واش\s+راك|واش\s+راكي|شحالك|كي\s+راك|ça\s+va|ca\s+va|comment\s+ça\s+va"
    )),
    ("greeting", _q(
        r"h+i+|he+y+a?|hel+o+|yo+|hiya|howdy|sup|salut|hola|cc|good\s+afternoon|ahoy|"
        r"salam|slm|salam\s+alaykum|سلام|السلام\s+عليكم|مرحبا|مرحباً|اهلا|أهلا|هلا|اهلين|أهلين|هلا\s+والله|ahla|ahlan|marhaba|hala"
    )),
    ("thanks", _q(r"thanks|thank\s+you|thank\s+u|thx|ty|tysm|many\s+thanks|cheers|merci|choukran|shukran|شكرا|شكراً|شكرا\s+لك|شكراً\s+لك|مشكور|مشكورة|يعطيك\s+العافية|جزاك\s+الله\s+خيرا|بارك\s+الله\s+فيك")),
    ("bye", _q(r"bye+|goodbye|good\s*bye|see\s+(?:you|ya)(?:\s+(?:later|soon|tomorrow))?|cya|ttyl|gtg|g2g|i\s+(?:have\s+to|gotta|got\s+to)\s+go|مع\s+السلامة|باي|الى\s+اللقاء|إلى\s+اللقاء|في\s+أمان\s+الله|بالسلامة|bslama|besslama|au\s+revoir")),
    ("compliment", _q(
        r"you(?:'re|\s+are|r)\s+(?:the\s+)?(?:best|awesome|amazing|great|cute|nice|smart|cool|sweet|lovely|wonderful|incredible|funny|kind|a\s+star)(?:\s+\w+)?|"
        r"i\s+(?:love|like|adore)\s+(?:you|u)|love\s+(?:you|u)|good\s+(?:bot|girl|job)|best\s+(?:bot|ai)|nice\s+(?:one|work)|well\s+done|great\s+job|"
        r"أنت\s+(?:رائعة|ممتازة|لطيفة|جميلة|ذكية|الأفضل|شاطرة)|احبك|أحبك|ممتازة|شاطرة|رائعة|عمل\s+رائع"
    )),
    ("sorry", _q(r"(?:so\s+)?sorry|sry|my\s+bad|oops|oopsie|pardon\s+me|apologies|آسف|اسف|آسفة|اسفة|معذرة|سامحيني|désolé")),
    ("gg", _q(r"gg(?:\s*wp)?|ggwp|wp|well\s+played")),
    ("laugh", _q(r"lo+l+|lmao+|rofl|ha(?:ha)+h?|he(?:he)+|xd+|ههه+|هاها+|😂|🤣|😄|😆")),
    ("who", _q(
        r"who\s+(?:are|r)\s+(?:you|u)|what\s+(?:are|r)\s+(?:you|u)|what(?:'s|\s+is)\s+your\s+name|who\s+is\s+(?:this|violet)|are\s+you\s+(?:a\s+)?(?:bot|ai|robot|human)|"
        r"من\s+(?:أنت|انت|أنتِ|انتي)|مين\s+(?:أنت|انت|انتي)|شكون\s+(?:نتي|انت)|ما\s+(?:هو\s+)?اسمك|هل\s+أنت\s+(?:بوت|روبوت|إنسان|بشر)"
    )),
    ("what_can_you_do", _q(
        r"what\s+can\s+you\s+do(?:\s+for\s+me)?|what\s+do\s+you\s+do|how\s+do\s+i\s+use\s+you|how\s+do\s+you\s+work|what\s+are\s+your\s+(?:commands|features)|"
        r"ماذا\s+(?:تستطيعين|تفعلين|تقدمين)|ما\s+الذي\s+تستطيعين|شنو\s+تقدرين|ايش\s+تسوين|وش\s+تسوين"
    )),
)


def quick_reply(text: str, name: str) -> str | None:
    """Instant, free replies for the small social moments (greetings, how are you, thanks, goodbye, compliments, gg, ...).

    Only when the WHOLE message is one of these. Anything with a real question in it returns None so the AI answers.
    """
    t = (text or "").strip()
    if not t or len(t) > 60:
        return None
    pool = QUICK_AR if _ARABIC.search(t) else QUICK_EN
    for kind, pattern in _QUICK:
        if pattern.match(t) and kind in pool:
            return random.choice(pool[kind]).format(name=name)
    return None


# --------------------------------------------------------------------------- command-like phrases
_REMEMBER = re.compile(r"^(?:please\s+)?remember\s+(?:that\s+)?(?P<note>.{4,200})$|^(?:من فضلك\s+)?تذكر\s+(?:أن|ان)?\s*(?P<note_ar>.{4,200})$", re.I | re.S)
_REMIND = re.compile(
    r"^(?:please\s+)?remind\s+me\s+(?:in|after)\s+(?P<dur>.+?)\s+(?:to|that|about|of)\s+(?P<what>.+)$", re.I | re.S
)
_LETTER = re.compile(
    r"(?:write|ghost\s*-?write|draft|compose|make)\s+(?:me\s+|us\s+)?(?:a\s+|an\s+)?(?:letter|note|message)\b|"
    r"(?:اكتب|اكتبي)\s+(?:لي\s+)?رسالة",
    re.I,
)


_TEACH = re.compile(
    r"^(?:please\s+)?(?:learn|note|write\s+down|add\s+to\s+your\s+notebook)\s+(?:that\s+)?[\"“']?(?P<term>[^\"”']{2,40}?)[\"”']?\s+"
    r"(?:means|mean|is\s+short\s+for|stands\s+for|is\s+when)\s+(?P<meaning>.{3,200})$",
    re.I | re.S,
)


def match_teach(text: str) -> tuple[str, str] | None:
    """'learn that gg means good game' -> ('gg', 'good game'). Checked before match_remember."""
    m = _TEACH.match((text or "").strip())
    if not m:
        return None
    term, meaning = m.group("term").strip(), m.group("meaning").strip().rstrip(".")
    return (term, meaning) if term and meaning else None


def match_remember(text: str) -> str | None:
    m = _REMEMBER.match((text or "").strip())
    note = (m.group("note") or m.group("note_ar")) if m else None
    return note.strip().rstrip(".") if note else None


def match_remind(text: str) -> tuple[int, str] | None:
    m = _REMIND.match((text or "").strip())
    if not m:
        return None
    seconds = parse_duration(m.group("dur"))
    what = m.group("what").strip()
    return (seconds, what) if seconds and what else None


def wants_letter(text: str) -> bool:
    return bool(_LETTER.search(text or ""))
