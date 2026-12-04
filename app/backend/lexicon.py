"""Lexicon derived from the Knowledge Base itself, built once per KB file and cached in-process.

It answers three questions the search planner cannot answer from a hand-written list:
  * which words does Sutton actually print (vocabulary, used to validate every spelling/word-form guess);
  * which acronyms does Sutton define, with which meanings, in which chapters;
  * which compounds are printed both joined and split ('gallbladder' / 'gall bladder' / 'non-contrast').
"""

from __future__ import annotations

import bisect
import json
import os
import re
import sqlite3
import threading
from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass, field
from typing import Any, Callable

from .textnorm import STOPWORDS, Doc, fold, phrase_key, tokenize

_FTS_TABLES = ("chunks_fts", "cards_fts", "tables_fts", "boxes_fts", "figures_fts", "flowcharts_fts")
_PAREN_RE = re.compile(r"\(([A-Za-z][A-Za-z0-9\-/]{1,11})\)")
_REVERSE_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Za-z0-9\-]{1,9})\s\(([a-z][^()\[\]|;:]{4,70})\)")
_ROMAN_RE = re.compile(r"^[IVX]+$")
_ACRONYM_TOKEN_RE = re.compile(r"(?<![A-Za-z0-9])([A-Z][A-Z0-9]{1,9}|[A-Z][a-z]?[A-Z][A-Za-z0-9]{0,5})s?(?![A-Za-z0-9])")
_ASCII_TOKEN_RE = re.compile(r"[a-z0-9]+")
# printed with small and capital letters mixed, starting small: 'eGFR', 'pH', 'mAs', 'kVp', 'fMRI'
_LOWER_START_MIXED_RE = re.compile(r"(?<![A-Za-z0-9])([a-z]{1,3}[A-Z][A-Za-z0-9]{0,7})(?![A-Za-z0-9])")
_BAD_LONG_FORM_RE = re.compile(r"[()\[\]{}|;:=<>\u2610]|\.\s")
_PARTS_RE = re.compile(r"[\s\-/\u2013\u2014]+")
_CLAUSE_END_RE = re.compile(r"[,;:.()\[\]]$")
_EDGE_CHARS = " ,;:.-\u2013\u2014\"'\u201c\u201d\u2018\u2019"


@dataclass(frozen=True)
class AcronymSense:
    key: str
    display: str
    tokens: tuple[str, ...]
    count: int
    chapters: frozenset[str]
    shorts: frozenset[str] = frozenset()


@dataclass
class Lexicon:
    vocab: dict[str, int] = field(default_factory=dict)
    text_docs: dict[str, int] = field(default_factory=dict)
    sorted_vocab: list[str] = field(default_factory=list)
    acronyms: dict[str, tuple[AcronymSense, ...]] = field(default_factory=dict)
    acronym_display: dict[str, str] = field(default_factory=dict)
    long_forms: dict[str, tuple[str, ...]] = field(default_factory=dict)
    # Defined once and not spelled by the starts of its words ('Lymphangioleiomyomatosis (LAM)', and misreadings
    # such as 'inversion time (TI)' read as 'time'): good for the chapter that defines it, not for the whole book.
    weak_acronyms: dict[str, tuple[AcronymSense, ...]] = field(default_factory=dict)
    weak_long_forms: dict[str, tuple[str, ...]] = field(default_factory=dict)
    upper_docs: dict[str, int] = field(default_factory=dict)
    # every mixed-case printing of an acronym-like token in the text ('eGFR', 'pH', 'PsA', 'mAs')
    mixed_printings: frozenset[str] = frozenset()
    entities: tuple[dict[str, Any], ...] = ()
    entity_words: dict[str, tuple[int, ...]] = field(default_factory=dict)
    entity_vocab: list[str] = field(default_factory=list)
    _compounds: dict[str, tuple[str, ...]] = field(default_factory=dict, repr=False)

    def has(self, term: str) -> bool:
        return term in self.vocab

    def has_prefix(self, term: str) -> bool:
        """True when `term` is a word of the book or the beginning of one."""
        if term in self.vocab:
            return True
        i = bisect.bisect_left(self.sorted_vocab, term)
        return i < len(self.sorted_vocab) and self.sorted_vocab[i].startswith(term)

    def compounds_of(self, head: str, excluded: frozenset[str] = frozenset()) -> tuple[str, ...]:
        """Words of the book that end in `head` ('sarcoma' -> osteosarcoma, chondrosarcoma, ...), most used first."""
        hit = self._compounds.get(head)
        if hit is None:
            found = [
                w
                for w in self.vocab
                if len(w) > len(head) + 2
                and (w.endswith(head) or w.endswith(head + "s"))
                and not (w.endswith("s") and not head.endswith("s") and w[:-1] in self.vocab)
            ]
            hit = self._compounds[head] = tuple(sorted(found, key=lambda w: (-self.vocab[w], w))[:40])
        return tuple(w for w in hit if w not in excluded)

    def printed_as_acronym(self, token: str) -> float:
        """Share of the prose/table/caption blocks containing `token` in which it is printed in capitals."""
        total = self.text_docs.get(token, 0)
        if total <= 0:
            return 0.0
        return min(1.0, self.upper_docs.get(token, 0) / total)


