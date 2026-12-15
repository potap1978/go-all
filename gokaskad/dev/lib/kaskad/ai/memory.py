"""3-Tier Persistent AI Memory & Context Compression (``/var/lib/kaskad/ai_memory.db``).

Architecture (SPEC-AI-MCP §5.1):
- Tier 1 (``messages``)  : Hot window of last ``12`` turns verbatim.
- Tier 2 (``summaries``) : Automatic compaction when uncompacted history exceeds
                           ``6,000`` estimated tokens or after ``>= 30 min`` session idle,
                           compressing older turns into structured 200-350 token Episode
                           Summaries + ``YYYY-MM`` Monthly Rollups so injected long-term
                           memory context always stays ``<= 1,200`` tokens.
- Tier 3 (``facts`` + ``memory_fts`` FTS5) : Pinned topology/admin rules and full-text
                           search ``search_memory(query)`` across episodes, facts, and
                           historical repairs from weeks or months ago.

Security & Resource Guarantees:
- Mode ``0600`` on ``ai_memory.db`` (and WAL/SHM sidecars), SQLite WAL journal.
- Zero idle footprint: no file or connection is opened until a read/write call;
  read-only checks return empty defaults without creating ``ai_memory.db``.
- All stored text is scrubbed via ``store.scrub_secrets``.
- Bounded ``<= 16 MB`` with automatic pruning of oldest archived turns.
"""

import json
import os
import re
import sqlite3
import time

from .. import util
from . import store

HOT_WINDOW = 12
COMPACT_TOKEN_THRESHOLD = 6000
IDLE_GAP_SECONDS = 1800          # 30 minutes
MAX_MEMORY_CONTEXT_TOKENS = 1200
MAX_EPISODE_TOKENS = 340
MAX_MONTHLY_TOKENS = 300
MAX_DB_BYTES = 16 * 1024 * 1024
RETENTION_DAYS = 30
SUMMARY_RETENTION_DAYS = 180
MAX_MESSAGE_TOKENS = 2000
MAX_ACTIONS_BYTES = 4096
_MEMORY_POLICY = {
    "retention_days": RETENTION_DAYS,
    "summary_retention_days": SUMMARY_RETENTION_DAYS,
    "history_token_limit": COMPACT_TOKEN_THRESHOLD,
    "hot_window": HOT_WINDOW,
}

_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_\u0400-\u04FF]{2,}")


def estimate_tokens(text):
    """Fast conservative token estimator (~3.6 UTF-8 chars/token across RU/EN)."""
    if not text:
        return 0
    s = str(text)
    return max(1, (len(s) * 10 + 35) // 36)


def _clamp_tokens(text, max_tokens):
    s = str(text or "").strip()
    if not s:
        return ""
    max_chars = max(32, int(max_tokens * 3.5))
    if len(s) <= max_chars:
        return s
    return s[: max_chars - 1].rstrip() + "\u2026"


def _fmt_utc(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(int(ts or 0)))


def _month_key(ts):
    return time.strftime("%Y-%m", time.gmtime(int(ts or time.time())))


def _chmod_db_files(db_path):
    for suffix in ("", "-wal", "-shm"):
        p = db_path + suffix
        if os.path.exists(p):
            try:
                os.chmod(p, 0o600)
            except OSError:
                pass


def _connect(db_path=None, create=True, maintenance=False, now_ts=None):
    # Shared by web, Telegram, confirmations, Autopilot and MCP. An opt-out
    # suspends both retrieval and recording. Only an explicit clear can erase history.
    if not maintenance and not store.load_config().get("memory_enabled", True):
        return None
    path = db_path or store.ai_memory_db_path()
    if not create and not os.path.isfile(path):
        return None
    store.ensure_private_parent(path)
    existed = os.path.exists(path)
    conn = sqlite3.connect(path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    if not existed:
        _chmod_db_files(path)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA foreign_keys=ON")
    _init_schema(conn)
    if not maintenance:
        if conn.execute("PRAGMA user_version").fetchone()[0] == 0:
            _upgrade_history(conn, path, now_ts)
        _expire_history(conn, int(time.time() if now_ts is None else now_ts))
    _chmod_db_files(path)
    return conn


def _has_fts5(conn):
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='memory_fts'"
    ).fetchone()
    return row is not None


def _init_schema(conn):
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts INTEGER NOT NULL,
            channel TEXT NOT NULL DEFAULT 'web',
            source TEXT NOT NULL DEFAULT 'text',
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            actions_json TEXT NOT NULL DEFAULT '[]',
            est_tokens INTEGER NOT NULL DEFAULT 0,
            compacted INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_messages_compacted_id ON messages(compacted, id);
        CREATE INDEX IF NOT EXISTS idx_messages_ts ON messages(ts);

        CREATE TABLE IF NOT EXISTS summaries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            kind TEXT NOT NULL,
            period_key TEXT NOT NULL DEFAULT '',
            ts_start INTEGER NOT NULL,
            ts_end INTEGER NOT NULL,
            turn_count INTEGER NOT NULL DEFAULT 0,
            summary TEXT NOT NULL,
            est_tokens INTEGER NOT NULL DEFAULT 0
        );
        CREATE INDEX IF NOT EXISTS idx_summaries_kind_ts ON summaries(kind, ts_end);

        CREATE TABLE IF NOT EXISTS facts (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'admin',
            updated_at INTEGER NOT NULL
        );
        """
    )
    try:
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(
                doc_type,
                ref_id,
                ts UNINDEXED,
                title,
                body
            )
            """
        )
    except sqlite3.OperationalError:
        pass
    conn.commit()


