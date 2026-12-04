"""Search planning: turn what a learner typed into an FTS5 expression that finds every way Sutton prints
that topic (aliases, book-defined acronyms, UK/US spelling, plural and derived word forms, joined/split
compounds), together with the precision checks that acronyms need.

A plan is a list of slots that must all match (AND); each slot is a set of alternatives (OR).
"""

from __future__ import annotations

import bisect
import re
from typing import Callable, Iterable, Iterator, Sequence, Union

from .aliases import (
    DISTINCT_TERM_STEMS,
    ORGAN_ADJECTIVE_SECONDARY,
    ORGAN_FAMILIES,
    QUERY_FILLER_WORDS,
    QUERY_SHORTHAND,
    SHORT_AMBIGUOUS_ACRONYMS,
    SUBTYPE_HEADS,
    SYMBOLS_NOT_ACRONYMS,
    SYNONYM_GROUPS,
)
from .lexicon import AcronymSense, Lexicon
from .textnorm import (
    STOPWORDS,
    Doc,
    cased_tokens,
    mapped_doc,
    phrase_key,
    singular_key,
    spelling_variants,
    split_candidates,
    tokenize,
    us_spelling,
    word_form_candidates,
    word_forms,
)

_TOK = r"[^\W_]"
_KIND_ORDER = {"typed": 0, "alias": 1, "acronym": 2, "spelling": 3, "compound": 4, "form": 5}
# Between the words of a term: anything that is not a letter or digit, but never a line break. Lines are the
# separate pieces of a text (paragraphs, bullets, table cells, tags), and a term does not run from one into the next.
_GAP = r"(?:(?![\n\r])[\W_])+"
_MAX_ALTERNATES = 80
_MAX_NGRAM = 6

# How loosely the words of a multi-word term may be printed and still count.
TERM = 0  # the term itself: adjacent words, or separated by a word or two ("aortic valve stenosis")
NEARBY = 1  # the same words within about a clause of each other ("adenoid cystic and squamous cell carcinomas")
APART = 2  # all the words somewhere in the same block; reported separately, never mixed into the results
DOUBT = 3  # as NEARBY, but an acronym also counts in a chapter that seems to use it for something else
_NEARBY_EXTRA = 8
_SPECIFIC_WORD_CHAPTERS = 15  # a single word printed in more chapters than this does not identify a topic
_ONCE_DEFINED_CHAPTERS = 6  # a term printed in more chapters than this is not added on a one-off, unchecked definition
# Another acronym of the typed acronym's term ('CCF' for a typed 'CHF') is read per chapter like any alias acronym:
# the orbit chapter's CCF is a carotid cavernous fistula.
_SENSE_CHECK_ALIASES_OF_TYPED_ACRONYM = True
_MAX_VARIANTS = 10


def _acronym_cased(text: str) -> bool:
    """True when `text` is printed like an acronym ('PE', 'CoA', 'eGFR'), not like a word ('As', 'lip')."""
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return True
    return all(c.isupper() for c in letters) or any(c.isupper() for c in letters[1:])


# A term does not run across the end of a sentence, a semicolon, a colon, a line, a table cell or a bullet mark.
_CLAUSE_BREAK_RX = re.compile(r"[.!?;:]\s|[\n\r|\u2022\u2023\u25a0\u25aa\u25cb\u25cf\u25e6\u25fe\u26ac]")
_LINK_WORDS = STOPWORDS | {"s"}
# The term itself may be printed with a word or two in between ('aortic valve stenosis') or turned round
# ('stenosis of the aortic valve', 'Fallot's tetralogy'). Turned round, only link words may sit in between, and
# either way the words must share a clause: 'the excretory phase demonstrates contrast leak' is not phase
# contrast, and 'pelvic inflammatory disease. Small bowel' is not inflammatory bowel disease.
_STRICT_TERM_WINDOWS = True


def _word_windows(
    doc: Doc, tokens: Sequence[str], prefix: bool, window: int, strict: bool = False, first_only: bool = False, any_order: bool = False
) -> list[tuple[int, int]]:
    """FTS5 NEAR(): every word present with at most `window` other words between the first and the last.
    Returns (start, end) in `doc.low` of each such stretch, left to right, no word used twice. `strict` adds
    the rules for a stretch that counts as the term itself (see _STRICT_TERM_WINDOWS).

    Where the words are printed one after the other as typed, that is the stretch: its words are not used for
    a looser reading as well ('organizing pneumonia and acute interstitial pneumonia' prints acute interstitial
    pneumonia once, not also 'pneumonia and acute interstitial' turned round)."""
    strict = strict and _STRICT_TERM_WINDOWS
    index = doc.index()
    last = len(tokens) - 1
    events: list[tuple[int, int]] = []
    for k, tok in enumerate(tokens):
        if prefix and k == last:
            positions = [p for word, ps in index.items() if word.startswith(tok) for p in ps]
        else:
            positions = index.get(tok, [])
        if not positions:
            return []
        events.extend((p, k) for p in positions)
    exact: list[tuple[int, int]] = []
    if 0 < last <= window + 1:
        words = doc.words()
        gaps = doc.gaps() if strict else None
        taken = -1
        for p in index.get(tokens[0], ()):
            end = p + last
            if p <= taken or end >= len(words):
                continue
            if any(words[p + k] != tokens[k] for k in range(1, last)):
                continue
            if not (words[end].startswith(tokens[last]) if prefix else words[end] == tokens[last]):
                continue
            if gaps is not None and any(gap != " " and _CLAUSE_BREAK_RX.search(gap) for gap in gaps[p + 1 : end + 1]):
                continue
            exact.append((p, end))
            taken = end
        if exact:
            if first_only:
                return [(0, 0)]
            used = {p for first, end in exact for p in range(first, end + 1)}
            events = [(p, k) for p, k in events if p not in used]
    events.sort()

    def is_term(lo: int, hi: int) -> bool:
        first_pos, last_pos = events[lo][0], events[hi][0]
        gaps = doc.gaps()
        for gap in gaps[first_pos + 1 : last_pos + 1]:
            if gap != " " and _CLAUSE_BREAK_RX.search(gap):
                return False
        if any_order:
            return True
        want = 0
        for _pos, k in events[lo : hi + 1]:
            if k == want:
                want += 1
        if want == len(tokens):
            return True  # in the order typed
        own = {pos for pos, _k in events[lo : hi + 1]}
        words = doc.words()
        return all(words[p] in _LINK_WORDS for p in range(first_pos + 1, last_pos) if p not in own)

    out: list[tuple[int, int]] = []
    count = [0] * len(tokens)
    have = 0
    lo = 0
    exact_ends = [end for _first, end in exact]
    part = 0
    for hi, (pos, k) in enumerate(events):
        if exact and (now := bisect.bisect_left(exact_ends, pos)) != part:
            # a looser stretch does not run across the term printed word after word
            part = now
            count = [0] * len(tokens)
            have = 0
            lo = hi
        if count[k] == 0:
            have += 1
        count[k] += 1
        while have == len(tokens):
            first_pos, first_k = events[lo]
            if pos - first_pos - 1 <= window and (not strict or is_term(lo, hi)):
                if first_only:
                    return [(0, 0)]
                # the shortest stretch that ends here: 'arteriovenous malformation, arteriovenous fistula' prints
                # the fistula with the second 'arteriovenous'
                tight = lo
                spare = list(count)
                at = lo
                while spare[events[at][1]] > 1:
                    spare[events[at][1]] -= 1
                    at += 1
                    if not strict or is_term(at, hi):
                        tight = at
                offsets = doc.offsets()
                out.append((offsets[events[tight][0]][0], offsets[pos][1]))
                count = [0] * len(tokens)
                have = 0
                lo = hi + 1
                break
            count[first_k] -= 1
            if count[first_k] == 0:
                have -= 1
            lo += 1
    if exact:
        offsets = doc.offsets()
        out.extend((offsets[first][0], offsets[end][1]) for first, end in exact)
        out.sort()
    return out


def _words_within(doc: Doc, tokens: Sequence[str], prefix: bool, window: int, strict: bool = False, any_order: bool = False) -> bool:
    return bool(_word_windows(doc, tokens, prefix, window, strict, first_only=True, any_order=any_order))


def _cased_globs(token: str) -> list[str] | None:
    """SQLite GLOB patterns that every acronym-style printing of `token` satisfies ('as' -> '*[Aa]S*')."""
    if not (token.isascii() and token.isalnum()):
        return None
    letters = [i for i, ch in enumerate(token) if ch.isalpha()]
    if not letters:
        return [f"*{token}*"]
    wanted = letters if len(letters) == 1 else letters[1:]
    return [
        "*" + "".join((ch.upper() if i == j else f"[{ch.upper()}{ch}]") if ch.isalpha() else ch for i, ch in enumerate(token)) + "*"
        for j in wanted
    ]


def _plan_globs(guarded_slots: Sequence["Node"]) -> tuple[str, ...]:
    """Patterns for all acronyms of a plan, or () when they cannot be listed briefly (then nothing is narrowed)."""
    patterns: list[str] = []
    for slot in guarded_slots:
        for lf in slot.leaves():
            if not lf.guard:
                continue
            if lf.exact_case:
                globs: list[str] | None = [f"*{lf.exact_case}*"] if lf.exact_case.isascii() and lf.exact_case.isalnum() else None
            else:
                globs = _cased_globs(lf.tokens[0]) if len(lf.tokens) == 1 else None
            if globs is None:
                return ()
            patterns.extend(globs)
    patterns = list(dict.fromkeys(patterns))
    return tuple(patterns) if len(patterns) <= 12 else ()


