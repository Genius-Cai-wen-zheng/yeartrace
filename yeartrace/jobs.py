"""Persistent single-worker queue. No network calls until a specific quote is approved."""

import contextlib
import csv
import fnmatch
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import threading
import time
from decimal import ROUND_CEILING, Decimal
from pathlib import Path

from . import chats, files, licensing, review
from .db import connect, dump, get, now, save_evidence

MODULES = ("files", "chat", "asr", "ocr", "models")
OPEN = ("queued", "running", "paused", "review")
MEDIA = ("asr", "ocr")
_REVIEW_KEY = secrets.token_bytes(32)
_REQUOTE = "识别接口或计费规则已变，请取消原任务并重新生成费用清单。"


def _array(items):
    if not isinstance(items, list) or len(items) > 300:
        raise ValueError("请缩小筛选列表")
    return [review.string(x, 512) for x in items if x]


def _new(c, module, provider, config):
    return c.execute(
        """INSERT INTO jobs(module,provider,state,config,created,updated)
        VALUES(?,?,'queued',?,?,?)""",
        (module, provider, dump(config), now(), now()),
    ).lastrowid


def source_config(home, data, module):
    if data.get("authorized") is not True:
        raise ValueError("请确认本人有权使用所选数据")
    root = files.safe_path(review.string(data.get("path"), 4096), home, directory=module == "files")
    if module == "chat" and root.suffix.lower() not in (".csv", ".json", ".jsonl", ".sqlite"):
        raise ValueError("请选择明文导出 CSV、JSON、JSONL 或好记信 .sqlite 静态副本")
    start = chats.parse_date(data.get("start"))
    end = chats.parse_date(data.get("end"))
    if start > end:
        raise ValueError("开始日期晚于结束日期")
    cfg = {
        "path": str(root),
        "start": start,
        "end": end,
        "project": review.string(data.get("project", "")),
        "chats": _array(data.get("chats", [])),
        "exclude": _array(data.get("exclude", [])),
        "all_dates": data.get("all_dates") is True,
        "rehash": data.get("rehash") is True,
    }
    if data.get("recognition"):
        if module != "chat" or root.suffix.lower() != ".sqlite":
            raise ValueError("识别副本只用于好记信 .sqlite 消息副本")
        recognition = files.safe_path(review.string(data["recognition"], 4096), home)
        if recognition.suffix.lower() != ".sqlite" or recognition.samefile(root):
            raise ValueError("请分别选择消息与识别 .sqlite 副本")
        s = recognition.stat()
        cfg.update(
            recognition=str(recognition), recognition_size=s.st_size, recognition_mtime=s.st_mtime_ns
        )
    if module == "chat":
        s = root.stat()
        cfg.update(
            size=s.st_size, mtime=s.st_mtime_ns, total=None, done=0, skipped=0, failed=0, position=0
        )
    return cfg


def _media_filter(c, cfg):
    where, args = review.filters(c, cfg) if "year" in cfg else ("e.active=1 AND e.kind='file'", [])
    if not cfg["repeat"]:
        where += " AND e.transcript=''"
    return where, args


def compare(c, data):
    """Count selected hashes without opening originals or making any request."""
    from . import providers

    module = data.get("module")
    if module not in MEDIA:
        raise ValueError("请选择语音或图片")
    cfg = {
        "kind": "file",
        "year": data.get("year"),
        "month": data.get("month"),
        "project": data.get("project", ""),
        "query": data.get("query", ""),
        "repeat": data.get("repeat") is True,
    }
    limit = review.integer(data.get("limit", 5), 1, 100000)
    where, args = _media_filter(c, cfg)
    count, size, paths = c.execute(
        f"""SELECT count(*),coalesce(sum(bytes),0),coalesce(sum(copies),0) FROM (
             SELECT min(e.id) AS pick, json_extract(e.meta,'$.size') AS bytes,count(*) AS copies
             FROM evidence e WHERE {where} AND json_extract(e.meta,'$.media')=?
             GROUP BY e.sha ORDER BY pick LIMIT ?)""",
        [*args, module, limit],
    ).fetchone()
    prices = {}
    for name, provider in providers.catalog().items():
        pricing = provider["pricing"].get(module)
        if not pricing:
            continue
        price = Decimal(pricing["yuan"])
        prices[name] = {
            "full_price": format(price * count, "f") if pricing["unit"] == "次" else None,
            "reserve_fen": int((price * 100).to_integral_value(rounding=ROUND_CEILING)) * count
            if pricing["unit"] == "次"
            else None,
        }
    return {"count": count, "bytes": size, "paths": paths, "prices": prices}


