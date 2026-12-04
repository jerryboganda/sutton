"""Tokenization that mirrors SQLite FTS5 unicode61, plus spelling and word-form variant rules.

Every generated variant is only a *candidate*: callers validate candidates against the book's own
vocabulary (see lexicon.Lexicon) so a search never expands to words that Sutton does not print.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Callable

from .aliases import UK_TO_US_PAIRS, US_TO_UK_STEMS

TOKEN_RE = re.compile(r"[^\W_]+")
SEP = r"[\W_]+"

STOPWORDS: frozenset[str] = frozenset(
    {"of", "the", "a", "an", "and", "or", "in", "on", "at", "to", "for", "with", "by", "from", "as", "is", "are", "vs", "versus"}
)


_COMBINING = dict.fromkeys(cp for cp in range(0x300, 0x1EA00) if unicodedata.combining(chr(cp)))
_DIACRITIC_RE = re.compile(r"[\u00C0-\u024F\u0300-\u036F\u1E00-\u1EFF]")


def strip_marks(text: str) -> str:
    """Remove diacritics the way FTS5 unicode61 indexes text ('Sj\u00f6gren' is stored as 'sjogren')."""
    if not text:
        return ""
    if text.isascii():
        return text
    return unicodedata.normalize("NFKD", text).translate(_COMBINING)


def fold(text: str) -> str:
    return strip_marks(text).lower()


def tokenize(text: str) -> list[str]:
    """Folded tokens exactly as the FTS5 index sees them."""
    return TOKEN_RE.findall(fold(text))


def cased_tokens(text: str) -> list[str]:
    """Tokens with the user's capitalization kept (needed to tell 'PE' from 'pe')."""
    return TOKEN_RE.findall(strip_marks(text))


class Doc:
    """A block of text prepared once for matching: diacritics folded, a lowercase copy, word positions on demand."""

    __slots__ = ("text", "low", "aligned", "_index", "_offsets", "_words", "_gaps")

    def __init__(self, text: str) -> None:
        text = text or ""
        self.text = strip_marks(text) if _DIACRITIC_RE.search(text) else text
        self.low = self.text.lower()
        self.aligned = len(self.low) == len(self.text)
        self._index: dict[str, list[int]] | None = None
        self._offsets: list[tuple[int, int]] | None = None
        self._words: list[str] | None = None
        self._gaps: list[str] | None = None

    def words(self) -> list[str]:
        """The words in order, as index() numbers them."""
        if self._words is None:
            self._words = TOKEN_RE.findall(self.low)
        return self._words

    def gaps(self) -> list[str]:
        """What stands between the words: gaps()[i] is the text before word i (one more entry than words)."""
        if self._gaps is None:
            self._gaps = TOKEN_RE.split(self.low)
        return self._gaps

    def offsets(self) -> list[tuple[int, int]]:
        """(start, end) in `low` of every word, in the order index() numbers them."""
        if self._offsets is None:
            self._offsets = [m.span() for m in TOKEN_RE.finditer(self.low)]
        return self._offsets

    def index(self) -> dict[str, list[int]]:
        """word -> positions, numbered the way FTS5 numbers tokens."""
        if self._index is None:
            index: dict[str, list[int]] = {}
            for pos, word in enumerate(self.words()):
                index.setdefault(word, []).append(pos)
            self._index = index
        return self._index


def mapped_doc(text: str) -> tuple[Doc, list[int] | None]:
    """A Doc whose `text` and `low` run in step, character for character, and for each of those characters the
    index in the original `text` of the character it came from (None when nothing moved).

    Used to say where a match is in the text as the reader sees it: folding 'Sjögren', a ligature or a
    fraction can change the number of characters."""
    text = text or ""
    doc = Doc(text)
    if doc.aligned and doc.text == text:
        return doc, None
    folded = bool(_DIACRITIC_RE.search(text))
    chars: list[str] = []
    lows: list[str] = []
    origin: list[int] = []
    for i, ch in enumerate(text):
        piece = ch if (not folded or ch.isascii()) else unicodedata.normalize("NFKD", ch).translate(_COMBINING)
        for x in piece:
            low = x.lower()
            if len(low) == 1:
                chars.append(x)
                lows.append(low)
                origin.append(i)
            else:
                # a capital whose small form is two characters: keep step by using the small form in both
                for y in low:
                    chars.append(y)
                    lows.append(y)
                    origin.append(i)
    out = Doc.__new__(Doc)
    out.text = "".join(chars)
    out.low = "".join(lows)
    out.aligned = True
    out._index = None
    out._offsets = None
    out._words = None
    out._gaps = None
    return out, origin


