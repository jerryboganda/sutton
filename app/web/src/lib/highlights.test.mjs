import assert from "node:assert/strict";
import {
  cardTermsState,
  countSourceTerms,
  describeTermBlocks,
  describeUnprinted,
  findQuoteRanges,
  findTermRanges,
  loadedMarks,
  marksMatcher,
  shortTableName,
  splitTextWithHighlights,
  splitTextWithMarks,
  summarizeCardTerms,
  trimSelection,
} from "./highlights.ts";
import {
  chapterIdOf,
  EARLIER_QUEUE_MAX,
  hasQueueProgress,
  isSourceOnlyMatch,
  matchIntentStep,
  parseStoredSession,
  patchQueueItem,
  pushEarlierQueue,
  queueMasteredCount,
  resolveCardOpen,
  resolveCardSearch,
  serializeSession,
  stepQueueState,
  termOrigin,
  wantsFirstCard,
  withProgressOverrides,
} from "./queue.ts";
import {
  checkedCardList,
  dossierFileName,
  groupLooseMatches,
  insertAhead,
  daysToExam,
  inviteCountLabel,
  loadAllPages,
  mergeById,
  scopeLabel,
  tableCellImageAlt,
} from "./format.ts";
import {
  buildFsrsParams,
  buildSearchParams,
  buildToacsNextBody,
  fsrsScopeKey,
  hasAnyFsrsFilter,
  reloadsFsrsOnRevisit,
  removeFromDeck,
  restoreToDeck,
  termMarksPath,
} from "./requests.ts";
import { formatApiDetail } from "./api.ts";
import { tabWrapTarget } from "./focus.ts";

const text = "All patients with eGFR >=30 receive contrast safely; <30 needs hydration.";
const h1 = { highlight_id: 1, start_offset: 18, end_offset: 27, quote_text: "eGFR >=30", color: "cyan" };
const h2 = { highlight_id: 2, start_offset: 99, end_offset: 120, quote_text: "<30 needs hydration", color: "rose" };
const hOver = { highlight_id: 3, start_offset: 20, end_offset: 35, quote_text: "FR >=30 receive", color: "amber" };
const segs = splitTextWithHighlights(text, [h2, h1, hOver]);
assert.equal(segs.map((s) => s.text).join(""), text);
assert.equal(segs.filter((s) => s.highlight).length, 3);
assert.equal(segs[1].highlight.highlight_id, 1);
assert.equal(segs[2].highlight.highlight_id, 3);
assert.equal(segs[4].highlight.highlight_id, 2);

// ---- Search-term marks: the ranges the search itself found, looked up by the exact text ----

// The server sends, per text of the item, the ranges of its matches. One range is one occurrence, also when the
// term is printed with a word in between: nothing is matched a second time in the browser.
const t1 = "CT pulmonary angiography shows PE; stenosis of the aortic valve.";
const mm = marksMatcher({
  [t1]: [
    [0, 24],
    [31, 33],
  ],
  VSDs: [[0, 4]],
});
assert.deepEqual(
  findTermRanges(t1, mm).map((r) => t1.slice(r.start, r.end)),
  ["CT pulmonary angiography", "PE"]
);
assert.deepEqual(findTermRanges("VSDs", mm), [{ start: 0, end: 4 }]);
// A text that is not a key has no ranges. The lookup is by the exact string: "present" is never PRES, and a
// trimmed, joined or re-wrapped copy of a text is a different text.
assert.deepEqual(findTermRanges("PRES is present in us all.", mm), []);
assert.deepEqual(findTermRanges(`${t1} `, mm), []);
assert.deepEqual(findTermRanges(t1.toLowerCase(), mm), []);
assert.deepEqual(findTermRanges("", mm), []);
assert.deepEqual(findTermRanges(t1, null), []);
// The same text always gets the same array, so memoized text components do not re-render.
assert.equal(findTermRanges(t1, mm), findTermRanges(t1, mm));
// An answer without marks is still a matcher: the search is known, it just prints nothing here.
assert.notEqual(marksMatcher({}), null);
assert.deepEqual(findTermRanges(t1, marksMatcher({})), []);
assert.deepEqual(findTermRanges(t1, marksMatcher(null)), []);
// Offsets are UTF-16 code units, as JS strings count: a character outside the basic plane counts as two.
const astral = "\u{1F600} PE again";
assert.equal(astral.slice(3, 5), "PE");
assert.deepEqual(findTermRanges(astral, marksMatcher({ [astral]: [[3, 5]] })), [{ start: 3, end: 5 }]);
// Ranges are used as sent. What cannot be a range of the text is dropped, and they are kept sorted and apart.
const unsound = marksMatcher({ abcdef: [[4, 6], [0, 2], [1, 3], [5, 9], [3, 3], [-1, 2], ["x", 2], [2.5, 4], "no"] });
assert.deepEqual(findTermRanges("abcdef", unsound), [
  { start: 0, end: 2 },
  { start: 4, end: 6 },
]);
assert.deepEqual(findTermRanges("abcdef", marksMatcher({ abcdef: "not a list" })), []);

// Provenance quotes: all occurrences, case-insensitive, quotes under 8 characters ignored.
assert.equal(findQuoteRanges("Ground glass. GROUND GLASS. ground glass.", ["ground glass", "glass"]).length, 3);

// F12/F21: user highlight, provenance quote and term hits coexist without losing or duplicating text,
// including a term hit that straddles the end of a user highlight.
const para = "Tree-in-bud nodules on HRCT suggest endobronchial spread of TB.";
const paraMarks = marksMatcher({
  [para]: [
    [8, 22],
    [23, 27],
    [60, 62],
  ],
});
assert.deepEqual(
  findTermRanges(para, paraMarks).map((r) => para.slice(r.start, r.end)),
  ["bud nodules on", "HRCT", "TB"]
);
const userHl = { highlight_id: 9, start_offset: 0, end_offset: 19, quote_text: "Tree-in-bud nodules", color: "amber" };
const marked = splitTextWithMarks(para, [userHl], findTermRanges(para, paraMarks), findQuoteRanges(para, ["endobronchial spread", "short"]));
assert.equal(marked.map((s) => s.text).join(""), para);
assert.deepEqual(marked.filter((s) => s.hit).map((s) => s.text), ["bud nodules", " on", "HRCT", "TB"]);
assert.deepEqual(marked.filter((s) => s.highlight).map((s) => s.text), ["Tree-in-", "bud nodules"]);
assert.deepEqual(marked.filter((s) => s.quoted).map((s) => s.text), ["endobronchial spread"]);
assert.equal(splitTextWithMarks(para, [], [], []).length, 1);

// ---- F03/F08/F13: topic queue state ----

const mk = (id, extra = {}) => ({ card_id: id, chapter_id: id.split("_P")[0], volume: 1, tier: 1, topic_title: id, ...extra });
const q0 = {
  title: "HRCT",
  query: "HRCT",
  index: 1,
  items: [mk("V1_Ch05_P001"), mk("V1_Ch05_P002", { mastered: true }), mk("V2_Ch60_P004")],
};

// F03: chapter membership is an exact id, never a string prefix (V1_Ch10 is not V1_Ch1).
assert.equal(chapterIdOf("V2_Ch100_P004"), "V2_Ch100");
assert.notEqual(chapterIdOf("V1_Ch10_P001"), "V1_Ch1");

