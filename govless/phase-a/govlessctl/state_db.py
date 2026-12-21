# goVLESS — Copyright (c) 2025-2026 potap1978. All rights reserved.
# Licensed under the goVLESS Source-Available License (see the LICENSE file).
# Redistribution, mirroring, or republishing in any form — whole or partial,
# modified or not — is prohibited without prior written permission.

"""state_db.py — sqlite3 wrapper for /var/lib/govless/state.db.

Schema:
    govless_audit(id, ts, admin_tg, action, target, before_json, after_json)
    govless_capabilities(key, status, details, updated_at)
    govless_admins(tg_id, invited_by, invited_at)
    admin_claimed(id=1, claimed_by, claimed_at)         -- single-row table
    pending_confirms(token, action, target, expected_string, expires_at)

WAL mode + busy_timeout=5000 for concurrency with the bot reader.
"""
from __future__ import annotations

import errno
import json
import os
import sqlite3
import stat
import subprocess
import sys
import time
from typing import Any, Iterable

DB_PATH = "/var/lib/govless/state.db"
LEGACY_PATH = "/opt/govless/state.db"  # pre Rule 3a migration source
_DB_SIDECAR_SUFFIXES = ("", "-wal", "-shm", "-journal")

# R5-UI-01: Run post-connect fd-based fchown/fchmod in a short-lived child PID
# so closing the fd NEVER releases POSIX fcntl advisory locks (WAL DMS lock)
# held by the parent process's open sqlite3.Connection.
_CHILD_FIX_DB_PERMS_CODE = """
import os, stat, sys
gid = int(sys.argv[1])
flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
for path in sys.argv[2:]:
    fd = None
    try:
        fd = os.open(path, flags)
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            continue
        if gid >= 0 and st.st_gid != gid:
            try:
                os.fchown(fd, -1, gid)
            except OSError:
                pass
        if (st.st_mode & 0o777) != 0o660:
            try:
                os.fchmod(fd, 0o660)
            except OSError:
                pass
    except OSError:
        continue
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
""".strip()


