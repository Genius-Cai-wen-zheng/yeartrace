"""Local review and retrieval. A model may only create unconfirmed proposals."""

import calendar
import json
import re

from .chats import parse_date
from .db import has_fts, now
from .files import family

STATES = ("待确认", "推测", "冲突", "已确认", "已排除")
FIELDS = ("date", "title", "project", "people", "outcome", "detail", "category", "uncertainty")


def integer(x, lo, hi):
    if type(x) is not int or not lo <= x <= hi:
        raise ValueError(f"整数应在 {lo} 到 {hi} 之间")
    return x


def string(x, limit=120):
    if not isinstance(x, str) or len(x) > limit or "\0" in x:
        raise ValueError(f"请输入不超过 {limit} 字的文本")
    return x.strip()


def scope(year, month=None, day=None):
    integer(year, 1900, 2100)
    if month is None:
        if day is not None:
            raise ValueError("按日筛选需要月份")
        return str(year)
    integer(month, 1, 12)
    prefix = f"{year}-{month:02d}"
    if day is None:
        return prefix
    integer(day, 1, calendar.monthrange(year, month)[1])
    return prefix + f"-{day:02d}"


def like(q):
    return "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def content_match(c, query):
    # FTS narrows candidates for long literal phrases, and LIKE verifies the full string.
    if len(query) >= 3 and has_fts(c):
        if not any(ch in query for ch in "%_"):
            return "e.id IN (SELECT rowid FROM words WHERE content LIKE ?)", ["%" + query + "%"]
        return "e.id IN (SELECT rowid FROM words WHERE content LIKE ? ESCAPE '\\')", [like(query)]
    cols = ["title", "body", "transcript", "chat", "sender", "recipient", "project", "attachment"]
    return "(" + " OR ".join(f"e.{x} LIKE ? ESCAPE '\\'" for x in cols) + ")", [like(query)] * len(cols)


def filters(c, params, *, facts=False, granted=False):
    prefix = scope(params["year"], params.get("month"), params.get("day"))
    col = "e.date" if facts else "e.stamp"
    where = [f"{col}>=? AND {col}<?"]
    args = [prefix, prefix + "~"]
    if granted:
        where.append(
            "EXISTS(SELECT 1 FROM grants g WHERE g.item=e.id AND g.kind=? AND g.version="
            + ("cast(e.revision AS TEXT)" if facts else "e.signature")
            + ")"
        )
        args.append("fact" if facts else "evidence")
    project = string(params.get("project", ""))
    person = string(params.get("person", ""))
    q = string(params.get("query", ""))
    if project:
        where.append("e.project=?")
        args.append(project)
    if facts:
        where.append("e.merged_into IS NULL")
        state = string(params.get("state", ""))
        if state:
            where.append("e.uncertainty=?")
            args.append(state)
        elif not params.get("include_excluded"):
            where.append("e.uncertainty!='已排除'")
        if person:
            where.append("e.people LIKE ? ESCAPE '\\'")
            args.append(like(person))
        if q:
            cols = ("title", "detail", "people", "project", "outcome", "category")
            where.append("(" + " OR ".join(f"e.{x} LIKE ? ESCAPE '\\'" for x in cols) + ")")
            args.extend([like(q)] * len(cols))
    else:
        where.append("e.active=1")
        if params.get("kind"):
            if params["kind"] not in ("chat", "file"):
                raise ValueError("来源类型无效")
            where.append("e.kind=?")
            args.append(params["kind"])
        if params.get("chat"):
            where.append("e.chat=?")
            args.append(string(params["chat"], 512))
        if params.get("gaps"):
            where.append(
                "(e.warning!='' OR e.media_note!='' OR (json_extract(e.meta,'$.media')!='' AND e.transcript=''))"
            )
        if person:
            where.append("(e.sender LIKE ? ESCAPE '\\' OR e.recipient LIKE ? ESCAPE '\\')")
            args.extend([like(person)] * 2)
        if q:
            phrase, values = content_match(c, q)
            where.append(phrase)
            args.extend(values)
    return " AND ".join(where), args


