export interface UserProfile {
  user_id: number;
  email: string;
  full_name: string;
  role: "admin" | "resident";
  is_active: boolean;
  exam_profile: string;
  exam_date: string | null;
  days_to_exam: number | null;
  daily_goal: number;
  dedup_ch91_92: boolean;
  theme: "light" | "dark";
  last_card_id: string | null;
}

export interface ChapterSummary {
  chapter_id: string;
  volume: number;
  chapter_num: number;
  title: string;
  section_id: string;
  section_title: string;
  tier: number;
  prose_words: number;
  card_count: number;
  packet_count?: number;
  mastered_count: number;
  table_count: number;
  figure_count: number;
  flowchart_count: number;
  box_count: number;
}

export interface ProvenanceBullet {
  section: string;
  bullet: string;
  source_chunk_ids: string[];
  supporting_quote: string;
}

export interface FlashcardItem {
  flashcard_id?: string;
  card_id?: string;
  chapter_id?: string;
  topic_title?: string;
  card_type: string;
  front: string;
  back: string;
  source_chunk_ids?: string[];
  is_new?: boolean;
  /** Flagged "Save for later review" by this user. */
  saved?: boolean;
  fsrs?: {
    state: string;
    stability: number;
    difficulty: number;
    reps: number;
    lapses: number;
    due_at: string;
  };
  interval_previews?: Record<"again" | "hard" | "good" | "easy", number>;
}

export interface StudyCardContent {
  topic_title: string;
  exam_tier: number;
  core_pattern: string;
  modality_of_choice: string;
  key_imaging_findings: string[];
  top_differentials: string[];
  cutoffs_and_staging: string[];
  pitfalls_and_contraindications: string[];
  next_best_step: string;
  toacs_viva_script: string;
  bullets_with_provenance: ProvenanceBullet[];
  flashcards: FlashcardItem[];
  entities: {
    diseases: string[];
    signs: string[];
    modalities: string[];
    lexicons_staging: string[];
  };
  skipped_fluff_summary: string;
}

export interface TableCell {
  text: string;
  /** Source file names of images in the cell; not servable, kept only as a hint that the cell shows an image. */
  images?: string[];
  /** The same images as paths served under /media/, like a figure's media_rel. */
  media_rels?: string[];
}

export interface VerbatimTable {
  table_id: string;
  caption: string;
  headers: TableCell[][];
  rows: TableCell[][];
}

export interface SuttonFigure {
  figure_id: string;
  chapter_id: string;
  card_id?: string;
  label: string;
  caption: string;
  media_rel: string;
  images: { media_rel: string; width?: number; height?: number }[];
  modalities: string[];
  is_flowchart: number | boolean;
  linked_signs?: string;
}

export interface FlowchartItem {
  figure_id: string;
  chapter_id: string;
  chapter_title?: string;
  label: string;
  caption: string;
  media_rel: string;
  entry_node: string;
  rules: { condition_path: string; action_or_diagnosis: string }[];
  key_cutoffs: string[];
  summary_bullets: string[];
  verified_status: string;
}

export interface CardRelation {
  related_card_id: string;
  chapter_id: string;
  volume: number;
  topic_title: string;
  score: number;
  cross_volume: boolean;
  shared_entities: string[];
}

export type HighlightColor = "amber" | "cyan" | "rose" | "emerald" | "violet";

export interface UserFolder {
  folder_id: number;
  name: string;
  color: HighlightColor;
  highlight_count: number;
  note_count: number;
  created_at: string;
}

export interface UserHighlight {
  highlight_id: number;
  card_id: string;
  section_key: string;
  item_index: number;
  start_offset: number;
  end_offset: number;
  quote_text: string;
  color: HighlightColor;
  folder_id: number | null;
  folder_name?: string | null;
  folder_color?: HighlightColor | null;
  custom_tag: string;
  note: string;
  promoted_to_fsrs?: boolean;
  created_at: string;
  updated_at: string;
}

export interface UserCardNote {
  note_id: number;
  card_id: string;
  folder_id: number | null;
  folder_name?: string | null;
  folder_color?: HighlightColor | null;
  color: HighlightColor;
  custom_tag: string;
  body: string;
  created_at: string;
  updated_at: string;
}

export interface CardDetailResponse {
  card_id: string;
  chapter: ChapterSummary;
  tier: number;
  writer_model: string;
  gate2_model: string;
  word_count_source: number;
  word_count_study: number;
  dedup_role: "unique" | "emergency_delta" | "redundant_overview";
  overlap_target?: { card_id: string; chapter_id: string; topic_title: string } | null;
  emergency_supplements: { card_id: string; chapter_id: string; topic_title: string; dedup_role: string }[];
  card: StudyCardContent;
  tables: VerbatimTable[];
  boxes: { box_id: string; label: string; title: string; items: string[] }[];
  figures: SuttonFigure[];
  flowcharts: FlowchartItem[];
  related_cards: CardRelation[];
  prev_card_id: string | null;
  next_card_id: string | null;
  progress: { mastered: number; bookmarked: number; personal_note: string; views: number };
  highlights: UserHighlight[];
  notes: UserCardNote[];
  folders: UserFolder[];
  study_set_ids?: number[];
  is_raw_fallback?: boolean;
  raw_chunks?: SourceChunk[];
}

