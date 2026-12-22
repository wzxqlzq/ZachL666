"""Run the study manager in an isolated synthetic workspace, without market data."""

from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
from shutil import copyfile
import subprocess
import sys

import pytest

from studies import mining


def load(path):
    return json.loads(path.read_bytes())


def save(path, obj):
    path.write_text(json.dumps(obj), encoding="utf-8")


@pytest.fixture
def project(tmp_path):
    src = Path(__file__).parents[1] / "studies"
    tools = tmp_path / "studies"
    tools.mkdir()
    for name in ["manage.py", "mining.py"]:
        copyfile(src / name, tools / name)

    def call(*argv, fail=False):
        r = subprocess.run(
            [sys.executable, "-B", "studies/manage.py", *argv],
            cwd=tmp_path,
            capture_output=True,
            text=True,
        )
        if fail:
            assert r.returncode == 2, r
            return r.stderr
        assert r.returncode == 0, r.stderr
        return Path(r.stdout.strip())

    study = call("init", "example")
    (study / "strategies/model.py").write_text("# synthetic\n")
    data = tmp_path / "datasets"
    data.mkdir()
    save(data / "data.json", {"version": "synthetic"})
    cfg = load(src / "mining.example.json")
    # Compact synthetic calendar for command tests, without accessing production releases.
    days = [cfg["windows"]["warmup"]]
    for k in ("train", "validation", "test"):
        start, end = cfg["windows"][k]
        days += [
            start,
            *[
                (date.fromisoformat(start) + timedelta(days=i)).isoformat()
                for i in range(1, 15)
            ],
            end,
        ]
    save(data / "dates.json", days)
    cfg.update(
        hypothesis="test",
        failure="test",
        universe="synthetic",
        costs="synthetic",
        stability="neighbours",
        stress="synthetic",
        calendar="datasets/dates.json",
        inputs=["datasets/data.json"],
        code=["strategies/model.py"],
        baseline={"value": 0},
        candidates={f"c{i}": {"value": i} for i in range(1, 6)},
        trial_budget=5,
        objective={"min_sharpe": 0},
        paper={"min_trades": 1, "review": "monthly", "stop": "risk"},
    )
    plan = study / "mining/batch.json"
    save(plan, cfg)

    def start(stage="train", previous=None, *extra, fail=False):
        prior = ["--previous", previous.name] if previous else []
        return call(
            "new-run",
            "example",
            "--mining",
            "batch",
            "--stage",
            stage,
            *prior,
            *extra,
            fail=fail,
        )

    return call, start, plan


def evidence(root):
    ticket = load(root / "scope.json")
    conf = ticket["registration"]["plan"]
    names = ticket["candidates"]
    segments = {}
    for k, days in ticket["dates"].items():
        accounts = {}
        for i, name in enumerate(["baseline", *names]):
            track = [
                conf["capital"] * (1 + (t + 1) * i / 5000 + (-1) ** t / 1000)
                for t in range(len(days))
            ]
            accounts[name] = {
                mode: dict(nav=track.copy(), fills=2) for mode in conf["execution"]
            }
        segments[k] = dict(dates=days, as_of=days[-1], accounts=accounts)
    checks = "pit orders accounting exceptions neighbours costs duplicates 2013 2014 2015 stress annual benchmark recovery rolling turnover concentration uncertainty".split()
    return dict(
        scope_sha256=sha256((root / "scope.json").read_bytes()).hexdigest(),
        segments=segments,
        checks={k: "synthetic" for k in checks},
        checks_passed=True,
        stability=dict.fromkeys(names, True),
    )


def finish(call, root, data=None):
    save(root / "evidence.json", data or evidence(root))
    return load(call("seal", "example", root.name))