def search(c, params, *, facts=False, granted=False):
    limit = integer(params.get("limit", 20), 1, 100)
    offset = integer(params.get("offset", 0), 0, 10000000)
    where, args = filters(c, params, facts=facts, granted=granted)
    if facts:
        table = "facts"
        fields = "e.*"
        order = "date"
    else:
        table = "evidence"
        fields = """e.id,kind,stamp,chat,sender,recipient,project,title,subtype,attachment,warning,engine,media_note,
        substr(body,1,360) AS body,substr(transcript,1,360) AS transcript,length(body)+length(transcript) AS length,
        json_extract(meta,'$.media') AS media"""
        order = "stamp"
    base = f" FROM {table} e WHERE {where}"
    count = c.execute("SELECT count(*)" + base, args).fetchone()[0]
    rows = [
        dict(x)
        for x in c.execute(
            "SELECT " + fields + base + f" ORDER BY e.{order} DESC,e.id DESC LIMIT ? OFFSET ?",
            [*args, limit, offset],
        )
    ]
    for row in rows:
        if facts:
            row["evidence"] = [
                x[0]
                for x in c.execute(
                    "SELECT evidence FROM proofs WHERE fact=? ORDER BY evidence", (row["id"],)
                )
            ]
        elif params.get("query"):
            q = params["query"]
            if q.lower() not in (row["body"] + row["transcript"]).lower():
                txt = c.execute(
                    "SELECT body||char(10)||transcript FROM evidence WHERE id=?", (row["id"],)
                ).fetchone()[0]
                start = txt.lower().find(q.lower())
                if start >= 0:
                    row["body"] = txt[max(0, start - 100) : start + 200]
    return {"results": rows, "total": count, "offset": offset}


def evidence_ids(c, ids, model=False):
    if not isinstance(ids, list) or len(ids) > (20 if model else 200) or (model and not ids):
        raise ValueError("请检查关联证据数量")
    ids = list(dict.fromkeys(integer(i, 1, 2**53 - 1) for i in ids))
    for ix in ids:
        if model:
            ok = c.execute(
                """SELECT 1 FROM grants g JOIN evidence e ON g.item=e.id
            WHERE g.kind='evidence' AND g.seen=1 AND e.active=1 AND e.signature=g.version AND e.id=?""",
                (ix,),
            ).fetchone()
        else:
            ok = c.execute("SELECT 1 FROM evidence WHERE id=?", (ix,)).fetchone()
        if not ok:
            raise ValueError("存在不可用或未经本次检索的证据 ID")
    return ids


def save_fact(c, data, *, model=False):
    if not c.in_transaction:
        c.execute("BEGIN IMMEDIATE")
    ix = None if model else data.get("id")
    row = {k: string(data.get(k, ""), 1000 if k in ("detail", "outcome") else 120) for k in FIELDS}
    parse_date(row["date"])
    if not row["title"]:
        raise ValueError("请输入事项标题")
    row["category"] = row["category"] or "工作"
    row["uncertainty"] = row["uncertainty"] or "待确认"
    if row["uncertainty"] not in (STATES[:3] if model else STATES):
        raise ValueError("不支持该事项状态")
    ids = evidence_ids(c, data.get("evidence", []), model)
    if ix is not None:
        integer(ix, 1, 2**53 - 1)
        revision = integer(data.get("revision"), 1, 2**53 - 1)
        changed = c.execute(
            "UPDATE facts SET "
            + ",".join(k + "=?" for k in FIELDS)
            + ", revision=revision+1 WHERE id=? AND revision=? AND merged_into IS NULL",
            [*row.values(), ix, revision],
        ).rowcount
        if not changed:
            raise ValueError("事项已变更，请刷新重试")
        c.execute("DELETE FROM proofs WHERE fact=?", (ix,))
        c.execute("UPDATE grants SET version='' WHERE kind='fact' AND item=?", (ix,))
    else:
        if model:
            # Idempotent retries, including after a user has dismissed a proposal.
            existing = c.execute(
                "SELECT id FROM facts WHERE date=? AND title=? AND project=? AND origin IN ('WorkBuddy','MCP Agent')",
                (row["date"], row["title"], row["project"]),
            ).fetchall()
            for x in existing:
                old = {p[0] for p in c.execute("SELECT evidence FROM proofs WHERE fact=?", (x[0],))}
                if old == set(ids):
                    return {"duplicate": True}
        ix = c.execute(
            f"INSERT INTO facts({','.join(FIELDS)},origin,created) VALUES(?,?,?,?,?,?,?,?,?,?)",
            [*row.values(), "MCP Agent" if model else "本人", now()],
        ).lastrowid
    c.executemany("INSERT INTO proofs VALUES(?,?)", [(ix, j) for j in ids])
    return {"id": ix, "uncertainty": row["uncertainty"]}


