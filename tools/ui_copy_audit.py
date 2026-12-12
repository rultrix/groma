"""界面文案审计：全量可见句清单 → 逐段处置 → 渲染改后页 → 四面对账。

三个子命令共用同一把尺（outside_details + 去标签 + 按块切分），所以
"审计看到的"与"验收能查的"是同一批段落；清单是唯一事实源。

用法（只读源码；不碰运行中的应用）：
  py tools/ui_copy_audit.py inventory --src <保存好的 html 目录> --out inv.json
  py tools/ui_copy_audit.py triage --inv inv.json --rules triage_rules.json --out triage.json
  py tools/ui_copy_audit.py render --src <dir> --triage triage.json --out <dir>
  py tools/ui_copy_audit.py check --src <dir> --triage triage.json --out <dir>

处置动作：delete（删）、fold-hint（折成 ⓘ）、fold-details（折进 details）、keep（留）。
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path

PAGES = ["index", "discover", "activity", "units", "assets", "settings", "about"]
BLOCK_TAGS = {
    "div", "p", "li", "td", "th", "summary", "h1", "h2", "h3", "h4", "h5", "h6",
    "section", "table", "tr", "details", "form", "ul", "ol", "dl", "dt", "dd",
    "fieldset", "tbody", "thead", "tfoot", "article", "header", "blockquote",
}
VOID = {"br", "img", "input", "meta", "link", "hr", "source", "area", "col", "embed", "wbr"}
SKIP_SUBTREE = {"script", "style", "head", "nav", "aside", "footer"}
SKIP_CLASS = {"hint", "rail", "topbar", "toast"}


class Node:
    __slots__ = ("tag", "attrs", "children", "parent")

    def __init__(self, tag: str, attrs: dict, parent: "Node | None" = None):
        self.tag = tag
        self.attrs = attrs
        self.children = []  # Node or str
        self.parent = parent


class TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", {})
        self.stack = [self.root]

    def handle_starttag(self, tag, attrs):
        node = Node(tag, dict(attrs), self.stack[-1])
        self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_startendtag(self, tag, attrs):
        node = Node(tag, dict(attrs), self.stack[-1])
        self.stack[-1].children.append(node)

    def handle_endtag(self, tag):
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                return

    def handle_data(self, data):
        if data:
            self.stack[-1].children.append(data)


def parse_html(text: str) -> Node:
    builder = TreeBuilder()
    builder.feed(text)
    builder.close()
    return builder.root


def classes(node: Node) -> set[str]:
    return set((node.attrs.get("class") or "").split())


def skipped(node: Node) -> bool:
    if node.tag in SKIP_SUBTREE or classes(node) & SKIP_CLASS:
        return True
    if node.tag == "details" and node.parent is not None:
        # details 自己算容器；它的内容除 summary 外都算折叠内
        return False
    parent = node.parent
    while parent is not None:
        if parent.tag == "details" and node.tag != "summary":
            return True
        parent = parent.parent
    return False


def inner_text(node: Node) -> str:
    parts = []
    for child in node.children:
        if isinstance(child, str):
            parts.append(child)
        elif not skipped(child):
            parts.append(inner_text(child))
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def has_block_child(node: Node) -> bool:
    for child in node.children:
        if isinstance(child, Node) and child.tag in BLOCK_TAGS and not skipped(child):
            return True
    return False


def collect(node: Node, page: str, out: list) -> None:
    for child in node.children:
        if not isinstance(child, Node) or skipped(child):
            continue
        if child.tag in BLOCK_TAGS:
            if not has_block_child(child):
                text = inner_text(child)
                if len(text) >= 2:
                    path = "%s.%s" % (child.tag, ".".join(sorted(classes(child))) or "-")
                    out.append({"page": page, "tag": child.tag,
                                "path": path, "text": text})
            else:
                collect(child, page, out)
        else:
            collect(child, page, out)


def inventory(src: Path) -> list[dict]:
    rows = []
    for page in PAGES:
        path = src / (page + ".html")
        if not path.is_file():
            continue
        tree = parse_html(path.read_text(encoding="utf-8", errors="replace"))
        found: list[dict] = []
        collect(tree, page, found)
        for i, row in enumerate(found):
            digest = hashlib.sha1(row["text"].encode("utf-8")).hexdigest()[:8]
            row["id"] = "%s-%03d-%s" % (page, i, digest)
            row["visible_before"] = True
        rows.extend(found)
    return rows


def apply_edits(src: Path, triage: dict, out: Path) -> list[str]:
    """按清单里的锚点编辑改页；每条编辑断言命中次数，不做静默替换。"""
    log = []
    for page in PAGES:
        path = src / (page + ".html")
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for uid, entry in triage.items():
            if not uid.startswith(page + "-"):
                continue
            for edit in entry.get("edits", []):
                find, count, replace = edit["find"], edit["count"], edit.get("replace", "")
                got = text.count(find)
                if got != count:
                    raise SystemExit("锚点未命中 %s：期望 %d 次，实得 %d 次 -> %r"
                                     % (uid, count, got, find[:70]))
                text = text.replace(find, replace)
                log.append("%s x%d" % (uid, count))
        (out / (page + ".html")).write_text(text, encoding="utf-8")
    return log


def visible_of(path: Path, page: str) -> str:
    tree = parse_html(path.read_text(encoding="utf-8", errors="replace"))
    rows: list[dict] = []
    collect(tree, page, rows)
    return " ".join(r["text"] for r in rows)


def check(src: Path, triage: dict, out: Path) -> int:
    bad = 0
    total = 0
    for row in inventory(src):
        uid, text = row["id"], row["text"]
        entry = triage.get(uid)
        if entry is None:
            print("FAIL 清单项没有处置: %s | %s" % (uid, text[:50]))
            bad += 1
            continue
        total += 1
        page = row["page"]
        after_path = out / (page + ".html")
        if not after_path.is_file():
            print("FAIL 缺改后页: %s" % page)
            bad += 1
            break
        visible = visible_of(after_path, page)
        raw = after_path.read_text(encoding="utf-8", errors="replace")
        action = entry["action"]
        if action == "keep":
            if text not in visible:
                print("FAIL keep 丢失: %s | %s" % (uid, text[:50]))
                bad += 1
        elif action == "delete":
            if text in visible or text in raw:
                print("FAIL delete 未清: %s | %s" % (uid, text[:50]))
                bad += 1
        elif action == "fold":
            if text in visible:
                print("FAIL fold 仍在可见面: %s | %s" % (uid, text[:50]))
                bad += 1
            if text not in raw:
                print("FAIL fold 响应体里也丢了: %s | %s" % (uid, text[:50]))
                bad += 1
        elif action == "rewrite":
            for needle in entry.get("absent", []):
                if needle in visible:
                    print("FAIL rewrite 未清: %s | %s" % (uid, needle[:50]))
                    bad += 1
            for needle in entry.get("present", []):
                if needle not in visible:
                    print("FAIL rewrite 缺新句: %s | %s" % (uid, needle[:50]))
                    bad += 1
        else:
            print("FAIL 未知动作 %r: %s" % (action, uid))
            bad += 1
    print("对账 %d 段" % total)
    print("BAD =", bad)
    return bad


DATA_LIKE = re.compile(
    r"^[CD]:/|^https?:|\|asset-|sha|v0\.\d|本区 \d|共 \d+ 笔|个会话|条证据|个分片"
    r"|\d{4}-\d{2}-\d{2}|本区 \d+ / 共|事件|/ 共 |单元 \d")
ACTION = {"添加", "查看", "保存", "移除", "重建", "切换", "清空", "新建并设为当前", "立即重建",
          "暂停采集", "暂停此区", "重新投放", "继续", "移动", "复制", "删除", "退成纯工作区", "导出"}
STATUS = {"采集中", "未纳入", "健康", "已注册", "未开始", "已应用", "已过期", "一个都没有",
          "待投", "已投 ✓", "施工", "历史交接", "送达已过期", "未分类"}
NARRATIVE_MARK = ("是", "只", "会", "可", "不属于", "不影响", "说明", "口径", "生效", "方式",
                  "属于", "用于", "必须", "不能", "没有", "才能", "并且")


def narrative(row: dict) -> bool:
    """判定一段是否"在解释系统/自证"（叙述句），不靠句号。"""
    text = row["text"].strip()
    if row["tag"] in ("h1", "h2", "h3", "summary"):
        return False
    if len(text) < 10 or text in ACTION or text in STATUS:
        return False
    if DATA_LIKE.search(text) and len(text) < 60:
        return False
    if not re.search(r"[一-龥]", text):
        return False
    # 状态行/数据行不是叙述：带分隔符、版本、入口名、计数前缀的一律排除
    if any(x in text for x in (" · ", "｜", "（v0.", "已是最新", "选择会话（",
                               "当前站推不出", "份资产 ·", "去会话详情")):
        return False
    return "。" in text or any(mark in text for mark in NARRATIVE_MARK)


def budget(src: Path, limit: int, except_pages: dict) -> int:
    rows = inventory(src)
    bad = 0
    for page in PAGES:
        mine = [r for r in rows if r["page"] == page and narrative(r)]
        cap = except_pages.get(page, limit)
        print("%-9s 叙述段 %d / 上限 %d" % (page, len(mine), cap))
        for r in mine:
            print("   - [%s] %s" % (r["id"], r["text"][:110]))
        if len(mine) > cap:
            print("   FAIL 超过上限 %d" % (len(mine) - cap))
            bad += 1
    print("BUDGET BAD =", bad)
    return bad


def rejudge(after: Path, decisions: dict) -> int:
    """结果面重判：渲染后的每个叙述段都必须在 decisions 里有一条独立处置。"""
    rows = inventory(after)
    bad = 0
    for r in rows:
        if not narrative(r):
            continue
        key = "%s::%s" % (r["page"], r["text"])
        entry = decisions.get(key)
        if entry is None or entry.get("action") not in ("keep", "delete", "fold", "rewrite"):
            print("FAIL 叙述段没有独立处置: %s | %s" % (r["page"], r["text"][:90]))
            bad += 1
        elif entry["action"] == "keep" and not str(entry.get("reason") or "").strip():
            print("FAIL keep 没有四问理由: %s | %s" % (r["page"], r["text"][:90]))
            bad += 1
    print("REJUDGE BAD =", bad)
    return bad


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("command", choices=["inventory", "triage", "render", "check", "budget", "rejudge"])
    ap.add_argument("--src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--inv")
    ap.add_argument("--rules")
    ap.add_argument("--triage")
    ap.add_argument("--decisions")
    ap.add_argument("--limit", type=int, default=2)
    ap.add_argument("--except-pages", dest="except_pages", default="about=4")
    args = ap.parse_args(argv)

    src = Path(args.src)
    if args.command == "inventory":
        rows = inventory(src)
        Path(args.out).write_text(json.dumps(rows, ensure_ascii=False, indent=1), encoding="utf-8")
        print("inventory %d 段" % len(rows))
        return 0
    if args.command == "triage":
        inv = json.loads(Path(args.inv).read_text(encoding="utf-8"))
        rules = json.loads(Path(args.rules).read_text(encoding="utf-8"))
        table = {}
        for row in inv:
            entry = rules.get(row["id"])
            if entry is None:
                prefix = next((k for k in rules if row["id"].startswith(k + "-")), None)
                entry = rules.get(prefix) if prefix else None
            if entry is None:
                entry = {"action": "keep",
                         "reason": "数据／状态／动作／短标签：四问不改变处置"}
            else:
                entry = dict(entry)
                entry.setdefault("action", "keep")
                entry.setdefault("reason", "")
            entry.update({"page": row["page"], "text": row["text"]})
            table[row["id"]] = entry
        Path(args.out).write_text(json.dumps(table, ensure_ascii=False, indent=1), encoding="utf-8")
        counts = {}
        for v in table.values():
            counts[v["action"]] = counts.get(v["action"], 0) + 1
        print("triage %d 段 %s" % (len(table), counts))
        return 0
    if args.command == "budget":
        excepts = {}
        for part in (args.except_pages or "").split(","):
            if "=" in part:
                k, v = part.split("=", 1)
                excepts[k.strip()] = int(v)
        return 1 if budget(src, args.limit, excepts) else 0
    if args.command == "rejudge":
        decisions = json.loads(Path(args.decisions).read_text(encoding="utf-8"))
        return 1 if rejudge(Path(args.out), decisions) else 0
    if args.command == "render":
        triage = json.loads(Path(args.triage).read_text(encoding="utf-8"))
        out = Path(args.out)
        out.mkdir(parents=True, exist_ok=True)
        log = apply_edits(src, triage, out)
        print("render %d 处编辑" % len(log))
        return 0
    triage = json.loads(Path(args.triage).read_text(encoding="utf-8"))
    return 1 if check(src, triage, Path(args.out)) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