// F03: a chapter list opens its first card only when that chapter itself was chosen and nothing else was opened
// since. A late list for the old chapter must not replace a card opened from a hit in the meantime.
const choseCh18 = { chapterId: "V1_Ch18", selected: "V1_Ch05_P001" };
assert.equal(wantsFirstCard(choseCh18, "V1_Ch18", "V1_Ch05_P001", false, 80), true);
assert.equal(wantsFirstCard(choseCh18, "V1_Ch18", "V2_Ch60_P052", false, 80), false);
assert.equal(wantsFirstCard(null, "V1_Ch18", "V2_Ch60_P052", false, 80), false);
assert.equal(wantsFirstCard(choseCh18, "V2_Ch60", "V1_Ch05_P001", false, 70), false);
// A running queue keeps its card, and an empty chapter has no first card.
assert.equal(wantsFirstCard(choseCh18, "V1_Ch18", "V1_Ch05_P001", true, 80), false);
assert.equal(wantsFirstCard(choseCh18, "V1_Ch18", "V1_Ch05_P001", false, 0), false);
// Cold start: nothing selected when the first chapter is chosen.
assert.equal(wantsFirstCard({ chapterId: "V1_Ch05", selected: null }, "V1_Ch05", null, false, 4), true);

// F13: opening a non-member card pauses the queue and keeps its position; a member card jumps to it.
const pausedQ = resolveCardOpen(q0, "V2_Ch91_P007");
assert.equal(pausedQ.paused, true);
assert.equal(pausedQ.index, 1);
assert.equal(pausedQ.items.length, 3);
const jumped = resolveCardOpen(q0, "V2_Ch60_P004");
assert.equal(jumped.index, 2);
assert.ok(!jumped.paused);
assert.equal(resolveCardOpen(pausedQ, "V1_Ch05_P001"), pausedQ);
assert.equal(resolveCardOpen(null, "V1_Ch05_P001"), null);

// Stepping never leaves the queue bounds and never moves a paused queue.
assert.equal(stepQueueState(q0, 1).index, 2);
assert.equal(stepQueueState({ ...q0, index: 2 }, 1), null);
assert.equal(stepQueueState({ ...q0, index: 0 }, -1), null);
assert.equal(stepQueueState(pausedQ, 1), null);

// F08: a progress patch changes only that item and never the position; a no-op patch keeps identity.
const patchedQ = patchQueueItem({ ...q0, index: 2 }, "V1_Ch05_P001", { mastered: true });
assert.equal(patchedQ.index, 2);
assert.equal(patchedQ.items[0].mastered, true);
assert.equal(queueMasteredCount(patchedQ), 2);
assert.equal(patchQueueItem(q0, "V1_Ch05_P002", { mastered: true }), q0);
assert.equal(patchQueueItem(q0, "V9_Ch99_P999", { mastered: true }), q0);

// F13: the queue survives a reload, but only for the same user, and never from a corrupt blob.
const blob = serializeSession({
  userId: 7,
  selectedCardId: "V1_Ch05_P002",
  queue: { ...q0, items: q0.items.map((i) => ({ ...i, snippet_text: "x".repeat(50), chapter_title: "T" })) },
  previousQueues: [],
});
assert.ok(!blob.includes("snippet_text"));
const restored = parseStoredSession(blob, 7);
assert.equal(restored.queue.index, 1);
assert.equal(restored.queue.items.length, 3);
assert.equal(restored.queue.items[1].mastered, true);
assert.equal(restored.selectedCardId, "V1_Ch05_P002");
assert.equal(parseStoredSession(blob, 8), null);
assert.equal(parseStoredSession("{bad json", 7), null);
assert.equal(parseStoredSession(null, 7), null);
assert.equal(
  parseStoredSession(JSON.stringify({ userId: 7, queue: { title: "x", index: 99, items: [mk("V1_Ch05_P001")] } }), 7).queue.index,
  0
);
assert.equal(
  parseStoredSession(JSON.stringify({ userId: 7, queue: { title: "x", index: 0, items: [{ nope: 1 }] } }), 7).queue,
  null
);

// F11: "Matched in Verbatim Source" = matched through source prose and not through the card text.
assert.equal(isSourceOnlyMatch({ match_sources: ["source_prose", "figure"] }), true);
assert.equal(isSourceOnlyMatch({ match_sources: ["card", "source_prose"] }), false);
assert.equal(isSourceOnlyMatch({}), false);

// ---- F10/F17/F22: names and deck helpers ----

assert.equal(scopeLabel({ query: " HRCT ", volume: "1", tier: "1" }), "HRCT - Vol 1 - T1");
assert.equal(scopeLabel({ query: "PE", chapterId: "V1_Ch18", exact: true }), "PE - V1_Ch18 - Exact");
assert.equal(scopeLabel({ query: "PE" }), "PE");
assert.equal(dossierFileName("HRCT - Vol 1 - T1"), "sutton-hrct-vol-1-t1-dossier.md");
assert.equal(dossierFileName("???"), "sutton-topic-dossier.md");

// F01: appended pages never duplicate rows (stable React keys, honest "n of N").
const mergedPage = mergeById([{ id: "a" }, { id: "b" }], [{ id: "b" }, { id: "c" }], (x) => x.id);
assert.deepEqual(mergedPage.items.map((x) => x.id), ["a", "b", "c"]);
assert.equal(mergedPage.added, 1);

// F22: a missed card is re-queued 3 cards ahead, including in a one-card cram deck.
assert.deepEqual(insertAhead(["a"], 0, "a"), ["a", "a"]);
assert.deepEqual(insertAhead(["a", "b", "c", "d", "e", "f"], 1, "b"), ["a", "b", "c", "d", "e", "b", "f"]);

// ---- F09/F16/F23/F24: request builders ----

const sp = buildSearchParams(
  { query: " HRCT ", exact: true, volume: "1", tier: "2", chapterId: "V1_Ch18", sort: "book_order" },
  { scope: "chunks", offset: 50, limit: 100 }
);
assert.equal(sp.get("q"), "HRCT");
assert.equal(sp.get("exact"), "true");
assert.equal(sp.get("volume"), "1");
assert.equal(sp.get("tier"), "2");
assert.equal(sp.get("chapter_id"), "V1_Ch18");
assert.equal(sp.get("sort"), "book_order");
assert.equal(sp.get("scope"), "chunks");
assert.equal(sp.get("offset"), "50");
assert.equal(sp.get("limit"), "100");
const spPlain = buildSearchParams({ query: "PE", exact: false, volume: "", tier: "", chapterId: "", sort: "relevance" });
assert.equal(spPlain.has("volume"), false);
assert.equal(spPlain.has("chapter_id"), false);
assert.equal(spPlain.has("scope"), false);

const toacsFilters = {
  tier: 1,
  volume: null,
  chapterId: "",
  query: " ",
  exact: false,
  studySetId: "",
  folderId: "",
  bookmarkedOnly: false,
  imagesOnly: false,
};
const body1 = buildToacsNextBody(toacsFilters, { seenIds: ["A", "B"], currentCardId: "B", reset: false });
assert.equal(body1.images_only, false);
assert.deepEqual(body1.exclude_ids, ["A", "B"]);
assert.equal(body1.exclude_card_id, "B");
assert.equal(body1.tier, 1);
assert.ok(!("q" in body1));
assert.ok(!("volume" in body1));
const body2 = buildToacsNextBody(
  { ...toacsFilters, tier: null, volume: 2, imagesOnly: true, query: "HRCT", studySetId: "4", chapterId: "V2_Ch60" },
  { seenIds: ["A"], currentCardId: "A", reset: true }
);
assert.deepEqual(body2.exclude_ids, []);
assert.ok(!("exclude_card_id" in body2));
assert.equal(body2.images_only, true);
assert.equal(body2.q, "HRCT");
assert.equal(body2.study_set_id, 4);
assert.equal(body2.volume, 2);
assert.equal(body2.chapter_id, "V2_Ch60");
assert.ok(!("tier" in body2));