def merge(c, into, other):
    if into == other:
        raise ValueError("需选择不同事项")
    c.execute("BEGIN IMMEDIATE")
    rows = []
    for ix in (into, other):
        r = c.execute(
            "SELECT * FROM facts WHERE id=? AND merged_into IS NULL", (integer(ix, 1, 2**53 - 1),)
        ).fetchone()
        if not r:
            raise ValueError("事项已被合并或不存在")
        rows.append(r)
    a, b = rows
    if a["date"][:4] != b["date"][:4]:
        raise ValueError("只能合并同年度事项")
    c.execute("INSERT OR IGNORE INTO proofs SELECT ?,evidence FROM proofs WHERE fact=?", (into, other))
    if c.execute("SELECT count(*) FROM proofs WHERE fact=?", (into,)).fetchone()[0] > 200:
        raise ValueError("合并后超过 200 条证据，请拆分事项")
    c.execute("UPDATE facts SET merged_into=?,revision=revision+1 WHERE id=?", (into, other))
    # Keep the original row intact and available for inspection.
    c.execute("UPDATE facts SET uncertainty='待确认', revision=revision+1 WHERE id=?", (into,))
    c.execute("UPDATE grants SET version='' WHERE kind='fact' AND item IN (?,?)", (into, other))
    return {"id": into}


def overview(c, year):
    prefix = scope(year)
    args = (prefix, prefix + "~")
    projects = set()
    chats = []
    counts = {"chat": 0, "file": 0, "gaps": 0, "media": 0, "duplicates": 0}
    months = [{"month": i, "chat": 0, "file": 0, "facts": 0, "confirmed": 0} for i in range(1, 13)]
    for r in c.execute(
        """SELECT kind,substr(stamp,6,2),count(*),sum(warning!='' OR media_note!=''),
        sum(ifnull(json_extract(meta,'$.media')!='' AND transcript='',0))
        FROM evidence WHERE active=1 AND stamp>=? AND stamp<? GROUP BY 1,2""",
        args,
    ):
        counts[r[0]] += r[2]
        months[int(r[1]) - 1][r[0]] = r[2]
        counts["gaps"] += r[3]
        counts["media"] += r[4]
    counts["duplicates"] = c.execute(
        """SELECT count(*)-count(distinct sha) FROM evidence WHERE active=1 AND stamp>=? AND stamp<? AND kind='file' AND sha!=''""",
        args,
    ).fetchone()[0]
    counts.update({k: 0 for k in STATES})
    categories = []
    for r in c.execute(
        "SELECT substr(date,6,2),uncertainty,count(*) FROM facts WHERE date>=? AND date<? AND merged_into IS NULL GROUP BY 1,2",
        args,
    ):
        counts[r[1]] += r[2]
        if r[1] != "已排除":
            months[int(r[0]) - 1]["facts"] += r[2]
        if r[1] == "已确认":
            months[int(r[0]) - 1]["confirmed"] += r[2]
    for r in c.execute(
        """SELECT project,count(*),sum(uncertainty='已确认'),max(date)
                FROM facts WHERE date>=? AND date<? AND merged_into IS NULL AND uncertainty!='已排除'
                GROUP BY project ORDER BY count(*) DESC""",
        args,
    ):
        if r[0]:
            projects.add(r[0])
        categories.append({"project": r[0], "count": r[1], "confirmed": r[2], "last": r[3]})
    projects.update(
        r[0]
        for r in c.execute(
            "SELECT DISTINCT project FROM evidence WHERE active=1 AND stamp>=? AND stamp<? AND project!='' LIMIT 500",
            args,
        )
    )
    chats = [
        r[0]
        for r in c.execute(
            "SELECT DISTINCT chat FROM evidence WHERE active=1 AND stamp>=? AND stamp<? AND chat!='' ORDER BY chat LIMIT 500",
            args,
        )
    ]
    years = [
        int(r[0])
        for r in c.execute(
            "SELECT substr(stamp,1,4) FROM evidence WHERE active=1 UNION SELECT substr(date,1,4) FROM facts ORDER BY 1 DESC"
        )
    ]
    return {
        "counts": counts,
        "months": months,
        "projects": sorted(projects),
        "chats": chats,
        "years": years,
        "groups": categories,
    }