class Leaf:
    """One way of printing a term.

    Normally adjacent tokens (optionally a prefix on the last one). With `near` set, the same words
    within a few tokens of each other in any order, which is how FTS5 NEAR() reads: `near` is the
    window that still counts as the term itself, `near_wide` the window that counts as "nearby".
    """

    __slots__ = (
        "tokens", "prefix", "display", "kind", "guard", "allow", "block", "doubt", "default_allow",
        "near", "near_wide", "exact_case", "needs_chapter", "printings", "any_order", "_rx", "_scan_rx",
    )

    def __init__(
        self,
        tokens: Sequence[str],
        *,
        prefix: bool,
        display: str,
        kind: str,
        guard: bool = False,
        allow: frozenset[str] | None = None,
        block: frozenset[str] = frozenset(),
        doubt: frozenset[str] = frozenset(),
        default_allow: bool = True,
        near: int = 0,
        near_wide: int = 0,
        exact_case: str | None = None,
        needs_chapter: bool = False,
        printings: frozenset[str] | None = None,
        any_order: bool = False,
    ) -> None:
        # an organ word paired with a disease word has no order of its own: 'cervical cancer', 'cancer of the cervix'
        self.any_order = any_order
        self.exact_case = exact_case
        self.needs_chapter = needs_chapter
        self.printings = printings
        self.doubt = doubt
        self.tokens = tuple(tokens)
        self.prefix = prefix
        self.display = display
        self.kind = kind
        self.guard = guard
        self.allow = allow
        self.block = block
        self.default_allow = default_allow
        self.near = near if len(self.tokens) > 1 else 0
        self.near_wide = max(near_wide, self.near) if self.near else 0
        self._rx: re.Pattern[str] | None = None
        self._scan_rx: re.Pattern[str] | None = None

    @property
    def identity(self) -> tuple[tuple[str, ...], bool, bool, int, int, str | None, bool]:
        return (self.tokens, self.prefix, self.guard, self.near, self.near_wide, self.exact_case, self.any_order)

    def max_level(self) -> int:
        return NEARBY if self.near_wide > self.near else TERM

    def fts(self, level: int = NEARBY) -> str:
        star = "*" if self.prefix else ""
        if self.near:
            window = self.near_wide if level >= NEARBY else self.near
            head = " ".join(f'"{t}"' for t in self.tokens[:-1])
            return f'NEAR({head} "{self.tokens[-1]}"{star}, {window})'
        phrase = '"' + " ".join(self.tokens) + '"'
        if self.prefix:
            return phrase + "*"
        if self._takes_plural():
            return f'({phrase} OR "{self.tokens[0]}s")'
        return phrase

    def _takes_plural(self) -> bool:
        """An acronym is also printed with a plural 's' ('GISTs', 'AVMs'), whether or not it was typed in capitals."""
        return len(self.tokens) == 1 and not self.prefix and not self.near and (self.guard or self.kind == "acronym")

    def sure_fts(self, level: int = NEARBY) -> str:
        """Like fts(), but empty for a leaf whose FTS hits still need the capitals check."""
        return "" if self.guard else self.fts(level)

    def _pattern(self, named: bool) -> str:
        """Case-insensitive pattern for original text (snippets, and guard checks on text whose case folding moves offsets)."""
        tail = f"{_TOK}*" if self.prefix else ""
        if self.near:
            if len(self.tokens) != 2:
                return ""
            first, last = re.escape(self.tokens[0]), re.escape(self.tokens[1]) + tail
            gap = rf"(?:{_GAP}{_TOK}+){{0,{self.near}}}{_GAP}"
            return rf"(?<!{_TOK})(?:{first}{gap}{last}|{last}{gap}{first})(?!{_TOK})"
        body = _GAP.join(re.escape(t) for t in self.tokens)
        plural = ""
        if self._takes_plural():
            plural = "(?P<plural>s)?" if named else "s?"
        return rf"(?<!{_TOK}){body}{plural}{tail}(?!{_TOK})"

    def regex(self) -> re.Pattern[str]:
        if self._rx is None:
            self._rx = re.compile(self._pattern(named=True) or r"(?!x)x", re.IGNORECASE)
        return self._rx

    def _scan(self) -> re.Pattern[str]:
        """Pattern for lowercased text. It starts with a literal, so the regex engine can jump between candidates."""
        if self._scan_rx is None:
            body = _GAP.join(re.escape(t) for t in self.tokens)
            plural = "(s)?" if self._takes_plural() else "()"
            tail = f"{_TOK}*" if self.prefix else ""
            self._scan_rx = re.compile(rf"{body}{plural}{tail}(?!{_TOK})")
        return self._scan_rx

    def _acronym_hit(self, m: re.Match[str]) -> bool:
        """Printed in capitals; a plural is a lowercase 's' ('AVMs'), so 'LAMS' is not the plural of 'LAM'."""
        text = m.group(0)
        if "plural" in m.re.groupindex and m.group("plural"):
            if m.group("plural") != "s":
                return False
            text = text[:-1]
        return self._printed_ok(text)

    def _printed_ok(self, printed: str) -> bool:
        if self.exact_case:
            return printed == self.exact_case
        if not _acronym_cased(printed):
            return False
        # 'mL', 'mAs', 'aVF' are a unit, a unit and an ECG lead, not the acronyms ML, MAS, AVF
        return not (printed in SYMBOLS_NOT_ACRONYMS and (self.printings is None or printed not in self.printings))

    def _counts_in(self, chapter_id: str | None, level: int) -> bool:
        """Is this printing read as the searched term in this chapter? (Only acronyms depend on the chapter.)"""
        if self.needs_chapter and chapter_id is None:
            return False  # an acronym that only one chapter uses this way says nothing outside a chapter
        if self.guard and not self.near and chapter_id is not None:
            if chapter_id in self.block:
                return False
            if chapter_id in self.doubt:
                return level == DOUBT
            if self.allow is not None and chapter_id not in self.allow and not self.default_allow:
                return False
        return True

    def spans(self, doc: Doc, chapter_id: str | None, level: int = TERM) -> list[tuple[int, int]]:
        """Every place this leaf is printed in `doc`, as (start, end) in `doc.low`, by the rules of matches().
        `doc` must keep `text` and `low` in step (see textnorm.mapped_doc)."""
        if not self._counts_in(chapter_id, level):
            return []
        low = doc.low
        for tok in self.tokens:
            if tok not in low:
                return []
        if self.near:
            return _word_windows(
                doc, self.tokens, self.prefix, self.near_wide if level >= NEARBY else self.near, strict=level == TERM, any_order=self.any_order
            )
        out: list[tuple[int, int]] = []
        for m in self._scan().finditer(low):
            start, end = m.span()
            if start and low[start - 1].isalnum():
                continue
            if self.guard:
                printed = doc.text[start:end]
                if m.group(1):
                    if printed[-1] != "s":
                        continue
                    printed = printed[:-1]
                if not self._printed_ok(printed):
                    continue
            out.append((start, end))
        return out

    def matches(self, doc: Doc, chapter_id: str | None, level: int = NEARBY) -> bool:
        if not self._counts_in(chapter_id, level):
            return False
        low = doc.low
        for tok in self.tokens:
            if tok not in low:
                return False
        if self.near:
            return _words_within(
                doc, self.tokens, self.prefix, self.near_wide if level >= NEARBY else self.near, strict=level == TERM, any_order=self.any_order
            )
        if self.guard:
            if not doc.aligned:
                return any(self._acronym_hit(m) for m in self.regex().finditer(doc.text))
        for m in self._scan().finditer(low):
            start = m.start()
            if start and low[start - 1].isalnum():
                continue
            if not self.guard:
                return True
            printed = doc.text[start : m.end()]
            if m.group(1):
                if printed[-1] != "s":
                    continue
                printed = printed[:-1]
            if self._printed_ok(printed):
                return True
        return False

    def leaves(self) -> Iterator["Leaf"]:
        yield self

    def has_guard(self) -> bool:
        return self.guard


class Group:
    """AND / OR node. `apart` is an extra alternative of an OR node that only counts at the APART level."""

    __slots__ = ("op", "children", "apart")

    def __init__(self, op: str, children: Sequence["Node"], apart: "Node | None" = None) -> None:
        self.op = op
        self.children = tuple(children)
        self.apart = apart

    def max_level(self) -> int:
        if self.apart is not None:
            return APART
        return max((c.max_level() for c in self.children), default=TERM)

    def fts(self, level: int = NEARBY) -> str:
        parts = [p for c in self.children if (p := c.fts(level))]
        if self.apart is not None and level >= APART and (extra := self.apart.fts(level)):
            parts.append(extra)
        if not parts:
            return ""
        if len(parts) == 1:
            return parts[0]
        return "(" + (" OR " if self.op == "any" else " AND ").join(parts) + ")"

    def sure_fts(self, level: int = NEARBY) -> str:
        parts = [c.sure_fts(level) for c in self.children]
        if self.op == "any":
            parts = [p for p in parts if p]
        elif not all(parts):
            return ""
        if not parts:
            return ""
        if len(parts) == 1:
            return parts[0]
        return "(" + (" OR " if self.op == "any" else " AND ").join(parts) + ")"

    def matches(self, doc: Doc, chapter_id: str | None, level: int = NEARBY) -> bool:
        if self.op == "any":
            if any(c.matches(doc, chapter_id, level) for c in self.children):
                return True
            return self.apart is not None and level == APART and self.apart.matches(doc, chapter_id, level)
        return all(c.matches(doc, chapter_id, level) for c in self.children)

    def leaves(self) -> Iterator[Leaf]:
        for c in self.children:
            yield from c.leaves()

    def apart_leaves(self) -> Iterator[Leaf]:
        if self.apart is not None:
            yield from self.apart.leaves()
            if isinstance(self.apart, Group):
                yield from self.apart.apart_leaves()
        for c in self.children:
            if isinstance(c, Group):
                yield from c.apart_leaves()

    def has_guard(self) -> bool:
        return any(c.has_guard() for c in self.children)


