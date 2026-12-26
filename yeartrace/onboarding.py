"""Local webpage operations on a fixed, per-client YearTrace project only."""

from __future__ import annotations

import os
import stat
import threading
from pathlib import Path
from types import SimpleNamespace

from . import agents

_LABELS = {
    "workbuddy": "WorkBuddy",
    "codex": "Codex CLI",
    "claude": "Claude Code",
    "kimi": "Kimi Code CLI",
}
_GUIDANCE = {
    "workbuddy": (
        "默认安装已配置 WorkBuddy 时，可优先使用原有技能和连接器。此处仅生成项目 MCP 与技能 ZIP。"
        "不要重复启用同名连接器。未安装技能时，需在 WorkBuddy 上传 YearTrace-Skill.zip。"
    ),
    "codex": "在本机工作区启动 Codex。核对后由本人决定是否信任项目。用 $yeartrace 引用技能。",
    "claude": "在此目录启动 Claude Code。由本人核对并批准项目服务器。用 /mcp 查看连接、/yeartrace 引用技能。",
    "kimi": (
        "使用新版 Kimi Code CLI。请核对此目录为本机 Git 项目根，勿提交配置。"
        "用 /mcp 查看连接、/skill:yeartrace 引用技能。"
    ),
}
_LOCK = threading.Lock()


def _local_root():
    """Only the desktop process can choose the OS profile. No path from JSON."""
    if os.name != "nt":
        raise ValueError("工作区向导仅用于本机 Windows，其他系统可参考多客户端文档")
    return Path(os.environ.get("LOCALAPPDATA", ""))


def _location(client, home, demo):
    root = _local_root()
    if not root.is_absolute():
        raise ValueError("找不到当前 Windows 用户的本地应用目录")
    root = agents._local(root)
    info = agents._ordinary(root)
    if not info or not stat.S_ISDIR(info.st_mode):
        raise ValueError("本地应用目录不存在或不可用")
    workspace = root / f"YearTrace-{client}-{'Demo' if demo else 'Local'}"
    library = agents._local(Path(home))
    if demo:
        if library.name != "demo":
            raise ValueError("请通过年迹演示入口打开演示库")
        library = library.parent
    if workspace == library or workspace in library.parents or library in workspace.parents:
        raise ValueError("专属工作区与资料库路径冲突，请核对资料目录")
    return workspace, library


def _inspect(workspace, client, library, demo):
    info = agents._ordinary(workspace)
    if not info:
        return "available"
    if not stat.S_ISDIR(info.st_mode):
        return "conflict"
    if not any(workspace.iterdir()):
        return "available"
    # Exactly the same whitelist and bytes as agents.run. No client commands
    # are run on selection, and host or user-global config is never consulted.
    expected = agents._files(client, library, demo)
    if all(agents._matches(workspace / name, data) for name, data in reversed(expected.items())):
        return "configured"
    return "conflict"


def dispatch(home: Path, p: dict, *, demo: bool) -> dict:
    """The web handler supplies the authoritative library and demo flag."""
    if not isinstance(p, dict) or set(p) - {"action", "client", "ack"} or type(demo) is not bool:
        raise ValueError("工作区请求参数无效")
    action, client = p.get("action"), p.get("client")
    if not isinstance(client, str) or client not in _LABELS:
        raise ValueError("请选择支持的本机客户端")
    if action not in ("select", "check", "install", "remove"):
        raise ValueError("不支持此工作区操作")
    if action in ("install", "remove") and p.get("ack") is not True:
        raise ValueError("请先核对目标客户端、目录和模式，再由本人确认操作")
    if not _LOCK.acquire(blocking=False):
        raise ValueError("正在处理其他工作区请求，请稍后重试")
    try:
        workspace, library = _location(client, home, demo)
        status = _inspect(workspace, client, library, demo)
        files = list(agents.TARGETS[client])
        result = {
            "ok": status != "conflict",
            "client": client,
            "label": _LABELS[client],
            "choices": [{"id": key, "label": label} for key, label in _LABELS.items()],
            "workspace": str(workspace),
            "files": files,
            "demo": demo,
            "tools": [],
            "status": status,
            "notice": _GUIDANCE[client],
        }
        if status == "conflict":
            # After removal a user may still have a report or a local .git
            # directory here. Repeating removal is a no-op, never a recursive delete.
            if (
                action == "remove"
                and workspace.is_dir()
                and all(agents._ordinary(workspace / name) is None for name in [*files, agents.MARKER])
            ):
                return result | {
                    "ok": True,
                    "status": "absent",
                    "notice": "此目录中没有本客户端的年迹配置。其它文件已保留。",
                }
            return result | {
                "notice": "目录中已有其它内容、文件发生变化或版本不一致。未覆盖或移除，请核对原配置。"
            }
        if action == "select":
            return result
        options = SimpleNamespace(client=client, action=action, workspace=workspace, demo=demo)
        response = agents.run(options, library)
        result.update(status=response["status"], ok=response["ok"], tools=response.get("tools", []))
        if response["status"] == "absent":
            result["notice"] = "此专属工作区尚未配置。用户级和其它目录中的配置不在检查范围内。"
        elif action == "remove":
            result["notice"] = (
                "已移除本工作区的年迹文件。请关闭并重开客户端。原授权、全局配置及个人文件保持不变。"
            )
        elif action == "check":
            result["notice"] = (
                "项目文件和临时库 MCP 自检通过。请在客户端确认技能和连接状态。" + _GUIDANCE[client]
            )
        return result
    except OSError:
        raise ValueError("无法访问专属目录或年迹安装文件。请检查占用、可用空间和权限") from None
    finally:
        _LOCK.release()
