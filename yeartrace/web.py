"""Loopback-only UI. Each process has a random capability delivered in a URL fragment."""

import contextlib
import http.client
import json
import os
import secrets
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from . import bridge, db, desktop, intake, jobs, providers, review, vault

STATIC = Path(__file__).parent / "static"
ASSETS = {
    "/": ("index.html", "text/html"),
    "/app.js": ("app.js", "text/javascript"),
    "/style.css": ("style.css", "text/css"),
    "/mark.svg": ("mark.svg", "image/svg+xml"),
}
MAX_BODY = 128 * 1024


def _environment(home, c):
    from . import media

    status = media.status(home / "models")
    services = providers.catalog()
    for provider, values in services.items():
        values["configured"] = vault.exists(home, provider)
    timings = [
        dict(r)
        for r in c.execute("""SELECT module,provider,count(*) AS sampled,avg(t.elapsed) AS seconds FROM tasks t
        JOIN jobs j ON j.id=t.job WHERE module IN ('asr','ocr') AND t.state='done' AND t.elapsed>0 AND t.message!='使用已有识别缓存'
        GROUP BY module,provider""")
    ]
    return {"media": status, "services": services, "windows": os.name == "nt", "timings": timings}


def dispatch(server, route, p):
    home = server.home
    if route == "protection":
        from . import protection

        return protection.status(home)
    if route == "agent":
        from . import onboarding

        with db.connect(home) as c:
            demo = db.get(c, "demo", False)
        return onboarding.dispatch(home, p, demo=demo)
    if route in ("license", "subscription"):
        from . import licensing

        with db.connect(home) as c:
            if db.get(c, "demo", False):
                raise ValueError("请在正式资料库中查看版本与授权")
        if p.get("action") == "status" and set(p) == {"action"}:
            return licensing.status(home)
        if p.get("action") == "offers" and set(p) == {"action"}:
            return licensing.offers()
        if p.get("action") == "request" and p.get("ack") is True and set(p) == {"action", "ack"}:
            return licensing.request(home)
        if (
            p.get("action") in ("activate", "apply")
            and p.get("ack") is True
            and set(p) == {"action", "ack", "token"}
        ):
            return licensing.activate(home, p.get("token"))
        raise ValueError("请确认本次本机授权操作")
    if route in (
        "credentials",
        "pick",
        "purge",
        "list_exports",
        "paste",
        "batch",
        "visible_list",
        "visible_read",
    ):
        with db.connect(home) as c:
            if db.get(c, "demo"):
                raise ValueError("请在正式资料库中操作")
    if route == "quit":
        threading.Thread(target=server.shutdown, daemon=True).start()
        return {"ok": True}
    if route == "pick":
        return {"path": desktop.pick(p.get("module") in ("files", "bulk"))}
    if route in ("visible_list", "visible_read"):
        from . import visible

        if route == "visible_list":
            return {"windows": visible.windows(p.get("authorized"))}
        return visible.read(p.get("id"), p.get("authorized"))
    if route == "paste":
        return intake.paste(home, p)
    if route == "list_exports":
        return intake.list_exports(home, p.get("path"), p.get("authorized"))
    if route == "batch":
        result = intake.batch(home, p)
        server.worker.wake.set()
        return result
    if route == "enqueue":
        if (
            p.get("module") == "models"
            and p.get("component") == "cuda"
            and p.get("gpu_ack") is not True
        ):
            raise ValueError("下载 CUDA 组件前请先核对设备和许可。")
        ix = jobs.enqueue(home, p)
        server.worker.wake.set()
        return {"id": ix}
    if route == "control":
        ix = jobs.action(home, **p)
        server.worker.wake.set()
        return {"id": ix}
    if route == "credentials":
        provider = p["provider"]
        service = providers.catalog().get(provider)
        if not service:
            raise ValueError("服务商不存在")
        # Serialize with approval and the final per-item reservation. Jobs which
        # have not started another request must obtain fresh consent after edits.
        with db.connect(home) as c:
            c.execute("BEGIN IMMEDIATE")
            if p.get("remove") is True:
                vault.remove(home, provider)
            else:
                data = p["credentials"]
                if not isinstance(data, dict) or set(data) != set(service["fields"]):
                    raise ValueError("凭据字段不正确")
                vault.save(home, provider, data)
            c.execute(
                """UPDATE jobs SET config=json_remove(config,'$.approved'),
                   state=CASE WHEN state IN ('queued','paused')
                        AND EXISTS(SELECT 1 FROM tasks WHERE job=jobs.id AND state='quoted')
                        AND NOT EXISTS(SELECT 1 FROM tasks WHERE job=jobs.id AND state='processing')
                        THEN 'review' ELSE state END,
                   note='凭据已更改或移除，请重新核对剩余上传和费用',updated=?
                   WHERE provider=? AND state IN ('queued','running','paused')
                   AND json_type(config,'$.approved') IS NOT NULL""",
                (db.now(), provider),
            )
        return {"ok": True}
    if route == "purge":
        if p.get("confirm") != "清除本地索引":
            raise ValueError("请输入完整确认文字")
        with db.connect(home) as c:
            if c.execute(
                "SELECT 1 FROM jobs WHERE state IN ('running','queued','paused','review')"
            ).fetchone():
                raise ValueError("请先取消或完成未结束的任务")
        db.purge(home)
        return {"ok": True}
    if route == "status":
        return bridge.status(home)
    with db.connect(home) as c:
        if route == "overview":
            year = p.get("year") or db.get(c, "year", time.localtime().tm_year)
            data = review.overview(c, year)
            cfg = bridge._active(c)
            return data | {
                "year": year,
                "windows": os.name == "nt",
                "demo": db.get(c, "demo", False),
                "permission": cfg,
                "disclosed": c.execute("SELECT count(*) FROM grants WHERE seen=1").fetchone()[0]
                if cfg
                else 0,
                "open_jobs": c.execute(
                    "SELECT count(*) FROM jobs WHERE state IN ('running','queued','review','paused')"
                ).fetchone()[0],
            }
        if route == "project":
            return review.project_view(c, p["year"], p["project"], p.get("offset", 0))
        if route == "environment":
            return _environment(home, c)
        if route == "channels":
            from . import triage

            return triage.local_page(c, p)
        if route == "protected_export":
            from . import protection

            year = review.integer(p["year"], 1900, 2100)
            folder = Path(home) / "protected"
            folder.mkdir(mode=0o700, exist_ok=True)
            return protection.export(c, year, folder / f"年迹-{year}-{secrets.token_hex(5)}.dpapi")
        if route == "compare":
            return jobs.compare(c, p)
        if route == "jobs":
            return jobs.reports(c, p.get("offset", 0))
        if route == "items":
            return jobs.items(c, **p)
        if route == "search":
            return review.search(c, p, facts=p.get("kind") == "fact")
        if route == "detail":
            return review.detail(c, p["id"])
        if route == "reveal":
            row = c.execute("SELECT source FROM evidence WHERE id=?", (p["id"],)).fetchone()
            if not row or db.get(c, "demo"):
                raise ValueError("演示记录无真实原件")
            return desktop.reveal(home, row[0])
        if route == "save":
            return review.save_fact(c, p)
        if route == "merge":
            return review.merge(c, p["into"], p["other"])
        if route == "merged":
            return [dict(r) for r in c.execute("SELECT * FROM facts WHERE merged_into=?", (p["id"],))]
        if route == "preview":
            return bridge.preview(c, p)
        if route == "grant":
            if p.get("ack") is not True:
                raise ValueError("须由本人确认模型服务处理范围")
            # A confirmed replacement must never silently keep a broader grant
            # when the new filters match nothing or are invalid. Keep preview
            # and unconfirmed requests entirely outside this transaction.
            c.execute("BEGIN IMMEDIATE")
            previous = bool(bridge._active(c))
            try:
                return bridge.grant(c, p)
            except (ValueError, TypeError, KeyError, OverflowError) as exc:
                bridge.revoke(c)
                c.commit()
                reason = str(exc)[:120] if isinstance(exc, ValueError) else "请检查授权范围与年份"
                notice = "已撤销原授权，未开放新范围" if previous else "未开放资料"
                raise ValueError(f"{reason}。{notice}。") from None
        if route == "revoke":
            bridge.revoke(c)
            return {"ok": True}
        if route == "export":
            return review.export(c, p["year"])
    raise ValueError("没有此本地操作")


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def handle(self):
        # Closing or navigating away from a page can interrupt header/body writes.
        # Do not log partial loopback requests or respond again on a dead socket.
        with contextlib.suppress(ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            super().handle()

    def log_message(self, *args):
        pass

    def _send(self, code, body=b"", mime="application/json"):
        self.send_response(code)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; connect-src 'self'",
        )
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def _host(self):
        return self.headers.get_all("Host") == [self.server.host]

    def do_GET(self):
        if not self._host():
            return self._send(403)
        if self.path not in ASSETS:
            return self._send(404)
        name, mime = ASSETS[self.path]
        self._send(200, (STATIC / name).read_bytes(), mime)

    def do_POST(self):
        token = self.headers.get("X-YearTrace", "")
        if (
            not self._host()
            or self.headers.get("Origin") != "http://" + self.server.host
            or not token.isascii()
            or not secrets.compare_digest(token, self.server.token)
            or self.headers.get_content_type() != "application/json"
            or "Transfer-Encoding" in self.headers
        ):
            return self._send(403)
        try:
            n = int(self.headers.get("Content-Length", "-1"))
            if not 0 <= n <= MAX_BODY:
                return self._send(413)
            params = json.loads(self.rfile.read(n))
            if not isinstance(params, dict) or not self.path.startswith("/api/"):
                return self._send(400)
            result = dispatch(self.server, self.path[5:], params)
            self._send(200, db.dump(result).encode())
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as e:  # noqa: BLE001 - never expose a traceback or credentials to the page.
            msg = (
                jobs._error(e)
                if isinstance(e, (ValueError, OSError))
                else "本机请求失败，请检查输入或运行诊断（" + type(e).__name__ + "）"
            )
            self._send(400, db.dump({"error": msg}).encode())