def _upgrade_history(conn, path, now_ts):
    """Bound legacy turns and remove orphaned search hits before the first prompt on upgrade."""
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        if conn.execute("PRAGMA user_version").fetchone()[0]:
            return
        for row in conn.execute(
            "SELECT id,ts,role,channel,content,actions_json FROM messages "
            "WHERE length(content)>? OR length(CAST(actions_json AS BLOB))>?",
            (int(MAX_MESSAGE_TOKENS * 3.5), MAX_ACTIONS_BYTES),
        ).fetchall():
            text = _clamp_tokens(row["content"], MAX_MESSAGE_TOKENS)
            actions = row["actions_json"] if len(row["actions_json"].encode()) <= MAX_ACTIONS_BYTES else "[]"
            cost = estimate_tokens(text) + estimate_tokens(actions) // 2
            conn.execute("UPDATE messages SET content=?, actions_json=?, est_tokens=? WHERE id=?",
                         (text, actions, cost, row["id"]))
            _fts_index(conn, "message", row["id"], row["ts"], "%s (%s)" % (row["role"], row["channel"]), text)
        _prune_fts(conn)
        _maybe_compact_locked(conn, now_ts=now_ts)
        conn.execute("PRAGMA user_version=1")
    _enforce_size_cap_locked(conn, path)


def _prune_fts(conn):
    if _has_fts5(conn):
        conn.execute(
            "DELETE FROM memory_fts WHERE (doc_type='message' AND CAST(ref_id AS INTEGER) NOT IN "
            "(SELECT id FROM messages)) OR (doc_type IN ('episode','monthly') AND CAST(ref_id AS INTEGER) "
            "NOT IN (SELECT id FROM summaries))"
        )


def _expire_history(conn, now_ts):
    """Lazy retention on reads too. Keep pinned facts, summarize aged raw turns before removal."""
    raw_cutoff = now_ts - RETENTION_DAYS * 86400
    summary_cutoff = now_ts - SUMMARY_RETENTION_DAYS * 86400
    if not conn.execute("SELECT 1 FROM messages WHERE ts < ? LIMIT 1", (raw_cutoff,)).fetchone() and not \
            conn.execute("SELECT 1 FROM summaries WHERE ts_start < ? LIMIT 1", (summary_cutoff,)).fetchone():
        return
    with conn:
        conn.execute("DELETE FROM summaries WHERE ts_start < ?", (summary_cutoff,))
        conn.execute("DELETE FROM messages WHERE ts < ?", (summary_cutoff,))
        rows = conn.execute("SELECT * FROM messages WHERE ts < ? AND compacted=0 ORDER BY id", (raw_cutoff,)).fetchall()
        if rows:
            _archive_rows(conn, rows)
        conn.execute("DELETE FROM messages WHERE ts < ?", (raw_cutoff,))
        _prune_fts(conn)


