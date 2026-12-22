"""Fixed-parameter research protocol v1. Standard library only, no trading side effects."""

from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re
from statistics import fmean, stdev

if __package__:
    from . import manage as m
else:
    import manage as m

STAGES = ("train", "validation", "test", "paper")
CN = {
    "warmup": "2010-01-04",
    "train": ["2010-11-08", "2015-12-31"],
    "validation": ["2016-01-04", "2019-12-31"],
    "test": ["2020-01-02", "2026-09-24"],
}
LIMIT = 0.30
VERSION = "fixed-v1"


def require(ok, message):
    if not ok:
        raise ValueError(message)


def text(value):
    return isinstance(value, str) and value.strip() not in ("", "待填", "TODO")


def number(x):
    return type(x) in (int, float) and math.isfinite(x)


def day(value):
    require(
        text(value) and date.fromisoformat(value).isoformat() == value,
        "日期必须为 YYYY-MM-DD",
    )
    return value


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "JSON 字段或候选编号重复")
    return obj


def plain(path):
    require(
        path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1,
        f"要求独立普通文件 {path}",
    )
    return path


def read(path):
    return json.loads(
        plain(path).read_bytes(), object_pairs_hook=unique, parse_constant=invalid
    )


def invalid(value):
    raise ValueError(f"不接受非有限数字 {value}")


def write(path, data):
    encoded = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    with path.open("x", encoding="utf-8") as f:
        f.write(encoded + "\n")


def signature(data):
    return sha256(
        json.dumps(data, sort_keys=True, allow_nan=False).encode()
    ).hexdigest()


def home(study, name, *parts):
    return m.local("studies", study, "mining", name, *parts)


def folder(study, run):
    require(text(run) and re.fullmatch(r"[0-9]{3,}", run), "请显式给出同课题运行编号")
    return m.local("results", study, run)


def validate(p):
    require(
        isinstance(p, dict) and p.get("version") == VERSION, "须使用 fixed-v1 登记表"
    )
    for key in (
        "market",
        "hypothesis",
        "failure",
        "universe",
        "costs",
        "stability",
        "stress",
        "seen_through",
        "calendar",
    ):
        require(text(p.get(key)), f"登记缺失 {key}")
    require(re.fullmatch("[A-Z][A-Z0-9_]*", p["market"]), "市场使用大写代码，沪深为 CN")
    modes = p.get("execution")
    require(
        isinstance(modes, list)
        and modes
        and all(text(v) for v in modes)
        and len(modes) == len(set(modes)),
        "成交机制配置无效",
    )
    w = p.get("windows")
    require(
        isinstance(w, dict) and set(w) == set(CN),
        "请登记预热、训练、验证和历史测试日期",
    )
    if p["market"] == "CN":
        require(
            w == CN and modes == ["auction", "guard02"],
            "沪深须使用固定时间边界与双机制",
        )
        require(day(p["seen_through"]) >= "2026-12-21", "已看过的延长历史必须登记")
    last = day(w["warmup"])
    for k in STAGES[:3]:
        v = w[k]
        require(
            isinstance(v, list) and len(v) == 2 and last < day(v[0]) < day(v[1]),
            "样本重叠或日期次序错误",
        )
        last = v[1]
    require(day(p["seen_through"]) >= last, "须登记已知历史范围")
    require(number(p.get("capital")) and p["capital"] > 0, "期初资金无效")
    for key in ("code", "inputs"):
        require(
            isinstance(p.get(key), list) and p[key] and all(text(v) for v in p[key]),
            f"请列明 {key} 的文件",
        )
        require(len(p[key]) == len(set(p[key])), f"{key} 文件重复")
    grid = p.get("candidates")
    require(
        isinstance(grid, dict) and grid and "baseline" not in grid,
        "候选不能为空或占用 baseline",
    )
    for name, params in {**grid, "baseline": p.get("baseline")}.items():
        require(
            isinstance(params, dict) and params and text(name),
            "须登记每个候选及基准的完整固定配置",
        )
        signature(params)
    require(
        type(p.get("trial_budget")) is int and len(grid) <= p["trial_budget"],
        "候选超过事前试验预算",
    )
    require(
        type(p.get("shortlist")) is int and 1 <= p["shortlist"] <= 3, "入围上限为三个"
    )
    goal = p.get("objective")
    require(
        isinstance(goal, dict)
        and set(goal) in ({"min_sharpe"}, {"min_gain"})
        and number(next(iter(goal.values())))
        and next(iter(goal.values())) >= 0,
        "须事前确定最低净夏普或相对基准的最低提升",
    )
    paper = p.get("paper")
    require(
        isinstance(paper, dict)
        and set(paper) == {"review", "stop", "min_trades"}
        and text(paper.get("review"))
        and text(paper.get("stop"))
        and type(paper.get("min_trades")) is int
        and paper["min_trades"] > 0,
        "请登记模拟盘证据、复核与中止条件",
    )


