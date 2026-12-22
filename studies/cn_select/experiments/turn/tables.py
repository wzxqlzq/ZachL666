"""Machine-checked report tables generated directly from the exported rows."""

from settings import read, OUT, specs

labels = {
    "R4_long": "80日原版",
    "T4": "T4 由弱转强",
    "L4": "L4 低波动反转",
    "F4": "F4 突破质量",
    "T2": "T2 转强加2分",
    "T8": "T8 转强加8分",
    "Tfirst": "T优先 转强排前",
    "T10": "T10 前70近10",
    "T30": "T30 前50近30",
    "TA4": "TA4 同时上涨",
    "TW4": "TW4 多周跑赢",
    "Rpos": "R+ 仅近期跑赢",
    "L2": "L2 轻度低波动反转",
    "L8": "L8 加重低波动反转",
    "F2": "F2 轻度突破质量",
    "F8": "F8 加重突破质量",
    "random": "随机中位数",
}
assert set(labels) == {*specs, "random"}


def show(value, kind):
    if kind == "c":
        return str(int(float(value)))
    if kind == "p":
        return f"{float(value):.2f}%"
    if kind == "s":
        return f"{float(value):.3f}"
    if kind == "d":
        return f"{float(value):.2f}"
    if kind == "a":
        return f"{float(value) / 10000:,.2f}"
    return value


def table(file, rows, headers, cols):
    with (OUT / (file + ".md")).open("w") as f:

        def emit(line):
            print("| " + " | ".join(line) + " |", file=f)

        fields = cols.split()
        assert len(headers.split()) == len(fields)
        emit(["方案", *headers.split()])
        emit(["---"] + ["---:"] * len(fields))
        for q in rows:
            emit([labels[q["key"]], *[show(q[x[:-1]], x[-1]) for x in fields]])


def main():
    post = [q for q in read(OUT / "comparison.csv") if q["period"] == "post"]
    table(
        "overview",
        post,
        "平仓 曾涨30% 曾涨50% 曾翻倍 累计净收益 年化收益 夏普 最大回撤",
        "closedc peak30pctp peak50pctp peak100pctp retp annualp sharpes ddp",
    )
    table(
        "realized",
        post[:-1],
        "平仓 净赚30%笔数 净赚50%笔数 净翻倍笔数 单笔均值 未平仓 账户净损益（万元）",
        "closedc net30c net50c net100c mean_netp openc amounta",
    )
    table(
        "stability",
        read(OUT / "selection.csv"),
        "全期夏普 全期回撤 全期达标/83 后段达标/23 后段胜原版/23 统一起跑 剔除最大盈利股 同时剔除两例 省去2024",
        "fulls full_ddp hits_fullc hits_postc beatsc restarts excludes pairs no2024s",
    )
    table(
        "funnel",
        [q for q in read(OUT / "turn_fills.csv") if q["period"] == "post"],
        "周均转强名额 转强平仓 转强曾涨30% 转强曾涨50% 转强曾翻倍 新增转强平仓 新增曾涨30% 新增曾涨50% 新增曾翻倍",
        "avg_turnd turn_closedc hit30c hit50c hit100c newc new30c new50c new100c",
    )


if __name__ == "__main__":
    main()