def _fts_index(conn, doc_type, ref_id, ts, title, body):
    if not _has_fts5(conn):
        return
    conn.execute(
        "DELETE FROM memory_fts WHERE doc_type = ? AND ref_id = ?",
        (str(doc_type), str(ref_id)),
    )
    if body:
        conn.execute(
            "INSERT INTO memory_fts(doc_type, ref_id, ts, title, body) VALUES (?, ?, ?, ?, ?)",
            (str(doc_type), str(ref_id), str(int(ts or 0)), str(title or ""), str(body)),
        )


def _synthesize_episode_summary(rows, summarizer_fn=None):
    """Build a structured 200-350 token Episode Summary from archived turn rows."""
    if not rows:
        return ""
    ts_start = int(rows[0]["ts"])
    ts_end = int(rows[-1]["ts"])
    header = "[%s .. %s | %d turns]" % (_fmt_utc(ts_start), _fmt_utc(ts_end), len(rows))

    if callable(summarizer_fn):
        try:
            transcript = "\n".join(
                "%s: %s" % (r["role"], str(r["content"] or "")[:400]) for r in rows
            )
            custom = store.scrub_secrets(str(summarizer_fn(transcript) or "").strip())
            if custom:
                return _clamp_tokens("%s %s" % (header, custom), MAX_EPISODE_TOKENS)
        except Exception:  # noqa: BLE001
            pass

    user_asks = []
    tools_run = []
    outcomes = []
    for r in rows:
        role = r["role"]
        txt = " ".join(str(r["content"] or "").split())
        if role == "user" and txt:
            snippet = txt[:140] + ("\u2026" if len(txt) > 140 else "")
            if snippet not in user_asks:
                user_asks.append(snippet)
        elif role == "assistant" and txt:
            snippet = txt[:160] + ("\u2026" if len(txt) > 160 else "")
            outcomes.append(snippet)
        try:
            acts = json.loads(r["actions_json"] or "[]")
        except ValueError:
            acts = []
        if isinstance(acts, list):
            for a in acts:
                if isinstance(a, dict) and a.get("tool"):
                    tlabel = "%s(%s)" % (a["tool"], "ok" if a.get("ok", True) else "err")
                    if tlabel not in tools_run:
                        tools_run.append(tlabel)
                elif isinstance(a, str) and a not in tools_run:
                    tools_run.append(a)

    parts = [header]
    if user_asks:
        parts.append("Topics: " + "; ".join(user_asks[:4]))
    if tools_run:
        parts.append("Actions: " + ", ".join(tools_run[:8]))
    if outcomes:
        parts.append("Outcome: " + " | ".join(outcomes[-2:]))
    summary = store.scrub_secrets(" ".join(parts))
    return _clamp_tokens(summary, MAX_EPISODE_TOKENS)


