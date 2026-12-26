"""YearTrace command line: stdout is reserved for JSON or the MCP transport."""

import argparse
import json
import os
import platform
import sqlite3
import sys
from pathlib import Path

from . import __version__, db, demo, jobs, review


def doctor(home):
    with db.connect(home) as c:
        ok = c.execute("PRAGMA quick_check(1)").fetchone()[0] == "ok"
        fts = db.has_fts(c)
    try:
        import pypdf

        pdf = pypdf.__version__
    except ImportError:
        pdf = None
    try:
        from .media import hardware

        machine = hardware()
    except (ImportError, OSError):
        machine = {"logical_cpu": os.cpu_count()}
    return {
        "ok": ok,
        "version": __version__,
        "system": platform.system(),
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
        "fts5_trigram": fts,
        "pypdf": pdf,
        "hardware": machine,
        "local_index": "ok" if ok else "error",
    }


def parser():
    p = argparse.ArgumentParser(prog="yeartrace", description="年迹 · 在本机整理、核实年度工作证据")
    p.add_argument("--home", type=Path, default=db.default_home(), help="独立资料目录")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="cmd", required=True)
    from . import agents

    agents.add_parser(sub)
    for name in ("doctor", "demo", "jobs", "revoke"):
        sub.add_parser(name)
    web = sub.add_parser("web")
    web.add_argument("--no-browser", action="store_true")
    web.add_argument("--port", type=int, default=0)
    for s in (web, sub.add_parser("mcp")):
        s.add_argument("--demo", action="store_true")
    for name in ("files", "chat"):
        s = sub.add_parser(name)
        s.add_argument("path", type=lambda x: os.path.abspath(os.path.expanduser(x)))
        s.add_argument(
            "--authorized", action="store_true", required=True, help="确认已获所选个人资料处理授权"
        )
        s.add_argument("--start", required=True)
        s.add_argument("--end", required=True)
        s.add_argument("--project", default="")
        s.add_argument("--exclude", action="append", default=[])
        if name == "chat":
            s.add_argument("--recognition", default="", help="可选的好记信独立明文识别库副本")
            s.add_argument("--chat", dest="chats", action="append", default=[])
        else:
            s.add_argument("--all-dates", action="store_true")
            s.add_argument("--rehash", action="store_true")
    s = sub.add_parser(
        "subscription", aliases=["license"], help="本机订阅状态与离线凭证，无默认收费方案"
    )
    s.add_argument("action", choices=("status", "offers", "request", "activate", "apply"))
    s.add_argument("file", type=Path, nargs="?")
    s = sub.add_parser("models")
    s.add_argument("action", choices=("install", "status"))
    s.add_argument(
        "--component", default="auto", choices=("auto", "all", "ocr", "asr", "audio", "cuda", "whisper")
    )
    s = sub.add_parser("recognize")
    s.add_argument("--profile", default="auto", choices=("auto", "lite", "standard", "skip"))
    s.add_argument("--device", default="cpu", choices=("cpu", "cuda", "whisper"))
    s.add_argument("--kind", default="all", choices=("all", "asr", "ocr"))
    s.add_argument("--limit", type=int, default=20)
    s.add_argument("--year", type=int)
    s.add_argument("--repeat", action="store_true")
    for name in ("resume", "retry", "cancel"):
        sub.add_parser(name).add_argument("id", type=int)
    s = sub.add_parser("export")
    s.add_argument("--year", type=int, required=True)
    s.add_argument("--output", type=Path, required=True)
    s.add_argument("--protected", action="store_true", help="Windows 当前用户 DPAPI 加密导出到 .dpapi")
    s = sub.add_parser("restore-export", help="在原 Windows 用户下将本人受保护导出恢复为明文 JSON")
    s.add_argument("source", type=Path)
    s.add_argument("--output", type=Path, required=True)
    s = sub.add_parser("purge")
    s.add_argument("--confirm", required=True, choices=["DELETE-INDEX"])
    return p


def execute(args):
    home = args.home.expanduser().absolute()
    cmd = args.cmd
    if cmd in ("license", "subscription"):
        from . import licensing

        if args.action in ("activate", "apply"):
            if args.file is None:
                raise ValueError("请指定本人收到的 .ytpass 文件")
            return licensing.activate_file(home, args.file.absolute())
        if args.file is not None:
            raise ValueError("只有激活操作需要文件")
        if args.action == "offers":
            return licensing.offers()
        return licensing.request(home) if args.action == "request" else licensing.status(home)
    if cmd == "agents":
        from . import agents

        return agents.run(args, home)
    if cmd == "demo" or getattr(args, "demo", False):
        home = home / "demo"
        demo.create(home)
    if cmd == "demo":
        return {"ok": True, "year": demo.YEAR, "next": "web --demo"}
    if cmd == "web":
        from .web import serve

        return serve(home, args.port, not args.no_browser)
    if cmd == "mcp":
        from .mcp import serve

        return serve(home)
    if cmd == "doctor":
        return doctor(home)
    if cmd == "jobs":
        with db.connect(home) as c:
            return jobs.reports(c)
    if cmd == "revoke":
        from .bridge import revoke

        with db.connect(home) as c:
            revoke(c)
        return {"ok": True}
    if cmd == "restore-export":
        from . import protection

        return protection.restore(args.source.absolute(), args.output.absolute())
    if cmd == "export":
        with db.connect(home) as c:
            if args.protected:
                from . import protection

                return protection.export(c, args.year, args.output.absolute())
            data = review.export(c, args.year)
        with args.output.open("x", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        return {"exported": len(data["facts"])}
    if cmd == "models" and args.action == "status":
        from . import media

        return media.status(home / "models")
    with jobs.worker_lock(home):
        if cmd == "purge":
            db.purge(home)
            return {"ok": True}
        if cmd == "models":
            from . import media

            return media.install(home / "models", args.component)
        with db.connect(home) as c:
            jobs.recover(c)
        params = {k: v for k, v in vars(args).items() if v is not None}
        if cmd in ("files", "chat"):
            ids = [jobs.enqueue(home, params | {"module": cmd})]
        elif cmd == "recognize":
            ids = [
                jobs.enqueue(home, params | {"module": kind})
                for kind in (jobs.MEDIA if args.kind == "all" else [args.kind])
            ]
        else:
            ids = [jobs.action(home, args.id, cmd)]
        reports = []
        for ix in ids:
            jobs.run_one(home, ix=ix)
            with db.connect(home) as c:
                reports.append(jobs.report(c, jobs._job(c, ix)))
        return {
            "ok": all(j["state"] != "failed" and not j["stats"]["failed"] for j in reports),
            "jobs": reports,
        }


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = parser().parse_args()
    try:
        result = execute(args)
        if result is not None:
            print(db.dump(result))
            return 1 if result.get("ok") is False or result.get("status") == "error" else 0
    except KeyboardInterrupt:
        return 130
    except (ValueError, OSError, sqlite3.Error, ImportError) as e:
        print(db.dump({"error": jobs._error(e)}), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
