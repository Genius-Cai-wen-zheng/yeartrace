"""Read an explicitly selected, closed, plaintext derived message index.

This adapter never locates accounts or opens source applications. It uses only
fixed queries against ordinary tables, without attaching the optional transcript
snapshot. Every identity-sensitive lookup is scoped to the same source.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import sqlite3
import stat
from pathlib import Path, PureWindowsPath

_INVALID = "不是受支持的好记信明文静态副本。请核对来源、版本和文件完整性。"
_CLOSED = "副本仍有 WAL、共享内存或回滚日志。请从来源应用重新生成完整的关闭副本，不要删除日志。"
_CHANGED = "好记信副本在读取期间发生变化，请重新选择关闭的完整副本。"
_MISMATCH = "识别结果没有与此条消息精确匹配，未导入识别文字"
_COLUMNS = {
    "meta": ("name", "value"),
    "chat": ("id", "ext name is_group"),
    "person": ("id", "ext name"),
    "member": ("chat person", "name"),
    "place": ("id", "name chat"),
    "message": ("id", "place local chat ts sender server kind flags text more"),
    "media": ("message", "kind input file_hash"),
    "wechat_parse": ("message", "pending suspect incomplete fallback"),
    "recognition": ("place local kind input", "ts server file_hash raw_text correction engine"),
}
_INDEX = ("meta", "chat", "person", "member", "place", "message", "media")
_NUMERIC = frozenset(
    [
        "id",
        "chat",
        "person",
        "is_group",
        "local",
        "ts",
        "sender",
        "server",
        "flags",
        "message",
        "pending",
        "suspect",
        "incomplete",
        "fallback",
    ]
)


def _affinity(table, field):
    if field in ("input", "file_hash"):
        return "BLOB"
    if field in _NUMERIC or (table == "message" and field == "place"):
        return "INTEGER"
    return "TEXT"


_TYPES = {
    "text": "文本",
    "image": "图片",
    "voice": "语音",
    "video": "视频",
    "file": "文件",
    "emoji": "表情",
    "sticker": "表情",
    "link": "链接",
    "location": "位置",
    "quote": "引用",
    "forward": "转发",
    "forwarded": "转发",
    "contact": "名片",
    "system": "系统",
    "retracted": "撤回",
}
_MESSAGE = """
    SELECT msg.id, msg.local, msg.ts, msg.chat, msg.server, msg.kind, msg.flags,
           room.ext AS room_id, room.name AS room_name, room.is_group,
           site.name AS location, site.chat AS location_room,
           author.ext AS author_id, author.name AS contact, nick.name AS nickname,
           CASE WHEN msg.flags BETWEEN 0 AND 7 THEN msg.text END AS body,
           CASE WHEN msg.flags BETWEEN 0 AND 7 THEN msg.more END AS extra
           {parse_fields}
      FROM main.message AS msg
      LEFT JOIN main.chat AS room ON room.id = msg.chat
      LEFT JOIN main.place AS site ON site.id = msg.place
      LEFT JOIN main.person AS author ON author.id = msg.sender
      LEFT JOIN main.member AS nick ON nick.person = msg.sender AND nick.chat = msg.chat
      {parse_table}
     ORDER BY msg.id