def input_file(study, name):
    parts = name.split("/")
    require(
        parts[0] in ("datasets", "research_data")
        or parts[:3] == ["results", study, "reference"],
        "输入须来自固定清单或本课题参考副本",
    )
    return plain(m.local(*parts))


def registration(study, name):
    path = home(study, name + ".json")
    p = read(path)
    validate(p)
    code = {
        key: m.digest(plain(m.local("studies", study, *key.split("/"))))
        for key in p["code"]
    }
    inputs = {
        key: m.digest(input_file(study, key)) for key in [*p["inputs"], p["calendar"]]
    }
    return dict(
        plan=p,
        registered=m.digest(path),
        inputs=inputs,
        code=code,
        protocol=m.digest(Path(__file__)),
        references=m.verify(study),
    )


def periods(study, p, stage):
    if stage == "paper":
        return {}
    days = read(input_file(study, p["calendar"]))
    require(
        isinstance(days, list) and days and [day(d) for d in days] == sorted(set(days)),
        "需按日期升序且无重复的交易日历",
    )
    w = p["windows"]
    for phase in STAGES[:3]:
        start, end = w[phase]
        require(start in days and end in days, "交易日历缺少分段起止日")
    require(w["warmup"] in days, "交易日历缺少预热起点")
    windows = {stage: w[stage]}
    if stage == "test":
        windows["full"] = [w["train"][0], w["test"][1]]
    return {
        key: [d for d in days if start <= d <= end]
        for key, (start, end) in windows.items()
    }


def lock_path(study, name, slot):
    return home(study, "locks", f"{name}.{slot}.sha256")


def pin(study, name, slot, path):
    target = lock_path(study, name, slot)
    target.parent.mkdir(exist_ok=True)
    with target.open("x", encoding="ascii") as out:
        out.write(f"{m.digest(path)}  {path.parent.name}/{path.name}\n")


def check_pin(study, name, slot, path):
    record = plain(lock_path(study, name, slot)).read_text(encoding="ascii")
    require(
        record == f"{m.digest(plain(path))}  {path.parent.name}/{path.name}\n",
        f"封存校验失败 {path}",
    )


def opened(study, run):
    root = folder(study, run)
    record = read(root / "run.json")
    require(
        record["study"] == study
        and record["run"] == run
        and record.get("purpose") == "mining",
        "普通编号不能用于挖掘验收",
    )
    ticket = read(root / "scope.json")
    name = m.identifier(ticket["round"])
    stage = ticket["stage"]
    require(
        stage in STAGES
        and ticket["record"] == record
        and ticket["record_sha256"] == m.digest(root / "run.json"),
        "编号信息不符",
    )
    slot = stage if not ticket["retry"] else ticket["retry"] + ".next"
    check_pin(study, name, slot, root / "scope.json")
    for file, expected in ticket["registration"]["code"].items():
        copy = m.local("results", study, run, "source", *file.split("/"))
        require(m.digest(plain(copy)) == expected, "封存的源代码副本已变化")
    return ticket


