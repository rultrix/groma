"""版式规范测试（WEB-DESIGN §2–§4 的可机测部分）。

守四件事：
1. token 即锁——间距/字号/圆角只能用 `:root` 变量，模板里不许再写随手值；
2. 宏即锁——card_head / stat_chip 只在 `_ui.html` 定义一次，模板里不许有第三份手搓同形状；
3. 按钮三型——每页可见面最多一枚实心主按钮；
4. 徽标配额——同一行最多三枚徽标（WEB-DESIGN §3.2）。

这些判据读的是模板源码与渲染响应的**结构**，不读观感；观感归刀六的真浏览器截图。
"""

from __future__ import annotations

import os
import re
import statebox  # noqa: F401  -- must land before any lab import touches state
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lab.workspace import init_workspace

HAVE_FLASK = True
try:
    from web.app import create_app
except Exception:  # pragma: no cover - flask missing
    HAVE_FLASK = False

TEMPLATES = Path(__file__).resolve().parent.parent / "web" / "templates"

# 间距/字号/圆角里允许出现的 token 名。
TOKENS = {
    "--sp-1", "--sp-2", "--sp-3", "--sp-4", "--sp-5", "--sp-6",
    "--fs-1", "--fs-2", "--fs-3", "--fs-4", "--fs-5",
    "--radius-1", "--radius-2", "--radius-3",
}


def _visible_css(text: str) -> str:
    """模板里的 <style> 段（Jinja 注释与 HTML 注释都不算可见面）。"""
    out = []
    for block in re.findall(r"<style>(.*?)</style>", text, re.S):
        block = re.sub(r"\{#.*?#\}", "", block, flags=re.S)
        block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
        out.append(block)
    return "\n".join(out)


