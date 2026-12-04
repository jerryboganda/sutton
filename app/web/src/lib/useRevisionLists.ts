import { useEffect, useRef, useState } from "react";
import { apiFetch } from "./api";
import type { ChapterSummary, StudySetSummary, UserFolder } from "./types";

/**
 * Chapter, study-set and folder lists for the FSRS / TOACS filter dropdowns.
 * A failed list is reported (never shown as an empty dropdown), and the lists refresh each time the view
 * becomes active because sets and folders are created in other tabs.
 */
export function useRevisionLists(active: boolean) {
  const [chapters, setChapters] = useState<ChapterSummary[]>([]);
  const [studySets, setStudySets] = useState<StudySetSummary[]>([]);
  const [folders, setFolders] = useState<UserFolder[]>([]);
  const [listsError, setListsError] = useState("");
  const seq = useRef(0);

  async function reload() {
    const id = ++seq.current;
    const [ch, ss, fl] = await Promise.allSettled([
      apiFetch<{ chapters: ChapterSummary[] }>("/api/chapters"),
      apiFetch<{ study_sets: StudySetSummary[] }>("/api/study-sets"),
      apiFetch<{ folders: UserFolder[] }>("/api/folders"),
    ]);
    if (id !== seq.current) return;
    const failed: string[] = [];
    if (ch.status === "fulfilled") setChapters(ch.value.chapters);
    else failed.push("chapter");
    if (ss.status === "fulfilled") setStudySets(ss.value.study_sets);
    else failed.push("study set");
    if (fl.status === "fulfilled") setFolders(fl.value.folders);
    else failed.push("folder");
    setListsError(failed.length > 0 ? `The ${failed.join(", ")} filter list could not be loaded.` : "");
  }

  useEffect(() => {
    if (active) void reload();
  }, [active]);

  return { chapters, studySets, folders, listsError, reloadLists: reload };
}