def enqueue(home, data):
    licensing.require(home)
    with connect(home) as c:
        if get(c, "demo"):
            raise ValueError("演示库只允许核对合成记录")
    module = data.get("module")
    provider = data.get("provider", "local")
    if module not in MODULES:
        raise ValueError("未知任务")
    cfg = {}
    if module in ("files", "chat"):
        cfg = source_config(home, data, module)
    elif module == "models":
        component = data.get("component", "auto")
        if data.get("download") is not True or component not in (
            "auto",
            "all",
            "asr",
            "ocr",
            "cuda",
            "audio",
            "whisper",
        ):
            raise ValueError("模型下载须由本人同意")
        cfg["component"] = component
        if component == "cuda":
            from . import media

            if data.get("gpu_ack") is not True:
                raise ValueError("下载 CUDA 组件前请先核对设备和许可。")
            cfg["cuda_revision"] = media.cuda_revision()
    elif module in MEDIA:
        if provider != "local":
            from . import providers

            if not providers.catalog().get(provider, {}).get(module):
                raise ValueError("所选服务不支持此种识别")
        profile = data.get("profile", "auto")
        device = data.get("device", "cpu")
        if profile not in ("auto", "lite", "standard", "skip") or device not in (
            "cpu",
            "cuda",
            "whisper",
        ):
            raise ValueError("不支持的媒体配置")
        cfg = {
            "profile": profile,
            "device": device,
            "limit": review.integer(data.get("limit", 100), 1, 100000),
            "project": review.string(data.get("project", "")),
            "query": review.string(data.get("query", "")),
            "kind": "file",
        }
        if "year" in data:
            review.scope(data["year"], data.get("month"))
            cfg.update(year=data["year"], month=data.get("month"))
        if provider != "local":
            if "year" not in cfg:
                raise ValueError("云端识别需要指定年度")
            cfg["route_id"] = providers.route_id(provider, module)
        cfg["repeat"] = data.get("repeat") is True
    if module not in MEDIA and provider != "local":
        raise ValueError("仅语音和图片可选云端")
    with connect(home) as c:
        c.execute("BEGIN IMMEDIATE")
        ix = _new(c, module, provider, cfg)
        if module in MEDIA:
            where, args = _media_filter(c, cfg)
            # A duplicate hash needs only one recognition and one spend reservation.
            c.execute(
                f"""INSERT INTO tasks(job,label,ref,state)
                SELECT ?,e.source,min(e.id),'pending' FROM evidence e WHERE {where}
                AND json_extract(e.meta,'$.media')=? GROUP BY e.sha ORDER BY min(e.id) LIMIT ?""",
                [ix, *args, module, cfg["limit"]],
            )
        elif module == "models":
            c.execute(
                "INSERT INTO tasks(job,label,ref,state) VALUES(?,?,0,'pending')", (ix, cfg["component"])
            )
        return ix


def _job(c, ix):
    row = c.execute("SELECT * FROM jobs WHERE id=?", (review.integer(ix, 1, 2**53 - 1),)).fetchone()
    if not row:
        raise ValueError("找不到该任务")
    return dict(row)


def totals(c, job):
    cfg = json.loads(job["config"])
    stats = {
        "pending": 0,
        "processing": 0,
        "done": 0,
        "skipped": 0,
        "failed": 0,
        "quoted": 0,
        "cancelled": 0,
    }
    cost = 0
    seconds = 0
    units = 0
    estimate = Decimal(0)
    for r in c.execute(
        """SELECT state,count(*),sum(cost),sum(seconds),sum(unit),charged>0
           FROM tasks WHERE job=? GROUP BY state,charged>0""",
        (job["id"],),
    ):
        stats[r[0]] = stats.get(r[0], 0) + r[1]
        if r[5] or r[0] in ("quoted", "processing"):
            cost += r[2]
            seconds += r[3]
            units += r[4]
    if "excluded" in stats:
        stats["skipped"] += stats.pop("excluded")
    if job["module"] == "chat":
        stats.update({k: cfg[k] for k in ("done", "failed", "skipped")})
        stats["pending"] = max(0, (cfg.get("total") or 0) - job["cursor"])
        if job["state"] == "cancelled":
            stats["cancelled"], stats["pending"] = stats["pending"], 0
        elif job["state"] == "running" and stats["pending"]:
            stats["processing"] = 1
            stats["pending"] -= 1
    if job["provider"] != "local":
        # Only include requests already reserved or still eligible to send.
        # Failed preflights, excluded files and cache hits never consume a reservation.
        for row in c.execute(
            "SELECT price,count(*) FROM tasks WHERE job=? AND (charged>0 OR state IN ('quoted','processing')) GROUP BY price",
            (job["id"],),
        ):
            estimate += Decimal(row[0]) * row[1]
    return stats, cost, seconds, units, format(estimate, "f")


