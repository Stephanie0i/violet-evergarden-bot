"""Deciding when a message is meant for Violet, and the small things she answers without any AI."""
from __future__ import annotations

import random
import re
import time
from dataclasses import dataclass

from .persona import QUICK_AR, QUICK_DZ, QUICK_EN, QUICK_FR, QUICK_SALAM
from .timeparse import parse_duration

_ARABIC = re.compile(r"[\u0600-\u06FF]")
_FRENCH = re.compile(r"\b(?:salut|bonjour|bonsoir|merci|ça va|ca va|bonne nuit|bonne soirée|bonne soiree|au revoir|désolé|desole|coucou|bjr|pardon|dsl|cv|comment|quoi|tu\s+fais|t'es|es-tu|qui\s+es)\b", re.I)
_DARIJA = re.compile(r"\b(?:wach|wesh|rak|raki|labas|saha|s7a|salam|slm|bslama|besslama|bsa7a|3aslama|sbah|saha|sahit|sa7it|saha|kifach|choukran|chokran|shokran|ahla|ahlan|mrhba|marhba|marhaba|yslm|tsbah|tsb7|mlih|bessah|yaatik|3lach|ch7al|win|mlih|mliha|makanch|ma3lich|lbas|lbes|labes|kif|kifrak|tdir|hna|hnaya|kayna|kayen|chkoun|shkoun|sba7|masa|msa|tbarkellah|tbarkallah|smh7li|smahli|sm7li|smhli|aslama|slama|3lik|3likoum|khoya|sahbi|dayra|nta|nti)\b|واش|راك|راكي|لاباس|صحا|علاه|كيفاش|شحال|وين|ماكانش|ماشي", re.I)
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
        self._blocked: dict[tuple[int, int], float] = {}

    def block(self, channel_id: int, user_id: int, seconds: float) -> None:
        """The member said they are not talking to her: no follow-up answers for them here for a while."""
        self._blocked[(channel_id, user_id)] = self._clock() + seconds
        st = self._state.get(channel_id)
        if st and st["user"] == user_id:
            st["interrupted"] = True
        if len(self._blocked) > 500:
            now = self._clock()
            self._blocked = {k: t for k, t in self._blocked.items() if t > now}

    def is_blocked(self, channel_id: int, user_id: int) -> bool:
        until = self._blocked.get((channel_id, user_id))
        return bool(until and until > self._clock())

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
        if not st or self.window <= 0 or self.is_blocked(channel_id, user_id):
            return False
        return st["user"] == user_id and not st["interrupted"] and self._clock() - st["at"] <= self.window


# --------------------------------------------------------------------------- no-AI replies
def _q(pattern: str) -> re.Pattern:
    """A whole-message pattern: the message must be nothing but this, plus optional punctuation or emoji."""
    return re.compile(rf"^(?:{pattern})[\W_]*$", re.I)