class TokenTests(unittest.TestCase):
    def test_root_declares_the_whole_scale(self) -> None:
        root = (TEMPLATES / "base.html").read_text(encoding="utf-8")
        for token in TOKENS:
            self.assertIn("%s:" % token, root, "base.html 的 :root 缺 token %s" % token)

    def test_radius_and_spacing_go_through_tokens(self) -> None:
        """.card / .scope-bar / 按钮的圆角与内距必须是变量——改一处 :root 才全站生效。"""
        css = _visible_css((TEMPLATES / "base.html").read_text(encoding="utf-8"))
        for selector in (r"\.card\s*\{", r"\.scope-bar\s*\{", r"button\s*\{"):
            m = re.search(selector + r"([^}]*)\}", css)
            self.assertIsNotNone(m, "base.html 找不到规则 %s" % selector)
            body = m.group(1)
            self.assertRegex(body, r"border-radius:\s*var\(--radius-\d\)",
                             "%s 的圆角没走 token：%s" % (selector, body))
            if "padding:" in body:
                self.assertRegex(body, r"padding:\s*var\(--sp-\d\)",
                                 "%s 的内距没走 token：%s" % (selector, body))

    def test_root_declares_the_teamgroma_palette(self) -> None:
        """色板即锁（TeamGroma V12 同源）：全站颜色只从 :root 这一处取值，改观感不改模板。

        暖象牙白画布 + 清华紫主色 + 语义四色（青/绿/琥珀/红）+ 深色侧栏 + 金点，
        全部按 `ui-kit/styles/tokens.css` 的 `--tg-*` 值落进本仓自己的 token 名；
        旧冷灰蓝板与旧紫罗兰/绿系信息条字面随这刀整体退役，回归守卫保证不再回流进壳。
        """
        root = (TEMPLATES / "base.html").read_text(encoding="utf-8")
        for token in ("--bg:#faf9f7", "--accent:#660874", "--accent-dark:#4f065a",
                      "--accent-soft:#f3e8f6", "--accent-tint:#faf6fc", "--accent-line:#dec7e4",
                      "--sidebar:#1e1b2e", "--gold:#c5963a",
                      "--teal:#0d9488", "--green:#059669", "--amber:#b56a09", "--red:#b23b3b",
                      "--ink:#1a1a2e", "--muted:#6b7280", "--line:#e8e5e0", "--line-strong:#d9d3df",
                      "--radius-3:14px"):
            self.assertIn(token, root, "base.html 的 :root 缺 %s" % token)
        for legacy in ("#f8fafc", "#0f172a", "#64748b", "#e2e8f0", "#0f766e",
                       "#16a34a", "#b45309", "#b91c1c", "#f1f5f9",
                       "#f0fdfa", "#a7f3d0", "#065f46",
                       "#8b5cf6", "#f5f3ff", "#6d28d9", "#ddd6fe"):
            self.assertNotIn(legacy, root, "退役旧字面 %s 不该再出现在壳里" % legacy)

    def test_no_template_keeps_a_retired_palette_literal(self) -> None:
        """退役色字面全模板清零（不只壳）：页面里的旧冷灰蓝/绿系信息条/紫罗兰一并退役。

        逐模板扫同一份退役清单——颜色只从 :root 取值的口径对 19 个模板一体生效。
        深色面上的 `rgba(255,255,255,…)` 玻璃态与 `color:#fff` 白字是规范参照自身的写法，不在退役清单。
        """
        for path in sorted(TEMPLATES.glob("*.html")):
            text = path.read_text(encoding="utf-8")
            for legacy in ("#f8fafc", "#0f172a", "#64748b", "#e2e8f0", "#0f766e",
                           "#16a34a", "#b45309", "#b91c1c", "#f1f5f9",
                           "#f0fdfa", "#a7f3d0", "#065f46",
                           "#8b5cf6", "#f5f3ff", "#6d28d9", "#ddd6fe"):
                self.assertNotIn(legacy, text,
                                 "%s 还留着退役字面 %s——请改走 :root 的 token" % (path.name, legacy))

    def test_data_tables_carry_summary_footers(self) -> None:
        """主数据表带表脚统计条（浅暖灰 tfoot）：发现页采集根表、协作主题成员表、资产表。

        表脚是「这表一共有多少行、多少处于关键态」的一行汇总——
        只钉主数据表；确认页后果清单、会话键值对这类小表不加脚。
        """
        from tests.test_web import WorkspaceBoardTests

        case = WorkspaceBoardTests("test_reforge_button_below_hero_with_hero_sentence")
        case.setUp()
        try:
            case._seed()
            client = case._client()
            discover = client.get("/discover").get_data(as_text=True)
            units = client.get("/units/" + case.unit_id).get_data(as_text=True)
            assets = client.get("/assets").get_data(as_text=True)
        finally:
            case.tearDown()
        self.assertIn("<tfoot>", discover, "发现页采集根表缺表脚")
        self.assertIn("个采集根", discover)
        self.assertIn("<tfoot>", units, "协作主题成员工作区表缺表脚")
        self.assertIn("<tfoot>", assets, "资产表缺表脚")


# 单页判据：某页上「token 已覆盖的属性」不许再写字面值。
# 键=模板名，值=(渲染路径或 None, 该页自己的组件类名元组)——组件规则由本页定义、不在 token 覆盖范围内。
PAGE_LITERAL_GUARD = {
    "units": ("/units", (".pipe", ".payload")),
    "assets": ("/assets", ()),
    "settings": ("/settings", ()),
    "observe": ("/observe", ()),
    "activity": ("/activity", ()),
    "gaps": ("/gaps", ()),
}


