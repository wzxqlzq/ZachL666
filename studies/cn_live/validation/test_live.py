from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import ThreadingHTTPServer
import json
from threading import Thread
from uuid import uuid4

import pytest
import requests

from studies import manage
from studies.cn_live.experiments import server
from studies.cn_live.experiments.ledger import Ledger, TZ, amount, shares
from studies.cn_live.strategies import bridge

SYMBOL = "600015.SSE"
MARKET = {SYMBOL: {"price": amount("12")}}
DAY = "2026-12-21"


def ticket(side="BUY", day=DAY, qty=500):
    return dict(
        symbol=SYMBOL,
        reason="entry",
        signal="2026-12-18",
        day=day,
        submitted=qty,
        limit=10.2,
        side=side,
    )


def signals(ticket, number="075", preview=False):
    m = dict(
        orders=[] if preview else [ticket], conditional=[ticket] if preview else []
    )
    return list(bridge.tickets(dict(number=number, asof=DAY, guard02=m, auction=m)))


@pytest.fixture
def ledger(tmp_path):
    return Ledger(tmp_path / "test.db")


def propose(ledger, side="BUY", n=500):
    data = dict(key=str(uuid4()), symbol=SYMBOL, side=side, qty=n, price="10")
    ledger.manual(data, MARKET)
    return data


def confirm(ledger, n=300, px="10", fee="0", action="confirm"):
    view = ledger.state(MARKET)
    t = view["trades"][0]
    return dict(
        version=view["funds"]["version"],
        id=t["id"],
        signal=t["signal"],
        source=t["source"],
        action=action,
        price=px,
        qty=n,
        fee=fee,
    )


def funding(ledger, kind, value, note=""):
    return dict(
        key=str(uuid4()),
        kind=kind,
        amount=value,
        note=note,
        version=ledger.state(MARKET)["funds"]["version"],
    )


def test_cash_fills_fees_calibration_and_reopen(ledger):
    first = ledger.state(MARKET)["funds"]
    assert first["cash"] is first["assets"] is None
    ledger.funds(funding(ledger, "deposit", "10000.01", "首笔"))
    start = ledger.state(MARKET)["funds"]
    propose(ledger)
    assert ledger.state(MARKET)["funds"] == start
    ledger.resolve(confirm(ledger, action="skip"))
    assert ledger.state(MARKET)["funds"] == start
    propose(ledger)
    stale = funding(ledger, "calibrate", "200")
    ledger.resolve(confirm(ledger, 300, "10", "5"))
    with pytest.raises(ValueError, match="已更新"):
        ledger.funds(stale)
    ledger.funds(funding(ledger, "withdraw", "1000.01"))
    propose(ledger, "SELL", 100)
    ledger.resolve(confirm(ledger, 100, "12", "3"))
    before = ledger.state(MARKET)
    assert before["funds"]["cash"] == amount("7192")
    assert before["funds"]["assets"] == amount("9592")
    assert before["total"] == amount("592")
    ledger.funds(funding(ledger, "calibrate", "7000.50"))
    ledger.funds(funding(ledger, "deposit", "99.50"))
    after = Ledger(ledger.path).state(MARKET)
    assert after["total"] == before["total"]
    assert after["positions"] == before["positions"]
    funds = after["funds"]
    assert funds["cash"] == amount("7100")
    assert funds["assets"] == amount("9500")
    assert funds["net"] == amount("9099.50")
    assert [r["kind"] for r in funds["history"]] == [
        "deposit",
        "calibrate",
        "SELL",
        "withdraw",
        "BUY",
        "deposit",
    ]
    assert funds["history"][1]["delta"] == -amount("191.50")
    assert funds["history"][-1]["note"] == "首笔"
    assert funds["history"][-2]["balance"] == amount("6995.01")
    changed = ledger.state({SYMBOL: {"price": amount("13")}})["funds"]
    assert changed["cash"] == funds["cash"]
    assert changed["assets"] == amount("9700")