# Order matters: the first pattern that matches the whole message wins.
_QUICK: tuple[tuple[str, re.Pattern], ...] = (
    ("night", _q(r"good\s*night|gn|night\s*night|nighty|sweet\s+dreams|nite|tsbah\s+3la\s+khir|tsb7\s+3la\s+khir|tisbah\s+3la\s+khir|tbah\s+3la\s+khir|تصبح\s+على\s+خير|تصبحين\s+على\s+خير|ليلة\s+سعيدة|bonne\s+nuit|bon\s+nuit")),
    ("morning", _q(r"good\s*morning|gm|morning|top\s+of\s+the\s+morning|صباح\s+الخير|صباح\s+النور|sbah\s+(?:el\s+|l)?(?:khir|kheir|nour|enour)|sba7\s+(?:el\s+|l)?(?:khir|kheir)|sabah\s+el\s*kh?eir|bonjour|bjr")),
    ("evening", _q(r"good\s*evening|evening|مساء\s+الخير|مساء\s+النور|masa\s+(?:el\s+|l)?(?:khir|kheir|nour)|msa\s+(?:el\s+|l)?(?:khir|kheir)|bonsoir|bsr")),
    ("doing", _q(
        r"what\s+(?:are|r)\s+(?:you|u)\s+doing(?:\s+(?:now|rn))?|what\s+you\s+doing|wyd|wach\s+(?:tdir|dayra)|wach\s+rak\s+(?:tdir|dayra)|rak\s+tdir\s+wach|tu\s+fais\s+quoi(?:\s+(?:la|là))?|qu'?est[-\s]ce\s+que\s+tu\s+fais|واش\s+(?:تدير|راك\s+تدير)|شنو\s+تدير|ماذا\s+تفعل(?:ين)?"
    )),
    ("how_are_you", _q(
        r"(?:(?:hi|hello|hey|yo)[,!.\s]+)?(?:how\s*(?:are|r)\s*(?:you|u|ya)(?:\s+(?:doing|today|going))?|how'?s\s+it\s+going|how\s+is\s+it\s+going|what'?s\s*up|whats\s*up|wassup|how\s+have\s+you\s+been|how\s+do\s+you\s+do|hru|how\s+u)|"
        r"كيف\s+حالك|كيف\s+حالكِ|كيفك|كيف\s+الحال|شلونك|شخبارك|اخبارك|أخبارك|لاباس|لاباس\s+عليك|كيفاش\s+راك|كيراك|كي\s+راك|شحالك|واش\s+راك|واش\s+راكي|"
        r"labas|lbas+|lbes+|labes+|(?:la|l)bas\s+3lik(?:oum)?|wach\s+rak|wesh\s+rak|kifach\s+rak|kif\s*rak|kifrak|ça\s+va|ca\s+va|cv|comment\s+ça\s+va|comment\s+tu\s+vas|ça\s+roule|ca\s+roule"
    )),
    ("greeting", _q(
        r"h+i+|he+y+a?|hel+o+|hello\s+there|yo+|hiya|howdy|sup|salut|hola|cc|coucou|good\s+afternoon|ahoy|"
        r"salam|slm|salam\s+khoya|سلام|مرحبا|مرحباً|اهلا|أهلا|هلا|اهلين|أهلين|هلا\s+والله|ahla(?:\s+w\s+sahla)?|ahla\s+khoya|ahlan|ahlen|marhaba|mrhba|marhba|hala|wesh|wach|slm+|salam+u?|aslama|slama"
    )),
    ("thanks", _q(r"thanks|thank\s+you|thank\s+u|thx|ty|tysm|many\s+thanks|cheers|merci|choukran|chokran|shokran|shukran|sahit|sa7it|saha|sahha|barakallahou?\s*fik|yaatik\s+(?:sa7a|saha|essaha)|شكرا|شكراً|شكرا\s+لك|شكراً\s+لك|مشكور|مشكورة|يعطيك\s+العافية|جزاك\s+الله\s+خيرا|بارك\s+الله\s+فيك")),
    ("bye", _q(r"bye+|goodbye|good\s*bye|see\s+(?:you|ya)(?:\s+(?:later|soon|tomorrow))?|cya|ttyl|gtg|g2g|i\s+(?:have\s+to|gotta|got\s+to)\s+go|مع\s+السلامة|باي|الى\s+اللقاء|إلى\s+اللقاء|في\s+أمان\s+الله|بالسلامة|bslama|besslama|bsslama|3aslama|3asslama|bsa7a|a\s+demain|à\s+demain|a\s+plus|à\s+plus|au\s+revoir")),
    ("compliment", _q(
        r"you(?:'re|\s+are|r)\s+(?:the\s+)?(?:best|awesome|amazing|great|cute|nice|smart|cool|sweet|lovely|wonderful|incredible|funny|kind|a\s+star)(?:\s+\w+)?|"
        r"i\s+(?:love|like|adore)\s+(?:you|u)|love\s+(?:you|u)|good\s+(?:bot|girl|job)|best\s+(?:bot|ai)|nice\s+(?:one|work|bot)|well\s+done|great\s+job|bravo|tbarkell?ah|tbarkallah|(?:barakallahou?|barak\s+allah)\s+3lik|mash?\s*allah|machallah|"
        r"أنت\s+(?:رائعة|ممتازة|لطيفة|جميلة|ذكية|الأفضل|شاطرة)|احبك|أحبك|ممتازة|شاطرة|رائعة|عمل\s+رائع|برافو|ما\s+شاء\s+الله|تبارك\s+الله"
    )),
    ("sorry", _q(r"(?:so\s+)?sorry|sry|my\s+bad|oops|oopsie|pardon(?:\s+me)?|apologies|dsl|desole|désolé|smh7li|smahli|sm7li|smhli|آسف|اسف|آسفة|اسفة|معذرة|سامحيني|سامحني|سمحلي")),
    ("gg", _q(r"gg(?:\s*wp)?|ggwp|wp|well\s+played")),
    ("who", _q(
        r"who\s+(?:are|r)\s+(?:you|u)|what\s+(?:are|r)\s+(?:you|u)|what(?:'s|\s+is)\s+your\s+name|who\s+is\s+(?:this|violet)|are\s+you\s+(?:a\s+)?(?:bot|ai|robot|human|real)|bot|"
        r"wach\s+(?:nta|nti)|(?:chkoun|shkoun)\s+(?:nta|nti|enta|enti)|qui\s+es[-\s]tu|t'?es\s+qui|tu\s+es\s+qui|tu\s+es\s+un\s+bot|"
        r"من\s+(?:أنت|انت|أنتِ|انتي)|مين\s+(?:أنت|انت|انتي)|شكون\s+(?:نتي|انت|نتا)|ما\s+(?:هو\s+)?اسمك|هل\s+أنت\s+(?:بوت|روبوت|إنسان|بشر)"
    )),
    ("what_can_you_do", _q(
        r"what\s+can\s+you\s+do(?:\s+for\s+me)?|what\s+do\s+you\s+do|how\s+do\s+i\s+use\s+you|how\s+to\s+use\s+you|how\s+do\s+you\s+work|what\s+are\s+your\s+(?:commands|features)|help|/help|(?:your\s+)?commands|commandes|aide|"
        r"ماذا\s+(?:تستطيعين|تفعلين|تقدمين)|ما\s+الذي\s+تستطيعين|شنو\s+تقدرين|ايش\s+تسوين|وش\s+تسوين|الأوامر"
    )),
    ("presence", _q(
        r"test(?:ing)?(?:\s+(?:1\s*2\s*3|123))?|kayna|kayen|kayn|rak\s+hna(?:ya)?|raki\s+hna|are\s+you\s+(?:there|here|online|alive|awake)|(?:you|u)\s+there|anyone\s+there|t'?es\s+l[àa]|es[-\s]tu\s+l[àa]|هل\s+أنت\s+هنا|موجودة|راك\s+هنا|واش\s+راك\s+هنا"
    )),
)


