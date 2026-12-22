from studies.portable_selection.experiments.cn_ledger import form, GROUPS


def test_frozen_origin_and_eligibility():
    days = ["a", "b", "c"]
    live = [set("0123456789"), set("012345678x"), set("0123456789")]
    chosen = ["0123456789", "0456789xyz", "xyzabcdefg", "0123456789", "xyzabcdefg"]
    rows = [
        dict(universe=g, week="a", selected=",".join(s))
        for g, s in zip(GROUPS, chosen, strict=True)
    ]
    p = form(days, live, rows)
    assert list(map(len, p["CSI"])) == [10, 9, 9]
    assert list(map(len, p["outside"])) == [10, 9, 9]
    assert all(len(x) == 10 for x in p["all"])
    assert p["inside10"][1] == p["inside10"][0] == set("0456789")
    assert p["outside10"][1] == set("xyz")
