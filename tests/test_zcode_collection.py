"""ZCode harness wiring: discovery, digest and vault collection.

The fixture database reproduces the columns ZCode 0.17.1 writes (session /
message / part / model_usage); everything here runs against it the way the
real collectors do — database read-only, vault into a sandbox root.
"""

from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import statebox  # noqa: F401  -- must land before any lab import touches state

from lab.collect import collect_to_vault
from lab.discovery import CANDIDATES
from lab.digest import build_digest
from lab.sources import add_source
from lab.workspace import init_workspace

MAIN_ID = "sess_11111111-1111-4111-8111-111111111111"
OUT_ID = "sess_22222222-2222-4222-8222-222222222222"
SUB_ID = "sess_subagent_agent_b89183fb-58de-4804-a163-7510921d4f8d"
MAIN_TAIL = "11111111-1111-4111-8111-111111111111"
SUB_TAIL = "b89183fb-58de-4804-a163-7510921d4f8d"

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


def build_db(path: Path, unit_root: Path) -> None:
    """One home, four sessions: two inside the unit, one elsewhere, one subagent."""
    inside = str(unit_root).replace("/", "\\")
    connection = sqlite3.connect(path)
    try:
        connection.execute(SESSION_SCHEMA)
        connection.execute(MESSAGE_SCHEMA)
        connection.execute(PART_SCHEMA)
        connection.execute(MODEL_USAGE_SCHEMA)
        connection.executemany(
            "INSERT INTO session VALUES (?,?,?,?,?,?,?)",
            [
                (MAIN_ID, None, "interactive", inside, "主会话", 1794829652584, 1794832212591),
                (OUT_ID, None, "interactive", "D:\\elsewhere\\proj", "别处", 1794829000000, 1794829000001),
                (SUB_ID, MAIN_ID, "subagent_child", inside, "子探针", 1794900736862, 1794900740000),
                ("sess_nocwd", None, "interactive", "", "没说在哪", 1794829000002, 1794829000003),
            ],
        )
        connection.executemany(
            "INSERT INTO message VALUES (?,?,?,?,?,?)",
            [
                ("m1", MAIN_ID, 1794829652934, 1794829652934,
                 json.dumps({"role": "user"}), 1),
                ("m2", MAIN_ID, 1794829667000, 1794829667000,
                 json.dumps({"role": "assistant"}), 2),
                ("s1", SUB_ID, 1794900736915, 1794900736915,
                 json.dumps({"role": "user", "agent": "zcode-Explore"}), 1),
            ],
        )
        connection.execute(
            "INSERT INTO part VALUES ('p1','m1',?,1794829652934,1794829652934,?,1)",
            (MAIN_ID, json.dumps({"type": "text", "text": "问"})),
        )
        connection.execute(
            "INSERT INTO part VALUES ('p2','s1',?,1794900736945,1794900736945,?,1)",
            (SUB_ID, json.dumps({"type": "text", "text": "1+1 等于 2。"})),
        )
        connection.executemany(
            "INSERT INTO model_usage VALUES (?,?,?,?,?)",
            [
                ("u1", MAIN_ID, "zcode-agent", 100, 10),
                ("u2", SUB_ID, "zcode-Explore", 5764, 16),
            ],
        )
        connection.commit()
    finally:
        connection.close()


class Fixture(unittest.TestCase):
    def setUp(self) -> None:
        self._dir = tempfile.TemporaryDirectory()
        base = Path(self._dir.name).resolve()
        self.home = base / "zhome" / "cli"
        self.db = self.home / "db" / "db.sqlite"
        self.db.parent.mkdir(parents=True)
        (self.home / "rollout").mkdir(parents=True)
        for name in ("model-io-a.jsonl", "model-io-b.jsonl"):
            (self.home / "rollout" / name).write_text("{}\n", encoding="utf-8")
        build_db(self.db, base / "unit")
        self.unit = base / "unit"
        init_workspace(self.unit, "zunit", "tester")
        self.vault = base / "vault"
        self.vault.mkdir()
        self.addCleanup(self._dir.cleanup)

    def declare(self) -> None:
        add_source(self.unit, "zc", str(self.home), harness="zcode", include=["rollout"])

    def digest(self):
        self.declare()
        return build_digest(self.unit)


class DiscoveryWiring(Fixture):
    def test_zcode_is_the_fifth_candidate_pointing_at_the_cli_home(self) -> None:
        names = [item["harness"] for item in CANDIDATES]
        self.assertIn("zcode", names)
        entry = next(item for item in CANDIDATES if item["harness"] == "zcode")
        self.assertEqual(entry["name"], "zcode")
        self.assertEqual(entry["root"], "~/.zcode/cli")
        self.assertEqual(entry["include"], "rollout")

    def test_breakdown_counts_workspaces_and_agents_from_the_database(self) -> None:
        # 延迟导入：无接线的树上没有这个函数，测试要能先红在候选/分派的断言上。
        from lab.discovery import _zcode_breakdown

        result = _zcode_breakdown(self.unit, self.home, [self.unit.as_posix()])
        self.assertIsNotNone(result)
        self.assertEqual(result["breakdown"], "database")
        self.assertEqual(result["total"], 4)
        self.assertEqual(result["inside"], 2)
        self.assertEqual(result["outside"], 1)
        self.assertEqual(result["no_cwd"], 1)
        by_name = {item["name"]: item for item in result["agents"]}
        self.assertEqual(by_name["zcode Default Agent"]["sessions"], 1)
        self.assertEqual(by_name["zcode-Explore"]["sessions"], 1)
        self.assertEqual(by_name["zcode-Explore"]["kind"], "unregistered")

    def test_a_home_without_a_database_falls_back_to_none(self) -> None:
        from lab.discovery import _zcode_breakdown

        self.assertIsNone(_zcode_breakdown(self.unit, self.home.parent / "empty", [self.unit.as_posix()]))

    def test_discover_reports_the_zcode_candidate_with_a_database_breakdown(self) -> None:
        from lab import discovery

        self.declare()
        candidates = [dict(item) for item in CANDIDATES]
        for item in candidates:
            if item["harness"] == "zcode":
                item["root"] = str(self.home)
        with patch.object(discovery, "CANDIDATES", candidates):
            found = {item["name"]: item for item in discovery.discover(self.unit)}
        entry = found["zcode"]
        self.assertIs(entry["declared"], True)
        self.assertEqual(entry["breakdown"], "database")
        self.assertEqual(entry["total"], 4)
        self.assertEqual(entry["inside"], 2)


