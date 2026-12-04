import { apiFetch } from "./api";
import { mergeById } from "./format";
import { buildSearchParams, type SearchFilters, type SearchPaging } from "./requests";
import type { RelatedChapterCard, SearchResponse, TopicQueueItem } from "./types";

export interface FullStudyResult {
  /** Every study item of the search, in the requested sort order. */
  items: TopicQueueItem[];
  related: RelatedChapterCard[];
}

/** A scoped request may omit arrays it was not asked for; the views always read complete shapes. */
export function normalizeSearch(res: SearchResponse): SearchResponse {
  const r: Partial<SearchResponse["results"]> = res.results || {};
  return {
    ...res,
    expanded_terms: res.expanded_terms || [],
    study_items: res.study_items || [],
    all_study_item_ids: res.all_study_item_ids || [],
    results: {
      cards: r.cards || [],
      chunks: r.chunks || [],
      figures: r.figures || [],
      tables: r.tables || [],
      boxes: r.boxes || [],
      flowcharts: r.flowcharts || [],
    },
    related_context: {
      correlator_entities: res.related_context?.correlator_entities || [],
      correlator_total: res.related_context?.correlator_total,
      related_chapter_cards: res.related_context?.related_chapter_cards || [],
      related_total: res.related_context?.related_total,
      loose_matches: res.related_context?.loose_matches || [],
    },
  };
}

export async function fetchSearch(filters: SearchFilters, paging: SearchPaging): Promise<SearchResponse> {
  const res = await apiFetch<SearchResponse>(`/api/search?${buildSearchParams(filters, paging).toString()}`);
  return normalizeSearch(res);
}

/**
 * The complete study list of a search (limit=0), used for queues and saved sets.
 * It never returns a partial list: if the server sends fewer items than its own total, it keeps paging,
 * and fails loudly when the list still cannot be completed.
 */
export async function fetchAllStudyItems(filters: SearchFilters): Promise<FullStudyResult> {
  let items: TopicQueueItem[] = [];
  let total = 0;
  let related: RelatedChapterCard[] = [];
  for (let round = 0; round < 40; round += 1) {
    // Any scope returns the study items; "cards" keeps the rest of the payload small.
    const res = await fetchSearch(filters, { scope: "cards", limit: 0, offset: items.length });
    const merged = mergeById(items, res.study_items, (x) => x.card_id);
    items = merged.items;
    total = res.totals.study_items;
    if (round === 0) related = res.related_context.related_chapter_cards;
    if (items.length >= total || merged.added === 0) break;
  }
  if (items.length < total) {
    throw new Error(`The server returned ${items.length} of ${total} study items. Retry so that nothing is missed.`);
  }
  return { items, related };
}
