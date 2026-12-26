"""Adapters for owner-supplied plaintext exports. No live client or key access."""

import csv
import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import PureWindowsPath

from .db import dump

CST = timezone(timedelta(hours=8))
TYPES = {
    0: "文本",
    1: "图片",
    2: "语音",
    3: "视频",
    4: "文件",
    5: "表情",
    7: "链接",
    8: "位置",
    20: "红包",
    21: "转账",
    22: "拍一拍",
    23: "通话",
    24: "分享",
    25: "引用",
    26: "转发",
    27: "名片",
    80: "系统",
    81: "撤回",
}
MAX_LINE = 2 * 1024 * 1024
MAX_JSON = 32 * 1024 * 1024
MAX_MEMBERS = 10000


def parse_date(value):
    try:
        d = date.fromisoformat(value)
        if d.isoformat() == value and 1900 <= d.year <= 2100:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError("日期应为 YYYY-MM-DD，年份 1900 至 2100")


def timestamp(value):
    raw = str(value).strip()
    cn = re.fullmatch(r"(\d{4})年(\d{1,2})月(\d{1,2})日\s+(\d{1,2}):(\d\d)(?::(\d\d))?", raw)
    if cn:
        raw = "{:04d}-{:02d}-{:02d} {:02d}:{:02d}:{:02d}".format(*(int(v or 0) for v in cn.groups()))
    if re.fullmatch(r"-?\d{9,13}(?:\.\d+)?", raw):
        stamp = float(raw)
        if abs(stamp) > 10**11:
            stamp /= 1000
        dt = datetime.fromtimestamp(stamp, CST)
    else:
        dt = datetime.fromisoformat(raw.replace("/", "-"))
        if dt.tzinfo:
            dt = dt.astimezone(CST)
    parse_date(dt.date().isoformat())
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def first(row, *keys):
    for key in keys:
        v = row.get(key)
        if v is not None and v != "":
            return (v if isinstance(v, str) else dump(v)).strip()
    return ""


def lines(file):
    while True:
        data = file.readline(MAX_LINE + 1)
        if not data:
            return
        if len(data) > MAX_LINE:
            while data and not data.endswith(b"\n"):
                data = file.readline(MAX_LINE + 1)
            yield None
        else:
            yield data.decode("utf-8-sig", errors="strict")


def _member(meta, row):
    """Bound the in-memory name fallback; never persist a full member list or avatars."""
    if not isinstance(row, dict):
        return
    actor = first(row, "platformId")
    label = first(row, "groupNickname", "accountName")
    if not (0 < len(actor) <= 128 and 0 < len(label) <= 128):
        return
    members = meta.setdefault("_members", {})
    if actor in members:
        # A conflicting roster entry is weaker than a name provided with the message.
        if members[actor] != label:
            members[actor] = ""
    elif len(members) < MAX_MEMBERS:
        members[actor] = label


def _forwarded_window(data):
    # Only the named public export layout is expanded. Paths and sender names
    # in the record are ordinary, untrusted text.
    return (
        isinstance(data, dict)
        and {"title", "exported_at", "message_count"} <= data.keys()
        and isinstance(data.get("messages"), list)
    )


def _window_rows(data, line=0):
    title = data["title"]
    meta = {
        "name": title.strip() if isinstance(title, str) else "",
        "_forward_window": True,
        "_mismatch": data["message_count"] != len(data["messages"]),
    }
    for n, row in enumerate(data["messages"], 1):
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("texts"), list)
            or not all(isinstance(t, str) for t in row["texts"])
        ):
            yield n if not line else line, None, meta
            continue
        body = "\n".join(row["texts"])
        yield (
            n if not line else line,
            {
                "sender": row.get("sender"),
                "time": row.get("time"),
                "text": body,
            },
            {**meta, "_piece": n, "_line": line},
        )


def record_stream(path):
    """Yield source position, row (None if broken), conversation metadata."""
    suffix = path.suffix.lower()
    if suffix == ".json":
        if path.stat().st_size > MAX_JSON:
            raise ValueError("JSON 超过 32 MiB，请分会话导出或使用 JSONL")
        with path.open(encoding="utf-8-sig") as f:
            data = json.load(f)
        if _forwarded_window(data):
            yield from _window_rows(data)
            return
        meta = {}
        if isinstance(data, dict):
            meta = data.get("meta") or data.get("session") or {}
            if isinstance(meta, dict):
                meta.pop("_members", None)
                if isinstance(data.get("members"), list):
                    for member in data["members"]:
                        _member(meta, member)
            data = data.get("messages")
        if not isinstance(data, list) or not isinstance(meta, dict):
            raise ValueError("JSON 需要消息数组或 messages 列表")
        for n, row in enumerate(data, 1):
            yield n, row, meta
    elif suffix == ".jsonl":
        meta = {}
        with path.open("rb") as f:
            for n, line in enumerate(lines(f), 1):
                if line is not None and not line.strip():
                    continue
                try:
                    row = json.loads(line) if line else None
                except (json.JSONDecodeError, RecursionError):
                    row = None
                if _forwarded_window(row):
                    yield from _window_rows(row, n)
                    continue
                if isinstance(row, dict):
                    if row.get("_type") == "header":
                        meta = row.get("meta") or {}
                        if not isinstance(meta, dict):
                            raise ValueError("ChatLab 会话信息格式有误")
                        meta.pop("_members", None)
                        continue
                    if row.get("_type") == "member":
                        _member(meta, row)
                        continue
                yield n, row, meta
    elif suffix == ".csv":
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f, strict=True)
            for n, row in enumerate(reader, 2):
                yield n, row, {}
    else:
        raise ValueError("仅支持明文 JSON、JSONL、CSV。无法读取加密数据库或微信备份。")