def related(c, base):
    """Explain each link. Weak temporal/project signals are never proof of delivery."""
    matches = {}

    def add(sql, args, reason, weight):
        for row in c.execute(
            "SELECT id,title,stamp,kind FROM evidence e WHERE active=1 AND id!=? AND "
            + sql
            + " LIMIT 15",
            [base["id"], *args],
        ):
            obj = matches.setdefault(row["id"], dict(row, reasons=[], score=0))
            if reason not in obj["reasons"]:
                obj["reasons"].append(reason)
                obj["score"] += weight

    if base["sha"]:
        add("sha=?", [base["sha"]], "SHA-256 相同", 100)
    meta = json.loads(base["meta"])
    name = base["attachment"] if base["kind"] == "chat" else base["title"]
    if name:
        add("(title=? COLLATE NOCASE OR attachment=? COLLATE NOCASE)", [name, name], "文件名相同", 45)
        fam = family(name)
        if len(fam) >= 2:
            add("json_extract(meta,'$.family')=?", [fam], "可能为同一文件的不同版本", 22)
        if base["kind"] == "file":
            sql, args = content_match(c, name)
            add("kind='chat' AND " + sql, args, "聊天提到文件名", 40)
    if base["kind"] == "chat":
        add(
            "stamp=? AND kind='chat' AND signature=? AND source!=?",
            [base["stamp"], base["signature"], base["source"]],
            "疑似重复导出，请核对原消息",
            80,
        )
        if meta.get("reply_to"):
            add(
                "source=? AND chat=? AND json_extract(meta,'$.message_id')=? AND json_extract(meta,'$.chat_id') IS ?",
                [base["source"], base["chat"], meta["reply_to"], meta.get("chat_id")],
                "引用目标",
                90,
            )
        if meta.get("message_id"):
            add(
                "source=? AND chat=? AND json_extract(meta,'$.reply_to')=? AND json_extract(meta,'$.chat_id') IS ?",
                [base["source"], base["chat"], meta["message_id"], meta.get("chat_id")],
                "回复此消息",
                90,
            )
        for token in re.findall(
            r"[\w.-]{2,80}\.(?:docx?|pptx?|xlsx?|pdf|csv|md|txt|png|jpg)\b", base["body"], re.IGNORECASE
        )[:5]:
            add("kind='file' AND title=? COLLATE NOCASE", [token], "正文提到文件名", 40)
    if base["project"]:
        add("project=? AND kind!=?", [base["project"], base["kind"]], "同项目", 9)
    # Bounded lexical overlap, no semantic inference.
    pieces = re.findall(
        r"[A-Za-z0-9_-]{4,30}|[\u4e00-\u9fff]{4,10}", base["body"][:500] + base["transcript"][:500]
    )
    for token in list(dict.fromkeys(pieces))[:3]:
        sql, args = content_match(c, token[:5])
        add("kind!=? AND " + sql, [base["kind"], *args], "内容重合 · " + token[:5], 12)
    add(
        "stamp>=? AND stamp<? AND kind!=?",
        [base["stamp"][:10], base["stamp"][:10] + "~", base["kind"]],
        "同日线索（修改时间不代表工作时间）",
        1,
    )
    return sorted(matches.values(), key=lambda x: -x["score"])[:16]


