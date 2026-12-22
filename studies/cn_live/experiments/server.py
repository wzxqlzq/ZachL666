"""Local trade journal. Only a requested close runs the existing paper entry."""

import argparse
from contextlib import closing
import fcntl
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import mimetypes
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
from tempfile import NamedTemporaryFile
from threading import Event, Lock, Thread

from studies import manage
from .alerts import Alerts, settings
from .ledger import Ledger, now, require
from ..strategies.bridge import BASE, Bridge, CODE, STORE, STUDY, publish, read_close

WEB = CODE / "web"
ASSETS = {"/": "index.html", "/app.js": "app.js", "/style.css": "style.css"}


def can_close(offline, day):
    t = now()
    return (
        not offline and t.weekday() < 5 and t.hour >= 16 and day < t.date().isoformat()
    )


class App:
    def __init__(self, ledger, offline=False, mail=None):
        self.bridge = Bridge(ledger)
        self.alerts = Alerts(ledger, None if offline else mail)
        self.sync_lock = Lock()
        self.refresh = Event()
        self.closing = Event()
        self.close_error = ""
        self.offline = offline
        self.error = ""

    def notify(self, stopped):
        while not stopped.is_set():
            try:
                processed = self.alerts.deliver()
            except Exception:
                logging.error("发信队列处理失败，请检查账本和邮件状态")
                processed = False
            stopped.wait(1 if processed else 4)

    def worker(self, stopped):
        last = None
        while not stopped.is_set():
            try:
                with self.sync_lock:
                    self.bridge.follow()
                    self.error = ""
                t = now()
                trading = t.weekday() < 5 and (
                    930 <= t.hour * 100 + t.minute <= 1130
                    or 1300 <= t.hour * 100 + t.minute <= 1501
                )
                manual = self.refresh.is_set()
                if not self.offline and (manual or (trading and last != t.minute)):
                    self.bridge.refresh_quotes()
                    self.refresh.clear()
                    last = t.minute
            except Exception:
                logging.exception("同步失败")
                self.error = "同步失败，保留上次结果。请查看服务日志并检查封存文件"
            stopped.wait(3)

    def start_close(self, number):
        with self.sync_lock:
            require(not self.closing.is_set(), "收盘正在运行")
            self.bridge.follow()
            current = self.bridge.current["paper"]
            require(current["number"] == number, "收盘编号已变化，请刷新")
            require(
                can_close(self.offline, current["asof"]),
                "仅在新交易日 16 点后可运行收盘",
            )
            self.closing.set()
            self.close_error = ""
            Thread(target=self.run_close, args=(number,), daemon=False).start()

    def run_close(self, number):
        try:
            subprocess.run(
                [
                    sys.executable,
                    "-B",
                    "-m",
                    "studies.cn_live.experiments.server",
                    "--close",
                    number,
                ],
                check=True,
                cwd=manage.ROOT,
            )
            with self.sync_lock:
                self.bridge.follow()
        except Exception:
            logging.exception("收盘失败")
            self.close_error = (
                "收盘失败，未切换至新一期。请核对交易日、上期编号和本次 close.log"
            )
        finally:
            self.closing.clear()

    def post(self, path, data):
        require(isinstance(data, dict), "请求格式不正确")
        if path == "/api/manual":
            self.bridge.ledger.manual(data, self.bridge.current["feed"]["names"])
        elif path == "/api/resolve":
            self.bridge.ledger.resolve(data)
        elif path == "/api/funds":
            self.bridge.ledger.funds(data)
        elif path == "/api/alerts":
            self.alerts.toggle(data.get("enabled"))
        elif path == "/api/refresh":
            require(not self.offline, "当前为离线模式")
            self.refresh.set()
        elif path == "/api/close":
            self.start_close(data.get("number"))
        elif path == "/api/import":
            with self.sync_lock:
                require(not self.closing.is_set(), "请等待当前收盘任务结束")
                if data.get("number") != self.bridge.current["paper"]["number"]:
                    publish(data.get("number"), self.bridge.current)
                    self.bridge.follow()
                self.close_error = ""
        else:
            raise ValueError("未知接口")

    def state(self):
        data = self.bridge.state()
        return dict(
            **data,
            alerts=self.alerts.state(),
            error=self.error or self.close_error,
            closing=self.closing.is_set(),
            canClose=can_close(self.offline, data["day"]),
            offline=self.offline,
            refreshing=self.refresh.is_set(),
        )


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        if args and isinstance(args[0], str) and args[0].startswith("POST"):
            logging.info(fmt, *args)

    def reply(self, status, body, mime="application/json"):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )
        self.end_headers()
        self.wfile.write(body)

    def handle_api(self, post=False):
        host = self.headers.get("Host")
        port = self.server.server_port
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
            return self.reply(403, {"error": "仅允许本地访问"})
        try:
            app = self.server.app
            if post:
                if (
                    self.headers.get("Origin") != "http://" + host
                    or self.headers.get_content_type() != "application/json"
                    or self.headers.get("X-Ledger") != "local"
                ):
                    return self.reply(403, {"error": "无效的请求来源"})
                size = int(self.headers.get("Content-Length", 0))
                require(0 < size <= 4096, "请求大小不合法")
                app.post(self.path, json.loads(self.rfile.read(size)))
            elif self.path in ASSETS:
                file = WEB / ASSETS[self.path]
                return self.reply(
                    200, file.read_bytes(), mimetypes.guess_type(file.name)[0]
                )
            elif self.path != "/api/state":
                return self.reply(404, {"error": "页面不存在"})
            return self.reply(200, app.state())
        except (ValueError, KeyError, FileNotFoundError, TypeError, IndexError) as err:
            self.reply(
                400,
                {
                    "error": str(err)
                    if isinstance(err, ValueError)
                    else "数据不完整，请检查编号和来源"
                },
            )
        except Exception:
            logging.exception("处理请求失败")
            self.reply(500, {"error": "请求失败，请刷新核对记录并检查运行日志"})

    def do_GET(self):
        self.handle_api()

    def do_POST(self):
        self.handle_api(True)