def report(c, job):
    cfg = json.loads(job["config"])
    stats, cost, seconds, units, estimated = totals(c, job)
    quoted = c.execute(
        "SELECT coalesce(sum(cost),0),coalesce(sum(bytes),0),coalesce(sum(seconds),0) FROM tasks WHERE job=? AND state='quoted'",
        (job["id"],),
    ).fetchone()
    pending_estimate = Decimal(0)
    if quoted[0]:
        for price, count in c.execute(
            "SELECT price,count(*) FROM tasks WHERE job=? AND state='quoted' GROUP BY price",
            (job["id"],),
        ):
            pending_estimate += Decimal(price) * count
    total = sum(stats.values())
    finished = sum(stats[k] for k in ("done", "failed", "skipped"))
    running = c.execute(
        "SELECT label FROM tasks WHERE job=? AND state='processing' LIMIT 1", (job["id"],)
    ).fetchone()
    rate = finished / job["elapsed"] if job["elapsed"] > 0 and finished else None
    if job["provider"] != "local":
        completed = c.execute(
            "SELECT count(*),sum(elapsed) FROM tasks WHERE job=? AND charged>0 AND state IN ('done','failed')",
            (job["id"],),
        ).fetchone()
        rate = completed[0] / completed[1] if completed[1] else None
    if (
        job["state"] == "review"
        or (job["module"] == "files" and not cfg.get("discovered"))
        or (job["module"] == "chat" and cfg.get("total") is None)
    ):
        rate = None
    eta = (total - finished) / rate if rate and job["state"] in ("running", "queued") else None
    current = (
        running[0] if running else (Path(cfg.get("path", "")).name if job["state"] == "running" else "")
    )
    if job["module"] == "chat" and cfg.get("total") is not None:
        total = cfg["total"]
    return {k: v for k, v in job.items() if k != "config"} | {
        "stats": stats,
        "total": total,
        "finished": finished,
        "rate": rate,
        "eta": eta,
        "current": current,
        "remaining_cost": quoted[0],
        "remaining_estimate": format(pending_estimate, "f"),
        "upload_bytes": quoted[1],
        "audio_seconds": quoted[2],
        "cost": cost,
        "seconds": seconds,
        "units": units,
        "estimated": estimated,
        "scope": {
            k: cfg[k]
            for k in ("year", "month", "project", "query", "profile", "device", "path", "start", "end")
            if k in cfg
        },
    }


def reports(c, offset=0):
    rows = [
        report(c, dict(r))
        for r in c.execute(
            "SELECT * FROM jobs ORDER BY CASE state WHEN 'running' THEN 0 WHEN 'review' THEN 1 WHEN 'paused' THEN 2 WHEN 'queued' THEN 3 ELSE 4 END,CASE WHEN state='queued' THEN id ELSE -id END LIMIT 40 OFFSET ?",
            (review.integer(offset, 0, 10000000),),
        )
    ]
    providers = [
        dict(r)
        for r in c.execute(
            "SELECT provider,sum(reserved) AS reserved FROM jobs WHERE provider!='local' GROUP BY provider"
        )
    ]
    counts = {r[0]: r[1] for r in c.execute("SELECT state,count(*) FROM jobs GROUP BY state")}
    for provider in providers:
        costs = c.execute(
            """SELECT t.price,count(*) FROM tasks t JOIN jobs j ON j.id=t.job
              WHERE j.provider=? AND t.charged>0 GROUP BY t.price""",
            (provider["provider"],),
        )
        provider["estimate"] = format(sum((Decimal(r[0]) * r[1] for r in costs), Decimal(0)), "f")
    groups = [
        dict(r)
        for r in c.execute("""SELECT module,provider,count(*) AS jobs,
        sum(state='running') AS running,sum(state='queued') AS waiting,sum(state='paused') AS paused,
        sum(state='review') AS review FROM jobs WHERE state IN ('queued','running','paused','review')
        GROUP BY module,provider ORDER BY running DESC,waiting DESC""")
    ]
    return {
        "jobs": rows,
        "spending": providers,
        "counts": counts,
        "groups": groups,
        "count": c.execute("SELECT count(*) FROM jobs").fetchone()[0],
    }


def _review_id(c, job):
    """Bind the entire reviewed manifest to its route and encrypted credential.

    Only the opaque tag crosses the local Web API. A process restart invalidates
    old forms. Read the credential once here and carry that exact version into
    the approval transaction, so a replacement can never silently change payers.
    """
    from . import providers, vault

    route = providers.route_id(job["provider"], job["module"])
    if json.loads(job["config"]).get("route_id") != route:
        raise ValueError(_REQUOTE)
    # The caller supplies only a connection to the local YearTrace database.
    # No client-supplied directory or credential identifier is used.
    home = Path(c.execute("PRAGMA database_list").fetchone()[2]).parent
    revision = vault.revision(home, job["provider"])
    tag = hmac.new(_REVIEW_KEY, digestmod="sha256")
    tag.update(
        dump([job["id"], job["provider"], job["module"], route, job["reserved"], revision]).encode()
    )
    for row in c.execute(
        """SELECT t.id,t.label,t.ref,t.cost,t.price,t.unit,t.seconds,t.bytes,e.sha,e.active
             FROM tasks t LEFT JOIN evidence e ON e.id=t.ref
            WHERE t.job=? AND t.state='quoted' ORDER BY t.id""",
        (job["id"],),
    ):
        tag.update(dump(list(row)).encode())
    return tag.hexdigest(), revision


def items(c, ix, offset=0, state=""):
    if state == "quoted" and not c.in_transaction:
        c.execute("BEGIN")
    job = _job(c, ix)
    where = "job=?"
    args = [ix]
    if state:
        where += " AND state=?"
        args.append(review.string(state))
    count = c.execute("SELECT count(*) FROM tasks WHERE " + where, args).fetchone()[0]
    result = [
        dict(r)
        for r in c.execute(
            "SELECT * FROM tasks WHERE " + where + " ORDER BY id LIMIT 50 OFFSET ?",
            [*args, review.integer(offset, 0, 10000000)],
        )
    ]
    page = {"results": result, "total": count, "job": report(c, job)}
    if state == "quoted" and job["provider"] != "local":
        page["review_id"] = ""
        if job["state"] == "review" and count:
            try:
                page["review_id"], _ = _review_id(c, job)
            except ValueError as exc:
                page["review_error"] = str(exc)
    return page


