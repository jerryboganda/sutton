"""Strict invite-only authentication, scrypt password hashing, and DB-backed HTTP-only sessions."""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Any

from .db import AppSettings, open_users

SESSION_COOKIE_NAME = "sutton_session"
SESSION_TTL_DAYS = 14
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def hash_password(password: str) -> str:
    """Hash a password with random salt and scrypt."""
    if len(password) < 8:
        raise ValueError("Password must be at least 8 characters.")
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
    return f"scrypt${salt.hex()}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Constant-time verification of scrypt password hash."""
    try:
        scheme, salt_hex, dk_hex = stored_hash.split("$", 2)
        if scheme != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(dk_hex)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1)
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def _hash_token(raw_token: str, secret_key: str) -> str:
    return hmac.new(secret_key.encode("utf-8"), raw_token.encode("utf-8"), hashlib.sha256).hexdigest()


def ensure_admin_user(
    settings: AppSettings,
    *,
    email: str,
    password: str,
    full_name: str = "Admin Radiologist",
) -> int:
    """Create or update an active admin user (idempotent CLI/bootstrap helper)."""
    norm_email = email.strip().lower()
    pw_hash = hash_password(password)
    with open_users(settings) as conn:
        existing = conn.execute("SELECT user_id FROM users WHERE email = ?", (norm_email,)).fetchone()
        if existing:
            conn.execute(
                "UPDATE users SET password_hash = ?, full_name = ?, role = 'admin', is_active = 1 WHERE user_id = ?",
                (pw_hash, full_name, existing["user_id"]),
            )
            return int(existing["user_id"])
        cur = conn.execute(
            "INSERT INTO users (email, full_name, password_hash, role, is_active) VALUES (?, ?, ?, 'admin', 1)",
            (norm_email, full_name, pw_hash),
        )
        return int(cur.lastrowid)


def create_invite(
    settings: AppSettings,
    *,
    created_by: int | None,
    email_hint: str | None = None,
    role: str = "resident",
    note: str = "",
    expires_hours: int = 168,
) -> dict[str, Any]:
    """Generate a single-use cryptographic invite token stored hashed in SQLite."""
    if role not in ("resident", "admin"):
        raise ValueError("Invalid role.")
    raw_token = secrets.token_urlsafe(32)
    token_hash = _hash_token(raw_token, settings.secret_key)
    expires_at = (datetime.now(timezone.utc) + timedelta(hours=expires_hours)).isoformat()
    hint = email_hint.strip().lower() if email_hint else None
    with open_users(settings) as conn:
        cur = conn.execute(
            "INSERT INTO invites (token_hash, email_hint, role, note, created_by, expires_at) VALUES (?, ?, ?, ?, ?, ?)",
            (token_hash, hint, role, note, created_by, expires_at),
        )
        return {
            "invite_id": int(cur.lastrowid),
            "token": raw_token,
            "email_hint": hint,
            "role": role,
            "note": note,
            "expires_at": expires_at,
        }