SCHEMA = [
    """CREATE TABLE IF NOT EXISTS govless_audit (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        ts INTEGER NOT NULL,
        admin_tg TEXT,
        action TEXT NOT NULL,
        target TEXT,
        before_json TEXT,
        after_json TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS idx_audit_ts ON govless_audit(ts DESC)",
    """CREATE TABLE IF NOT EXISTS govless_capabilities (
        key TEXT PRIMARY KEY,
        status TEXT NOT NULL,
        details TEXT,
        updated_at INTEGER
    )""",
    """CREATE TABLE IF NOT EXISTS govless_admins (
        tg_id TEXT PRIMARY KEY,
        invited_by TEXT,
        invited_at INTEGER
    )""",
    """CREATE TABLE IF NOT EXISTS admin_claimed (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        claimed_by TEXT,
        claimed_at INTEGER
    )""",
    """CREATE TABLE IF NOT EXISTS pending_confirms (
        token TEXT PRIMARY KEY,
        action TEXT NOT NULL,
        target TEXT,
        expected_string TEXT NOT NULL,
        expires_at INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS govless_meta (
        key TEXT PRIMARY KEY,
        value TEXT
    )""",
]


def _govless_gid() -> int | None:
    try:
        import grp
        return grp.getgrnam("govless").gr_gid
    except (KeyError, ImportError):
        return None


def _ensure_parent_setgid(path: str) -> None:
    """Ensure /var/lib/govless (or govless-owned parent) has setgid bit so new
    SQLite -wal/-shm/-journal sidecars inherit gid=govless (R5-UI-01)."""
    parent = os.path.dirname(path)
    if not parent:
        return
    gid = _govless_gid()
    if gid is None:
        return
    try:
        st = os.lstat(parent)
    except OSError:
        return
    if not stat.S_ISDIR(st.st_mode):
        return
    is_prod_dir = os.path.realpath(parent) == os.path.realpath(os.path.dirname(DB_PATH))
    if st.st_gid != gid and not (is_prod_dir and os.geteuid() == 0):
        return
    if st.st_gid != gid:
        try:
            os.chown(parent, -1, gid)
        except OSError:
            return
    if (st.st_mode & 0o2000) == 0:
        try:
            os.chmod(parent, (st.st_mode & 0o7777) | 0o2000)
        except OSError:
            pass


def _reject_symlink_db_files(path: str) -> None:
    """Refuse symlinks or non-regular files for state.db and sidecars (U26-SEC-02 / R5-D-03)."""
    for suffix in _DB_SIDECAR_SUFFIXES:
        f = path + suffix
        try:
            st = os.lstat(f)
        except FileNotFoundError:
            continue
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
            raise OSError(errno.ELOOP, "refusing to open symlinked or non-regular state DB file", f)


def _fix_existing_db_perms(path: str) -> None:
    """Fix mode/group on pre-existing DB files strictly BEFORE _connect() opens
    sqlite3 locks. Checks lstat() first so already-correct files are never opened."""
    gid = _govless_gid()
    open_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    for suffix in _DB_SIDECAR_SUFFIXES:
        f = path + suffix
        try:
            st0 = os.lstat(f)
        except OSError:
            continue
        if stat.S_ISLNK(st0.st_mode) or not stat.S_ISREG(st0.st_mode):
            continue
        need_gid = gid is not None and st0.st_gid != gid
        need_mode = (st0.st_mode & 0o777) != 0o660
        if not need_gid and not need_mode:
            continue
        fd: int | None = None
        try:
            fd = os.open(f, open_flags)
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode):
                continue
            if gid is not None and st.st_gid != gid:
                try:
                    os.fchown(fd, -1, gid)
                except OSError:
                    pass
            if (st.st_mode & 0o777) != 0o660:
                try:
                    os.fchmod(fd, 0o660)
                except OSError:
                    pass
        except OSError:
            continue
        finally:
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass


def _maybe_migrate_legacy() -> None:
    """Move /opt/govless/state.db -> /var/lib/govless/state.db if needed (Rule 3a)."""
    if os.path.exists(DB_PATH) or os.path.islink(DB_PATH):
        return
    if not os.path.exists(LEGACY_PATH) or os.path.islink(LEGACY_PATH):
        return
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    try:
        os.rename(LEGACY_PATH, DB_PATH)
    except OSError:
        # cross-device: copy + remove
        import shutil
        shutil.copy2(LEGACY_PATH, DB_PATH)
        os.remove(LEGACY_PATH)


def _connect(path: str = DB_PATH) -> sqlite3.Connection:
    _reject_symlink_db_files(path)
    conn = sqlite3.connect(path, timeout=5.0, isolation_level=None)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.row_factory = sqlite3.Row
    except Exception:
        try:
            conn.close()
        except Exception:
            pass
        raise
    return conn


class StateDB:
    def __init__(self, path: str = DB_PATH):
        _maybe_migrate_legacy()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self.path = path
        _ensure_parent_setgid(path)
        _reject_symlink_db_files(path)
        _fix_existing_db_perms(path)
        self.conn = _connect(path)
        self._init_schema()
        self.conn.commit()
        self._fix_db_perms()

    def _fix_db_perms(self) -> None:
        # Agent-04 P0 / CTL-02 / U26-SEC-02 / R5-UI-01:
        # Inspect state.db and sidecars using os.lstat() ONLY — NEVER call
        # os.open() + os.close() in-process while self.conn is open, because
        # POSIX fcntl releases ALL advisory locks (including SQLite's WAL DMS
        # lock) on that inode when any fd in the same PID is closed. Delegate
        # any needed fchown/fchmod to a short-lived child PID with O_NOFOLLOW.
        gid = _govless_gid()
        need_fix: list[str] = []
        for suffix in _DB_SIDECAR_SUFFIXES:
            f = self.path + suffix
            try:
                st = os.lstat(f)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
                continue
            if (st.st_mode & 0o777) != 0o660 or (gid is not None and st.st_gid != gid):
                need_fix.append(f)
        if not need_fix:
            return
        try:
            subprocess.run(
                [
                    sys.executable,
                    "-c",
                    _CHILD_FIX_DB_PERMS_CODE,
                    str(gid if gid is not None else -1),
                    *need_fix,
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            pass

    def _init_schema(self) -> None:
        cur = self.conn.cursor()
        for stmt in SCHEMA:
            cur.execute(stmt)
        self._migrate_schema()

    def _table_columns(self, table: str) -> dict[str, sqlite3.Row]:
        rows = self.conn.execute(f"PRAGMA table_info({table})").fetchall()
        return {str(r["name"]): r for r in rows}

    def _add_column_if_missing(self, table: str, name: str, definition: str) -> None:
        if name not in self._table_columns(table):
            self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {name} {definition}")

    def _migrate_schema(self) -> None:
        # Older Phase-A snapshots created govless_audit with before/after
        # columns. CREATE TABLE IF NOT EXISTS does not add the newer JSON
        # columns, so first write after upgrade could 500 from govlessctl.
        self._add_column_if_missing("govless_audit", "before_json", "TEXT")
        self._add_column_if_missing("govless_audit", "after_json", "TEXT")

    # ── Audit ──────────────────────────────────────────────────────────
    def audit(
        self,
        admin_tg: str | int | None,
        action: str,
        target: str | None,
        before: Any = None,
        after: Any = None,
    ) -> int:
        admin_tg_db = str(admin_tg) if admin_tg is not None else None
        admin_col = self._table_columns("govless_audit").get("admin_tg")
        if admin_tg_db is None and admin_col is not None and bool(admin_col["notnull"]):
            admin_tg_db = "local"
        cur = self.conn.execute(
            "INSERT INTO govless_audit(ts, admin_tg, action, target, before_json, after_json) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (
                int(time.time()),
                admin_tg_db,
                action,
                target,
                json.dumps(before, ensure_ascii=False) if before is not None else None,
                json.dumps(after, ensure_ascii=False) if after is not None else None,
            ),
        )
        return int(cur.lastrowid or 0)

    def audit_tail(self, limit: int = 50) -> list[dict]:
        limit = max(1, min(int(limit), 200))
        rows = self.conn.execute(
            "SELECT ts, admin_tg, action, target FROM govless_audit "
            "ORDER BY ts DESC, rowid DESC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(r) for r in rows]

    # ── Capabilities ───────────────────────────────────────────────────
    def get_capabilities(self) -> dict[str, dict]:
        rows = self.conn.execute(
            "SELECT key, status, details, updated_at FROM govless_capabilities"
        ).fetchall()
        return {r["key"]: dict(r) for r in rows}

    def set_capability(self, key: str, status: str, details: str | None = None) -> None:
        self.conn.execute(
            "INSERT INTO govless_capabilities(key, status, details, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET status=excluded.status, details=excluded.details, "
            "updated_at=excluded.updated_at",
            (key, status, details, int(time.time())),
        )

    # ── Admin claim / list / invite ────────────────────────────────────
    def admin_claim_atomic(self, submitted_token: str, expected_token: str, tg_id: str | int) -> bool:
        """Atomically claim the first-admin slot. Returns True on success.

        Uses BEGIN IMMEDIATE so concurrent claimers serialize on the write lock.
        Token comparison is constant-time.
        """
        import hmac
        # R7-D-02: reject lone UTF-16 surrogates before comparing or binding to SQLite.
        try:
            submitted_b = str(submitted_token).encode("utf-8")
            expected_b = str(expected_token).encode("utf-8")
            tg_str = str(tg_id)
            tg_str.encode("utf-8")
        except UnicodeEncodeError:
            return False
        if not hmac.compare_digest(submitted_b, expected_b):
            return False

        cur = self.conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            row = cur.execute(
                "SELECT claimed_by FROM admin_claimed WHERE id = 1"
            ).fetchone()
            if row is not None and row["claimed_by"]:
                cur.execute("COMMIT")
                return False
            cur.execute(
                "INSERT INTO admin_claimed(id, claimed_by, claimed_at) VALUES (1, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET claimed_by=excluded.claimed_by, "
                "claimed_at=excluded.claimed_at",
                (tg_str, int(time.time())),
            )
            cur.execute(
                "INSERT OR IGNORE INTO govless_admins(tg_id, invited_by, invited_at) VALUES (?, ?, ?)",
                (tg_str, "self-claim", int(time.time())),
            )
            cur.execute("COMMIT")
            return True
        except Exception:
            cur.execute("ROLLBACK")
            raise


    def admin_claim_first_atomic(self, tg_id):
        """Claim first-admin slot WITHOUT a token (UX simplification).
        Atomic via BEGIN IMMEDIATE — concurrent /start race-safe."""
        tg_str = str(tg_id)
        try:
            tg_str.encode("utf-8")
        except UnicodeEncodeError:
            return False
        cur = self.conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            row = cur.execute(
                "SELECT claimed_by FROM admin_claimed WHERE id = 1"
            ).fetchone()
            already = row is not None and row["claimed_by"] is not None
            if already:
                cur.execute("ROLLBACK")
                return False
            cur.execute(
                "INSERT OR REPLACE INTO admin_claimed(id, claimed_by, claimed_at) VALUES (1, ?, ?)",
                (tg_str, int(time.time()))
            )
            cur.execute(
                "INSERT OR IGNORE INTO govless_admins(tg_id, invited_by, invited_at) VALUES (?, NULL, ?)",
                (tg_str, int(time.time()))
            )
            cur.execute("COMMIT")
            return True
        except Exception:
            try: cur.execute("ROLLBACK")
            except Exception: pass
            raise

    def is_admin_claimed(self) -> bool:
        row = self.conn.execute("SELECT claimed_by FROM admin_claimed WHERE id = 1").fetchone()
        return bool(row is not None and row["claimed_by"])

    def get_admin_ids(self) -> list[str]:
        rows = self.conn.execute(
            "SELECT tg_id FROM govless_admins ORDER BY invited_at ASC"
        ).fetchall()
        return [r["tg_id"] for r in rows]

    def invite_admin(self, tg_id: str | int, invited_by: str | int | None = None) -> bool:
        """Idempotent admin invite. Returns True if newly added, False if already present."""
        cur = self.conn.execute(
            "INSERT OR IGNORE INTO govless_admins(tg_id, invited_by, invited_at) VALUES (?, ?, ?)",
            (str(tg_id), str(invited_by) if invited_by is not None else None, int(time.time())),
        )
        return cur.rowcount > 0

    # ── Pending confirms (typed-confirm tokens) ────────────────────────
    def store_pending_confirm(
        self, token: str, action: str, target: str | None, expected_string: str, ttl: int = 300
    ) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO pending_confirms(token, action, target, expected_string, expires_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (token, action, target, expected_string, int(time.time()) + int(ttl)),
        )

    def consume_pending_confirm(
        self,
        token: str,
        submitted: str,
        *,
        expected_action: str | None = None,
        expected_target: str | None = None,
    ) -> dict | None:
        """Atomic single-use consumption with TTL and optional action/target checks.
        Returns row dict on match, else None.
        """
        import hmac

        # R7-D-02: reject non-strings / lone UTF-16 surrogates BEFORE binding to
        # SQLite so malformed confirm_token="\ud800" cleanly returns None (412)
        # instead of raising UnicodeEncodeError (HTTP 500 -32603).
        if not isinstance(token, str) or not token or not isinstance(submitted, str):
            return None
        try:
            token.encode("utf-8")
            submitted_b = submitted.encode("utf-8")
        except UnicodeEncodeError:
            return None

        now = int(time.time())
        cur = self.conn.cursor()
        cur.execute("BEGIN IMMEDIATE")
        try:
            cur.execute("DELETE FROM pending_confirms WHERE expires_at < ?", (now,))
            row = cur.execute(
                "SELECT action, target, expected_string, expires_at FROM pending_confirms WHERE token = ?",
                (token,),
            ).fetchone()
            if row is None:
                cur.execute("COMMIT")
                return None
            if row["expires_at"] < now:
                cur.execute("DELETE FROM pending_confirms WHERE token = ?", (token,))
                cur.execute("COMMIT")
                return None
            if expected_action is not None and row["action"] != expected_action:
                cur.execute("COMMIT")
                return None
            if expected_target is not None and (row["target"] or "") != (expected_target or ""):
                cur.execute("COMMIT")
                return None
            if not hmac.compare_digest(
                submitted_b,
                str(row["expected_string"]).encode("utf-8", "surrogatepass"),
            ):
                cur.execute("COMMIT")
                return None
            del_cur = cur.execute("DELETE FROM pending_confirms WHERE token = ?", (token,))
            if del_cur.rowcount != 1:
                cur.execute("ROLLBACK")
                return None
            cur.execute("COMMIT")
            return dict(row)
        except Exception:
            try:
                cur.execute("ROLLBACK")
            except Exception:
                pass
            raise

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass

    @staticmethod
    def _is_corruption_error(exc: sqlite3.DatabaseError) -> bool:
        """Return True only for genuine SQLite file corruption, never transient locks (R6-D-02)."""
        errcode = getattr(exc, "sqlite_errorcode", None)
        corrupt_codes = (
            getattr(sqlite3, "SQLITE_CORRUPT", 11),
            getattr(sqlite3, "SQLITE_NOTADB", 26),
        )
        if errcode is not None and (errcode in corrupt_codes or (errcode & 0xFF) in corrupt_codes):
            return True
        msg = str(exc).lower()
        if "malformed" in msg or "not a database" in msg:
            return True
        if isinstance(exc, sqlite3.OperationalError):
            return False
        return type(exc) is sqlite3.DatabaseError

    def reopen(self) -> None:
        self.close()
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        _ensure_parent_setgid(self.path)
        try:
            _reject_symlink_db_files(self.path)
            _fix_existing_db_perms(self.path)
            self.conn = _connect(self.path)
            self._init_schema()
            qc = self.conn.execute("PRAGMA quick_check(1)").fetchone()
            if qc is not None and str(qc[0]).lower() != "ok":
                raise sqlite3.DatabaseError(f"database disk image is malformed: {qc[0]}")
            self.conn.commit()
            self._fix_db_perms()
        except sqlite3.DatabaseError as exc:
            if not self._is_corruption_error(exc):
                raise
            self.close()
            ts = int(time.time())
            quarantine_base = f"{self.path}.corrupt.{ts}"
            if os.path.exists(quarantine_base):
                quarantine_base = f"{quarantine_base}.{os.getpid()}"
            for suffix in _DB_SIDECAR_SUFFIXES:
                src = self.path + suffix
                if os.path.exists(src) or os.path.islink(src):
                    try:
                        os.replace(src, quarantine_base + suffix)
                    except OSError:
                        try:
                            os.unlink(src)
                        except OSError:
                            pass
            _reject_symlink_db_files(self.path)
            _fix_existing_db_perms(self.path)
            self.conn = _connect(self.path)
            self._init_schema()
            self.conn.commit()
            self._fix_db_perms()