// ---- F06: API error text ----

assert.equal(
  formatApiDetail([{ loc: ["query", "q"], msg: "String should have at most 200 characters", type: "string_too_long" }]),
  "q: String should have at most 200 characters"
);
assert.equal(formatApiDetail("Study set not found."), "Study set not found.");
assert.ok(!String(formatApiDetail({ msg: "boom" })).includes("[object Object]"));
assert.equal(formatApiDetail(undefined), null);

// ---- Looser mentions: the words of a multi-word term, but not the term itself ----

// Opened from the looser mentions the item is asked for with loose=true: the server then also sends each single
// word of the term as its own range. The reader marks exactly these ranges and adds none of its own.
const t4 = "Septic emboli reach the pulmonary arteries.";
const looseMarks = marksMatcher({
  [t4]: [
    [7, 13],
    [24, 33],
  ],
});
assert.deepEqual(
  findTermRanges(t4, looseMarks).map((r) => t4.slice(r.start, r.end)),
  ["emboli", "pulmonary"]
);
// The same sentence in a strict answer has no marks: "Aortopulmonary" or "embolization" are never lit up here.
assert.deepEqual(findTermRanges("Aortopulmonary collaterals; coil embolization.", looseMarks), []);

// Nearby first, then apart, then acronym-only mentions (L1); server order kept inside a group. A closeness this
// client does not know gets a group of its own: it is listed, never dropped and never filed under another kind.
const lm = (id, closeness) => ({ card_id: id, closeness });
const ids = (rows) => rows.map((x) => x.card_id);
const g1 = groupLooseMatches(
  [lm("a", "apart"), lm("b", "nearby"), lm("c", "weird"), lm("d", "nearby"), lm("e", "other_sense"), lm("f", undefined), lm("g", "apart")],
  { term: 9, nearby: 2, apart: 2, other_sense: 1 }
);
assert.deepEqual(ids(g1.nearby), ["b", "d"]);
assert.deepEqual(ids(g1.apart), ["a", "g"]);
assert.deepEqual(ids(g1.otherSense), ["e"]);
assert.deepEqual(ids(g1.other), ["c", "f"]);
assert.equal(g1.total, 7);
assert.equal(g1.unlisted, 0);

// An older backend sends neither field: an empty section, not a crash.
const g0 = groupLooseMatches(undefined, undefined);
assert.equal(g0.total, 0);
assert.deepEqual(g0.nearby, []);
assert.deepEqual(g0.apart, []);
assert.deepEqual(g0.otherSense, []);
assert.deepEqual(g0.other, []);
assert.equal(groupLooseMatches(null, { term: 3 }).total, 0);

// Mentions the server counted but did not list are reported, so a short list is never shown as complete.
const g2 = groupLooseMatches([lm("a", "nearby")], { term: 5, nearby: 3, apart: 4 });
assert.equal(g2.nearbyTotal, 3);
assert.equal(g2.apartTotal, 4);
assert.equal(g2.total, 7);
assert.equal(g2.unlisted, 6);
// A stale or missing summary never undercounts the rows that are listed.
const g3 = groupLooseMatches([lm("a", "nearby"), lm("b", "apart")], { term: 1, nearby: 0, apart: 0 });
assert.equal(g3.total, 2);
assert.equal(g3.unlisted, 0);

// L1: acronym-only mentions are part of the looser total everywhere it is shown, and a count without rows is
// reported as not listed.
const g4 = groupLooseMatches([lm("a", "nearby")], { term: 5, nearby: 1, apart: 0, other_sense: 3 });
assert.equal(g4.otherSenseTotal, 3);
assert.equal(g4.total, 4);
assert.equal(g4.unlisted, 3);
// A backend from before L1 has no other_sense count: the rows it lists still count, and nothing becomes NaN.
const g5 = groupLooseMatches([lm("a", "other_sense"), lm("b", "other_sense")], { term: 1, nearby: 0, apart: 0 });
assert.equal(g5.otherSenseTotal, 2);
assert.equal(g5.total, 2);
assert.equal(g5.unlisted, 0);
// A kind this client does not know is counted by its rows, or by the server's own count for that kind if larger.
const g6 = groupLooseMatches([lm("a", "far"), lm("b", "odd")], { term: 1, nearby: 0, apart: 0, other_sense: 0, far: 3 });
assert.deepEqual(ids(g6.other), ["a", "b"]);
assert.equal(g6.otherTotal, 4);
assert.equal(g6.total, 4);
assert.equal(g6.unlisted, 2);

// A card opened from a hit keeps its own search even when it belongs to the running queue: a looser mention is
// asked for with loose=true, which the queue's strict search is not.
const ctxSearch = { cardId: "V1_Ch05_P002", query: "pulmonary embolism", exact: false, loose: true };
const qSearch = { ...q0, query: " HRCT ", exact: true };
assert.deepEqual(resolveCardSearch("V1_Ch05_P002", ctxSearch, qSearch, true), {
  search: { query: "pulmonary embolism", exact: false, loose: true },
  fromQueue: false,
});
// The context belongs to that one card: the next queue card is marked by the queue's search again, never loose.
assert.deepEqual(resolveCardSearch("V2_Ch60_P004", ctxSearch, qSearch, true), {
  search: { query: "HRCT", exact: true, loose: false },
  fromQueue: true,
});
// No query is known outside the queue, in a queue without a query, or for an empty one: no marks, no summary line.
assert.deepEqual(resolveCardSearch("V9_Ch01_P001", null, qSearch, false), { search: null, fromQueue: false });
assert.deepEqual(resolveCardSearch("V1_Ch05_P001", null, { ...q0, query: undefined }, true), { search: null, fromQueue: false });
assert.deepEqual(resolveCardSearch("V1_Ch05_P001", null, { ...q0, query: "   " }, true), { search: null, fromQueue: false });
assert.deepEqual(resolveCardSearch("V9_Ch01_P001", { cardId: "V9_Ch01_P001", query: " ", exact: false, loose: false }, null, false), {
  search: null,
  fromQueue: false,
});
assert.deepEqual(resolveCardSearch(null, ctxSearch, qSearch, false), { search: null, fromQueue: false });
// The title of a queue that was never a search (a linked entity, say) can be longer than the search accepts:
// it is not asked, instead of failing on every card of the queue.
const longQuery = "x".repeat(201);
assert.deepEqual(resolveCardSearch("V1_Ch05_P001", null, { ...q0, query: longQuery }, true, 200), { search: null, fromQueue: false });
assert.equal(resolveCardSearch("V1_Ch05_P001", null, { ...q0, query: longQuery.slice(1) }, true, 200).search.query.length, 200);
assert.deepEqual(resolveCardSearch("V1_Ch05_P002", { ...ctxSearch, query: longQuery }, qSearch, true, 200), {
  search: { query: "HRCT", exact: true, loose: false },
  fromQueue: true,
});
// A snapshot written before this round may still carry term lists: they are ignored, the queue itself restores.
const oldTermsBlob = JSON.stringify({ userId: 7, selectedCardId: null, queue: { ...q0, highlightTerms: ["HRCT"], termsFallback: true } });
const restoredOld = parseStoredSession(oldTermsBlob, 7).queue;
assert.equal(restoredOld.query, "HRCT");
assert.equal("highlightTerms" in restoredOld, false);
assert.equal("termsFallback" in restoredOld, false);