_NAME = re.compile(r"(?:\b(?:ya|يا)\s+)?(?:\bviolet(?:te)?\b|فيوليت|فيولت)", re.I)
_SALAM = _q(
    r"(?:as+\s*)?(?:assalam|assalamu|assalamou|salam|salamu|salamou|salem|slm)\s*(?:3|a)?(?:a|e|i)?l(?:a|e|i)?(?:y|i)?k(?:o|u|ou)?m(?:\s+w\s*rahmat?\s*allah(?:\s+w\s*barakatuh)?)?|"
    r"السلام\s+عليكم(?:\s+ورحمة\s+الله(?:\s+وبركاته)?)?|سلام\s+عليكم|سلام\s+عليكم\s+ورحمة\s+الله"
)
_LAST_PICK: dict[str, str] = {}


def _pick(key: str, options: list[str]) -> str:
    """Random choice that never repeats the previous pick for the same situation (same line twice in a row feels like a bot)."""
    choices = [o for o in options if o != _LAST_PICK.get(key)] or options
    chosen = random.choice(choices)
    _LAST_PICK[key] = chosen
    return chosen


def quick_reply(text: str, name: str) -> str | None:
    """Instant, free replies for the small social moments (greetings, how are you, thanks, goodbye, compliments, gg, ...).

    Only when the WHOLE message is one of these. Anything with a real question in it returns None so the AI answers.
    Her own name is ignored ("hello violet" is just "hello"); the bare name ("violet?") is a presence check.
    """
    original = (text or "").strip()
    if not original or len(original) > 60:
        return None
    t = re.sub(r"\s+", " ", _NAME.sub(" ", original)).strip(" ,.!?؟،-")
    named_only = not t and bool(_NAME.search(original))
    if not t and not named_only:
        return None
    if t and _SALAM.match(t):  # "assalamu alaykum" is always answered in Arabic, in any chat language
        return _pick("salam", QUICK_SALAM)
    probe = t or original
    if _ARABIC.search(probe):
        pool = QUICK_DZ if _DARIJA.search(probe) else QUICK_AR
    elif _FRENCH.search(probe):
        pool = QUICK_FR
    elif _DARIJA.search(probe):
        pool = QUICK_DZ
    else:
        pool = QUICK_EN
    if named_only:
        return _pick(f"presence:{id(pool)}", pool["presence"]).format(name=name)
    for kind, pattern in _QUICK:
        if pattern.match(t) and kind in pool:
            return _pick(f"{kind}:{id(pool)}", pool[kind]).format(name=name)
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