Node = Union[Leaf, Group]


def _merged_spans(found: Iterable[tuple[int, int]], origin: Sequence[int] | None) -> list[tuple[int, int]]:
    """Spans left to right without overlaps, in the characters of the text they were mapped from."""
    merged: list[list[int]] = []
    for start, end in sorted(found):
        if merged and start < merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    if origin is None:
        return [(a, b) for a, b in merged]
    return [(origin[a], origin[b - 1] + 1) for a, b in merged]


class SearchPlan:
    """Compiled query: FTS5 expression, the terms it expands to, and the acronym precision check."""

    def __init__(
        self,
        raw_query: str,
        exact: bool,
        slots: Sequence[Node],
        notes: Sequence[str] = (),
        highlight_skip: frozenset[tuple[str, ...]] = frozenset(),
    ) -> None:
        self.raw_query = raw_query
        self.exact = exact
        self.slots = tuple(slots)
        self.notes = tuple(notes)
        self.highlight_skip = highlight_skip
        self.max_level = max((s.max_level() for s in self.slots), default=TERM)
        self.fts_query = self.fts(NEARBY)
        self.term_fts_query = self.fts(TERM) if self.max_level >= NEARBY else self.fts_query
        # Blocks that only qualify because the words of some term are printed apart: that term's words
        # anywhere in the block, and every other part of the query as usual.
        apart_parts: list[str] = []
        for i, slot in enumerate(self.slots):
            own = slot.apart.fts(APART) if isinstance(slot, Group) and slot.apart is not None else ""
            if own:
                rest = [p for j, s in enumerate(self.slots) if j != i and (p := s.fts(APART))]
                apart_parts.append("(" + " AND ".join([own, *rest]) + ")")
        self.apart_fts_query = " OR ".join(apart_parts)
        self._guarded = tuple(s for s in self.slots if s.has_guard())
        self.needs_verify = bool(self._guarded)
        self.has_doubt = any(lf.doubt for s in self._guarded for lf in s.leaves())
        # Cheap SQL-side narrowing for acronym checks: a block can only pass if it matches without any
        # acronym at all, or prints one of the acronyms with a capital after its first letter.
        sure = [s.sure_fts(NEARBY) for s in self.slots]
        self.sure_fts_query = " AND ".join(sure) if sure and all(sure) else ""
        self.cased_globs = _plan_globs(self._guarded)
        self._hl_rx: re.Pattern[str] | bool | None = None
        self._words_rx: re.Pattern[str] | bool | None = None
        self._first_rx: re.Pattern[str] | bool | None = None

        ordered = sorted(
            (leaf for slot in self.slots for leaf in slot.leaves()),
            key=lambda lf: _KIND_ORDER.get(lf.kind, 9),
        )
        terms: list[str] = []
        seen: set[str] = set()
        for text in [raw_query, *(lf.display for lf in ordered)]:
            key = text.lower()
            if text and key not in seen:
                seen.add(key)
                terms.append(text)
        self.expanded_terms = tuple(terms)

        hl: list[str] = []
        seen_hl: set[str] = set()
        for lf in ordered:
            if lf.guard and lf.tokens in highlight_skip:
                continue
            key = lf.display.lower()
            if key and key not in seen_hl:
                seen_hl.add(key)
                hl.append(lf.display)
        self.highlight_terms = tuple(hl)
        # single words to light up in items that only matched loosely (the term itself is not printed there)
        self.word_terms = tuple(
            dict.fromkeys(
                [tok for lf in ordered if lf.near_wide > lf.near for tok in lf.tokens if len(tok) > 1]
                + [lf.display for slot in self.slots if isinstance(slot, Group) for lf in slot.apart_leaves() if len(lf.tokens) == 1]
            )
        )
        self.like_terms = tuple(
            dict.fromkeys(lf.display for lf in ordered if lf.kind in ("typed", "alias", "acronym", "spelling"))
        )[:8] or ((raw_query,) if raw_query else ())

    def fts(self, level: int) -> str:
        return " AND ".join(p for s in self.slots if (p := s.fts(level)))

    def matches_text(self, text: str | Doc, chapter_id: str | None = None, level: int = NEARBY) -> bool:
        """Precision check for rows FTS already matched: acronyms must be printed as acronyms, in the right chapter."""
        if not text:
            return False
        if not self._guarded:
            return True
        doc = text if isinstance(text, Doc) else Doc(text)
        return all(slot.matches(doc, chapter_id, level) for slot in self._guarded)

    def matches_fully(self, text: str | Doc, chapter_id: str | None = None, level: int = NEARBY) -> bool:
        """Evaluate the whole plan on raw text (used where FTS is not involved)."""
        if not text or not self.slots:
            return False
        doc = text if isinstance(text, Doc) else Doc(text)
        return all(slot.matches(doc, chapter_id, level) for slot in self.slots)

    def spans(
        self, text: str, chapter_id: str | None = None, level: int = TERM, words: bool = False, doubtful: bool = False
    ) -> list[tuple[int, int]]:
        """Where the searched terms are printed in `text`: (start, end) in characters of `text`, left to right,
        never overlapping. The rules are those of the search itself: word forms, a word or two in between,
        acronyms in capitals and only in the chapters where they carry the searched meaning.

        For items that are only looser mentions: `words` adds the single words of the multi-word terms, and
        `doubtful` the acronyms in a chapter that seems to use them for something else."""
        if not text or not self.slots:
            return []
        doc, origin = mapped_doc(text)
        found: set[tuple[int, int]] = set()
        for slot in self.slots:
            for lf in slot.leaves():
                found.update(lf.spans(doc, chapter_id, level))
                if doubtful and lf.guard and lf.doubt:
                    found.update(lf.spans(doc, chapter_id, DOUBT))
        if words:
            rx = self.words_regex()
            if rx is not None:
                found.update(m.span() for m in rx.finditer(doc.low))
        return _merged_spans(found, origin)

    def spans_by_slot(self, text: str, chapter_id: str | None = None, level: int = TERM) -> list[list[tuple[int, int]]]:
        """spans(), kept apart for each part of the query: a search for several separate terms is a hit only
        where each of them is printed, and an excerpt of it has to show each of them."""
        if not text or not self.slots:
            return []
        doc, origin = mapped_doc(text)
        return [
            _merged_spans({span for lf in slot.leaves() for span in lf.spans(doc, chapter_id, level)}, origin)
            for slot in self.slots
        ]

    def loose_groups(self, text: str) -> list[list[tuple[int, int]]]:
        """For an item that is only a looser mention: where it prints the words of the term, one list for each
        word. Of the ways the term can be worded, the one the text prints most completely is taken (the first of
        them when several are complete), so 'embolism' and 'emboli' are not shown as two words of the term."""
        if not text:
            return []
        doc, origin = mapped_doc(text)
        best: tuple[tuple[bool, int], list[list[tuple[int, int]]]] | None = None
        for slot in self.slots:
            for lf in slot.leaves():
                if lf.near_wide <= lf.near:
                    continue
                per_word = [
                    [m.span() for m in re.finditer(rf"(?<!{_TOK}){re.escape(tok)}{_TOK}*(?!{_TOK})", doc.low)] if tok in doc.low else []
                    for tok in lf.tokens
                ]
                printed = [spans for spans in per_word if spans]
                key = (len(printed) == len(per_word), len(printed))
                if printed and (best is None or key > best[0]):
                    best = (key, printed)
        return [_merged_spans(spans, origin) for spans in best[1]] if best else []

    def first_word_regex(self) -> re.Pattern[str] | None:
        """Finds, in lowercased text without diacritics, every place where a printing of one of the searched
        terms could begin. A cheap way to tell which pieces of a long text are worth reading with spans()."""
        if self._first_rx is None:
            words = sorted({lf.tokens[0] for slot in self.slots for lf in slot.leaves() if lf.tokens}, key=len, reverse=True)
            self._first_rx = re.compile(rf"(?<!{_TOK})(?:{'|'.join(re.escape(w) for w in words)})") if words else False
        return self._first_rx or None

    def highlight_regex(self) -> re.Pattern[str] | None:
        if self._hl_rx is None:
            parts = [pat for slot in self.slots for lf in slot.leaves() if (pat := lf._pattern(named=False))]
            self._hl_rx = re.compile("|".join(f"(?:{p})" for p in parts), re.IGNORECASE) if parts else False
        return self._hl_rx or None

    def words_regex(self) -> re.Pattern[str] | None:
        """The single words of the multi-word terms, for excerpts of blocks that do not print the term itself."""
        if self._words_rx is None:
            parts = [rf"(?<!{_TOK}){re.escape(word)}{_TOK}*(?!{_TOK})" for word in self.word_terms]
            self._words_rx = re.compile("|".join(parts), re.IGNORECASE) if parts else False
        return self._words_rx or None


# --------------------------------------------------------------------------------------------
# Curated alias groups (hand-written list in aliases.py), indexed for n-gram lookup
# --------------------------------------------------------------------------------------------

_EXPLICIT_CURATED_ACRONYMS = frozenset({"lirads", "birads", "pirads", "tirads"})