class ElementLiteralTests(unittest.TestCase):
    """逐页元素级归阶（WEB-DESIGN §2）：页内 `style=` 里 token 覆盖的属性只许写变量。

    刀一的收窄说明见 docs/reviews/2026-11-30-layout/CHECK.md §3 刀一：组件级归阶在刀一，
    元素级随逐页刀归；本类按 PAGE_LITERAL_GUARD 逐页登记，收口时残留数一并记进 CHECK。
    """

    FONT_PROPS = ("font-size", "margin-top", "margin-bottom", "margin-left", "margin-right",
                  "padding-top", "padding-bottom", "gap")
    SHORTHAND_PROPS = ("margin", "padding")

    def _offences(self, text: str, own_classes: tuple) -> list[str]:
        css = _visible_css(text)
        own = set()
        for cls in own_classes:
            for m in re.finditer(r"\\%s(?![A-Za-z_])[^{]*\{([^}]*)\}" % re.escape(cls), css):
                own.update(m.group(1).split(";"))
        own_blob = ";".join(own) + ";" + ";".join(x.strip() for x in own)
        bad = []
        for m in re.finditer(r'style="([^"]*)"', text):
            decl = m.group(1)
            for part in decl.split(";"):
                if ":" not in part:
                    continue
                prop, _, val = part.partition(":")
                prop, val = prop.strip(), val.strip()
                if prop in self.FONT_PROPS and not val.startswith(("var(", "calc(")) and prop + ":" + val not in own_blob:
                    bad.append(prop + ":" + val)
                if prop in self.SHORTHAND_PROPS and re.search(r"\d+px", val) and not val.startswith(("var(", "calc(")):
                    bad.append(prop + ":" + val)
                if prop == "color" and val.startswith("#"):
                    # 语义色一律走变量（--red/--amber/--green/--teal/--muted），
                    # 页内不写十六进制——改色要只改 :root 一处。
                    bad.append(prop + ":" + val)
        return bad

    def test_registered_pages_have_no_literal_values_for_tokenised_props(self) -> None:
        for name, (_path, own_classes) in PAGE_LITERAL_GUARD.items():
            text = (TEMPLATES / ("%s.html" % name)).read_text(encoding="utf-8")
            offences = self._offences(text, own_classes)
            self.assertEqual(offences, [], "%s.html 仍有 token 覆盖属性的字面值：%s" % (name, offences))


class StyleSyntaxTests(unittest.TestCase):
    """内联 style 的每一段都必须是 `属性:值`。

    为什么单列一条：2026-11-30 刀四用正则批量改 style 时，把 `font-size:13px` 改成了裸的
    `var(--fs-2)`（丢了属性名），落盘两处。浏览器静默丢弃这种段，页面上看不出，服务的断言也看不见——
    只有「每一段都得有冒号」这一类判据才拦得住。
    """

    def test_every_inline_style_is_a_well_formed_declaration_list(self) -> None:
        bad = []
        for path in TEMPLATES.glob("*.html"):
            text = path.read_text(encoding="utf-8")
            for m in re.finditer(r'style="([^"]*)"', text):
                for part in m.group(1).split(";"):
                    part = part.strip()
                    if not part:
                        continue
                    if ":" not in part or not part.split(":", 1)[0].strip():
                        bad.append("%s: %s" % (path.name, part))
        self.assertEqual(bad, [], "这些 style 段不是 属性:值：%s" % bad)


class MacroTests(unittest.TestCase):
    def test_card_head_and_stat_chip_exist_once(self) -> None:
        owners = {name: [] for name in ("brandmark", "card_head", "stat_chip", "cmd_block")}
        for path in TEMPLATES.glob("*.html"):
            text = path.read_text(encoding="utf-8")
            for name in owners:
                if re.search(r"\{%\s*macro\s+" + re.escape(name) + r"(?![A-Za-z_])", text):
                    owners[name].append(path.name)
        for name, files in owners.items():
            self.assertEqual(files, ["_ui.html"],
                             "%s 必须且只能在 _ui.html 定义一次，现读：%s" % (name, files))