# --------------------------------------------------------------------------- conversation closers
# In Algerian chat "saha", "ma3lich", "mli7", "tmam" or "ok" after an answer simply close the exchange.
# Replying ("صحيح.") or asking another question keeps a finished conversation alive artificially.
_ACK = {
    "saha", "sa7a", "s7a", "sahha", "mli7", "mlih", "mliha", "mli7a", "tmam", "tamam", "ok", "okay", "oki", "okey", "k", "kk",
    "dac", "dak", "dakor", "daccord", "d'accord", "ma3lich", "ma3lih", "ma3leh", "malich", "hamdoullah", "hamdolillah", "hamdullah",
    "alhamdulillah", "hmdl", "khlas", "aha", "ah", "ahh", "aah", "oh", "ohh", "ohoh", "oho", "hmm", "hm", "hmmm", "nice", "good",
    "cool", "great", "fine", "bahi", "hakda", "hakka", "3adi", "adi", "normal", "bsahtek", "besahtek", "bsa7tek",
    "صحا", "صحه", "تمام", "مليح", "معليش", "ماعليش", "اوكي", "اوك", "خلاص", "الحمدلله", "الحمد", "لله", "طيب", "حسنا", "باهي", "عادي", "بصحتك",
}
_THANKS = {
    "sahit", "sa7it", "sahiti", "sa7iti", "sahitek", "sahitik", "choukran", "chokran", "shokran", "shukran", "merci", "mrc", "thanks",
    "thx", "ty", "tysm", "thank", "you", "yaatik", "ya3tik", "yatik", "barak", "barakallah", "allah", "fik", "yehfdek", "rabi",
    "شكرا", "صحيت", "يعطيك", "الصحه", "بارك", "فيك", "الله",
}
_FILLER = {"ya", "yaa", "khoya", "sahbi", "sahbti", "bro", "wllh", "wallah", "wellah", "bzaf", "bzzaf", "very", "so", "much", "a", "w", "و", "يا", "خويا", "صاحبي", "بزاف"}
_WA_ALEYKUM = re.compile(r"^(?:w|wa)\s*(?:3|a)?(?:a|e|i)?l(?:a|e|i)?(?:y|i)?k(?:o|u|ou)?m\s*(?:e?s)?\s*salam")
_LAUGH = re.compile(r"^(?:h+|ha(?:ha)+|ه+|lol|lmao|xd|mdr|ptdr)$", re.I)


