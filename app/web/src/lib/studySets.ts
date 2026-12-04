import { apiFetch, errorMessage, SEARCH_QUERY_MAX } from "./api";
import type { StudySetSaveResponse, StudySetSummary } from "./types";

/** Maximum ids per request accepted by POST /api/study-sets and POST /api/study-sets/{id}/items. */
const ITEM_CHUNK = 5000;

export interface SaveStudySetResult {
  studySet: StudySetSummary;
  /** Items in the set after the save. */
  itemCount: number;
  /** Ids the server reported as not existing. */
  skippedIds: string[];
}

export async function listStudySets(): Promise<StudySetSummary[]> {
  const res = await apiFetch<{ study_sets: StudySetSummary[] }>("/api/study-sets");
  return res.study_sets;
}

/**
 * Create a set, or write into the existing set of the same name.
 * replace = false appends (merge); replace = true replaces every item of the existing set.
 */
export async function saveStudySet(input: {
  name: string;
  query: string;
  itemIds: string[];
  replace: boolean;
}): Promise<SaveStudySetResult> {
  const ids = Array.from(new Set(input.itemIds.filter(Boolean)));
  // The server stores a query of up to 200 characters, the same limit as the search box, so a searched query
  // always fits and is never dropped.
  const query = input.query.trim().slice(0, SEARCH_QUERY_MAX);
  const res = await apiFetch<StudySetSaveResponse>("/api/study-sets", {
    method: "POST",
    body: JSON.stringify({
      name: input.name.trim(),
      query,
      item_ids: ids.slice(0, ITEM_CHUNK),
      replace_items: input.replace,
    }),
  });
  const skipped = [...(res.skipped_ids || [])];
  let itemCount = res.study_set.item_count;
  for (let i = ITEM_CHUNK; i < ids.length; i += ITEM_CHUNK) {
    try {
      const more = await apiFetch<{ ok: boolean; item_count: number; skipped_ids?: string[] }>(
        `/api/study-sets/${res.study_set.study_set_id}/items`,
        { method: "POST", body: JSON.stringify({ item_ids: ids.slice(i, i + ITEM_CHUNK) }) }
      );
      itemCount = more.item_count;
      skipped.push(...(more.skipped_ids || []));
    } catch (err) {
      throw new Error(
        `Saved the first ${i} of ${ids.length} items, then failed: ${errorMessage(err, "request failed")}. ` +
          "Save again and choose Merge to add the rest."
      );
    }
  }
  return { studySet: res.study_set, itemCount, skippedIds: skipped };
}