def detail(c, ix):
    r = c.execute("SELECT * FROM evidence WHERE id=?", (integer(ix, 1, 2**53 - 1),)).fetchone()
    if not r:
        raise ValueError("找不到该条证据")
    obj = dict(r)
    obj["related"] = related(c, r)
    obj["meta"] = json.loads(r["meta"])
    return obj


def export(c, year):
    scope(year)
    results = []
    for r in c.execute(
        "SELECT * FROM facts WHERE date LIKE ? AND merged_into IS NULL AND uncertainty='已确认' ORDER BY date,id",
        (f"{year}-%",),
    ):
        row = dict(r)
        row["proofs"] = [
            dict(e)
            for e in c.execute(
                """SELECT id,kind,stamp,title,sha,active,warning,media_note
                FROM evidence JOIN proofs p ON evidence.id=p.evidence WHERE fact=?""",
                (row["id"],),
            )
        ]
        results.append(row)
    return {
        "format": "yeartrace/1",
        "year": year,
        "timezone": "UTC+08:00",
        "facts": results,
        "note": "仅本人确认事项。证据 ID 对应本机资料库。文件时间是修改时间，不代表实际工作日期。",
    }


def project_view(c, year, project, offset=0):
    """Show evidence-backed statements, not a fabricated percentage complete."""
    where, args = filters(c, {"year": year}, facts=True)
    where += " AND e.project=?"
    args.append(string(project))
    base = " FROM facts e WHERE " + where
    size = c.execute("SELECT count(*)" + base, args).fetchone()[0]
    latest = c.execute(
        "SELECT *" + base + " AND uncertainty='已确认' ORDER BY date DESC,id DESC LIMIT 1", args
    ).fetchone()
    milestones = c.execute(
        "SELECT id,date,title,category,uncertainty"
        + base
        + " AND category IN ('里程碑','交付','汇报','成果','验收') ORDER BY date DESC,id DESC LIMIT 30",
        args,
    )
    questions = c.execute(
        "SELECT id,date,title,uncertainty"
        + base
        + " AND uncertainty!='已确认' ORDER BY date DESC,id DESC LIMIT 15",
        args,
    )
    people = c.execute(
        "SELECT DISTINCT people" + base + " AND people!='' AND uncertainty='已确认' LIMIT 40", args
    )
    rows = [
        dict(x)
        for x in c.execute(
            "SELECT *" + base + " ORDER BY date DESC,id DESC LIMIT 15 OFFSET ?",
            [*args, integer(offset, 0, 10000000)],
        )
    ]
    for row in rows:
        row["evidence"] = [
            r[0] for r in c.execute("SELECT evidence FROM proofs WHERE fact=?", (row["id"],))
        ]
    return {
        "total": size,
        "results": rows,
        "latest": dict(latest) if latest else None,
        "milestones": [dict(x) for x in milestones],
        "questions": [dict(x) for x in questions],
        "people": list(
            dict.fromkeys(
                name.strip() for x in people for name in re.split(r"[、，,；;\n]", x[0]) if name.strip()
            )
        ),
    }