class _Member:
    __slots__ = ("text", "tokens", "is_acronym", "key")

    def __init__(self, text: str) -> None:
        self.text = text
        self.tokens = tuple(tokenize(text))
        letters = sum(1 for c in text if c.isalpha())
        self.is_acronym = (
            " " not in text
            and letters <= 8
            and (len(text) <= 5 or any(ch.isdigit() or ch == "-" for ch in text) or text in _EXPLICIT_CURATED_ACRONYMS)
        )
        self.key = " ".join(self.tokens) if self.is_acronym else phrase_key(self.tokens)


_GROUPS: tuple[tuple[_Member, ...], ...] = tuple(tuple(_Member(t) for t in grp) for grp in SYNONYM_GROUPS)
_BY_ACRONYM: dict[str, list[int]] = {}
_BY_LONG: dict[str, list[int]] = {}
for _gi, _grp in enumerate(_GROUPS):
    for _m in _grp:
        (_BY_ACRONYM if _m.is_acronym else _BY_LONG).setdefault(_m.key, []).append(_gi)


def _meaning(tokens: Sequence[str]) -> str:
    """Coarse signature so 'computed tomography' and 'computerized tomography' count as one meaning."""
    return tokens[0][:4] if tokens else ""


# --------------------------------------------------------------------------------------------
# Alternatives for words and phrases
# --------------------------------------------------------------------------------------------


def _dedupe(leaves: list[Leaf]) -> list[Leaf]:
    out: list[Leaf] = []
    seen: set[tuple[tuple[str, ...], bool, bool, int, int, str | None, bool]] = set()
    for lf in leaves:
        if lf.tokens and lf.identity not in seen:
            seen.add(lf.identity)
            out.append(lf)
    return out[:_MAX_ALTERNATES]


def _content_tokens(tokens: Sequence[str]) -> tuple[str, ...]:
    """The words that carry the meaning of a term: no stopwords, no possessive 's'."""
    return tuple(t for i, t in enumerate(tokens) if t not in STOPWORDS and not (t == "s" and i > 0))


def _alike(x: str, y: str) -> bool:
    """One word in another form, or with two letters swapped by the printer: tomography/tomographic,
    angiography/angiogram, atrium/atrial, magnetic/magentic. Never hyper/hypo or inter/intra."""
    if x == y:
        return True
    short = min(len(x), len(y))
    if short < 4:
        return False
    shared = 0
    for a, b in zip(x, y):
        if a != b:
            break
        shared += 1
    if short >= 5 and shared >= max(5, short - 2):
        return True
    if len(x) == len(y) and short >= 7:
        diff = [i for i, (a, b) in enumerate(zip(x, y)) if a != b]
        if len(diff) == 2 and diff[1] == diff[0] + 1 and x[diff[0]] == y[diff[1]] and x[diff[1]] == y[diff[0]]:
            return True
    for a, b in ((x, y), (y, x)):
        sure, spec = word_form_candidates(a)
        if b in sure or b in spec:
            return True
    return False


def _distinct(a: Sequence[str], b: Sequence[str]) -> bool:
    """Long forms known to be different things although they begin alike (CT angiography / CT arthrography)."""

    def has(tokens: Sequence[str], stem: str) -> bool:
        return any((t.startswith(stem) if len(stem) >= 6 else t == stem) for t in tokens)

    for one, other in DISTINCT_TERM_STEMS:
        if (has(a, one) and has(b, other) and not has(a, other)) or (has(a, other) and has(b, one) and not has(a, one)):
            return True
    return False


def _same_term(a: Sequence[str], b: Sequence[str]) -> bool:
    """Are two long forms of one acronym two printings of the same term?

    Yes when they begin alike ('computed' / 'computerized tomography', 'subdural hematoma' / 'hemorrhage') and
    are not listed as different things; or when they end on the same word and every other word matches, give
    or take word forms and, in a term of four words or more, one word ('acute' / 'adult respiratory distress
    syndrome'). 'Giant cell tumor' and 'germ cell tumor' are not, nor 'Hodgkin' and 'Huntington disease'.
    """
    if not a or not b or _distinct(a, b):
        return False
    if _meaning(a) == _meaning(b):
        return True
    ca, cb = _content_tokens(a), _content_tokens(b)
    if not ca or not cb or not _alike(ca[-1], cb[-1]):
        return False
    short, long_ = (ca, cb) if len(ca) <= len(cb) else (cb, ca)
    if len(short) == 1 and len(long_) > 1:
        return False
    missing = sum(1 for t in short if not any(_alike(t, o) for o in long_))
    return missing == 0 or (missing == 1 and len(short) >= 4)


def _word_leaves(
    token: str,
    kind: str,
    lex: Lexicon | None,
    phrase_exists: Callable[[tuple[str, ...]], bool] | None,
    display: str | None = None,
) -> list[Leaf]:
    """A single word with its other spellings, word forms and split-compound printing."""
    known_prefix = lex.has_prefix if lex else None
    known_word = lex.has if lex else None
    leaves = [Leaf((token,), prefix=len(token) >= 4, display=display or token, kind=kind)]
    spellings = spelling_variants(token, known_prefix)
    for v in spellings:
        leaves.append(Leaf((v,), prefix=len(v) >= 4, display=v, kind="spelling"))
    for base in (token, *spellings):
        for form in word_forms(base, known_word):
            # A form shorter than the word is another stem ('emboli' for 'embolism', 'bronchi' for 'bronchus'):
            # it is matched as that word only, or it would pull in embolization and bronchiectasis.
            leaves.append(Leaf((form,), prefix=len(form) >= 6 and len(form) >= len(base), display=form, kind="form"))
    if lex is not None:
        # 'sarcoma' is also printed inside osteosarcoma, chondrosarcoma, liposarcoma: kinds of the same thing
        for base in (token, *spellings):
            head = next((h for h in (base, singular_key(base)) if h in SUBTYPE_HEADS), None)
            if head:
                for word in lex.compounds_of(head, SUBTYPE_HEADS[head]):
                    leaves.append(Leaf((word,), prefix=len(word) >= 6, display=word, kind="form"))
    if lex is not None and phrase_exists is not None:
        for a, b in split_candidates(token, lex.has):
            if phrase_exists((a, b)):
                leaves.append(Leaf((a, b), prefix=True, display=f"{a} {b}", kind="compound"))
    return leaves


def _phrase_leaves(
    tokens: Sequence[str],
    display: str,
    kind: str,
    lex: Lexicon | None,
    phrase_exists: Callable[[tuple[str, ...]], bool] | None,
) -> list[Leaf]:
    """A term of one or more words, kept adjacent, with spelling variants and forms of its last word."""
    toks = tuple(tokens)
    if not toks:
        return []
    if len(toks) == 1:
        return _word_leaves(toks[0], kind, lex, phrase_exists, display=display)
    known_prefix = lex.has_prefix if lex else None
    known_word = lex.has if lex else None

    def open_ended(seq: Sequence[str]) -> bool:
        """A last word of two letters is an acronym or a particle ('endoscopic US'): it must not also match
        'use', 'used', 'usually'."""
        return len(seq[-1]) >= 3

    leaves = [Leaf(toks, prefix=open_ended(toks), display=display, kind=kind)]
    variants: list[tuple[str, ...]] = [toks]
    for i, tok in enumerate(toks):
        for v in spelling_variants(tok, known_prefix):
            alt = toks[:i] + (v,) + toks[i + 1 :]
            variants.append(alt)
            leaves.append(Leaf(alt, prefix=open_ended(alt), display=" ".join(alt), kind="spelling"))
    for base in variants:
        for form in word_forms(base[-1], known_word, derived=False, adjectives=False):
            alt = base[:-1] + (form,)
            leaves.append(Leaf(alt, prefix=len(form) >= 6 and len(form) >= len(base[-1]), display=" ".join(alt), kind="form"))
    if "s" in toks[1:]:
        bare = tuple(t for i, t in enumerate(toks) if not (t == "s" and i > 0))
        if len(bare) > 1:
            leaves.append(Leaf(bare, prefix=open_ended(bare), display=" ".join(bare), kind="spelling"))
    # the same words close together in any order: still the term when a word or two intervene
    # ("aortic valve stenosis", "Hodgkin's lymphoma"), "nearby" when they share a clause
    for lf in list(leaves):
        content = _content_tokens(lf.tokens)
        if len(content) >= 2:
            tight = len(lf.tokens)
            leaves.append(
                Leaf(content, prefix=lf.prefix, display=lf.display, kind=lf.kind, near=tight, near_wide=tight + _NEARBY_EXTRA)
            )
    return leaves