def inspect_invite(settings: AppSettings, raw_token: str) -> dict[str, Any] | None:
    """Check whether an invite token exists, is unredeemed, and is not expired."""
    token_hash = _hash_token(raw_token.strip(), settings.secret_key)
    with open_users(settings) as conn:
        row = conn.execute(
            "SELECT invite_id, email_hint, role, expires_at, redeemed_at FROM invites WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()
    if not row or row["redeemed_at"] is not None:
        return None
    if datetime.fromisoformat(row["expires_at"]) <= datetime.now(timezone.utc):
        return None
    return {
        "invite_id": row["invite_id"],
        "email_hint": row["email_hint"],
        "role": row["role"],
        "expires_at": row["expires_at"],
    }


def redeem_invite_atomic(
    settings: AppSettings,
    *,
    raw_token: str,
    email: str,
    full_name: str,
    password: str,
    exam_profile: str = "FCPS Part 2 Diagnostic Radiology",
    exam_date: str | None = None,
) -> dict[str, Any]:
    """Atomically redeem a one-time invite inside BEGIN IMMEDIATE and create user + session."""
    norm_email = email.strip().lower()
    if not _EMAIL_RE.match(norm_email) or not full_name.strip():
        raise ValueError("Valid email and full name are required.")
    pw_hash = hash_password(password)
    token_hash = _hash_token(raw_token.strip(), settings.secret_key)
    now = datetime.now(timezone.utc)

    conn = open_users(settings)
    try:
        conn.execute("BEGIN IMMEDIATE")
        inv = conn.execute(
            "SELECT * FROM invites WHERE token_hash = ?",
            (token_hash,),
        ).fetchone()
        if not inv:
            raise PermissionError("Invite link is invalid.")
        if inv["redeemed_at"] is not None:
            raise PermissionError("Invite link has already been used.")
        if datetime.fromisoformat(inv["expires_at"]) <= now:
            raise PermissionError("Invite link has expired.")
        if inv["email_hint"] and inv["email_hint"].lower() != norm_email:
            raise PermissionError("Invite link is restricted to a different email address.")
        if conn.execute("SELECT 1 FROM users WHERE email = ?", (norm_email,)).fetchone():
            raise ValueError("An account with this email already exists.")

        cur = conn.execute(
            "INSERT INTO users (email, full_name, password_hash, role, exam_profile, exam_date) VALUES (?, ?, ?, ?, ?, ?)",
            (norm_email, full_name.strip(), pw_hash, inv["role"], exam_profile.strip(), exam_date or None),
        )
        uid = int(cur.lastrowid)
        conn.execute(
            "UPDATE invites SET redeemed_by = ?, redeemed_at = ? WHERE invite_id = ? AND redeemed_at IS NULL",
            (uid, now.isoformat(), inv["invite_id"]),
        )
        session_token = _insert_session(conn, uid, settings.secret_key, now)
        conn.commit()
        user_row = conn.execute("SELECT * FROM users WHERE user_id = ?", (uid,)).fetchone()
        return {"user": dict(user_row), "session_token": session_token}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _insert_session(conn: sqlite3.Connection, user_id: int, secret_key: str, now: datetime) -> str:
    raw = secrets.token_urlsafe(32)
    sess_hash = _hash_token(raw, secret_key)
    expires = (now + timedelta(days=SESSION_TTL_DAYS)).isoformat()
    conn.execute(
        "INSERT INTO user_sessions (session_hash, user_id, expires_at) VALUES (?, ?, ?)",
        (sess_hash, user_id, expires),
    )
    return raw


_DUMMY_HASH: str | None = None


def _burn_password_check(password: str) -> None:
    """Spend the same scrypt time on an unknown account as on a real one, so response time does not reveal
    which email addresses have an account."""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password("not-a-real-password")
    verify_password(password, _DUMMY_HASH)


def authenticate_user(settings: AppSettings, *, email: str, password: str) -> dict[str, Any] | None:
    """Verify email + password and issue a fresh session token."""
    norm_email = email.strip().lower()
    now = datetime.now(timezone.utc)
    with open_users(settings) as conn:
        user = conn.execute("SELECT * FROM users WHERE email = ?", (norm_email,)).fetchone()
        if not user:
            _burn_password_check(password)
            return None
        if not verify_password(password, user["password_hash"]) or not user["is_active"]:
            return None
        # Sessions that ran out are dead weight; clear them whenever somebody signs in.
        conn.execute("DELETE FROM user_sessions WHERE expires_at <= ?", (now.isoformat(),))
        session_token = _insert_session(conn, int(user["user_id"]), settings.secret_key, now)
        conn.commit()
        return {"user": dict(user), "session_token": session_token}


def purge_expired_sessions(settings: AppSettings) -> int:
    """Delete sessions past their expiry; returns how many were removed."""
    with open_users(settings) as conn:
        cur = conn.execute("DELETE FROM user_sessions WHERE expires_at <= ?", (datetime.now(timezone.utc).isoformat(),))
        conn.commit()
        return cur.rowcount


# ---- Sign-in throttling -------------------------------------------------------------------------------------------

LOGIN_MAX_FAILURES = 5
LOGIN_WINDOW_SECONDS = 15 * 60


def _login_key(email: str) -> str:
    return email.strip().lower()[:254]


def login_lockout_seconds(settings: AppSettings, email: str) -> int:
    """Seconds until another sign-in attempt for this email is allowed; 0 when it is allowed now."""
    key = _login_key(email)
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(seconds=LOGIN_WINDOW_SECONDS)).isoformat()
    with open_users(settings) as conn:
        conn.execute("DELETE FROM login_failures WHERE failed_at <= ?", (cutoff,))
        rows = conn.execute(
            "SELECT failed_at FROM login_failures WHERE email = ? ORDER BY failed_at ASC", (key,)
        ).fetchall()
        conn.commit()
    if len(rows) < LOGIN_MAX_FAILURES:
        return 0
    # Allowed again once enough of the oldest failures have aged out of the window to drop below the limit.
    blocking = datetime.fromisoformat(rows[len(rows) - LOGIN_MAX_FAILURES]["failed_at"])
    wait = (blocking + timedelta(seconds=LOGIN_WINDOW_SECONDS) - now).total_seconds()
    return max(1, int(wait) + 1)