// ---- Second review ----

// U1: a selection that starts or ends with a space is stored trimmed, with its offsets moved to match.
assert.deepEqual(trimSelection(" nodules", 43), { quoteText: "nodules", startOffset: 44, endOffset: 51 });
assert.deepEqual(trimSelection("nodules  ", 44), { quoteText: "nodules", startOffset: 44, endOffset: 51 });
assert.deepEqual(trimSelection("nodules", 44), { quoteText: "nodules", startOffset: 44, endOffset: 51 });
assert.equal(trimSelection("  \n ", 9).quoteText, "");

// U1: a mark already saved with the offsets of the untrimmed selection is drawn on the occurrence nearest to
// its stored start, not on the first occurrence of the same words in that paragraph.
const dup = "Nodules are small. Larger nodules cavitate; nodules calcify.";
const startOfMark = (segments) => {
  let at = 0;
  for (const s of segments) {
    if (s.highlight) return at;
    at += s.text.length;
  }
  return -1;
};
assert.equal(dup.indexOf("nodules"), 26);
const leadingSpace = { highlight_id: 11, start_offset: 43, end_offset: 51, quote_text: "nodules", color: "amber" };
assert.equal(startOfMark(splitTextWithHighlights(dup, [leadingSpace])), 44);
const trailingSpace = { highlight_id: 12, start_offset: 44, end_offset: 52, quote_text: "nodules", color: "amber" };
assert.equal(startOfMark(splitTextWithHighlights(dup, [trailingSpace])), 44);
assert.equal(splitTextWithHighlights(dup, [leadingSpace]).map((s) => s.text).join(""), dup);
// A quote that is not in the text is still skipped, and exact offsets still win.
assert.equal(startOfMark(splitTextWithHighlights(dup, [{ ...leadingSpace, quote_text: "absent words" }])), -1);
assert.equal(startOfMark(splitTextWithHighlights(dup, [{ ...leadingSpace, start_offset: 26, end_offset: 33 }])), 26);

// R02: a queue starts with the server flags corrected by what was changed since that list was fetched.
const staleItems = [mk("V1_Ch05_P001"), mk("V1_Ch05_P002", { mastered: true }), mk("V2_Ch60_P004", { bookmarked: true })];
const freshItems = withProgressOverrides(staleItems, {
  V1_Ch05_P001: { mastered: true, bookmarked: false },
  V1_Ch05_P002: { mastered: false, bookmarked: true },
});
assert.deepEqual(
  freshItems.map((i) => [!!i.mastered, !!i.bookmarked]),
  [
    [true, false],
    [false, true],
    [false, true],
  ]
);
assert.equal(queueMasteredCount({ title: "x", index: 0, items: freshItems }), 1);
assert.equal(freshItems[2], staleItems[2]);
assert.equal(withProgressOverrides(staleItems, {}), staleItems);
assert.equal(withProgressOverrides(staleItems, { V9_Ch99_P999: { mastered: true, bookmarked: true } }), staleItems);

// R11: a replaced queue goes on top of a short stack, and the same queue is never listed twice.
const qa = (title, index = 0) => ({ title, query: title, index, items: [mk("V1_Ch05_P001"), mk("V1_Ch05_P002"), mk("V2_Ch60_P004")] });
let stack = pushEarlierQueue([], qa("A", 2));
stack = pushEarlierQueue(stack.stack, qa("B", 1));
assert.deepEqual(stack.stack.map((q) => q.title), ["B", "A"]);
assert.equal(stack.dropped, null);
stack = pushEarlierQueue(stack.stack, qa("A", 0));
assert.deepEqual(stack.stack.map((q) => `${q.title}@${q.index}`), ["A@0", "B@1"]);
// Over the limit a queue without progress goes first; one with progress is handed back so the user can be told.
let full = { stack: [], dropped: null };
for (const [title, index] of [["Q1", 2], ["Q2", 0], ["Q3", 2], ["Q4", 1], ["Q5", 1]]) full = pushEarlierQueue(full.stack, qa(title, index));
assert.equal(full.stack.length, EARLIER_QUEUE_MAX);
assert.equal(full.dropped, null);
const over = pushEarlierQueue(full.stack, qa("Q6", 1));
assert.equal(over.stack.length, EARLIER_QUEUE_MAX);
assert.equal(over.dropped.title, "Q2");
assert.equal(hasQueueProgress(over.dropped), false);
const over2 = pushEarlierQueue(over.stack, qa("Q7", 1));
assert.equal(over2.dropped.title, "Q1");
assert.equal(hasQueueProgress(over2.dropped), true);
assert.deepEqual(over2.stack.map((q) => q.title), ["Q7", "Q6", "Q5", "Q4", "Q3"]);

// R11: the stack is stored with the session, and a snapshot in the old one-slot format still restores.
const stackBlob = serializeSession({ userId: 7, selectedCardId: null, queue: null, previousQueues: [qa("B", 1), qa("A", 2)] });
assert.deepEqual(parseStoredSession(stackBlob, 7).previousQueues.map((q) => `${q.title}@${q.index}`), ["B@1", "A@2"]);
assert.deepEqual(restored.previousQueues, []);
const oneSlotBlob = JSON.stringify({ userId: 7, selectedCardId: null, queue: null, previousQueue: qa("Old", 1) });
assert.deepEqual(parseStoredSession(oneSlotBlob, 7).previousQueues.map((q) => q.title), ["Old"]);
// A corrupt entry is skipped, the valid ones are kept, and the limit also holds for stored data.
const mixedBlob = JSON.stringify({
  userId: 7,
  queue: null,
  previousQueues: [qa("Ok1"), { title: "broken", items: [{ nope: 1 }] }, ...["a", "b", "c", "d", "e", "f"].map((t) => qa(t))],
});
assert.deepEqual(parseStoredSession(mixedBlob, 7).previousQueues.map((q) => q.title), ["Ok1", "a", "b", "c", "d"]);