def previous_entry(study, name, stage, run, registered):
    if stage == "train":
        require(run is None, "训练不能接续先前阶段")
        return list(registered["plan"]["candidates"])
    root = folder(study, run)
    ticket = opened(study, run)
    require(
        ticket["round"] == name and ticket["stage"] == STAGES[STAGES.index(stage) - 1],
        "轮次错误或跳过研究阶段",
    )
    require(ticket["registration"] == registered, "登记、参考、代码或输入已变化")
    check_pin(study, name, run + ".next", root / "decision.json")
    decision = read(root / "decision.json")
    require(
        m.digest(plain(root / "evidence.json")) == decision["evidence_sha256"],
        "已封存的证据变化",
    )
    require(
        decision["status"] == "pass" and decision["selected"],
        "前序未通过，本轮结束，禁止换人",
    )
    previous_entry(study, name, ticket["stage"], ticket["previous"], registered)
    return decision["selected"]


def begin(args):
    study, name, stage = args.study, args.mining, args.stage
    require(stage in STAGES, "指定 --stage train、validation、test 或 paper")
    reg = registration(study, name)
    p = reg["plan"]
    candidates = previous_entry(study, name, stage, args.previous, reg)
    require(
        (args.retry is None and args.reason is None)
        or (text(args.retry) and text(args.reason)),
        "技术重试须同时提供编号和原因",
    )
    slot = stage
    if args.retry:
        old = opened(study, args.retry)
        require(
            old["registration"] == reg
            and old["stage"] == stage
            and old["round"] == name
            and old["previous"] == args.previous,
            "技术重试不能改变登记和阶段",
        )
        slot = args.retry + ".next"
    require(
        not lock_path(study, name, slot).exists(), "阶段已有编号或已封存，禁止重复开启"
    )
    observation = None
    if stage == "paper":
        require(not args.retry, "模拟观察登记后不能改动观察窗口")
        today = (
            datetime.now(timezone.utc)
            .astimezone(timezone(timedelta(hours=8)))
            .date()
            .isoformat()
        )
        require(
            day(args.until) > day(args.first) > max(today, p["seen_through"]),
            "模拟期须晚于登记日和已见历史，禁止回填",
        )
        observation = dict(first=args.first, until=args.until, **p["paper"])
    else:
        require(args.first is None and args.until is None, "仅模拟登记可以指定观察日期")
    dates = periods(study, p, stage)
    root = m.new_run(study, purpose="mining")
    record = read(root / "run.json")
    require(record["references"] == reg["references"], "参考版本在登记期间变化")
    for filename, h in reg["code"].items():
        target = root / "source" / filename
        target.parent.mkdir(exist_ok=True, parents=True)
        with target.open("xb") as out:
            out.write(
                plain(m.local("studies", study, *filename.split("/"))).read_bytes()
            )
        require(m.digest(target) == h, "登记期间源文件变化")
    scope = root / "scope.json"
    write(
        scope,
        dict(
            record=record,
            record_sha256=m.digest(root / "run.json"),
            round=name,
            stage=stage,
            previous=args.previous,
            retry=args.retry,
            reason=args.reason,
            registration=reg,
            dates=dates,
            candidates=candidates,
            observation=observation,
        ),
    )
    pin(study, name, slot, scope)
    return root


def metrics(account, capital, count):
    require(
        isinstance(account, dict) and set(account) == {"nav", "fills"},
        "账户须提供 nav 和 fills",
    )
    nav = account["nav"]
    fills = account["fills"]
    require(type(fills) is int and fills >= 0, "成交笔数无效")
    require(
        isinstance(nav, list)
        and len(nav) == count >= 2
        and all(number(x) and x > 0 for x in nav),
        "每日扣费净值必须为正，且完整覆盖交易日历",
    )
    peak = last = capital
    dd = 0.0
    returns = []
    for value in nav:
        peak = max(peak, value)
        dd = max(dd, (peak - value) / peak)
        returns.append((value - last) / last)
        last = value
    sigma = stdev(returns)
    ratio = fmean(returns) / sigma * math.sqrt(252) if sigma and fills else None
    return dict(
        dd=dd, sharpe=ratio, cagr=(last / capital) ** (252 / count) - 1, fills=fills
    )