def test_fixed_workflow_and_forward_only(project):
    call, start, _ = project
    normal = call("new-run", "example")
    assert "普通编号" in call("seal", "example", normal.name, fail=True)
    assert "mining" in call("new-run", "example", "--stage", "train", fail=True)
    train = start()
    start(fail=True)
    start("validation", train, fail=True)
    outcome = finish(call, train)
    assert outcome["status"] == "pass" and outcome["selected"] == ["c5", "c4", "c3"]
    assert "跳过" in start("test", train, fail=True)
    val = start("validation", train)
    assert load(val / "scope.json")["candidates"] == outcome["selected"]
    winner = finish(call, val)
    assert winner["selected"] == ["c3"]
    test = start("test", val)
    assert set(load(test / "scope.json")["dates"]) == {"test", "full"}
    assert finish(call, test)["status"] == "pass"
    start("paper", test, "--first", "2020-01-01", "--until", "2026-12-31", fail=True)
    forward = start("paper", test, "--first", "2098-01-01", "--until", "2099-01-01")
    ticket = load(forward / "scope.json")
    assert ticket["candidates"] == winner["selected"] and not ticket["dates"]
    assert ticket["observation"]["first"] == "2098-01-01"
    call("seal", "example", forward.name, fail=True)


@pytest.mark.parametrize(
    "field,value",
    [
        ("trial_budget", 4),
        ("shortlist", 4),
        ("execution", ["auction"]),
        ("seen_through", "2026-09-24"),
        ("code", ["../wrong.py"]),
        ("inputs", ["results/other/reference/f/data.csv"]),
        ("objective", {"min_gain": -1}),
        ("version", "annual"),
        ("paper", {}),
    ],
)
def test_registration_restrictions(project, field, value):
    _, start, plan = project
    cfg = load(plan)
    cfg[field] = value
    save(plan, cfg)
    start(fail=True)


def test_invalid_boundaries(project):
    _, start, plan = project
    cfg = load(plan)
    cfg["windows"]["train"][1] = "2016-01-04"
    save(plan, cfg)
    start(fail=True)
    cfg.update(market="US", execution=["us_open"])
    save(plan, cfg)
    assert "重叠" in start(fail=True)


def test_other_markets_define_execution(project):
    call, start, plan = project
    cfg = load(plan)
    cfg.update(market="US", execution=["us_open"])
    save(plan, cfg)
    root = start()
    assert finish(call, root)["status"] == "pass"


def test_reject_unpaired_leaking_incomplete_and_extra_results(project):
    call, start, _ = project
    root = start()

    def reject(data):
        save(root / "evidence.json", data)
        call("seal", "example", root.name, fail=True)
        assert not (root / "decision.json").exists()

    for key in ("baseline", "c1"):
        data = evidence(root)
        del data["segments"]["train"]["accounts"][key]["guard02"]
        reject(data)
    data = evidence(root)
    data["segments"]["train"]["accounts"]["extra"] = {}
    reject(data)
    data = evidence(root)
    data["segments"]["train"]["as_of"] = "2016-05-05"
    reject(data)
    data = evidence(root)
    del data["checks"]["2014"]
    reject(data)
    data = evidence(root)
    data["segments"]["train"]["accounts"]["c2"]["auction"]["nav"].pop()
    reject(data)
    data = evidence(root)
    data["scope_sha256"] = "other"
    reject(data)


def test_failed_duplicated_unstable_and_no_trades(project):
    call, start, _ = project
    root = start()
    data = evidence(root)
    rows = data["segments"]["train"]["accounts"]
    rows["c2"] = rows["c1"]
    rows["c3"] = {"failed": "missing data"}
    rows["c4"]["guard02"]["fills"] = 0
    data["stability"]["c5"] = False
    result = finish(call, root, data)
    assert result["selected"] == ["c1"] and result["duplicates"] == {"c2": "c1"}


def test_rejection_stops_round_and_blocks_repick(project):
    call, start, _ = project
    train = start()
    finish(call, train)
    val = start("validation", train)
    finish(call, val)
    test = start("test", val)
    data = evidence(test)
    name = load(test / "scope.json")["candidates"][0]
    data["segments"]["full"]["accounts"][name]["guard02"]["nav"][0] = 6_999_999
    d = finish(call, test, data)
    assert d["status"] == "reject" and d["selected"] == []
    assert "未通过" in start("paper", test, fail=True)
    start("test", val, fail=True)
    start("test", val, "--retry", test.name, "--reason", "rerank", fail=True)


def test_technical_retry_preserves_history(project):
    call, start, _ = project
    first = start()
    start("train", None, "--retry", first.name, fail=True)
    retry = start("train", None, "--retry", first.name, "--reason", "I/O failure")
    assert retry != first and load(retry / "scope.json")["retry"] == first.name
    call("seal", "example", first.name, fail=True)
    finish(call, retry)
    start("validation", retry)


