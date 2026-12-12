"""交互与信息架构这一刀的判据：创建离页、详情独立、异常态四缺口、文案尾项。

与既有测试的关系：这里的每条都打在**新形状**上；旧形状的测试由另一处重定向。
"""

import statebox  # noqa: F401  -- must land before any lab import touches state

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lab import topics, unitmatch
from lab.asset import build_asset
from lab.collect import catchup
from lab.inject import inject_theme
from lab.sources import add_source
from lab.state import register_workspace, state_root
from lab.workspace import init_workspace, load_unit
from web.app import create_app

TEMPLATES = Path(__file__).resolve().parents[1] / "web" / "templates"


def visible_text(body: str) -> str:
    """可见面：剔 style/script，折叠面只留 summary，剥标签（与审计工具同一把尺）。"""
    text = re.sub(r"<(style|script)\b[^>]*>[\s\S]*?</\1>", " ", body, flags=re.IGNORECASE)

    def keep_summary(match: "re.Match[str]") -> str:
        found = re.search(r"<summary\b[^>]*>([\s\S]*?)</summary>", match.group(0), flags=re.IGNORECASE)
        return (" " + found.group(1) + " ") if found else " "

    innermost = re.compile(r"<details\b[^>]*>(?:(?!<details\b)[\s\S])*?</details>", flags=re.IGNORECASE)
    while True:
        stripped = innermost.sub(keep_summary, text)
        if stripped == text:
            break
        text = stripped
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip()


def main_controls(body: str) -> int:
    start = body.find("<main>")
    end = body.find("</main>", start)
    chunk = body[start:end] if start >= 0 and end > start else body
    return len(re.findall(r"<(?:button|a|input|select|textarea|summary)\b", chunk, flags=re.IGNORECASE))


