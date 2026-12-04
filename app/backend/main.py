"""FastAPI backend for the private Sutton FCPS Part 2 Diagnostic Radiology study app."""

from __future__ import annotations

import json
import mimetypes
import os
import random
import re
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field, field_validator

from .auth import (
    SESSION_COOKIE_NAME,
    authenticate_user,
    change_password,
    clear_login_failures,
    create_invite,
    get_session_user,
    inspect_invite,
    login_lockout_seconds,
    purge_expired_sessions,
    record_login_failure,
    redeem_invite_atomic,
    revoke_session,
)
from .db import AppSettings, init_users_db, open_kb, open_users
from .fsrs import schedule_fsrs_review
from .kb_search import (
    _has_table,
    build_topic_dossier_html,
    build_topic_dossier_markdown,
    existing_item_ids,
    get_card_or_packet_detail,
    get_chapter_items,
    get_item_figures,
    get_item_sources,
    get_item_term_marks,
    item_exists,
    match_entity_ids,
    plan_summary,
    resolve_target_card_ids,
    search_kb,
    warm_caches,
)
from .lexicon import prefetch_file

# how often each server process checks whether the KB file was replaced by a new build
KB_WATCH_SECONDS = 20.0
# how often the unchanged KB file is read through again, so that it stays in the operating system's cache
KB_REREAD_SECONDS = 300.0


class LoginBody(BaseModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=200)


class ChangePasswordBody(BaseModel):
    current_password: str = Field(max_length=200)
    new_password: str = Field(min_length=8, max_length=200)


def _clean_exam_date(value: str | None) -> str | None:
    """Blank stays blank (the profile form uses it to clear the date); anything else must be a real calendar date
    (YYYY-MM-DD), because the FSRS scheduler and the "days to exam" counter both read it back as one."""
    if value is None:
        return None
    text = value.strip()
    if not text:
        return ""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        raise ValueError("Exam date must be a valid date in YYYY-MM-DD format.")


def local_day_bounds(now_utc: datetime, tz_offset: int) -> tuple[datetime, datetime]:
    """UTC start and end of the reader's current calendar day.

    tz_offset is minutes behind UTC, the sign JavaScript's Date.getTimezoneOffset() uses (UTC+5 is -300)."""
    local_now = now_utc - timedelta(minutes=tz_offset)
    start = local_now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(minutes=tz_offset)
    return start, start + timedelta(days=1)


class AcceptInviteBody(BaseModel):
    token: str = Field(max_length=200)
    email: str = Field(max_length=254)
    full_name: str = Field(max_length=120)
    password: str = Field(min_length=8, max_length=200)
    exam_profile: str = Field(default="FCPS Part 2 Diagnostic Radiology", max_length=120)
    exam_date: str | None = Field(default=None, max_length=32)

    @field_validator("exam_date")
    @classmethod
    def _check_exam_date(cls, v: str | None) -> str | None:
        return _clean_exam_date(v)


class ProfilePatchBody(BaseModel):
    full_name: str | None = Field(default=None, max_length=120)
    exam_profile: str | None = Field(default=None, max_length=120)
    exam_date: str | None = Field(default=None, max_length=32)
    daily_goal: int | None = Field(default=None, ge=5, le=200)
    dedup_ch91_92: bool | None = None
    theme: str | None = None

    @field_validator("exam_date")
    @classmethod
    def _check_exam_date(cls, v: str | None) -> str | None:
        return _clean_exam_date(v)


class CreateInviteBody(BaseModel):
    email_hint: str | None = Field(default=None, max_length=254)
    role: str = Field(default="resident", pattern="^(resident|admin)$")
    note: str = Field(default="", max_length=500)
    expires_hours: int = Field(default=168, ge=1, le=720)


class AdminUserPatchBody(BaseModel):
    is_active: bool | None = None
    role: str | None = Field(default=None, pattern="^(resident|admin)$")


class CardProgressBody(BaseModel):
    mastered: bool | None = None
    bookmarked: bool | None = None
    personal_note: str | None = Field(default=None, max_length=4000)
    mark_viewed: bool = False


class FSRSReviewBody(BaseModel):
    flashcard_id: str
    rating: int = Field(ge=1, le=4)


class FSRSFlagBody(BaseModel):
    """Save-for-later and Never toggles for one flashcard. Send only the flag(s) being changed."""

    flashcard_id: str = Field(min_length=1, max_length=64)
    saved: bool | None = None
    hidden: bool | None = None


class TOACSAttemptBody(BaseModel):
    card_id: str
    grade: str = Field(pattern="^(pass|borderline|fail)$")
    elapsed_sec: int = Field(ge=0, le=3600)
    timer_mode_sec: int = Field(default=180, ge=0, le=1800)


HIGHLIGHT_COLOR_PATTERN = "^(amber|cyan|rose|emerald|violet)$"


class FolderCreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    color: str = Field(default="amber", pattern=HIGHLIGHT_COLOR_PATTERN)


class FolderPatchBody(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=60)
    color: str | None = Field(default=None, pattern=HIGHLIGHT_COLOR_PATTERN)


class HighlightCreateBody(BaseModel):
    section_key: str = Field(min_length=1, max_length=60)
    item_index: int = Field(default=0, ge=0, le=500)
    start_offset: int = Field(default=0, ge=0, le=50000)
    end_offset: int = Field(default=0, ge=0, le=50000)
    quote_text: str = Field(min_length=1, max_length=2000)
    color: str = Field(default="amber", pattern=HIGHLIGHT_COLOR_PATTERN)
    folder_id: int | None = None
    custom_tag: str = Field(default="", max_length=60)
    note: str = Field(default="", max_length=2000)


class HighlightPatchBody(BaseModel):
    color: str | None = Field(default=None, pattern=HIGHLIGHT_COLOR_PATTERN)
    folder_id: int | None = None
    clear_folder: bool = False
    custom_tag: str | None = Field(default=None, max_length=60)
    note: str | None = Field(default=None, max_length=2000)


class NoteCreateBody(BaseModel):
    body: str = Field(min_length=1, max_length=4000)
    color: str = Field(default="amber", pattern=HIGHLIGHT_COLOR_PATTERN)
    folder_id: int | None = None
    custom_tag: str = Field(default="", max_length=60)


class NotePatchBody(BaseModel):
    body: str | None = Field(default=None, min_length=1, max_length=4000)
    color: str | None = Field(default=None, pattern=HIGHLIGHT_COLOR_PATTERN)
    folder_id: int | None = None
    clear_folder: bool = False
    custom_tag: str | None = Field(default=None, max_length=60)


class PromoteHighlightBody(BaseModel):
    front: str | None = Field(default=None, max_length=500)
    back: str | None = Field(default=None, max_length=2000)