@pytest.mark.parametrize(
    "file",
    [
        "scope.json",
        "source/strategies/model.py",
        "evidence.json",
        "decision.json",
        "run.json",
    ],
)
def test_detect_changed_artifacts(project, file):
    call, start, _ = project
    train = start()
    finish(call, train)
    with (train / file).open("a") as f:
        f.write(" ")
    start("validation", train, fail=True)


def test_detect_changed_inputs_and_candidate_swap(project):
    call, start, plan = project
    t = start()
    finish(call, t)
    for path in [
        plan,
        plan.parents[1] / "strategies/model.py",
        plan.parents[3] / "datasets/data.json",
    ]:
        before = path.read_bytes()
        path.write_bytes(before + b" ")
        start("validation", t, fail=True)
        path.write_bytes(before)
    v = start("validation", t)
    data = evidence(v)
    accounts = data["segments"]["validation"]["accounts"]
    accounts["c1"] = accounts.pop("c4")
    save(v / "evidence.json", data)
    call("seal", "example", v.name, fail=True)


def test_sharpe_comparison_and_zero_interval(project):
    call, start, plan = project
    cfg = load(plan)
    cfg["objective"] = {"min_gain": 0}
    save(plan, cfg)
    t = start()
    finish(call, t)
    v = start("validation", t)
    finish(call, v)
    test = start("test", v)
    d = evidence(test)
    d["gain_intervals"] = {k: [-1, 100] for k in cfg["execution"]}
    assert finish(call, test, d)["status"] == "inconclusive"
    start("paper", test, fail=True)


def test_initial_peak_and_thirty_percent_boundary():
    p = {"capital": 100, "execution": ["auction", "guard02"]}
    row = {m: dict(nav=[70, 75, 80], fills=1) for m in p["execution"]}
    assert mining.score(row, p, 3)["eligible"]
    row["guard02"]["nav"][0] = 69.999
    assert not mining.score(row, p, 3)["eligible"]
    row["guard02"]["nav"] = [100, 100, 100]
    assert not mining.score(row, p, 3)["eligible"]
    row["guard02"]["nav"][0] = float("nan")
    with pytest.raises(ValueError):
        mining.score(row, p, 3)


def test_engine_only_sees_locked_accounts(project, monkeypatch, tmp_path):
    call, start, _ = project
    monkeypatch.setattr(mining.m, "ROOT", tmp_path)
    train = start()
    work = mining.workload("example", train.name)
    assert set(work["dates"]) == {"train"}
    assert work["dates"]["train"][-1] == "2015-12-31"
    finish(call, train)
    with pytest.raises(ValueError):
        mining.workload("example", train.name)
    val = start("validation", train)
    finish(call, val)
    test = start("test", val)
    work = mining.workload("example", test.name)
    assert set(work["accounts"]) == {"baseline", "c3"}
    assert work["dates"]["full"][0] == "2010-11-08"
    assert work["dates"]["test"][0] == "2020-01-02"


def test_validation_can_reject_everyone(project):
    call, start, _ = project
    t = start()
    finish(call, t)
    v = start("validation", t)
    d = evidence(v)
    d["checks_passed"] = False
    assert finish(call, v, d)["selected"] == []
    assert "未通过" in start("test", v, fail=True)


def test_lower_sharpe_and_tiebreaks():
    profiles = {
        "b": dict(eligible=True, sharpe=1, cagr=0.2, dd=0.2),
        "a": dict(eligible=True, sharpe=1, cagr=0.2, dd=0.22),
        "c": dict(eligible=True, sharpe=1, cagr=0.1, dd=0.1),
        "d": dict(eligible=True, sharpe=0.8, cagr=0.3, dd=0.1),
    }
    data = dict(segments={"validation": {"accounts": profiles}})
    chosen, _ = mining.ranks("validation", {}, profiles, data, list(profiles))
    assert chosen == ["b"]
    dual = mining.score(
        {
            "auction": dict(fills=2, nav=[103, 110, 116]),
            "guard02": dict(fills=2, nav=[98, 104, 97]),
        },
        {"capital": 100, "execution": ["auction", "guard02"]},
        3,
    )
    assert dual["sharpe"] == dual["modes"]["guard02"]["sharpe"] < 0