def _rollup_monthly_locked(conn):
    """Roll up older episode summaries into compact YYYY-MM monthly summaries."""
    episodes = conn.execute(
        "SELECT id, ts_start, ts_end, turn_count, summary, est_tokens "
        "FROM summaries WHERE kind = 'episode' ORDER BY ts_end ASC, id ASC"
    ).fetchall()
    if len(episodes) <= 4:
        return 0

    # Keep the newest 3 episodes verbatim; roll older episodes into monthly records.
    to_roll = episodes[:-3]
    by_month = {}
    for ep in to_roll:
        mk = _month_key(ep["ts_end"])
        by_month.setdefault(mk, []).append(ep)

    rolled = 0
    for mk, items in by_month.items():
        existing = conn.execute(
            "SELECT id, ts_start, ts_end, turn_count, summary FROM summaries "
            "WHERE kind = 'monthly' AND period_key = ?",
            (mk,),
        ).fetchone()
        ts_start = min(int(x["ts_start"]) for x in items)
        ts_end = max(int(x["ts_end"]) for x in items)
        turns = sum(int(x["turn_count"]) for x in items)
        pieces = []
        if existing:
            ts_start = min(ts_start, int(existing["ts_start"]))
            ts_end = max(ts_end, int(existing["ts_end"]))
            turns += int(existing["turn_count"])
            pieces.append(str(existing["summary"]).partition("] ")[-1])
        for x in items:
            pieces.append(str(x["summary"]))
        merged = _clamp_tokens(
            "[Month %s | %d turns] %s" % (mk, turns, " // ".join(reversed(pieces))),
            MAX_MONTHLY_TOKENS,
        )
        est = estimate_tokens(merged)
        if existing:
            mid = int(existing["id"])
            conn.execute(
                "UPDATE summaries SET ts_start=?, ts_end=?, turn_count=?, summary=?, est_tokens=? WHERE id=?",
                (ts_start, ts_end, turns, merged, est, mid),
            )
        else:
            cur = conn.execute(
                "INSERT INTO summaries(kind, period_key, ts_start, ts_end, turn_count, summary, est_tokens) "
                "VALUES ('monthly', ?, ?, ?, ?, ?, ?)",
                (mk, ts_start, ts_end, turns, merged, est),
            )
            mid = int(cur.lastrowid)
        _fts_index(conn, "monthly", mid, ts_end, "Month %s" % mk, merged)

        ep_ids = [int(x["id"]) for x in items]
        for eid in ep_ids:
            conn.execute("DELETE FROM summaries WHERE id = ?", (eid,))
            if _has_fts5(conn):
                conn.execute("DELETE FROM memory_fts WHERE doc_type = 'episode' AND ref_id = ?", (str(eid),))
        rolled += len(ep_ids)
    return rolled


def _enforce_size_cap_locked(conn, db_path):
    """Keep ai_memory.db strictly <= 16 MB by pruning oldest archived raw rows."""
    # Include committed WAL pages, which may not have reached the main file yet.
    size = conn.execute("PRAGMA page_count").fetchone()[0] * conn.execute("PRAGMA page_size").fetchone()[0]
    if size <= MAX_DB_BYTES:
        return False

    conn.execute(
        "DELETE FROM messages WHERE compacted = 1 AND id IN ("
        "SELECT id FROM messages WHERE compacted = 1 ORDER BY id ASC LIMIT 500)"
    )
    _prune_fts(conn)
    _rollup_monthly_locked(conn)
    conn.commit()
    try:
        conn.execute("VACUUM")
    except sqlite3.OperationalError:
        pass
    return True