// R01: a server list is loaded page by page up to its own total, in order and without duplicates.
const entityRows = Array.from({ length: 450 }, (_, i) => ({ id: `e${i}` }));
const pageCalls = [];
const progress = [];
const allEntities = await loadAllPages({
  start: entityRows.slice(0, 12),
  pageSize: 200,
  idOf: (x) => x.id,
  fetchPage: async (offset, limit) => {
    pageCalls.push([offset, limit]);
    return { items: entityRows.slice(offset, offset + limit), total: entityRows.length };
  },
  onProgress: (items, total) => progress.push([items.length, total]),
});
assert.deepEqual(pageCalls, [
  [0, 200],
  [200, 200],
  [400, 200],
]);
assert.equal(allEntities.items.length, 450);
assert.equal(allEntities.total, 450);
assert.equal(allEntities.complete, true);
assert.deepEqual(allEntities.items.slice(0, 13).map((x) => x.id), entityRows.slice(0, 13).map((x) => x.id));
assert.deepEqual(progress, [
  [200, 450],
  [400, 450],
  [450, 450],
]);
// A server that stops short of its total is reported as incomplete, never passed off as the whole list.
const shortList = await loadAllPages({
  start: [],
  pageSize: 200,
  idOf: (x) => x.id,
  fetchPage: async (offset) => ({ items: offset === 0 ? entityRows.slice(0, 200) : [], total: 450 }),
});
assert.equal(shortList.complete, false);
assert.equal(shortList.items.length, 200);
assert.equal(shortList.total, 450);
// Rows the caller already has are kept even when the server no longer returns them.
const keptPreview = await loadAllPages({
  start: [{ id: "preview-only" }],
  pageSize: 200,
  idOf: (x) => x.id,
  fetchPage: async () => ({ items: entityRows.slice(0, 3), total: 3 }),
});
assert.deepEqual(keptPreview.items.map((x) => x.id), ["preview-only", "e0", "e1", "e2"]);
assert.equal(keptPreview.complete, true);
// R01: a count known beforehand (the search's correlator_total) has to be reached as well. A list endpoint that
// ends at a lower total of its own, or answers with nothing, never turns the preview into "the complete list".
const underCount = await loadAllPages({
  start: entityRows.slice(0, 12),
  knownTotal: 15,
  pageSize: 200,
  idOf: (x) => x.id,
  fetchPage: async (offset) => ({ items: offset === 0 ? entityRows.slice(0, 14) : [], total: 14 }),
});
assert.equal(underCount.items.length, 14);
assert.equal(underCount.total, 15);
assert.equal(underCount.complete, false);
const emptyAnswer = await loadAllPages({
  start: entityRows.slice(0, 12),
  knownTotal: 15,
  pageSize: 200,
  idOf: (x) => x.id,
  fetchPage: async () => ({ items: [], total: 0 }),
});
assert.equal(emptyAnswer.items.length, 12);
assert.equal(emptyAnswer.total, 15);
assert.equal(emptyAnswer.complete, false);
const knownReached = await loadAllPages({
  start: entityRows.slice(0, 12),
  knownTotal: 15,
  pageSize: 200,
  idOf: (x) => x.id,
  fetchPage: async (offset, limit) => ({ items: entityRows.slice(0, 15).slice(offset, offset + limit), total: 15 }),
  onProgress: (items, total) => assert.equal(total, 15),
});
assert.equal(knownReached.items.length, 15);
assert.equal(knownReached.complete, true);
// A failed page is an error for the caller to show; nothing is returned as if it were complete.
await assert.rejects(
  loadAllPages({ start: [], pageSize: 200, idOf: (x) => x.id, fetchPage: async () => Promise.reject(new Error("boom")) }),
  /boom/
);

// Item 1 (third round): "Add all N linked entities" takes one answer holding every card of every matching entity.
// Each card is used once, and an answer with fewer cards than the server counted is not complete: nothing may be
// queued from it.
const checked = checkedCardList({
  entity_total: 69,
  total: 3,
  cards: [{ card_id: "a" }, { card_id: "b" }, { card_id: "a" }, { card_id: "c" }],
});
assert.deepEqual(checked.cards.map((c) => c.card_id), ["a", "b", "c"]);
assert.deepEqual([checked.total, checked.entityTotal, checked.complete], [3, 69, true]);
const cutShort = checkedCardList({ entity_total: 69, total: 210, cards: [{ card_id: "a" }, { card_id: "b" }] });
assert.deepEqual([cutShort.cards.length, cutShort.total, cutShort.complete], [2, 210, false]);
// No entity matches: an empty answer that is complete. An answer without a card list is never complete.
assert.deepEqual(checkedCardList({ entity_total: 0, total: 0, cards: [] }), { cards: [], total: 0, entityTotal: 0, complete: true });
assert.equal(checkedCardList(null).complete, false);
assert.equal(checkedCardList({ total: 4 }).complete, false);
// An older answer without counts is taken as it is.
assert.deepEqual(checkedCardList({ cards: [{ card_id: "a" }] }), { cards: [{ card_id: "a" }], total: 1, entityTotal: 0, complete: true });

// R05: an image in a table cell always gets alt text that says which table, row and column it belongs to.
assert.equal(
  tableCellImageAlt({ caption: "Table 4.9 Common MRI Artifacts", rowLabel: "Zipper artifact", columnLabel: "Appearance", row: 2, column: 1 }),
  "Image in Table 4.9 Common MRI Artifacts: Zipper artifact, Appearance"
);
assert.equal(
  tableCellImageAlt({ caption: "", cellText: "Chemical shift", rowLabel: "x", columnLabel: "y", row: 0, column: 0 }),
  "Image in table: Chemical shift"
);
assert.equal(tableCellImageAlt({ caption: "T", row: 2, column: 1, index: 1, count: 3 }), "Image in T: row 3, column 2 (image 2 of 3)");

// R17: Tab and Shift+Tab stay inside the dialog (null = the browser moves focus as usual).
assert.equal(tabWrapTarget(3, 2, false), 0);
assert.equal(tabWrapTarget(3, 0, true), 2);
assert.equal(tabWrapTarget(3, 1, false), null);
assert.equal(tabWrapTarget(3, 1, true), null);
assert.equal(tabWrapTarget(3, -1, false), 0);
assert.equal(tabWrapTarget(3, -1, true), 2);
assert.equal(tabWrapTarget(1, 0, false), 0);
assert.equal(tabWrapTarget(0, -1, false), -1);

// ---- Third round ----

// Item 5: one occurrence that a user highlight cuts in two is still one match. Only its first piece starts a match,
// so counting and stepping go by occurrence, not by piece.
assert.deepEqual(marked.filter((s) => s.hitStart).map((s) => s.text), ["bud nodules", "HRCT", "TB"]);
assert.equal(marked.filter((s) => s.hitStart).length, findTermRanges(para, paraMarks).length);

// The server's answer for some texts: for each text the ranges of the given stretches, in reading order.
const marksOf = (entries) =>
  Object.fromEntries(
    entries.map(([text, ...stretches]) => {
      let from = 0;
      const ranges = stretches.map((s) => {
        const start = text.indexOf(s, from);
        assert.notEqual(start, -1, `"${s}" is not printed in "${text}"`);
        from = start + s.length;
        return [start, from];
      });
      return [text, ranges];
    })
  );

