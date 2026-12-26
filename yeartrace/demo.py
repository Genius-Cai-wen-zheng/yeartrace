"""A reproducible, isolated synthetic year. Never mix demo rows with user data."""

import hashlib

from . import review
from .db import connect, dump, get, put, save_evidence

YEAR = 2025
ROWS = [
    (
        "01-09",
        "明确服务台改版目标",
        "服务台改版",
        "需求",
        "宋清",
        "先梳理一线同事常见问题，按场景归类。",
        "形成问题清单",
        "已确认",
    ),
    (
        "02-21",
        "完成首批知识库目录",
        "知识库",
        "交付",
        "田蕾",
        "目录的第一版我放在共享盘了，请各组补充案例。",
        "提交目录初稿",
        "已确认",
    ),
    (
        "03-13",
        "组织跨组需求评审",
        "服务台改版",
        "会议",
        "宋清、田蕾",
        "评审结论已发，搜索和工单分流排在第一期。",
        "确认一期范围",
        "已确认",
    ),
    (
        "04-18",
        "核对季度运营数据",
        "运营分析",
        "汇报",
        "周言",
        "周经理，季度数据表已更新，两个缺失值已标注。",
        "向周言提交季度表",
        "已确认",
    ),
    (
        "05-08",
        "整理新同事培训手册",
        "知识库",
        "交付",
        "田蕾",
        "这周可以一起看一下培训手册吗？",
        "尚未找到定稿",
        "推测",
    ),
    (
        "05-26",
        "提交移动端验收清单",
        "服务台改版",
        "测试",
        "林楠",
        "移动端的验收清单已提交，仍有两个问题待处理。",
        "提交验收清单",
        "已确认",
    ),
    (
        "06-16",
        "复核试点上线日期",
        "服务台改版",
        "里程碑",
        "宋清",
        "周三可以上吗？上次会议说的是下周一。",
        "日期待复核",
        "冲突",
    ),
    (
        "07-02",
        "启动工单分流试点",
        "服务台改版",
        "里程碑",
        "林楠",
        "今天开始试点，反馈请发到本群。",
        "启动内部试点",
        "已确认",
    ),
    (
        "08-15",
        "汇总试点反馈",
        "运营分析",
        "分析",
        "林楠",
        "试点反馈已分组整理，附了常见问题。",
        "完成反馈分类",
        "已确认",
    ),
    (
        "09-10",
        "更新自助查询说明",
        "知识库",
        "交付",
        "田蕾",
        "查询说明更新了，请帮忙检查链接。",
        "补充操作示例",
        "已确认",
    ),
    (
        "10-23",
        "召开服务台上线复盘会",
        "服务台改版",
        "会议",
        "宋清、周言",
        "今天的复盘记录发在这里，后续要补齐回访数据。",
        "记录后续行动项",
        "待确认",
    ),
    (
        "11-06",
        "完成三季度运营简报",
        "运营分析",
        "汇报",
        "周言",
        "周经理，三季度简报已发给您。",
        "交付季度简报",
        "已确认",
    ),
    (
        "11-27",
        "补充知识库检索示例",
        "知识库",
        "交付",
        "田蕾",
        "新增的检索示例已经同步了。",
        "更新使用说明",
        "已确认",
    ),
    (
        "12-04",
        "交付服务台操作手册",
        "服务台改版",
        "里程碑",
        "宋清、田蕾",
        "服务台操作手册已定稿，今天交给培训组。",
        "培训组收到操作手册",
        "已确认",
    ),
    (
        "12-15",
        "核对年度服务数据",
        "运营分析",
        "分析",
        "周言",
        "年度数据还差最后一组回访结果，请先保留空值。",
        "回访结果仍待补充",
        "待确认",
    ),
    (
        "12-19",
        "完成知识库年度归档",
        "知识库",
        "交付",
        "田蕾",
        "年度归档清单已经发给各组，后续修改请保留版本号。",
        "形成年度归档清单",
        "已确认",
    ),
]


def create(home):
    with connect(home) as c:
        c.execute("BEGIN IMMEDIATE")
        if get(c, "demo"):
            return
        if c.execute(
            "SELECT 1 FROM evidence UNION SELECT 1 FROM facts UNION SELECT 1 FROM jobs"
        ).fetchone():
            raise ValueError("演示目录已有其他资料，请换用独立目录")
        put(c, "demo", True)
        put(c, "year", YEAR)
        for n, (day, title, project, category, people, body, outcome, state) in enumerate(ROWS, 1):
            date = f"{YEAR}-{day}"
            stamp = date + " 10:30:00"
            group = project + "协作群"
            name = title[2:] + "-v1.md" if category in ("交付", "里程碑", "汇报") else ""
            sha = hashlib.sha256(body.encode()).hexdigest() if name else ""
            ix, _ = save_evidence(
                c,
                {
                    "kind": "chat",
                    "source": "演示资料 / 合成聊天.jsonl",
                    "locator": str(n),
                    "signature": str(n),
                    "stamp": stamp,
                    "chat": group,
                    "project": project,
                    "title": "我 · " + group,
                    "body": body,
                    "sender": "我",
                    "recipient": group,
                    "subtype": "文件" if name else "文本",
                    "attachment": name,
                    "sha": sha,
                    "meta": dump({"row": n, "mode": "group", "chat_id": group}),
                    "warning": "仍需核对原始会议记录" if state == "冲突" else "",
                },
            )
            refs = [ix]
            if name and state != "冲突":
                fileid, _ = save_evidence(
                    c,
                    {
                        "kind": "file",
                        "source": "演示资料 / " + name,
                        "locator": "file",
                        "signature": sha,
                        "stamp": date + " 09:20:00",
                        "title": name,
                        "body": body,
                        "project": project,
                        "sha": sha,
                        "subtype": ".md",
                        "meta": dump({"modified": stamp, "media": ""}),
                    },
                )
                refs.append(fileid)
            review.save_fact(
                c,
                {
                    "date": date,
                    "title": title,
                    "detail": body,
                    "category": category,
                    "project": project,
                    "people": people,
                    "outcome": outcome,
                    "uncertainty": state,
                    "evidence": refs,
                },
            )
        # Leave a few clues unattached to any fact so the owner can practise
        # selecting conversations without assigning fictional accomplishments.
        for n, (date, chat, mode, body) in enumerate(
            (
                ("03-17", "周主管", "private", "汇报时请分开列计划与交付，附上可核对的证据。"),
                ("07-02", "周主管", "private", "今天的试点先收集反馈，暂未确认正式上线。"),
                ("11-26", "周主管", "private", "复盘材料下周评审，具体时间待通知。"),
                ("08-14", "家庭群", "group", "这周末一起去公园走走。"),
                ("09-05", "林舟", "private", "培训议程我来确认，课件需要再核对。"),
            ),
            len(ROWS) + 1,
        ):
            save_evidence(
                c,
                {
                    "kind": "chat",
                    "source": "演示资料 / 合成聊天.jsonl",
                    "locator": str(n),
                    "signature": str(n),
                    "stamp": f"{YEAR}-{date} 14:10:00",
                    "chat": chat,
                    "sender": chat if mode == "private" else "家人",
                    "recipient": "我" if mode == "private" else chat,
                    "title": chat + " · 待核对的片段",
                    "body": body,
                    "subtype": "文本",
                    "meta": dump({"row": n, "mode": mode, "chat_id": "demo-" + chat}),
                },
            )
