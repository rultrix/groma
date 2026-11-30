"""ZCode DB reader tests against a fixture shaped like the real 0.17.1 db.sqlite.

The fixture reproduces only the columns this module reads (session / message /
part / model_usage), measured on the real database on 2026-11-17:
- `session.task_type = 'subagent_child'` + `parent_id` mark a sub-agent session;
- `model_usage.agent` names the agent kind (`zcode-agent` / `zcode-Explore`);
- `message.data` / `part.data` are raw JSON strings; parts carry `message_id`.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from lab.zcode_db import (
    canonical_workspace,
    locate_db,
    message_rows,
    open_read_only,
    resolve_session_id,
    session_inventory,
    subagent_types,
)

MAIN_ID = "sess_main_b7552a4c-2d0d-463c-8de2-96e719ef175a"
SUB_ID = "sess_subagent_agent_b89183fb-58de-4804-a163-7510921d4f8d"

SESSION_SCHEMA = """
CREATE TABLE session (
    id text primary key,
    parent_id text,
    task_type text not null default 'interactive',
    directory text not null,
    title text not null,
    time_created integer not null,
    time_updated integer not null
)
"""
MESSAGE_SCHEMA = """
CREATE TABLE message (
    id text primary key,
    session_id text not null,
    time_created integer not null,
    time_updated integer not null,
    data text not null,
    sequence integer
)
"""
PART_SCHEMA = """
CREATE TABLE part (
    id text primary key,
    message_id text not null,
    session_id text not null,
    time_created integer not null,
    time_updated integer not null,
    data text not null,
    sequence integer
)
"""
MODEL_USAGE_SCHEMA = """
CREATE TABLE model_usage (
    id text primary key,
    session_id text not null,
    agent text,
    input_tokens integer not null default 0,
    output_tokens integer not null default 0
)
"""


def build_db(path: Path) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute(SESSION_SCHEMA)
        connection.execute(MESSAGE_SCHEMA)
        connection.execute(PART_SCHEMA)
        connection.execute(MODEL_USAGE_SCHEMA)
        connection.executemany(
            "INSERT INTO session VALUES (?,?,?,?,?,?,?)",
            [
                (MAIN_ID, None, "interactive", "D:\\workspaces\\local-lab", "主会话",
                 1794829652584, 1794832212591),
                ("sess_other", None, "interactive", "D:/workspaces/elsewhere", "别处", 1794829000000, 1794829000001),
                (SUB_ID, MAIN_ID, "subagent_child", "D:\\workspaces\\local-lab", "子探针",
                 1794900736862, 1794900740000),
            ],
        )
        connection.executemany(
            "INSERT INTO message VALUES (?,?,?,?,?,?)",
            [
                ("msg_u1", MAIN_ID, 1794829652934, 1794829652934,
                 json.dumps({"role": "user", "text": "问"}, ensure_ascii=False), 1),
                ("msg_a1", MAIN_ID, 1794829667000, 1794829667000,
                 json.dumps({"role": "assistant"}, ensure_ascii=False), 2),
                ("msg_s1", SUB_ID, 1794900736915, 1794900736915,
                 json.dumps({"role": "user", "agent": "zcode-Explore"}, ensure_ascii=False), 1),
            ],
        )
        connection.executemany(
            "INSERT INTO part VALUES (?,?,?,?,?,?,?)",
            [
                ("p1", "msg_a1", MAIN_ID, 1794829667000, 1794829667000,
                 json.dumps({"type": "text", "text": "答"}, ensure_ascii=False), 1),
                ("p2", "msg_a1", MAIN_ID, 1794829667001, 1794829667001,
                 json.dumps({"type": "reasoning", "text": "想"}, ensure_ascii=False), 2),
                ("p3", "msg_s1", SUB_ID, 1794900736945, 1794900736945,
                 json.dumps({"type": "text", "text": "1+1 等于 2。"}, ensure_ascii=False), 1),
            ],
        )
        connection.executemany(
            "INSERT INTO model_usage VALUES (?,?,?,?,?)",
            [
                ("u1", MAIN_ID, "zcode-agent", 26077, 526),
                ("u2", MAIN_ID, "zcode-agent", 1000, 50),
                ("u3", SUB_ID, "zcode-Explore", 5764, 16),
            ],
        )
        connection.commit()
    finally:
        connection.close()


class Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        self.base = Path(self._dir.name).resolve()
        self.db = self.base / "cli" / "db" / "db.sqlite"
        self.db.parent.mkdir(parents=True)
        build_db(self.db)
        self.addCleanup(self._dir.cleanup)


class Locate(Fixture):
    def test_the_home_the_cli_dir_and_the_db_dir_all_resolve(self) -> None:
        self.assertEqual(locate_db(self.base), self.db)
        self.assertEqual(locate_db(self.base / "cli"), self.db)
        self.assertEqual(locate_db(self.db.parent), self.db)
        self.assertEqual(locate_db(self.db), self.db)

    def test_a_missing_home_resolves_to_none(self) -> None:
        self.assertIsNone(locate_db(self.base / "nope"))


class Inventory(Fixture):
    def test_every_session_is_listed_with_a_forward_slash_workspace(self) -> None:
        sessions = {item["session_id"]: item for item in session_inventory(self.db)}
        self.assertEqual(set(sessions), {MAIN_ID, "sess_other", SUB_ID})
        self.assertEqual(sessions[MAIN_ID]["workspace"], "D:/workspaces/local-lab")
        self.assertEqual(sessions[MAIN_ID]["messages"], 2)

    def test_windows_backslashes_are_normalized_for_workspace_comparison(self) -> None:
        self.assertEqual(canonical_workspace("D:\\workspaces\\local-lab"),
                         "D:/workspaces/local-lab")
        self.assertIsNone(canonical_workspace(None))
        self.assertIsNone(canonical_workspace(""))

    def test_the_subagent_session_is_marked_from_structured_columns(self) -> None:
        sessions = {item["session_id"]: item for item in session_inventory(self.db)}
        sub = sessions[SUB_ID]
        self.assertTrue(sub["is_subagent"])
        self.assertEqual(sub["parent_session_id"], MAIN_ID)
        self.assertEqual(sub["sub_agent_type"], "zcode-Explore")
        main = sessions[MAIN_ID]
        self.assertFalse(main["is_subagent"])
        self.assertIsNone(main["sub_agent_type"])
        self.assertIsNone(main["parent_session_id"])

    def test_usage_aggregates_are_per_session(self) -> None:
        sessions = {item["session_id"]: item for item in session_inventory(self.db)}
        self.assertEqual(sessions[MAIN_ID]["model_requests"], 2)
        self.assertEqual(sessions[MAIN_ID]["tokens_in"], 26077 + 1000)
        self.assertEqual(sessions[SUB_ID]["model_requests"], 1)

    def test_hours_are_bucketed_in_utc(self) -> None:
        sessions = {item["session_id"]: item for item in session_inventory(self.db)}
        self.assertEqual(sessions[MAIN_ID]["hours"], ["2026-11-16T11"])

    def test_without_stats_the_identity_columns_still_carry(self) -> None:
        sessions = {item["session_id"]: item for item in session_inventory(self.db, with_stats=False)}
        self.assertEqual(sessions[SUB_ID]["sub_agent_type"], "zcode-Explore")
        self.assertEqual(sessions[SUB_ID]["messages"], 0)


class SubagentTypes(Fixture):
    def test_keys_are_the_vault_session_key_id_segment_not_the_raw_id(self) -> None:
        # vault keys are `zcode:<uuid tail>`; the observation page looks the
        # sub-agent up with the part after the colon, so the tail is the key.
        self.assertEqual(subagent_types(self.db),
                         {"b89183fb-58de-4804-a163-7510921d4f8d": "zcode-Explore"})

    def test_a_home_without_a_db_is_an_empty_map_not_an_error(self) -> None:
        self.assertEqual(subagent_types(self.base / "nope"), {})


class Resolve(Fixture):
    def test_the_uuid_tail_resolves_to_the_full_session_id(self) -> None:
        self.assertEqual(resolve_session_id(self.db, "b89183fb-58de-4804-a163-7510921d4f8d"), SUB_ID)
        self.assertEqual(resolve_session_id(self.db, SUB_ID), SUB_ID)
        self.assertIsNone(resolve_session_id(self.db, "ffffffff-0000-0000-0000-000000000000"))

    def test_inventory_rows_carry_the_key_id(self) -> None:
        sessions = {item["session_id"]: item for item in session_inventory(self.db)}
        self.assertEqual(sessions[SUB_ID]["key_id"], "b89183fb-58de-4804-a163-7510921d4f8d")


class MessageRows(Fixture):
    def test_rows_come_back_ordered_with_parts_attached_by_message_id(self) -> None:
        rows = message_rows(self.db, MAIN_ID)
        self.assertEqual([row["id"] for row in rows], ["msg_u1", "msg_a1"])
        self.assertEqual(rows[0]["parts"], [])
        self.assertEqual([part["id"] for part in rows[1]["parts"]], ["p1", "p2"])
        # Bodies stay raw: parsing is the vault mapper's job.
        self.assertEqual(json.loads(rows[1]["parts"][0]["data"])["text"], "答")

    def test_an_unknown_session_returns_no_rows(self) -> None:
        self.assertEqual(message_rows(self.db, "sess_nope"), [])


class ReadOnly(Fixture):
    def test_the_connection_refuses_writes(self) -> None:
        connection = open_read_only(self.db)
        try:
            with self.assertRaises(sqlite3.OperationalError):
                connection.execute("DELETE FROM session")
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