@unittest.skipUnless(HAVE_FLASK, "Flask is not installed in this interpreter")
class ButtonRuleTests(unittest.TestCase):
    """实心主按钮每页 ≤1（WEB-DESIGN §3.4）。ghost / danger / action 不算。"""

    def _solid_buttons(self, html: str) -> list[str]:
        # 实心 = 默认主色底的 <button>（没标 ghost/danger），或 class 带 primary-btn / reforge 的 <a>。
        # 旧口径只数 class 带 primary-btn/reforge 的标签，而裸 <button> 默认就是实心、从不被数——
        # 发现页 6 枚实心、资产页 2 枚当时全绿空过（2026-12-01 回归取证 §1）。
        # 关在 <fieldset disabled> 里的按钮点了没有动作，不算「可得主动作」（首启引导第 2 步就是这样串起来的）。
        # a.action 与 ghost 同形，不在这个集合里，不算实心。
        # 壳 chrome 的透明图标钮（icon-btn/topbar-toggle）不是动作钮，也不算。
        html = re.sub(r"<fieldset[^>]*\bdisabled\b[^>]*>.*?</fieldset>", "", html, flags=re.S)
        found = []
        for tag in re.findall(r"<(?:button|a)\b[^>]*>", html):
            m = re.search(r'class="([^"]*)"', tag)
            classes = set((m.group(1) if m else "").split())
            if classes & {"ghost", "danger", "icon-btn", "topbar-toggle"}:
                continue
            if tag.startswith("<button") or classes & {"primary-btn", "reforge"}:
                found.append(tag)
        return found

    def test_no_page_hand_rolls_a_card_head(self) -> None:
        """卡头形状只在 card_head 宏里：页面模板里不许出现「16px 粗体小标题」那串内联手搓。"""
        for path in TEMPLATES.glob("*.html"):
            if path.name in ("base.html", "_ui.html"):
                continue
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("font-size:16px;font-weight:700", text.replace(" ", ""),
                             "%s 手搓了卡头，改走 card_head 宏" % path.name)

    def test_work_table_rows_keep_at_most_three_badges(self) -> None:
        """工作区表一行最多三枚徽标（身份态已降为次级字）。用 K8 夹具：一区带采集目录、投递中、送达=当前。"""
        from tests.test_web import WorkspaceBoardTests

        case = WorkspaceBoardTests("test_reforge_button_below_hero_with_hero_sentence")
        case.setUp()
        try:
            case._seed()
            body = case._client().get("/units/" + case.unit_id).get_data(as_text=True)
        finally:
            case.tearDown()
        table = re.search(r"<table[^>]*>\s*<tr><th[^>]*>成员工作区.*?</table>", body, re.S)
        self.assertIsNotNone(table, "/units/<unit_id> 找不到工作区表")
        rows = re.findall(r"<tr>(.*?)</tr>", table.group(0), re.S)
        data_rows = [r for r in rows if "<td" in r]
        self.assertTrue(data_rows, "工作区表没有数据行")
        for row in data_rows:
            n = row.count('class="badge')
            self.assertLessEqual(n, 3, "一行有 %d 枚徽标：%s" % (n, re.sub(r"\s+", " ", row)[:300]))

    def test_each_page_has_at_most_one_solid_button(self) -> None:
        with tempfile.TemporaryDirectory(prefix="wb-layout-") as tmp:
            ws = Path(tmp) / "unit"
            ws.mkdir()
            init_workspace(ws, name="版式工作区", owner="tester")
            env = mock.patch.dict(os.environ, {
                "GROMA_STARTUP_DIR": str(Path(tmp) / "startup"),
                "GROMA_STATE_DIR": str(Path(tmp) / "state"),
                "GROMA_VAULT_DIR": str(Path(tmp) / "vault"),
            })
            env.start()
            self.addCleanup(env.stop)
            client = create_app(ws).test_client()
            for path in ("/", "/discover", "/units", "/assets", "/settings", "/gaps", "/activity"):
                body = client.get(path).get_data(as_text=True)
                solid = self._solid_buttons(body)
                self.assertLessEqual(len(solid), 1, "%s 有 %d 枚实心按钮：%s" % (path, len(solid), solid))
            # 首启视图：全新机器（没有 vault 与工作区）首页走 first_run_needed 分支，是另一副样子。
            fresh = Path(tmp) / "fresh"
            fresh.mkdir()
            init_workspace(fresh, name="空机器", owner="tester")
            body = create_app(fresh).test_client().get("/").get_data(as_text=True)
            self.assertIn("第 1 步", body, "首启视图没渲染出来，这条判据没量到东西")
            solid = self._solid_buttons(body)
            self.assertLessEqual(len(solid), 1, "首启视图有 %d 枚实心按钮：%s" % (len(solid), solid))