def _check_model_consent(cfg):
    if cfg.get("component") == "cuda":
        from . import media

        if not cfg.get("cuda_revision") or cfg["cuda_revision"] != media.cuda_revision():
            raise ValueError("CUDA 组件或许可未确认或已变更，请在语音与图片重新确认并新建下载任务。")


def action(home, ix, command, **data):
    if command in ("approve", "resume", "retry"):
        licensing.require(home)
    with connect(home) as c:
        c.execute("BEGIN IMMEDIATE")
        j = _job(c, ix)
        state = j["state"]
        cfg = json.loads(j["config"])
        cloud = j["provider"] != "local"
        note = j["note"]
        if j["module"] == "models" and command in ("resume", "retry"):
            _check_model_consent(cfg)
        if command == "pause" and state in ("running", "queued"):
            state = "paused"
        elif command == "cancel" and state in OPEN:
            state = "cancelled"
            cfg.pop("approved", None)
            note = "已停止排队，正在进行的单项可能仍会完成"
            c.execute(
                "UPDATE tasks SET state='cancelled' WHERE job=? AND state IN ('pending','quoted')",
                (ix,),
            )
        elif command == "resume" and state == "paused":
            state = "queued"
        elif command == "retry" and state in ("done", "failed", "cancelled"):
            if c.execute(
                "SELECT 1 FROM tasks WHERE job=? AND state='processing' LIMIT 1", (ix,)
            ).fetchone():
                raise ValueError("上一项仍在处理，请等待它结束并核对结果后再手动重试。")
            if j["module"] == "chat":
                cfg.update(total=None, done=0, failed=0, skipped=0, position=0)
                c.execute("DELETE FROM tasks WHERE job=?", (ix,))
                c.execute("UPDATE jobs SET cursor=0,elapsed=0 WHERE id=?", (ix,))
            elif cloud:
                # Preserve the failed job's conservative ledger. New requests need new consent.
                from . import providers

                cfg.pop("approved", None)
                cfg["route_id"] = providers.route_id(j["provider"], j["module"])
                new_id = _new(c, j["module"], j["provider"], cfg)
                n = c.execute(
                    """INSERT INTO tasks(job,label,ref,state) SELECT ?,label,ref,'pending' FROM tasks
                               WHERE job=? AND state IN ('failed','cancelled','skipped')""",
                    (new_id, ix),
                ).rowcount
                if not n:
                    raise ValueError("没有可重试的项目")
                return new_id
            else:
                c.execute(
                    "UPDATE tasks SET state='pending',message='' WHERE job=? AND state IN ('failed','skipped','cancelled')",
                    (ix,),
                )
            note = ""
            state = "queued"
        elif command == "exclude" and state == "review" and cloud:
            task = review.integer(data.get("task"), 1, 2**53 - 1)
            if not c.execute(
                """UPDATE tasks SET state='excluded',message='本人排除，不上传'
                WHERE id=? AND job=? AND state='quoted'""",
                (task, ix),
            ).rowcount:
                raise ValueError("该项已更改或不在本次清单内")
            if not c.execute("SELECT 1 FROM tasks WHERE job=? AND state='quoted'", (ix,)).fetchone():
                state = "done"
                note = "没有待上传项目"
        elif command == "approve" and state == "review" and cloud:
            from . import vault

            if not vault.exists(home, j["provider"]):
                raise ValueError("请先在本机保存该服务商的凭据")
            stats, cost, *_ = totals(c, j)
            cap = review.integer(data.get("cap"), 1, 10000000)
            if (
                data.get("consent") is not True
                or data.get("provider") != j["provider"]
                or type(data.get("cost")) is not int
                or type(data.get("count")) is not int
                or data.get("cost") != cost
                or not stats["quoted"]
                or data.get("count") != stats["quoted"]
            ):
                raise ValueError("请重新查看并确认上传范围及费用")
            remaining = c.execute(
                "SELECT coalesce(sum(cost),0) FROM tasks WHERE job=? AND state='quoted'", (ix,)
            ).fetchone()[0]
            if cap < remaining + j["reserved"]:
                raise ValueError("费用上限低于保守预留总额，请减少数量或调整上限")
            # Only a digest of DPAPI ciphertext goes into SQLite. Approval, credential
            # changes and individual spend reservations take the same writer lock.
            expected, revision = _review_id(c, j)
            supplied = data.get("review_id")
            if (
                not isinstance(supplied, str)
                or not supplied.isascii()
                or not hmac.compare_digest(expected, supplied)
            ):
                raise ValueError("凭据、识别接口或上传清单已变，请重新打开费用清单并确认。")
            cfg["approved"] = revision
            c.execute("UPDATE jobs SET cap=?,elapsed=0 WHERE id=?", (cap, ix))
            state = "queued"
            note = "已授权，仅按清单逐项处理"
        else:
            raise ValueError("任务状态已变化，请刷新")
        c.execute(
            "UPDATE jobs SET state=?,note=?,config=?,updated=? WHERE id=?",
            (state, note, dump(cfg), now(), ix),
        )
        return ix