def kb_identity(kb: sqlite3.Connection) -> tuple[str, int, int] | None:
    """(path, mtime, size) of the main database file; None for in-memory databases."""
    try:
        for row in kb.execute("PRAGMA database_list").fetchall():
            if row[1] == "main" and row[2]:
                st = os.stat(row[2])
                return (str(row[2]), st.st_mtime_ns, st.st_size)
    except (sqlite3.Error, OSError):
        return None
    return None


def _has_table(kb: sqlite3.Connection, name: str) -> bool:
    return kb.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (name,)).fetchone() is not None


def _load_blocks(kb: sqlite3.Connection) -> list[tuple[str, str]]:
    """(chapter_id, text) for every prose chunk, table, box and figure caption."""
    blocks: list[tuple[str, str]] = []
    if _has_table(kb, "chunks"):
        for cid, hp, txt in kb.execute("SELECT chapter_id, heading_path_json, plain_text FROM chunks").fetchall():
            try:
                heading = " / ".join(str(h) for h in json.loads(hp))
            except (ValueError, TypeError):
                heading = ""
            blocks.append((cid, f"{heading}. {txt or ''}"))
    for table, col in (("tables_data", "plain_text"), ("boxes_data", "plain_text"), ("figures", "caption")):
        if _has_table(kb, table):
            for cid, txt in kb.execute(f"SELECT chapter_id, {col} FROM {table}").fetchall():
                if txt:
                    blocks.append((cid, txt))
    return blocks


_TEXT_FTS_TABLES = frozenset({"chunks_fts", "tables_fts", "boxes_fts", "figures_fts"})


def _load_vocab(kb: sqlite3.Connection) -> tuple[dict[str, int], dict[str, int]]:
    """(vocabulary over every indexed layer, document counts over the source-text layers only)."""
    vocab: dict[str, int] = {}
    text_docs: dict[str, int] = {}
    for idx, table in enumerate(_FTS_TABLES):
        if not _has_table(kb, table):
            continue
        alias = f"lexicon_vocab_{idx}"
        try:
            kb.execute(f"CREATE VIRTUAL TABLE temp.{alias} USING fts5vocab('main', '{table}', 'row')")
            for term, doc in kb.execute(f"SELECT term, doc FROM temp.{alias}").fetchall():
                vocab[term] = vocab.get(term, 0) + int(doc)
                if table in _TEXT_FTS_TABLES:
                    text_docs[term] = text_docs.get(term, 0) + int(doc)
        except sqlite3.Error:
            continue
        finally:
            try:
                kb.execute(f"DROP TABLE IF EXISTS temp.{alias}")
            except sqlite3.Error:
                pass
    return vocab, text_docs


def _best_long_form(short: str, before: str) -> str | None:
    """Schwartz & Hearst (2003): match the acronym's characters right-to-left in the words before '('."""
    letters = [c for c in short if c.isalnum()]
    if len(letters) < 2:
        return None
    words = before.split()
    max_words = min(len(letters) + 5, len(letters) * 2)
    cand = " ".join(words[-max_words:])
    s_idx = len(letters) - 1
    l_idx = len(cand) - 1
    while s_idx >= 0:
        ch = letters[s_idx].lower()
        while l_idx >= 0 and (cand[l_idx].lower() != ch or (s_idx == 0 and l_idx > 0 and cand[l_idx - 1].isalnum())):
            l_idx -= 1
        if l_idx < 0:
            return None
        l_idx -= 1
        s_idx -= 1
    start = cand.rfind(" ", 0, l_idx + 2) + 1
    return cand[start:].strip(_EDGE_CHARS)


def _is_initialism(short: str, long_form: str) -> bool:
    """Each letter of the acronym starts a successive content word (or hyphen part) of the long form."""
    letters = [c.lower() for c in short if c.isalpha()]
    parts = [p for p in _PARTS_RE.split(long_form.lower()) if p and p not in STOPWORDS]
    if not letters or not parts or parts[0][0] != letters[0]:
        return False
    i = 0
    for part in parts:
        if i < len(letters) and part[0] == letters[i]:
            i += 1
    return i == len(letters) and len(parts) <= len(letters) + 1


