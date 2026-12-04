"""The search is prepared ahead of the first reader, once, and again when the KB file is replaced."""

from __future__ import annotations

import os
import sqlite3
import sys
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from backend import kb_search, lexicon, main
from backend.db import AppSettings

from test_acronym_senses import book  # noqa: F401  (the synthetic book fixture)


def _identity(settings: AppSettings) -> tuple[str, int, int]:
    con = sqlite3.connect(f"file:{settings.kb_db_path.as_posix()}?mode=ro", uri=True)
    try:
        ident = lexicon.kb_identity(con)
    finally:
        con.close()
    assert ident is not None
    return ident


def _wait_for(condition, seconds: float = 15.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.05)
    return False


def test_concurrent_requests_share_one_build() -> None:
    built: list[int] = []
    store: dict[str, object] = {}
    started = threading.Event()
    release = threading.Event()

    def build() -> object:
        built.append(1)
        started.set()
        release.wait(5)
        store["value"] = object()
        return store["value"]

    results: list[object] = []
    threads = [
        threading.Thread(target=lambda: results.append(lexicon.build_once(("test", 1), lambda: store.get("value"), build)))
        for _ in range(6)
    ]
    for t in threads:
        t.start()
    assert started.wait(5)
    time.sleep(0.1)  # the other five are now waiting at the gate
    release.set()
    for t in threads:
        t.join(5)
    assert len(built) == 1 and len(results) == 6 and all(r is store["value"] for r in results)

    # a failed build is not remembered: the next caller builds again
    def failing() -> object:
        raise sqlite3.DatabaseError("file is being replaced")

    with pytest.raises(sqlite3.DatabaseError):
        lexicon.build_once(("test", 2), lambda: None, failing)
    assert lexicon.build_once(("test", 2), lambda: None, lambda: "ok") == "ok"


def test_search_is_prepared_at_start_and_after_a_kb_replacement(
    book: tuple[TestClient, AppSettings], monkeypatch: pytest.MonkeyPatch  # noqa: F811
) -> None:
    settings = book[1]
    monkeypatch.setattr(main, "KB_WATCH_SECONDS", 0.1)
    first = _identity(settings)
    with lexicon._CACHE_LOCK:
        lexicon._CACHE.pop(first, None)
    with kb_search._CACHE_LOCK:
        kb_search._META_CACHE.pop(first, None)

    with TestClient(main.create_app(settings)):  # entering runs the start-up hook; no request is made
        assert _wait_for(lambda: first in lexicon._CACHE and first in kb_search._META_CACHE)
        # a new build replaces the file: same path, new modification time
        stamp = time.time() + 5
        os.utime(settings.kb_db_path, (stamp, stamp))
        second = _identity(settings)
        assert second != first
        assert _wait_for(lambda: second in lexicon._CACHE and second in kb_search._META_CACHE)