def _norm_closer(text: str) -> list[str]:
    t = (text or "").casefold()
    t = re.sub(r"[ًٌٍَُِّْـ]", "", t)  # arabic diacritics and tatweel
    t = t.translate(str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ى": "ي", "ة": "ه"}))
    t = re.sub(r"(.)\1{2,}", r"\1", t)  # saaaha -> saha
    t = re.sub(r"[^\w\s']", " ", t)
    return t.split()


def classify_closer(text: str) -> str | None:
    """'ack' for a bare acknowledgement ("saha", "ok", "ma3lich"), 'thanks' for plain gratitude, else None."""
    if not text or "?" in text or "؟" in text:
        return None
    text = _NAME.sub(" ", text)  # "ok violet" is just "ok"
    stripped = text.strip()
    if not stripped:
        return None
    if re.fullmatch(r"[\s😂🤣😄😆😅😹💀😭]+", stripped):
        return "laugh"  # laughter is not a question: nothing to answer
    if _WA_ALEYKUM.match(" ".join(_norm_closer(text))) or re.match(r"^\s*و?عليكم\s*(?:ال)?سلام", stripped):
        return "ack"  # the reply to HER salam closes the greeting
    tokens = _norm_closer(text)
    if not tokens or len(tokens) > 6:
        return None
    thanks = ack = laugh = False
    for tok in tokens:
        if tok in _THANKS:
            thanks = True
        elif tok in _ACK:
            ack = True
        elif _LAUGH.match(tok):
            laugh = True
        elif tok in _FILLER:
            continue
        else:
            return None
    if thanks:
        return "thanks"
    if ack:
        return "ack"
    return "laugh" if laugh else None


# --------------------------------------------------------------------------- "I'm not talking to you"
_NOT_YOU = re.compile(
    r"(?:"
    # English
    r"(?:i\s*(?:'m|am|was|wasn'?t|was\s+not|am\s+not)\s+(?:not\s+)?(?:talking|speaking|asking)\s+(?:to|with)\s+(?:you|u|ya))"
    r"|(?:not\s+(?:talking|speaking)\s+to\s+(?:you|u))|(?:\bnot\s+(?:you|u)\b)|(?:(?:nobody|no\s*one)\s+(?:asked|was\s+asking)\s+(?:you|u))"
    r"|(?:(?:didn'?t|did\s+not)\s+ask\s+(?:you|u)\b)|(?:mind\s+your\s+(?:own\s+)?business)|(?:stay\s+out\b)"
    # French
    r"|(?:je\s+(?:ne\s+)?te\s+parle\s+pas)|(?:je\s+(?:ne\s+)?parle\s+pas\s+(?:a|à|avec)\s+toi)|(?:\bpas\s+toi\b)|(?:personne\s+(?:t'?a|ne\s+t'?a)\s+(?:rien\s+)?demand)"
    # Arabizi (Algerian)
    r"|(?:\bm(?:a|c)?(?:ch|sh)i\s+(?:m3ak|m3aki|m3ek|ma3ak|nta|nti|enta|enti|ntiya|ntaya)\b)"
    r"|(?:\b(?:ma|mani|manich|manech|mahich)\s*n?h?(?:e|a)?d(?:a|e)?r(?:ch|sh|ach|ech|t)?\s*(?:m3ak|m3aki|m3ek|ma3ak|m3ah|m3ik)\b)"
    r"|(?:\bmch\s+(?:m3ak|m3aki|nta|nti)\b)|(?:\bma\s*kach\s+m3ak\b)|(?:\b(?:ma|mani|manich)\s*(?:n)?(?:7|h)(?:e|a)?(?:d|k)(?:a|e)?r(?:ch)?\s+m3ak)"
    # Arabic script
    r"|(?:ماشي\s+(?:معاك|معاكي|نتا|نتي|انت|انتي|إنتي))|(?:(?:ما|مان[يا]?|مانيش)\s*(?:ن)?هدر(?:ش|ت)?\s*(?:معاك|معاكي))"
    r"|(?:ما\s*كلمتك(?:ش|ي)?)|(?:ما\s*نهدرلك(?:ش|ي)?)|(?:مش\s+(?:معاك|معاكي|انتي|انت))|(?:ماكانش\s+معاك)"
    r")",
    re.IGNORECASE,
)


def match_not_you(text: str) -> bool:
    """True when the member is telling her they were not speaking to her ("machi m3ak", "I'm not talking to you")."""
    t = (text or "").casefold().replace("’", "'")
    t = re.sub(r"[ًٌٍَُِّْـ]", "", t)
    t = re.sub(r"(.)\1{2,}", r"\1", t)
    return bool(t.strip()) and bool(_NOT_YOU.search(t))