def _singular_acronym(short: str) -> str:
    """'DVTs' -> 'DVT': a lowercase 's' after a capital is the plural, not a letter of the acronym."""
    return short[:-1] if len(short) > 2 and short.endswith("s") and short[-2].isupper() else short


def _initialism_before(short: str, before: str) -> str | None:
    """The shortest run of words right before '(' whose content words start with the letters of the acronym.

    Tried first, because the shortest run that merely contains the letters (Schwartz & Hearst) reads
    'primary progressive aphasia (PPA)' as 'progressive aphasia'.
    """
    letters = sum(1 for c in short if c.isalpha())
    if letters < 2:
        return None
    words = before.split()
    for n in range(1, min(len(words), letters * 2 + 2) + 1):
        if n > 1 and _CLAUSE_END_RE.search(words[-n]):
            break  # never reach back across a comma or the end of a sentence
        cand = " ".join(words[-n:])
        parts = [p for p in _PARTS_RE.split(cand.lower()) if p and p not in STOPWORDS]
        if len(parts) > letters:
            break
        if len(parts) == letters and _is_initialism(short, cand):
            return cand.strip(_EDGE_CHARS)
    return None


def _explains(short: str, long_form: str, known: Callable[[str], bool] | None = None) -> bool:
    """Do the words of the long form account for every letter of the acronym, in order?

    Every word starts on a letter of the acronym (small words such as 'of' may be skipped) and the other letters
    fall inside words: 'RetroPharyngeal Space' for RPS. With `known` (is this a word of the book?) the test is
    strict: a letter inside a word must begin a word of its own ('pharyngeal'), or be the lowercase second
    letter of one ('PsA' for psoriatic arthritis); a word may also be a shorter acronym ('functional MRI').
    """
    letters = [c for c in short if c.isalnum()]
    parts = [w for w in (re.sub(r"[^a-z0-9]", "", p) for p in _PARTS_RE.split(fold(long_form))) if w]
    if len(letters) < 2 or not parts:
        return False
    low = [c.lower() for c in letters]
    spelled = "".join(low)
    seen: dict[tuple[int, int, int], bool] = {}

    def from_word(pi: int, li: int) -> bool:
        """parts[pi:] account for letters[li:]"""
        if pi == len(parts):
            return li == len(low)
        key = (pi, li, -1)
        if key not in seen:
            word = parts[pi]
            ok = word in STOPWORDS and from_word(pi + 1, li)
            if not ok and li < len(low) and word[0] == low[li]:
                ok = (len(word) > 1 and spelled.startswith(word, li) and from_word(pi + 1, li + len(word))) or inside(pi, 0, li + 1)
            seen[key] = ok
        return seen[key]

    def inside(pi: int, pos: int, li: int) -> bool:
        """letters[:li] are placed, the last one at parts[pi][pos]"""
        key = (pi, li, pos)
        if key in seen:
            return seen[key]
        word = parts[pi]
        ok = from_word(pi + 1, li)
        if not ok and li < len(low):
            q = word.find(low[li], pos + 1)
            while q > 0 and not ok:
                if known is None:
                    fits = True
                else:
                    fits = (len(word) - q >= 4 and known(word[q:])) or (q == pos + 1 and letters[li].islower())
                ok = fits and inside(pi, q, li + 1)
                q = word.find(low[li], q + 1)
        seen[key] = ok
        return ok

    return from_word(0, 0)


@dataclass(frozen=True)
class _Mined:
    acronyms: dict[str, tuple[AcronymSense, ...]]
    display: dict[str, str]
    long_forms: dict[str, tuple[str, ...]]
    weak_acronyms: dict[str, tuple[AcronymSense, ...]]
    weak_long_forms: dict[str, tuple[str, ...]]