def _alias_acronym_leaf(
    acr_key: str,
    display: str,
    concept_keys: set[str],
    long_token_seqs: Sequence[tuple[str, ...]],
    lex: Lexicon | None,
    phrase_chapters: Callable[[tuple[str, ...]], frozenset[str]] | None,
    restrict: bool = True,
) -> Leaf:
    """Acronym added as an alias: capitals required, and (for a typed long form) only where it carries that meaning.

    Sutton reuses acronyms ('RA' is right atrium in the cardiac chapters, rheumatoid arthritis elsewhere),
    so the chapters that define the acronym differently are excluded.
    """
    tokens = tuple(acr_key.split())
    senses: tuple[AcronymSense, ...] = lex.acronyms.get(acr_key, ()) if (lex and restrict) else ()

    def is_ours(sense: AcronymSense) -> bool:
        if sense.key in concept_keys:
            return True
        padded = f" {sense.key} "
        if any(f" {ck} " in padded or padded in f" {ck} " for ck in concept_keys):
            return True
        return any(_same_term(sense.tokens, seq) for seq in long_token_seqs)

    ours = [s for s in senses if is_ours(s)]
    others = [s for s in senses if not is_ours(s)]
    allow_def: set[str] = set()
    for s in ours:
        allow_def |= s.chapters
    printings = _known_printings(acr_key, lex)

    # A chapter that defines the acronym once, as something with no word in common with the searched term, and
    # never prints that term: the acronym probably means the other thing there ('TI' in the MRI physics chapter is
    # the inversion time, not the terminal ileum). A single definition can be misread, so what is found there is
    # listed apart as doubtful instead of being dropped.
    doubt: set[str] = set()
    if lex is not None and restrict and phrase_chapters is not None:
        my_words = [t for seq in long_token_seqs for t in _content_tokens(seq)]
        for s in lex.weak_acronyms.get(acr_key, ()):
            if is_ours(s) or any(_alike(t, o) for t in _content_tokens(s.tokens) for o in my_words):
                continue
            doubt |= s.chapters
        doubt -= allow_def
        for seq in long_token_seqs[:8]:
            if not doubt:
                break
            doubt -= phrase_chapters(tuple(seq))

    # The curated list may know the acronym as something else that the book never defines in brackets: CCF is a
    # carotid cavernous fistula where the book defines it, and congestive cardiac failure by the list. A chapter
    # that spells that other thing out, and not the searched term, uses the acronym for the other thing.
    rival: set[str] = set()
    if restrict and phrase_chapters is not None:
        mine: set[str] = set()
        for gi in _BY_ACRONYM.get(acr_key, []):
            for m in _GROUPS[gi]:
                if m.is_acronym or m.key in concept_keys or any(_same_term(m.tokens, seq) for seq in long_token_seqs):
                    continue
                rival |= phrase_chapters(m.tokens)
        if rival:
            for seq in long_token_seqs[:8]:
                mine |= phrase_chapters(tuple(seq))
            rival -= mine | allow_def

    if not others and not rival:
        return Leaf(tokens, prefix=False, display=display, kind="acronym", guard=True, doubt=frozenset(doubt), printings=printings)

    block: set[str] = set(rival)
    for s in others:
        block |= s.chapters
    block -= allow_def
    allow = set(allow_def)
    if phrase_chapters is not None:
        # a chapter that spells the term out uses the acronym for it. One common word proves nothing when the
        # book gives the acronym this meaning only once ('cardiovascular (CV)').
        established = sum(s.count for s in ours) >= 2
        for seq in list(dict.fromkeys([*long_token_seqs[:4], *(s.tokens for s in ours)]))[:8]:
            printed_in = phrase_chapters(tuple(seq))
            if established or len(_content_tokens(seq)) >= 2 or len(printed_in) <= _SPECIFIC_WORD_CHAPTERS:
                allow |= printed_in
    allow -= block
    total = sum(s.count for s in senses)
    defined = sum(s.count for s in ours)
    return Leaf(
        tokens,
        prefix=False,
        display=display,
        kind="acronym",
        guard=True,
        allow=frozenset(allow),
        block=frozenset(block),
        doubt=frozenset(doubt - block),
        default_allow=bool(ours) and defined * 3 >= total * 2,
        printings=printings,
    )


def _known_printings(acr_key: str, lex: Lexicon | None) -> frozenset[str] | None:
    """How the book prints this acronym where it defines it ('fMRI', 'PsA'); None when it never defines it."""
    if lex is None:
        return None
    found = {p for senses in (lex.acronyms.get(acr_key, ()), lex.weak_acronyms.get(acr_key, ())) for s in senses for p in s.shorts}
    return frozenset(found) if found else None


def _weak_alias_leaves(concept_keys: set[str], long_token_seqs: Sequence[tuple[str, ...]], taken: set[str], lex: Lexicon) -> list[Leaf]:
    """Acronyms the book gives this term once, in a way that cannot be checked ('Lymphangioleiomyomatosis (LAM)').

    They count only in the chapters that define them so, and not where the same chapter also gives the acronym
    an established, different meaning.
    """
    out: list[Leaf] = []
    for ck in sorted(concept_keys):
        for acr_key in lex.weak_long_forms.get(ck, ()):
            if acr_key in taken:
                continue
            mine = [s for s in lex.weak_acronyms.get(acr_key, ()) if s.key in concept_keys]
            chapters: set[str] = set()
            for s in mine:
                chapters |= s.chapters
            for s in lex.acronyms.get(acr_key, ()):
                if s.key not in concept_keys and not any(_same_term(s.tokens, seq) for seq in long_token_seqs):
                    chapters -= s.chapters
            if not chapters:
                continue
            taken.add(acr_key)
            shown = sorted(mine[0].shorts)[0] if mine[0].shorts else acr_key.upper()
            out.append(
                Leaf(
                    tuple(acr_key.split()), prefix=False, display=shown, kind="acronym", guard=True,
                    allow=frozenset(chapters), default_allow=False, needs_chapter=True, printings=_known_printings(acr_key, lex),
                )
            )
    return out


def _printed(acr_key: str, lex: Lexicon | None) -> str:
    if lex is not None:
        shown = lex.acronym_display.get(acr_key)
        if shown:
            return shown
    return acr_key.upper().replace(" ", "-") if " " in acr_key else acr_key.upper()


# --------------------------------------------------------------------------------------------
# Typing habits: shorthand, capitals, either/or
# --------------------------------------------------------------------------------------------

_SHORTHAND_RX = re.compile(
    r"(?<![\w/-])("
    + "|".join(sorted((r"[\s/.\-]".join(re.escape(t) for t in key.split()) for key in QUERY_SHORTHAND), key=len, reverse=True))
    + r")(?![\w/-])",
    re.IGNORECASE,
)
_CA_MARKER_RX = re.compile(r"\s*[-\u2013]?\s*\d")  # 'CA 19-9', 'CA-125' are tumour markers, not 'cancer'


def _expand_shorthand(text: str) -> tuple[str, list[str]]:
    """'ca cervix' -> 'cancer cervix', 'b/l hilar nodes ddx' -> 'bilateral hilar nodes differential diagnosis'."""
    notes: list[str] = []
    has_other_word = len(tokenize(text)) >= 2

    def swap(m: re.Match[str]) -> str:
        typed = m.group(1)
        full = QUERY_SHORTHAND[" ".join(tokenize(typed))]
        if typed.lower() == "ca" and (not has_other_word or _CA_MARKER_RX.match(text, m.end())):
            return typed
        notes.append(f"'{typed}' is also searched as '{full}'.")
        return full

    return _SHORTHAND_RX.sub(swap, text), notes


def _one_of(raw_query: str, plans: Sequence[SearchPlan], notes: Sequence[str]) -> SearchPlan:
    """A plan that is satisfied by any of several plans (each kept whole)."""
    options = [p.slots[0] if len(p.slots) == 1 else Group("all", p.slots) for p in plans if p.slots]
    if not options:
        return SearchPlan(raw_query, False, ())
    all_notes = tuple(dict.fromkeys([*notes, *(note for p in plans for note in p.notes)]))
    skip = frozenset().union(*(p.highlight_skip for p in plans))
    return SearchPlan(raw_query, False, [options[0] if len(options) == 1 else Group("any", options)], notes=all_notes, highlight_skip=skip)


def _undo_caps_lock(cased: list[str], lex: Lexicon | None) -> list[str]:
    """'CLEFT LIP' typed with caps lock is the words, not the acronym LIP; 'SEVERE AS' and 'HRCT CHEST' keep theirs."""
    words = [c for c in cased if any(ch.isalpha() for ch in c)]
    if len(words) < 2 or not all(c.isupper() for c in words):
        return cased

    def acronym(tok: str) -> bool:
        return tok in _BY_ACRONYM or bool(lex and tok in lex.acronyms)

    def ordinary(tok: str) -> bool:
        if acronym(tok):
            return False
        if lex is None:
            return len(tok) >= 4
        return tok in lex.vocab and lex.printed_as_acronym(tok) < 0.5

    if not any(ordinary(c.lower()) for c in words):
        return cased
    out: list[str] = []
    for c in cased:
        tok = c.lower()
        keep = acronym(tok) and (tok in STOPWORDS or lex is None or tok not in lex.vocab or lex.printed_as_acronym(tok) >= 0.5)
        out.append(c if keep else tok)
    return out


# --------------------------------------------------------------------------------------------
# Organ nouns and their adjectives ('kidney stone' is printed 'renal calculus')
# --------------------------------------------------------------------------------------------

_ORGAN_NOUNS: dict[str, tuple[str, ...]] = {}
_ORGAN_ADJECTIVES: dict[str, tuple[str, ...]] = {}
for _nouns, _adjs in ORGAN_FAMILIES:
    for _word in _nouns:
        _ORGAN_NOUNS[_word] = tuple(dict.fromkeys(_ORGAN_NOUNS.get(_word, ()) + _adjs))
    if _nouns[0] in ORGAN_ADJECTIVE_SECONDARY:
        continue
    for _word in _adjs:
        _ORGAN_ADJECTIVES[_word] = tuple(dict.fromkeys(_ORGAN_ADJECTIVES.get(_word, ()) + _nouns[:1]))

_DISEASE_WORDS = frozenset(
    {
        "cancer", "carcinoma", "adenocarcinoma", "malignancy", "tumor", "tumour", "neoplasm", "mass", "lesion", "nodule", "metastasis",
        "metastases", "sarcoma", "lymphoma", "cyst", "abscess", "stone", "calculus", "fracture", "trauma", "injury", "laceration", "contusion",
        "rupture", "perforation", "infection", "inflammation", "disease", "failure", "hemorrhage", "haemorrhage", "infarct", "infarction",
        "ischemia", "ischaemia", "edema", "oedema", "obstruction", "stenosis", "stricture", "thrombosis", "embolism", "aneurysm", "atrophy",
        "hypertrophy", "calcification", "hernia", "polyp", "ulcer", "fistula", "anomaly", "malformation", "agenesis", "hypoplasia", "atresia",
        "dysplasia", "fibrosis", "cirrhosis", "necrosis", "hypertension",
    }
)