export interface SourceChunk {
  chunk_id: string;
  heading_path: string[];
  word_count: number;
  paragraphs: { text: string }[];
  highlighted_quotes: string[];
}

export interface TopicQueueItem {
  card_id: string;
  chapter_id: string;
  chapter_title?: string;
  volume: number;
  tier: number;
  topic_title: string;
  is_raw_fallback?: boolean;
  match_sources?: string[];
  snippet_text?: string;
  mastered?: boolean;
  bookmarked?: boolean;
}

export interface TopicQueueState {
  title: string;
  items: TopicQueueItem[];
  index: number;
  /**
   * What the queue was built from: a search, the stored query of a saved set, or the name of a Correlator entity.
   * The reader asks the server where it is printed in each item and marks it.
   */
  query?: string;
  exact?: boolean;
  studySetId?: number;
  /** The queue is kept (position intact) while the reader shows a card outside it or the chapter list. */
  paused?: boolean;
}

/** The search an item is shown with: the reader asks the server where it is printed in that item. */
export interface CardSearch {
  /** The query as the search was run with it. */
  query: string;
  exact: boolean;
  /** Opened from the looser mentions: the single words of the term are marked as well. */
  loose: boolean;
}

/** Extra context when a single card is opened from a search hit. */
export interface CardOpenContext {
  /** The search the hit belongs to. Without it the card is opened like one from the chapter list: no marks. */
  query?: string;
  exact?: boolean;
  loose?: boolean;
  /** Show the matching passage: opens the Source Drawer (or scrolls a verbatim packet) on arrival. */
  focusMatch?: boolean;
}

export interface ProgressFlags {
  mastered: boolean;
  bookmarked: boolean;
}

export interface StudySetSummary {
  study_set_id: number;
  name: string;
  query: string;
  item_count: number;
  mastered_count?: number;
  item_ids: string[];
  created_at: string;
  updated_at: string;
}

export interface StudySetSaveResponse {
  study_set: StudySetSummary;
  skipped_ids?: string[];
}

export interface TopicLaunchParams {
  q?: string;
  exact?: boolean;
  studySetId?: number;
  folderId?: number;
  bookmarkedOnly?: boolean;
  chapterId?: string;
  volume?: number;
  tier?: number;
  cram?: boolean;
}

/** One-shot launch request: the nonce makes two identical launches distinguishable. */
export interface LaunchRequest {
  params: TopicLaunchParams;
  nonce: number;
}

export type ResultLayer = "study" | "cards" | "chunks" | "figures" | "tables" | "boxes" | "flowcharts";

export interface ExplorerLaunch {
  query: string;
  exact?: boolean;
  layer?: ResultLayer;
  /** Open the "Looser mentions" section, for a launch from the modal's looser-mentions line. */
  showLoose?: boolean;
  nonce: number;
}

export interface SearchCardHit {
  card_id: string;
  chapter_id: string;
  chapter_title: string;
  volume: number;
  tier: number;
  topic_title: string;
  snippet_text: string;
  mastered?: boolean;
  bookmarked?: boolean;
}

export interface SearchChunkHit {
  chunk_id: string;
  chapter_id: string;
  chapter_title: string;
  volume: number;
  tier: number;
  /** The item to open. When `owned` is false it is only the nearest item, and its source does not hold this text. */
  card_id: string | null;
  /** False for the few passages that belong to no study item (chapter title and author lines). */
  owned?: boolean;
  is_raw_fallback: boolean;
  heading_path: string[];
  snippet_text: string;
}

export interface SearchFigureHit {
  figure_id: string;
  chapter_id: string;
  chapter_title: string;
  volume: number;
  tier: number;
  card_id: string | null;
  is_raw_fallback: boolean;
  label: string;
  caption: string;
  media_rel: string;
}

export interface SearchTableHit {
  table_id: string;
  chapter_id: string;
  chapter_title: string;
  volume: number;
  tier: number;
  card_id: string | null;
  is_raw_fallback: boolean;
  caption: string;
}

export interface SearchBoxHit {
  box_id: string;
  chapter_id: string;
  chapter_title: string;
  volume: number;
  tier: number;
  card_id: string | null;
  is_raw_fallback: boolean;
  label: string;
  title: string;
  snippet_text: string;
}

export interface SearchFlowchartHit {
  figure_id: string;
  chapter_id: string;
  chapter_title: string;
  volume: number;
  tier: number;
  label: string;
  entry_node: string;
  caption: string;
}

export interface CorrelatorEntity {
  entity_id: number;
  canonical_key: string;
  category: string;
  display_name: string;
  card_count: number;
  chapter_count: number;
  spans_both_volumes: boolean;
  vol1_count: number;
  vol2_count: number;
  chapters?: string[];
}