def _mine_acronyms(blocks: list[tuple[str, str]], known: Callable[[str], bool] | None = None) -> _Mined:
    """Acronyms the book defines ('long form (ACR)'), with the chapters that define each meaning.

    A meaning is accepted for the whole book when it is defined twice, or once in a way that leaves no doubt (the
    letters are the starts of its words, or of the words inside its compounds when `known` can check them). Other
    single definitions whose letters are at least all there are kept apart as "weak" meanings.
    """
    counts: dict[tuple[str, str], int] = defaultdict(int)
    chapters: dict[tuple[str, str], set[str]] = defaultdict(set)
    surfaces: dict[tuple[str, str], Counter[str]] = defaultdict(Counter)
    shorts: dict[tuple[str, str], set[str]] = defaultdict(set)
    strict: set[tuple[str, str]] = set()
    printed: dict[str, Counter[str]] = defaultdict(Counter)

    def record(short: str, long_form: str, chapter_id: str, is_strict: bool) -> None:
        short = _singular_acronym(short)
        if sum(1 for c in short if c.isupper()) < 2 or _ROMAN_RE.match(short):
            return
        long_form = re.sub(r"\s+", " ", re.sub(r"^\W+", "", long_form)).strip()
        if not long_form or _BAD_LONG_FORM_RE.search(long_form):
            return
        lf_tokens = tokenize(long_form)
        a_tokens = tokenize(short)
        if not lf_tokens or not a_tokens or len(lf_tokens) > 8 or lf_tokens[0] in STOPWORDS:
            return
        if len("".join(lf_tokens)) <= len("".join(a_tokens)) + 1:
            return
        pair = (" ".join(a_tokens), phrase_key(lf_tokens))
        if not pair[1] or pair[1] == pair[0]:
            return
        counts[pair] += 1
        chapters[pair].add(chapter_id)
        surfaces[pair][fold(long_form)] += 1
        shorts[pair].add(short)
        printed[pair[0]][short] += 1
        if is_strict:
            strict.add(pair)

    for chapter_id, text in blocks:
        if "(" not in text:
            continue
        found: dict[str, list[str | None]] = defaultdict(list)
        for m in _PAREN_RE.finditer(text):
            short = _singular_acronym(m.group(1))
            if sum(1 for c in short if c.isupper()) < 2:
                continue
            before = text[max(0, m.start() - 200) : m.start()]
            found[short].append(_initialism_before(short, before) or _best_long_form(short, before))
        for short, long_forms in found.items():
            # 'Humeri (AP) Forearms (AP) Feet (AP)': bracketed again and again after different words it is a
            # label on each item (the view), and the words before it are not what it stands for
            if len(long_forms) >= 3 and len({fold(lf) if lf else None for lf in long_forms}) > 1:
                continue
            for long_form in long_forms:
                if long_form:
                    record(short, long_form, chapter_id, _is_initialism(short, long_form))
        for m in _REVERSE_RE.finditer(text):
            short, long_form = m.group(1), m.group(2).strip()
            if _is_initialism(short, long_form):
                record(short, long_form, chapter_id, True)

    by_acronym: dict[str, list[AcronymSense]] = defaultdict(list)
    weak_by_acronym: dict[str, list[AcronymSense]] = defaultdict(list)
    for pair, n in counts.items():
        display = surfaces[pair].most_common(1)[0][0]
        printed_as = sorted(shorts[pair])[0]
        sense = AcronymSense(
            key=pair[1], display=display, tokens=tuple(tokenize(display)), count=n,
            chapters=frozenset(chapters[pair]), shorts=frozenset(shorts[pair]),
        )
        if " " in pair[0]:
            # 'CT/MRI' printed once is a list of two modalities, not a term of its own like 'PET/CT'
            accepted = n >= 3
        else:
            accepted = n >= 2 or pair in strict or (known is not None and _explains(printed_as, display, known))
        if accepted:
            by_acronym[pair[0]].append(sense)
        elif _explains(printed_as, display):
            weak_by_acronym[pair[0]].append(sense)

    def ordered(found: dict[str, list[AcronymSense]]) -> dict[str, tuple[AcronymSense, ...]]:
        return {k: tuple(sorted(v, key=lambda s: (-s.count, s.key))) for k, v in found.items()}

    def by_long_form(found: dict[str, tuple[AcronymSense, ...]]) -> dict[str, tuple[str, ...]]:
        index: dict[str, list[str]] = defaultdict(list)
        for key, senses in found.items():
            for sense in senses:
                index[sense.key].append(key)
        return {k: tuple(v) for k, v in index.items()}

    acronyms = ordered(by_acronym)
    weak = ordered(weak_by_acronym)
    return _Mined(
        acronyms=acronyms,
        display={k: printed[k].most_common(1)[0][0] for k in acronyms},
        long_forms=by_long_form(acronyms),
        weak_acronyms=weak,
        weak_long_forms=by_long_form(weak),
    )


