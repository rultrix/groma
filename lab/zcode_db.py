"""ZCode's local DB: session inventory and sub-agent identity, read-only.

Measured on this machine's real files (2026-11-17, `~/.zcode/cli/db/db.sqlite`,
app 0.17.1, schema_migration 0025): sessions live in a `session` table whose
`directory` column knows the workspace and whose `parent_id` / `task_type`
columns mark sub-agents — the same shape `qoder_db.py` reads out of Qoder's
`local.db`, so the discipline is copied wholesale:

- inventory queries touch metadata columns and aggregates only (COUNT / MIN /
  MAX / GROUP BY); conversation bodies are read by exactly one function
  (`message_rows`), which exists for the vault and nothing else;
- the connection is always opened `mode=ro`: this file belongs to a running
  ZCode (it is a WAL database being written as we read it), never to Groma.

Sub-agent identity is structured, not parsed out of message text: a subagent
session is a normal row with `task_type = 'subagent_child'` and `parent_id`
pointing at the parent, and `model_usage.agent` names the agent kind
(`zcode-agent` for primaries, e.g. `zcode-Explore` for Explore sub-agents).

Consumers: `digest` (DB-only inventory branch), `discovery` (fifth candidate),
`collect` (vault extraction dispatch), `observe_this_machine` (sub-agent
identity for the observation page) and the `vault backfill-db` verb.
"""

from __future__ import annotations

import re
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_BASE = Path.home() / ".zcode"
DB_RELATIVE = Path("cli") / "db" / "db.sqlite"
MAX_HOURS_PER_SESSION = 168
CACHE_TTL_SECONDS = 30
_CACHE: dict = {}

# Session ids carry a harness prefix (`sess_<uuid>`, subagents
# `sess_subagent_agent_<uuid>`); the uuid tail is the stable part, so vault
# session keys are `zcode:<tail>`. The same tail is what transcript file names
# embed, which is why one regex serves both spellings. Kept local rather than
# imported from lab.digest: digest and discovery import this module, and the
# dependency has to stay one-way.
_UUID_TAIL = re.compile(r"([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})$", re.I)


def key_id_for(session_id: str) -> str:
    """The vault session-key id segment for a ZCode session id."""
    text = str(session_id).strip().removesuffix(".jsonl").removesuffix(".ndjson")
    found = _UUID_TAIL.search(text)
    return found.group(1).lower() if found else text


def locate_db(base: str | Path | None = None) -> Path | None:
    """Find db.sqlite under a ZCode home (~/.zcode by default).

    Accepts the ZCode home, the `cli` directory, or the db directory itself, so
    a declared source can point at any of the three granularities.
    """
    base = Path(DEFAULT_BASE if base is None else base).expanduser()
    if base.is_file():
        return base
    candidates = [
        base,
        base / "cli",
        base / "db",
        base / DB_RELATIVE.parent,
        base / "cli" / "db",
    ]
    for candidate in candidates:
        direct = candidate / DB_RELATIVE.name
        if direct.is_file():
            return direct
    return None


