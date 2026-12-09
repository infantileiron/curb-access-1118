"""榆径街路口北苑/西苑交界联巡演示快照。

交界（约 x=300 的南北向街线）两侧各四个候查点；其中北苑 YJ-BY-02 与
西苑 YJ-XY-02 相距约 16.5 米、可查时段重合且能一趟走完，旧流程按片区
分别聚类会把它们分给两个班组。另有 12 条历史参考点供 OPTICS 聚类。
"""

from random import Random


def _row(case_id, cohort, district, x, y, start, end, asset):
    return {
        "case_id": case_id, "cohort": cohort, "district": district,
        "x_m": x, "y_m": y,
        "access_from_minute": start, "access_until_minute": end,
        "asset_kind": asset,
    }


def rows():
    rng = Random(20261209)
    out = []

    # 历史参考点：每侧 6 条，只参与密度聚类，不进入派班。
    history = [
        ("北苑", 340, 360, 470, 560, "curb"),
        ("北苑", 300, 470, 480, 570, "tactile"),
        ("北苑", 350, 560, 500, 600, "button"),
        ("北苑", 318, 700, 520, 620, "curb"),
        ("北苑", 360, 800, 560, 660, "tactile"),
        ("北苑", 300, 620, 510, 610, "button"),
        ("西苑", 250, 360, 470, 560, "curb"),
        ("西苑", 285, 470, 485, 575, "tactile"),
        ("西苑", 245, 560, 505, 605, "button"),
        ("西苑", 282, 700, 525, 625, "curb"),
        ("西苑", 240, 800, 565, 665, "tactile"),
        ("西苑", 296, 620, 515, 615, "button"),
    ]
    for i, (district, x, y, start, end, asset) in enumerate(history, 1):
        out.append(_row(
            f"YJ-H-{i:02d}", "history", district,
            x + rng.randint(-6, 6), y + rng.randint(-6, 6),
            start + rng.randint(-3, 3), end + rng.randint(-3, 3), asset,
        ))

    # 交界两侧各四个候查点。唯一跨片区十几米近距且时段重合的一对：
    # YJ-BY-02 (308,520) 与 YJ-XY-02 (292,524)，直线约 16.5 米。
    candidates = [
        ("北苑", "YJ-BY-01", 332, 410, 500, 580, "curb"),
        ("北苑", "YJ-BY-02", 308, 520, 480, 560, "tactile"),
        ("北苑", "YJ-BY-03", 324, 648, 520, 610, "button"),
        ("北苑", "YJ-BY-04", 338, 762, 560, 650, "curb"),
        ("西苑", "YJ-XY-01", 268, 402, 505, 585, "tactile"),
        ("西苑", "YJ-XY-02", 292, 524, 490, 570, "curb"),
        ("西苑", "YJ-XY-03", 276, 636, 525, 615, "button"),
        ("西苑", "YJ-XY-04", 262, 772, 565, 655, "tactile"),
    ]
    for district, case_id, x, y, start, end, asset in candidates:
        out.append(_row(case_id, "candidate", district, x, y, start, end, asset))
    return out


def partition_b_rows():
    """Alternative 片区划分：把交界线西移到 x≈285，近距一对被划进同一北苑。

    用于“两个班组同时提交不同片区划分”的对照：该划分下不存在跨片区近距点，
    不会产生交界联巡单；先签出的北苑—西苑联巡清单不被这份重跑顶掉。
    """
    out = []
    for row in rows():
        if row["cohort"] != "candidate":
            out.append(dict(row))
            continue
        moved = dict(row)
        moved["district"] = "北苑" if row["x_m"] >= 285 else "西苑"
        out.append(moved)
    return out
