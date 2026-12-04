"""SQLite database helpers for read-only Knowledge Base and persistent User/FSRS state."""

from __future__ import annotations

import os
import sqlite3
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class AppSettings:
    kb_db_path: Path
    users_db_path: Path
    media_root: Path
    secret_key: str
    cookie_secure: bool
    x_accel_enabled: bool

    @classmethod
    def from_env(cls) -> "AppSettings":
        root = Path(os.environ.get("SUTTON_DATA_ROOT", r"c:\Users\Admin\Desktop\Sutton\data"))
        return cls(
            kb_db_path=Path(os.environ.get("SUTTON_KB_DB", str(root / "sutton_kb.db"))),
            users_db_path=Path(os.environ.get("SUTTON_USERS_DB", str(root / "sutton_users.db"))),
            media_root=Path(os.environ.get("SUTTON_MEDIA_ROOT", str(root / "media"))),
            secret_key=os.environ.get("SUTTON_SECRET_KEY", "dev-local-only-change-in-production"),
            cookie_secure=os.environ.get("SUTTON_COOKIE_SECURE", "0") == "1",
            x_accel_enabled=os.environ.get("SUTTON_X_ACCEL", "0") == "1",
        )


def open_kb(settings: AppSettings) -> sqlite3.Connection:
    """Open short-lived read-only connection to Sutton Knowledge Base DB."""
    uri = f"file:{settings.kb_db_path.as_posix()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    return conn