def us_spelling(token: str) -> str:
    out = token
    for pat, us, _uk in UK_TO_US_PAIRS:
        out = re.sub(pat, us, out)
    return out


def singular_key(token: str) -> str:
    """Light, deterministic singular form used only to compare phrases (never shown to the user)."""
    t = token
    if len(t) > 4 and t.endswith("ies"):
        return t[:-3] + "y"
    if len(t) > 4 and t.endswith(("sses", "xes", "ches", "shes")):
        return t[:-2]
    if len(t) > 3 and t.endswith("s") and not t.endswith(("ss", "us", "is")):
        return t[:-1]
    return t


def phrase_key(tokens: list[str] | tuple[str, ...]) -> str:
    """Canonical identity of a term: folded, US spelling, possessive 's' dropped, last word singular."""
    toks = [us_spelling(t) for t in tokens]
    toks = [t for i, t in enumerate(toks) if not (t == "s" and i > 0)]
    if not toks:
        return ""
    toks[-1] = singular_key(toks[-1])
    return " ".join(toks)


# --------------------------------------------------------------------------------------------
# Spelling variants (UK <-> US)
# --------------------------------------------------------------------------------------------

_GENERIC_UK_TO_US: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"our(?=$|s$|ed$|ing$|al$|able$|ite$|less$|ful$)"), "or"),
    (re.compile(r"(?<=[bt])re(?=$|s$)"), "er"),
    (re.compile(r"is(?=e$|ed$|es$|ing$|er$|ers$|ation$|ations$|able$)"), "iz"),
    (re.compile(r"ys(?=e$|ed$|es$|ing$|er$|ers$)"), "yz"),
    (re.compile(r"(?<=\w{4})ll(?=ed$|ing$|er$|ers$)"), "l"),
    (re.compile(r"lph"), "lf"),
    (re.compile(r"ogue(?=$|s$)"), "og"),
    (re.compile(r"mme(?=$|s$)"), "m"),
)

_GENERIC_US_TO_UK: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"or(?=$|s$|ed$|ing$|al$|able$|ite$|less$|ful$)"), "our"),
    (re.compile(r"(?<=[bt])er(?=$|s$)"), "re"),
    (re.compile(r"iz(?=e$|ed$|es$|ing$|er$|ers$|ation$|ations$|able$)"), "is"),
    (re.compile(r"yz(?=e$|ed$|es$|ing$|er$|ers$)"), "ys"),
    (re.compile(r"(?<=\w{4})l(?=ed$|ing$|er$|ers$)"), "ll"),
    (re.compile(r"lf"), "lph"),
    (re.compile(r"og(?=$|s$)"), "ogue"),
)

_EXPLICIT_SPELLING_PAIRS: tuple[tuple[str, str], ...] = (
    ("manoeuvre", "maneuver"),
    ("grey", "gray"),
    ("aluminium", "aluminum"),
    ("sulphur", "sulfur"),
    ("plough", "plow"),
    ("mould", "mold"),
    ("ageing", "aging"),
    ("orthopaedic", "orthopedic"),
    ("distension", "distention"),
    ("disc", "disk"),
    ("discs", "disks"),
    ("leucocyte", "leukocyte"),
    ("leucocytes", "leukocytes"),
    ("leucocytosis", "leukocytosis"),
    ("leucopenia", "leukopenia"),
    ("naevus", "nevus"),
    ("naevi", "nevi"),
    ("mucous", "mucus"),
    ("callous", "callus"),
)
_EXPLICIT_SPELLING: dict[str, set[str]] = {}
for _a, _b in _EXPLICIT_SPELLING_PAIRS:
    _EXPLICIT_SPELLING.setdefault(_a, set()).add(_b)
    _EXPLICIT_SPELLING.setdefault(_b, set()).add(_a)