// Item 5: the blocks of a synthesized card that print the search, in card order, with the number of marked
// occurrences. They are the server's ranges of exactly the texts the card shows: "Peripheral" is never "PE".
const peTerms = marksMatcher(
  marksOf([
    ["PE (elevated D-dimer): lower limb Doppler, then CT PA", "PE"],
    ["Peripheral oedema is common: it is not PE.", "PE"],
    ["Q: How do you image suspected pulmonary embolism in pregnancy?", "pulmonary embolism"],
    ["First test for suspected PE in pregnancy?", "PE"],
    ["Lower limb Doppler; if negative, CT PA for pulmonary embolism.", "pulmonary embolism"],
    ["Suspected pulmonary embolism (elevated D-dimer)", "pulmonary embolism"],
    ["Suspected PE: key points", "PE"],
    ["PE remains a leading cause of maternal death.", "PE"],
    ["CTPA showing pulmonary emboli in the right lower lobe.", "pulmonary emboli"],
    ["Suspected PE", "PE"],
    ["Pulmonary embolism (PE) in pregnancy", "Pulmonary embolism", "PE"],
    ["Pulmonary embolism", "Pulmonary embolism"],
    ["PE is suspected. Pulmonary embolism is confirmed by CTPA.", "PE", "Pulmonary embolism"],
  ])
);
const pregnancyCard = {
  is_raw_fallback: false,
  card: {
    topic_title: "Imaging in Pregnancy",
    core_pattern: "Radiation dose and contrast use are balanced against maternal risk.",
    modality_of_choice: "Ultrasound first; MRI without gadolinium.",
    key_imaging_findings: ["Physiological hydronephrosis, right more than left."],
    top_differentials: ["PE (elevated D-dimer): lower limb Doppler, then CT PA", "Appendicitis: graded compression US, then MRI"],
    cutoffs_and_staging: ["Fetal dose below 50 mGy: no measurable risk."],
    pitfalls_and_contraindications: ["Peripheral oedema is common: it is not PE."],
    next_best_step: "Counsel and document.",
    toacs_viva_script: "Q: How do you image suspected pulmonary embolism in pregnancy?",
    flashcards: [
      { card_type: "recall", front: "First test for suspected PE in pregnancy?", back: "Lower limb Doppler; if negative, CT PA for pulmonary embolism." },
      { card_type: "recall", front: "Safe fetal dose?", back: "Below 50 mGy." },
    ],
  },
  tables: [
    {
      table_id: "T5_3",
      caption: "Table 5.3 Imaging pathways in pregnancy",
      headers: [[{ text: "Clinical problem" }, { text: "First test" }]],
      rows: [
        [{ text: "Suspected pulmonary embolism (elevated D-dimer)" }, { text: "Lower limb Doppler" }],
        [{ text: "Suspected appendicitis" }, { text: "Ultrasound" }],
      ],
    },
    { table_id: "T5_4", caption: "Doses", headers: [], rows: [[{ text: "CTPA" }, { text: "0.1 mGy" }]] },
  ],
  boxes: [{ box_id: "B1", label: "Box 5.1", title: "Suspected PE: key points", items: ["Treat on suspicion.", "PE remains a leading cause of maternal death."] }],
  figures: [
    { figure_id: "F1", label: "Fig. 5.2", caption: "CTPA showing pulmonary emboli in the right lower lobe.", media_rel: "a", images: [{ media_rel: "a" }, { media_rel: "b" }] },
    { figure_id: "F2", label: "Fig. 5.3", caption: "Normal fetal MRI.", media_rel: "c", images: [] },
  ],
  flowcharts: [{ figure_id: "FC1", label: "Fig. 5.4", entry_node: "Suspected PE", rules: [{ condition_path: "Leg symptoms", action_or_diagnosis: "Doppler first" }] }],
};
const termSummary = summarizeCardTerms(pregnancyCard, peTerms);
const blockLine = (s) => s.blocks.map((b) => `${b.label} (${b.count})`);
assert.deepEqual(blockLine(termSummary), [
  "Top differentials (1)",
  "Pitfalls (1)",
  "TOACS viva script (1)",
  "Flowchart Fig. 5.4 (1)",
  "Table 5.3 (1)",
  "Box 5.1 (2)",
  // One figure shown as two image tiles prints (and marks) its caption twice.
  "Figure captions (2)",
  "Flashcards (1)",
]);
assert.deepEqual(termSummary.blocks.map((b) => b.key), [
  "top_differentials",
  "pitfalls_and_contraindications",
  "toacs_viva_script",
  "flowchart:0",
  "table:0",
  "box:0",
  "figures",
  "flashcards",
]);
// A flashcard answer that is still hidden is neither counted nor located; once revealed it is what is on screen.
assert.equal(termSummary.hiddenAnswerHits, 1);
const revealed = summarizeCardTerms(pregnancyCard, peTerms, { 0: true });
assert.equal(revealed.blocks.find((b) => b.key === "flashcards").count, 1);
assert.equal(revealed.hiddenAnswerHits, 0);
// The item's own title is printed text; a block without an occurrence is not listed; no search, no blocks.
const titled = summarizeCardTerms({ ...pregnancyCard, card: { ...pregnancyCard.card, topic_title: "Pulmonary embolism (PE) in pregnancy" } }, peTerms);
assert.equal(blockLine(titled)[0], "Title (2)");
assert.deepEqual(summarizeCardTerms(pregnancyCard, null), { blocks: [], hiddenAnswerHits: 0 });
// The search is known but printed nowhere in the item (it matched a topic tag, say): a matcher, and no block.
assert.deepEqual(summarizeCardTerms(pregnancyCard, marksMatcher({})), { blocks: [], hiddenAnswerHits: 0 });
// Everything a flowchart block prints is counted: its caption, key cut-offs and summary bullets as well.
const fullChart = {
  ...pregnancyCard.flowcharts[0],
  caption: "Imaging algorithm for suspected PE in pregnancy.",
  key_cutoffs: ["D-dimer above 500: image for PE"],
  summary_bullets: ["Doppler first.", "CT PA confirms pulmonary embolism."],
};
const chartMarks = marksMatcher(
  marksOf([
    ["Suspected PE", "PE"],
    [fullChart.caption, "PE"],
    [fullChart.key_cutoffs[0], "PE"],
    [fullChart.summary_bullets[1], "pulmonary embolism"],
  ])
);
assert.deepEqual(blockLine(summarizeCardTerms({ ...pregnancyCard, flowcharts: [fullChart] }, chartMarks)), ["Flowchart Fig. 5.4 (4)"]);
// A table without a caption shows its id in that place. The id is not a text of the item and is never looked up.
const idMarks = marksMatcher({ T5_4: [[0, 2]], Doses: [[0, 5]] });
assert.deepEqual(blockLine(summarizeCardTerms(pregnancyCard, idMarks)), ["Table: Doses (1)"]);
assert.deepEqual(blockLine(summarizeCardTerms({ ...pregnancyCard, tables: [{ ...pregnancyCard.tables[1], caption: "" }] }, idMarks)), []);
// A verbatim packet shows its source blocks instead of the card sections. Each element of a block's heading path
// and each paragraph is a text of its own; the path joined for display is not a text the server knows.
const rawPacketParts = {
  ...pregnancyCard,
  is_raw_fallback: true,
  card: { ...pregnancyCard.card, topic_title: "Thromboembolic disease", flashcards: [] },
  tables: [],
  boxes: [],
  figures: [],
  flowcharts: [],
  raw_chunks: [
    { chunk_id: "c1", heading_path: ["Chest", "Pulmonary embolism"], word_count: 9, paragraphs: [{ text: "PE is suspected. Pulmonary embolism is confirmed by CTPA." }, { text: "No emboli." }], highlighted_quotes: [] },
  ],
};
assert.deepEqual(blockLine(summarizeCardTerms(rawPacketParts, peTerms)), ["Verbatim text (3)"]);
assert.deepEqual(findTermRanges(rawPacketParts.raw_chunks[0].heading_path.join(" / "), peTerms), []);

// The Source Drawer shows, and "Verbatim source (n)" counts, the same marks: of each cited claim the bullet and
// its supporting quote, of each source block every heading element and every paragraph. A text that is shown in
// two places is marked in both.
const sourceBlocks = rawPacketParts.raw_chunks;
const citedClaims = [
  {
    section: "top_differentials",
    bullet: "PE (elevated D-dimer): lower limb Doppler, then CT PA",
    source_chunk_ids: ["c1"],
    supporting_quote: "PE is suspected. Pulmonary embolism is confirmed by CTPA.",
  },
  { section: "pitfalls_and_contraindications", bullet: "No emboli.", source_chunk_ids: ["c1"], supporting_quote: "" },
];
assert.equal(countSourceTerms(sourceBlocks, [], peTerms), 3);
assert.equal(countSourceTerms([], citedClaims, peTerms), 3);
assert.equal(countSourceTerms(sourceBlocks, citedClaims, peTerms), 6);
assert.equal(countSourceTerms(sourceBlocks, citedClaims, marksMatcher({})), 0);
assert.equal(countSourceTerms(sourceBlocks, citedClaims, null), 0);