def test_existing_ledger_opening_calibration_preserves_fills(ledger):
    propose(ledger)
    ledger.resolve(confirm(ledger, 100, "10", "5"))
    with ledger.transaction() as db:
        db.execute("DROP TABLE cash_events")  # Recreate the pre-upgrade schema.
    ledger = Ledger(ledger.path)
    previous = ledger.state(MARKET)
    assert previous["funds"]["cash"] is previous["funds"]["assets"] is None
    with pytest.raises(ValueError, match="首次校准"):
        ledger.funds(funding(ledger, "deposit", "2000"))
    ledger.funds(funding(ledger, "calibrate", "0"))
    view = ledger.state(MARKET)
    assert view["total"] == previous["total"]
    assert view["funds"]["assets"] == amount("1200")
    assert view["funds"]["net"] == view["funds"]["cash"] == 0
    assert view["funds"]["history"][0]["delta"] is None
    assert view["funds"]["history"][1]["balance"] is None
    propose(ledger, "SELL", 100)
    ledger.resolve(confirm(ledger, 100, "11", "3"))
    assert ledger.state(MARKET)["funds"]["cash"] == amount("1097")


def test_stale_fill_after_calibration(ledger):
    propose(ledger)
    old = confirm(ledger)
    ledger.funds(funding(ledger, "calibrate", "5000"))
    with pytest.raises(ValueError, match="已更新"):
        ledger.resolve(old)
    assert ledger.state(MARKET)["trades"][0]["status"] == "pending"
    assert ledger.state(MARKET)["funds"]["cash"] == amount("5000")
    ledger.resolve(confirm(ledger))
    assert ledger.state(MARKET)["funds"]["cash"] == amount("2000")


def test_cash_rollback_and_exact_balance(ledger):
    with pytest.raises(ValueError, match="首次校准"):
        ledger.funds(funding(ledger, "withdraw", "1"))
    ledger.funds(funding(ledger, "calibrate", "10.10"))
    before = ledger.state(MARKET)["funds"]
    with pytest.raises(ValueError, match="不足"):
        ledger.funds(funding(ledger, "withdraw", "10.11"))
    propose(ledger)
    with pytest.raises(ValueError, match="不足"):
        ledger.resolve(confirm(ledger, 1, "10.0001", "0.10"))
    assert ledger.state(MARKET)["funds"] == before
    assert ledger.state(MARKET)["trades"][0]["status"] == "pending"
    ledger.resolve(confirm(ledger, 1, "10", "0.10"))
    assert ledger.state(MARKET)["funds"]["cash"] == 0
    ledger.funds(funding(ledger, "calibrate", "5"))
    ledger.funds(funding(ledger, "withdraw", "5"))
    assert ledger.state(MARKET)["funds"]["cash"] == 0


@pytest.mark.parametrize(
    "kind,value",
    [
        ("deposit", 0),
        ("withdraw", "0.00"),
        ("calibrate", "-1"),
        ("deposit", "1.234"),
        ("deposit", "1e3"),
        ("calibrate", "NaN"),
        ("calibrate", "100000000000"),
        ("BUY", 1),
        ("deposit", None),
    ],
)
def test_reject_invalid_cash(ledger, kind, value):
    with pytest.raises(ValueError):
        ledger.funds(funding(ledger, kind, value))
    assert ledger.state(MARKET)["funds"]["history"] == []


def test_cash_concurrency_and_retry(ledger):
    data = funding(ledger, "deposit", "250")
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(ledger.funds, [data, data]))
    with pytest.raises(ValueError, match="请求编号"):
        ledger.funds(dict(data, amount="100"))
    with pytest.raises(ValueError, match="备注"):
        ledger.funds(funding(ledger, "deposit", "100", "0" * 81))
    with pytest.raises(ValueError, match="已更新"):
        ledger.funds(dict(data, key=str(uuid4()), version=None))

    def attempt(request):
        try:
            ledger.funds(request)
            return True
        except ValueError as err:
            assert "已更新" in str(err)
            return False

    requests = [funding(ledger, "withdraw", "50") for _ in range(2)]
    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(attempt, requests)) == 1
    ledger.funds(data)
    assert ledger.state(MARKET)["funds"]["cash"] == amount("200")


def test_preview_merges_opening_update_without_double_count(ledger):
    ledger.ingest("075", "a", "2026-12-18", signals(ticket(), preview=True))
    before = confirm(ledger)
    view = ledger.state(MARKET)
    assert view["positions"][0]["projected"] == 0 and view["value"] == 0
    assert "未校准" in view["trades"][0]["explanation"]
    ledger.ingest("088", "b", DAY, signals(ticket(qty=400), "088"))
    ledger.ingest("088", "b", DAY, [])
    with pytest.raises(ValueError, match="有更新"):
        ledger.resolve(before)
    ledger.resolve(confirm(ledger, 250, "9.88", "5"))
    view = Ledger(ledger.path).state(MARKET)
    assert len(view["trades"]) == 1 and view["trades"][0]["planned_qty"] == 0
    assert view["positions"][0]["qty"] == 250 and view["total"] == amount("525")
    with pytest.raises(ValueError, match="已处理"):
        ledger.resolve(confirm(ledger))
    with pytest.raises(ValueError, match="不一致"):
        ledger.ingest("088", "corrupt", DAY, [])