export interface CorrelatorCard {
  card_id: string;
  chapter_id: string;
  chapter_title: string;
  volume: number;
  tier: number;
  topic_title: string;
  raw_label?: string;
  mastered?: boolean;
  bookmarked?: boolean;
}

export interface CorrelatorEntityDetail {
  entity: CorrelatorEntity;
  cards: CorrelatorCard[];
}

/** One card of GET /api/correlator/cards: a card linked to at least one entity that matches the query. */
export interface CorrelatorQueryCard extends CorrelatorCard {
  is_raw_fallback?: boolean;
  /** The matching entities this card is linked to. */
  entity_ids?: number[];
}

/** GET /api/correlator/cards?q=: every card of every matching entity, each card once, in book order. */
export interface CorrelatorCardsResponse {
  /** How many entities match the query. */
  entity_total: number;
  /** How many cards the list holds. */
  total: number;
  cards: CorrelatorQueryCard[];
}

export interface RelatedChapterCard {
  card_id: string;
  chapter_id: string;
  chapter_title: string;
  volume: number;
  tier: number;
  topic_title: string;
  is_raw_fallback?: boolean;
  mastered?: boolean;
  bookmarked?: boolean;
}

/** The kinds this client knows. The server may add more: any other value is kept and listed in a generic group. */
export type LooseCloseness = "nearby" | "apart" | "other_sense";

/**
 * A study item that is not a hit but is listed so that nothing is dropped silently: it contains the words of a
 * multi-word search term without the term itself, or only an acronym of it in a chapter that uses that acronym
 * for something else. Never part of study_items, the queue, cram, TOACS or the dossier.
 */
export interface LooseMatch {
  card_id: string;
  chapter_id: string;
  chapter_title: string;
  volume: number;
  tier: number;
  topic_title: string;
  is_raw_fallback: boolean;
  /**
   * "nearby" = the words within one clause; "apart" = in the same passage but further apart; "other_sense" = only
   * an acronym of the term, in a chapter that defines that acronym once as something unrelated.
   */
  closeness: LooseCloseness | string;
  match_sources: string[];
  snippet_text: string;
  mastered?: boolean;
  bookmarked?: boolean;
}

export interface MatchSummary {
  /** Equals totals.study_items. */
  term: number;
  nearby: number;
  apart: number;
  /** Looser mentions with closeness "other_sense"; read as 0 when a backend from before this field omits it. */
  other_sense: number;
}

export interface SearchTotals {
  study_items: number;
  cards: number;
  chunks: number;
  figures: number;
  tables: number;
  boxes: number;
  flowcharts: number;
}

export interface SearchResponse {
  query: string;
  exact: boolean;
  expanded_terms: string[];
  /** Short human-readable notes about the expansion, e.g. an acronym with two meanings. */
  expansion_notes?: string[];
  /** Absent on an older backend. */
  match_summary?: MatchSummary;
  totals: SearchTotals;
  study_items: TopicQueueItem[];
  all_study_item_ids: string[];
  results: {
    cards: SearchCardHit[];
    chunks: SearchChunkHit[];
    figures: SearchFigureHit[];
    tables: SearchTableHit[];
    boxes: SearchBoxHit[];
    flowcharts: SearchFlowchartHit[];
  };
  related_context: {
    /** A preview: the first 12 matching entities, best first. `correlator_total` says how many match. */
    correlator_entities: CorrelatorEntity[];
    /** Absent on an older backend. */
    correlator_total?: number;
    related_chapter_cards: RelatedChapterCard[];
    related_total?: number;
    /** Complete list (no cap): nearby first, then apart, then other_sense. Usually empty or a few dozen rows. */
    loose_matches?: LooseMatch[];
  };
  matched_quotes_by_item: Record<string, string[]>;
}

/** Something the search matched that the reader does not print as text of the item. */
export interface UnprintedMatch {
  /** "tag": a topic tag of the card. "figure": a sign, topic or modality linked to one of its figures. */
  kind: "tag" | "figure" | string;
  text: string;
}

/** GET /api/cards/{id}/term-marks: where a search is printed in one study item and in its verbatim source. */
export interface TermMarksResponse {
  card_id: string;
  query: string;
  exact: boolean;
  loose: boolean;
  /**
   * A text of the item, exactly as the card and sources responses contain it, mapped to its [start, end) ranges
   * in UTF-16 code units: sorted, never overlapping, one range per occurrence. Only texts with a range are keys.
   */
  marks: Record<string, [number, number][]>;
  unprinted: UnprintedMatch[];
}

export interface ToacsPoolMeta {
  matched_items: number;
  raw_only_items: number;
  without_figures: number;
}

export interface ToacsCase {
  card_id: string;
  volume: number;
  tier: number;
  pool_total?: number;
  covered_count?: number;
  cycle_reset?: boolean;
  blind_prompt: string;
  images: { figure_id: string; media_rel: string; modalities: string[] }[];
  pool_meta?: ToacsPoolMeta | null;
}

export interface CardSourcesResponse {
  card_id: string;
  chunks: SourceChunk[];
  bullets_with_provenance: ProvenanceBullet[];
}