def score(row, p, count):
    require(
        isinstance(row, dict) and set(row) == set(p["execution"]), "成交机制缺失或多报"
    )
    results = {mode: metrics(row[mode], p["capital"], count) for mode in p["execution"]}
    worst = max(x["dd"] for x in results.values())
    growth = min(x["cagr"] for x in results.values())
    ratios = [x["sharpe"] for x in results.values()]
    low = min(ratios) if None not in ratios else None
    return dict(
        modes=results,
        dd=worst,
        cagr=growth,
        sharpe=low,
        eligible=low is not None and worst <= LIMIT,
    )


def account_tables(ticket, data):
    p = ticket["registration"]["plan"]
    segments = data.get("segments")
    require(
        isinstance(segments, dict) and set(segments) == set(ticket["dates"]),
        "缺少规定区间或读入后续阶段",
    )
    scores = {}
    for phase, days in ticket["dates"].items():
        segment = segments[phase]
        require(
            isinstance(segment, dict)
            and segment.get("dates") == days
            and segment.get("as_of") == days[-1],
            "日期或数据截止点与本阶段不符",
        )
        accounts = segment.get("accounts")
        require(
            isinstance(accounts, dict)
            and set(accounts) == set(ticket["candidates"]) | {"baseline"},
            "严禁增删候选或遗漏固定对照",
        )
        scores[phase] = {}
        for k, row in accounts.items():
            if (
                phase == "train"
                and k != "baseline"
                and isinstance(row, dict)
                and set(row) == {"failed"}
                and text(row["failed"])
            ):
                scores[phase][k] = {"eligible": False, "failed": row["failed"]}
            else:
                scores[phase][k] = score(row, p, len(days))
    return scores


def audit_notes(stage, data, p):
    notes = data.get("checks")
    keys = ["pit", "orders", "accounting", "exceptions"]
    if stage == "train":
        keys += ["neighbours", "costs", "duplicates"]
        if p["market"] == "CN":
            keys += ["2013", "2014", "2015"]
    if stage == "test":
        keys += [
            "stress",
            "annual",
            "benchmark",
            "recovery",
            "rolling",
            "turnover",
            "concentration",
            "uncertainty",
        ]
    require(
        isinstance(notes, dict) and all(text(notes.get(k)) for k in keys),
        f"缺少核验说明，须覆盖 {keys}",
    )
    require(type(data.get("checks_passed")) is bool, "须明确填写 checks_passed")


def ranks(stage, p, scores, data, names):
    allowed = [k for k in names if scores[k]["eligible"]]
    if stage == "train":
        review = data.get("stability")
        require(
            isinstance(review, dict)
            and set(review) == set(names)
            and all(type(x) is bool for x in review.values()),
            "训练须逐项记录稳定性结论",
        )
        allowed = [k for k in allowed if review[k]]
    allowed.sort(
        key=lambda k: (-scores[k]["sharpe"], -scores[k]["cagr"], scores[k]["dd"], k)
    )
    unique_paths = {}
    duplicates = {}
    for k in allowed:
        path = signature(data["segments"][stage]["accounts"][k])
        if path in unique_paths:
            duplicates[k] = unique_paths[path]
        else:
            unique_paths[path] = k
    limit = p["shortlist"] if stage == "train" else 1
    return list(unique_paths.values())[:limit], duplicates


