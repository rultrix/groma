"""载荷接续段：最近 N 场、上一场末尾原文（只收人话、带锚点、整条进退）、
任务现场与固定话术。取不到就降级，载荷不崩。
"""

import statebox  # noqa: F401  -- must land before any lab import touches state

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lab import anchors, gitutil, inject, legs, surface, vault
from lab.asset import current_asset_dir
from lab.workspace import init_workspace, load_unit

TS = "2026-12-08T01:%02d:00.000Z"
UID = "aaaaaaaa-1111-2222-3333-444444444444"


def _rec(kind: str, role: str, text: str, minute: int, **extra) -> dict:
    return {"type": kind, "role": role, "text": text, "ts_utc": TS % minute, "seq": minute, **extra}


def _write_vault(root: Path, session_key: str, records: list[dict]) -> None:
    harness, safe_dir = session_key.split(":", 1)
    sub = root / harness / safe_dir
    sub.mkdir(parents=True, exist_ok=True)
    name = "s000001_20261208.ndjson"
    body = ("\n".join(json.dumps(item, ensure_ascii=False) for item in records) + "\n").encode("utf-8")
    (sub / name).write_bytes(body)
    shard = {"name": name, "file_sha256": hashlib.sha256(body).hexdigest(), "bytes": len(body),
             "records": len(records), "from_ts": records[0]["ts_utc"], "to_ts": records[-1]["ts_utc"]}
    index = {"schema": 1, "kind": "GROMA_VAULT_INDEX", "generated_at": "2026-12-08T00:00:00Z",
             "root": str(root), "session_count": 1, "shard_count": 1, "bytes_total": len(body),
             "drifted_shards": [], "orphan_shards": [],
             "sessions": [{"session_key": session_key, "harness": harness, "safe_dir": safe_dir,
                           "paths": ["db.sqlite#message"], "parent_session_key": None,
                           "bytes_total": len(body),
                           "extracted_through": {"seq": len(records), "ts_utc": records[-1]["ts_utc"]},
                           "shards": [shard]}]}
    (root / "index.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")


def _digest_row(harness: str, path: str, last_ts: str) -> dict:
    return {"source": harness, "harness": harness, "path": path, "events": 3,
            "first_ts": last_ts, "last_ts": last_ts}


class TailWindowTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wb-legs-")
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "vault"

    def test_only_message_text_is_kept_and_the_anchor_matches(self) -> None:
        _write_vault(self.root, "zcode:abc", [
            _rec("message", "user", "人说的第一句", 1),
            _rec("tool", "assistant", "TOOL_TEXT_SHOULD_NOT_LEAK", 2),
            _rec("message", "assistant", "AI 说的最后一句", 3,
                 reasoning="REASONING_SHOULD_NOT_LEAK"),
        ])
        tail = anchors.tail_window(self.root, "zcode:abc")
        self.assertEqual(tail["quote"], "人说的第一句\nAI 说的最后一句")
        self.assertNotIn("TOOL_TEXT", tail["quote"])
        self.assertNotIn("REASONING", tail["quote"])
        self.assertEqual(tail["quote_sha256"], hashlib.sha256(tail["quote"].encode("utf-8")).hexdigest())
        self.assertEqual(tail["span_first_ts"], TS % 1)
        self.assertEqual(tail["span_last_ts"], TS % 3)
        self.assertEqual(tail["records"], 2)

    def test_budget_drops_the_oldest_record_whole(self) -> None:
        records = [_rec("message", "assistant", "x" * 100, minute) for minute in range(1, 21)]
        _write_vault(self.root, "zcode:abc", records)
        tail = anchors.tail_window(self.root, "zcode:abc", keep=20, max_chars=350)
        self.assertEqual(tail["records"], 3)
        self.assertTrue(all(len(line) == 100 for line in tail["quote"].split("\n")), "引文被截断")

    def test_missing_session_fails_loud(self) -> None:
        _write_vault(self.root, "zcode:abc", [_rec("message", "user", "一句话", 1)])
        with self.assertRaises(Exception) as caught:
            anchors.tail_window(self.root, "zcode:missing")
        self.assertIn("索引", str(caught.exception))


class LegBuildTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wb-legbuild-")
        self.addCleanup(self._tmp.cleanup)
        self.ws = Path(self._tmp.name) / "ws"
        self.ws.mkdir()
        init_workspace(self.ws, name="接续工作区", owner="tester")
        self.vault_root = Path(self._tmp.name) / "vault"

    def _write_digest(self, rows: list[dict]) -> None:
        folder = self.ws / ".groma" / "digests"
        folder.mkdir(parents=True, exist_ok=True)
        digest = {"schema": 1, "file_count": len(rows), "files": rows,
                  "unattributed_outside": 0, "unattributed_no_cwd": 0}
        (folder / "digest-20261208T000000Z.json").write_text(
            json.dumps(digest, ensure_ascii=False), encoding="utf-8", newline="\n")

    def test_degrades_when_the_session_is_not_in_the_index(self) -> None:
        self._write_digest([_digest_row("zcode", "db/sess_abc", TS % 1)])
        self.vault_root.mkdir(parents=True, exist_ok=True)
        (self.vault_root / "index.json").write_text(
            json.dumps({"schema": 1, "root": str(self.vault_root), "sessions": []}), encoding="utf-8")
        built = legs.build(self.ws, vault_root=self.vault_root)
        self.assertEqual(len(built["sessions"]), 1)
        self.assertIsNone(built["tail"])
        self.assertIn("索引", built["degrade"])

    def test_commits_and_task_pointers_are_listed(self) -> None:
        (self.ws / "docs" / "reviews" / "r").mkdir(parents=True)
        (self.ws / "docs" / "TASK-x.md").write_text("# t\n", encoding="utf-8")
        (self.ws / "docs" / "reviews" / "r" / "CHECK.md").write_text("# c\n", encoding="utf-8")
        with mock.patch("lab.legs._git_log", return_value=["abc1234 收口"]):
            built = legs.build(self.ws, vault_root=self.vault_root)
        self.assertEqual(built["commits"], ["abc1234 收口"])
        self.assertIn("docs/TASK-x.md", built["files"])
        self.assertIn("docs/reviews/r/CHECK.md", built["files"])

    def test_clean_workspace_renders_no_section(self) -> None:
        with mock.patch("lab.legs._git_log", return_value=[]):
            self.assertIsNone(legs.build(self.ws, vault_root=self.vault_root))

    def test_subagent_rows_are_filtered_out_of_the_window(self) -> None:
        self._write_digest([
            {"source": "qoder-cn", "harness": "qoder-cn", "agent_kind": "primary",
             "path": "projects/x/%s.jsonl" % UID, "events": 5, "last_ts": TS % 1},
            {"source": "qoder-cn", "harness": "qoder-cn", "agent_kind": "sub",
             "path": "projects/x/subagents/agent-%s.jsonl" % UID, "events": 2, "last_ts": TS % 2},
        ])
        got = legs.recent_sessions(self.ws)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["session_id"], UID)

    def test_a_window_of_only_subagents_still_renders(self) -> None:
        self._write_digest([
            {"source": "qoder-cn", "harness": "qoder-cn", "agent_kind": "sub",
             "path": "projects/x/subagents/agent-%s.jsonl" % UID, "events": 2, "last_ts": TS % 2},
        ])
        self.assertEqual(len(legs.recent_sessions(self.ws)), 1)

    def test_subagent_path_is_filtered_even_when_mislabelled_primary(self) -> None:
        self._write_digest([
            {"source": "qoder-cn", "harness": "qoder-cn", "agent_kind": "primary",
             "path": "projects/x/%s.jsonl" % UID, "events": 5, "last_ts": TS % 1},
            {"source": "qoder-cn", "harness": "qoder-cn", "agent_kind": "primary",
             "path": "projects/x/subagents/agent-%s.jsonl" % UID, "events": 2, "last_ts": TS % 2},
        ])
        self.assertEqual(len(legs.recent_sessions(self.ws)), 1)

    def test_commit_titles_are_read_as_utf8(self) -> None:
        import os
        import subprocess

        repo = Path(self._tmp.name) / "repo"
        repo.mkdir()
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e",
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e"}
        subprocess.run(["git", "init", "-q"], cwd=repo, check=True, **gitutil.no_window())
        (repo / "a.txt").write_text("x", encoding="utf-8")
        subprocess.run(["git", "add", "a.txt"], cwd=repo, check=True, **gitutil.no_window())
        subprocess.run(["git", "commit", "-q", "-m", "视觉轮收口"], cwd=repo, check=True, env=env,
                       **gitutil.no_window())
        title = legs._git_log(repo)[0].split(" ", 1)[1]
        self.assertEqual(title, "视觉轮收口")


class PayloadRenderingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.leg = {
            "window": 5, "keep": 20,
            "sessions": [{"harness": "zcode", "session_id": "abc", "events": 3,
                          "last_ts": TS % 1}],
            "tail": {"session_key": "zcode:abc", "from_ts": TS % 1, "to_ts": TS % 1,
                     "span_first_ts": TS % 1, "span_last_ts": TS % 1,
                     "quote": "上一场最后一句话", "quote_sha256": "a" * 64},
            "degrade": None,
            "commits": ["abc1234 收口"],
            "files": ["docs/TASK-x.md"],
        }
        self.unit = {"name": "ws"}
        self.rows = [{"path": "/x/ws", "name": "ws", "is_home": True,
                      "sessions": 1, "events": 1, "sources": ["s"]}]
        self.asset = {"totals": {"sessions": 1, "events": 1}, "title": "t",
                      "generated_at": "2026-12-09", "digest": "d"}

    def _text(self, **kwargs) -> str:
        return surface.project_text(self.unit, self.rows, self.asset, "/x/ws", leg=self.leg, **kwargs)

    def test_the_section_and_the_caveat_appear_once(self) -> None:
        text = self._text()
        self.assertIn("## 接续：本工作区最近 5 场", text)
        self.assertEqual(text.count(surface.LEG_CAVEAT), 1)
        self.assertIn("### 上一场末尾原文", text)
        self.assertIn("上一场最后一句话", text)
        self.assertIn("sha256 `" + "a" * 12 + "`", text)
        self.assertIn("### 任务现场", text)
        self.assertIn("docs/TASK-x.md", text)

    def test_the_caveat_does_not_vary_by_harness(self) -> None:
        for harness in ("qoder-cn", "codex", "claude-code"):
            text = surface.project_text_for(self.unit, self.rows, self.asset, "/x/ws",
                                            harness=harness, leg=self.leg)
            self.assertEqual(text.count(surface.LEG_CAVEAT), 1, harness)

    def test_rendering_is_deterministic(self) -> None:
        self.assertEqual(self._text(), self._text())

    def test_the_whole_payload_stays_below_the_hook_limit(self) -> None:
        self.assertLess(len(self._text()), 60000)

    def test_degrade_line_replaces_the_quote(self) -> None:
        self.leg["tail"] = None
        self.leg["degrade"] = "会话不在 vault 索引里（先采集并 reindex）"
        text = self._text()
        self.assertIn("（暂不可取：会话不在 vault 索引里", text)


class InjectIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wb-leginject-")
        self.addCleanup(self._tmp.cleanup)
        self.ws = Path(self._tmp.name) / "ws"
        self.ws.mkdir()
        init_workspace(self.ws, name="接续工作区", owner="tester")
        self.vault_root = Path(self._tmp.name) / "vault"
        _write_vault(self.vault_root, "qoder-cn:" + UID, [
            _rec("message", "user", "上一场最后一句", 1),
            _rec("tool", "assistant", "", 2),
        ])

    def test_inject_unit_writes_the_leg_section_into_the_payload(self) -> None:
        folder = self.ws / ".groma" / "digests"
        folder.mkdir(parents=True, exist_ok=True)
        digest = {"schema": 1, "file_count": 1, "files": [
            _digest_row("qoder-cn", "projects/D--ws/%s.jsonl" % UID, TS % 1)],
            "unattributed_outside": 0, "unattributed_no_cwd": 0}
        (folder / "digest-20261208T000000Z.json").write_text(
            json.dumps(digest, ensure_ascii=False), encoding="utf-8", newline="\n")
        unit = load_unit(self.ws)
        unit_id = unit["unit_id"]
        slot = current_asset_dir(self.ws)
        slot.mkdir(parents=True, exist_ok=True)
        asset = {"schema": 1, "kind": "GROMA_LOCAL_CONTEXT_ASSET", "asset_id": "asset-test",
                 "title": "t", "status": "draft", "generated_at": "2026-12-09T00:00:00Z",
                 "workspace_ref": "wf", "unit_id": unit_id, "workspace_name": "ws",
                 "digest": "d", "digest_sha256": "0" * 64, "digests": [], "workspace_count": 1,
                 "agents": [], "sessions": [], "totals": {"sessions": 0, "events": 0},
                 "content_stored": False, "profile": "index-only", "notes": ""}
        (slot / "asset.json").write_text(json.dumps(asset, ensure_ascii=False), encoding="utf-8")
        surface.write_manifest(self.ws, {"schema": 1, "surfaces": [],
                                         "source": {"asset_id": "asset-test", "unit_id": unit_id}})
        with mock.patch.dict("os.environ", {"GROMA_VAULT_DIR": str(self.vault_root)}):
            inject.inject_unit(self.ws, "asset-test", allow_project_files=True)
        payload = surface.payload_path(self.ws).read_text(encoding="utf-8")
        self.assertIn("## 接续：本工作区最近 5 场", payload)
        self.assertIn("上一场最后一句", payload)
        self.assertIn(surface.LEG_CAVEAT, payload)


if __name__ == "__main__":
    unittest.main()
