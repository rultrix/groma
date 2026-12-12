"""采集口径统一：digest 行上的两个名字，各答各的问题。

`source` 是采集根的账面名（qoder-projects / zcode-rollout），只管账面与「来源」注记；
`harness` 是工具的 canonical 名（qoder-cn / zcode），一切"这是哪个 harness"的判断只认它。
采集子树是数据形态不是身份，所以同一个工具哪怕有两个采集根，身份面上也只许有一个名字。

这些卷全部从真实入口走（lab 函数、Flask 路由、真实的 digest 构建），不直接调用
取值件：取值件在、而某个消费点没接上的时候，这里的卷同样要红。
"""

from __future__ import annotations

import statebox  # noqa: F401  -- must land before any lab import touches state

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lab import handoff, topics, unitmatch
from lab.sources import add_source
from lab.workspace import init_workspace

T_OLD = "2026-11-22T01:00:00Z"
T_NEW = "2026-11-22T02:00:00Z"


class CanonicalNamingTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="wb-canonical-")
        self.addCleanup(self._tmp.cleanup)
        self.base = Path(self._tmp.name)
        self.ws = self.base / "unit"
        self.ws.mkdir()
        init_workspace(self.ws, name="口径工作区", owner="tester")
        env = mock.patch.dict(os.environ, {
            "GROMA_STARTUP_DIR": str(self.base / "startup"),
            "GROMA_STATE_DIR": str(self.base / "state"),
        })
        env.start()
        self.addCleanup(env.stop)
        self.unit_id = unitmatch.create_unit("口径主题", self.ws)["unit_id"]
        topics.create_topic("口径主题")

    # -- 夹具 ------------------------------------------------------------------

    def _row(self, source: str, harness: str, path: str, ts: str, workspace: Path | None = None) -> dict:
        """一行 digest 夹具：账面名与 canonical 名分给两个不同的值，才测得出消费点认的是哪个。"""
        return {"source": source, "harness": harness, "path": path, "events": 3,
                "cwd": str(workspace or self.ws), "keys": ["source", "path", "events"],
                "transcript": True, "transcript_lines": 12, "parse_errors": 0,
                "first_ts": ts, "created_at": ts, "last_ts": ts}

    def _write_digest(self, rows: list[dict], workspace: Path | None = None) -> None:
        folder = (workspace or self.ws) / ".groma" / "digests"
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "digest-20261122T000000Z.json").write_text(
            json.dumps({"schema": 1, "files": rows, "file_count": len(rows),
                        "unattributed_outside": 0, "unattributed_no_cwd": 0}),
            encoding="utf-8", newline="\n")

    def _client(self):
        from web.app import create_app

        return create_app(self.ws).test_client()

    def _section(self, body: str, start: str, end: str) -> str:
        """页面上从 `start` 到 `end` 之间的一段——断言只落在身份面上，不碰别处的账面注记。"""
        self.assertIn(start, body, "页面上找不到锚 %r——夹具或页面形状变了" % start)
        self.assertIn(end, body, "页面上找不到锚 %r——夹具或页面形状变了" % end)
        return body.split(start, 1)[1].split(end, 1)[0]

    # -- 一个工具两个采集根 ------------------------------------------------------

    def test_two_roots_of_one_tool_are_one_name_and_not_a_handoff(self) -> None:
        """同一工具的两个采集根：chips/角色表只有一个 canonical 名；相邻会话不算换棒。"""
        root_a = self.base / "home-a"
        root_b = self.base / "home-b"
        root_a.mkdir()
        root_b.mkdir()
        add_source(self.ws, "qoder-projects", str(root_a), "qoder-cn", ["projects"])
        add_source(self.ws, "qoder-cache-projects", str(root_b), "qoder-cn", ["cache/projects"])
        self._write_digest([self._row("qoder-projects", "qoder-cn", "projects/a.jsonl", T_OLD),
                            self._row("qoder-cache-projects", "qoder-cn", "cache/projects/b.jsonl", T_NEW)])

        # 换棒看的是工具：两个根前后相邻，检出与回放都不该入账。
        self.assertIsNone(handoff.detect_handoff(self.ws), "同一工具的两个根相邻被当成了换棒")
        self.assertEqual(handoff.replay_handoffs(self.ws)["created"], 0)
        self.assertEqual(topics.handoff_history(self.ws.as_posix()), [])

        body = self._client().get("/units/" + self.unit_id).get_data(as_text=True)
        self.assertNotIn("检测到换 harness", body)
        self.assertIn("最近 2 场都是同一 harness <code>qoder-cn</code>", body,
                      "连续场数按账面名数断了，或者显的不是 canonical 名")

        chips = self._section(body, "见过的 harness：", "</div>")
        self.assertEqual(chips.count('<span class="badge off">'), 1, chips)
        self.assertIn('<span class="badge off">qoder-cn</span>', chips)
        self.assertNotIn("qoder-projects", chips)
        self.assertNotIn("qoder-cache-projects", chips)

        table = self._section(body, 'id="pipeline-roles"', '</table>')  # 版式轮刀二：主张卡迁资产页（6a），section 终点随之改到接力卡末，原锚「这份资产的主张」见 git 历史
        self.assertEqual(table.count("<strong>qoder-cn</strong>"), 1, "角色表给一个工具列了两行")
        self.assertEqual(table.count('<select name="role_'), 1, table)
        self.assertIn('name="role_qoder-cn"', table, "表单字段跟着 canonical 名走")
        self.assertNotIn("qoder-projects", table)
        self.assertNotIn("qoder-cache-projects", table)

        # 账面名不消失：它仍是采集根的「来源」注记。
        origins = self._section(body, "采集目录：", "</div>")  # 刀八 术语审（申报→纳入采集），原句见 git 历史
        self.assertIn('<span class="badge off">qoder-projects</span>', origins)
        self.assertIn('<span class="badge off">qoder-cache-projects</span>', origins)

    # -- 真换棒 ------------------------------------------------------------------

    def test_a_real_tool_change_is_detected_and_recorded_under_canonical_names(self) -> None:
        """工具真换了（qoder-cn → zcode）：检出照旧，新记录与简报里的名字都是 canonical。"""
        self._write_digest([self._row("qoder-projects", "qoder-cn", "projects/a.jsonl", T_OLD),
                            self._row("zcode-rollout", "zcode", "rollout/b.jsonl", T_NEW)])

        detected = handoff.detect_handoff(self.ws)
        self.assertIsNotNone(detected, "真换棒没检出")
        self.assertEqual((detected["from_harness"], detected["to_harness"]), ("qoder-cn", "zcode"))
        self.assertEqual(detected["at"], T_NEW)

        # 界面时刻卡（GET 零写入，先看页面再入账）——随主题 block 在详情页
        body = self._client().get("/units/" + self.unit_id).get_data(as_text=True)
        self.assertIn("上一会话 <code>qoder-cn</code>", body)
        self.assertIn("新出现 <code>zcode</code> 会话", body)
        self.assertNotIn("<code>zcode-rollout</code>", body)

        # 简报的「进行到哪」按工具列会话
        brief = handoff.build_brief(self.ws, self.unit_id)
        self.assertEqual([item["harness"] for item in brief["progress"]], ["qoder-cn", "zcode"])
        text = handoff.render_brief(brief)
        self.assertIn("- qoder-cn · ", text)
        self.assertIn("- zcode · ", text)
        self.assertNotIn("zcode-rollout", text)
        self.assertNotIn("qoder-projects", text)

        # 新入账的记录：from/to 一律 canonical
        topics.record_handoff(detected)
        latest = topics.latest_handoff(self.ws.as_posix())
        self.assertEqual((latest["from_harness"], latest["to_harness"]), ("qoder-cn", "zcode"))

    def test_replay_keeps_the_ledger_rows_that_already_exist(self) -> None:
        """账本里早先按账面名记下的那几笔是历史，回放不改写、也不在同一时刻再记一笔。"""
        self._write_digest([self._row("qoder-projects", "qoder-cn", "projects/a.jsonl", T_OLD),
                            self._row("zcode-rollout", "zcode", "rollout/b.jsonl", T_NEW)])
        topics.record_handoff({"workspace": self.ws.as_posix(), "from_harness": "qoder-projects",
                               "to_harness": "zcode-rollout", "at": T_NEW,
                               "status": "observed", "decided_by": "replay"})
        ledger = topics._handoffs_path()
        before = ledger.read_bytes()

        self.assertEqual(handoff.replay_handoffs(self.ws)["created"], 0, "同一时刻又记了一笔")
        self.assertIsNone(handoff.detect_handoff(self.ws), "已入账的时刻又被检出")
        self.assertEqual(ledger.read_bytes(), before, "历史记录被改写了")

    # -- 棒位 --------------------------------------------------------------------

    def test_the_baton_matches_the_role_table_by_canonical_name(self) -> None:
        """角色表按 canonical 名配（zcode=施工），最近一场会话的采集根叫 zcode-rollout 也对得上。"""
        self._write_digest([self._row("codex-sessions", "codex", "sessions/a.jsonl", T_OLD),
                            self._row("zcode-rollout", "zcode", "rollout/b.jsonl", T_NEW)])
        response = self._client().post("/units/pipeline",
                                       data={"unit": self.unit_id, "role_zcode": "施工"})
        self.assertEqual(response.status_code, 303)
        self.assertNotIn("error=", response.headers["Location"])
        self.assertEqual(topics.pipeline_roles(self.unit_id)["roles"], {"zcode": "施工"})

        body = self._client().get("/units/" + self.unit_id).get_data(as_text=True)
        self.assertIn("推导现读：最近会话 zcode（施工 完成）⇒ 下一站 验收", body,  # 刀四：推导现读收进 ⓘ，纯文本进 data-tip，原句见 git 历史
                      "棒位没按 canonical 名查到表——按账面名 zcode-rollout 查表是查不到的")
        self.assertIn("下一棒：<b>验收</b>（站）· 负责人未定", body)  # 刀四 术语审，原句见 git 历史
        table = self._section(body, 'id="pipeline-roles"', '</table>')  # 版式轮刀二：主张卡迁资产页（6a），section 终点随之改到接力卡末，原锚「这份资产的主张」见 git 历史
        self.assertIn("<strong>zcode</strong>", table)
        self.assertIn('<span class="badge violet">施工</span>', table)
        self.assertIn('name="role_zcode"', table)
        self.assertNotIn("zcode-rollout", table)
        self.assertNotIn("codex-sessions", table)

    # -- 键空间 ------------------------------------------------------------------

    def test_the_ledger_name_and_the_session_key_keep_their_own_spaces(self) -> None:
        """数据层的分工不动：`source` 仍是账面名、账本键仍是 (source, path)、
        `session_key` 前缀仍是 harness。把账面名改成 harness、或让键前缀跟着根名走，
        都会把既有账本与 vault 寻址弄断——这条卷守的就是这个不变量。"""
        from lab.collect import catchup

        src = self.base / "src"
        (src / "projects").mkdir(parents=True)
        (src / "projects" / "s.jsonl").write_text(
            '{"timestamp": "2026-10-28T00:00:00Z", "cwd": "%s", "type": "user"}\n' % self.ws.as_posix(),
            encoding="utf-8", newline="\n")
        add_source(self.ws, "qoder-projects", str(src), "qoder-cn", ["projects"])
        catchup(self.ws, force=True)

        rows = [item for record in unitmatch.digest_records_for([self.ws.as_posix()])
                for item in record.get("files") or []]
        self.assertEqual(len(rows), 1, rows)
        row = rows[0]
        self.assertEqual(row["source"], "qoder-projects", "账面名被改写了")
        self.assertEqual(row["harness"], "qoder-cn")
        self.assertTrue(row["session_key"].startswith("qoder-cn:"), row["session_key"])
        self.assertFalse(row["session_key"].startswith("qoder-projects:"), row["session_key"])

        key = (row["source"], row["path"])
        topics.select(self.unit_id, [{"source": key[0], "path": key[1]}],
                      decided_by="human", known_keys={key})
        self.assertEqual([(item["source"], item["path"])
                          for item in topics.active_evidence(self.unit_id)], [key],
                         "证据账本不再按 (source, path) 寻址")

    # -- 登记入口 ----------------------------------------------------------------

    def test_declaring_a_root_defaults_its_ledger_name_to_the_harness(self) -> None:
        """发现页的「申报这个根」：登记名默认=该根的 harness，不再拼采集子树。"""
        other = self.base / "other"
        other.mkdir()
        init_workspace(other, name="other", owner="tester")
        home = self.base / "bhome"
        (home / "cache" / "projects").mkdir(parents=True)
        # 只申报 projects，让 cache/projects 成为"存在但没申报"的那一行——它渲染出申报表单。
        add_source(other, "bsrc", str(home), "qoder-cn", ["projects"])

        body = self._client().get("/discover", query_string={"ws": other.as_posix()}).get_data(as_text=True)
        forms = re.findall(r'<form[^>]*action="/discover/add"[^>]*>.*?</form>', body, re.S)
        self.assertTrue(forms, "夹具没布出申报表单——不许把这条当通过")
        names = []
        for form in forms:
            name = re.search(r'name="name" value="([^"]*)"', form)
            harness = re.search(r'name="harness" value="([^"]*)"', form)
            self.assertIsNotNone(name, form)
            self.assertIsNotNone(harness, form)
            self.assertEqual(name.group(1), harness.group(1), "登记名没有取 harness：%s" % name.group(1))
            names.append((name.group(1), re.search(r'name="include" value="([^"]*)"', form).group(1)))
        self.assertIn(("qoder-cn", "cache/projects"), names, names)
        self.assertFalse([n for n, _ in names if n.endswith("-projects")], names)

    # -- 按受众预览 --------------------------------------------------------------

    def test_the_payload_preview_offers_one_box_per_tool(self) -> None:
        """资产页「按受众预览载荷」的受众是工具：一个工具两个根只出一只盒。"""
        from lab.asset import build_asset
        from lab.inject import inject_theme

        self._write_digest([self._row("qoder-projects", "qoder-cn", "projects/a.jsonl", T_OLD),
                            self._row("qoder-cache-projects", "qoder-cn", "cache/projects/b.jsonl", T_NEW)])
        asset = build_asset(self.ws, "口径资产", [("qoder-projects", "projects/a.jsonl"),
                                                 ("qoder-cache-projects", "cache/projects/b.jsonl")])
        inject_theme(self.unit_id, asset["asset_id"])

        body = self._client().get("/assets").get_data(as_text=True)
        self.assertIn("按受众预览注入内容 ▸", body, "按受众预览没渲染——账面名在装载面表里查不到")  # 刀二 术语审（载荷→注入内容），原句见 git 历史
        self.assertEqual(body.count("① 给 qoder-cn"), 1, body.count("① 给 qoder-cn"))
        self.assertNotIn("① 给 qoder-projects", body)
        self.assertNotIn("① 给 qoder-cache-projects", body)


if __name__ == "__main__":
    unittest.main()
