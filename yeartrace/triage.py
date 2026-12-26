"""Read-only grouping of selected chats. Directory grants contain sanitized snapshots only."""

from __future__ import annotations

import re
from collections import Counter

from . import review

KIND = {"group": "群聊", "private": "私聊", "unknown": "类型待核"}
WORK = re.compile(
    r"工作|项目|研发|团队|运营|例会|交付|小组|协作|对接|专班|办公|客户|产品|投标|项目部|公司|办公室|评审|财务|行政|设计|人事|汇报|值班|进度"
)
LEAD = re.compile(
    r"老板|领导|主管|经理|总监|主任|院长|部长|科长|董事|上级|总裁|[^一共汇合]总(?:$|[（(\s])"
)
PRIVATE = re.compile(r"家人|家族|亲友|家庭|家长|爸妈|同学|健身|球友|团购|拼单|吃喝|游戏|邻居|业主|兴趣")
SIGNAL = re.compile(r"汇报|评审|验收|交付|会议|项目|方案|需求|截止|进度|排期|里程碑|上线|试点|请审批")
MAX_GROUPS = 10000


def key(alias):
    ident = f"coalesce(nullif(json_extract({alias}.meta,'$.chat_id'),''),{alias}.chat)"
    mode = f"""CASE json_extract({alias}.meta,'$.mode') WHEN 'group' THEN 'group'
            WHEN '群聊' THEN 'group' WHEN 'private' THEN 'private' WHEN '私聊' THEN 'private'
            ELSE 'unknown' END"""
    # An identifier in one export is not evidence of a shared account in another.
    return f"{alias}.chat,{ident},{mode},{alias}.source"


def codes(items):
    if not isinstance(items, list) or len(items) > 100:
        raise ValueError("请一次指定不超过 100 个会话")
    if any(not isinstance(x, str) or not re.fullmatch(r"C[1-9][0-9]{0,15}", x) for x in items):
        raise ValueError("会话编号格式应为 C 加数字，请回到会话筛选核对")
    return list(dict.fromkeys(items))


def _annual_anchor(alias):
    # A month or project filter must never change the ID that the owner selected.
    return f"""(SELECT min(y.id) FROM evidence y
      WHERE y.active=1 AND y.kind='chat' AND y.stamp>=? AND y.stamp<?
      AND y.chat={alias}.chat AND ({key("y")})=({key(alias)}))"""


def restrict(c, selected, year):
    refs = [int(x[1:]) for x in codes(selected)]
    if not refs:
        raise ValueError("请指定会话")
    placeholders = ",".join("?" for _ in refs)
    anchor = f" FROM evidence a WHERE a.active=1 AND a.kind='chat' AND a.id IN ({placeholders}) AND a.stamp>=? AND a.stamp<?"
    anchor += " AND a.id=" + _annual_anchor("a")
    args = [*refs, str(year), str(year) + "~", str(year), str(year) + "~"]
    if c.execute("SELECT count(*)" + anchor, args).fetchone()[0] != len(refs):
        raise ValueError("编号不是该年度的活动会话，请重新选择")
    return f" AND e.kind='chat' AND ({key('e')}) IN (SELECT {key('a')}" + anchor + ")", args


def rows(c, cfg, *, local=False):
    f = dict(cfg["filters"], kind="chat")
    where, args = review.filters(c, f)
    if f.get("channels"):
        clause, extra = restrict(c, f["channels"], cfg["year"])
        where += clause
        args += extra
    fields = key("e")
    # Only aggregate metadata. The optional sample is from one selected message,
    # not a randomized scan that could leak additional text on each MCP call.
    ref = "min(e.id)"
    if any(f.get(k) for k in ("month", "day", "project", "person", "query")):
        ref = _annual_anchor("e")
        args = [str(cfg["year"]), str(cfg["year"]) + "~", *args]
    sql = f"""SELECT {ref},{fields},count(*),min(e.stamp),max(e.stamp),
         group_concat(distinct substr(e.stamp,6,2)),
         sum(e.warning!='' OR e.media_note!=''),sum(e.attachment!=''),
         max(e.stamp||printf('%020d',e.id))
         FROM evidence e WHERE {where} GROUP BY {fields} LIMIT {MAX_GROUPS + 1}"""
    raw = c.execute(sql, args).fetchall()
    if len(raw) > MAX_GROUPS:
        raise ValueError("匹配会话超过一万个，请先按月或项目缩小范围")
    kind = cfg.get("catalog_kind", "")
    if kind and kind not in KIND:
        raise ValueError("未支持的会话类型")
    from .bridge import redact

    result = []
    for ref, title, _, mode, _source, count, begin, end, months, gaps, mentions, last in raw:
        if kind and kind != mode:
            continue
        safe = redact(title, cfg)
        tier, signals = 3, []
        if PRIVATE.search(safe):
            tier = 5
            signals.append("可能涉及私人内容")
        elif LEAD.search(safe):
            tier = 1
            signals.append("名称有主管或汇报对象线索")
        elif WORK.search(safe):
            tier = 0 if mode == "group" else 2
            signals.append("名称有工作线索")
        elif mode == "private":
            tier = 4
        if any(t.casefold() in safe.casefold() for t in cfg.get("priority", [])):
            tier = -1
            signals.insert(0, "本人指定优先")
        item = {
            "code": "C" + str(ref),
            "kind": mode,
            "messages": count,
            "months": sorted(int(m) for m in months.split(",")),
            "warnings": gaps,
            "attachment_mentions": mentions,
            "signals": signals,
        }
        if cfg.get("names") or local:
            item["name"] = title if local else safe[:96]
        if local:
            item.update(first=begin, last=end)
        if cfg.get("samples"):
            text = c.execute("SELECT body FROM evidence WHERE id=?", (int(last[-20:]),)).fetchone()[0]
            sample = redact(text, cfg)[:80]
            item["sample"] = sample
            if SIGNAL.search(sample):
                signals.append("末条摘录有工作词")
                if tier != 5:
                    tier = min(2, tier)
        result.append((tier, -count, ref, item))
    return [r[-1] for r in sorted(result)]


def local_page(c, params):
    filters = {k: params[k] for k in ("year", "month", "project") if k in params}
    year = review.integer(params.get("year"), 1900, 2100)
    preferences = params.get("priority", [])
    if not isinstance(preferences, list) or len(preferences) > 30:
        raise ValueError("最多 30 个优先称谓、项目名或会话关键词")
    cfg = {
        "filters": filters,
        "year": year,
        "priority": [review.string(t, 48) for t in preferences if review.string(t, 48)],
        "samples": params.get("samples") is True,
    }
    records = rows(c, cfg, local=True)
    counts = Counter(x["kind"] for x in records)
    active = sorted({m for r in records for m in r["months"]})
    name = review.string(params.get("query", "")).casefold()
    kind = params.get("kind", "")
    if kind and kind not in KIND:
        raise ValueError("请选择有效会话分类")
    matches = [
        r
        for r in records
        if (not kind or r["kind"] == kind)
        and (name in r["name"].casefold() or name == r["code"].casefold())
    ]
    offset = review.integer(params.get("offset", 0), 0, 10000000)
    return {
        "total": len(matches),
        "counts": dict(counts),
        "messages": sum(r["messages"] for r in records),
        "months": active,
        "groups": len(records),
        "results": matches[offset : offset + 20],
    }
