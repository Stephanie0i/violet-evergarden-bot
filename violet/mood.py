"""Reading the room: a cheap pattern read of what a message seems to want, passed to the model as a HINT.

It is deliberately simple (no AI call, no cost). The prompt tells the model to trust its own judgement if the hint
looks wrong, so a miss here only means she reacts like she did before; it never blocks or changes an answer by itself.
English, Arabic and Arabizi are covered for the common cases.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

_I = re.IGNORECASE


@dataclass(frozen=True)
class Reading:
    kind: str
    hint: str


def _p(pattern: str) -> re.Pattern:
    return re.compile(pattern, _I)


# Order matters: the first rule that matches wins, so the most important ones come first.
_RULES: tuple[tuple[str, re.Pattern, str], ...] = (
    (
        "distress",
        _p(
            r"kill(?:ing)?\s+myself|suicid|end\s+my\s+life|end\s+it\s+all|(?:want|wanna)\s+to\s+die|self[\s-]?harm|hurt(?:ing)?\s+myself|"
            r"cut(?:ting)?\s+myself|no\s+reason\s+to\s+live|(?:can'?t|cannot)\s+go\s+on|don'?t\s+want\s+to\s+(?:live|be\s+here)|"
            r"better\s+off\s+without\s+me|(?:he|she|they|my\s+\w+)\s+(?:hits?|beats?|abuses?)\s+me|"
            r"بدي\s+أموت|بدي\s+اموت|(?:أريد|اريد)\s+(?:أن|ان)\s+(?:أموت|اموت)|انتحار|(?:أقتل|اقتل)\s+نفسي|(?:أؤذي|اؤذي)\s+نفسي|"
            r"لا\s+(?:أريد|اريد)\s+العيش|حياتي\s+ما\s+لها\s+معنى|ما\s+(?:أبغى|ابغى)\s+(?:أعيش|اعيش)"
        ),
        "THIS MAY BE A SERIOUS MOMENT. Drop humour and cleverness. Be gentle, direct and present; say you are glad they told you; "
        "take it seriously. If they might be in danger, encourage them to reach someone they trust or local emergency or crisis "
        "services right now. Do not diagnose, do not promise to fix it, do not pretend to replace people. Keep it short and human.",
    ),
    (
        "banter",
        _p(r"(?:(?:stupid|dumb|useless|idiot)\s+(?:bot|ai|violet)|you\s+(?:suck|are\s+useless))\s*(?:lol|lmao|😂|🤣|هههه+)|يا\s+(?:غبية|غبي|حمار)\s*(?:هههه|😂|🤣)|بوت\s+غبي\s*(?:هههه|😂|🤣)"),
        "This may be playful teasing, not hostility. If the relationship and tone support it, answer with concise dry banter. Do not target vulnerabilities. If unsure, stay neutral rather than escalating.",
    ),
    (
        "rude",
        _p(
            r"shut\s+up|stupid\s+(?:bot|ai)|dumb\s+(?:bot|ai)|trash\s+(?:bot|ai)|useless\s+(?:bot|ai)|you\s+(?:suck|are\s+useless|are\s+stupid|are\s+dumb)|"
            r"\bidiot\b|fuck\s+you|f\s*u\s*c\s*k\s+off|"
            r"اسكتي|اسكت|بوت\s+غبي|أنتِ\s+غبية|انتي\s+غبية|يا\s+غبية|يا\s+حمار"
        ),
        "They are being rude or provoking. Stay calm and unbothered, keep it brief, no lecture and no sulking. If it helps, one light clear "
        "boundary, and still offer help if they actually need something.",
    ),
    (
        "self_deprecation",
        _p(r"\b(?:i'?m|i\s+am)\s+(?:a\s+)?(?:failure|useless|worthless|stupid|an\s+idiot)\b|\b(?:i\s+always\s+)?(?:fail\s+at\s+everything|mess\s+everything\s+up)\b|(?:انا|راني)\s+(?:فاشل|فاشلة|غبي|غبية|ما\s+نسواش)|كل\s+مرة\s+نفشل"),
        "They are speaking harshly about themselves, but this alone does not prove a crisis. Do not agree or give a motivational speech. Ask one brief contextual question if the reason is unclear, then respond to the actual situation. If other signs suggest real danger or hopelessness, treat it as distress.",
    ),
    (
        "vent",
        _p(
            r"i(?:'m|\s+am|\s+feel)\s+(?:so\s+|really\s+|very\s+|just\s+)?(?:sad|stressed|depressed|exhausted|lonely|anxious|upset|burnt\s*out|fed\s*up|hopeless|worthless|overwhelmed|tired(?!\s+of))|"
            r"(?:bad|worst|rough|terrible|awful)\s+day|nothing\s+(?:ever\s+)?works\s+for\s+me|i\s+can'?t\s+take\s+(?:it|this)\s+anymore|"
            r"feel(?:ing)?\s+(?:down|low|awful|terrible|empty|alone)|i\s+(?:just\s+)?need\s+to\s+vent|"
            r"(?:انا\s+)?(?:تعبان|تعبانة|زعلان|زعلانة|حزين|حزينة|مضغوط|مضغوطة|مخنوق|مخنوقة|وحيد|وحيدة|مكتئب|مكتئبة|يائس|يائسة)|"
            r"يوم\s+(?:سيء|سيئ|زفت)|(?:محتاج|محتاجة)\s+(?:أفضفض|افضفض)"
        ),
        "They seem to be having a hard time and may want to be heard more than fixed. Acknowledge the specific thing first in one real "
        "sentence. Offer help only if they seem to want it. Do not interrogate, no pep talk, no list of tips.",
    ),
    (
        "stuck",
        _p(
            r"\b(?:wtf|argh+|ugh+|damn|dammit)\b|why\s+(?:won'?t|doesn'?t|does\s+not|is\s+it\s+not)|still\s+(?:not\s+working|crash\w*|lagg?\w*|broken)|"
            r"keeps?\s+(?:crashing|freezing|lagging|disconnecting|restarting)|tired\s+of\s+(?:this|it|the)|nothing\s+works|"
            r"(?:مو|ما)\s+(?:شغال|يشتغل|تشتغل)|ما\s+عم\s+يشتغل|كل\s+مرة\s+يعلق|يعلق\s+باستمرار|بدون\s+فايدة"
        ),
        "They seem frustrated by a technical problem. Give one short sentence that recognises the frustration, then the most likely fix.",
    ),
    (
        "celebrate",
        _p(
            r"i\s+(?:just\s+)?(?:won|passed|did\s+it|made\s+it)\b|i\s+finally\s+(?:\w+\s+)?(?:got|bought|built|beat|finished|fixed|won|passed)|"
            r"i(?:'ve|\s+have)\s+(?:just\s+|finally\s+)?(?:built|bought|beaten|finished|passed|graduated|won)|just\s+(?:bought|built|finished|beat|won|graduated)|"
            r"(?:got|bought|built|have)\s+(?:a\s+|my\s+|the\s+)?new\s+(?:pc|setup|rig|gpu|phone|job)\b|got\s+(?:the|a)\s+job|got\s+promoted|got\s+accepted|graduated|"
            r"فزت|نجحت|(?:اشتريت|اشتريتُ)\s+\S+|بنيت\s+جهاز|خلصت\s+(?:اللعبة|المرحلة)|تخرجت|حصلت\s+على\s+(?:وظيفة|شغل)"
        ),
        "They seem to be sharing good news. Acknowledge the specific detail in one short, genuine sentence. No exclamation marks, no forced follow-up question.",
    ),
    (
        "decide",
        _p(
            r"which\s+(?:one\s+)?(?:should\s+i|do\s+you\s+(?:think|recommend)|is\s+better)|should\s+i\s+(?:buy|get|pick|choose|play|upgrade|switch)|"
            r"what\s+should\s+i\s+(?:buy|get|play|watch|pick|choose)|(?:أيهما|ايهما|أيهم|ايهم)\s+|(?:شو|وش|ايش)\s+(?:أشتري|اشتري|الأفضل)"
        ),
        "They want help deciding. Pick ONE option, give the reason in a sentence, and say what would change your mind. Do not just list pros and cons.",
    ),
    (
        "curious",
        _p(
            r"are\s+you\s+(?:real|alive|sentient|conscious|happy|lonely)|do\s+you\s+(?:ever\s+)?(?:feel|dream|sleep|eat|get\s+(?:bored|tired|sad|lonely)|have\s+(?:feelings|a\s+favou?rite))|"
            r"what(?:'s|\s+is)\s+your\s+(?:favou?rite|dream)|do\s+you\s+(?:like|love|enjoy)\b|"
            r"هل\s+(?:أنتِ|انتي|أنت)\s+(?:حقيقية|حية)|هل\s+(?:تشعرين|تحلمين|تنامين|تحبين)|ما\s+هو\s+(?:لونك|طعامك|لعبتك)\s+المفضل"
        ),
        "They are curious about what you are or what you like. Be honest that you are an AI, answer playfully and with real curiosity, and "
        "never claim human experiences you do not have. Something like what you enjoy doing is a fine, honest answer.",
    ),
    (
        "bored",
        _p(
            r"\bbored\b|nothing\s+to\s+(?:do|play|watch)|entertain\s+me|talk\s+to\s+me|say\s+something|tell\s+me\s+something|surprise\s+me|"
            r"زهقان|زهقانة|ملل|(?:ما|مافي)\s+(?:شي|شيء)\s+(?:اسويه|أسويه)|سليني|سلّيني|احكي\s+لي\s+شي"
        ),
        "They seem bored and want company or something fun. Offer ONE specific playful idea (a would-you-rather, a game that fits what you "
        "know about them, a tiny quiz, a story starter) instead of asking what they want to do.",
    ),
)


_PROBLEM = re.compile(
    r"problem|issue|error|not\s+(?:working|booting|turning|starting)|won'?t|doesn'?t|does\s+not|can'?t|cannot|crash|broken|bsod|blue\s+screen|\bhelp\b|\bfix\b|\bwhy\b|"
    r"مشكلة|ما\s+يشتغل|لا\s+يعمل",
    re.IGNORECASE,
)


def read(text: str) -> Reading | None:
    """What this message seems to want, or None when nothing stands out (the usual case)."""
    t = (text or "").strip()
    if len(t) < 3:
        return None
    for kind, pattern, hint in _RULES:
        if pattern.search(t):
            if kind == "celebrate" and _PROBLEM.search(t):
                continue  # "I got a new PC but it won't boot" is a problem, not a celebration
            return Reading(kind, hint)
    return None
