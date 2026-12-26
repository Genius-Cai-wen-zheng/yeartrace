"""Interactive, explicit local import for plain chat text or multiple conversations."""

import hashlib
import json
import re
from pathlib import Path

from . import chats, files, jobs, licensing, review
from .db import connect, dump, get, save_evidence

# A date header is mandatory. Never guess the year for relative dates such as "昨天".
HEADER = re.compile(
    r"^(?P<sender>.{1,120}?)\s+(?P<y>\d{4})[-/年.](?P<m>\d{1,2})[-/月.](?P<d>\d{1,2})日?\s+"
    r"(?P<hour>\d{1,2}):(?P<minute>\d\d)(?::(?P<sec>\d\d))?\s*$"
)
INLINE = re.compile(
    r"^(?P<md>- \*\*)?\[(?P<stamp>[^\]]{1,48})\]\s+(?P<who>.{1,120}?)(?(md)\*\*)[:：]\s*(?P<body>.*)$"
)
MEDIA = {"[图片]": "图片", "[语音]": "语音", "[视频]": "视频", "[文件]": "文件", "[聊天记录]": "转发"}


def parse_paste(text, chat, mode, project):
    text = review.string(text, 24000)
    chat = review.string(chat)
    project = review.string(project)
    if not chat or not text:
        raise ValueError("请填写会话名和消息内容")
    if mode not in ("group", "private"):
        raise ValueError("请选择群聊或私聊")
    messages = []
    for n, line in enumerate(text.splitlines(), 1):
        inline = INLINE.fullmatch(line.strip())
        header = inline["who"] + " " + inline["stamp"] if inline else line.strip()
        h = HEADER.fullmatch(header)
        if inline and not h:
            raise ValueError(f"第 {n} 行需要完整日期和时间，请核对后再导入")
        if h:
            if len(messages) >= 200:
                raise ValueError("一次最多粘贴 200 条，请分批")
            parts = [int(h[k] or 0) for k in ("y", "m", "d", "hour", "minute", "sec")]
            try:
                stamp = chats.timestamp("{:04d}-{:02d}-{:02d} {:02d}:{:02d}:{:02d}".format(*parts))
            except (ValueError, OverflowError):
                raise ValueError(f"第 {n} 行日期或时间无效") from None
            messages.append(
                {
                    "sender": h["sender"].strip(),
                    "time": stamp,
                    "chat": chat,
                    "chat_type": mode,
                    "project": project,
                    "text": inline["body"] + "\n" if inline else "",
                    "line": n,
                }
            )
        elif messages:
            messages[-1]["text"] += line + "\n"
        elif line.strip():
            raise ValueError(f"第 {n} 行需要“发送者 年-月-日 时:分”，不自动推断日期")
    if not messages:
        raise ValueError("未找到带完整时间的消息头")
    counts = {}
    for m in messages:
        m["text"] = m["text"].strip()
        if not m["text"]:
            raise ValueError(f"第 {m['line']} 行消息缺少正文，请核对分隔位置")
        m["type"] = MEDIA.get(m["text"], "文本")
        key = hashlib.sha256(
            dump([m[k] for k in ("sender", "time", "chat", "chat_type", "text")]).encode()
        ).hexdigest()
        counts[key] = counts.get(key, 0) + 1
        m["id"] = key + "-" + str(counts[key])
    return messages


def paste(home, data):
    licensing.require(home)
    if data.get("authorized") is not True:
        raise ValueError("请确认您有权使用所粘贴的聊天记录")
    messages = parse_paste(
        data.get("text"), data.get("chat"), data.get("mode"), data.get("project", "")
    )
    digest = hashlib.sha256(dump(messages).encode()).hexdigest()
    if not data.get("confirm"):
        return {"preview": messages, "digest": digest}
    if data["confirm"] != digest:
        raise ValueError("内容已更改，请再次预览")
    with connect(home) as c:
        c.execute("BEGIN IMMEDIATE")
        if get(c, "demo"):
            raise ValueError("请在正式资料库中导入")
        done = 0
        for msg in messages:
            r = chats.adapt(
                "手动粘贴 / " + msg["chat"],
                msg["line"],
                msg,
                {},
                {
                    "start": "1900-01-01",
                    "end": "2100-12-31",
                    "chats": [],
                    "exclude": [],
                    "project": msg["project"],
                },
            )
            meta = json.loads(r["meta"])
            meta.update(pasted=True, message_id="")
            r["meta"] = dump(meta)
            r["warning"] = "手动粘贴的片段，需回原会话核对" + (
                "；" + r["warning"] if r["warning"] else ""
            )
            done += int(save_evidence(c, r)[1])
        return {"done": done, "skipped": len(messages) - done, "year": int(messages[0]["time"][:4])}


def list_exports(home, path, authorized):
    if authorized is not True:
        raise ValueError("请先确认允许查看所选目录")
    root = files.safe_path(review.string(path, 4096), home, directory=True)
    candidates = []
    blocked = 0
    for entry in root.iterdir():
        if entry.name.startswith((".", "~$")) or entry.suffix.lower() not in (
            ".json",
            ".jsonl",
            ".csv",
        ):
            continue
        try:
            p = files.safe_path(entry, home)
            size = p.stat().st_size
        except (ValueError, OSError):
            blocked += 1
            continue
        candidates.append({"name": p.name, "size": size})
        if len(candidates) > 300:
            raise ValueError("单次最多列出 300 个文件，请分目录选择")
    return {"files": sorted(candidates, key=lambda item: item["name"]), "blocked": blocked}


def batch(home, data):
    """Revalidate every selected file before atomically queuing the complete manifest."""
    if data.get("authorized") is not True:
        raise ValueError("请确认本人有权读取这些资料")
    licensing.require(home)
    root = files.safe_path(review.string(data.get("path"), 4096), home, directory=True)
    names = data.get("names")
    if not isinstance(names, list) or not 1 <= len(names) <= 300:
        raise ValueError("请明确选择 1 到 300 份导出")
    if not all(isinstance(v, str) for v in names) or len(set(names)) != len(names):
        raise ValueError("导出文件名无效或重复")
    configs = []
    for name in names:
        if (
            not isinstance(name, str)
            or not name
            or Path(name).name != name
            or "/" in name
            or "\\" in name
        ):
            raise ValueError("选择的文件超出目录")
        configs.append(jobs.source_config(home, data | {"path": str(root / name)}, "chat"))
    with connect(home) as c:
        c.execute("BEGIN IMMEDIATE")
        if get(c, "demo"):
            raise ValueError("演示库不能导入真实资料")
        return {"ids": [jobs._new(c, "chat", "local", cfg) for cfg in configs]}