def spelling_variants(token: str, known: Callable[[str], bool] | None = None) -> list[str]:
    """Other spellings of one folded token. With `known`, only spellings the book really uses survive."""
    t = token
    if len(t) < 4:
        return []
    sure: list[str] = []
    guesses: list[str] = []

    us = us_spelling(t)
    if us != t:
        sure.append(us)
    uk = t
    for pat, repl in US_TO_UK_STEMS:
        uk = re.sub(pat, repl, uk)
    if uk != t:
        (guesses if known else sure).append(uk)
    sure.extend(sorted(_EXPLICIT_SPELLING.get(t, ())))

    if len(t) >= 5:
        for rx, repl in _GENERIC_UK_TO_US + _GENERIC_US_TO_UK:
            cand = rx.sub(repl, t)
            if cand != t:
                guesses.append(cand)
    if len(t) >= 6:
        for digraph in ("ae", "oe"):
            if digraph in t:
                guesses.append(t.replace(digraph, "e"))
                for m in re.finditer(digraph, t):
                    guesses.append(t[: m.start()] + "e" + t[m.end() :])
    if len(t) >= 5:
        for m in re.finditer(r"e", t):
            if m.start() == 0:
                # 'edema' -> 'oedema', 'esophagus' -> 'oesophagus', 'etiology' -> 'aetiology'
                guesses.append("o" + t)
                guesses.append("a" + t)
                continue
            guesses.append(t[: m.start()] + "ae" + t[m.end() :])
            guesses.append(t[: m.start()] + "oe" + t[m.end() :])

    out: list[str] = []
    seen = {t}
    for cand in sure:
        if cand not in seen and (known is None or known(cand)):
            seen.add(cand)
            out.append(cand)
    if known is not None:
        for cand in guesses:
            if cand not in seen and len(cand) >= 4 and known(cand):
                seen.add(cand)
                out.append(cand)
    return out


# --------------------------------------------------------------------------------------------
# Word-form variants (plural/singular, Latin/Greek, adjective and derived forms)
# --------------------------------------------------------------------------------------------

_FAMILIES: tuple[tuple[str, ...], ...] = (
    ("embolism", "embolisms", "embolus", "emboli", "embolic"),
    ("thromboembolism", "thromboembolus", "thromboemboli", "thromboembolic"),
    ("thrombosis", "thromboses", "thrombus", "thrombi", "thrombotic", "thrombosed"),
    ("metastasis", "metastases", "metastatic", "metastasize", "metastasized", "metastasise", "metastasised", "metastasizing"),
    ("stenosis", "stenoses", "stenotic", "stenosed"),
    ("calculus", "calculi"),
    ("viscus", "viscera"),
    ("corpus", "corpora"),
    ("genus", "genera"),
    ("foot", "feet"),
    ("tooth", "teeth"),
    ("child", "children"),
    ("woman", "women"),
    ("inflammation", "inflammations", "inflammatory", "inflamed"),
    ("swelling", "swellings", "swollen"),
    ("bleed", "bleeds", "bleeding", "bled"),
    ("staging", "stage", "stages", "staged"),
    ("grading", "grade", "grades", "graded"),
    ("scarring", "scar", "scars", "scarred"),
    ("testis", "testes", "testicle", "testicles"),
)
_FAMILY_INDEX: dict[str, tuple[str, ...]] = {}
for _fam in _FAMILIES:
    for _member in _fam:
        _FAMILY_INDEX[_member] = _fam