def _names_disease(node: "Node") -> bool:
    return any(singular_key(lf.tokens[-1]) in _DISEASE_WORDS or lf.tokens[-1] in _DISEASE_WORDS for lf in node.leaves())


def _head_alternates(node: "Node", lex: Lexicon | None = None) -> list[Leaf]:
    """The plain ways a part of the query is printed (single words, then whole terms), for pairing with an organ word.

    An acronym counts when the book only ever prints it as one ('SCC', not 'AS').
    """
    direct = [c for c in (node.children if isinstance(node, Group) else (node,)) if isinstance(c, Leaf)]
    usable = [
        lf
        for lf in direct
        if not lf.near
        and (not lf.guard or (len(lf.tokens) == 1 and lex is not None and lex.printed_as_acronym(lf.tokens[0]) >= 0.9))
    ]
    words = [lf for lf in usable if len(lf.tokens) == 1][:14]
    terms = [lf for lf in usable if len(lf.tokens) > 1][:4]
    return words + terms


# --------------------------------------------------------------------------------------------
# Planner
# --------------------------------------------------------------------------------------------


def build_search_plan(
    raw_query: str,
    *,
    exact: bool = False,
    lexicon: Lexicon | None = None,
    phrase_chapters: Callable[[tuple[str, ...]], frozenset[str]] | None = None,
    phrase_exists: Callable[[tuple[str, ...]], bool] | None = None,
    printed: Callable[[str], bool] | None = None,
    _rewrite: bool = True,
) -> SearchPlan:
    cleaned = re.sub(r"\s+", " ", (raw_query or "").strip())
    if len(cleaned) >= 2 and cleaned[0] == '"' and cleaned[-1] == '"':
        cleaned = cleaned[1:-1].strip()
        exact = True
    lex = lexicon

    def sub_plan(text: str, rewrite: bool) -> SearchPlan:
        return build_search_plan(
            text, lexicon=lex, phrase_chapters=phrase_chapters, phrase_exists=phrase_exists, printed=printed, _rewrite=rewrite
        )

    if not exact and _rewrite:
        # 'liver OR spleen': either side (OR in capitals between words; a lone OR is the operating room / odds ratio)
        sides = [side.strip() for side in re.split(r"\s+OR\s+", cleaned)]
        if len(sides) >= 2 and all(sides):
            return _one_of(cleaned, [sub_plan(side, True) for side in sides], ["Searching for either: " + " | ".join(sides)])
        spelled_out, shorthand_notes = _expand_shorthand(cleaned)
        if shorthand_notes:
            return _one_of(cleaned, [sub_plan(cleaned, False), sub_plan(spelled_out, False)], shorthand_notes)

    cased = _undo_caps_lock(cased_tokens(cleaned), lex) if not exact else cased_tokens(cleaned)
    if not exact:
        cased = [("and" if c == "AND" and 0 < idx < len(cased) - 1 else c) for idx, c in enumerate(cased)]
    toks = [t.lower() for t in cased]
    if not toks:
        return SearchPlan(cleaned, exact, ())
    if exact:
        return SearchPlan(cleaned, True, (Leaf(toks, prefix=False, display=cleaned, kind="typed"),))

    n = len(toks)
    content_count = sum(1 for t, c in zip(toks, cased) if t not in STOPWORDS or c.isupper())
    topic_count = sum(1 for t in toks if t not in STOPWORDS and t not in QUERY_FILLER_WORDS)
    notes: list[str] = []
    highlight_skip: set[tuple[str, ...]] = set()

    def as_acronym(i: int) -> bool:
        """Should a single typed token that is a known acronym be read as the acronym rather than a word?"""
        tok, typed = toks[i], cased[i]
        if len(typed) >= 2 and _acronym_cased(typed) and any(c.isupper() for c in typed):
            return True
        if tok in STOPWORDS and n > 1:
            return False
        if tok in SHORT_AMBIGUOUS_ACRONYMS or lex is None:
            return True
        return tok not in lex.vocab or lex.printed_as_acronym(tok) >= 0.5

    def note_guard(leaf: Leaf) -> Leaf:
        if leaf.guard and len(leaf.tokens) == 1 and lex is not None and lex.printed_as_acronym(leaf.tokens[0]) < 0.7:
            highlight_skip.add(leaf.tokens)
        return leaf

    def known_long(key: str) -> bool:
        return key in _BY_LONG or bool(lex and key in lex.long_forms)

    def nested_alternates(sub: tuple[str, ...]) -> list[tuple[str, ...]]:
        """Other printings of a term that sits inside a longer one: 'computed tomography' <-> 'CT'."""
        long_key = phrase_key(sub)
        acr_key = " ".join(sub)
        is_acronym = (
            len(sub) == 1
            and sub[0] not in STOPWORDS
            and (acr_key in _BY_ACRONYM or bool(lex and acr_key in lex.acronyms and lex.printed_as_acronym(acr_key) >= 0.7))
        )
        out: list[tuple[str, ...]] = []
        for gi in [*_BY_LONG.get(long_key, []), *(_BY_ACRONYM.get(acr_key, []) if is_acronym else [])]:
            out.extend(m.tokens for m in _GROUPS[gi])
        if lex is not None:
            out.extend(tuple(a.split()) for a in lex.long_forms.get(long_key, ()))
            if is_acronym:
                out.extend(s.tokens for s in lex.acronyms.get(acr_key, ())[:4])
            # joined and split printings: 'anti inflammatory' / 'antiinflammatory', 'gallbladder' / 'gall bladder'
            if len(sub) == 2 and len(sub[0] + sub[1]) >= 6 and lex.has(sub[0] + sub[1]):
                out.append((sub[0] + sub[1],))
            elif len(sub) == 1:
                out.extend(split_candidates(sub[0], lex.has))
        return [alt for alt in dict.fromkeys(out) if alt and alt != sub]

    variant_cache: dict[tuple[str, ...], list[tuple[str, ...]]] = {}

    def variants(seg: tuple[str, ...]) -> list[tuple[str, ...]]:
        """The same term with a term inside it printed another way: 'CT angiography' for 'computed tomography
        angiography', 'endoscopic US' for 'endoscopic ultrasound'. Candidates only; nothing says they are printed."""
        found = variant_cache.get(seg)
        if found is not None:
            return found
        seen: dict[tuple[str, ...], None] = {}
        # (variant, which of its words were put in by a substitution). A second substitution is for another
        # part of the term; the words just put in are left alone, or 'retropharyngeal space' would become
        # 'RP space' and then 'retroperitoneal space', the other meaning of RP.
        frontier: list[tuple[tuple[str, ...], tuple[bool, ...]]] = [(seg, (False,) * len(seg))]
        for _depth in range(2):
            reached: list[tuple[tuple[str, ...], tuple[bool, ...]]] = []
            for cur, put_in in frontier:
                for start in range(len(cur)):
                    for length in range(min(3, len(cur) - start), 0, -1):
                        if length == len(cur) or len(seen) >= 60 or any(put_in[start : start + length]):
                            continue
                        for alt in nested_alternates(cur[start : start + length]):
                            new = cur[:start] + alt + cur[start + length :]
                            if new != seg and new not in seen and 2 <= len(new) <= 8:
                                seen[new] = None
                                reached.append((new, put_in[:start] + (True,) * len(alt) + put_in[start + length :]))
            frontier = reached
        variant_cache[seg] = list(seen)
        return variant_cache[seg]

    def printed_variants(seg: tuple[str, ...]) -> list[tuple[str, ...]]:
        """Variants that are terms of the book themselves, then others that are at least printed somewhere."""
        cands = variants(seg)
        out = [v for v in cands if known_long(phrase_key(v))]
        if printed is not None:
            for v in cands:
                if len(out) >= _MAX_VARIANTS:
                    break
                if v not in out and printed('"' + " ".join(v) + '"'):
                    out.append(v)
        return out

    def same_meaning(a: Sequence[str], b: Sequence[str]) -> bool:
        """`_same_term`, also seeing through a nested acronym ('CT angiography' / 'computed tomography angiography')."""
        if _same_term(a, b):
            return True
        key_a, key_b = phrase_key(tuple(a)), phrase_key(tuple(b))
        return any(phrase_key(v) == key_b for v in variants(tuple(a))) or any(phrase_key(v) == key_a for v in variants(tuple(b)))

    def curated_alternates(
        group_ids: list[int],
        skip_key: str,
        concept_keys: set[str],
        long_seqs: list[tuple[str, ...]],
        restrict: bool,
    ) -> list[Leaf]:
        out: list[Leaf] = []
        for gi in group_ids:
            for m in _GROUPS[gi]:
                if m.key == skip_key:
                    continue
                if m.is_acronym:
                    out.append(
                        note_guard(_alias_acronym_leaf(m.key, _printed(m.key, lex), concept_keys, long_seqs, lex, phrase_chapters, restrict))
                    )
                else:
                    out.extend(_phrase_leaves(m.tokens, m.text, "alias", lex, phrase_exists))
        return out

    def acronym_slot(i: int, length: int, acr_key: str) -> Node:
        typed = " ".join(cased[i : i + length])
        typed_caps = all(_acronym_cased(c) and any(ch.isupper() for ch in c) for c in cased[i : i + length])
        guard = typed_caps or (length == 1 and toks[i] in SHORT_AMBIGUOUS_ACRONYMS)
        shown = _printed(acr_key, lex) if not typed_caps else (typed if length > 1 else cased[i])
        if length == 1 and typed_caps and cased[i].lower() != acr_key:
            shown = cased[i][:-1]
        senses = lex.acronyms.get(acr_key, ()) if lex else ()
        # 'eGFR' and 'pH' typed with their own capitals mean exactly that printing, not EGFR or PH. That only
        # matters when the other printing is something else: 'ssFSE' is also printed 'SSFSE'.
        as_typed = shown if (length == 1 and typed_caps and any(ch.islower() for ch in shown)) else None
        if as_typed and senses and all(as_typed in sense.shorts for sense in senses):
            as_typed = None
        if as_typed and lex is not None and as_typed not in lex.mixed_printings and not any(as_typed in s.shorts for s in senses):
            # the book never prints it this way ('ssFSE' where it has only 'SSFSE'): the capitals are no choice
            as_typed = None
        leaves: list[Leaf] = [
            note_guard(
                Leaf(
                    acr_key.split(), prefix=False, display=shown, kind="acronym", guard=guard, exact_case=as_typed,
                    printings=_known_printings(acr_key, lex),
                )
            )
        ]

        group_ids = _BY_ACRONYM.get(acr_key, [])
        if as_typed:
            senses = tuple(sense for sense in senses if as_typed in sense.shorts)
        curated_longs = [m for gi in group_ids for m in _GROUPS[gi] if not m.is_acronym]
        # Groups reached through a meaning of the acronym. The curated list says their terms are that meaning
        # too ('voiding cystourethrography' for MCU, 'micturating cystourethrography'), so their acronyms are
        # ours where the book defines them that way (VCUG).
        linked_longs = [
            m
            for gi in dict.fromkeys(gi for sense in senses[:6] for gi in _BY_LONG.get(sense.key, []) if gi not in group_ids)
            for m in _GROUPS[gi]
            if not m.is_acronym
        ]
        concept_keys = {m.key for m in curated_longs} | {s.key for s in senses}
        long_seqs = [m.tokens for m in curated_longs] + [s.tokens for s in senses]
        long_seqs += [m.tokens for m in linked_longs if m.key not in concept_keys]
        concept_keys |= {m.key for m in linked_longs}
        leaves.extend(curated_alternates(group_ids, acr_key, concept_keys, long_seqs, _SENSE_CHECK_ALIASES_OF_TYPED_ACRONYM))
        for sense in senses[:6]:
            leaves.extend(_phrase_leaves(sense.tokens, sense.display, "alias", lex, phrase_exists))
            for gi in _BY_LONG.get(sense.key, []):
                if gi not in group_ids:
                    leaves.extend(curated_alternates([gi], acr_key, concept_keys, long_seqs, _SENSE_CHECK_ALIASES_OF_TYPED_ACRONYM))
        # each long form with a nested term printed the other way ('MR venography' -> 'magnetic resonance venography')
        for seq in long_seqs[:8]:
            for v in printed_variants(tuple(seq))[:4]:
                if phrase_key(v) not in concept_keys:
                    leaves.extend(_phrase_leaves(v, " ".join(v), "alias", lex, phrase_exists))

        # How many different things the acronym stands for. The terms of one curated group are one thing
        # ('avascular necrosis' and 'osteonecrosis' for AVN), and so is a book definition that says the same
        # in other words ('18F-fluorodeoxyglucose' for FDG).
        meanings: list[tuple[str, list[tuple[str, ...]], set[str]]] = []
        for gi in group_ids:
            longs = [m for m in _GROUPS[gi] if not m.is_acronym]
            if longs:
                meanings.append((longs[0].text, [m.tokens for m in longs], {m.key for m in longs}))
        for sense in senses:
            padded = f" {sense.key} "
            home = next(
                (
                    mg
                    for mg in meanings
                    if any(f" {key} " in padded or padded in f" {key} " for key in mg[2])
                    or any(same_meaning(sense.tokens, seq) for seq in mg[1])
                ),
                None,
            )
            if home is None:
                linked = [m for gi in _BY_LONG.get(sense.key, []) for m in _GROUPS[gi] if not m.is_acronym]
                meanings.append((sense.display, [sense.tokens, *(m.tokens for m in linked)], {sense.key, *(m.key for m in linked)}))
            else:
                home[1].append(sense.tokens)
                home[2].add(sense.key)
        distinct = [(tuple(seqs[0]), text) for text, seqs, _keys in meanings]
        if len(distinct) >= 2:
            notes.append(f"{shown} has {len(distinct)} meanings in Sutton: " + ", ".join(text for _seq, text in distinct[:5]))
        if (
            length == 1 and cased[i].isalpha() and cased[i].isupper() and distinct
            and lex is not None and toks[i] in lex.vocab and lex.printed_as_acronym(toks[i]) < 0.5
        ):
            # 'GUT', 'ARM', 'HIS' in capitals are acronyms of the book; the reader may have meant the word
            notes.append(f"{shown} in capitals is read as the acronym ({distinct[0][1]}). Type '{toks[i]}' in lower case for the word.")
        return Group("any", _dedupe(leaves))

    def organ_pairing(token: str, organ_node: Node, head_node: Node) -> tuple[list[Leaf], bool]:
        """Other printings of an organ word next to another part of the query: 'carcinoma of the cervix' is mostly
        printed 'cervical cancer', 'kidney stone' as 'renal calculus', 'chest trauma' as 'thoracic trauma'. The
        adjective must sit right at the other word (a neck node is also 'cervical'). Returns the leaves and
        whether the other part names a disease."""
        token = us_spelling(token)
        partners = _ORGAN_NOUNS.get(token) or _ORGAN_NOUNS.get(singular_key(token)) or ()
        typed_adjective = False
        if not partners and token in _ORGAN_ADJECTIVES:
            partners, typed_adjective = _ORGAN_ADJECTIVES[token], True
        # the organ's other adjectives count even where the book never prints the noun itself
        siblings = [
            adj for noun in partners for adj in _ORGAN_NOUNS.get(noun, ()) if adj != token and (lex is None or lex.has(adj))
        ] if typed_adjective else []
        partners = tuple(w for w in partners if lex is None or lex.has(w))
        disease = _names_disease(head_node)
        if not (partners or siblings) or (typed_adjective and not disease):
            return [], disease
        # (word, is it an adjective): an adjective sits right at the other word, a noun may have 'of the' between
        if typed_adjective:
            words = [(token, True)] + [(noun, False) for noun in partners] + [(adj, True) for adj in dict.fromkeys(siblings)]
            typed_words = {token}
        else:
            typed_words = {lf.tokens[0] for lf in _head_alternates(organ_node)[:3] if len(lf.tokens) == 1} or {token}
            words = ([(w, False) for w in sorted(typed_words, key=len)] if disease else []) + [(adj, True) for adj in partners]
        near: list[Leaf] = []
        for word, is_adjective in words:
            for alt in _head_alternates(head_node, lex):
                gap = len(alt.tokens) + (1 if is_adjective else 2)
                leaf = Leaf(
                    (word, *alt.tokens), prefix=alt.prefix, display=f"{word} {alt.display}",
                    kind="typed" if (word in typed_words and alt.kind == "typed") else "alias", near=gap, near_wide=gap + _NEARBY_EXTRA,
                    any_order=True,
                )
                if printed is None or printed(leaf.fts(TERM)):
                    near.append(leaf)
        return _dedupe(near), disease

    def long_form_slot(i: int, length: int, key: str) -> Node:
        seg = tuple(toks[i : i + length])
        typed = " ".join(cased[i : i + length]).lower()
        leaves = _phrase_leaves(seg, typed, "typed", lex, phrase_exists)
        # the same term with a nested term printed the other way ('CT angiography' for 'computed tomography
        # angiography'), also for the other names the term goes by ('coronary CTA' -> 'coronary CT angiography')
        alt_seqs = printed_variants(seg) if length >= 2 else []
        for attempt in range(3):
            keys = list(dict.fromkeys([key, *(phrase_key(v) for v in alt_seqs)]))
            group_ids = list(dict.fromkeys(gi for k in keys for gi in _BY_LONG.get(k, [])))
            members = [m.tokens for gi in group_ids for m in _GROUPS[gi] if not m.is_acronym]
            more = [v for seq in members[:6] for v in printed_variants(seq)[:4] if v != seg and v not in alt_seqs and v not in members]
            if not more or attempt == 2:
                break
            alt_seqs.extend(list(dict.fromkeys(more))[:_MAX_VARIANTS])
        concept_keys = set(keys) | {m.key for gi in group_ids for m in _GROUPS[gi] if not m.is_acronym}
        long_seqs = [seg, *alt_seqs, *members]
        leaves.extend(curated_alternates(group_ids, key, concept_keys, long_seqs, True))
        acronyms = {m.key for gi in group_ids for m in _GROUPS[gi] if m.is_acronym}
        if lex is not None:
            for ck in sorted(concept_keys):
                for acr_key in lex.long_forms.get(ck, ()):
                    if acr_key not in acronyms:
                        acronyms.add(acr_key)
                        leaves.append(
                            note_guard(_alias_acronym_leaf(acr_key, _printed(acr_key, lex), concept_keys, long_seqs, lex, phrase_chapters, True))
                        )
            leaves.extend(note_guard(lf) for lf in _weak_alias_leaves(concept_keys, long_seqs, acronyms, lex))
        apart: Node | None = None
        if length >= 2:
            # 'diethyl stilbestrol' is also printed joined
            if length == 2 and lex is not None and len(seg[0] + seg[1]) >= 6 and lex.has(seg[0] + seg[1]):
                leaves.extend(_word_leaves(seg[0] + seg[1], "compound", lex, None))
            # The term read as its separate parts, each with its own other names. Two parts next to each other
            # get the organ's other word ('colorectal cancer' is also 'rectal carcinoma'); all parts somewhere in
            # the same block are listed separately as "words apart".
            noted = len(notes)
            parts = segment(i, i + length, length - 1, False)
            del notes[noted:]
            if length == 2 and len(parts) == 2:
                for own, other in ((0, 1), (1, 0)):
                    near, _disease = organ_pairing(seg[own], parts[own], parts[other])
                    if near:
                        leaves.extend(near)
                        break
            if len(parts) >= 2:
                apart = Group("all", parts)
        for v in alt_seqs:
            leaves.extend(_phrase_leaves(v, " ".join(v), "alias", lex, phrase_exists))
        if lex is not None:
            # the same term printed slightly differently ('computerized tomography' for 'computed tomography')
            for acr_key in sorted(acronyms):
                for sense in lex.acronyms.get(acr_key, ()):
                    if sense.key not in concept_keys and any(_same_term(sense.tokens, seq) for seq in long_seqs):
                        leaves.extend(_phrase_leaves(sense.tokens, sense.display, "alias", lex, phrase_exists))
        return Group("any", _dedupe(leaves), apart=apart)

    def weak_long_forms(tok: str, shown: str | None = None) -> list[Leaf]:
        """What an acronym stands for when the book says so only once, in a way that cannot be checked: spelled
        out too, unless the term is a common one ('UT' for uterus in one figure legend would add every uterus,
        'AOL' read as 'anterior oblique' every oblique projection). Then the reader is told instead (`shown` is
        the acronym as typed)."""
        out: list[Leaf] = []
        if lex is None or phrase_chapters is None:
            return out
        for sense in lex.weak_acronyms.get(tok, ()):
            if len(phrase_chapters(sense.tokens)) <= _ONCE_DEFINED_CHAPTERS:
                out.extend(_phrase_leaves(sense.tokens, sense.display, "alias", lex, phrase_exists))
            elif shown:
                notes.append(
                    f"{shown} is printed once in Sutton as short for '{sense.display}'. "
                    f"Only the abbreviation is searched here; type '{sense.display}' for the term itself."
                )
        return out

    def plain_slot(i: int) -> Node:
        tok, typed = toks[i], cased[i]
        typed_caps = len(typed) >= 2 and typed.isupper() and any(c.isalpha() for c in typed)
        if lex is not None and tok in lex.vocab and 2 <= len(tok) <= 10:
            share = lex.printed_as_acronym(tok)
            acronym: Leaf | None = None
            if typed_caps and share >= 0.5:
                acronym = note_guard(
                    Leaf((tok,), prefix=False, display=typed, kind="acronym", guard=True, printings=_known_printings(tok, lex))
                )
            elif not typed_caps and len(tok) >= 4 and share >= 0.9:
                acronym = Leaf((tok,), prefix=False, display=tok.upper(), kind="acronym")
            if acronym is not None:
                spelled_out = weak_long_forms(tok, typed if typed_caps else None)
                return Group("any", _dedupe([acronym, *spelled_out])) if spelled_out else acronym
        leaves = _word_leaves(tok, "typed", lex, phrase_exists)
        if lex is not None:
            leaves.extend(note_guard(lf) for lf in _weak_alias_leaves({phrase_key((tok,))}, [(tok,)], set(), lex))
            leaves.extend(weak_long_forms(tok))
        return Group("any", _dedupe(leaves))

    def word_with_alias_slot(i: int, acr_key: str) -> Node:
        """A lowercase word that is also a book acronym ('lip', 'pad'): keep the word, add the acronym's long forms."""
        leaves = _word_leaves(toks[i], "typed", lex, phrase_exists)
        group_ids = _BY_ACRONYM.get(acr_key, [])
        senses = lex.acronyms.get(acr_key, ()) if lex else ()
        for gi in group_ids:
            for m in _GROUPS[gi]:
                if not m.is_acronym:
                    leaves.extend(_phrase_leaves(m.tokens, m.text, "alias", lex, phrase_exists))
        for sense in senses[:4]:
            leaves.extend(_phrase_leaves(sense.tokens, sense.display, "alias", lex, phrase_exists))
        shown = _printed(acr_key, lex)
        notes.append(f"Showing every sense of '{toks[i]}'. Type {shown} in capitals for the acronym only.")
        return Group("any", _dedupe(leaves))

    word_index: dict[int, int] = {}  # slot -> token, for every slot that stands for one typed word

    def segment(lo: int, hi: int, max_len: int, top: bool) -> list[Node]:
        """Read toks[lo:hi] as terms of at most `max_len` words, longest first. For the whole query (`top`) it
        also records which slots are single typed words."""
        out: list[Node] = []
        plain_at: dict[int, int] = {}
        word_at: dict[int, int] = {}
        i = lo
        while i < hi:
            matched = False
            for length in range(min(max_len, hi - i), 0, -1):
                seg = toks[i : i + length]
                raw_key = " ".join(seg)
                acr_key = raw_key
                if length == 1 and raw_key not in _BY_ACRONYM and not (lex and raw_key in lex.acronyms):
                    if re.fullmatch(r"[A-Z0-9]{2,}s", cased[i]):
                        acr_key = raw_key[:-1]
                is_acr = acr_key in _BY_ACRONYM or bool(lex and acr_key in lex.acronyms)
                long_key = phrase_key(seg)
                is_long = known_long(long_key)
                if length >= 2:
                    if not is_long and not is_acr:
                        # a term the book defines only once is still a term; so is 'magnetic resonance
                        # venography' when the book defines 'MR venography'
                        is_long = bool(lex and long_key in lex.weak_long_forms) or any(
                            known_long(phrase_key(v)) for v in variants(tuple(seg))
                        )
                    if is_long:
                        out.append(long_form_slot(i, length, long_key))
                    elif is_acr:
                        out.append(acronym_slot(i, length, acr_key))
                    else:
                        continue
                else:
                    if is_acr and as_acronym(i):
                        out.append(acronym_slot(i, 1, acr_key))
                    elif is_long:
                        word_at[len(out)] = i
                        out.append(long_form_slot(i, 1, long_key))
                    elif is_acr and not (toks[i] in STOPWORDS and content_count > 1):
                        word_at[len(out)] = i
                        out.append(word_with_alias_slot(i, acr_key))
                    else:
                        continue
                i += length
                matched = True
                break
            if matched:
                continue
            if toks[i] in STOPWORDS and not cased[i].isupper() and content_count > 0 and n > 1:
                i += 1
                continue
            if cased[i] == "s" and i > 0 and n > 1:
                # possessive ("Paget's disease" is also printed "Paget disease"): the 's' is not a word to require
                i += 1
                continue
            if toks[i] in QUERY_FILLER_WORDS and topic_count >= 1 and n >= 3:
                # 'what causes hemoptysis', 'describe pneumothorax': the question word is not part of the topic
                i += 1
                continue
            plain_at[len(out)] = i
            word_at[len(out)] = i
            out.append(plain_slot(i))
            i += 1

        # 'gall bladder' typed as two words is also printed joined ('gallbladder'): accept either
        if lex is not None and len(plain_at) >= 2:
            merged: list[Node] = []
            merged_words: dict[int, int] = {}
            k = 0
            while k < len(out):
                if k in plain_at and (k + 1) in plain_at and plain_at[k + 1] == plain_at[k] + 1:
                    closed = toks[plain_at[k]] + toks[plain_at[k + 1]]
                    if len(closed) >= 6 and lex.has(closed):
                        joined = _word_leaves(closed, "compound", lex, None)
                        merged.append(Group("any", [Group("all", [out[k], out[k + 1]]), *_dedupe(joined)]))
                        k += 2
                        continue
                if k in word_at:
                    merged_words[len(merged)] = word_at[k]
                merged.append(out[k])
                k += 1
            out, word_at = merged, merged_words
        if top:
            word_index.update(word_at)
        return out

    slots = segment(0, n, _MAX_NGRAM, True)

    # An organ word next to another part of the query is mostly printed the other way ('cervical cancer' for
    # 'carcinoma of the cervix'): accept that printing too.
    k = 0
    while k < len(slots) and len(slots) >= 2:
        before = k - 1 if k > 0 else None
        after = k + 1 if k + 1 < len(slots) else None
        head = after if after is not None else before
        if before is not None and after is not None and _names_disease(slots[before]) and not _names_disease(slots[after]):
            head = before
        if k in word_index and head is not None:
            near, disease = organ_pairing(toks[word_index[k]], slots[k], slots[head])
            if near:
                lo, hi = min(k, head), max(k, head)
                both = Group("all", [slots[lo], slots[hi]])
                if disease:
                    # 'lung cancer', 'cervical cancer', 'kidney stone': the organ at the disease word. Both words
                    # merely somewhere in one passage is mostly another topic (a metastasis, a neck node), so
                    # that only counts as "words apart".
                    slots[lo : hi + 1] = [Group("any", near, apart=both)]
                else:
                    slots[lo : hi + 1] = [Group("any", [both, *near])]
                word_index = {(idx if idx < lo else idx - 1): tok for idx, tok in word_index.items() if idx not in (lo, hi)}
                k = lo + 1
                continue
        k += 1

    if not slots:
        slots = [Leaf(toks, prefix=False, display=cleaned, kind="typed")]
    return SearchPlan(cleaned, False, slots, notes=tuple(dict.fromkeys(notes)), highlight_skip=frozenset(highlight_skip))