def _mine_case(blocks: list[tuple[str, str]], need_vocab: bool) -> tuple[dict[str, int], dict[str, int], frozenset[str]]:
    """Per token: in how many text blocks it is printed like an acronym (plus a vocabulary if FTS has none),
    and every mixed-case printing met on the way."""
    upper: Counter[str] = Counter()
    fallback_vocab: Counter[str] = Counter()
    mixed: set[str] = set()
    for _chapter_id, text in blocks:
        cased = {m.group(1) for m in _ACRONYM_TOKEN_RE.finditer(text)}
        upper.update({c.lower() for c in cased})
        mixed.update(c for c in cased if not c.isupper())
        mixed.update(_LOWER_START_MIXED_RE.findall(text))
        if need_vocab:
            fallback_vocab.update(set(_ASCII_TOKEN_RE.findall(text.lower())))
    return dict(upper), dict(fallback_vocab), frozenset(mixed)


def build_lexicon(kb: sqlite3.Connection) -> Lexicon:
    blocks = _load_blocks(kb)
    vocab, text_docs = _load_vocab(kb)
    upper, fallback_vocab, mixed = _mine_case(blocks, need_vocab=not vocab)
    if not vocab:
        vocab = fallback_vocab
        text_docs = fallback_vocab
    mined = _mine_acronyms(blocks, known=lambda word: vocab.get(word, 0) >= 2)

    entities: list[dict[str, Any]] = []
    if _has_table(kb, "correlator_entities"):
        cur = kb.execute(
            "SELECT entity_id, canonical_key, category, display_name, card_count, chapter_count, "
            "spans_both_volumes, vol1_count, vol2_count FROM correlator_entities"
        )
        cols = [d[0] for d in cur.description]
        for row in cur.fetchall():
            ent = dict(zip(cols, row))
            ent["spans_both_volumes"] = bool(ent["spans_both_volumes"])
            ent["_doc"] = Doc(f"{ent['display_name']} \n {ent['canonical_key']}")
            entities.append(ent)
    entity_words: dict[str, list[int]] = defaultdict(list)
    for pos, ent in enumerate(entities):
        for word in ent["_doc"].index():
            entity_words[word].append(pos)

    return Lexicon(
        vocab=vocab,
        text_docs=text_docs,
        sorted_vocab=sorted(vocab),
        acronyms=mined.acronyms,
        acronym_display=mined.display,
        long_forms=mined.long_forms,
        weak_acronyms=mined.weak_acronyms,
        weak_long_forms=mined.weak_long_forms,
        upper_docs=upper,
        mixed_printings=mixed,
        entities=tuple(entities),
        entity_words={word: tuple(positions) for word, positions in entity_words.items()},
        entity_vocab=sorted(entity_words),
    )


_CACHE: "OrderedDict[tuple[str, int, int], Lexicon]" = OrderedDict()
_CACHE_LOCK = threading.Lock()
_CACHE_MAX = 3
_GATES: dict[tuple[Any, ...], threading.Lock] = {}
_GATES_LOCK = threading.Lock()


def build_once(key: tuple[Any, ...], lookup: Callable[[], Any], build: Callable[[], Any]) -> Any:
    """Return `lookup()`, or `build()` it exactly once: requests that arrive while a per-KB structure is being
    built wait for that build instead of each starting their own. `build` stores its result where `lookup`
    finds it."""
    hit = lookup()
    if hit is not None:
        return hit
    with _GATES_LOCK:
        gate = _GATES.setdefault(key, threading.Lock())
    with gate:
        hit = lookup()
        if hit is not None:
            return hit
        try:
            return build()
        finally:
            with _GATES_LOCK:
                _GATES.pop(key, None)


def prefetch_file(path: str) -> None:
    """Read a database file once from start to end, so that it sits in the operating system's cache.

    After a start or a KB replacement the first searches otherwise fetch thousands of scattered pages one at a
    time; on the server's disk that took 9 s for the lexicon and up to 11 s for one search, against 2 s and
    0.2 s once the file had been read through."""
    try:
        with open(path, "rb", buffering=0) as fh:
            while fh.read(4 << 20):
                pass
    except OSError:
        pass


def get_lexicon(kb: sqlite3.Connection) -> Lexicon:
    """Lexicon for this KB file; rebuilt automatically whenever the file is replaced by a new build."""
    ident = kb_identity(kb)
    if ident is None:
        return build_lexicon(kb)

    def lookup() -> Lexicon | None:
        with _CACHE_LOCK:
            hit = _CACHE.get(ident)
            if hit is not None:
                _CACHE.move_to_end(ident)
            return hit

    def build() -> Lexicon:
        # nothing is searched in a new KB file before its lexicon exists, so this is where the file is read in
        prefetch_file(ident[0])
        built = build_lexicon(kb)
        with _CACHE_LOCK:
            _CACHE[ident] = built
            _CACHE.move_to_end(ident)
            while len(_CACHE) > _CACHE_MAX:
                _CACHE.popitem(last=False)
        return built

    return build_once(("lexicon", ident), lookup, build)