class ShellOverflowRuleTests(unittest.TestCase):
    """窄档兜底必须是**壳**规则，不许逐页手补（版式轮刀六：6c 折面/6d 并表首轮先在页面里补，
    后来发现溢出的是 375 档的固有最小宽度，于是收口到 base.html 一处）。

    三件事钉住：① 窄档兜底在 base.html 里有；② 宽表横滚只在窄档生效
    （否则桌上 Excel 式表格会被压成「一字一行」——打盘机器上实测量到过）。
    """

    def test_the_shell_carries_the_narrow_overflow_guard(self) -> None:
        css = _visible_css((TEMPLATES / "base.html").read_text(encoding="utf-8"))
        self.assertIn("overflow-x: clip", css, "壳缺整页横向兜底（必须是 clip，理由见下一条）")
        mq = re.search(r"@media \(max-width:520px\) \{(.*)\}", css, re.S)
        self.assertIsNotNone(mq, "壳缺 520px 窄档规则")
        body = mq.group(1)
        for frag in ("min-width:0 !important", "width:100% !important", "table { display: block; overflow-x: auto; }"):
            self.assertIn(frag, body, "窄档规则缺 %s" % frag)

    def test_the_scroll_axis_guard_is_clip_not_hidden(self) -> None:
        """`overflow-x:hidden` 把 html/body 变成滚动容器，`.rail` 与 `header` 的 `position:sticky`
        从此永不生效（2026-12-01 真浏览器实测：滚到 900px 时两者 top 都是 -900，改 clip 后回到 0）。
        `clip` 同样兜住整页横向拖动，但不建立滚动容器。"""
        css = _visible_css((TEMPLATES / "base.html").read_text(encoding="utf-8"))
        self.assertNotRegex(css, r"html\s*,\s*body\s*\{[^}]*overflow-x:\s*hidden",
                            "壳在 html/body 上写了 overflow-x:hidden——左栏与页头的 sticky 会失效，请用 clip")

    def test_table_cells_do_not_demand_full_table_width(self) -> None:
        """th/td 上写 `width:100%` 会让每一格都要求占满整表宽，自动布局下列宽全乱
        （2026-12-01 实测 /units 前三格 851/120/38px，工作区表右列被压成窄条换行）。"""
        css = _visible_css((TEMPLATES / "base.html").read_text(encoding="utf-8"))
        m = re.search(r"th\s*,\s*td\s*\{([^}]*)}", css)
        self.assertIsNotNone(m, "壳里找不到 th, td 规则")
        self.assertNotIn("width:100%", m.group(1).replace(" ", ""),
                         "th/td 上不许写 width:100%——列宽交给内容与 nowrap 表头")

    def test_table_scrolling_is_narrow_only(self) -> None:
        css = _visible_css((TEMPLATES / "base.html").read_text(encoding="utf-8"))
        outside = re.sub(r"@media[^{]*\{(?:[^{}]|\{[^{}]*\})*\}", "", css)
        self.assertNotRegex(outside, r"\btable\s*\{([^}]*)\}overflow-x",
                            "宽表横滚跑到了窄档之外——桌上表格会被压窄")


if __name__ == "__main__":
    unittest.main()