# Stems where "-tion/-sion/-ment" is not a nominalisation of a related verb, or where the related
# word is so generic that adding it would bury the topic ('position' -> 'positive').
_DERIVATION_BLOCKLIST: frozenset[str] = frozenset(
    {
        "position", "positions", "traction", "production", "condition", "conditions", "addition", "tradition",
        "question", "questions", "attention", "direction", "directions", "relation", "relations", "situation",
        "generation", "information", "operation", "operations", "location", "locations", "station", "stations",
        "function", "functions", "junction", "junctions", "fraction", "fractions", "section", "sections",
        "portion", "portions", "mention", "edition", "motion", "notion", "option", "options", "caution",
        "version", "versions", "session", "mission", "tension", "vision", "decision", "division", "divisions",
        "occasion", "conclusion", "conclusions", "discussion", "impression", "expression", "provision",
        "revision", "dimension", "dimensions", "extension", "extensions", "population", "populations",
        "radiation", "medication", "medications", "indication", "indications", "application", "applications",
        "department", "apartment", "compartment", "compartments", "document", "documents", "argument",
        "statement", "statements", "equipment", "environment", "government", "moment", "comment", "comments",
        "element", "elements", "supplement", "complement", "instrument", "instruments", "experiment",
        "meeting", "building", "setting", "settings", "reading", "morning", "evening", "something", "nothing",
        "anything", "everything", "following", "according", "including", "regarding", "during", "being",
        "having", "using", "imaging", "finding", "findings", "meaning", "training", "learning", "understanding",
        "related", "based", "used", "associated", "increased", "decreased", "required", "considered", "called",
        "noted", "termed", "described", "named", "reported", "defined", "limited", "united", "advanced",
    }
)


def _derived_candidates(t: str) -> list[str]:
    """Verb/adjective/noun forms sharing a stem with a nominalisation ('infarction' ~ 'infarct', 'infarcted')."""
    n = len(t)
    if n < 7 or t in _DERIVATION_BLOCKLIST:
        return []
    out: list[str] = []

    def emit(base: str, suffixes: tuple[str, ...]) -> None:
        if len(base) >= 4:
            out.extend(base + s for s in suffixes)

    ify = ("y", "ies", "ied", "ying", "ic", "ication", "ications")
    ize = ("ize", "izes", "ized", "izing", "ization", "izations", "ise", "ises", "ised", "ising", "isation", "isations")
    ate = ("e", "es", "ed", "ing", "ion", "ions", "ation", "ations", "ate", "ates", "ated", "ating", "ative", "ant", "ants", "atory", "ator", "ators")
    tion = ("", "s", "ed", "ing", "ion", "ions", "ive", "or", "ors", "ious")

    for suf in ("ifications", "ification", "ifying", "ified", "ifies"):
        if t.endswith(suf) and n - len(suf) >= 3:
            emit(t[: n - len(suf)] + "if", ify)
            return out
    for suf in ("izations", "ization", "isations", "isation", "izing", "ising", "ized", "ised"):
        if t.endswith(suf) and n - len(suf) >= 4:
            emit(t[: n - len(suf)], ize)
            return out
    for suf in ("ations", "ation", "ating", "ated", "atory", "ative"):
        if t.endswith(suf) and n - len(suf) >= 4 and n >= 8:
            emit(t[: n - len(suf)], ate)
            return out
    for suf in ("tions", "tion"):
        if t.endswith(suf) and n >= 8:
            emit(t[: n - len(suf)] + "t", tion)
            return out
    for suf in ("sions", "sion"):
        if t.endswith(suf):
            stem = t[: n - len(suf)]
            if stem.endswith("s"):
                emit(stem + "s", ("", "es", "ed", "ing", "ive", "ion", "ions"))
            else:
                emit(stem + "s", ("ion", "ions", "ive"))
                emit(stem + "d", ("e", "es", "ed", "ing"))
            return out
    if t.endswith("sive") and n >= 8:
        stem = t[:-4]
        if stem.endswith("s"):
            emit(stem + "s", ("", "es", "ed", "ing", "ion", "ions"))
        else:
            emit(stem + "s", ("ion", "ions"))
            emit(stem + "d", ("e", "es", "ed", "ing"))
        return out
    for suf in ("ments", "ment"):
        if t.endswith(suf) and n >= 9:
            base = t[: n - len(suf)]
            emit(base, ("", "s", "d", "ed", "ing"))
            if base.endswith("e"):
                emit(base[:-1], ("ing", "ed"))
            return out
    if t.endswith("ings") and n >= 9:
        t = t[:-1]
        n -= 1
    if t.endswith("ing") and n >= 8:
        emit(t[:-3], ("ed",))
        return out
    if t.endswith("ed") and n >= 7 and not t.endswith("eed"):
        base = t[:-2]
        emit(base, ("ing", "ings", "ion", "ions", "ation", "ations", "ement", "ements"))
        return out
    return out