def record_login_failure(settings: AppSettings, email: str) -> None:
    with open_users(settings) as conn:
        conn.execute(
            "INSERT INTO login_failures (email, failed_at) VALUES (?, ?)",
            (_login_key(email), datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()


def clear_login_failures(settings: AppSettings, email: str) -> None:
    with open_users(settings) as conn:
        conn.execute("DELETE FROM login_failures WHERE email = ?", (_login_key(email),))
        conn.commit()


def change_password(
    settings: AppSettings,
    *,
    user_id: int,
    current_password: str,
    new_password: str,
    keep_session_token: str | None,
) -> None:
    """Replace a user's password after re-checking the current one, and sign out every other session.

    Raises PermissionError if the current password is wrong, ValueError if the new one is unusable."""
    with open_users(settings) as conn:
        row = conn.execute("SELECT email, password_hash FROM users WHERE user_id = ?", (user_id,)).fetchone()
        if not row or not verify_password(current_password, row["password_hash"]):
            raise PermissionError("Current password is incorrect.")
        if hmac.compare_digest(current_password.encode("utf-8"), new_password.encode("utf-8")):
            raise ValueError("New password must be different from the current one.")
        new_hash = hash_password(new_password)  # also enforces the minimum length
        conn.execute("UPDATE users SET password_hash = ? WHERE user_id = ?", (new_hash, user_id))
        if keep_session_token:
            conn.execute(
                "DELETE FROM user_sessions WHERE user_id = ? AND session_hash != ?",
                (user_id, _hash_token(keep_session_token, settings.secret_key)),
            )
        else:
            conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))
        conn.commit()


def get_session_user(settings: AppSettings, raw_session_token: str | None) -> dict[str, Any] | None:
    """Look up active user by session token; returns None if missing, expired, or deactivated."""
    if not raw_session_token:
        return None
    sess_hash = _hash_token(raw_session_token, settings.secret_key)
    now_iso = datetime.now(timezone.utc).isoformat()
    with open_users(settings) as conn:
        row = conn.execute(
            """
            SELECT u.*
            FROM user_sessions s
            JOIN users u ON u.user_id = s.user_id
            WHERE s.session_hash = ? AND s.expires_at > ? AND u.is_active = 1
            """,
            (sess_hash, now_iso),
        ).fetchone()
    if not row:
        return None
    u = dict(row)
    u.pop("password_hash", None)
    return u


def revoke_session(settings: AppSettings, raw_session_token: str | None) -> None:
    if not raw_session_token:
        return
    sess_hash = _hash_token(raw_session_token, settings.secret_key)
    with open_users(settings) as conn:
        conn.execute("DELETE FROM user_sessions WHERE session_hash = ?", (sess_hash,))
        conn.commit()


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Bootstrap admin user or generate one-time invite link")
    parser.add_argument("--email", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--name", default="Dr. Admin")
    parser.add_argument("--create-invite", action="store_true")
    args = parser.parse_args()
    st = AppSettings.from_env()
    from .db import init_users_db

    init_users_db(st)
    uid = ensure_admin_user(st, email=args.email, password=args.password, full_name=args.name)
    print(f"Admin user ready: user_id={uid}, email={args.email}")
    if args.create_invite:
        inv = create_invite(st, created_by=uid, note="CLI bootstrap invite")
        print(f"Invite token: {inv['token']} (expires {inv['expires_at']})")