def test_opening_fill_after_confirmation_preserves_real_price(ledger):
    ledger.ingest("075", "a", "2026-12-18", signals(ticket(), preview=True))
    ledger.resolve(confirm(ledger, 150, "10.1025"))
    ledger.ingest("088", "b", DAY, signals(ticket(qty=400), "088"))
    assert ledger.state(MARKET)["positions"][0]["cost"] == amount("10.1025") * 150


def test_weighted_basis_partial_exit_and_flat(ledger):
    for q, px in [(300, "10"), (200, "11")]:
        propose(ledger)
        ledger.resolve(confirm(ledger, q, px, "5"))
    propose(ledger, "SELL", 500)
    ledger.resolve(confirm(ledger, 100, "12", "6"))
    view = ledger.state(MARKET)
    assert view["positions"][0]["cost"] == amount("4168")
    assert view["realized"] == amount("152")
    assert view["unrealized"] == amount("632")
    propose(ledger, "SELL", 400)
    ledger.resolve(confirm(ledger, 400, "9", "5"))
    view = ledger.state(MARKET)
    assert view["positions"] == []
    assert view["total"] == view["realized"] == -amount("421")


def test_duplicate_request_and_skipped(ledger):
    data = propose(ledger)
    ledger.manual(data, MARKET)
    ledger.resolve(confirm(ledger, action="skip"))
    view = ledger.state(MARKET)
    assert len(view["trades"]) == 1 and not view["positions"] and view["total"] == 0


def test_concurrent_confirmation_once(ledger):
    propose(ledger)
    data = confirm(ledger)

    def attempt(_):
        try:
            ledger.resolve(data)
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(attempt, range(2))) == 1
    assert ledger.state(MARKET)["positions"][0]["qty"] == 300


def test_reject_short_and_rollback(ledger):
    with pytest.raises(ValueError):
        propose(ledger, "SELL")
    propose(ledger)
    ledger.resolve(confirm(ledger))
    propose(ledger, "SELL", 300)
    with pytest.raises(ValueError, match="超过"):
        ledger.resolve(confirm(ledger, 301))
    state = ledger.state(MARKET)
    assert (
        state["positions"][0]["qty"] == 300
        and state["trades"][0]["status"] == "pending"
    )


@pytest.mark.parametrize(
    "bad", ["", None, 0, -4, "1e3", "0.00001", "-1", "NaN", "inf", True, {}, []]
)
def test_bad_inputs(bad):
    with pytest.raises(ValueError):
        shares(bad)
    with pytest.raises(ValueError):
        amount(bad)


def test_future_order_and_no_size(ledger):
    assert signals(ticket(qty=0)) == []
    ledger.ingest("075", "a", DAY, signals(ticket(day="2099-01-01"), preview=True))
    with pytest.raises(ValueError, match="提前"):
        ledger.resolve(confirm(ledger))


def test_quotes_accept_only_matching_codes_and_current_day():
    now = datetime(2026, 12, 21, 13, 35, tzinfo=TZ)

    def line(ts):
        return (
            'v_sh600015="'
            + "~".join(["1", "股票", "600015", "12.01", "12"] + [""] * 25 + [ts])
            + '";'
        )

    body = line("20261218150000") + line("20261221133600")
    args = ({"600015": "sh600015"}, now)
    assert not bridge.parse_quotes(body, *args)
    data = bridge.parse_quotes(body + line("20261221133500"), *args)
    assert data["sh600015"]["price"] == 120100


def test_reject_foreign_web_write(ledger):
    with ThreadingHTTPServer(("127.0.0.1", 0), server.Handler) as http:
        http.app = server.App(ledger, offline=True)
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{http.server_port}"
            headers = {"Origin": "https://example.org", "X-Ledger": "local"}
            assert (
                requests.post(
                    url + "/api/manual", headers=headers, json={}, timeout=3
                ).status_code
                == 403
            )
            assert (
                requests.get(
                    url + "/api/state", headers={"Host": "example.org"}, timeout=3
                ).status_code
                == 403
            )
            assert (
                requests.get(url + "/../account.sqlite", timeout=3).status_code == 404
            )
        finally:
            http.shutdown()
            thread.join()