def adapt(path, n, row, meta, config):
    if not isinstance(row, dict):
        raise TypeError("消息格式错误")
    stamp = timestamp(first(row, "timestamp", "time", "createTime", "时间", "发送时间", "消息时间"))
    chat = first(row, "chat", "conversation", "会话", "群名", "聊天对象") or first(
        meta, "displayName", "name", "nickname", "wxid"
    )
    if not chat:
        raise ValueError("会话缺失")
    if (
        not config["start"] <= stamp[:10] <= config["end"]
        or (config["chats"] and chat not in config["chats"])
        or chat in config["exclude"]
    ):
        return None
    actor = first(row, "senderUsername", "sender_id", "sender", "发送者ID")
    direct = first(row, "senderDisplayName", "groupNickname", "accountName", "发送者", "发言人")
    roster = meta.get("_members", {}).get(actor, "") if not direct else ""
    sender = direct or roster or first(row, "sender") or actor
    recipient = first(row, "recipient", "receiver", "接收者", "接收人")
    body = first(row, "text", "content", "内容", "消息内容")
    subtype = first(row, "type", "类型", "消息类型")
    if subtype.isdigit():
        subtype = TYPES.get(int(subtype), "未知类型 " + subtype)
    subtype = subtype or "文本"
    direction = first(row, "isSend", "is_sender", "是否发送").lower()
    owner = first(meta, "ownerId")
    outgoing = direction in ("1", "true", "是") or bool(actor and actor == owner)
    incoming = direction in ("0", "false", "否") or bool(actor and owner and actor != owner)
    ambiguous = outgoing and incoming
    mode = first(row, "chat_type", "会话类型") or first(meta, "type")
    if outgoing and not ambiguous and not sender:
        sender = "我"
    if not recipient:
        if mode in ("group", "群聊") or (outgoing and not ambiguous):
            recipient = chat
        elif mode in ("private", "私聊") and incoming and not ambiguous:
            recipient = "我"
    msgid = first(row, "platformMessageId", "msg_id", "id", "消息ID", "localId")
    if msgid == "0":
        msgid = ""
    ref = first(row, "replyToMessageId", "reply_to", "引用ID")
    quote = first(row, "quote", "引用内容")
    forwarded = first(row, "forwarded", "转发记录")
    name = first(row, "attachment", "filename", "fileName", "附件", "文件名")
    if not name and subtype in ("文件", "文件消息") and len(body) < 260 and "." in body:
        name = body.removeprefix("[文件]").strip()
    name = PureWindowsPath(name).name if name else ""
    digest = first(row, "sha256", "附件SHA256").lower()
    issues = []
    if meta.get("_forward_window"):
        issues.append("合并转发窗口摘录，标题、发言人及完整性需回原会话核对")
        if meta.get("_mismatch"):
            issues.append("窗口导出标注数与实际条数不一致")
    if roster:
        issues.append("发言人名称取自导出成员表，需核对发言时身份")
    if ambiguous:
        issues.append("消息方向与导出者标识冲突")
    if not sender:
        issues.append("发送者缺失")
    if not recipient:
        issues.append("接收者未提供")
    if not re.fullmatch("[0-9a-f]{64}", digest):
        if digest:
            issues.append("附件哈希无效")
        digest = ""
    if any(t in subtype for t in ("图片", "语音", "文件", "视频")):
        issues.append(
            "附件需另行授权索引，匹配结果请核对" if name or digest else "导出缺少附件定位信息"
        )
    if subtype.startswith("未知") or subtype == "撤回":
        issues.append("原始内容可能缺失")
    if ref:
        body += "\n引用消息 ID " + ref
    if quote:
        body += "\n引用内容 " + quote
    if forwarded:
        body += "\n转发记录 " + forwarded
    if not body.strip():
        issues.append("无正文")
    if len(body) > 32000:
        issues.append("正文仅索引前 32000 字")
    if max(map(len, [chat, sender, recipient, msgid, actor, name, ref, subtype, mode])) > 512:
        raise ValueError("消息标识过长")
    chatid = first(meta, "groupId", "wxid") or first(row, "chat_id") or chat
    if len(chatid) > 512:
        raise ValueError("会话标识过长")
    project = config["project"] or first(row, "project", "项目")[:120]
    payload = [chatid, stamp, sender, actor, recipient, subtype, body, name, digest]
    if roster or ambiguous:
        payload.extend([bool(roster), ambiguous])
    if meta.get("_forward_window"):
        payload.extend(["window", bool(meta.get("_mismatch"))])
    signature = hashlib.sha256(dump(payload).encode()).hexdigest()
    position = "row-" + str(n)
    if meta.get("_forward_window") and meta.get("_line"):
        position += "-" + str(meta["_piece"])
    locator = dump([chatid, msgid or position])
    metadata = {
        "row": n,
        "message_id": msgid,
        "actor": actor,
        "chat_id": chatid,
        "mode": mode,
        "reply_to": ref,
    }
    if meta.get("_forward_window"):
        metadata["forward_window"] = True
        metadata["piece"] = meta.get("_piece")
    return {
        "kind": "chat",
        "stamp": stamp,
        "source": str(path),
        "locator": locator,
        "signature": signature,
        "chat": chat,
        "sender": sender,
        "recipient": recipient,
        "project": project,
        "title": f"{sender or '未知'} · {chat}",
        "body": body[:32000],
        "subtype": subtype,
        "attachment": name,
        "sha": digest,
        "warning": "；".join(issues),
        "meta": dump(metadata),
    }