// Nothing is marked in the item or its source, but the server names what the search matched without it being
// printed: a topic tag of the card, or a sign, topic or modality linked to one of its figures.
assert.equal(describeUnprinted([{ kind: "tag", text: "Adrenal metastases" }]), ' It matches this item\'s topic tag "Adrenal metastases".');
assert.equal(
  describeUnprinted([{ kind: "figure", text: "Syndromic Forms / Osteofibrous Dysplasia and Adamantinoma" }]),
  ' It matches a sign, topic or modality linked to one of its figures: "Syndromic Forms / Osteofibrous Dysplasia and Adamantinoma".'
);
assert.equal(
  describeUnprinted([
    { kind: "tag", text: "MRI" },
    { kind: "figure", text: "Double duct sign" },
    { kind: "tag", text: "Magnetic resonance imaging" },
    { kind: "figure", text: "MRCP" },
  ]),
  ' It matches this item\'s topic tags "MRI", "Magnetic resonance imaging". It matches a sign, topic or modality linked to one of its figures: "Double duct sign", "MRCP".'
);
// No more than three of a kind are named, and it is said that there are more.
assert.equal(
  describeUnprinted(["a", "b", "c", "d"].map((text) => ({ kind: "tag", text }))),
  ' It matches this item\'s topic tags "a", "b", "c" and others.'
);
assert.equal(describeUnprinted(["a", "b", "c"].map((text) => ({ kind: "figure", text }))).endsWith(': "a", "b", "c".'), true);
// Nothing named, a kind this client does not know, or a broken entry: nothing is claimed.
assert.equal(describeUnprinted([]), "");
assert.equal(describeUnprinted(undefined), "");
assert.equal(describeUnprinted([{ kind: "heading", text: "Chest" }, { kind: "tag", text: "" }, null]), "");

// The marks of an item are asked for with the search it was opened with; exact and loose are always explicit.
assert.equal(
  termMarksPath("V1_Ch05_P015", { query: " pulmonary embolism ", exact: false, loose: false }),
  "/api/cards/V1_Ch05_P015/term-marks?q=pulmonary+embolism&exact=false&loose=false"
);
assert.equal(
  termMarksPath("V1_Ch05_P015", { query: "T2* & fat/water", exact: true, loose: true }),
  "/api/cards/V1_Ch05_P015/term-marks?q=T2*+%26+fat%2Fwater&exact=true&loose=true"
);
// The path is the identity of the request: another card, query, exact or loose is another request, so an answer
// can never be taken for the marks of another card or search.
const marksAsk = { query: "PE", exact: false, loose: false };
const marksPaths = [
  termMarksPath("V1_Ch05_P015", marksAsk),
  termMarksPath("V1_Ch05_P016", marksAsk),
  termMarksPath("V1_Ch05_P015", { ...marksAsk, query: "PE " + "x" }),
  termMarksPath("V1_Ch05_P015", { ...marksAsk, exact: true }),
  termMarksPath("V1_Ch05_P015", { ...marksAsk, loose: true }),
];
assert.equal(new Set(marksPaths).size, marksPaths.length);

// ---- The reader's side of GET /api/cards/{id}/term-marks: from the answer to what the card is shown with ----

const pathA = marksPaths[0];
const answerA = {
  card_id: "V1_Ch05_P015",
  query: "PE",
  exact: false,
  loose: false,
  marks: marksOf([["PE (elevated D-dimer): lower limb Doppler, then CT PA", "PE"]]),
  unprinted: [{ kind: "tag", text: "Pulmonary embolism" }],
};
const loadedA = loadedMarks(pathA, answerA);
const waiting = (loose = false) => ({ status: "loading", matcher: null, error: "", loose, unprinted: [] });
// No search is known for the card: no state at all, so no marks and no summary line.
assert.equal(cardTermsState("", loadedA, null, false), null);
// Asked and not answered yet: the item is waiting and nothing is marked.
assert.deepEqual(cardTermsState(pathA, null, null, false), waiting());
// Answered: the matcher marks exactly the texts of that answer, and the unprinted matches come with it.
const readyA = cardTermsState(pathA, loadedA, null, false);
assert.equal(readyA.status, "ready");
assert.equal(readyA.matcher.size, 1);
assert.deepEqual(findTermRanges("PE (elevated D-dimer): lower limb Doppler, then CT PA", readyA.matcher), [{ start: 0, end: 2 }]);
assert.deepEqual(readyA.unprinted, answerA.unprinted);
// The marks of one card are never shown on another, nor for another query, exact or loose: an answer is used only
// for the request it was asked with. Until its own answer is there, the other one is waiting, with no marks.
for (const other of marksPaths.slice(1)) assert.deepEqual(cardTermsState(other, loadedA, null, true), waiting(true));
// A failure belongs to its request as well. Retry clears it: the item is waiting again, then shows the answer.
const failedA = { path: pathA, message: "Network error: the server could not be reached." };
assert.deepEqual(cardTermsState(pathA, null, failedA, false), { ...waiting(), status: "error", error: failedA.message });
assert.deepEqual(cardTermsState(marksPaths[1], null, failedA, false), waiting());
assert.deepEqual(cardTermsState(pathA, null, null, false), waiting());
assert.equal(cardTermsState(pathA, loadedA, null, false).matcher, loadedA.matcher);
// An answer in which nothing is marked is an answer: ready, with a matcher that marks nothing, so the line can
// say that the search is not printed and name what the server says it matched.
const nothingMarked = cardTermsState(pathA, loadedMarks(pathA, { marks: {}, unprinted: [{ kind: "tag", text: "Adrenal metastases" }] }), null, false);
assert.equal(nothingMarked.status, "ready");
assert.equal(nothingMarked.matcher.size, 0);
assert.equal(describeUnprinted(nothingMarked.unprinted), ' It matches this item\'s topic tag "Adrenal metastases".');
// A malformed answer marks nothing and names nothing; it never throws.
assert.equal(loadedMarks(pathA, null).matcher.size, 0);
assert.deepEqual(loadedMarks(pathA, { marks: null, unprinted: "x" }).unprinted, []);
assert.equal(loadedMarks(pathA, { marks: "x" }).matcher.size, 0);

// Item 5c: the Source Drawer names where in the item the term is printed when its source blocks do not print it.
assert.equal(
  describeTermBlocks(termSummary.blocks),
  "study card: Top differentials (1), Pitfalls (1), TOACS viva script (1), Flashcards (1); flowchart: Flowchart Fig. 5.4 (1); table: Table 5.3 (1); box: Box 5.1 (2); figure captions (2)"
);
assert.equal(describeTermBlocks(titled.blocks.slice(0, 1)), "title (2)");
assert.equal(describeTermBlocks([]), "");

// Item 5b: a table is named by its number in the book when the caption carries one, never by a made-up number.
assert.equal(shortTableName("Table 5.3 Imaging pathways in pregnancy", 0), "Table 5.3");
assert.equal(shortTableName("TABLE 12.10: Staging", 4), "Table 12.10");
assert.equal(shortTableName("Common MRI Artifacts", 0), "Table: Common MRI Artifacts");
assert.equal(shortTableName("A caption that is far too long to be repeated in a compact line of text", 0), "Table: A caption that is far too long to be...");
assert.equal(shortTableName("", 1), "Table 2 of this item");
assert.equal(shortTableName(undefined, 0), "Table 1 of this item");

// Item 5b: why an item without any occurrence is in front of the user, when the server names nothing it matched.
// A sibling or entity card is in the queue for that reason and is said to be; a search match and an item of a
// saved set get no further explanation.
assert.equal(termOrigin(["card", "table"], false), "search");
assert.equal(termOrigin(["source_prose"], false), "search");
assert.equal(termOrigin(["related_chapter"], false), "sibling");
assert.equal(termOrigin(["correlator_entity"], false), "entity");
assert.equal(termOrigin(undefined, true), "search");
assert.equal(termOrigin(undefined, false), "unknown");
assert.equal(termOrigin([], false), "unknown");