class StudySetCreateBody(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    query: str = Field(default="", max_length=200)
    item_ids: list[str] = Field(default_factory=list, max_length=5000)
    replace_items: bool = False


class StudySetItemsBody(BaseModel):
    item_ids: list[str] = Field(min_length=1, max_length=5000)


class ToacsNextBody(BaseModel):
    tier: int | None = None
    volume: int | None = None
    chapter_id: str | None = None
    q: str = Field(default="", max_length=200)
    exact: bool = False
    study_set_id: int | None = None
    folder_id: int | None = None
    bookmarked_only: bool = False
    images_only: bool | None = None
    exclude_ids: list[str] = Field(default_factory=list, max_length=5000)
    exclude_card_id: str | None = None


def _validate_user_folder(udb: sqlite3.Connection, uid: int, folder_id: int | None) -> int | None:
    if folder_id is None:
        return None
    row = udb.execute(
        "SELECT folder_id FROM user_folders WHERE folder_id = ? AND user_id = ?", (folder_id, uid)
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Folder not found.")
    return int(row["folder_id"])


def _fetch_user_folders(udb: sqlite3.Connection, uid: int) -> list[dict[str, Any]]:
    rows = udb.execute(
        """
        SELECT f.*,
               (SELECT COUNT(*) FROM user_highlights h WHERE h.folder_id = f.folder_id AND h.user_id = f.user_id) AS highlight_count,
               (SELECT COUNT(*) FROM user_card_notes n WHERE n.folder_id = f.folder_id AND n.user_id = f.user_id) AS note_count
        FROM user_folders f
        WHERE f.user_id = ?
        ORDER BY f.name COLLATE NOCASE ASC
        """,
        (uid,),
    ).fetchall()
    return [dict(r) for r in rows]


def _fetch_highlights(
    udb: sqlite3.Connection,
    uid: int,
    *,
    card_id: str | None = None,
    highlight_id: int | None = None,
    folder_id: int | None = None,
    color: str | None = None,
    q: str = "",
) -> list[dict[str, Any]]:
    clauses = ["h.user_id = ?"]
    params: list[Any] = [uid]
    if card_id:
        clauses.append("h.card_id = ?")
        params.append(card_id)
    if highlight_id is not None:
        clauses.append("h.highlight_id = ?")
        params.append(highlight_id)
    if folder_id is not None:
        clauses.append("h.folder_id = ?")
        params.append(folder_id)
    if color:
        clauses.append("h.color = ?")
        params.append(color)
    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append("(h.quote_text LIKE ? OR h.note LIKE ? OR h.custom_tag LIKE ?)")
        params.extend([like, like, like])
    rows = udb.execute(
        f"""
        SELECT h.*, f.name AS folder_name, f.color AS folder_color,
               cf.custom_fc_id IS NOT NULL AS promoted_to_fsrs
        FROM user_highlights h
        LEFT JOIN user_folders f ON f.folder_id = h.folder_id
        LEFT JOIN user_custom_flashcards cf ON cf.highlight_id = h.highlight_id AND cf.user_id = h.user_id
        WHERE {' AND '.join(clauses)}
        ORDER BY h.item_index ASC, h.start_offset ASC, h.highlight_id DESC
        """,
        params,
    ).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["promoted_to_fsrs"] = bool(d["promoted_to_fsrs"])
        out.append(d)
    return out


def _fetch_notes(
    udb: sqlite3.Connection,
    uid: int,
    *,
    card_id: str | None = None,
    note_id: int | None = None,
    folder_id: int | None = None,
    color: str | None = None,
    q: str = "",
) -> list[dict[str, Any]]:
    clauses = ["n.user_id = ?"]
    params: list[Any] = [uid]
    if card_id:
        clauses.append("n.card_id = ?")
        params.append(card_id)
    if note_id is not None:
        clauses.append("n.note_id = ?")
        params.append(note_id)
    if folder_id is not None:
        clauses.append("n.folder_id = ?")
        params.append(folder_id)
    if color:
        clauses.append("n.color = ?")
        params.append(color)
    if q.strip():
        like = f"%{q.strip()}%"
        clauses.append("(n.body LIKE ? OR n.custom_tag LIKE ?)")
        params.extend([like, like])
    rows = udb.execute(
        f"""
        SELECT n.*, f.name AS folder_name, f.color AS folder_color
        FROM user_card_notes n
        LEFT JOIN user_folders f ON f.folder_id = n.folder_id
        WHERE {' AND '.join(clauses)}
        ORDER BY n.updated_at DESC, n.note_id DESC
        """,
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def _sanitize_user(u: dict[str, Any]) -> dict[str, Any]:
    out = dict(u)
    out.pop("password_hash", None)
    days_to_exam: int | None = None
    if out.get("exam_date"):
        try:
            days_to_exam = (date.fromisoformat(out["exam_date"][:10]) - datetime.now(timezone.utc).date()).days
        except ValueError:
            days_to_exam = None
    out["days_to_exam"] = days_to_exam
    out["dedup_ch91_92"] = bool(out.get("dedup_ch91_92", 1))
    out["is_active"] = bool(out.get("is_active", 1))
    return out


def create_app(settings: AppSettings | None = None) -> FastAPI:
    cfg = settings or AppSettings.from_env()
    init_users_db(cfg)

    def _keep_search_warm(stop: threading.Event) -> None:
        """Prepare the search for the KB file at start-up and again whenever the file is replaced by a new
        build, so that no reader's search has to wait for it (about 2 s, far more on a cold disk)."""
        warm: tuple[int, int] | None = None
        read_at = 0.0
        while not stop.is_set():
            try:
                # the file is only looked at, not opened, unless it changed: an open handle would get in the
                # way of a build that replaces the file on Windows
                st = cfg.kb_db_path.stat()
                seen = (st.st_mtime_ns, st.st_size)
                if seen != warm:
                    kb = open_kb(cfg)
                    try:
                        warm_caches(kb)
                    finally:
                        kb.close()
                    warm, read_at = seen, time.monotonic()
                elif os.name != "nt" and time.monotonic() - read_at >= KB_REREAD_SECONDS:
                    # a busy host drops an idle file from its cache; the next search would then crawl
                    prefetch_file(str(cfg.kb_db_path))
                    read_at = time.monotonic()
            except Exception:  # noqa: BLE001 - missing, or caught half-way through a replacement: try again next round
                pass
            stop.wait(KB_WATCH_SECONDS)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        try:
            purge_expired_sessions(cfg)
        except Exception:  # noqa: BLE001 - housekeeping only; never keep the API from starting
            pass
        stop = threading.Event()
        threading.Thread(target=_keep_search_warm, args=(stop,), name="sutton-search-warmup", daemon=True).start()
        try:
            yield
        finally:
            stop.set()

    app = FastAPI(title="Sutton FCPS Diagnostic Radiology API", docs_url=None, redoc_url=None, lifespan=lifespan)
    app.state.settings = cfg

    @app.exception_handler(OverflowError)
    async def _integer_too_large(_request: Request, _exc: OverflowError) -> JSONResponse:
        # an id past SQLite's 64-bit range can never match a row: a bad request, not a server fault
        return JSONResponse(status_code=422, content={"detail": "A number in the request is out of range."})

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Robots-Tag"] = "noindex, nofollow"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    def require_user(request: Request) -> dict[str, Any]:
        token = request.cookies.get(SESSION_COOKIE_NAME)
        user = get_session_user(cfg, token)
        if not user:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required.")
        return _sanitize_user(user)

    def require_admin(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        if user.get("role") != "admin":
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Admin access required.")
        return user

    def _set_session_cookie(resp: Response, token: str) -> None:
        resp.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=token,
            httponly=True,
            samesite="lax",
            secure=cfg.cookie_secure,
            max_age=14 * 86400,
            path="/",
        )

    @app.get("/robots.txt", response_class=PlainTextResponse)
    def robots_txt() -> str:
        return "User-agent: *\nDisallow: /\n"

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    # ---- Auth (strictly invite-only; no public registration endpoint) ----

    def _too_many_attempts(wait: int) -> HTTPException:
        minutes = max(1, -(-wait // 60))
        return HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Too many failed attempts. Try again in {minutes} minute{'s' if minutes != 1 else ''}.",
            headers={"Retry-After": str(wait)},
        )

    @app.post("/api/auth/login")
    def login(body: LoginBody, response: Response) -> dict[str, Any]:
        wait = login_lockout_seconds(cfg, body.email)
        if wait:
            raise _too_many_attempts(wait)
        res = authenticate_user(cfg, email=body.email, password=body.password)
        if not res:
            record_login_failure(cfg, body.email)
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid email or password.")
        clear_login_failures(cfg, body.email)
        _set_session_cookie(response, res["session_token"])
        return {"user": _sanitize_user(res["user"])}

    @app.post("/api/auth/change-password")
    def change_own_password(
        body: ChangePasswordBody, request: Request, user: dict[str, Any] = Depends(require_user)
    ) -> dict[str, bool]:
        # Guessing the current password from a stolen session is still password guessing: same lock-out as sign-in.
        wait = login_lockout_seconds(cfg, user["email"])
        if wait:
            raise _too_many_attempts(wait)
        try:
            change_password(
                cfg,
                user_id=user["user_id"],
                current_password=body.current_password,
                new_password=body.new_password,
                keep_session_token=request.cookies.get(SESSION_COOKIE_NAME),
            )
        except PermissionError as exc:
            record_login_failure(cfg, user["email"])
            # 400, not 401: the app treats a 401 as "signed out"
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        clear_login_failures(cfg, user["email"])
        return {"ok": True}

    @app.post("/api/auth/logout")
    def logout(request: Request, response: Response) -> dict[str, bool]:
        revoke_session(cfg, request.cookies.get(SESSION_COOKIE_NAME))
        response.delete_cookie(SESSION_COOKIE_NAME, path="/")
        return {"ok": True}

    @app.get("/api/auth/me")
    def auth_me(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        return {"user": user}

    @app.patch("/api/auth/profile")
    def update_profile(body: ProfilePatchBody, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        fields: list[str] = []
        vals: list[Any] = []
        if body.full_name is not None:
            if not body.full_name.strip():
                raise HTTPException(status_code=422, detail="Full name cannot be empty.")
            fields.append("full_name = ?")
            vals.append(body.full_name.strip())
        if body.exam_profile is not None:
            if not body.exam_profile.strip():
                raise HTTPException(status_code=422, detail="Exam profile cannot be empty.")
            fields.append("exam_profile = ?")
            vals.append(body.exam_profile.strip())
        if body.exam_date is not None:
            # already validated by the body model; blank clears it
            fields.append("exam_date = ?")
            vals.append(body.exam_date or None)
        if body.daily_goal is not None:
            fields.append("daily_goal = ?")
            vals.append(body.daily_goal)
        if body.dedup_ch91_92 is not None:
            fields.append("dedup_ch91_92 = ?")
            vals.append(1 if body.dedup_ch91_92 else 0)
        if body.theme is not None and body.theme in ("light", "dark"):
            fields.append("theme = ?")
            vals.append(body.theme)

        if fields:
            vals.append(user["user_id"])
            with open_users(cfg) as conn:
                conn.execute(f"UPDATE users SET {', '.join(fields)} WHERE user_id = ?", vals)
                conn.commit()
                updated = conn.execute("SELECT * FROM users WHERE user_id = ?", (user["user_id"],)).fetchone()
            return {"user": _sanitize_user(dict(updated))}
        return {"user": user}

    @app.get("/api/auth/invite/{token}")
    def check_invite(token: str) -> dict[str, Any]:
        inv = inspect_invite(cfg, token)
        if not inv:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invite is invalid or expired.")
        return {"valid": True, "email_hint": inv["email_hint"], "role": inv["role"], "expires_at": inv["expires_at"]}

    @app.post("/api/auth/accept-invite")
    def accept_invite(body: AcceptInviteBody, response: Response) -> dict[str, Any]:
        try:
            res = redeem_invite_atomic(
                cfg,
                raw_token=body.token,
                email=body.email,
                full_name=body.full_name,
                password=body.password,
                exam_profile=body.exam_profile,
                exam_date=body.exam_date,
            )
        except PermissionError as exc:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
        _set_session_cookie(response, res["session_token"])
        return {"user": _sanitize_user(res["user"])}

    # ---- Admin Management ----

    @app.post("/api/admin/invites")
    def admin_create_invite(body: CreateInviteBody, admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
        inv = create_invite(
            cfg,
            created_by=admin["user_id"],
            email_hint=body.email_hint,
            role=body.role,
            note=body.note,
            expires_hours=body.expires_hours,
        )
        return inv

    @app.get("/api/admin/invites")
    def admin_list_invites(admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
        with open_users(cfg) as conn:
            rows = conn.execute(
                """
                SELECT i.invite_id, i.email_hint, i.role, i.note, i.created_at, i.expires_at, i.redeemed_at,
                       u.email AS redeemed_email, u.full_name AS redeemed_name
                FROM invites i
                LEFT JOIN users u ON u.user_id = i.redeemed_by
                ORDER BY i.invite_id DESC
                LIMIT 100
                """
            ).fetchall()
            total = conn.execute("SELECT COUNT(*) FROM invites").fetchone()[0]
        # `invites` holds the 100 most recent; `total` lets the page say so when there are more
        return {"invites": [dict(r) for r in rows], "total": int(total)}

    @app.get("/api/admin/users")
    def admin_list_users(admin: dict[str, Any] = Depends(require_admin)) -> dict[str, Any]:
        with open_users(cfg) as conn:
            rows = conn.execute(
                "SELECT user_id, email, full_name, role, is_active, exam_profile, exam_date, created_at FROM users ORDER BY user_id ASC"
            ).fetchall()
        return {"users": [_sanitize_user(dict(r)) for r in rows]}

    @app.patch("/api/admin/users/{user_id}")
    def admin_patch_user(
        user_id: int,
        body: AdminUserPatchBody,
        admin: dict[str, Any] = Depends(require_admin),
    ) -> dict[str, Any]:
        if user_id == admin["user_id"] and body.is_active is False:
            raise HTTPException(status_code=400, detail="Cannot deactivate your own admin account.")
        # An admin cannot give up their own admin role either: with only one admin left that would lock everyone
        # out of invites and user management, and nobody could restore it from inside the app.
        if user_id == admin["user_id"] and body.role is not None and body.role != "admin":
            raise HTTPException(status_code=400, detail="Cannot remove your own admin role.")
        with open_users(cfg) as conn:
            if not conn.execute("SELECT 1 FROM users WHERE user_id = ?", (user_id,)).fetchone():
                raise HTTPException(status_code=404, detail="User not found.")
            if body.is_active is not None:
                conn.execute("UPDATE users SET is_active = ? WHERE user_id = ?", (1 if body.is_active else 0, user_id))
                if not body.is_active:
                    conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))
            if body.role is not None:
                conn.execute("UPDATE users SET role = ? WHERE user_id = ?", (body.role, user_id))
            conn.commit()
            row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return {"user": _sanitize_user(dict(row))}

    # ---- Knowledge Base & Reader ----

    @app.get("/api/dashboard")
    def get_dashboard(
        # minutes behind UTC as JavaScript's Date.getTimezoneOffset() reports them (UTC+5 is -300), so that
        # "today" in the daily goal is the reader's calendar day rather than the server's UTC day
        tz_offset: int = Query(default=0, ge=-840, le=840),
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        uid = user["user_id"]
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        day_start, day_end = local_day_bounds(now_dt, tz_offset)
        with open_kb(cfg) as kb, open_users(cfg) as udb:
            kb_stats = kb.execute(
                """
                SELECT
                    (SELECT COUNT(*) FROM chapters) AS total_chapters,
                    (SELECT COUNT(*) FROM cards) AS total_cards,
                    (SELECT COUNT(*) FROM cards WHERE tier = 1) AS tier1_cards,
                    (SELECT COUNT(*) FROM figures) AS total_figures,
                    (SELECT COUNT(*) FROM tables_data) AS total_tables,
                    (SELECT COUNT(*) FROM flowcharts) AS total_flowcharts,
                    (SELECT COUNT(*) FROM flashcards_bank) AS total_flashcards,
                    (SELECT COUNT(*) FROM correlator_entities WHERE spans_both_volumes = 1 AND category != 'modality') AS cross_volume_entities
                """
            ).fetchone()
            tier_breakdown = [
                dict(r)
                for r in kb.execute(
                    "SELECT tier, COUNT(*) AS card_count FROM cards GROUP BY tier ORDER BY tier"
                ).fetchall()
            ]
            last_card = None
            if user.get("last_card_id"):
                r = kb.execute(
                    "SELECT card_id, chapter_id, topic_title, tier FROM cards WHERE card_id = ?",
                    (user["last_card_id"],),
                ).fetchone()
                if not r and _has_table(kb, "packets"):
                    r = kb.execute(
                        "SELECT packet_id AS card_id, chapter_id, topic_title, tier FROM packets WHERE packet_id = ?",
                        (user["last_card_id"],),
                    ).fetchone()
                if r:
                    last_card = dict(r)

            prog_row = udb.execute(
                """
                SELECT
                    SUM(CASE WHEN mastered = 1 THEN 1 ELSE 0 END) AS mastered_count,
                    SUM(CASE WHEN bookmarked = 1 THEN 1 ELSE 0 END) AS bookmarked_count,
                    COUNT(*) AS viewed_count
                FROM user_card_progress WHERE user_id = ?
                """,
                (uid,),
            ).fetchone()
            due_count = udb.execute(
                """
                SELECT COUNT(*) FROM fsrs_states s
                WHERE s.user_id = ? AND s.due_at <= ?
                  AND NOT EXISTS (
                      SELECT 1 FROM fsrs_card_flags f
                      WHERE f.user_id = s.user_id AND f.flashcard_id = s.flashcard_id AND f.hidden = 1
                  )
                """,
                (uid, now_iso),
            ).fetchone()[0]
            reviewed_today = udb.execute(
                """
                SELECT COUNT(*) FROM fsrs_states
                WHERE user_id = ? AND datetime(last_reviewed_at) >= datetime(?) AND datetime(last_reviewed_at) < datetime(?)
                """,
                (uid, day_start.isoformat(), day_end.isoformat()),
            ).fetchone()[0]

            # Flashcards never studied yet and not hidden with "Never": what "Due & New" will serve after the due ones.
            touched = {
                r["flashcard_id"]
                for r in udb.execute(
                    """
                    SELECT flashcard_id FROM fsrs_states WHERE user_id = ?
                    UNION
                    SELECT flashcard_id FROM fsrs_card_flags WHERE user_id = ? AND hidden = 1
                    """,
                    (uid, uid),
                ).fetchall()
            }
            touched_list = [t for t in touched if not t.startswith("CUST_")]
            touched_in_bank = 0
            for i in range(0, len(touched_list), 500):
                chunk = touched_list[i : i + 500]
                touched_in_bank += kb.execute(
                    f"SELECT COUNT(*) FROM flashcards_bank WHERE flashcard_id IN ({','.join('?' for _ in chunk)})", chunk
                ).fetchone()[0]
            custom_new = sum(
                1
                for r in udb.execute("SELECT custom_fc_id FROM user_custom_flashcards WHERE user_id = ?", (uid,)).fetchall()
                if f"CUST_{r['custom_fc_id']}" not in touched
            )
            new_count = int(kb_stats["total_flashcards"]) - touched_in_bank + custom_new
            toacs_recent = [
                dict(r)
                for r in udb.execute(
                    "SELECT card_id, grade, elapsed_sec, timer_mode_sec, created_at FROM toacs_attempts WHERE user_id = ? ORDER BY attempt_id DESC LIMIT 5",
                    (uid,),
                ).fetchall()
            ]

        return {
            "user": user,
            "kb": dict(kb_stats),
            "tier_breakdown": tier_breakdown,
            "last_card": last_card,
            "user_progress": {
                "mastered_count": int(prog_row["mastered_count"] or 0),
                "bookmarked_count": int(prog_row["bookmarked_count"] or 0),
                "viewed_count": int(prog_row["viewed_count"] or 0),
                "fsrs_due_count": int(due_count),
                "fsrs_new_count": max(0, new_count),
                "reviewed_today": int(reviewed_today),
                "toacs_recent": toacs_recent,
            },
        }

    @app.get("/api/chapters")
    def list_chapters(
        tier: int | None = None,
        volume: int | None = None,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        uid = user["user_id"]
        clauses = ["1=1"]
        params: list[Any] = []
        if tier in (1, 2, 3):
            clauses.append("tier = ?")
            params.append(tier)
        if volume in (1, 2):
            clauses.append("volume = ?")
            params.append(volume)

        with open_kb(cfg) as kb, open_users(cfg) as udb:
            ch_rows = [
                dict(r)
                for r in kb.execute(
                    f"SELECT * FROM chapters WHERE {' AND '.join(clauses)} ORDER BY volume, chapter_num, chapter_id",
                    params,
                ).fetchall()
            ]
            prog_rows = udb.execute(
                "SELECT card_id, mastered FROM user_card_progress WHERE user_id = ?", (uid,)
            ).fetchall()
            mastered_ids = {r["card_id"] for r in prog_rows if r["mastered"]}
            card_ch_rows = kb.execute("SELECT card_id, chapter_id FROM cards").fetchall()
            pkt_counts: dict[str, int] = {}
            if _has_table(kb, "packets"):
                for pr in kb.execute("SELECT chapter_id, COUNT(*) AS cnt FROM packets GROUP BY chapter_id").fetchall():
                    pkt_counts[pr["chapter_id"]] = int(pr["cnt"])

        per_ch_mastered: dict[str, int] = {}
        seen_card_ch = set()
        for r in card_ch_rows:
            seen_card_ch.add(r["card_id"])
            if r["card_id"] in mastered_ids:
                per_ch_mastered[r["chapter_id"]] = per_ch_mastered.get(r["chapter_id"], 0) + 1
        for mid in mastered_ids:
            if mid not in seen_card_ch and "_P" in mid:
                ch_guess = mid.split("_P")[0]
                per_ch_mastered[ch_guess] = per_ch_mastered.get(ch_guess, 0) + 1

        for ch in ch_rows:
            ch["mastered_count"] = per_ch_mastered.get(ch["chapter_id"], 0)
            ch["packet_count"] = max(int(ch["card_count"]), pkt_counts.get(ch["chapter_id"], 0))
        return {"chapters": ch_rows}

    @app.get("/api/chapters/{chapter_id}")
    def get_chapter_cards(
        chapter_id: str,
        dedup: bool | None = None,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        with open_kb(cfg) as kb, open_users(cfg) as udb:
            res = get_chapter_items(kb, udb, user, chapter_id, dedup=dedup)
        if not res:
            raise HTTPException(status_code=404, detail="Chapter not found.")
        return res

    @app.get("/api/cards/{card_id}")
    def get_card_detail(card_id: str, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        with open_kb(cfg) as kb, open_users(cfg) as udb:
            res = get_card_or_packet_detail(
                kb,
                udb,
                user,
                card_id,
                fetch_highlights=_fetch_highlights,
                fetch_notes=_fetch_notes,
                fetch_folders=_fetch_user_folders,
            )
        if not res:
            raise HTTPException(status_code=404, detail="Card not found.")
        return res

    @app.get("/api/cards/{card_id}/sources")
    def get_card_sources(card_id: str, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        with open_kb(cfg) as kb:
            res = get_item_sources(kb, card_id)
        if not res:
            raise HTTPException(status_code=404, detail="Card not found.")
        return res

    @app.get("/api/cards/{card_id}/term-marks")
    def card_term_marks(
        card_id: str,
        q: str = Query(min_length=1, max_length=200),
        exact: bool = False,
        loose: bool = False,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        """Where a search is printed in one study item and its source, found by the rules of the search itself."""
        with open_kb(cfg) as kb:
            res = get_item_term_marks(kb, card_id, q=q.strip(), exact=exact, loose=loose)
        if res is None:
            raise HTTPException(status_code=404, detail="Card or packet not found")
        return res

    @app.post("/api/cards/{card_id}/progress")
    def save_card_progress(
        card_id: str,
        body: CardProgressBody,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        uid = user["user_id"]
        with open_kb(cfg) as kb:
            if not item_exists(kb, card_id):
                raise HTTPException(status_code=404, detail="Card not found.")
        with open_users(cfg) as udb:
            existing = udb.execute(
                "SELECT * FROM user_card_progress WHERE user_id = ? AND card_id = ?", (uid, card_id)
            ).fetchone()
            mastered = int(body.mastered) if body.mastered is not None else (existing["mastered"] if existing else 0)
            bookmarked = int(body.bookmarked) if body.bookmarked is not None else (existing["bookmarked"] if existing else 0)
            note = body.personal_note if body.personal_note is not None else (existing["personal_note"] if existing else "")
            views = (existing["views"] if existing else 0) + (1 if body.mark_viewed else 0)
            udb.execute(
                """
                INSERT INTO user_card_progress (user_id, card_id, mastered, bookmarked, personal_note, views, last_viewed_at)
                VALUES (?, ?, ?, ?, ?, ?, datetime('now'))
                ON CONFLICT(user_id, card_id) DO UPDATE SET
                    mastered = excluded.mastered,
                    bookmarked = excluded.bookmarked,
                    personal_note = excluded.personal_note,
                    views = excluded.views,
                    last_viewed_at = datetime('now')
                """,
                (uid, card_id, mastered, bookmarked, note, views),
            )
            if body.mark_viewed:
                udb.execute("UPDATE users SET last_card_id = ? WHERE user_id = ?", (card_id, uid))
            udb.commit()
        return {"mastered": bool(mastered), "bookmarked": bool(bookmarked), "personal_note": note, "views": views}

    # ---- Folders, Persistent Text Highlights, Categorized Notes & Notebook ----

    @app.get("/api/folders")
    def list_folders(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        with open_users(cfg) as udb:
            return {"folders": _fetch_user_folders(udb, user["user_id"])}

    @app.post("/api/folders")
    def create_folder(body: FolderCreateBody, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Folder name cannot be empty.")
        uid = user["user_id"]
        with open_users(cfg) as udb:
            try:
                cur = udb.execute(
                    "INSERT INTO user_folders (user_id, name, color) VALUES (?, ?, ?)",
                    (uid, name, body.color),
                )
                udb.commit()
            except sqlite3.IntegrityError:
                raise HTTPException(status_code=409, detail="A folder with this name already exists.")
            folders = _fetch_user_folders(udb, uid)
            created = next(f for f in folders if f["folder_id"] == cur.lastrowid)
        return {"folder": created}

    @app.patch("/api/folders/{folder_id}")
    def patch_folder(folder_id: int, body: FolderPatchBody, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        uid = user["user_id"]
        with open_users(cfg) as udb:
            _validate_user_folder(udb, uid, folder_id)
            updates: list[str] = []
            vals: list[Any] = []
            if body.name is not None:
                clean = body.name.strip()
                if not clean:
                    raise HTTPException(status_code=400, detail="Folder name cannot be empty.")
                updates.append("name = ?")
                vals.append(clean)
            if body.color is not None:
                updates.append("color = ?")
                vals.append(body.color)
            if updates:
                vals.extend([folder_id, uid])
                try:
                    udb.execute(f"UPDATE user_folders SET {', '.join(updates)} WHERE folder_id = ? AND user_id = ?", vals)
                    udb.commit()
                except sqlite3.IntegrityError:
                    raise HTTPException(status_code=409, detail="Folder name already exists.")
            folders = _fetch_user_folders(udb, uid)
            updated = next(f for f in folders if f["folder_id"] == folder_id)
        return {"folder": updated}

    @app.delete("/api/folders/{folder_id}")
    def delete_folder(folder_id: int, user: dict[str, Any] = Depends(require_user)) -> dict[str, bool]:
        uid = user["user_id"]
        with open_users(cfg) as udb:
            cur = udb.execute("DELETE FROM user_folders WHERE folder_id = ? AND user_id = ?", (folder_id, uid))
            udb.commit()
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail="Folder not found.")
        return {"ok": True}

    @app.post("/api/cards/{card_id}/highlights")
    def create_highlight(
        card_id: str,
        body: HighlightCreateBody,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        uid = user["user_id"]
        # The quote is stored without the spaces a selection often drags along (double-click selects a trailing space
        # in some browsers), so its offsets must move with it: otherwise the mark is later drawn on the first place
        # the same words occur in that paragraph.
        quote = body.quote_text.strip()
        if not quote:
            raise HTTPException(status_code=422, detail="Select some text to highlight.")
        start_offset, end_offset = body.start_offset, body.end_offset
        # 0/0 means "position unknown, find the quote in the text"; a reversed range can never be drawn
        if end_offset < start_offset:
            raise HTTPException(status_code=422, detail="Highlight end must not come before its start.")
        if end_offset - start_offset == len(body.quote_text) and len(quote) != len(body.quote_text):
            start_offset += len(body.quote_text) - len(body.quote_text.lstrip())
            end_offset = start_offset + len(quote)
        with open_kb(cfg) as kb:
            if not item_exists(kb, card_id):
                raise HTTPException(status_code=404, detail="Card not found.")
        with open_users(cfg) as udb:
            fid = _validate_user_folder(udb, uid, body.folder_id)
            cur = udb.execute(
                """
                INSERT INTO user_highlights
                    (user_id, card_id, section_key, item_index, start_offset, end_offset, quote_text, color, folder_id, custom_tag, note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    uid,
                    card_id,
                    body.section_key.strip(),
                    body.item_index,
                    start_offset,
                    end_offset,
                    quote,
                    body.color,
                    fid,
                    body.custom_tag.strip(),
                    body.note.strip(),
                ),
            )
            udb.commit()
            rows = _fetch_highlights(udb, uid, highlight_id=int(cur.lastrowid))
        return {"highlight": rows[0]}

    @app.patch("/api/highlights/{highlight_id}")
    def patch_highlight(
        highlight_id: int,
        body: HighlightPatchBody,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        uid = user["user_id"]
        with open_users(cfg) as udb:
            if not _fetch_highlights(udb, uid, highlight_id=highlight_id):
                raise HTTPException(status_code=404, detail="Highlight not found.")
            updates: list[str] = ["updated_at = datetime('now')"]
            vals: list[Any] = []
            if body.color is not None:
                updates.append("color = ?")
                vals.append(body.color)
            if body.clear_folder:
                updates.append("folder_id = NULL")
            elif body.folder_id is not None:
                fid = _validate_user_folder(udb, uid, body.folder_id)
                updates.append("folder_id = ?")
                vals.append(fid)
            if body.custom_tag is not None:
                updates.append("custom_tag = ?")
                vals.append(body.custom_tag.strip())
            if body.note is not None:
                updates.append("note = ?")
                vals.append(body.note.strip())
            vals.extend([highlight_id, uid])
            udb.execute(f"UPDATE user_highlights SET {', '.join(updates)} WHERE highlight_id = ? AND user_id = ?", vals)
            udb.commit()
            rows = _fetch_highlights(udb, uid, highlight_id=highlight_id)
        return {"highlight": rows[0]}

    @app.delete("/api/highlights/{highlight_id}")
    def delete_highlight(highlight_id: int, user: dict[str, Any] = Depends(require_user)) -> dict[str, bool]:
        uid = user["user_id"]
        with open_users(cfg) as udb:
            cur = udb.execute("DELETE FROM user_highlights WHERE highlight_id = ? AND user_id = ?", (highlight_id, uid))
            udb.commit()
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail="Highlight not found.")
        return {"ok": True}

    @app.post("/api/cards/{card_id}/notes")
    def create_note(card_id: str, body: NoteCreateBody, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        uid = user["user_id"]
        with open_kb(cfg) as kb:
            if not item_exists(kb, card_id):
                raise HTTPException(status_code=404, detail="Card not found.")
        with open_users(cfg) as udb:
            fid = _validate_user_folder(udb, uid, body.folder_id)
            cur = udb.execute(
                "INSERT INTO user_card_notes (user_id, card_id, folder_id, color, custom_tag, body) VALUES (?, ?, ?, ?, ?, ?)",
                (uid, card_id, fid, body.color, body.custom_tag.strip(), body.body.strip()),
            )
            udb.commit()
            rows = _fetch_notes(udb, uid, note_id=int(cur.lastrowid))
        return {"note": rows[0]}

    @app.patch("/api/notes/{note_id}")
    def patch_note(note_id: int, body: NotePatchBody, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        uid = user["user_id"]
        with open_users(cfg) as udb:
            if not _fetch_notes(udb, uid, note_id=note_id):
                raise HTTPException(status_code=404, detail="Note not found.")
            updates: list[str] = ["updated_at = datetime('now')"]
            vals: list[Any] = []
            if body.body is not None:
                updates.append("body = ?")
                vals.append(body.body.strip())
            if body.color is not None:
                updates.append("color = ?")
                vals.append(body.color)
            if body.clear_folder:
                updates.append("folder_id = NULL")
            elif body.folder_id is not None:
                fid = _validate_user_folder(udb, uid, body.folder_id)
                updates.append("folder_id = ?")
                vals.append(fid)
            if body.custom_tag is not None:
                updates.append("custom_tag = ?")
                vals.append(body.custom_tag.strip())
            vals.extend([note_id, uid])
            udb.execute(f"UPDATE user_card_notes SET {', '.join(updates)} WHERE note_id = ? AND user_id = ?", vals)
            udb.commit()
            rows = _fetch_notes(udb, uid, note_id=note_id)
        return {"note": rows[0]}

    @app.delete("/api/notes/{note_id}")
    def delete_note(note_id: int, user: dict[str, Any] = Depends(require_user)) -> dict[str, bool]:
        uid = user["user_id"]
        with open_users(cfg) as udb:
            cur = udb.execute("DELETE FROM user_card_notes WHERE note_id = ? AND user_id = ?", (note_id, uid))
            udb.commit()
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail="Note not found.")
        return {"ok": True}

    @app.post("/api/highlights/{highlight_id}/to-flashcard")
    def promote_highlight_to_flashcard(
        highlight_id: int,
        body: PromoteHighlightBody | None = None,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        uid = user["user_id"]
        with open_users(cfg) as udb:
            rows = _fetch_highlights(udb, uid, highlight_id=highlight_id)
            if not rows:
                raise HTTPException(status_code=404, detail="Highlight not found.")
            hl = rows[0]
            existing = udb.execute(
                "SELECT custom_fc_id, front, back FROM user_custom_flashcards WHERE highlight_id = ? AND user_id = ?",
                (highlight_id, uid),
            ).fetchone()
            if existing:
                return {
                    "flashcard_id": f"CUST_{existing['custom_fc_id']}",
                    "front": existing["front"],
                    "back": existing["back"],
                }

        with open_kb(cfg) as kb:
            c_row = kb.execute("SELECT topic_title, chapter_id FROM cards WHERE card_id = ?", (hl["card_id"],)).fetchone()
            if not c_row and _has_table(kb, "packets"):
                c_row = kb.execute("SELECT topic_title, chapter_id FROM packets WHERE packet_id = ?", (hl["card_id"],)).fetchone()
        topic = c_row["topic_title"] if c_row else hl["card_id"]
        sec_label = hl["section_key"].replace("_", " ").title()
        default_front = f"[{topic}] Highlighted {sec_label} rule — recall key point:"
        default_back = f"{hl['quote_text']}" + (f" (Note: {hl['note']})" if hl.get("note") else "")
        front = (body.front.strip() if body and body.front else "") or default_front
        back = (body.back.strip() if body and body.back else "") or default_back

        with open_users(cfg) as udb:
            cur = udb.execute(
                "INSERT INTO user_custom_flashcards (user_id, card_id, highlight_id, folder_id, front, back) VALUES (?, ?, ?, ?, ?, ?)",
                (uid, hl["card_id"], highlight_id, hl.get("folder_id"), front, back),
            )
            udb.commit()
            fc_id = f"CUST_{cur.lastrowid}"
        return {"flashcard_id": fc_id, "front": front, "back": back}

    def _query_notebook_data(
        uid: int,
        *,
        folder_id: int | None = None,
        color: str | None = None,
        chapter_id: str | None = None,
        tier: int | None = None,
        q: str = "",
    ) -> dict[str, Any]:
        with open_users(cfg) as udb, open_kb(cfg) as kb:
            folders = _fetch_user_folders(udb, uid)
            hls = _fetch_highlights(udb, uid, folder_id=folder_id, color=color, q=q)
            notes = _fetch_notes(udb, uid, folder_id=folder_id, color=color, q=q)
            all_ids = list({x["card_id"] for x in hls} | {x["card_id"] for x in notes})
            meta: dict[str, dict[str, Any]] = {}
            if all_ids:
                ph = ",".join("?" for _ in all_ids)
                for r in kb.execute(
                    f"""
                    SELECT c.card_id, c.chapter_id, c.tier, c.topic_title, ch.title AS chapter_title
                    FROM cards c LEFT JOIN chapters ch ON ch.chapter_id = c.chapter_id
                    WHERE c.card_id IN ({ph})
                    """,
                    all_ids,
                ).fetchall():
                    meta[r["card_id"]] = dict(r)
                missing_ids = [aid for aid in all_ids if aid not in meta]
                if missing_ids and _has_table(kb, "packets"):
                    mph = ",".join("?" for _ in missing_ids)
                    for r in kb.execute(
                        f"""
                        SELECT p.packet_id AS card_id, p.chapter_id, p.tier, p.topic_title, ch.title AS chapter_title
                        FROM packets p LEFT JOIN chapters ch ON ch.chapter_id = p.chapter_id
                        WHERE p.packet_id IN ({mph})
                        """,
                        missing_ids,
                    ).fetchall():
                        meta[r["card_id"]] = dict(r)

        def enrich(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
            out = []
            for it in items:
                m = meta.get(it["card_id"], {})
                if chapter_id and m.get("chapter_id") != chapter_id:
                    continue
                if tier in (1, 2, 3) and m.get("tier") != tier:
                    continue
                out.append(
                    {
                        **it,
                        "chapter_id": m.get("chapter_id", it["card_id"].split("_P")[0]),
                        "chapter_title": m.get("chapter_title", ""),
                        "tier": m.get("tier", 1),
                        "topic_title": m.get("topic_title", it["card_id"]),
                    }
                )
            return out

        return {"folders": folders, "highlights": enrich(hls), "notes": enrich(notes)}

    @app.get("/api/notebook")
    def get_notebook(
        folder_id: int | None = None,
        color: str | None = None,
        chapter_id: str | None = None,
        tier: int | None = None,
        q: str = "",
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        return _query_notebook_data(
            user["user_id"], folder_id=folder_id, color=color, chapter_id=chapter_id, tier=tier, q=q
        )

    @app.get("/api/notebook/export", response_class=PlainTextResponse)
    def export_notebook_markdown(
        folder_id: int | None = None,
        color: str | None = None,
        chapter_id: str | None = None,
        tier: int | None = None,
        q: str = "",
        user: dict[str, Any] = Depends(require_user),
    ) -> Response:
        nb = _query_notebook_data(
            user["user_id"], folder_id=folder_id, color=color, chapter_id=chapter_id, tier=tier, q=q
        )
        lines = [f"# Sutton 8e Revision Notebook — {user['full_name']}", ""]
        by_card: dict[str, dict[str, Any]] = {}
        for h in nb["highlights"]:
            entry = by_card.setdefault(h["card_id"], {"meta": h, "highlights": [], "notes": []})
            entry["highlights"].append(h)
        for n in nb["notes"]:
            entry = by_card.setdefault(n["card_id"], {"meta": n, "highlights": [], "notes": []})
            entry["notes"].append(n)
        for cid, pack in by_card.items():
            m = pack["meta"]
            lines.append(f"## {m['topic_title']} ({m['chapter_id']} · T{m['tier']})")
            for h in pack["highlights"]:
                f_label = f" [{h['folder_name']}]" if h.get("folder_name") else ""
                tag = f" #{h['custom_tag']}" if h.get("custom_tag") else ""
                lines.append(f"- **[{h['color'].upper()}{f_label}{tag}]** \"{h['quote_text']}\"")
                if h.get("note"):
                    lines.append(f"  - Note: {h['note']}")
            for n in pack["notes"]:
                f_label = f" [{n['folder_name']}]" if n.get("folder_name") else ""
                lines.append(f"- **Note [{n['color'].upper()}{f_label}]:** {n['body']}")
            lines.append("")
        return PlainTextResponse(
            "\n".join(lines),
            headers={"Content-Disposition": 'attachment; filename="sutton-fcps-notebook.md"'},
        )

    # ---- Saved Study Sets & Bookmarks ----

    @app.get("/api/study-sets")
    def list_study_sets(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        uid = user["user_id"]
        with open_users(cfg) as udb:
            rows = udb.execute(
                """
                SELECT s.*,
                       (SELECT COUNT(*) FROM user_study_set_items i WHERE i.study_set_id = s.study_set_id) AS item_count
                FROM user_study_sets s
                WHERE s.user_id = ?
                ORDER BY s.updated_at DESC, s.study_set_id DESC
                """,
                (uid,),
            ).fetchall()
            mastered_set = {
                r["card_id"]
                for r in udb.execute("SELECT card_id FROM user_card_progress WHERE user_id = ? AND mastered = 1", (uid,)).fetchall()
            }
            sets_out = []
            for r in rows:
                d = dict(r)
                item_ids = [
                    ir["item_id"]
                    for ir in udb.execute(
                        "SELECT item_id FROM user_study_set_items WHERE study_set_id = ? ORDER BY item_order ASC",
                        (r["study_set_id"],),
                    ).fetchall()
                ]
                d["item_ids"] = item_ids
                d["mastered_count"] = sum(1 for iid in item_ids if iid in mastered_set)
                sets_out.append(d)
        return {"study_sets": sets_out}

    @app.post("/api/study-sets")
    def create_or_save_study_set(body: StudySetCreateBody, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        uid = user["user_id"]
        name = body.name.strip()
        if not name:
            raise HTTPException(status_code=400, detail="Study set name cannot be empty.")
        requested = list(dict.fromkeys(x.strip() for x in body.item_ids if x.strip()))
        with open_kb(cfg) as kb:
            real = existing_item_ids(kb, requested)
        clean_ids = [x for x in requested if x in real]
        skipped_ids = [x for x in requested if x not in real]
        with open_users(cfg) as udb:
            existing = udb.execute(
                "SELECT study_set_id FROM user_study_sets WHERE user_id = ? AND name = ?",
                (uid, name),
            ).fetchone()
            if existing:
                sid = int(existing["study_set_id"])
                udb.execute(
                    "UPDATE user_study_sets SET query = COALESCE(NULLIF(?, ''), query), updated_at = datetime('now') WHERE study_set_id = ?",
                    (body.query.strip(), sid),
                )
                if body.replace_items:
                    udb.execute("DELETE FROM user_study_set_items WHERE study_set_id = ?", (sid,))
            else:
                cur = udb.execute(
                    "INSERT INTO user_study_sets (user_id, name, query) VALUES (?, ?, ?)",
                    (uid, name, body.query.strip()),
                )
                sid = int(cur.lastrowid)

            if clean_ids:
                max_order_row = udb.execute(
                    "SELECT COALESCE(MAX(item_order), -1) AS m FROM user_study_set_items WHERE study_set_id = ?",
                    (sid,),
                ).fetchone()
                start_order = int(max_order_row["m"]) + 1
                for offset, iid in enumerate(clean_ids):
                    udb.execute(
                        "INSERT OR IGNORE INTO user_study_set_items (study_set_id, item_id, item_order) VALUES (?, ?, ?)",
                        (sid, iid, start_order + offset),
                    )
            udb.commit()
            created = udb.execute("SELECT * FROM user_study_sets WHERE study_set_id = ?", (sid,)).fetchone()
            items = [
                r["item_id"]
                for r in udb.execute(
                    "SELECT item_id FROM user_study_set_items WHERE study_set_id = ? ORDER BY item_order ASC", (sid,)
                ).fetchall()
            ]
        return {"study_set": {**dict(created), "item_count": len(items), "item_ids": items}, "skipped_ids": skipped_ids}

    @app.get("/api/study-sets/{study_set_id}")
    def get_study_set_detail(study_set_id: int, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        uid = user["user_id"]
        with open_users(cfg) as udb, open_kb(cfg) as kb:
            s = udb.execute(
                "SELECT * FROM user_study_sets WHERE study_set_id = ? AND user_id = ?", (study_set_id, uid)
            ).fetchone()
            if not s:
                raise HTTPException(status_code=404, detail="Study set not found.")
            raw_ids = [
                r["item_id"]
                for r in udb.execute(
                    "SELECT item_id FROM user_study_set_items WHERE study_set_id = ? ORDER BY item_order ASC",
                    (study_set_id,),
                ).fetchall()
            ]
            prog = {
                r["card_id"]: {"mastered": bool(r["mastered"]), "bookmarked": bool(r["bookmarked"])}
                for r in udb.execute(
                    "SELECT card_id, mastered, bookmarked FROM user_card_progress WHERE user_id = ?", (uid,)
                ).fetchall()
            }
            meta: dict[str, dict[str, Any]] = {}
            if raw_ids:
                ph = ",".join("?" for _ in raw_ids)
                for r in kb.execute(
                    f"SELECT c.card_id, c.chapter_id, c.volume, c.tier, c.topic_title, ch.title AS chapter_title FROM cards c JOIN chapters ch ON ch.chapter_id = c.chapter_id WHERE c.card_id IN ({ph})",
                    raw_ids,
                ).fetchall():
                    meta[r["card_id"]] = {**dict(r), "is_raw_fallback": False}
                missing = [x for x in raw_ids if x not in meta]
                if missing and _has_table(kb, "packets"):
                    mph = ",".join("?" for _ in missing)
                    for r in kb.execute(
                        f"SELECT p.packet_id AS card_id, p.chapter_id, p.volume, p.tier, p.topic_title, ch.title AS chapter_title FROM packets p JOIN chapters ch ON ch.chapter_id = p.chapter_id WHERE p.packet_id IN ({mph})",
                        missing,
                    ).fetchall():
                        meta[r["card_id"]] = {**dict(r), "is_raw_fallback": True}

        items_out = []
        for iid in raw_ids:
            m = meta.get(iid)
            if not m:
                continue
            p = prog.get(iid, {"mastered": False, "bookmarked": False})
            items_out.append({**m, "mastered": p["mastered"], "bookmarked": p["bookmarked"]})
        return {"study_set": dict(s), "items": items_out}

    @app.post("/api/study-sets/{study_set_id}/items")
    def add_study_set_items(
        study_set_id: int,
        body: StudySetItemsBody,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        uid = user["user_id"]
        requested = list(dict.fromkeys(x.strip() for x in body.item_ids if x.strip()))
        with open_kb(cfg) as kb:
            real = existing_item_ids(kb, requested)
        skipped_ids = [x for x in requested if x not in real]
        with open_users(cfg) as udb:
            own = udb.execute(
                "SELECT study_set_id FROM user_study_sets WHERE study_set_id = ? AND user_id = ?",
                (study_set_id, uid),
            ).fetchone()
            if not own:
                raise HTTPException(status_code=404, detail="Study set not found.")
            max_order = int(
                udb.execute(
                    "SELECT COALESCE(MAX(item_order), -1) AS m FROM user_study_set_items WHERE study_set_id = ?",
                    (study_set_id,),
                ).fetchone()["m"]
            )
            for idx, iid in enumerate(x for x in requested if x in real):
                udb.execute(
                    "INSERT OR IGNORE INTO user_study_set_items (study_set_id, item_id, item_order) VALUES (?, ?, ?)",
                    (study_set_id, iid, max_order + 1 + idx),
                )
            udb.execute("UPDATE user_study_sets SET updated_at = datetime('now') WHERE study_set_id = ?", (study_set_id,))
            udb.commit()
            cnt = udb.execute(
                "SELECT COUNT(*) FROM user_study_set_items WHERE study_set_id = ?", (study_set_id,)
            ).fetchone()[0]
        return {"ok": True, "item_count": int(cnt), "skipped_ids": skipped_ids}

    @app.delete("/api/study-sets/{study_set_id}/items/{item_id}")
    def remove_study_set_item(
        study_set_id: int,
        item_id: str,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, bool]:
        uid = user["user_id"]
        with open_users(cfg) as udb:
            own = udb.execute(
                "SELECT study_set_id FROM user_study_sets WHERE study_set_id = ? AND user_id = ?",
                (study_set_id, uid),
            ).fetchone()
            if not own:
                raise HTTPException(status_code=404, detail="Study set not found.")
            udb.execute(
                "DELETE FROM user_study_set_items WHERE study_set_id = ? AND item_id = ?",
                (study_set_id, item_id),
            )
            udb.commit()
        return {"ok": True}

    @app.delete("/api/study-sets/{study_set_id}")
    def delete_study_set(study_set_id: int, user: dict[str, Any] = Depends(require_user)) -> dict[str, bool]:
        uid = user["user_id"]
        with open_users(cfg) as udb:
            cur = udb.execute("DELETE FROM user_study_sets WHERE study_set_id = ? AND user_id = ?", (study_set_id, uid))
            udb.commit()
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail="Study set not found.")
        return {"ok": True}

    @app.get("/api/bookmarks")
    def list_bookmarks(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        uid = user["user_id"]
        with open_users(cfg) as udb, open_kb(cfg) as kb:
            rows = udb.execute(
                "SELECT card_id, mastered, last_viewed_at FROM user_card_progress WHERE user_id = ? AND bookmarked = 1 ORDER BY last_viewed_at DESC",
                (uid,),
            ).fetchall()
            ids = [r["card_id"] for r in rows]
            prog_map = {r["card_id"]: dict(r) for r in rows}
            meta: dict[str, dict[str, Any]] = {}
            if ids:
                ph = ",".join("?" for _ in ids)
                for r in kb.execute(
                    f"SELECT c.card_id, c.chapter_id, c.volume, c.tier, c.topic_title, ch.title AS chapter_title FROM cards c JOIN chapters ch ON ch.chapter_id = c.chapter_id WHERE c.card_id IN ({ph})",
                    ids,
                ).fetchall():
                    meta[r["card_id"]] = {**dict(r), "is_raw_fallback": False}
                missing = [x for x in ids if x not in meta]
                if missing and _has_table(kb, "packets"):
                    mph = ",".join("?" for _ in missing)
                    for r in kb.execute(
                        f"SELECT p.packet_id AS card_id, p.chapter_id, p.volume, p.tier, p.topic_title, ch.title AS chapter_title FROM packets p JOIN chapters ch ON ch.chapter_id = p.chapter_id WHERE p.packet_id IN ({mph})",
                        missing,
                    ).fetchall():
                        meta[r["card_id"]] = {**dict(r), "is_raw_fallback": True}
        items = [
            {**meta[iid], "mastered": bool(prog_map[iid]["mastered"]), "bookmarked": True}
            for iid in ids
            if iid in meta
        ]
        return {"bookmarks": items, "count": len(items)}

    # ---- Global Full-Recall Search & Topic Dossier Export ----

    @app.get("/api/search")
    def global_search(
        q: str = Query(min_length=1, max_length=200),
        exact: bool = False,
        scope: str = Query(default="all", pattern="^(all|cards|chunks|figures|tables|boxes|flowcharts)$"),
        tier: int | None = None,
        volume: int | None = None,
        chapter_id: str | None = None,
        sort: str = Query(default="relevance", pattern="^(relevance|book_order)$"),
        limit: int = Query(default=50, ge=0, le=500),
        offset: int = Query(default=0, ge=0),
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        with open_kb(cfg) as kb:
            res = search_kb(
                kb,
                q=q,
                exact=exact,
                scope=scope,
                tier=tier,
                volume=volume,
                chapter_id=chapter_id,
                sort=sort,
                limit=limit,
                offset=offset,
            )
        # Every row that opens a study item carries this user's progress, so a tick means the same in each list
        context = res["related_context"]
        context["related_chapter_cards"] = [dict(rc) for rc in context["related_chapter_cards"]]  # cached rows are shared
        flagged = [
            *res["study_items"],
            *res["results"].get("cards", ()),
            *context["related_chapter_cards"],
            *context["loose_matches"],
        ]
        if flagged:
            with open_users(cfg) as udb:
                prog = {
                    r["card_id"]: (bool(r["mastered"]), bool(r["bookmarked"]))
                    for r in udb.execute(
                        "SELECT card_id, mastered, bookmarked FROM user_card_progress WHERE user_id = ? AND (mastered = 1 OR bookmarked = 1)",
                        (user["user_id"],),
                    ).fetchall()
                }
            for it in flagged:
                it["mastered"], it["bookmarked"] = prog.get(it["card_id"], (False, False))
        return res

    @app.get("/api/search/plan")
    def search_plan_preview(
        q: str = Query(min_length=1, max_length=200),
        exact: bool = False,
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        """How a query will be expanded (aliases, spellings, word forms) without running the search."""
        with open_kb(cfg) as kb:
            return plan_summary(kb, q, exact)

    @app.get("/api/topic-dossier/export")
    def export_topic_dossier(
        q: str = Query(default="", max_length=200),
        exact: bool = False,
        study_set_id: int | None = None,
        tier: int | None = None,
        volume: int | None = None,
        chapter_id: str | None = None,
        format: str = Query(default="md", pattern="^(md|html)$"),
        user: dict[str, Any] = Depends(require_user),
    ) -> Response:
        if not q.strip() and study_set_id is None:
            raise HTTPException(status_code=400, detail="Provide q or study_set_id to export.")
        builder = build_topic_dossier_html if format == "html" else build_topic_dossier_markdown
        with open_kb(cfg) as kb, open_users(cfg) as udb:
            text, label = builder(
                kb,
                udb,
                user,
                q=q,
                exact=exact,
                study_set_id=study_set_id,
                tier=tier,
                volume=volume,
                chapter_id=chapter_id,
            )
        if format == "html":
            return Response(text, media_type="text/html; charset=utf-8", headers={"Cache-Control": "private, no-store"})
        slug = re.sub(r"[^a-z0-9]+", "-", label.lower()).strip("-") or "topic"
        return PlainTextResponse(
            text,
            headers={"Content-Disposition": f'attachment; filename="sutton-{slug[:48]}-dossier.md"'},
        )

    # ---- Cross-Volume Correlator, Flowcharts & Figures ----

    @app.get("/api/correlator")
    def list_correlator_entities(
        cross_volume_only: bool = True,
        category: str | None = None,
        q: str = Query(default="", max_length=200),
        limit: int = Query(default=60, ge=1, le=200),
        offset: int = Query(default=0, ge=0),
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        searching = bool(q.strip())
        clauses: list[str] = []
        params: list[Any] = []
        if category:
            clauses.append("category = ?")
            params.append(category)
        elif not searching:
            # browsing without a query: modalities ('CT', 'MRI') would drown every other entity
            clauses.append("category != 'modality'")
        if cross_volume_only:
            clauses.append("spans_both_volumes = 1")

        cols = (
            "entity_id, canonical_key, category, display_name, card_count, chapter_count, "
            "spans_both_volumes, vol1_count, vol2_count, chapters_json"
        )
        with open_kb(cfg) as kb:
            if searching:
                ranked = match_entity_ids(kb, q.strip())
                if not ranked:
                    return {"entities": [], "total": 0}
                rank = {eid: pos for pos, eid in enumerate(ranked)}
                id_clause = f"entity_id IN ({','.join('?' for _ in ranked)})"
                where = " AND ".join([id_clause, *clauses])
                matched = kb.execute(f"SELECT {cols} FROM correlator_entities WHERE {where}", [*ranked, *params]).fetchall()
                matched.sort(key=lambda r: rank[r["entity_id"]])
                total = len(matched)
                rows = matched[offset : offset + limit]
            else:
                where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
                total = int(kb.execute(f"SELECT COUNT(*) FROM correlator_entities {where}", params).fetchone()[0])
                rows = kb.execute(
                    f"""
                    SELECT {cols} FROM correlator_entities {where}
                    ORDER BY spans_both_volumes DESC, chapter_count DESC, card_count DESC, entity_id ASC
                    LIMIT ? OFFSET ?
                    """,
                    [*params, limit, offset],
                ).fetchall()
        entities = []
        for r in rows:
            d = dict(r)
            d["chapters"] = json.loads(d.pop("chapters_json"))
            d["spans_both_volumes"] = bool(d["spans_both_volumes"])
            entities.append(d)
        return {"entities": entities, "total": total}

    @app.get("/api/correlator/cards")
    def correlator_cards_for_query(
        q: str = Query(min_length=1, max_length=200),
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        """Every card linked to any Correlator entity that matches the query (the same entities, in full, as
        GET /api/correlator?q=...&cross_volume_only=false), each card once, in book order."""
        with open_kb(cfg) as kb:
            entity_ids = match_entity_ids(kb, q.strip())
            found: dict[str, dict[str, Any]] = {}
            for start in range(0, len(entity_ids), 500):
                batch = entity_ids[start : start + 500]
                rows = kb.execute(
                    f"""
                    SELECT c.card_id, c.chapter_id, ch.title AS chapter_title, c.volume, c.tier, c.topic_title,
                           ch.chapter_num, c.card_order, l.entity_id
                    FROM card_entity_links l
                    JOIN cards c ON c.card_id = l.card_id
                    JOIN chapters ch ON ch.chapter_id = c.chapter_id
                    WHERE l.entity_id IN ({",".join("?" for _ in batch)})
                    """,
                    batch,
                ).fetchall()
                for r in rows:
                    card = found.get(r["card_id"])
                    if card is None:
                        card = found[r["card_id"]] = {
                            "card_id": r["card_id"], "chapter_id": r["chapter_id"], "chapter_title": r["chapter_title"],
                            "volume": r["volume"], "tier": r["tier"], "topic_title": r["topic_title"], "is_raw_fallback": False,
                            "entity_ids": [], "_book": (r["volume"], r["chapter_num"], r["card_order"], r["card_id"]),
                        }
                    card["entity_ids"].append(r["entity_id"])
        cards = sorted(found.values(), key=lambda c: c.pop("_book"))
        if cards:
            with open_users(cfg) as udb:
                prog = {
                    r["card_id"]: (bool(r["mastered"]), bool(r["bookmarked"]))
                    for r in udb.execute(
                        "SELECT card_id, mastered, bookmarked FROM user_card_progress WHERE user_id = ? AND (mastered = 1 OR bookmarked = 1)",
                        (user["user_id"],),
                    ).fetchall()
                }
            for c in cards:
                c["mastered"], c["bookmarked"] = prog.get(c["card_id"], (False, False))
        return {"entity_total": len(entity_ids), "cards": cards, "total": len(cards)}

    @app.get("/api/correlator/{entity_id}")
    def get_correlator_entity(entity_id: int, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        with open_kb(cfg) as kb:
            ent = kb.execute("SELECT * FROM correlator_entities WHERE entity_id = ?", (entity_id,)).fetchone()
            if not ent:
                raise HTTPException(status_code=404, detail="Entity not found.")
            cards = [
                dict(r)
                for r in kb.execute(
                    """
                    SELECT c.card_id, c.chapter_id, ch.title AS chapter_title, c.volume, c.tier, c.topic_title, l.raw_label
                    FROM card_entity_links l
                    JOIN cards c ON c.card_id = l.card_id
                    JOIN chapters ch ON ch.chapter_id = c.chapter_id
                    WHERE l.entity_id = ?
                    ORDER BY c.volume, ch.chapter_num, c.card_order
                    """,
                    (entity_id,),
                ).fetchall()
            ]
        with open_users(cfg) as udb:
            prog = {
                r["card_id"]: (bool(r["mastered"]), bool(r["bookmarked"]))
                for r in udb.execute(
                    "SELECT card_id, mastered, bookmarked FROM user_card_progress WHERE user_id = ? AND (mastered = 1 OR bookmarked = 1)",
                    (user["user_id"],),
                ).fetchall()
            }
        for c in cards:
            c["mastered"], c["bookmarked"] = prog.get(c["card_id"], (False, False))
        ed = dict(ent)
        ed["chapters"] = json.loads(ed.pop("chapters_json"))
        ed["spans_both_volumes"] = bool(ed["spans_both_volumes"])
        return {"entity": ed, "cards": cards}

    @app.get("/api/flowcharts")
    def list_flowcharts(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        with open_kb(cfg) as kb:
            rows = kb.execute(
                """
                SELECT fc.*, ch.title AS chapter_title
                FROM flowcharts fc
                LEFT JOIN chapters ch ON ch.chapter_id = fc.chapter_id
                ORDER BY fc.chapter_id, fc.figure_id
                """
            ).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            d["rules"] = json.loads(d.pop("rules_json"))
            d["key_cutoffs"] = json.loads(d.pop("key_cutoffs_json"))
            d["summary_bullets"] = json.loads(d.pop("summary_bullets_json"))
            items.append(d)
        return {"flowcharts": items}

    @app.get("/api/figures")
    def list_figures(
        chapter_id: str | None = None,
        modality: str | None = None,
        limit: int = Query(default=48, ge=1, le=120),
        offset: int = Query(default=0, ge=0),
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        clauses = ["1=1"]
        params: list[Any] = []
        if chapter_id:
            clauses.append("chapter_id = ?")
            params.append(chapter_id)
        if modality:
            clauses.append("modalities_json LIKE ?")
            params.append(f"%{modality}%")
        with open_kb(cfg) as kb:
            total = kb.execute(f"SELECT COUNT(*) FROM figures WHERE {' AND '.join(clauses)}", params).fetchone()[0]
            rows = kb.execute(
                f"SELECT * FROM figures WHERE {' AND '.join(clauses)} ORDER BY figure_id LIMIT ? OFFSET ?",
                [*params, limit, offset],
            ).fetchall()
        figs = []
        for r in rows:
            d = dict(r)
            d["images"] = json.loads(d.pop("images_json"))
            d["modalities"] = json.loads(d.pop("modalities_json"))
            d["heading_path"] = json.loads(d.pop("heading_path_json"))
            figs.append(d)
        return {"total": total, "figures": figs}

    # ---- Blind TOACS Viva Spotter ----

    def _toacs_next(
        user: dict[str, Any],
        *,
        tier: int | None,
        volume: int | None,
        chapter_id: str | None,
        q: str,
        exact: bool,
        study_set_id: int | None,
        folder_id: int | None,
        bookmarked_only: bool,
        images_only: bool | None,
        exclude_ids: list[str],
        exclude_card_id: str | None,
    ) -> dict[str, Any]:
        uid = user["user_id"]
        has_topic_filter = bool(q.strip() or study_set_id is not None or folder_id is not None or bookmarked_only)
        require_images = (not has_topic_filter) if images_only is None else images_only

        seen_set = {x.strip() for x in exclude_ids if x and x.strip()}
        if exclude_card_id:
            seen_set.add(exclude_card_id)

        with open_kb(cfg) as kb, open_users(cfg) as udb:
            target_ids, pool_info = resolve_target_card_ids(
                kb,
                udb,
                uid,
                q=q,
                exact=exact,
                study_set_id=study_set_id,
                folder_id=folder_id,
                bookmarked_only=bookmarked_only,
                chapter_id=chapter_id,
                tier=tier,
                volume=volume,
            )
            clauses = ["1=1"]
            params: list[Any] = []
            if tier in (1, 2, 3):
                clauses.append("c.tier = ?")
                params.append(tier)
            if volume in (1, 2):
                clauses.append("c.volume = ?")
                params.append(volume)
            if chapter_id:
                clauses.append("c.chapter_id = ?")
                params.append(chapter_id)

            candidates = kb.execute(
                f"""
                SELECT c.card_id, c.chapter_id, c.volume, c.tier, c.card_order, c.has_figures
                FROM cards c
                WHERE {' AND '.join(clauses)}
                """,
                params,
            ).fetchall()
            if target_ids is not None:
                tset = set(target_ids)
                candidates = [r for r in candidates if r["card_id"] in tset]

            without_figures = sum(1 for r in candidates if not r["has_figures"]) if require_images else 0
            pool_rows = [r for r in candidates if r["has_figures"]] if require_images else candidates
            if not pool_rows and images_only is None and not has_topic_filter:
                pool_rows = candidates
                without_figures = 0

            pool_meta = (
                {
                    "matched_items": pool_info["total_items"],
                    "raw_only_items": pool_info["raw_only_items"],
                    "without_figures": without_figures,
                }
                if target_ids is not None
                else None
            )
            if not pool_rows:
                detail = "No matching TOACS cards available for this filter."
                if pool_meta and pool_meta["raw_only_items"]:
                    detail += f" {pool_meta['raw_only_items']} matching item(s) are verbatim source only and have no viva card yet."
                if without_figures:
                    detail += f" {without_figures} matching card(s) have no figures; untick Figures Only to include them."
                raise HTTPException(status_code=404, detail=detail)

            pool_total = len(pool_rows)
            unseen = [r for r in pool_rows if r["card_id"] not in seen_set]
            cycle_reset = False
            if not unseen:
                cycle_reset = True
                unseen = [r for r in pool_rows if r["card_id"] != exclude_card_id] or pool_rows

            row = random.choice(unseen)
            covered_count = 1 if cycle_reset else (pool_total - len(unseen) + 1)

            figs = sorted(get_item_figures(kb, row["card_id"]), key=lambda f: (bool(f.get("is_flowchart")), f["figure_id"]))[:4]
            blind_images = []
            for f in figs:
                imgs = f["images"] or [{"media_rel": f["media_rel"]}]
                for im in imgs[:2]:
                    # The prompt asks the examinee to name the modality/view, so modality tags stay hidden too.
                    blind_images.append({"figure_id": f["figure_id"], "media_rel": im["media_rel"]})

        # Intentionally withhold topic_title, diagnosis, caption and modality until reveal
        return {
            "card_id": row["card_id"],
            "volume": row["volume"],
            "tier": row["tier"],
            "pool_total": pool_total,
            "covered_count": covered_count,
            "cycle_reset": cycle_reset,
            "pool_meta": pool_meta,
            "blind_prompt": "Blind TOACS Spotter: State the modality/view, pertinent positive & negative findings, most likely diagnosis, top 2 differentials, and next best step.",
            "images": blind_images,
        }

    @app.get("/api/toacs/next")
    def next_toacs_spotter(
        tier: int | None = None,
        volume: int | None = None,
        chapter_id: str | None = None,
        q: str = Query(default="", max_length=200),
        exact: bool = False,
        study_set_id: int | None = None,
        folder_id: int | None = None,
        bookmarked_only: bool = False,
        images_only: bool | None = None,
        exclude_card_id: str | None = None,
        exclude_ids: str = "",
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        return _toacs_next(
            user,
            tier=tier,
            volume=volume,
            chapter_id=chapter_id,
            q=q,
            exact=exact,
            study_set_id=study_set_id,
            folder_id=folder_id,
            bookmarked_only=bookmarked_only,
            images_only=images_only,
            exclude_ids=exclude_ids.split(","),
            exclude_card_id=exclude_card_id,
        )

    @app.post("/api/toacs/next")
    def next_toacs_spotter_post(body: ToacsNextBody, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        """Same as GET, but the list of already-covered cases travels in the body (no URL length limit)."""
        return _toacs_next(
            user,
            tier=body.tier,
            volume=body.volume,
            chapter_id=body.chapter_id,
            q=body.q,
            exact=body.exact,
            study_set_id=body.study_set_id,
            folder_id=body.folder_id,
            bookmarked_only=body.bookmarked_only,
            images_only=body.images_only,
            exclude_ids=body.exclude_ids,
            exclude_card_id=body.exclude_card_id,
        )

    @app.post("/api/toacs/attempt")
    def record_toacs_attempt(body: TOACSAttemptBody, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        with open_kb(cfg) as kb:
            if not item_exists(kb, body.card_id):
                raise HTTPException(status_code=404, detail="Card not found.")
        with open_users(cfg) as udb:
            udb.execute(
                "INSERT INTO toacs_attempts (user_id, card_id, grade, elapsed_sec, timer_mode_sec) VALUES (?, ?, ?, ?, ?)",
                (user["user_id"], body.card_id, body.grade, body.elapsed_sec, body.timer_mode_sec),
            )
            udb.commit()
        return {"ok": True}

    # ---- FSRS Spaced Repetition & Non-Destructive Topic Cram ----

    def _query_fsrs_items(
        *,
        user: dict[str, Any],
        cram: bool,
        tier: int | None = None,
        volume: int | None = None,
        chapter_id: str | None = None,
        q: str = "",
        exact: bool = False,
        study_set_id: int | None = None,
        folder_id: int | None = None,
        bookmarked_only: bool = False,
        saved_only: bool = False,
        limit: int = 25,
        offset: int = 0,
    ) -> dict[str, Any]:
        uid = user["user_id"]
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        clauses = ["1=1"]
        params: list[Any] = []
        if tier in (1, 2, 3):
            clauses.append("fb.tier = ?")
            params.append(tier)
        if volume in (1, 2):
            clauses.append("c.volume = ?")
            params.append(volume)
        if chapter_id:
            clauses.append("fb.chapter_id = ?")
            params.append(chapter_id)

        with open_kb(cfg) as kb, open_users(cfg) as udb:
            target_ids, pool_meta = resolve_target_card_ids(
                kb,
                udb,
                uid,
                q=q,
                exact=exact,
                study_set_id=study_set_id,
                folder_id=folder_id,
                bookmarked_only=bookmarked_only,
                chapter_id=chapter_id,
                tier=tier,
                volume=volume,
            )
            target_set = set(target_ids) if target_ids is not None else None

            states_by_fc = {
                r["flashcard_id"]: dict(r)
                for r in udb.execute("SELECT * FROM fsrs_states WHERE user_id = ?", (uid,)).fetchall()
            }
            due_map = {k: v for k, v in states_by_fc.items() if v["due_at"] <= now_iso}

            # "Never" (hidden) flashcards are excluded from every queue; "Save for later" can narrow a deck.
            hidden_ids: set[str] = set()
            saved_ids: set[str] = set()
            for fr in udb.execute(
                "SELECT flashcard_id, saved, hidden FROM fsrs_card_flags WHERE user_id = ? AND (saved = 1 OR hidden = 1)",
                (uid,),
            ).fetchall():
                if fr["hidden"]:
                    hidden_ids.add(fr["flashcard_id"])
                if fr["saved"]:
                    saved_ids.add(fr["flashcard_id"])

            def _in_deck(flashcard_id: str) -> bool:
                if flashcard_id in hidden_ids:
                    return False
                return flashcard_id in saved_ids if saved_only else True

            # Pull all flashcards matching base tier/chapter filters, then apply target_set cleanly
            fb_all = kb.execute(
                f"""
                SELECT fb.*, c.topic_title, c.volume, ch.chapter_num, c.card_order
                FROM flashcards_bank fb
                JOIN cards c ON c.card_id = fb.card_id
                JOIN chapters ch ON ch.chapter_id = fb.chapter_id
                WHERE {' AND '.join(clauses)}
                ORDER BY c.volume ASC, ch.chapter_num ASC, c.card_order ASC, fb.flashcard_id ASC
                """,
                params,
            ).fetchall()
            if target_set is not None:
                fb_all = [r for r in fb_all if r["card_id"] in target_set]
            fb_all = [r for r in fb_all if _in_deck(r["flashcard_id"])]

            # Custom highlight-promoted flashcards owned by user
            custom_rows = udb.execute(
                "SELECT * FROM user_custom_flashcards WHERE user_id = ? ORDER BY custom_fc_id ASC",
                (uid,),
            ).fetchall()
            custom_card_meta: dict[str, dict[str, Any]] = {}
            c_card_ids = list({r["card_id"] for r in custom_rows})
            if c_card_ids:
                phc = ",".join("?" for _ in c_card_ids)
                for cr in kb.execute(
                    f"SELECT card_id, chapter_id, tier, volume, topic_title FROM cards WHERE card_id IN ({phc})", c_card_ids
                ).fetchall():
                    custom_card_meta[cr["card_id"]] = dict(cr)
                missing_c = [cid for cid in c_card_ids if cid not in custom_card_meta]
                if missing_c and _has_table(kb, "packets"):
                    mph = ",".join("?" for _ in missing_c)
                    for pr in kb.execute(
                        f"SELECT packet_id AS card_id, chapter_id, tier, volume, topic_title FROM packets WHERE packet_id IN ({mph})",
                        missing_c,
                    ).fetchall():
                        custom_card_meta[pr["card_id"]] = dict(pr)

            custom_items_filtered: list[dict[str, Any]] = []
            for r in custom_rows:
                fc_key = f"CUST_{r['custom_fc_id']}"
                cm = custom_card_meta.get(r["card_id"], {})
                c_tier = int(cm.get("tier", 1))
                c_chap = cm.get("chapter_id", r["card_id"].split("_P")[0])
                if tier in (1, 2, 3) and c_tier != tier:
                    continue
                if volume in (1, 2) and int(cm.get("volume", 1 if r["card_id"].startswith("V1_") else 2)) != volume:
                    continue
                if chapter_id and c_chap != chapter_id:
                    continue
                if target_set is not None and r["card_id"] not in target_set:
                    if folder_id is None or r["folder_id"] != folder_id:
                        continue
                if folder_id is not None and r["folder_id"] != folder_id and (target_set is None or r["card_id"] not in target_set):
                    continue
                if not _in_deck(fc_key):
                    continue
                custom_items_filtered.append(
                    {
                        "flashcard_id": fc_key,
                        "card_id": r["card_id"],
                        "chapter_id": c_chap,
                        "tier": c_tier,
                        "card_type": "highlight",
                        "front": r["front"],
                        "back": r["back"],
                        "topic_title": cm.get("topic_title", r["card_id"]),
                    }
                )

            default_new_state = {
                "state": "new",
                "stability": 0.0,
                "difficulty": 5.0,
                "reps": 0,
                "lapses": 0,
                "due_at": now_iso,
                "last_reviewed_at": None,
            }

            all_matching: list[dict[str, Any]] = []
            if cram:
                for it in custom_items_filtered:
                    st = states_by_fc.get(it["flashcard_id"])
                    all_matching.append({**it, "fsrs": st or dict(default_new_state), "is_new": st is None})
                for r in fb_all:
                    st = states_by_fc.get(r["flashcard_id"])
                    all_matching.append({**dict(r), "fsrs": st or dict(default_new_state), "is_new": st is None})
                total_available = len(all_matching)
                items = all_matching[offset : offset + limit] if limit > 0 else all_matching[offset:]
            else:
                due_items: list[dict[str, Any]] = []
                new_items: list[dict[str, Any]] = []
                for it in custom_items_filtered:
                    fk = it["flashcard_id"]
                    if fk in due_map:
                        due_items.append({**it, "fsrs": due_map[fk], "is_new": False})
                    elif fk not in states_by_fc:
                        new_items.append({**it, "fsrs": dict(default_new_state), "is_new": True})
                for r in fb_all:
                    fk = r["flashcard_id"]
                    if fk in due_map:
                        due_items.append({**dict(r), "fsrs": due_map[fk], "is_new": False})
                    elif fk not in states_by_fc:
                        new_items.append({**dict(r), "fsrs": dict(default_new_state), "is_new": True})
                due_items.sort(key=lambda x: x["fsrs"]["due_at"])
                total_available = len(due_items) + len(new_items)
                items = (due_items + new_items)[:limit]

        for it in items:
            it["saved"] = it["flashcard_id"] in saved_ids
            st = it["fsrs"]
            previews = {}
            for r_val, name in ((1, "again"), (2, "hard"), (3, "good"), (4, "easy")):
                upd = schedule_fsrs_review(
                    rating=r_val,
                    prev_state=st["state"],
                    prev_stability=st["stability"],
                    prev_difficulty=st["difficulty"],
                    reps=st["reps"],
                    lapses=st["lapses"],
                    last_reviewed_at=st["last_reviewed_at"],
                    exam_date=user.get("exam_date"),
                    now=now_dt,
                )
                previews[name] = upd.scheduled_days
            it["interval_previews"] = previews

        return {
            "items": items,
            "count": len(items),
            "total_available": total_available,
            "cram_mode": cram,
            "pool_meta": pool_meta,
        }

    @app.get("/api/fsrs/due")
    def get_fsrs_due(
        tier: int | None = None,
        volume: int | None = None,
        chapter_id: str | None = None,
        q: str = Query(default="", max_length=200),
        exact: bool = False,
        study_set_id: int | None = None,
        folder_id: int | None = None,
        bookmarked_only: bool = False,
        saved_only: bool = False,
        limit: int = Query(default=20, ge=1, le=50),
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        return _query_fsrs_items(
            user=user,
            cram=False,
            tier=tier,
            volume=volume,
            chapter_id=chapter_id,
            q=q,
            exact=exact,
            study_set_id=study_set_id,
            folder_id=folder_id,
            bookmarked_only=bookmarked_only,
            saved_only=saved_only,
            limit=limit,
        )

    @app.get("/api/fsrs/cram")
    def get_fsrs_cram(
        tier: int | None = None,
        volume: int | None = None,
        chapter_id: str | None = None,
        q: str = Query(default="", max_length=200),
        exact: bool = False,
        study_set_id: int | None = None,
        folder_id: int | None = None,
        bookmarked_only: bool = False,
        saved_only: bool = False,
        limit: int = Query(default=0, ge=0, le=20000),
        offset: int = Query(default=0, ge=0),
        user: dict[str, Any] = Depends(require_user),
    ) -> dict[str, Any]:
        return _query_fsrs_items(
            user=user,
            cram=True,
            tier=tier,
            volume=volume,
            chapter_id=chapter_id,
            q=q,
            exact=exact,
            study_set_id=study_set_id,
            folder_id=folder_id,
            bookmarked_only=bookmarked_only,
            saved_only=saved_only,
            limit=limit,
            offset=offset,
        )

    def _flashcard_parent_card(uid: int, flashcard_id: str) -> str:
        """The study card a flashcard belongs to; 404 when the flashcard does not exist or is not this user's."""
        if flashcard_id.startswith("CUST_"):
            try:
                cid_num = int(flashcard_id.split("_", 1)[1])
            except ValueError:
                raise HTTPException(status_code=404, detail="Flashcard not found.")
            with open_users(cfg) as udb:
                cf = udb.execute(
                    "SELECT card_id FROM user_custom_flashcards WHERE custom_fc_id = ? AND user_id = ?",
                    (cid_num, uid),
                ).fetchone()
                if not cf:
                    raise HTTPException(status_code=404, detail="Flashcard not found.")
                return cf["card_id"]
        with open_kb(cfg) as kb:
            fb = kb.execute("SELECT flashcard_id, card_id FROM flashcards_bank WHERE flashcard_id = ?", (flashcard_id,)).fetchone()
            if not fb:
                raise HTTPException(status_code=404, detail="Flashcard not found.")
            return fb["card_id"]

    @app.post("/api/fsrs/flag")
    def set_fsrs_flag(body: FSRSFlagBody, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        """Save a flashcard for later review and/or hide it for good ("Never"). The FSRS schedule is not touched."""
        if body.saved is None and body.hidden is None:
            raise HTTPException(status_code=422, detail="Send saved and/or hidden.")
        uid = user["user_id"]
        _flashcard_parent_card(uid, body.flashcard_id)
        now_iso = datetime.now(timezone.utc).isoformat()
        with open_users(cfg) as udb:
            row = udb.execute(
                "SELECT saved, hidden, saved_at, hidden_at FROM fsrs_card_flags WHERE user_id = ? AND flashcard_id = ?",
                (uid, body.flashcard_id),
            ).fetchone()
            saved = int(body.saved) if body.saved is not None else (int(row["saved"]) if row else 0)
            hidden = int(body.hidden) if body.hidden is not None else (int(row["hidden"]) if row else 0)
            if not saved and not hidden:
                udb.execute("DELETE FROM fsrs_card_flags WHERE user_id = ? AND flashcard_id = ?", (uid, body.flashcard_id))
            else:
                saved_at = ((row["saved_at"] if row else None) or now_iso) if saved else None
                hidden_at = ((row["hidden_at"] if row else None) or now_iso) if hidden else None
                udb.execute(
                    """
                    INSERT INTO fsrs_card_flags (user_id, flashcard_id, saved, hidden, saved_at, hidden_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, flashcard_id) DO UPDATE SET
                        saved = excluded.saved,
                        hidden = excluded.hidden,
                        saved_at = excluded.saved_at,
                        hidden_at = excluded.hidden_at
                    """,
                    (uid, body.flashcard_id, saved, hidden, saved_at, hidden_at),
                )
            udb.commit()
        return {"flashcard_id": body.flashcard_id, "saved": bool(saved), "hidden": bool(hidden)}

    @app.get("/api/fsrs/hidden")
    def list_hidden_flashcards(user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        """The user's "Never" flashcards, newest first, so any of them can be restored."""
        uid = user["user_id"]
        with open_users(cfg) as udb:
            flagged = [
                dict(r)
                for r in udb.execute(
                    "SELECT flashcard_id, hidden_at FROM fsrs_card_flags WHERE user_id = ? AND hidden = 1 ORDER BY hidden_at DESC",
                    (uid,),
                ).fetchall()
            ]
            custom_ids = [int(f["flashcard_id"].split("_", 1)[1]) for f in flagged if f["flashcard_id"].startswith("CUST_") and f["flashcard_id"][5:].isdigit()]
            custom_rows: dict[str, dict[str, Any]] = {}
            for i in range(0, len(custom_ids), 500):
                chunk = custom_ids[i : i + 500]
                ph = ",".join("?" for _ in chunk)
                for cr in udb.execute(
                    f"SELECT custom_fc_id, card_id, front, back FROM user_custom_flashcards WHERE user_id = ? AND custom_fc_id IN ({ph})",
                    [uid, *chunk],
                ).fetchall():
                    custom_rows[f"CUST_{cr['custom_fc_id']}"] = dict(cr)

        bank_ids = [f["flashcard_id"] for f in flagged if not f["flashcard_id"].startswith("CUST_")]
        bank_rows: dict[str, dict[str, Any]] = {}
        topic_by_card: dict[str, str] = {}
        with open_kb(cfg) as kb:
            for i in range(0, len(bank_ids), 500):
                chunk = bank_ids[i : i + 500]
                ph = ",".join("?" for _ in chunk)
                for br in kb.execute(
                    f"""
                    SELECT fb.flashcard_id, fb.card_id, fb.chapter_id, fb.card_type, fb.front, fb.back, c.topic_title
                    FROM flashcards_bank fb JOIN cards c ON c.card_id = fb.card_id
                    WHERE fb.flashcard_id IN ({ph})
                    """,
                    chunk,
                ).fetchall():
                    bank_rows[br["flashcard_id"]] = dict(br)
            parent_ids = list({r["card_id"] for r in custom_rows.values()})
            for i in range(0, len(parent_ids), 500):
                chunk = parent_ids[i : i + 500]
                ph = ",".join("?" for _ in chunk)
                for pr in kb.execute(f"SELECT card_id, topic_title FROM cards WHERE card_id IN ({ph})", chunk).fetchall():
                    topic_by_card[pr["card_id"]] = pr["topic_title"]
                missing = [cid for cid in chunk if cid not in topic_by_card]
                if missing and _has_table(kb, "packets"):
                    mph = ",".join("?" for _ in missing)
                    for pr in kb.execute(f"SELECT packet_id AS card_id, topic_title FROM packets WHERE packet_id IN ({mph})", missing).fetchall():
                        topic_by_card[pr["card_id"]] = pr["topic_title"]

        items: list[dict[str, Any]] = []
        for f in flagged:
            fid = f["flashcard_id"]
            if fid in bank_rows:
                b = bank_rows[fid]
                items.append({**b, "hidden_at": f["hidden_at"]})
            elif fid in custom_rows:
                c = custom_rows[fid]
                items.append(
                    {
                        "flashcard_id": fid,
                        "card_id": c["card_id"],
                        "chapter_id": c["card_id"].split("_P")[0],
                        "card_type": "highlight",
                        "front": c["front"],
                        "back": c["back"],
                        "topic_title": topic_by_card.get(c["card_id"], c["card_id"]),
                        "hidden_at": f["hidden_at"],
                    }
                )
            # A flashcard that no longer exists in the knowledge base cannot be studied or restored: not listed.
        return {"items": items, "count": len(items)}

    @app.post("/api/fsrs/review")
    def submit_fsrs_review(body: FSRSReviewBody, user: dict[str, Any] = Depends(require_user)) -> dict[str, Any]:
        uid = user["user_id"]
        parent_card_id = _flashcard_parent_card(uid, body.flashcard_id)

        now_dt = datetime.now(timezone.utc)
        with open_users(cfg) as udb:
            st = udb.execute(
                "SELECT * FROM fsrs_states WHERE user_id = ? AND flashcard_id = ?", (uid, body.flashcard_id)
            ).fetchone()
            upd = schedule_fsrs_review(
                rating=body.rating,
                prev_state=st["state"] if st else "new",
                prev_stability=float(st["stability"]) if st else 0.0,
                prev_difficulty=float(st["difficulty"]) if st else 5.0,
                reps=int(st["reps"]) if st else 0,
                lapses=int(st["lapses"]) if st else 0,
                last_reviewed_at=st["last_reviewed_at"] if st else None,
                exam_date=user.get("exam_date"),
                now=now_dt,
            )
            udb.execute(
                """
                INSERT INTO fsrs_states (user_id, flashcard_id, card_id, state, stability, difficulty, reps, lapses, due_at, last_reviewed_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, flashcard_id) DO UPDATE SET
                    state = excluded.state,
                    stability = excluded.stability,
                    difficulty = excluded.difficulty,
                    reps = excluded.reps,
                    lapses = excluded.lapses,
                    due_at = excluded.due_at,
                    last_reviewed_at = excluded.last_reviewed_at
                """,
                (
                    uid,
                    body.flashcard_id,
                    parent_card_id,
                    upd.state,
                    upd.stability,
                    upd.difficulty,
                    upd.reps,
                    upd.lapses,
                    upd.due_at,
                    now_dt.isoformat(),
                ),
            )
            udb.commit()
        return {
            "flashcard_id": body.flashcard_id,
            "state": upd.state,
            "scheduled_days": upd.scheduled_days,
            "due_at": upd.due_at,
        }

    # ---- Private Image Delivery (Protected + Nginx X-Accel-Redirect) ----

    @app.get("/media/{file_path:path}")
    def serve_private_media(file_path: str, user: dict[str, Any] = Depends(require_user)) -> Response:
        root = cfg.media_root.resolve()
        candidate = (root / file_path.lstrip("/")).resolve()
        try:
            rel = candidate.relative_to(root)
        except ValueError:
            raise HTTPException(status_code=403, detail="Invalid media path.")
        if not candidate.is_file():
            raise HTTPException(status_code=404, detail="Media file not found.")

        mime, _ = mimetypes.guess_type(str(candidate))
        headers = {"Cache-Control": "private, max-age=86400"}
        if cfg.x_accel_enabled:
            headers["X-Accel-Redirect"] = f"/_protected_media/{rel.as_posix()}"
            return Response(status_code=200, headers=headers, media_type=mime or "image/webp")
        return FileResponse(candidate, headers=headers, media_type=mime or "image/webp")

    return app


app = create_app()
