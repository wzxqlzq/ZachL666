from http.server import HTTPServer
from threading import Thread
import secrets
import time

import requests

from studies.cn_live.deploy.auth import Auth, COOKIE, save, valid
from studies.cn_live.experiments.server import service_checkpoint


def test_service_checkpoint_is_explicit(tmp_path):
    service_checkpoint("002", tmp_path)
    service_checkpoint("009", tmp_path)
    assert (tmp_path / "previous.env").read_text() == "CN_LIVE_PREVIOUS=009\n"


def test_two_devices_rotation_and_logout(tmp_path):
    store = tmp_path / "password.json"
    initial, updated = secrets.token_urlsafe(18), secrets.token_urlsafe(18)
    save(store, initial)
    assert initial not in store.read_text()
    assert store.stat().st_mode & 0o077 == 0
    with HTTPServer(("127.0.0.1", 0), Auth) as http:
        http.sessions = {}
        http.password_path = store
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{http.server_port}"
        headers = {"X-Ledger": "local"}

        def post(**data):
            return requests.post(
                base + "/session", headers=headers, json=data, timeout=5
            )

        def check(cookie):
            return requests.get(
                base + "/check", headers={"Cookie": cookie}, timeout=5
            ).status_code

        try:
            assert check("") == 401
            assert post(password="invalid").status_code == 401
            first = post(password=initial)
            assert first.status_code == 204
            cookie = first.headers["Set-Cookie"]
            assert all(
                flag in cookie
                for flag in (COOKIE, "Secure", "HttpOnly", "SameSite=Strict", "Path=/")
            )
            first_token = cookie.split(";")[0]
            second_token = post(password=initial).headers["Set-Cookie"].split(";")[0]
            assert check(first_token) == check(second_token) == 204
            assert post(password=initial, newPassword="short").status_code == 400
            changed = post(password=initial, newPassword=updated)
            assert changed.status_code == 204
            new_token = changed.headers["Set-Cookie"].split(";")[0]
            assert check(first_token) == check(second_token) == 401
            assert not valid(store, initial) and valid(store, updated)
            assert check(new_token) == 204
            requests.post(
                base + "/logout",
                json={},
                headers={**headers, "Cookie": new_token},
                timeout=5,
            ).raise_for_status()
            assert check(new_token) == 401
            http.sessions["expired"] = time.monotonic() - 1
            assert check(COOKIE + "=expired") == 401
        finally:
            http.shutdown()
            thread.join()