// Item 3: a pending "show the match" request waits while its card is loading or has failed (Retry still honours
// it) and is void as soon as another card is selected, so it never fires on a later visit.
const intent = { cardId: "V1_Ch05_P015", nonce: 7 };
assert.equal(matchIntentStep(intent, 6, "V1_Ch05_P015", null), "wait");
assert.equal(matchIntentStep(intent, 6, "V1_Ch05_P015", "V1_Ch05_P014"), "wait");
assert.equal(matchIntentStep(intent, 6, "V1_Ch05_P015", "V1_Ch05_P015"), "show");
assert.equal(matchIntentStep(intent, 6, "V1_Ch05_P016", "V1_Ch05_P016"), "void");
assert.equal(matchIntentStep(intent, 7, "V1_Ch05_P015", "V1_Ch05_P015"), "idle");
assert.equal(matchIntentStep(null, 0, "V1_Ch05_P015", "V1_Ch05_P015"), "idle");
// The marks now arrive after the card. A verbatim packet scrolls to its first mark, so its request also waits
// until they are on screen (a Retry of failed marks still honours it), and is void once another card is selected.
assert.equal(matchIntentStep(intent, 6, "V1_Ch05_P015", "V1_Ch05_P015", true), "wait");
assert.equal(matchIntentStep(intent, 6, "V1_Ch05_P015", "V1_Ch05_P015", false), "show");
assert.equal(matchIntentStep(intent, 6, "V1_Ch05_P016", "V1_Ch05_P016", true), "void");
assert.equal(matchIntentStep(intent, 7, "V1_Ch05_P015", "V1_Ch05_P015", true), "idle");

// Item 2: an FSRS deck is the same deck while its filters and mode are the same. Coming back to the tab reloads
// "Due & New" and an empty cram deck, and leaves a half-done or finished cram session as it was.
const fsrsScope = { tier: null, volume: null, chapterId: "", query: "  HRCT ", exact: false, studySetId: "", folderId: "", bookmarkedOnly: false };
assert.equal(fsrsScopeKey(fsrsScope, true), fsrsScopeKey({ ...fsrsScope, query: "HRCT" }, true));
assert.notEqual(fsrsScopeKey(fsrsScope, true), fsrsScopeKey(fsrsScope, false));
assert.notEqual(fsrsScopeKey(fsrsScope, true), fsrsScopeKey({ ...fsrsScope, studySetId: "4" }, true));
assert.notEqual(fsrsScopeKey(fsrsScope, true), fsrsScopeKey({ ...fsrsScope, tier: 1 }, true));
assert.notEqual(fsrsScopeKey(fsrsScope, true), fsrsScopeKey({ ...fsrsScope, query: "HRCT chest" }, true));
assert.equal(reloadsFsrsOnRevisit({ cramMode: false, deckSize: 12, loading: false }), true);
assert.equal(reloadsFsrsOnRevisit({ cramMode: false, deckSize: 0, loading: false }), true);
assert.equal(reloadsFsrsOnRevisit({ cramMode: true, deckSize: 0, loading: false }), true);
assert.equal(reloadsFsrsOnRevisit({ cramMode: true, deckSize: 40, loading: false }), false);
assert.equal(reloadsFsrsOnRevisit({ cramMode: false, deckSize: 12, loading: true }), false);

// FSRS "Saved for later only" narrows the deck: its own request parameter, its own deck key, and it counts as a filter.
assert.equal(buildFsrsParams(fsrsScope, 25).has("saved_only"), false);
assert.equal(buildFsrsParams({ ...fsrsScope, savedOnly: false }, 25).has("saved_only"), false);
assert.equal(buildFsrsParams({ ...fsrsScope, savedOnly: true }, 25).get("saved_only"), "true");
assert.equal(buildFsrsParams({ ...fsrsScope, savedOnly: true }, 25).get("q"), "HRCT");
assert.notEqual(fsrsScopeKey({ ...fsrsScope, savedOnly: true }, false), fsrsScopeKey({ ...fsrsScope, savedOnly: false }, false));
assert.equal(fsrsScopeKey(fsrsScope, false), fsrsScopeKey({ ...fsrsScope, savedOnly: false }, false));
const noFilters = { tier: null, volume: null, chapterId: "", query: "", exact: false, studySetId: "", folderId: "", bookmarkedOnly: false, savedOnly: false };
assert.equal(hasAnyFsrsFilter(noFilters), false);
assert.equal(hasAnyFsrsFilter({ ...noFilters, savedOnly: true }), true);
assert.equal(hasAnyFsrsFilter({ ...noFilters, tier: 2 }), true);

// FSRS "Never" takes a card out of the deck, and Undo puts it back exactly where it sat.
assert.deepEqual(removeFromDeck(["a", "b", "c"], 1), { deck: ["a", "c"], index: 1 });
assert.deepEqual(removeFromDeck(["a", "b", "c"], 2), { deck: ["a", "b"], index: 2 }); // last card: index == deck length (end of deck)
assert.deepEqual(removeFromDeck(["a"], 0), { deck: [], index: 0 });
assert.deepEqual(restoreToDeck(["a", "c"], 1, "b"), { deck: ["a", "b", "c"], index: 1 });
assert.deepEqual(restoreToDeck(["a", "b"], 2, "c"), { deck: ["a", "b", "c"], index: 2 });
assert.deepEqual(restoreToDeck([], 0, "a"), { deck: ["a"], index: 0 });
assert.deepEqual(restoreToDeck(["a"], 9, "b"), { deck: ["a", "b"], index: 1 }); // a shorter deck clamps the position
{
  const deck = ["a", "b", "c", "d"];
  for (let i = 0; i < deck.length; i++) {
    const out = removeFromDeck(deck, i);
    assert.equal(out.deck.includes(deck[i]), false);
    assert.deepEqual(restoreToDeck(out.deck, i, deck[i]), { deck, index: i });
  }
}
assert.deepEqual(removeFromDeck(Object.freeze(["a", "b"]), 0).deck, ["b"]); // never mutates the deck on screen

// Item 6: the invite count never stops silently at what the server sent.
assert.equal(inviteCountLabel(10, 100, 137), "showing the 100 most recent of 137; first 10 listed");
assert.equal(inviteCountLabel(100, 100, 137), "showing the 100 most recent of 137");
assert.equal(inviteCountLabel(10, 37, 37), "showing 10 of 37");
assert.equal(inviteCountLabel(37, 37, 37), "37");
// A backend that does not send a total: a full page of 100 is called what it is.
assert.equal(inviteCountLabel(10, 100, null), "showing 10 of the latest 100");
assert.equal(inviteCountLabel(100, 100, null), "latest 100");
assert.equal(inviteCountLabel(10, 42, null), "showing 10 of 42");

// Days to the exam are counted on the reader's own calendar, not UTC.
assert.equal(daysToExam("2026-12-10", 99, new Date(2026, 11, 4, 0, 30)), 6);
assert.equal(daysToExam("2026-12-10", 99, new Date(2026, 11, 4, 23, 59)), 6);
assert.equal(daysToExam("2026-12-04", 99, new Date(2026, 11, 4, 12, 0)), 0);
assert.equal(daysToExam("2026-12-01", 99, new Date(2026, 11, 4, 12, 0)), -3);
assert.equal(daysToExam(null, 42), 42);
assert.equal(daysToExam("not a date", null), null);
console.log("HIGHLIGHTS_REAL_MODULE_TESTS_PASSED");
