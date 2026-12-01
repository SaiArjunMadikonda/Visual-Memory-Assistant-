"""Translate supported English questions into explicit searches over saved observations."""
import re
from pathlib import Path

from detector import LABELS


def plural(label):
    if label.endswith(("s", "x", "ch", "sh")):
        return label + "es"
    if label.endswith("y") and label[-2] not in "aeiou":
        return label[:-1] + "ies"
    return label + "s"


TERMS = {term: label for label in LABELS for term in (label, plural(label))}
TERMS.update({"people":"person", "persons":"person", "bikes":"bicycle", "bike":"bicycle",
              "phones":"cell phone", "phone":"cell phone", "mice":"mouse", "knives":"knife",
              "sofa":"couch", "sofas":"couch", "television":"tv", "backpacks":"backpack"})

SEEN = r"(?:seen|detected|visible|spotted|present)"
OBJECT = r"(?P<objects>.+?)"
ORDER = r"(?P<order>first|last)"
PATTERNS = [
    (rf"when (?:was|were) {OBJECT} (?:{ORDER} )?{SEEN}", "all"),
    (rf"when did (?:you|the (?:app|detector)) (?:{ORDER} )?(?:see|detect|spot) {OBJECT}", "all"),
    (rf"when did {OBJECT} (?:{ORDER} )?appear", "all"),
    (rf"(?:was|were) (?:there )?{OBJECT}(?: {SEEN})?", "all"),
    (rf"which (?:recordings|videos) (?:contain|show|include) {OBJECT}", "all"),
    (rf"(?:show|find)(?: me)? (?:the )?{ORDER} (?:frame|detection|sighting) (?:of|with|containing) {OBJECT}", "all"),
    (rf"(?:show|find)(?: me)? (?:all )?(?:frames|times|detections)(?: (?:with|for|containing|when))? {OBJECT}(?: (?:was|were) {SEEN})?", "all"),
    (rf"(?:show|find)(?: me)? (?:the |all )?(?:visual )?moments (?:with|for|containing) {OBJECT}", "moments"),
]


def parse_question(text):
    phrase = " ".join(text.lower().strip().strip("?.!").split())
    across = re.search(r"\s+across (?:all |my |the )?(?:videos|recordings)$", phrase)
    scope = None
    if across:
        phrase, scope = phrase[:across.start()], "all recordings"
    elif " in " in phrase:
        phrase, _, scope = phrase.rpartition(" in ")
    phrase = re.sub(r"\s+(?:together|at the same time)$", "", phrase)
    for pattern, default in PATTERNS:
        match = re.fullmatch(pattern, phrase)
        if not match:
            continue
        fields = match.groupdict()
        objects = re.sub(r"^both ", "", fields["objects"]).removesuffix(" together")
        labels = []
        for term in re.split(r"\s+(?:and|with)\s+|\s*\+\s*", objects):
            term = re.sub(r"^(?:a|an|the|any) ", "", term)
            if term not in TERMS:
                raise ValueError(f'“{term}” is outside this search vocabulary. Use a supported object name.')
            if TERMS[term] not in labels:
                labels.append(TERMS[term])
        if len(labels) > 4:
            raise ValueError("Ask about up to four object categories at once.")
        return labels, fields.get("order") or default, scope
    raise ValueError('Try “When was a cup last detected?” or “Show frames with a cup and a dining table”.')


def recording_scope(db, scope, selected):
    if not scope:
        return selected
    if scope in {"this video", "this recording", "the selected video", "the selected recording"}:
        if not selected:
            raise ValueError("Choose a recording for a question about this video.")
        return selected
    if scope in {"all recordings", "all videos", "the library", "my recordings"}:
        if selected:
            raise ValueError("Choose All recordings to ask about the whole library.")
        return None
    name = scope.strip('"“”')
    matches = []
    for r in db.execute("SELECT id,name FROM videos WHERE status='Ready'"):
        filename = r["name"].lower()
        if name in {filename, Path(filename).stem} or (name in {"the demo","the sample","the sample clip"}
                                                        and filename == "coffee and cat.mp4"):
            matches.append(r["id"])
    if selected and selected in matches:
        return selected
    if len(matches) != 1 or selected:
        raise ValueError("Choose the intended recording from the filter and ask about this recording.")
    return matches[0]
