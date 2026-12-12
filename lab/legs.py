"""接续段：上一棒的结构、末尾原文与任务现场。

载荷 = f(受众) 的一部分，现算不存储。来源分工：结构与文件指针来自 digest
（不依赖 vault 索引）；末尾原文只走 vault 索引；提交来自只读 git。任何一项
取不到都降级成一句空态，不让载荷崩。整段不含绝对路径。
"""

from __future__ import annotations

from pathlib import Path

WINDOW = 5
TAIL_KEEP = 20
TAIL_MAX_CHARS = 4000
COMMIT_COUNT = 3
FILE_POINTERS = 5


def _is_subagent_row(item: dict) -> bool:
    """摘要对子 Agent 的标注不完全可靠（与主会话同名的 agent 会标成 primary），
    路径里的 /subagents/ 才是结构事实。"""
    if item.get("agent_kind") == "sub":
        return True
    return "/subagents/" in str(item.get("path") or "").replace("\\", "/")


def recent_sessions(workspace: Path) -> list[dict]:
    """本工作区最新一份 digest 里的会话，按末次活跃升序（旧→新）。"""
    from .digest import normalise_session_id, row_harness
    from .unitmatch import digest_records_for

    records = digest_records_for([Path(workspace).as_posix()])
    files = [item for record in records for item in record.get("files") or []]
    primary = [item for item in files if not _is_subagent_row(item)] or files
    primary.sort(key=lambda item: str(item.get("last_ts") or ""))
    return [
        {
            "harness": row_harness(item),
            "session_id": normalise_session_id(str(item.get("path") or "")),
            "events": item.get("events"),
            "last_ts": item.get("last_ts"),
        }
        for item in primary
    ]


def _git_log(workspace: Path) -> list[str]:
    from . import gitutil

    done = gitutil.run(["log", "-n", str(COMMIT_COUNT), "--pretty=%h %s"], cwd=workspace)
    if done is None or done.returncode != 0:
        return []
    return [line.strip() for line in (done.stdout or "").splitlines() if line.strip()][:COMMIT_COUNT]


def _file_pointers(workspace: Path) -> list[str]:
    ws = Path(workspace)
    found: list[Path] = []
    for pattern in ("docs/TASK-*.md", "docs/reviews/*/CHECK.md"):
        found += [path for path in ws.glob(pattern) if path.is_file()]
    found.sort(key=lambda path: path.stat().st_mtime, reverse=True)
    return [path.relative_to(ws).as_posix() for path in found[:FILE_POINTERS]]


def _degrade_reason(exc: Exception) -> str:
    """Path-free reason for the payload: the raw error may carry absolute paths."""
    text = str(exc)
    if "索引" in text:
        return "vault 索引还没覆盖到这台会话（先 reindex）"
    if "漂移" in text:
        return "这台会话的分片校验不过（索引记的 sha 与盘上不符）"
    return "本机还没有这台会话的原文"


def build(workspace: Path, vault_root: Path | None = None) -> dict | None:
    """汇集接续段；结构、提交、文件指针全空时返回 None（干净工作区不渲染空段）。"""
    from . import anchors, vault as vault_mod
    from .workspace import LabError

    ws = Path(workspace)
    try:
        sessions = recent_sessions(ws)[-WINDOW:]
    except (OSError, ValueError):
        sessions = []
    tail, degrade = None, None
    if sessions:
        last = sessions[-1]
        key = "%s:%s" % (last["harness"], last["session_id"])
        try:
            tail = anchors.tail_window(vault_root or vault_mod.vault_root(), key,
                                       keep=TAIL_KEEP, max_chars=TAIL_MAX_CHARS)
        except LabError as exc:
            degrade = _degrade_reason(exc)
    commits = _git_log(ws)
    files = _file_pointers(ws)
    if not sessions and not commits and not files:
        return None
    return {
        "window": WINDOW,
        "keep": TAIL_KEEP,
        "sessions": sessions,
        "tail": tail,
        "degrade": degrade,
        "commits": commits,
        "files": files,
    }