def _iso(ms: object) -> str | None:
    try:
        value = int(ms)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    if value < 10_000_000_000:  # seconds, not milliseconds
        value *= 1000
    return datetime.fromtimestamp(value / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _hour(ms: object) -> str | None:
    try:
        value = int(ms)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    if value < 10_000_000_000:
        value *= 1000
    return datetime.fromtimestamp(value / 1000, timezone.utc).strftime("%Y-%m-%dT%H")


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    try:
        return {row[1] for row in connection.execute("PRAGMA table_info(%s)" % table)}
    except sqlite3.Error:
        return set()


def canonical_workspace(directory: object) -> str | None:
    """The session's `directory` column as a forward-slash path, or None.

    ZCode stores Windows paths with backslashes; every other harness comparison
    in Groma (`in_workspace`, `normalise_path`) consumes forward slashes.
    """
    text = str(directory or "").strip()
    return text.replace("\\", "/") or None


def open_read_only(db: Path) -> sqlite3.Connection:
    """Always read-only: this file belongs to a running ZCode, not to Groma."""
    connection = sqlite3.connect("file:%s?mode=ro" % Path(db).as_posix(), uri=True, timeout=3)
    connection.row_factory = sqlite3.Row
    return connection


def _identity(connection: sqlite3.Connection) -> dict[str, dict]:
    """session_id -> {task_type, parent_session_id, agent}.

    `agent` is the agent kind seen in `model_usage` (a COUNT/GROUP BY over a
    structured column -- no message body is parsed for identity).
    """
    found: dict[str, dict] = {}
    columns = _columns(connection, "session")
    wanted = [name for name in ("task_type", "parent_id") if name in columns]
    if "id" in columns and wanted:
        try:
            rows = connection.execute(
                "SELECT id, %s FROM session" % ", ".join(wanted)
            ).fetchall()
            for row in rows:
                record = found.setdefault(str(row[0]), {})
                for name, value in zip(wanted, row[1:]):
                    if value:
                        record["task_type" if name == "task_type" else "parent_session_id"] = str(value)
        except sqlite3.Error:
            pass
    try:
        rows = connection.execute(
            "SELECT session_id, agent, COUNT(*) FROM model_usage GROUP BY session_id, agent"
        ).fetchall()
    except sqlite3.Error:
        return found
    for session_id, agent, _count in rows:
        if agent:
            found.setdefault(str(session_id), {})["agent"] = str(agent)
    return found


def _message_stats(connection: sqlite3.Connection) -> dict[str, dict]:
    """session_id -> {messages, first_ms, last_ms, hours, model_requests}."""
    stats: dict[str, dict] = {}
    try:
        rows = connection.execute(
            "SELECT session_id, COUNT(*), MIN(time_created), MAX(time_created) "
            "FROM message GROUP BY session_id"
        ).fetchall()
    except sqlite3.Error:
        return stats
    for session_id, count, first, last in rows:
        stats[str(session_id)] = {
            "messages": int(count or 0),
            "first_ms": first,
            "last_ms": last,
            "hours": [],
        }
    try:
        buckets = connection.execute(
            "SELECT session_id, time_created / 3600000 AS bucket "
            "FROM message GROUP BY session_id, bucket"
        ).fetchall()
        for session_id, bucket in buckets:
            slot = stats.get(str(session_id))
            if slot is None or len(slot["hours"]) >= MAX_HOURS_PER_SESSION:
                continue
            hour = _hour(int(bucket) * 3600000)
            if hour and hour not in slot["hours"]:
                slot["hours"].append(hour)
    except (sqlite3.Error, TypeError, ValueError):
        pass
    try:
        usage = connection.execute(
            "SELECT session_id, COUNT(*), COALESCE(SUM(input_tokens), 0), "
            "COALESCE(SUM(output_tokens), 0) FROM model_usage GROUP BY session_id"
        ).fetchall()
        for session_id, requests, tokens_in, tokens_out in usage:
            slot = stats.get(str(session_id))
            if slot is not None:
                slot["model_requests"] = int(requests or 0)
                slot["tokens_in"] = int(tokens_in or 0)
                slot["tokens_out"] = int(tokens_out or 0)
    except sqlite3.Error:
        pass
    return stats


def session_inventory(db: Path, with_stats: bool = True) -> list[dict]:
    """Every session ZCode knows about. Read-only; metadata columns only."""
    db = Path(db)
    try:
        stamp = db.stat().st_mtime, db.stat().st_size
    except OSError:
        stamp = (0, 0)
    cache_key = (db.as_posix(), with_stats, stamp)
    cached = _CACHE.get(cache_key)
    if cached and time.time() - cached[0] < CACHE_TTL_SECONDS:
        return cached[1]
    try:
        connection = open_read_only(db)
    except sqlite3.Error:
        return []
    try:
        columns = _columns(connection, "session")
        if "id" not in columns:
            return []
        rows = connection.execute(
            "SELECT id, directory, title, task_type, time_created, time_updated "
            "FROM session ORDER BY time_created"
        ).fetchall()
        identity = _identity(connection)
        stats = _message_stats(connection) if with_stats else {}
    except sqlite3.Error:
        return []
    finally:
        connection.close()

    sessions: list[dict] = []
    for row in rows:
        session_id = str(row["id"])
        info = identity.get(session_id, {})
        stat = stats.get(session_id, {})
        task_type = info.get("task_type") or str(row["task_type"] or "")
        is_subagent = task_type == "subagent_child"
        sessions.append(
            {
                "session_id": session_id,
                "key_id": key_id_for(session_id),
                "workspace": canonical_workspace(row["directory"]),
                "title": str(row["title"] or ""),
                "task_type": task_type,
                "is_subagent": is_subagent,
                "sub_agent_type": info.get("agent") if is_subagent else None,
                "parent_session_id": info.get("parent_session_id"),
                "created_at": _iso(row["time_created"]),
                "updated_at": _iso(row["time_updated"]),
                "first_ts": _iso(stat.get("first_ms")) or _iso(row["time_created"]),
                "last_ts": _iso(stat.get("last_ms")) or _iso(row["time_updated"]),
                "messages": stat.get("messages", 0),
                "hours": sorted(stat.get("hours", [])),
                "model_requests": stat.get("model_requests"),
                "tokens_in": stat.get("tokens_in"),
                "tokens_out": stat.get("tokens_out"),
            }
        )
    _CACHE[cache_key] = (time.time(), sessions)
    return sessions


def resolve_session_id(db: Path, key: str) -> str | None:
    """The full session id for a key that may be the bare uuid tail.

    Vault session keys carry the tail (`zcode:<uuid>`); the database wants the
    id as it is stored (`sess_<uuid>`, subagents `sess_subagent_agent_<uuid>`).
    """
    for session in session_inventory(db, with_stats=False):
        if session["session_id"] == key or session["key_id"] == key:
            return session["session_id"]
    return None


def subagent_types(db: str | Path | None = None) -> dict[str, str]:
    """session-key id segment -> agent kind, for vault-key callers.

    The observation page starts from vault session keys (`zcode:<uuid>`), so the
    map is keyed by the same id segment and looked up with the part after the
    colon. Only sessions whose `task_type` is `subagent_child` are listed; the
    value is the agent kind ZCode itself reports (e.g. `zcode-Explore`), absent
    beats invented.
    """
    resolved = locate_db(DEFAULT_BASE if db is None else Path(db))
    if resolved is None:
        return {}
    found: dict[str, str] = {}
    for session in session_inventory(resolved, with_stats=False):
        if session.get("is_subagent") and session.get("sub_agent_type"):
            found[session["key_id"]] = session["sub_agent_type"]
    return found


MESSAGE_BODY_COLUMNS = ("id", "session_id", "time_created", "time_updated", "data", "sequence")


def message_rows(db: Path, session_id: str) -> list[dict]:
    """One session's message rows, **bodies included**, parts attached.

    This is the only place in Groma that reads `message.data` / `part.data`:
    every other query in this module is COUNT / MIN / MAX / GROUP BY. The vault
    is the sole intended caller. Rows come back ordered by (time_created, id) so
    the position can serve as a stable cursor, matching the file-based writer;
    each row's parts ride along in `parts`, ordered by (time_created, id) as
    well, and `data` stays the raw JSON string the DB stores -- parsing it is
    the vault mapper's job, not this reader's.
    """
    connection = open_read_only(db)
    try:
        wanted = [name for name in MESSAGE_BODY_COLUMNS if name in _columns(connection, "message")]
        if "data" not in wanted:
            return []
        sql = "SELECT %s FROM message WHERE session_id = ? ORDER BY time_created, id" % ", ".join(wanted)
        rows = [dict(zip(wanted, row)) for row in connection.execute(sql, (session_id,)).fetchall()]
        if not rows:
            return []
        columns = _columns(connection, "part")
        part_wanted = [name for name in ("id", "message_id", "time_created", "data") if name in columns]
        if "data" not in part_wanted:
            return rows
        part_sql = "SELECT %s FROM part WHERE session_id = ? ORDER BY time_created, id" % ", ".join(part_wanted)
        by_message: dict[str, list[dict]] = {}
        for row in connection.execute(part_sql, (session_id,)).fetchall():
            part = dict(zip(part_wanted, row))
            by_message.setdefault(str(part.get("message_id")), []).append(part)
        for row in rows:
            row["parts"] = by_message.get(str(row.get("id")), [])
        return rows
    finally:
        connection.close()