"""
_PARSE_FIELDS = ", parsed.pending, parsed.suspect, parsed.incomplete, parsed.fallback"
_PARSE_TABLE = "LEFT JOIN main.wechat_parse AS parsed ON parsed.message = msg.id"


def _stamp(path: Path):
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0)
        & (stat.FILE_ATTRIBUTE_REPARSE_POINT | stat.FILE_ATTRIBUTE_OFFLINE)
    ):
        raise ValueError("仅支持本机普通文件，不支持链接或脱机占位文件。")
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            path.with_name(path.name + suffix).lstat()
        except FileNotFoundError:
            continue
        raise ValueError(_CLOSED)
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _check_path(value):
    if not isinstance(value, (Path, str)) or not value:
        raise ValueError("请明确选择本机 .sqlite 静态副本。")
    path = Path(value)
    if (
        not path.is_absolute()
        or path.suffix.lower() != ".sqlite"
        or str(value).startswith(("//", "\\\\"))
        or ".." in path.parts
        or (os.name == "nt" and ":" in str(path)[2:])
    ):
        raise ValueError("请明确选择本机 .sqlite 静态副本。")
    if os.name == "nt":
        # Check mapped drives before opening a file. A drive letter alone is
        # not evidence of a local filesystem.
        from .protection import _local_path

        _local_path(path)
    for parent in reversed(path.parents):
        info = parent.lstat()
        if (
            not stat.S_ISDIR(info.st_mode)
            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError("副本不能位于链接或联接目录内。")
    return path


def _lock_down(c):
    c.setlimit(sqlite3.SQLITE_LIMIT_ATTACHED, 0)
    c.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 8 * 1024 * 1024)
    for option, value in (
        ("DEFENSIVE", True),
        ("ENABLE_LOAD_EXTENSION", False),
        ("ENABLE_TRIGGER", False),
        ("ENABLE_VIEW", False),
        ("TRUSTED_SCHEMA", False),
    ):
        code = getattr(sqlite3, "SQLITE_DBCONFIG_" + option, None)
        if code is not None and hasattr(c, "setconfig"):
            c.setconfig(code, value)
    c.execute("PRAGMA trusted_schema=OFF")
    c.execute("PRAGMA temp_store=MEMORY")
    c.execute("PRAGMA cache_size=-2048")
    c.execute("PRAGMA mmap_size=0")
    c.execute("PRAGMA query_only=ON")


def _allow_tables(c, names):
    # Views, virtual/generated columns and non-unique joins cannot stand in
    # for stored records. All queried identifiers below are module constants.
    if c.execute("SELECT 1 FROM main.sqlite_schema WHERE type='view' LIMIT 1").fetchone():
        raise ValueError(_INVALID)
    for name in names:
        schema = c.execute(
            "SELECT sql FROM main.sqlite_schema WHERE name=? AND type='table'", (name,)
        ).fetchone()
        if not schema or not re.match(r"^CREATE\s+TABLE\s+", schema[0] or "", re.IGNORECASE):
            raise ValueError(_INVALID)
        info = c.execute(f'PRAGMA main.table_xinfo("{name}")').fetchall()
        key, fields = _COLUMNS[name]
        required = set(key.split() + fields.split())
        primary = [col["name"] for col in sorted(info, key=lambda x: x["pk"]) if col["pk"]]
        if (
            primary != key.split()
            or not required.issubset(col["name"] for col in info)
            or any(col["hidden"] for col in info)
            or any(
                col["type"].upper() != _affinity(name, col["name"])
                for col in info
                if col["name"] in required
            )
        ):
            raise ValueError(_INVALID)

    def authorize(action, obj, column, database, owner):
        if not owner and (
            action == sqlite3.SQLITE_SELECT
            or (action == sqlite3.SQLITE_READ and database == "main" and obj in names)
            or (action == sqlite3.SQLITE_FUNCTION and column in ("count", "typeof"))
        ):
            return sqlite3.SQLITE_OK
        return sqlite3.SQLITE_DENY

    c.set_authorizer(authorize)


def _ambiguous_ids(c):
    # These natural keys are unique in the supported format. Refuse ambiguous
    # bindings even if a copy discarded its original indexes and constraints.
    for table, key in (
        ("message", "place,local"),
        ("place", "name"),
        ("chat", "ext"),
        ("person", "ext"),
    ):
        if c.execute(f"SELECT 1 FROM main.{table} GROUP BY {key} HAVING count(*)>1 LIMIT 1").fetchone():
            raise ValueError("来源或消息编号存在歧义，无法可靠区分会话、发言人与识别材料。")
    duplicates = {
        tuple(row)
        for row in c.execute(
            """SELECT chat, server FROM main.message
                WHERE typeof(chat)='integer' AND typeof(server)='integer' AND server>0
                GROUP BY chat,server HAVING count(*)>1 LIMIT 4097"""
        )
    }
    if len(duplicates) > 4096:
        raise ValueError("来源含过多重复消息编号，请检查副本。")
    return duplicates


@contextlib.contextmanager
def _open(value, *, auxiliary):
    path = _check_path(value)
    before = _stamp(path)
    with path.open("rb") as stream:
        if stream.read(16) != b"SQLite format 3\0":
            raise ValueError(
                "仅接受好记信整理后的 SQLite 明文副本。不能读取受保护的数据库、微信原库或备份。"
            )
    uri = path.as_uri() + "?mode=ro&immutable=1"
    with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=0, isolation_level=None)) as c:
        _lock_down(c)
        c.row_factory = sqlite3.Row
        version = c.execute("PRAGMA main.user_version").fetchone()[0]
        if version not in ((2,) if auxiliary else (3, 4)):
            raise ValueError("需要好记信消息索引 V3 或 V4，单独指定的识别副本必须为 V2。")
        names = ("meta", "recognition") if auxiliary else _INDEX
        _allow_tables(c, names + (("wechat_parse",) if version == 4 else ()))
        record = c.execute(
            "SELECT value FROM main.meta WHERE name='key_prefix' COLLATE BINARY"
        ).fetchone()
        prefix = record[0] if record else None
        if not isinstance(prefix, str) or not re.fullmatch(r"wx\.[^\s\x00-\x1f]{1,508}", prefix):
            raise ValueError("仅接受来源明确的微信明文整理副本，未匹配到支持的来源标记。")

        def check():
            if _stamp(path) != before:
                raise ValueError(_CHANGED)

        check()
        yield c, version, prefix, check


def _label(value, limit=512):
    if isinstance(value, str) and len(value) <= limit and "\0" not in value:
        return value.strip()
    return ""


def _recognition(c, aux, message, notes):
    if aux is None:
        notes.append("未选择识别副本，无已保存的识别文字")
        return "", ""
    material = c.execute(
        "SELECT kind,input,file_hash FROM main.media WHERE message=?", (message["id"],)
    ).fetchone()
    if (
        not material
        or material["kind"] != message["kind"]
        or not isinstance(material["input"], bytes)
        or not 0 < len(material["input"]) <= 4096
    ):
        notes.append(_MISMATCH)
        return "", ""
    item = aux.execute(
        """SELECT ts,server,file_hash,raw_text,correction,engine FROM main.recognition
            WHERE place=? COLLATE BINARY AND local=? AND kind=? COLLATE BINARY AND input=?""",
        (message["location"], message["local"], message["kind"], material["input"]),
    ).fetchone()
    if (
        not item
        or item["ts"] != message["ts"]
        or item["server"] != message["server"]
        or (
            material["file_hash"] is not None
            and item["file_hash"] is not None
            and material["file_hash"] != item["file_hash"]
        )
    ):
        notes.append(_MISMATCH)
        return "", ""
    corrected = item["correction"] is not None
    text = item["correction"] if corrected else item["raw_text"]
    if not isinstance(text, str) or not text.strip() or "\0" in text:
        notes.append("匹配的识别文字为空或不可读")
        return "", ""
    if len(text) > 32000:
        notes.append("识别文字仅保留前 32000 字")
    engine = _label(item["engine"], 100) or "引擎未知"
    return text[:32000].strip(), f"好记信 · {engine}" + ("（已修订）" if corrected else "")


def _extra(raw):
    if raw is None or raw == "":
        return {}
    if isinstance(raw, str) and len(raw) <= 256 * 1024:
        try:
            obj = json.loads(raw)
            if isinstance(obj, dict):
                return obj
        except (ValueError, RecursionError):
            pass
    return None


def _hidden(message, flags, actor, extra, body, version):
    reasons = []
    if not 0 <= flags <= 127:
        reasons.append("消息状态未知")
    recall = message["kind"] == "system" and any(
        phrase in body.casefold() for phrase in ("撤回", "收回了一條訊息", "recalled a message")
    )
    if flags & 8 or message["kind"] == "retracted" or recall or (extra and extra.get("recalled")):
        reasons.append("消息已撤回")
    if flags & 16 or (extra and extra.get("gone")):
        reasons.append("来源已失效")
    if flags & 32:
        reasons.append("来源待核实")
    if flags & 64 or not actor or actor != message["author_id"]:
        reasons.append("发言人身份未核实")
    if not _label(message["location"]) or message["location_room"] != message["chat"]:
        reasons.append("来源与会话不一致")
    if version == 4 and (message["pending"] or message["suspect"]):
        reasons.append("消息解析待核实")
    if extra is None:
        reasons.append("扩展字段无法核实")
    return reasons


def _adapt(c, aux, item, version, ambiguous):
    room = _label(item["room_id"])
    group = item["is_group"]
    flags = item["flags"]
    if (
        not room
        or room != item["room_id"]
        or group not in (0, 1)
        or any(type(item[x]) is not int for x in ("id", "local", "ts", "server", "flags"))
        or item["local"] < 0
    ):
        return None
    actor = _label(item["author_id"])
    own = bool(flags & 1)
    sender = "我" if own else _label(item["nickname"]) or _label(item["contact"]) or actor
    extra = _extra(item["extra"])
    body = item["body"] if isinstance(item["body"], str) else ""
    reasons = _hidden(item, flags, actor, extra, body, version)
    server = item["server"]
    duplicate = (item["chat"], server) in ambiguous
    row = {
        "timestamp": item["ts"],
        "chat": _label(item["room_name"]) or room,
        "chat_id": room,
        "chat_type": "group" if group else "private",
        "type": _TYPES.get(item["kind"], "未知类型"),
        "platformMessageId": str(server) if server > 0 and not duplicate else f"snapshot-{item['id']}",
        "text": "",
        "snapshot_text": "",
        "snapshot_engine": "",
        "snapshot_note": "",
    }
    if reasons:
        if "消息已撤回" in reasons:
            row["type"] = "撤回"
        row["snapshot_note"] = "；".join([*reasons, "原文、引用与识别文字已省略"])
        return row
    notes = []
    row.update(senderUsername=actor, senderDisplayName=sender, isSend=int(own), text=body[:32001])
    if duplicate:
        notes.append("同一会话存在重复消息编号，已按本地记录区分")
    if not isinstance(item["body"], str):
        notes.append("正文格式无法识别")
    if version == 4 and (item["incomplete"] or item["fallback"]):
        notes.append("来源仅部分解析，内容需核对")
    if name := _label(extra.get("file_name")):
        row["attachment"] = PureWindowsPath(name).name
    # Never reintroduce a withdrawn, unselected or out-of-scope message by
    # copying its inline quotation from another row.
    ref = str(extra.get("quote_server", ""))
    if re.fullmatch("[1-9][0-9]{0,18}", ref) and (item["chat"], int(ref)) not in ambiguous:
        row["replyToMessageId"] = ref
    elif ref or extra.get("quote") or extra.get("reply_key"):
        notes.append("引用目标不明确，未导入被引用原文")
    if item["kind"] in ("voice", "image"):
        row["snapshot_text"], row["snapshot_engine"] = _recognition(c, aux, item, notes)
    row["snapshot_note"] = "；".join(notes)
    return row


@contextlib.contextmanager
def _snapshots(path, recognition):
    try:
        with contextlib.ExitStack() as resources:
            c, version, prefix, check = resources.enter_context(_open(path, auxiliary=False))
            aux = None
            checks = [check]
            if recognition is not None:
                aux, _, other, check_aux = resources.enter_context(_open(recognition, auxiliary=True))
                if prefix != other:
                    raise ValueError("识别副本与消息来源不一致，不能跨来源合并。")
                checks.append(check_aux)

            def verify():
                for callback in checks:
                    callback()

            yield c, aux, version, verify
            verify()
    except (sqlite3.Error, OSError, UnicodeError):
        raise ValueError(_INVALID) from None


def count(path: Path, recognition: Path | None = None) -> int:
    """Count source rows, not valid or in-scope messages. Never load body fields."""
    with _snapshots(path, recognition) as (c, _, _, _):
        return c.execute("SELECT count(*) FROM main.message").fetchone()[0]


def records(path: Path, recognition: Path | None = None, *, verify_every: int = 1, skip: int = 0):
    """Yield (stable source row id, generic message or None, session metadata).

    A transactional caller can align checks to its commits, at most 200 records
    apart. Stop or roll back uncommitted work on any exception. Standalone use
    checks the complete pair and its journal state before every record.
    """
    if (
        type(verify_every) is not int
        or not 1 <= verify_every <= 200
        or type(skip) is not int
        or not 0 <= skip < 2**63
    ):
        raise ValueError("静态副本读取位置或校验间隔无效。")
    with _snapshots(path, recognition) as (c, aux, version, check):
        expected = c.execute("SELECT count(*) FROM main.message").fetchone()[0]
        if skip > expected:
            raise ValueError(_CHANGED)
        ambiguous = _ambiguous_ids(c)
        sql = _MESSAGE.format(
            parse_fields=_PARSE_FIELDS if version == 4 else "",
            parse_table=_PARSE_TABLE if version == 4 else "",
        )
        check()
        query = c.execute(sql + " LIMIT -1 OFFSET ?", (skip,))
        previous, position = 0, skip
        for position, item in enumerate(query, skip + 1):
            if type(item["id"]) is not int or item["id"] <= previous or position > expected:
                raise ValueError("消息与会话、成员或解析表不是一一对应，已停止导入。")
            previous = item["id"]
            row = _adapt(c, aux, item, version, ambiguous)
            if position % verify_every == 0:
                check()
            yield item["id"], row, {}
        if position != expected:
            raise ValueError(_CHANGED)