def create_server(home, port=0):
    server = ThreadingHTTPServer(("127.0.0.1", review.integer(port, 0, 65535)), Handler)
    server.host = f"127.0.0.1:{server.server_port}"
    server.token = secrets.token_urlsafe(32)
    server.home = Path(home)
    server.worker = jobs.Worker(server.home)
    return server


def _reuse(home, browse):
    try:
        info = json.loads((home / "session.json").read_text("utf-8"))
        port = review.integer(info["port"], 1, 65535)
        token = info["token"]
        if (
            not isinstance(token, str)
            or len(token) != 43
            or not all(ch.isalnum() or ch in "_-" for ch in token)
        ):
            return False
        url = f"http://127.0.0.1:{port}"
        with contextlib.closing(http.client.HTTPConnection("127.0.0.1", port, timeout=1)) as conn:
            conn.request(
                "POST",
                "/api/status",
                b"{}",
                {"Origin": url, "Content-Type": "application/json", "X-YearTrace": token},
            )
            if conn.getresponse().status != 200:
                return False
        _open(url + "/#" + token, browse)
        return True
    except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
        return False


def _open(url, browse):
    print("年迹已启动。请勿分享含有本次授权令牌的地址。", flush=True)
    if not browse or not webbrowser.open(url):
        print(url, flush=True)


def serve(home, port=0, browse=True):
    home = Path(home)
    lock = jobs.worker_lock(home)
    with contextlib.ExitStack() as stack:
        try:
            stack.enter_context(lock)
        except ValueError:
            if _reuse(home, browse):
                return
            raise
        server = create_server(home, port)
        stack.callback(server.server_close)
        session = home / "session.json"
        session.unlink(missing_ok=True)
        with os.fdopen(
            os.open(session, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "w", encoding="utf-8"
        ) as f:
            f.write(db.dump({"port": server.server_port, "token": server.token}))
        stack.callback(session.unlink, missing_ok=True)
        server.worker.start()
        stack.callback(server.worker.close)
        _open("http://" + server.host + "/#" + server.token, browse)
        server.serve_forever(0.25)