def word_form_candidates(token: str, derived: bool = True, adjectives: bool = True) -> tuple[list[str], list[str]]:
    """Return (reliable, speculative) other forms of one folded token.

    Forms that merely extend the token ('fracture' -> 'fractures') are omitted because the search
    already matches those through its prefix rule. `adjectives`/`derived` switch off the adjective
    pairs ('sclerosis' -> 'sclerotic') and derived forms, which are unsafe inside a fixed phrase.
    """
    t = token
    n = len(t)
    if n < 4:
        return [], []
    sure: list[str] = []
    spec: list[str] = []
    adj: list[str] = []

    fam = _FAMILY_INDEX.get(t) or _FAMILY_INDEX.get(us_spelling(t))
    if fam:
        sure.extend(m for m in fam if m != t)

    # English and Latin/Greek plural <-> singular
    if t.endswith("ies") and n > 4:
        sure.append(t[:-3] + "y")
    elif t.endswith(("sses", "xes", "ches", "shes", "zes")):
        sure.append(t[:-2])
    elif t.endswith("s") and not t.endswith(("ss", "us", "is")) and n > 4:
        sure.append(t[:-1])
    elif t.endswith("y") and t[-2] not in "aeiou":
        sure.append(t[:-1] + "ies")
    if t.endswith("sis"):
        sure.append(t[:-3] + "ses")
    if t.endswith("ses") and n > 5:
        spec.append(t[:-3] + "sis")
    if t.endswith("is") and n > 4:
        spec.append(t[:-2] + "es")
        spec.append(t[:-2] + "ides")
    if t.endswith("ides") and n > 6:
        spec.append(t[:-4] + "is")
    if t.endswith("es") and n > 5 and not t.endswith(("sses", "xes", "ches", "shes")):
        spec.append(t[:-2] + "is")
    if t.endswith("us") and n > 4:
        spec.append(t[:-2] + "i")
    if t.endswith("i") and n > 3:
        spec.append(t[:-1] + "us")
    if t.endswith("um") and n > 4:
        spec.append(t[:-2] + "a")
    if t.endswith("a") and n > 4:
        spec.append(t[:-1] + "um")
        spec.append(t[:-1] + "on")
    if t.endswith("ae") and n > 4:
        sure.append(t[:-1])
    if t.endswith("mata") and n > 6:
        sure.append(t[:-2])
    if t.endswith(("ix", "ex")) and n > 4:
        spec.append(t[:-2] + "ices")
    if t.endswith("yx"):
        spec.append(t[:-1] + "ces")
    if t.endswith("yces"):
        spec.append(t[:-3] + "x")
    elif t.endswith("ices") and n > 6:
        spec.append(t[:-4] + "ix")
        spec.append(t[:-4] + "ex")
    if t.endswith("nx"):
        spec.append(t[:-1] + "ges")
    if t.endswith("nges") and n > 6:
        spec.append(t[:-3] + "x")
    if t.endswith("on") and n > 5:
        spec.append(t[:-2] + "a")
    if t.endswith("men") and n > 4:
        spec.append(t[:-2] + "ina")
    if t.endswith("mina") and n > 5:
        spec.append(t[:-3] + "en")
    if t.endswith("ax") and n > 5:
        spec.append(t[:-1] + "ces")
    if t.endswith("aces") and n > 6:
        spec.append(t[:-3] + "x")

    # the examination and the picture it makes: angiography / angiogram, radiography / radiograph
    if t.endswith("graphy") and n > 8:
        spec.extend(t[:-6] + ending for ending in ("gram", "grams", "graph", "graphs"))
    elif t.endswith(("grams", "graphs")) and n > 8:
        spec.append(t[: t.rindex("gra")] + "graphy")
    elif t.endswith("gram") and n > 7:
        spec.append(t[:-4] + "graphy")

    # noun <-> adjective pairs of pathology terms
    if t.endswith("sis"):
        adj.append(t[:-3] + "tic")
    if t.endswith("ses") and n > 5:
        adj.append(t[:-3] + "tic")
    if t.endswith("tic") and n > 6:
        adj.append(t[:-3] + "sis")
        adj.append(t[:-3] + "ses")
    if t.endswith("itis"):
        adj.append(t[:-2] + "ic")
    if t.endswith("itic") and n > 6:
        adj.append(t[:-2] + "is")
    if t.endswith("ia") and n > 5:
        adj.append(t[:-1] + "c")
    if t.endswith("ic") and n > 5:
        adj.append(t[:-1] + "a")
    if t.endswith("plasia"):
        adj.append(t[:-2] + "tic")
    if t.endswith("plastic") and n > 8:
        adj.append(t[:-3] + "ia")
    if t.endswith(("atresia", "ectasia")):
        adj.append(t[:-3] + "tic")
    if t.endswith("age") and n > 6:
        adj.append(t[:-1] + "ic")
    if t.endswith("agic") and n > 7:
        adj.append(t[:-2] + "e")
    if t.endswith("phy") and n > 6:
        adj.append(t[:-1] + "ic")
        adj.append(t[:-1] + "ied")
    if t.endswith("phic") and n > 7:
        adj.append(t[:-2] + "y")

    if adjectives:
        spec.extend(adj)
    if derived:
        spec.extend(_derived_candidates(t))

    def clean(items: list[str], taken: set[str]) -> list[str]:
        out: list[str] = []
        for c in items:
            if len(c) < 3 or c in taken or c.startswith(t):
                continue
            taken.add(c)
            out.append(c)
        return out

    taken: set[str] = {t}
    return clean(sure, taken), clean(spec, taken)


