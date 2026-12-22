"""Password verifier and in-memory sessions. Accessed by the nginx frontend only."""

import argparse
from getpass import getpass
from hashlib import scrypt
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import secrets
from tempfile import NamedTemporaryFile
import time

HOST = "127.0.0.1"
PORT = 8766
COOKIE = "__Host-cn_live"
TTL = 12 * 3600
STORE = Path("/var/lib/cn-live-auth/password.json")


def derive(password, salt):
    return scrypt(
        password.encode(), salt=salt, n=2**15, r=8, p=3, maxmem=64 * 1024**2, dklen=32
    )


def save(path, password):
    if not 14 <= len(password) <= 128 or not password.strip():
        raise ValueError("密码须为 14 至 128 个字符")
    salt = secrets.token_bytes(16)
    digest = derive(password, salt)
    with NamedTemporaryFile(dir=path.parent, delete=False, mode="w") as out:
        json.dump({"salt": salt.hex(), "digest": digest.hex()}, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(out.name, path)


def valid(path, password):
    config = json.loads(path.read_bytes())
    return secrets.compare_digest(
        derive(password, bytes.fromhex(config["salt"])), bytes.fromhex(config["digest"])
    )


class Auth(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, token=None):
        self.send_response(status)
        if token is not None:
            self.send_header(
                "Set-Cookie",
                f"{COOKIE}={token}; Path=/; Max-Age={TTL if token else 0}; Secure; HttpOnly; SameSite=Strict",
            )
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def current(self):
        try:
            value = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
            return value.value if value else ""
        except CookieError:
            return ""

    def do_GET(self):
        if self.path != "/check":
            return self.reply(404)
        ok = self.server.sessions.get(self.current(), 0) > time.monotonic()
        self.reply(204 if ok else 401)

    def do_POST(self):
        if (
            self.headers.get("X-Ledger") != "local"
            or self.headers.get_content_type() != "application/json"
        ):
            return self.reply(403)
        sessions = self.server.sessions
        if self.path == "/logout":
            sessions.pop(self.current(), None)
            return self.reply(204, "")
        if self.path != "/session":
            return self.reply(404)
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 4096:
                return self.reply(400)
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                return self.reply(400)
            password = data.get("password")
            if (
                not isinstance(password, str)
                or not 1 <= len(password) <= 128
                or not valid(self.server.password_path, password)
            ):
                return self.reply(401)
            if "newPassword" in data:
                new = data["newPassword"]
                if not isinstance(new, str) or new == password:
                    return self.reply(400)
                save(self.server.password_path, new)
                sessions.clear()
        except (ValueError, TypeError):
            return self.reply(400)
        now = time.monotonic()
        for token in list(sessions):
            if sessions[token] <= now:
                del sessions[token]
        sessions.pop(self.current(), None)
        if len(sessions) >= 20:
            del sessions[min(sessions, key=sessions.get)]
        token = secrets.token_urlsafe(32)
        sessions[token] = now + TTL
        self.reply(204, token)


def serve(path=STORE):
    if not path.is_file():
        raise SystemExit("未设置登录密码")
    with HTTPServer((HOST, PORT), Auth) as http:
        http.sessions = {}
        http.password_path = path
        http.serve_forever()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--reset", action="store_true")
    args = parser.parse_args()
    if args.reset:
        password = getpass("新密码（14–128 字符） ")
        if password != getpass("重复新密码 "):
            raise SystemExit("两次输入不一致")
        save(STORE, password)
    else:
        serve()