def open_users(settings: AppSettings) -> sqlite3.Connection:
    """Open connection to persistent Users/FSRS DB with WAL mode."""
    settings.users_db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(settings.users_db_path, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON;")
    return conn


def init_users_db(settings: AppSettings) -> None:
    """Create persistent multi-user, invite, progress, FSRS, and TOACS tables."""
    with open_users(settings) as conn:
        conn.executescript(
            """
            PRAGMA journal_mode=WAL;
            PRAGMA synchronous=NORMAL;

            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY AUTOINCREMENT,
                email TEXT NOT NULL UNIQUE,
                full_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'resident',
                is_active INTEGER NOT NULL DEFAULT 1,
                exam_profile TEXT NOT NULL DEFAULT 'FCPS Part 2 Diagnostic Radiology',
                exam_date TEXT,
                daily_goal INTEGER NOT NULL DEFAULT 25,
                dedup_ch91_92 INTEGER NOT NULL DEFAULT 1,
                theme TEXT NOT NULL DEFAULT 'light',
                last_card_id TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS invites (
                invite_id INTEGER PRIMARY KEY AUTOINCREMENT,
                token_hash TEXT NOT NULL UNIQUE,
                email_hint TEXT,
                role TEXT NOT NULL DEFAULT 'resident',
                note TEXT,
                created_by INTEGER REFERENCES users(user_id),
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                expires_at TEXT NOT NULL,
                redeemed_by INTEGER REFERENCES users(user_id),
                redeemed_at TEXT
            );

            CREATE TABLE IF NOT EXISTS user_sessions (
                session_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                expires_at TEXT NOT NULL
            );

            -- Failed sign-in attempts per (normalised) email, unknown emails included so the response never
            -- reveals which addresses have an account. Rows older than the lock-out window are purged.
            CREATE TABLE IF NOT EXISTS login_failures (
                email TEXT NOT NULL,
                failed_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_login_failures_email ON login_failures(email, failed_at);

            CREATE TABLE IF NOT EXISTS user_card_progress (
                user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                card_id TEXT NOT NULL,
                mastered INTEGER NOT NULL DEFAULT 0,
                bookmarked INTEGER NOT NULL DEFAULT 0,
                personal_note TEXT DEFAULT '',
                views INTEGER NOT NULL DEFAULT 0,
                last_viewed_at TEXT NOT NULL DEFAULT (datetime('now')),
                PRIMARY KEY (user_id, card_id)
            );

            CREATE TABLE IF NOT EXISTS fsrs_states (
                user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                flashcard_id TEXT NOT NULL,
                card_id TEXT NOT NULL,
                state TEXT NOT NULL DEFAULT 'new',
                stability REAL NOT NULL DEFAULT 0.0,
                difficulty REAL NOT NULL DEFAULT 5.0,
                reps INTEGER NOT NULL DEFAULT 0,
                lapses INTEGER NOT NULL DEFAULT 0,
                due_at TEXT NOT NULL DEFAULT (datetime('now')),
                last_reviewed_at TEXT,
                PRIMARY KEY (user_id, flashcard_id)
            );

            -- Per-user flashcard flags that sit beside (never inside) the FSRS schedule:
            -- saved  = "review this later" (filterable, no effect on intervals)
            -- hidden = "Never": the flashcard is excluded from every queue until restored
            CREATE TABLE IF NOT EXISTS fsrs_card_flags (
                user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                flashcard_id TEXT NOT NULL,
                saved INTEGER NOT NULL DEFAULT 0,
                hidden INTEGER NOT NULL DEFAULT 0,
                saved_at TEXT,
                hidden_at TEXT,
                PRIMARY KEY (user_id, flashcard_id)
            );

            CREATE TABLE IF NOT EXISTS toacs_attempts (
                attempt_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                card_id TEXT NOT NULL,
                grade TEXT NOT NULL,
                elapsed_sec INTEGER NOT NULL DEFAULT 0,
                timer_mode_sec INTEGER NOT NULL DEFAULT 180,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS user_folders (
                folder_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                color TEXT NOT NULL DEFAULT 'amber',
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(user_id, name)
            );

            CREATE TABLE IF NOT EXISTS user_highlights (
                highlight_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                card_id TEXT NOT NULL,
                section_key TEXT NOT NULL,
                item_index INTEGER NOT NULL DEFAULT 0,
                start_offset INTEGER NOT NULL DEFAULT 0,
                end_offset INTEGER NOT NULL DEFAULT 0,
                quote_text TEXT NOT NULL,
                color TEXT NOT NULL DEFAULT 'amber',
                folder_id INTEGER REFERENCES user_folders(folder_id) ON DELETE SET NULL,
                custom_tag TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS user_card_notes (
                note_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                card_id TEXT NOT NULL,
                folder_id INTEGER REFERENCES user_folders(folder_id) ON DELETE SET NULL,
                color TEXT NOT NULL DEFAULT 'amber',
                custom_tag TEXT NOT NULL DEFAULT '',
                body TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS user_custom_flashcards (
                custom_fc_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                card_id TEXT NOT NULL,
                highlight_id INTEGER REFERENCES user_highlights(highlight_id) ON DELETE SET NULL,
                folder_id INTEGER REFERENCES user_folders(folder_id) ON DELETE SET NULL,
                front TEXT NOT NULL,
                back TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            );

            CREATE TABLE IF NOT EXISTS user_study_sets (
                study_set_id INTEGER PRIMARY KEY AUTOINCREMENT,
                user_id INTEGER NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                query TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(user_id, name)
            );

            CREATE TABLE IF NOT EXISTS user_study_set_items (
                study_set_id INTEGER NOT NULL REFERENCES user_study_sets(study_set_id) ON DELETE CASCADE,
                item_id TEXT NOT NULL,
                item_order INTEGER NOT NULL DEFAULT 0,
                added_at TEXT NOT NULL DEFAULT (datetime('now')),
                PRIMARY KEY (study_set_id, item_id)
            );

            CREATE INDEX IF NOT EXISTS idx_fsrs_due ON fsrs_states(user_id, due_at);
            CREATE INDEX IF NOT EXISTS idx_fsrs_flags_user ON fsrs_card_flags(user_id, hidden, saved);
            CREATE INDEX IF NOT EXISTS idx_sessions_user ON user_sessions(user_id);
            CREATE INDEX IF NOT EXISTS idx_toacs_user ON toacs_attempts(user_id, created_at DESC);
            CREATE INDEX IF NOT EXISTS idx_hl_user_card ON user_highlights(user_id, card_id);
            CREATE INDEX IF NOT EXISTS idx_hl_user_cat ON user_highlights(user_id, color, folder_id);
            CREATE INDEX IF NOT EXISTS idx_notes_user_card ON user_card_notes(user_id, card_id);
            CREATE INDEX IF NOT EXISTS idx_folders_user ON user_folders(user_id);
            CREATE INDEX IF NOT EXISTS idx_custom_fc_user ON user_custom_flashcards(user_id, card_id);
            CREATE INDEX IF NOT EXISTS idx_study_sets_user ON user_study_sets(user_id);
            """
        )
