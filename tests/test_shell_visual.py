"""壳级行为判据（侧栏收起 / 快捷键 / 状态记忆 / 壳脚本路由）。

壳的视觉字面（rail 深色 216、main 1440、58px 顶栏）钉在 tests/test_web.py 的壳几何测试里；
本文件钉的是**行为面**：唯一外链壳脚本、控件接线、状态记忆——这些是纯 CSS 做不了、
必须由 shell.js 承担的部分。

跑法：`./.venv/Scripts/python.exe -m unittest discover -s tests -p test_shell_visual.py -v`
"""

from __future__ import annotations

import statebox  # noqa: F401  -- must be first real import
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lab.workspace import init_workspace

try:
    from web.app import create_app

    HAVE_FLASK = True
except ImportError:  # pragma: no cover
    HAVE_FLASK = False


@unittest.skipUnless(HAVE_FLASK, "Flask is not installed in this interpreter")
class ShellVisualTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / "unit"
        self.root.mkdir()
        init_workspace(self.root, name="shell-unit", owner="tester")
        env = mock.patch.dict(os.environ, {
            "GROMA_STARTUP_DIR": str(Path(self._tmp.name) / "startup"),
            "GROMA_STATE_DIR": str(Path(self._tmp.name) / "state"),
        })
        env.start()
        self.addCleanup(env.stop)
        self.client = create_app(self.root).test_client()

    def test_shell_js_route_serves_the_only_script(self) -> None:
        """`GET /shell.js` 必须真的发出壳脚本：200 + JS mimetype + 内容可用。

        路由在但文件丢了要 404（不伪造空响应——伪造成 200 的空脚本，浏览器端
        就没人收侧栏状态，壳会静默退化成"永远展开"，这类病最难查）。
        """
        response = self.client.get("/shell.js")
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.mimetype.startswith("text/javascript"),
                        "壳脚本的 mimetype 不是 JS：%s" % response.mimetype)
        body = response.get_data(as_text=True)
        self.assertIn("groma_sidebar_collapsed", body, "localStorage 记忆键不在")
        self.assertIn("localStorage.getItem", body, "没有读记忆——刷新就丢收起态")
        self.assertIn("localStorage.setItem", body, "没有写记忆——收起一次就忘")
        self.assertIn('e.key==="\\\\"', body.replace(" ", ""), "Ctrl+\\ / Cmd+\\ 快捷键没接")
        self.assertIn("ctrlKey", body)
        self.assertIn("metaKey", body, "macOS 的 Cmd+\\ 没接")
        self.assertIn('classList.toggle("collapsed"', body, "收起态没落到 .collapsed 类")

    def test_base_wires_the_shell_controls(self) -> None:
        """壳控件三件套要在页面上：侧栏折叠钮 + 顶栏开关 + 紧凑品牌槽，且都带可读名。"""
        body = self.client.get("/").get_data(as_text=True)
        self.assertEqual(body.count("<script"), 1, "壳脚本必须恰好外链一次")
        self.assertIn('<script src="/shell.js" defer></script>', body)
        aside = re.search(r"<aside[^>]*>", body)
        self.assertIsNotNone(aside)
        self.assertIn('id="sidebar"', aside.group(0), "侧栏容器没带 id，脚本找不到它")
        collapse = re.search(r'<button[^>]*id="collapseBtn"[^>]*>', body)
        self.assertIsNotNone(collapse, "侧栏右上没有折叠钮")
        self.assertIn('aria-label="收起侧边栏"', collapse.group(0))
        toggle = re.search(r'<button[^>]*id="topbarToggle"[^>]*>', body)
        self.assertIsNotNone(toggle, "顶栏最左没有 PanelLeft 开关")
        self.assertIn('aria-label="切换侧边栏"', toggle.group(0))
        self.assertIn('id="topbarBrand"', body, "顶栏缺紧凑品牌槽（收起后品牌没地方补）")

    def test_topbar_is_58px_and_brand_slot_hides_when_expanded(self) -> None:
        """顶栏固定 58px；品牌槽默认藏（品牌住在侧栏里），收起时才补出来。"""
        body = self.client.get("/").get_data(as_text=True)
        css = "\n".join(re.findall(r"<style>(.*?)</style>", body, re.S))
        header = re.search(r"\bheader\s*\{([^}]*)\}", css)
        self.assertIsNotNone(header, "壳 CSS 里找不到 header 规则")
        self.assertIn("height:58px", header.group(1).replace(" ", ""), "顶栏不是 58px")
        self.assertIn(".topbar-brand-slot{display:none", css.replace(" ", ""),
                      "品牌槽默认该藏起来（展开时品牌在侧栏）")
        self.assertIn(".topbar-brand-slot.visible{display:inline-flex", css.replace(" ", ""),
                      "收起时品牌槽补不出来")

    def test_shell_carries_copy_feedback_and_toast(self) -> None:
        """命令/ID/SHA 深色等宽块 + 一键复制反馈 + Toast：组件层三件都要在。

        复制走事件委托（`.cmd-copy` 的 `data-copy`）——模板里仍然零内联事件；
        剪贴板 API 不可用时要安静降级成 Toast 提示，不许抛错。
        """
        shell_js = (Path(__file__).resolve().parents[1] / "web" / "static" / "shell.js").read_text(encoding="utf-8")
        self.assertIn("navigator.clipboard", shell_js, "复制没走剪贴板 API")
        # 钉代码形状而非裸词：.cmd-copy 在注释里也会出现，裸 assertIn 会证空（2026-12-09 证伪手实测）。
        self.assertIn('closest(".cmd-copy")', shell_js, "复制按钮的事件委托没接")
        self.assertIn('getAttribute("data-copy")', shell_js, "复制源没从 data-copy 取")
        self.assertIn("showToast", shell_js, "复制成功没有 Toast 反馈")
        body = self.client.get("/").get_data(as_text=True)
        self.assertIn('id="toast"', body, "壳缺 Toast 承载元素")
        self.assertIn('role="status"', body, "Toast 不是状态区（读屏收不到）")
        css = "\n".join(re.findall(r"<style>(.*?)</style>", body, re.S))
        self.assertIn(".cmd-box{", css.replace(" ", ""), "深色等宽命令块样式不在")
        self.assertIn("background:var(--sidebar)", css, "命令块不是深色 #1e1b2e 底")
        self.assertIn(".cmd-copy{", css.replace(" ", ""), "复制按钮样式不在")
        self.assertIn(".toast{", css.replace(" ", ""), "Toast 样式不在")
        self.assertIn(".toast.show{", css.replace(" ", ""), "Toast 没有显隐态")


if __name__ == "__main__":
    unittest.main()