class InteractionFixture(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "unit"
        self.root.mkdir()
        init_workspace(self.root, name="ui-int", owner="tester")
        env = mock.patch.dict(os.environ, {
            "GROMA_STARTUP_DIR": str(Path(self._tmp.name) / "startup"),
            "GROMA_STATE_DIR": str(Path(self._tmp.name) / "state"),
        })
        env.start()
        self.addCleanup(env.stop)
        unitmatch.create_unit("ui-int", self.root)
        self.unit_id = load_unit(self.root)["unit_id"]
        self.src = Path(self._tmp.name) / "src"
        (self.src / "projects").mkdir(parents=True)
        (self.src / "projects" / "s.jsonl").write_text(
            '{"timestamp": "2026-12-01T00:00:00Z", "cwd": "%s", "type": "user"}\n' % self.root.as_posix(),
            encoding="utf-8", newline="\n")
        add_source(self.root, "src", str(self.src), include=["projects"])
        catchup(self.root, force=True)
        topics.create_topic("ui-int")
        asset = build_asset(self.root, "交互试跑", [("src", "projects/s.jsonl")])
        inject_theme(self.unit_id, asset["asset_id"])
        self.client = create_app(self.root).test_client()


class StructureTests(InteractionFixture):
    def test_discover_offers_the_create_form_on_its_own_page(self) -> None:
        body = self.client.get("/discover").get_data(as_text=True)
        path_inputs = [tag for tag in re.findall(r'<input[^>]*name="path"[^>]*>', body)
                       if 'type="hidden"' not in tag]
        self.assertEqual(path_inputs, [], "创建表单还常驻在发现页")
        self.assertEqual(body.count('href="/workspaces/new"'), 1)
        page = self.client.get("/workspaces/new")
        self.assertEqual(page.status_code, 200)
        form = page.get_data(as_text=True)
        self.assertIn('action="/workspaces/add"', form)
        self.assertIn('name="path"', form)
        self.assertIn('name="from" value="workspaces_new"', form)

    def test_units_list_offers_create_on_its_own_page(self) -> None:
        body = self.client.get("/units").get_data(as_text=True)
        self.assertNotIn('action="/unit/create"', body, "新建表单还常驻在主题列表")
        self.assertEqual(body.count('href="/units/new"'), 1)
        page = self.client.get("/units/new")
        self.assertEqual(page.status_code, 200)
        self.assertIn('action="/unit/create"', page.get_data(as_text=True))

    def test_units_list_stays_under_a_dozen_controls(self) -> None:
        body = self.client.get("/units").get_data(as_text=True)
        self.assertLessEqual(main_controls(body), 12, "主题列表页控件超预算")

    def test_theme_detail_page_carries_every_action(self) -> None:
        page = self.client.get("/units/" + self.unit_id)
        self.assertEqual(page.status_code, 200)
        body = page.get_data(as_text=True)
        for action in ("立即重建", "重新投放", "改名", "组织路径", "说明", "可并入",
                       "从本机移除", "删除这个协作主题", "退成纯工作区"):
            self.assertIn(action, body, "详情页缺动作：%s" % action)

    def test_list_row_keeps_the_redispatch_link(self) -> None:
        body = self.client.get("/units").get_data(as_text=True)
        self.assertIn("重新投放", body, "列表行丢了「重新投放」，任务流 ④ 的点击预算会破")
        self.assertIn("看详情", body)

    def test_add_page_keeps_the_scope_note_out_of_the_visible_face(self) -> None:
        body = self.client.get("/workspaces/new").get_data(as_text=True)
        plane = visible_text(body)
        for gone in ("登记一个本机目录", "它先只是工作区", "挂不挂协作主题由你之后决定"):
            self.assertNotIn(gone, plane)
        self.assertIn("挂不挂协作主题", body)  # 折进 ⓘ，仍在响应体

    def test_nav_labels_match_page_headings_and_cross_links(self) -> None:
        self.assertIn("<h1>资产</h1>", self.client.get("/assets").get_data(as_text=True))
        self.assertRegex(self.client.get("/observe").get_data(as_text=True), r"<h1[^>]*>观测</h1>")
        activity = self.client.get("/activity").get_data(as_text=True)
        self.assertIn("<h1>活动</h1>", activity)
        self.assertIn("最近 30 天", activity)
        self.assertIn('href="/evidence"', self.client.get("/gaps").get_data(as_text=True))
        self.assertIn('href="/gaps"', self.client.get("/evidence").get_data(as_text=True))


class AbnormalStateTests(InteractionFixture):
    def test_failed_add_backfills_the_path_and_shows_the_error_below_the_heading(self) -> None:
        response = self.client.post("/workspaces/add", data={
            "path": "Z:/no/such/dir", "from": "workspaces_new"}, follow_redirects=True)
        body = response.get_data(as_text=True)
        self.assertIn('value="Z:/no/such/dir"', body, "校验失败后输入没回填")
        self.assertLess(body.index("</h1>"), body.index("没找到这个目录"), "错误条又在 h1 之上")

    def test_crafted_error_and_notice_strings_are_not_rendered(self) -> None:
        body = self.client.get("/?error=伪造的提示&notice=伪造的提示").get_data(as_text=True)
        self.assertNotIn("伪造的提示", body)

    def test_preview_get_writes_no_handoff(self) -> None:
        folder = self.root / ".groma" / "digests"
        folder.mkdir(parents=True, exist_ok=True)
        rows = [{"source": "codex", "harness": "codex", "path": "sessions/a.jsonl",
                 "events": 1, "first_ts": "2026-12-01T00:00:00Z", "last_ts": "2026-12-01T00:00:00Z"},
                {"source": "qoder", "harness": "qoder", "path": "sessions/b.jsonl",
                 "events": 1, "first_ts": "2026-12-01T01:00:00Z", "last_ts": "2026-12-01T01:00:00Z"}]
        (folder / "digest-20261213T000000Z.json").write_text(
            json.dumps({"schema": 1, "files": rows, "file_count": len(rows)}, ensure_ascii=False),
            encoding="utf-8", newline="\n")
        ledger = state_root() / topics.HANDOFFS
        before = len(ledger.read_text(encoding="utf-8").splitlines()) if ledger.is_file() else 0
        page = self.client.get("/units/handoff/preview", query_string={"path": self.root.as_posix()})
        self.assertEqual(page.status_code, 200)
        after = len(ledger.read_text(encoding="utf-8").splitlines()) if ledger.is_file() else 0
        self.assertEqual(before, after, "预览 GET 又记账了")

    def test_500_renders_the_shell_with_a_next_step(self) -> None:
        with mock.patch("web.app.last_run", side_effect=RuntimeError("boom")):
            response = self.client.get("/")
        self.assertEqual(response.status_code, 500)
        body = response.get_data(as_text=True)
        self.assertIn("Groma · 本机", body)
        self.assertIn("出错了", body)
        self.assertIn("下一步", body)
        self.assertNotIn("Traceback", body)

    def test_three_inputs_carry_length_limits(self) -> None:
        add_page = self.client.get("/workspaces/new").get_data(as_text=True)
        self.assertRegex(add_page, r'name="path"[^>]*maxlength="260"')
        new_page = self.client.get("/units/new").get_data(as_text=True)
        self.assertRegex(new_page, r'name="name"[^>]*maxlength="80"')
        self.assertRegex(new_page, r'name="org_path"[^>]*maxlength="260"')

    def test_server_clamps_a_too_long_theme_name(self) -> None:
        long_name = "x" * 100
        self.client.post("/unit/create", data={
            "name": long_name, "home": self.root.as_posix()}, follow_redirects=True)
        names = [item.get("name") or "" for item in unitmatch.themes()]
        self.assertIn("x" * 80, names, "超长主题名没有被截到上限")

    def test_repeated_dispatch_is_idempotent(self) -> None:
        first = self.client.post("/unit/inject/apply", data={
            "unit": self.unit_id, "path": self.root.as_posix(), "confirm": "1"}, follow_redirects=True)
        self.assertEqual(first.status_code, 200)
        second = self.client.post("/unit/inject/apply", data={
            "unit": self.unit_id, "path": self.root.as_posix(), "confirm": "1"}, follow_redirects=True)
        self.assertIn("已是最新", second.get_data(as_text=True))

    def test_shell_script_disables_repeated_submits(self) -> None:
        body = self.client.get("/shell.js").get_data(as_text=True)
        self.assertIn('addEventListener("submit"', body)
        self.assertIn("disabled = true", body)


class CopyTailTests(InteractionFixture):
    def test_w1_scope_sentence_moved_into_the_switch_tip(self) -> None:
        body = self.client.get("/discover").get_data(as_text=True)
        self.assertNotIn("本页只看一个工作区的采集面", visible_text(body))
        self.assertIn("整台机器", body)

    def test_w2_reason_column_stops_teaching_the_cause(self) -> None:
        bare = Path(self._tmp.name) / "bare"
        bare.mkdir()
        register_workspace(bare, "bare")
        body = self.client.get("/discover").get_data(as_text=True)
        plane = visible_text(body)
        self.assertIn("未纳入采集", plane)
        self.assertNotIn("没有纳入采集的目录，所以永远是 0", plane)
        source = (TEMPLATES / "discover.html").read_text(encoding="utf-8")
        self.assertNotIn("纳入采集的目录里没有", source)
        self.assertIn("（本机装着）未纳入采集", source)

    def test_w3_joining_sentence_leaves_the_new_theme_page(self) -> None:
        body = self.client.get("/units/new").get_data(as_text=True)
        self.assertNotIn("建好后可在详情里把别的工作区并进来", visible_text(body))
        self.assertIn("本机还没登记的目录", body)

    def test_w4_dispatch_note_folds_into_the_tip(self) -> None:
        body = self.client.get("/units/" + self.unit_id).get_data(as_text=True)
        self.assertNotIn("重建后自动投全体成员", visible_text(body))
        self.assertIn("重建后自动投全体成员", body)

    def test_w5_overview_says_whole_machine_not_scope(self) -> None:
        body = self.client.get("/").get_data(as_text=True)
        plane = visible_text(body)
        self.assertIn("全机：", plane)
        self.assertNotIn("整机口径", plane)

    def test_w6_w7_settings_header_and_scope_tip_are_gone(self) -> None:
        body = self.client.get("/settings").get_data(as_text=True)
        self.assertNotIn("这里的设置属于", body)
        self.assertNotIn("归类设置下一次归类生效", body)
        self.assertNotIn("这一份设置属于整机", body)

    def test_w8_activity_tip_says_whole_machine(self) -> None:
        body = self.client.get("/activity").get_data(as_text=True)
        self.assertIn("整台机器：每个协作主题一段", body)
        self.assertNotIn("整机口径", visible_text(body))


if __name__ == "__main__":
    unittest.main()