def recover(c):
    """Called only by the worker holding the directory lock."""
    c.execute("BEGIN IMMEDIATE")
    c.execute("""UPDATE tasks SET state='failed',message='上次上传中断，计费未知。请核对账单后手动重试'
                 WHERE state IN ('processing','pending','quoted') AND charged>0""")
    # A cancellation can commit while a worker still owns one item. Older
    # versions also recovered that item to pending under a cancelled parent,
    # which silently excluded it from a subsequent manual cloud retry.
    c.execute("""UPDATE tasks SET state='cancelled',message='已取消，未完成的项目可手动重试'
                 WHERE job IN (SELECT id FROM jobs WHERE state='cancelled')
                   AND state IN ('processing','pending','quoted') AND charged=0""")
    c.execute("UPDATE tasks SET state='pending' WHERE state='processing'")
    for r in c.execute("SELECT * FROM jobs WHERE state IN ('running','queued','paused')"):
        cfg = json.loads(r["config"])
        if r["provider"] != "local" and cfg.pop("approved", False):
            c.execute(
                "UPDATE jobs SET state='paused',config=?,note='程序重启，请继续以复核剩余上传' WHERE id=?",
                (dump(cfg), r["id"]),
            )
        elif r["state"] == "running":
            c.execute(
                "UPDATE jobs SET state='paused',note='上次运行中断，点击继续恢复' WHERE id=?",
                (r["id"],),
            )
    c.commit()