def test_close_bridge_and_restart(tmp_path, monkeypatch):
    # A synthetic incremental close uses the same signature and snapshot path
    # as a published daily account. Write only in this test's temp directory.
    code = tmp_path / "studies/cn_live"
    store = tmp_path / "results/cn_live"
    code.mkdir(parents=True)
    (code / "README.md").touch()
    source = tmp_path / "results/portable_selection/085"
    source.mkdir(parents=True)
    monkeypatch.setattr(manage, "ROOT", tmp_path)
    monkeypatch.setattr(bridge, "CODE", code)
    monkeypatch.setattr(bridge, "STORE", store)
    monkeypatch.setattr(server, "STORE", store)
    monkeypatch.setattr(server, "CODE", code)
    later = datetime(2026, 12, 22, 17, tzinfo=TZ)
    monkeypatch.setattr(bridge, "now", lambda: later)
    monkeypatch.setattr(server, "now", lambda: later)
    root = store / "001"
    root.mkdir(parents=True)
    app = server.App(Ledger(root / "account.sqlite"))
    old = app.bridge.current
    assert app.state()["canClose"]
    d = "2026-12-22"
    p = old["paper"]
    feed = old["feed"]
    updated = dict(
        p,
        number="085",
        asof=d,
        previous="075",
        previous_lock=old["digest"],
        watch=[dict(r, day=d) for r in p["watch"]],
        guard02=dict(p["guard02"], conditional=[ticket(day="2026-12-23")]),
    )
    ext = dict(
        feed,
        days=feed["days"] + [d],
        rows=feed["rows"] + [dict(r, day=d) for r in feed["rows"] if r["day"] == DAY],
    )
    for name, x in [("paper.json", updated), ("feed.json", ext)]:
        (source / name).write_text(json.dumps(x))
    (source / "rules.json").write_bytes((bridge.BASE / "rules.json").read_bytes())
    hashes = {p.name: manage.digest(p) for p in source.iterdir()}
    (source / "account.sha256.json").write_text(json.dumps(hashes))

    def mock_run(cmd, stdout, **kwargs):
        assert cmd[-1] == "075"
        print(source, file=stdout)
        return server.subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(server.subprocess, "run", mock_run)
    server.close(root, "075", [])
    app.bridge.follow()
    state = app.state()
    assert state["number"] == "085" and state["positions"][0]["projected"] == 0
    assert state["value"] == 0 and len(state["trades"]) == 1
    with pytest.raises(ValueError, match="已完成"):
        server.close(root, "075", [])
    (source / "paper.json").write_bytes(b"broken")
    assert manage.verify("cn_live")
    dest = tmp_path / "resume.sqlite"
    server.resume(dest, "001")
    assert server.App(Ledger(dest)).state() == state
    with pytest.raises(ValueError, match="仅在"):
        app.start_close("085")


def test_delayed_quotes_keep_last_mark_and_do_not_change_signals(ledger, monkeypatch):
    app = server.App(ledger)
    propose(ledger)
    ledger.resolve(confirm(ledger, 100, "6.70"))
    original = app.state()
    quote = dict(price=70000, prev=67900, at=DAY + " 15:00:02", halted=False)
    monkeypatch.setattr(bridge, "quotes", lambda symbols: {SYMBOL: quote})
    app.bridge.refresh_quotes()
    assert app.state()["total"] == amount("30")
    assert app.state()["watch"] == original["watch"]
    assert app.state()["trades"] == original["trades"]

    def timeout(symbols):
        raise requests.Timeout()

    monkeypatch.setattr(bridge, "quotes", timeout)
    app.bridge.refresh_quotes()
    assert app.state()["issue"] and app.state()["total"] == amount("30")


def test_duplicate_web_close_rejected(ledger, monkeypatch):
    app = server.App(ledger)
    monkeypatch.setattr(server, "can_close", lambda offline, day: True)
    app.closing.set()
    with pytest.raises(ValueError, match="正在运行"):
        app.post("/api/close", dict(number="075"))
    app.closing.clear()
    with pytest.raises(ValueError, match="编号已变化"):
        app.post("/api/close", dict(number="074"))
    monkeypatch.setattr(server, "can_close", lambda offline, day: False)
    with pytest.raises(ValueError, match="交易日"):
        app.post("/api/close", dict(number=app.state()["number"]))