def resume(dest, number):
    require(re.fullmatch("[0-9]{3,9}", number), "请指定正确的工作台运行编号")
    src = manage.local("results", STUDY, number, "account.sqlite")
    require(src.is_file() and src.stat().st_nlink == 1 and dest != src, "找不到原账户")
    with closing(sqlite3.connect(src.as_uri() + "?mode=ro", uri=True)) as old:
        with closing(sqlite3.connect(dest)) as new:
            old.backup(new)
            require(
                new.execute("PRAGMA integrity_check").fetchone()[0] == "ok",
                "账本校验失败",
            )


def close(root, prior, options):
    """Run the existing daily entry once and use only the returned, successful ID."""
    require(re.fullmatch("[0-9]{3,9}", prior), "请指定上次模拟盘编号")
    previous = read_close(BASE)
    while previous["paper"]["number"] != prior:
        previous = read_close(
            STORE / "reference" / ("after_" + previous["paper"]["number"]), previous
        )
    require(
        not (CODE / "references" / f"after_{prior}.sha256").exists(),
        "已完成此次续记，请使用下一个编号",
    )
    with (root / "close.log").open("x") as log:
        result = subprocess.run(
            ["bash", "studies/portable_selection/paper.sh", prior, *options],
            stdout=log,
            stderr=subprocess.STDOUT,
        )
    report = (root / "close.log").read_text()
    print(report)
    result.check_returncode()
    path = Path(report.splitlines()[0]).resolve()
    require(
        path.parent == manage.ROOT / "results" / "portable_selection", "收盘路径不符"
    )
    publish(path.name, previous)
    print("已同步收盘编号", path.name)


def service_checkpoint(number, folder=Path("/var/lib/cn-live/ledger")):
    """Only point the service at a verified, bound account, never a failed run."""
    with NamedTemporaryFile(dir=folder, mode="w", delete=False) as checkpoint:
        checkpoint.write(f"CN_LIVE_PREVIOUS={number}\n")
        checkpoint.flush()
        os.fsync(checkpoint.fileno())
    os.replace(checkpoint.name, folder / "previous.env")


def main():
    cli = argparse.ArgumentParser()
    cli.add_argument("--port", type=int, default=8765)
    cli.add_argument("--previous", help="上次实盘工作台编号")
    cli.add_argument("--offline", action="store_true")
    cli.add_argument(
        "--managed", action="store_true", help="更新本工作台的 systemd 续记编号"
    )
    cli.add_argument("--close", help="续记一天，传入上次成功的模拟盘编号")
    cli.add_argument("--day")
    cli.add_argument("--verified-csv", type=Path)
    args = cli.parse_args()
    root = manage.new_run(STUDY)
    print("本次运行", root, flush=True)
    shutil.copytree(CODE, root / "source", ignore=shutil.ignore_patterns("__pycache__"))
    with (root / "config.json").open("x") as f:
        json.dump(dict(argv=sys.argv, python=sys.version), f)
    logging.basicConfig(
        filename=root / "app.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    if args.close:
        flags = ["--day", args.day] if args.day else []
        if args.verified_csv:
            flags.extend(["--verified-csv", str(args.verified_csv.resolve())])
        with Path(__file__).open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            close(root, args.close, flags)
        return
    with (CODE / "run.sh").open("rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        db = root / "account.sqlite"
        if args.previous:
            resume(db, args.previous)
        else:
            others = [f.parent.name for f in STORE.glob("*/account.sqlite")]
            require(
                not others,
                f"已有工作台账本 {sorted(others)}。请指定 --previous 上次账本编号",
            )
        mail = None
        if args.managed and not args.offline:
            try:
                mail = settings()
            except (OSError, ValueError, TypeError, KeyError):
                logging.error("邮件配置异常，已停用发信")
        app = App(Ledger(db), args.offline, mail)
        stopped = Event()
        with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as server:
            server.app = app
            if args.managed:
                service_checkpoint(root.name)
            print(
                f"http://127.0.0.1:{server.server_port}/   下次继续用 bash studies/cn_live/run.sh --previous {root.name}",
                flush=True,
            )
            thread = Thread(target=app.worker, args=(stopped,), daemon=True)
            thread.start()
            if mail:
                Thread(target=app.notify, args=(stopped,), daemon=True).start()
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                stopped.set()
                thread.join(timeout=2)


if __name__ == "__main__":
    main()