@contextlib.contextmanager
def worker_lock(home):
    Path(home).mkdir(mode=0o700, parents=True, exist_ok=True)
    with (Path(home) / "worker.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(lock.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError("本资料库已有运行实例，请在已打开的本地网页管理任务") from None
        yield


def _note(c, ix, text):
    c.execute("UPDATE jobs SET note=?,updated=? WHERE id=?", (text, now(), ix))
    c.commit()


def _active(c, ix, stop):
    return not stop.is_set() and _job(c, ix)["state"] == "running"


def _discover(c, home, j, cfg, stop):
    root = files.safe_path(cfg["path"], home, directory=True)
    ix = j["id"]
    _note(c, ix, "正在清点授权目录，尚未确定总量")

    def insert(path, state="pending", message=""):
        c.execute(
            "INSERT OR IGNORE INTO tasks(job,label,ref,state,message) VALUES(?,?,0,?,?)",
            (ix, str(path), state, message),
        )

    def denied(exc):
        insert(exc.filename or root, "failed", "目录无法访问")

    for parent, dirs, names in os.walk(root, onerror=denied, followlinks=False):
        folder = Path(parent)

        def excluded(path):
            return any(
                fnmatch.fnmatchcase(
                    path.relative_to(root).as_posix().casefold(), p.replace("\\", "/").casefold()
                )
                or fnmatch.fnmatchcase(path.name.casefold(), p.casefold())
                for p in cfg["exclude"]
            )

        for name in dirs.copy():
            path = folder / name
            try:
                if name.startswith(".") or excluded(path):
                    raise ValueError()
                files.safe_path(path, home, directory=True)
            except (OSError, ValueError):
                dirs.remove(name)
                insert(path, "skipped", "目录被排除、不可访问或为链接")
        for k, name in enumerate(names):
            path = folder / name
            if k % 200 == 0:
                c.commit()
                if not _active(c, ix, stop):
                    return False
            if name.startswith((".", "~$")) or excluded(path):
                continue
            if path.suffix.lower() in files.SUPPORTED:
                insert(path)
        c.commit()
        if not _active(c, ix, stop):
            return False
    cfg["discovered"] = True
    c.execute("UPDATE jobs SET config=? WHERE id=?", (dump(cfg), ix))
    _note(c, ix, "逐文件提取正文与元数据")
    return True


def _chat(c, home, j, cfg, stop):
    path = files.safe_path(cfg["path"], home)
    ix = j["id"]
    snapshot = path.suffix.lower() == ".sqlite"
    aux = files.safe_path(cfg["recognition"], home) if cfg.get("recognition") else None
    inputs = [("", path)] + ([("recognition_", aux)] if aux else [])
    changed = "导出文件已变化，请重新导入。之前已提交的记录保留"

    def verify():
        for prefix, file in inputs:
            s = files.safe_path(file, home).stat()
            if s.st_size != cfg[prefix + "size"] or s.st_mtime_ns != cfg[prefix + "mtime"]:
                raise ValueError(changed)

    def stream():
        if snapshot:
            from . import portable

            return portable.records(path, aux, verify_every=200, skip=j["cursor"])
        return chats.record_stream(path)

    verify()
    if snapshot:
        _note(c, ix, "核对静态副本，准备只读导入")
        for prefix, file in inputs:
            digest = hashlib.sha256()
            with file.open("rb") as source:
                while block := source.read(1024 * 1024):
                    digest.update(block)
                    if not _active(c, ix, stop):
                        return
            key = prefix + "sha256"
            if cfg.setdefault(key, digest.hexdigest()) != digest.hexdigest():
                raise ValueError(changed)
        verify()
    if cfg["total"] is None:
        _note(c, ix, "清点导出消息，尚未确定总量")
        if snapshot:
            from . import portable

            count = portable.count(path, aux)
        else:
            count = 0
            for count, _ in enumerate(stream(), 1):
                if count % 500 == 0 and not _active(c, ix, stop):
                    return
        cfg["total"] = count
        c.execute("UPDATE jobs SET config=? WHERE id=?", (dump(cfg), ix))
    _note(c, ix, "批量导入 · 按时间与会话筛选")
    t = time.perf_counter()
    pos = j["cursor"]

    def checkpoint():
        nonlocal t
        verify()
        c.execute(
            "UPDATE jobs SET cursor=?,config=?,elapsed=elapsed+?,updated=? WHERE id=?",
            (pos, dump(cfg), time.perf_counter() - t, now(), ix),
        )
        t = time.perf_counter()
        c.commit()

    for index, (n, row, meta) in enumerate(stream(), j["cursor"] + 1 if snapshot else 1):
        if index <= j["cursor"]:
            if index % 1000 == 0 and not _active(c, ix, stop):
                return
            continue
        try:
            record = chats.adapt(path, n, row, meta, cfg)
            if record and snapshot:
                text = row.get("snapshot_text", "")
                record.update(
                    transcript=text[:64000],
                    engine=row.get("snapshot_engine", "")[:256],
                    warning="；".join(
                        filter(
                            None,
                            [
                                record["warning"],
                                row.get("snapshot_note"),
                                "识别文字仅索引前 64000 字" if len(text) > 64000 else "",
                            ],
                        )
                    ),
                )
                parts = [
                    record[k] for k in ("signature", "transcript", "engine", "warning", "chat", "meta")
                ]
                record["signature"] = hashlib.sha256(dump(parts).encode()).hexdigest()
            if record and save_evidence(c, record)[1]:
                cfg["done"] += 1
            else:
                cfg["skipped"] += 1
        except (TypeError, ValueError, OverflowError, OSError, RecursionError):
            cfg["failed"] += 1
            c.execute(
                "INSERT INTO tasks(job,label,ref,state,message) VALUES(?,?,?,'failed',?)",
                (ix, f"记录 {n}", n, "消息或时间格式错误、会话缺失，未导入"),
            )
        pos = index
        if pos % 200 == 0:
            checkpoint()
            if not _active(c, ix, stop):
                return
    checkpoint()
    if not cfg["total"]:
        _note(c, ix, "导出中没有消息，请核对格式和范围")
    elif cfg["failed"]:
        _note(c, ix, "部分记录未能读取，请查看失败清单")
    else:
        _note(c, ix, "导入结束 · 跳过数含重复及范围外记录")


def _reserve_upload(c, home, j, approved, task, quote, stop):
    """Last authorization checkpoint. No network operation occurs under the DB lock."""
    from . import providers, vault

    amount = review.integer(quote["price_fen"], 1, 10000000)
    if (
        quote.get("route_id") != providers.route_id(j["provider"], j["module"])
        or amount != task["cost"]
        or format(Decimal(quote["price_yuan"]), "f") != task["price"]
        or quote["units"] != task["unit"]
        or quote["seconds"] != task["seconds"]
        or quote["upload_bytes"] != task["bytes"]
    ):
        raise ValueError("报价或媒体已变化，请重新预估。")
    c.execute("BEGIN IMMEDIATE")
    try:
        current = vault.revision(home, j["provider"])
    except ValueError:
        c.rollback()
        return False
    if current != approved or stop.is_set():
        c.rollback()
        return False
    # One commit starts a single in-flight request. A concurrent pause, cancellation
    # or credential replacement that won the writer lock first prevents this spend.
    reserved = c.execute(
        """UPDATE jobs SET reserved=reserved+?
           WHERE id=? AND provider=? AND module=? AND state='running'
           AND json_extract(config,'$.route_id')=?
           AND json_extract(config,'$.approved')=? AND cap>=reserved+?""",
        (amount, j["id"], j["provider"], j["module"], quote["route_id"], approved, amount),
    ).rowcount
    claimed = (
        reserved
        and c.execute(
            """UPDATE tasks SET charged=? WHERE id=? AND job=? AND ref=? AND label=?
           AND state='processing' AND charged=0 AND cost=?""",
            (amount, task["id"], j["id"], task["ref"], task["label"], amount),
        ).rowcount
    )
    if not claimed:
        c.rollback()
        return False
    c.commit()
    return True


def _media(c, home, j, cfg, task, stop):
    kind = j["module"]
    provider = j["provider"]
    path = files.safe_path(task["label"], home)
    models = Path(home) / "models"
    row = c.execute("SELECT * FROM evidence WHERE id=? AND active=1", (task["ref"],)).fetchone()
    if not row or row["source"] != str(path) or files.media_kind(path) != kind:
        raise ValueError("来源已变更，需重新建索引")
    if row["transcript"] and cfg.get("repeat") is not True:
        return "skipped", "排队期间已有识别结果，本次跳过，未上传。"
    if path.stat().st_size > files.MAX_FILE or files.digest(path) != row["sha"]:
        raise ValueError("文件内容已变更，需重新建索引")
    if provider == "local":
        from . import media

        opts = {"profile": cfg["profile"], "device": cfg["device"]}
        fp = "local:" + kind + ":" + media.fingerprint(kind, models, **opts)
    else:
        from . import providers, vault

        if cfg.get("route_id") != providers.route_id(provider, kind):
            return "failed", _REQUOTE
        fp = f"cloud:2:{provider}:{kind}:" + providers.route_id(provider, kind, billing=False)
    cached = c.execute(
        "SELECT result FROM cache WHERE sha=? AND fingerprint=?", (row["sha"], fp)
    ).fetchone()
    if cached:
        result = json.loads(cached[0])
    elif provider == "local":
        result = media.recognize(path, kind, models, expected_sha256=row["sha"], **opts)
        if files.digest(path) != row["sha"]:
            raise ValueError("识别时原件已变更，未保存")
    elif not cfg.get("approved"):
        quote = providers.quote(path, kind, provider, model_dir=models)
        if quote["status"] != "ok":
            return ("skipped" if quote["status"] == "skipped" else "failed"), quote.get(
                "reason", "无法报价"
            )
        if quote.get("route_id") != cfg["route_id"]:
            return "failed", _REQUOTE
        if quote["sha256"] != row["sha"]:
            raise ValueError("报价时文件发生变化")
        c.execute(
            "UPDATE tasks SET cost=?,price=?,seconds=?,unit=?,bytes=? WHERE id=?",
            (
                review.integer(quote["price_fen"], 1, 10000000),
                format(Decimal(quote["price_yuan"]), "f"),
                quote["seconds"],
                quote["units"],
                quote["upload_bytes"],
                task["id"],
            ),
        )
        return "quoted", quote["description"]
    else:
        approved = cfg["approved"]
        try:
            credentials = vault.load(home, provider, expected_revision=approved)
        except ValueError:
            return "quoted", "凭据已更改、移除或不可用。未上传，请核对凭据并重新确认。"
        result = providers.recognize(
            path,
            kind,
            provider,
            credentials,
            expected_sha256=row["sha"],
            model_dir=models,
            before_submit=lambda quote: _reserve_upload(c, home, j, approved, task, quote, stop),
        )
        if result.get("approval_required"):
            return "quoted", result["reason"]
    if result["status"] != "ok" or not result.get("text", "").strip():
        return ("skipped" if result["status"] == "skipped" else "failed"), result.get(
            "reason"
        ) or "没有识别出文字"
    text = result["text"][: files.LIMIT]
    note = "仅部分识别" if result.get("partial") or len(result["text"]) > len(text) else ""
    if not cached:
        c.execute(
            "INSERT OR REPLACE INTO cache VALUES(?,?,?)",
            (row["sha"], fp, dump(result | {"text": text, "partial": bool(note)})),
        )
    # A prior grant did not include newly generated text.
    c.execute(
        """UPDATE grants SET version='' WHERE kind='evidence' AND item IN
              (SELECT id FROM evidence WHERE sha=? AND kind='file')""",
        (row["sha"],),
    )
    c.execute(
        """UPDATE evidence SET transcript=?,engine=?,media_note=? WHERE sha=? AND kind='file' AND active=1""",
        (text, result["engine"], note, row["sha"]),
    )
    return "done", ("使用已有识别缓存" if cached else note)


def _process(c, home, j, cfg, task, stop):
    if j["module"] == "files":
        path = files.safe_path(task["label"], home)
        if not path.is_relative_to(Path(cfg["path"])):
            raise ValueError("超出工作目录")
        record, msg = files.file_row(c, path, cfg)
        if not record:
            return "skipped", msg
        inserted = save_evidence(c, record)[1]
        return ("done" if inserted else "skipped"), msg or ("" if inserted else "内容与时间未变化")
    if j["module"] == "models":
        from . import media

        _check_model_consent(cfg)
        result = media.install(Path(home) / "models", cfg["component"])
        if result.get("status") in ("error", "skipped") or result.get("ok") is False:
            return "failed", str(result.get("reason", "下载失败，请检查网络或磁盘空间"))
        return "done", "模型已检查，详见识别设置"
    return _media(c, home, j, cfg, task, stop)


def _error(e):
    if isinstance(e, (json.JSONDecodeError, UnicodeError, csv.Error)):
        return "格式错误，请检查 UTF-8 编码和导出结构"
    if isinstance(e, PermissionError):
        return "访问被拒绝，请检查文件权限或占用情况"
    if isinstance(e, FileNotFoundError):
        return "原件不存在，请检查文件位置"
    if isinstance(e, ValueError):
        return str(e)[:220]
    return "处理失败（" + type(e).__name__ + "），请检查输入格式和本地组件"


def run_one(home, stop=None, ix=None):
    stop = stop or threading.Event()
    with connect(home) as c:
        c.execute("BEGIN IMMEDIATE")
        if ix is None:
            row = c.execute("SELECT id FROM jobs WHERE state='queued' ORDER BY id LIMIT 1").fetchone()
            if not row:
                return False
            ix = row[0]
        j = _job(c, ix)
        if j["state"] != "queued":
            return False
        if not licensing.status(home)["active"]:
            c.execute(
                "UPDATE jobs SET state='paused',note=?,updated=? WHERE id=?",
                ("授权待核对，激活后可继续", now(), ix),
            )
            return True
        cfg = json.loads(j["config"])
        c.execute("UPDATE jobs SET state='running',updated=? WHERE id=?", (now(), ix))
        c.commit()
        try:
            if j["module"] == "chat":
                _chat(c, home, j, cfg, stop)
            else:
                if (
                    j["module"] == "files"
                    and not cfg.get("discovered")
                    and not _discover(c, home, j, cfg, stop)
                ):
                    return True
                cloud = j["provider"] != "local"
                waiting = "quoted" if cloud and cfg.get("approved") else "pending"
                if cloud:
                    _note(
                        c,
                        ix,
                        "按已确认清单上传"
                        if waiting == "quoted"
                        else "本地核算价格与可处理性，尚未上传",
                    )
                while not stop.is_set():
                    c.execute("BEGIN IMMEDIATE")
                    if not _active(c, ix, stop):
                        c.rollback()
                        break
                    task = c.execute(
                        "SELECT * FROM tasks WHERE job=? AND state=? ORDER BY id LIMIT 1", (ix, waiting)
                    ).fetchone()
                    if not task:
                        c.commit()
                        break
                    c.execute("UPDATE tasks SET state='processing' WHERE id=?", (task["id"],))
                    c.commit()
                    started = time.perf_counter()
                    try:
                        status, msg = _process(c, home, j, cfg, task, stop)
                    except Exception as e:  # noqa: BLE001 - isolate errors and keep subsequent tasks runnable.
                        c.rollback()
                        status, msg = "failed", _error(e)
                        if cloud:
                            held = c.execute(
                                "SELECT charged FROM tasks WHERE id=?", (task["id"],)
                            ).fetchone()
                            msg = (
                                "已预留费用，本项可能已发送。请先核对服务商账单再重试"
                                if held and held[0]
                                else "本地校验未通过，本项未发送且未预留费用。请重新核对文件、凭据和报价"
                            )
                    elapsed = time.perf_counter() - started
                    if cloud and status == "quoted":
                        if not c.in_transaction:
                            c.execute("BEGIN IMMEDIATE")
                        if _job(c, ix)["state"] == "cancelled":
                            status, msg = "cancelled", "已取消，本项未上传"
                    c.execute(
                        "UPDATE tasks SET state=?,message=?,elapsed=? WHERE id=?",
                        (status, msg[:300], elapsed, task["id"]),
                    )
                    c.execute(
                        "UPDATE jobs SET elapsed=elapsed+?,updated=? WHERE id=?", (elapsed, now(), ix)
                    )
                    c.commit()
                    if waiting == "quoted" and status == "quoted":
                        break
                if (
                    cloud
                    and c.execute(
                        "SELECT 1 FROM tasks WHERE job=? AND state='quoted'", (ix,)
                    ).fetchone()
                    and _active(c, ix, stop)
                ):
                    cfg.pop("approved", None)
                    note = (
                        "凭据、授权或预算已变，请重新核对剩余上传和费用"
                        if waiting == "quoted"
                        else "等待本人确认上传范围和费用"
                    )
                    c.execute(
                        "UPDATE jobs SET state='review',config=?,note=? WHERE id=? AND state='running'",
                        (dump(cfg), note, ix),
                    )
                    return True
            if stop.is_set():
                c.execute("UPDATE jobs SET state='paused' WHERE id=? AND state='running'", (ix,))
            else:
                c.execute(
                    """UPDATE jobs SET state='done',updated=?,note=CASE WHEN module='chat' THEN note
                    WHEN NOT EXISTS(SELECT 1 FROM tasks WHERE job=?) THEN '无匹配项目，检查范围或识别缓存'
                    WHEN EXISTS(SELECT 1 FROM tasks WHERE job=? AND state='failed') THEN '有失败项目，请查看清单'
                    ELSE '处理结束，详情见清单' END WHERE id=? AND state='running'""",
                    (now(), ix, ix, ix),
                )
        except Exception as e:  # noqa: BLE001 - isolate errors and keep subsequent tasks runnable.
            c.rollback()
            c.execute(
                "UPDATE jobs SET state='failed',updated=?,note=? WHERE id=? AND state='running'",
                (now(), _error(e), ix),
            )
        return True


class Worker:
    def __init__(self, home):
        self.home = home
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.thread = threading.Thread(target=self.loop, daemon=True, name="yeartrace-worker")

    def loop(self):
        while not self.stop.is_set():
            try:
                if run_one(self.home, self.stop):
                    continue
            except sqlite3.Error:
                pass
            self.wake.wait(2)
            self.wake.clear()

    def start(self):
        with connect(self.home) as c:
            recover(c)
        self.thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        self.thread.join(timeout=4)