def _maybe_compact_locked(conn, now_ts=None, force=False, summarizer_fn=None):
    rows = conn.execute(
        "SELECT id, ts, channel, source, role, content, actions_json, est_tokens "
        "FROM messages WHERE compacted = 0 ORDER BY id ASC"
    ).fetchall()
    if not rows:
        return 0

    # Bound the prompt even for a few very large turns. Summarize the oldest
    # prefix as soon as it would disappear from recent_messages().
    tokens = 0
    keep = 0
    for row in reversed(rows):
        cost = int(row["est_tokens"] or 0)
        if keep >= HOT_WINDOW or (keep and tokens + cost > COMPACT_TOKEN_THRESHOLD):
            break
        tokens += cost
        keep += 1
    # A resumed session keeps its recent turns while folding earlier context into a local episode.
    now_val = int(time.time() if now_ts is None else now_ts)
    if force or now_val - int(rows[-1]["ts"]) >= IDLE_GAP_SECONDS:
        keep = min(keep, HOT_WINDOW // 2)
    if keep == len(rows):
        return 0
    return _archive_rows(conn, rows[:-keep], summarizer_fn)


def _archive_rows(conn, overflow, summarizer_fn=None):
    ep_text = _synthesize_episode_summary(overflow, summarizer_fn=summarizer_fn)
    est = estimate_tokens(ep_text)
    ts_start = int(overflow[0]["ts"])
    ts_end = int(overflow[-1]["ts"])
    cur = conn.execute(
        "INSERT INTO summaries(kind, period_key, ts_start, ts_end, turn_count, summary, est_tokens) "
        "VALUES ('episode', ?, ?, ?, ?, ?, ?)",
        (_month_key(ts_end), ts_start, ts_end, len(overflow), ep_text, est),
    )
    ep_id = int(cur.lastrowid)
    _fts_index(conn, "episode", ep_id, ts_end, "Episode %s" % _fmt_utc(ts_start), ep_text)

    ids = [int(r["id"]) for r in overflow]
    placeholders = ",".join("?" for _ in ids)
    conn.execute("UPDATE messages SET compacted = 1 WHERE id IN (%s)" % placeholders, ids)
    # Remove compacted raw messages older than the latest 80 archived turns so DB stays tiny
    deleted = conn.execute(
        "DELETE FROM messages WHERE compacted = 1 AND id NOT IN ("
        "SELECT id FROM messages WHERE compacted = 1 ORDER BY id DESC LIMIT 80)"
    )
    if deleted.rowcount:
        _prune_fts(conn)
    _rollup_monthly_locked(conn)
    return len(overflow)


def append_message(role, content, channel="web", source="text", actions=None, ts=None, db_path=None, summarizer_fn=None):
    """Append a scrubbed conversation message and trigger Tier-2 compaction when needed."""
    path = db_path or store.ai_memory_db_path()
    clean_role = str(role or "user").strip().lower()
    if clean_role not in ("user", "assistant", "system"):
        clean_role = "user"
    clean_text = _clamp_tokens(store.scrub_secrets(str(content or "").strip()), MAX_MESSAGE_TOKENS)
    clean_actions = store.scrub_secrets(actions if isinstance(actions, list) else [])
    actions_str = json.dumps(clean_actions, ensure_ascii=False)
    if len(actions_str.encode("utf-8")) > MAX_ACTIONS_BYTES:
        clean_actions = [{"tool": str(a["tool"])[:64], "ok": bool(a.get("ok", True))}
                         for a in clean_actions[:12] if isinstance(a, dict) and a.get("tool")]
        actions_str = json.dumps(clean_actions, ensure_ascii=False)
    channel = str(channel or "web")[:32]
    source = str(source or "text")[:32]
    now_ts = int(time.time() if ts is None else ts)
    est = estimate_tokens(clean_text) + estimate_tokens(actions_str) // 2

    conn = _connect(path, create=True, now_ts=now_ts)
    if conn is None:
        return {"id": None, "est_tokens": 0, "compacted_turns": 0}
    try:
        conn.execute("BEGIN IMMEDIATE")
        # Check if previous uncompacted message was >= 30 min ago before adding the new turn
        prev = conn.execute(
            "SELECT ts FROM messages WHERE compacted = 0 ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if prev is not None and (now_ts - int(prev["ts"])) >= IDLE_GAP_SECONDS:
            _maybe_compact_locked(conn, now_ts=now_ts, force=True, summarizer_fn=summarizer_fn)

        cur = conn.execute(
            "INSERT INTO messages(ts, channel, source, role, content, actions_json, est_tokens, compacted) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0)",
            (now_ts, str(channel or "web"), str(source or "text"), clean_role, clean_text, actions_str, est),
        )
        mid = int(cur.lastrowid)
        if clean_text:
            _fts_index(conn, "message", mid, now_ts, "%s (%s)" % (clean_role, channel), clean_text)
        compacted = _maybe_compact_locked(conn, now_ts=now_ts, force=False, summarizer_fn=summarizer_fn)
        conn.commit()
        _enforce_size_cap_locked(conn, path)
        _chmod_db_files(path)
        return {"id": mid, "est_tokens": est, "compacted_turns": compacted}
    finally:
        conn.close()


def maybe_compact(force=False, now_ts=None, db_path=None, summarizer_fn=None):
    """Trigger Tier-2 compaction explicitly (e.g. after idle timeout or in tests)."""
    path = db_path or store.ai_memory_db_path()
    conn = _connect(path, create=False, now_ts=now_ts)
    if conn is None:
        return 0
    try:
        conn.execute("BEGIN IMMEDIATE")
        count = _maybe_compact_locked(conn, now_ts=now_ts, force=force, summarizer_fn=summarizer_fn)
        conn.commit()
        _enforce_size_cap_locked(conn, path)
        return count
    finally:
        conn.close()


def _fold_idle_history(conn):
    """Fold an inactive dialog before either a panel read or the model reads its context."""
    rows = conn.execute("SELECT ts FROM messages WHERE compacted = 0 ORDER BY id DESC LIMIT ?",
                        (HOT_WINDOW // 2 + 1,)).fetchall()
    if len(rows) > HOT_WINDOW // 2 and time.time() - rows[0]["ts"] >= IDLE_GAP_SECONDS:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            _maybe_compact_locked(conn)  # Re-check after taking the writer lock.


def recent_messages(limit=HOT_WINDOW, db_path=None):
    """Return the Tier-1 Hot Window (last ``12`` uncompacted turns verbatim)."""
    conn = _connect(db_path, create=False)
    if conn is None:
        return []
    try:
        _fold_idle_history(conn)
        lim = max(1, min(50, int(limit or HOT_WINDOW)))
        rows = conn.execute(
            "SELECT id, ts, channel, source, role, content, actions_json "
            "FROM messages WHERE compacted = 0 ORDER BY id DESC LIMIT ?",
            (lim,),
        ).fetchall()
        out = []
        for r in reversed(rows):
            try:
                acts = json.loads(r["actions_json"] or "[]")
            except ValueError:
                acts = []
            out.append({
                "id": int(r["id"]),
                "ts": int(r["ts"]),
                "channel": str(r["channel"]),
                "source": str(r["source"]),
                "role": str(r["role"]),
                "content": str(r["content"]),
                "actions": acts if isinstance(acts, list) else [],
            })
        return out
    finally:
        conn.close()


def upsert_fact(key, value, category="admin", db_path=None):
    """Pin or update a long-term Tier-3 server/topology fact."""
    path = db_path or store.ai_memory_db_path()
    k = re.sub(r"[^A-Za-z0-9._:-]+", "_", str(key or "").strip())[:64]
    if not k:
        raise ValueError("Fact key must not be empty")
    v = _clamp_tokens(store.scrub_secrets(str(value or "").strip()), 120)
    cat = re.sub(r"[^a-z0-9_-]+", "", str(category or "admin").lower())[:24] or "admin"
    now_ts = int(time.time())
    conn = _connect(path, create=True)
    if conn is None:
        raise ValueError("AI memory is disabled")
    try:
        conn.execute(
            "INSERT INTO facts(key, value, category, updated_at) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, category=excluded.category, updated_at=excluded.updated_at",
            (k, v, cat, now_ts),
        )
        _fts_index(conn, "fact", k, now_ts, "Fact %s (%s)" % (k, cat), "%s: %s" % (k, v))
        conn.commit()
        _chmod_db_files(path)
        return {"key": k, "value": v, "category": cat, "updated_at": now_ts}
    finally:
        conn.close()


def delete_fact(key, db_path=None):
    conn = _connect(db_path, create=False)
    if conn is None:
        return False
    try:
        k = str(key or "").strip()
        cur = conn.execute("DELETE FROM facts WHERE key = ?", (k,))
        if _has_fts5(conn):
            conn.execute("DELETE FROM memory_fts WHERE doc_type = 'fact' AND ref_id = ?", (k,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def list_facts(limit=30, db_path=None):
    conn = _connect(db_path, create=False)
    if conn is None:
        return []
    try:
        lim = max(1, min(100, int(limit or 30)))
        rows = conn.execute(
            "SELECT key, value, category, updated_at FROM facts ORDER BY updated_at DESC LIMIT ?",
            (lim,),
        ).fetchall()
        return [
            {
                "key": str(r["key"]),
                "value": str(r["value"]),
                "category": str(r["category"]),
                "updated_at": int(r["updated_at"]),
            }
            for r in rows
        ]
    finally:
        conn.close()


def search_memory(query, limit=5, db_path=None):
    """Search Tier-3 FTS5 index across episodes, monthly rollups, facts, and turns."""
    conn = _connect(db_path, create=False)
    if conn is None:
        return []
    try:
        lim = max(1, min(20, int(limit or 5)))
        raw_q = str(query or "").strip()
        tokens = _FTS_TOKEN_RE.findall(raw_q)
        if not tokens:
            return []

        results = []
        if _has_fts5(conn):
            fts_expr = " OR ".join('"%s"*' % t.replace('"', "") for t in tokens[:8])
            rows = conn.execute(
                "SELECT doc_type, ref_id, ts, title, body, bm25(memory_fts) AS rank "
                "FROM memory_fts WHERE memory_fts MATCH ? ORDER BY rank ASC LIMIT ?",
                (fts_expr, lim),
            ).fetchall()
            for r in rows:
                results.append({
                    "type": str(r["doc_type"]),
                    "id": str(r["ref_id"]),
                    "ts": int(r["ts"] or 0),
                    "date": _fmt_utc(int(r["ts"] or 0)) if int(r["ts"] or 0) > 0 else "",
                    "title": str(r["title"]),
                    "snippet": str(r["body"])[:420],
                })
            return results

        # Fallback if SQLite was compiled without FTS5
        like_pat = "%" + tokens[0] + "%"
        for r in conn.execute(
            "SELECT id, kind, ts_end, summary FROM summaries WHERE summary LIKE ? ORDER BY ts_end DESC LIMIT ?",
            (like_pat, lim),
        ).fetchall():
            results.append({
                "type": str(r["kind"]),
                "id": str(r["id"]),
                "ts": int(r["ts_end"]),
                "date": _fmt_utc(int(r["ts_end"])),
                "title": str(r["kind"]),
                "snippet": str(r["summary"])[:420],
            })
        return results[:lim]
    finally:
        conn.close()


def build_memory_context(max_tokens=MAX_MEMORY_CONTEXT_TOKENS, db_path=None):
    """Assemble long-term memory block (Facts + Monthly + Episodes) strictly ``<= 1,200`` tokens."""
    budget = min(MAX_MEMORY_CONTEXT_TOKENS, max(120, int(max_tokens or MAX_MEMORY_CONTEXT_TOKENS)))
    conn = _connect(db_path, create=False)
    if conn is None:
        return {"text": "", "tokens": 0, "facts": 0, "summaries": 0}
    try:
        _fold_idle_history(conn)
        sections = []
        used = 0
        fact_count = 0
        sum_count = 0

        # 1. Pinned facts (up to 300 tokens)
        facts = conn.execute(
            "SELECT key, value, category FROM facts ORDER BY updated_at DESC LIMIT 20"
        ).fetchall()
        if facts:
            f_lines = []
            for f in facts:
                line = "- [%s] %s: %s" % (f["category"], f["key"], f["value"])
                t = estimate_tokens(line)
                if used + t > min(300, budget - 40):
                    break
                f_lines.append(line)
                used += t
                fact_count += 1
            if f_lines:
                sections.append("Pinned Server Facts:\n" + "\n".join(f_lines))

        # 2. Monthly rollups (up to 360 tokens)
        monthlies = conn.execute(
            "SELECT period_key, summary FROM summaries WHERE kind = 'monthly' ORDER BY period_key DESC LIMIT 3"
        ).fetchall()
        if monthlies:
            m_lines = []
            for m in monthlies:
                line = "- " + str(m["summary"])
                t = estimate_tokens(line)
                if used + t > min(660, budget - 40):
                    break
                m_lines.append(line)
                used += t
                sum_count += 1
            if m_lines:
                sections.append("Monthly Memory Rollups:\n" + "\n".join(m_lines))

        # 3. Recent Episode Summaries (remaining budget up to <= 1,200 tokens)
        episodes = conn.execute(
            "SELECT summary FROM summaries WHERE kind = 'episode' ORDER BY ts_end DESC, id DESC LIMIT 4"
        ).fetchall()
        if episodes:
            e_lines = []
            for ep in episodes:
                line = "- " + str(ep["summary"])
                t = estimate_tokens(line)
                if used + t > budget - 20:
                    break
                e_lines.append(line)
                used += t
                sum_count += 1
            if e_lines:
                sections.append("Recent Episode Summaries:\n" + "\n".join(e_lines))

        text = "\n\n".join(sections).strip()
        if estimate_tokens(text) > budget:
            text = _clamp_tokens(text, budget)
        return {
            "text": text,
            "tokens": estimate_tokens(text) if text else 0,
            "facts": fact_count,
            "summaries": sum_count,
        }
    finally:
        conn.close()


def stats(db_path=None):
    """Return memory DB statistics without creating the file if absent."""
    path = db_path or store.ai_memory_db_path()
    if not os.path.isfile(path):
        return {
            **_MEMORY_POLICY,
            "exists": False,
            "path": path,
            "size_bytes": 0,
            "max_bytes": MAX_DB_BYTES,
            "messages_hot": 0,
            "messages_archived": 0,
            "episodes": 0,
            "monthlies": 0,
            "facts": 0,
            "context_tokens": 0,
            "fts5": True,
        }
    conn = _connect(path, create=False, maintenance=not store.load_config()["memory_enabled"])
    if conn is None:
        return {**_MEMORY_POLICY, "exists": False, "path": path, "size_bytes": 0, "max_bytes": MAX_DB_BYTES}
    try:
        hot = conn.execute("SELECT COUNT(*) FROM messages WHERE compacted = 0").fetchone()[0]
        arch = conn.execute("SELECT COUNT(*) FROM messages WHERE compacted = 1").fetchone()[0]
        eps = conn.execute("SELECT COUNT(*) FROM summaries WHERE kind = 'episode'").fetchone()[0]
        mons = conn.execute("SELECT COUNT(*) FROM summaries WHERE kind = 'monthly'").fetchone()[0]
        fcts = conn.execute("SELECT COUNT(*) FROM facts").fetchone()[0]
        fts_ok = _has_fts5(conn)
    finally:
        conn.close()
    ctx = build_memory_context(db_path=path)
    size_bytes = 0
    for suffix in ("", "-wal", "-shm"):
        try:
            size_bytes += os.path.getsize(path + suffix)
        except OSError:
            pass
    return {
        **_MEMORY_POLICY,
        "exists": True,
        "path": path,
        "size_bytes": int(size_bytes),
        "max_bytes": MAX_DB_BYTES,
        "messages_hot": int(hot),
        "messages_archived": int(arch),
        "episodes": int(eps),
        "monthlies": int(mons),
        "facts": int(fcts),
        "context_tokens": int(ctx["tokens"]),
        "fts5": bool(fts_ok),
    }


def clear_memory(keep_facts=False, db_path=None):
    """Wipe conversation history & summaries from ``ai_memory.db`` (``[Очистить память]``)."""
    path = db_path or store.ai_memory_db_path()
    if path == store.ai_memory_db_path() and store.load_config().get("last_voice") is not None:
        store.save_config({"last_voice": None})
    if not os.path.isfile(path):
        return {"ok": True, "cleared": True}
    conn = _connect(path, create=False, maintenance=True)
    if conn is None:
        return {"ok": True, "cleared": True}
    try:
        conn.execute("DELETE FROM messages")
        conn.execute("DELETE FROM summaries")
        if not keep_facts:
            conn.execute("DELETE FROM facts")
            if _has_fts5(conn):
                conn.execute("DELETE FROM memory_fts")
        elif _has_fts5(conn):
            conn.execute("DELETE FROM memory_fts WHERE doc_type != 'fact'")
        conn.commit()
        try:
            conn.execute("VACUUM")
        except sqlite3.OperationalError:
            pass
    finally:
        conn.close()
    _chmod_db_files(path)
    return {"ok": True, "cleared": True, "keep_facts": bool(keep_facts)}