def historical(p, scores, name, data):
    if not all(scores[seg][name]["eligible"] for seg in ("test", "full")):
        return "reject", "历史测试或全程账户未达回撤和有效交易要求"
    primary = scores["test"][name]
    goal = p["objective"]
    if "min_sharpe" in goal:
        if primary["sharpe"] < goal["min_sharpe"]:
            return "reject", "低于事前登记的最低夏普"
    else:
        base = scores["test"]["baseline"]["modes"]
        intervals = data.get("gain_intervals")
        require(
            isinstance(intervals, dict) and set(intervals) == set(base),
            "相对改善须给出逐机制配对区间",
        )
        inconclusive = False
        for mode, b in base.items():
            if b["sharpe"] is None:
                return "inconclusive", "对照夏普不可计算"
            gain = primary["modes"][mode]["sharpe"] - b["sharpe"]
            bounds = intervals[mode]
            require(
                isinstance(bounds, list)
                and len(bounds) == 2
                and all(number(v) for v in bounds)
                and bounds[0] <= gain <= bounds[1],
                "夏普差区间与点估计不符",
            )
            if gain <= 0 or gain < goal["min_gain"]:
                return "reject", "未在各机制达到事前登记的夏普改善"
            inconclusive |= bounds[0] <= 0
        if inconclusive:
            return "inconclusive", "夏普差区间含零，证据不足"
    return "pass", "允许登记模拟观察"


def decide(ticket, data):
    require(isinstance(data, dict), "须提交阶段证据对象")
    p = ticket["registration"]["plan"]
    stage = ticket["stage"]
    names = ticket["candidates"]
    audit_notes(stage, data, p)
    scores = account_tables(ticket, data)
    duplicates = {}
    if stage == "test":
        require(len(names) == 1, "测试只接受一个锁定候选")
        status, reason = historical(p, scores, names[0], data)
        selected = names if status == "pass" else []
    else:
        selected, duplicates = ranks(stage, p, scores[stage], data, names)
        status, reason = (
            ("pass", "已按固定规则筛选")
            if selected
            else ("reject", "没有符合条件的候选")
        )
    if not data["checks_passed"]:
        status, reason, selected = "reject", "事前核验项目未通过", []
    return dict(
        status=status,
        reason=reason,
        selected=selected,
        duplicates=duplicates,
        scores=scores,
    )


def active(study, run):
    ticket = opened(m.identifier(study), run)
    name, stage = ticket["round"], ticket["stage"]
    require(stage != "paper", "前向登记不接受历史回测验收")
    require(
        not lock_path(study, name, run + ".next").exists(), "已封存或已申请技术重试"
    )
    reg = registration(study, name)
    require(ticket["registration"] == reg, "输入、代码或登记发生变化，禁止重新选参")
    selected = previous_entry(study, name, stage, ticket["previous"], reg)
    require(ticket["candidates"] == selected, "名单与封存决策不符")
    return ticket


def workload(study, run):
    """Return only the eligible accounts and date segments for this replay."""
    ticket = active(study, run)
    p = ticket["registration"]["plan"]
    accounts = {k: p["candidates"][k] for k in ticket["candidates"]}
    accounts["baseline"] = p["baseline"]
    return dict(
        scope_sha256=m.digest(folder(study, run) / "scope.json"),
        stage=ticket["stage"],
        dates=ticket["dates"],
        warmup=p["windows"]["warmup"],
        accounts=accounts,
        execution=p["execution"],
        capital=p["capital"],
    )


def seal(study, run):
    root = folder(study, run)
    ticket = active(study, run)
    name = ticket["round"]
    evidence = root / "evidence.json"
    before = m.digest(plain(evidence))
    data = read(evidence)
    require(
        isinstance(data, dict)
        and data.get("scope_sha256") == m.digest(root / "scope.json"),
        "证据必须对应本阶段的 scope.json",
    )
    result = decide(ticket, data)
    require(m.digest(evidence) == before, "核验期间证据有变化")
    result.update(evidence_sha256=before, sealed=datetime.now(timezone.utc).isoformat())
    decision = root / "decision.json"
    write(decision, result)
    pin(study, name, run + ".next", decision)
    return decision