class DigestWiring(Fixture):
    def test_database_sessions_become_rows_with_the_db_only_shape(self) -> None:
        digest = self.digest()
        rows = {row["path"]: row for row in digest["files"]}
        self.assertEqual(set(rows), {"db/" + MAIN_ID, "db/" + SUB_ID})
        main = rows["db/" + MAIN_ID]
        self.assertEqual(main["session_key"], "zcode:" + MAIN_TAIL)
        self.assertIs(main["transcript"], False)
        self.assertEqual(main["fingerprint_kind"], "db-rows-only")
        self.assertIsNone(main["source_sha256"])
        self.assertEqual(main["cwd"], self.unit.as_posix())
        self.assertEqual(main["events"], 2)

    def test_the_subagent_row_carries_its_own_identity(self) -> None:
        digest = self.digest()
        sub = next(row for row in digest["files"] if row["path"] == "db/" + SUB_ID)
        self.assertTrue(sub["is_subagent"])
        self.assertEqual(sub["parent_session_key"], "zcode:" + MAIN_TAIL)
        self.assertEqual(sub["sub_type"], "zcode-Explore")
        self.assertEqual(sub["agent_kind"], "sub")
        self.assertEqual(sub["agent_name"], "zcode-Explore")
        # A derived sub-agent already has its own kind=sub identity, so the row is
        # not "unregistered"; that word belongs to discovery's leftover bucket.
        self.assertIs(sub["agent_unregistered"], False)

    def test_outside_and_cwdless_sessions_land_in_the_honest_buckets(self) -> None:
        digest = self.digest()
        self.assertEqual(digest["unattributed_outside"], 1)
        self.assertEqual(digest["unattributed_no_cwd"], 1)
        self.assertEqual(digest["outside_cwds"], [{"cwd": "D:/elsewhere/proj", "sessions": 1}])

    def test_a_declared_zcode_source_without_a_database_yields_no_rows(self) -> None:
        empty = self.home.parent / "empty"
        (empty / "rollout").mkdir(parents=True)
        add_source(self.unit, "zc", str(empty), harness="zcode", include=["rollout"])
        digest = build_digest(self.unit)
        self.assertEqual(digest["file_count"], 0)


class CollectWiring(Fixture):
    def test_zcode_rows_are_extracted_from_the_database_into_the_vault(self) -> None:
        digest = self.digest()
        with patch("lab.collect.vault_mod.vault_root", return_value=self.vault):
            first = collect_to_vault(self.unit, digest)
        self.assertEqual(first["sessions_attempted"], 2)
        self.assertEqual(first["sessions_written"], 2)
        harness_dirs = sorted(item.name for item in self.vault.iterdir() if item.is_dir())
        self.assertEqual(harness_dirs, ["zcode"])
        keys = {item.name for item in (self.vault / "zcode").iterdir()}
        self.assertIn(MAIN_TAIL, keys)
        self.assertIn(SUB_TAIL, keys)

    def test_a_replay_of_the_same_sessions_writes_nothing(self) -> None:
        digest = self.digest()
        with patch("lab.collect.vault_mod.vault_root", return_value=self.vault):
            collect_to_vault(self.unit, digest)
            replay = collect_to_vault(self.unit, digest)
        self.assertEqual(replay["sessions_written"], 0)
        for item in replay["results"]:
            self.assertEqual(item.get("written"), 0)
            self.assertGreater(item.get("duplicates", 0), 0)

    def test_rows_of_another_harness_still_take_the_qoder_path(self) -> None:
        self.declare()
        digest = {"files": [{
            "source": "zc", "path": "db/other", "session_key": "qoder-cn:other",
            "harness": "qoder-cn", "agent_id": "agt", "transcript": False,
        }]}
        with patch("lab.collect.vault_mod.vault_root", return_value=self.vault), \
                patch("lab.qoder_db.locate_db", return_value=Path("/fake/local.db")) as mock_locate, \
                patch("lab.qoder_db.message_rows", return_value=[{"id": 1}]) as mock_rows, \
                patch("lab.collect.vault_mod.extract_db_session",
                      return_value={"written": 1}) as mock_extract:
            result = collect_to_vault(self.unit, digest)
        self.assertEqual(result["sessions_written"], 1)
        mock_locate.assert_called_once()
        mock_rows.assert_called_once_with(Path("/fake/local.db"), "other")
        mock_extract.assert_called_once()


if __name__ == "__main__":
    unittest.main()