def word_forms(
    token: str, known: Callable[[str], bool] | None = None, derived: bool = True, adjectives: bool = True
) -> list[str]:
    """Other forms of a token; with `known` (exact word test), only forms the book really prints."""
    sure, spec = word_form_candidates(token, derived, adjectives)
    if known is None:
        return sure
    return [c for c in sure + spec if known(c)]


_SPLIT_BLOCKED_PARTS: frozenset[str] = STOPWORDS | frozenset(
    {
        "be", "do", "go", "so", "no", "up", "we", "he", "me", "my", "if", "it", "us", "am",
        "not", "out", "over", "under", "how", "ever", "all", "any", "but", "can", "had", "has", "her", "him", "his",
        "its", "may", "new", "now", "off", "old", "one", "our", "own", "she", "too", "two", "use", "was", "who",
        "why", "yet", "you", "there", "where", "here", "then", "when", "some", "more", "most", "such", "than",
        "that", "this", "them", "they", "what", "will", "were", "been", "have", "also", "into", "onto", "upon",
        "well", "able", "self", "man", "men", "age", "ages", "ion", "ions", "less", "like", "ward", "wise",
    }
)


def split_candidates(token: str, is_word: Callable[[str], bool]) -> list[tuple[str, str]]:
    """Ways a joined compound could be printed as two words ('gallbladder' -> gall + bladder)."""
    n = len(token)
    if n < 7:
        return []
    out: list[tuple[str, str]] = []
    for i in range(2, n - 3):
        a, b = token[:i], token[i:]
        if len(b) < 4 or a in _SPLIT_BLOCKED_PARTS or b in _SPLIT_BLOCKED_PARTS:
            continue
        if is_word(a) and is_word(b):
            out.append((a, b))
    return out
