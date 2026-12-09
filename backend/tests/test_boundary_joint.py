"""交界跨片区联巡（北苑/西苑）业务契约与性能/确定性测试。

这些测试只依赖业务层，可在没有 PostgreSQL/Redis 的环境直接运行：
    cd backend && pytest tests/test_boundary_joint.py
"""

import json
import time

import pytest

from src.business.boundary_demo import partition_b_rows, rows as story_rows
from src.business.model import calculate


def _row(case_id, district, x, y, start, end, asset="curb", cohort="candidate"):
    return {
        "case_id": case_id, "cohort": cohort, "district": district,
        "x_m": x, "y_m": y,
        "access_from_minute": start, "access_until_minute": end,
        "asset_kind": asset,
    }


def _story_fixture():
    """12+ rows: the 4+4 boundary candidates plus history reference points."""
    rows = [
        _row("H-BY-1", "北苑", 340, 360, 470, 560, "curb", "history"),
        _row("H-BY-2", "北苑", 300, 470, 480, 570, "tactile", "history"),
        _row("H-XY-1", "西苑", 250, 360, 470, 560, "curb", "history"),
        _row("H-XY-2", "西苑", 285, 470, 485, 575, "tactile", "history"),
        # 北苑侧四个候查点
        _row("BY-01", "北苑", 332, 410, 500, 580),
        _row("BY-02", "北苑", 308, 520, 480, 560, "tactile"),
        _row("BY-03", "北苑", 324, 648, 520, 610, "button"),
        _row("BY-04", "北苑", 338, 762, 560, 650),
        # 西苑侧四个候查点；XY-02 与 BY-02 相距约 16.5 米、窗口重合
        _row("XY-01", "西苑", 268, 402, 505, 585, "tactile"),
        _row("XY-02", "西苑", 292, 524, 490, 570),
        _row("XY-03", "西苑", 276, 636, 525, 615, "button"),
        _row("XY-04", "西苑", 262, 772, 565, 655, "tactile"),
    ]
    return rows


def test_close_cross_district_pair_enters_one_joint_order():
    result = calculate(_story_fixture(), {})
    items = {item["case_id"]: item for item in result["items"]}

    by02 = items["BY-02"]
    xy02 = items["XY-02"]
    assert by02["packet"] is not None
    assert by02["packet"] == xy02["packet"]
    assert by02["action"] == "签发交界联巡"
    assert xy02["action"] == "签发交界联巡"

    orders = result["joint_orders"]
    assert len(orders) == 1
    order = orders[0]
    assert order["packet"] == by02["packet"] == "LJ-01"
    assert set(order["member_case_ids"]) == {"BY-02", "XY-02"}
    assert order["is_joint"] is True
    assert order["order_type"] == "boundary_cross_district_joint"
    # 联巡单同时出现在 planned_routes（CSV/既有包列表）中
    assert any(p["packet"] == "LJ-01" for p in result["metrics"]["planned_routes"])
    assert result["metrics"]["joint_order_count"] == 1
    assert result["metrics"]["joint_member_count"] == 2


def test_joint_order_records_host_assist_and_executor_both_districts_can_query():
    result = calculate(_story_fixture(), {})
    order = result["joint_orders"][0]

    # 最早可进场的 BY-02（480 起）所属北苑主办
    assert order["host_district"] == "北苑"
    assert order["assist_district"] == "西苑"
    assert order["executor"] == "北苑巡检一班"
    assert order["executor_team_id"] == "BY-YJ-TEAM-1"
    assert order["assist_team"] == "西苑巡检一班"
    assert order["assist_team_id"] == "XY-YJ-TEAM-1"
    # 协办方式必须写清“谁、如何协办”
    assert "西苑" in order["assist_mode"] and "协办" in order["assist_mode"]
    assert "北苑巡检一班" in order["assist_mode"]
    assert order["cooperation"]["host"]["district"] == "北苑"
    assert order["cooperation"]["assists"][0]["district"] == "西苑"

    # 两个片区的明细行都携带同一执行人，任一區片筛选都能查到这趟由谁执行
    items = {item["case_id"]: item for item in result["items"]}
    for case_id in ("BY-02", "XY-02"):
        item = items[case_id]
        assert item["host_district"] == "北苑"
        assert item["assist_district"] == "西苑"
        assert item["executor"] == "北苑巡检一班"
        assert item["executor_team_id"] == "BY-YJ-TEAM-1"
        assert item["assist_team"] == "西苑巡检一班"
        assert item["assist_mode"]


def test_other_points_still_arrive_within_their_access_windows():
    rows = _story_fixture()
    windows = {r["case_id"]: r for r in rows if r["cohort"] == "candidate"}
    result = calculate(rows, {})

    candidate_ids = [r["case_id"] for r in rows if r["cohort"] == "candidate"]
    assert sorted(item["case_id"] for item in result["items"]) == sorted(candidate_ids)
    assert len(result["items"]) == len({i["case_id"] for i in result["items"]})

    for item in result["items"]:
        row = windows[item["case_id"]]
        if item["arrival_minute"] is None:
            assert item["action"] == "补确认可访问时段"
            continue
        # 到达不早于窗口起点；到达 + 6 分钟查验仍在窗口结束前
        assert item["arrival_minute"] >= row["access_from_minute"]
        assert item["arrival_minute"] + 6 <= row["access_until_minute"], item["case_id"]

    # 其余六个交界候查点没有被整片合派进 LJ-01
    joint_members = set(result["joint_orders"][0]["member_case_ids"])
    assert joint_members == {"BY-02", "XY-02"}
    for case_id in ("BY-01", "BY-03", "BY-04", "XY-01", "XY-03", "XY-04"):
        item = next(i for i in result["items"] if i["case_id"] == case_id)
        assert item["packet"] != "LJ-01"


def test_incompatible_window_pair_is_not_merged():
    rows = _story_fixture()
    # 把跨区近对的窗口改成几乎不重合（公共时段 < 15 分钟）
    for row in rows:
        if row["case_id"] == "BY-02":
            row["access_from_minute"] = 480
            row["access_until_minute"] = 500
        if row["case_id"] == "XY-02":
            row["access_from_minute"] = 520
            row["access_until_minute"] = 570
    result = calculate(rows, {})
    assert result["joint_orders"] == []
    items = {item["case_id"]: item for item in result["items"]}
    assert items["BY-02"]["packet"] != items["XY-02"]["packet"] or (
        items["BY-02"]["packet"] is None and items["XY-02"]["packet"] is None
    )


def test_different_partition_yields_no_cross_joint_and_deterministic_retry():
    rows_a = story_rows()
    first = calculate(rows_a, {})
    second = calculate(rows_a, {})
    third = calculate(rows_a, {"radius_m": 85, "boundary_m": 25})

    def signature(result):
        return json.dumps(
            {"items": result["items"], "joint_orders": result["joint_orders"],
             "packets": result["metrics"]["planned_routes"]},
            ensure_ascii=False, sort_keys=True,
        )

    assert signature(first) == signature(second) == signature(third)
    assert first["joint_orders"][0]["packet"] == "LJ-01"
    assert first["joint_orders"][0]["host_district"] == "北苑"

    # 另一种片区划分（交界线西移，近对同属北苑）：不产生跨区联巡单
    rows_b = partition_b_rows()
    result_b = calculate(rows_b, {})
    assert result_b["joint_orders"] == []
    items_b = {item["case_id"]: item for item in result_b["items"]}
    assert items_b["YJ-BY-02"]["district"] == "北苑"
    assert items_b["YJ-XY-02"]["district"] == "北苑"
    # 同片区近对仍由原密度/时空流程编为普通联巡包
    assert items_b["YJ-BY-02"]["packet"] == items_b["YJ-XY-02"]["packet"]
    assert items_b["YJ-BY-02"]["packet"] is not None


def test_packet_and_host_stable_under_repeated_calculation():
    rows = story_rows()
    hosts = []
    packets = []
    for _ in range(5):
        result = calculate(rows, {})
        order = result["joint_orders"][0]
        hosts.append((order["packet"], order["host_district"], order["executor_team_id"],
                       order["joint_key"]))
        packets.append([(i["case_id"], i["packet"], i.get("host_district"))
                        for i in result["items"] if i.get("is_joint")])
    assert len(set(hosts)) == 1
    assert all(p == packets[0] for p in packets)


@pytest.mark.parametrize(
    "boundary_m,expected",
    [(5, 0), (25, 1), (100, "at_least_one")],
)
def test_boundary_threshold_option(boundary_m, expected):
    result = calculate(_story_fixture(), {"boundary_m": boundary_m})
    if expected == 0:
        assert result["joint_orders"] == []
    elif expected == 1:
        assert len(result["joint_orders"]) == 1
    else:
        assert len(result["joint_orders"]) >= 1
        for order in result["joint_orders"]:
            assert len(order["member_case_ids"]) >= 2
            assert order["host_district"] != order["assist_district"] or len(
                order["assist_districts"]
            ) >= 1


def test_invalid_options_rejected():
    with pytest.raises(ValueError):
        calculate(_story_fixture(), {"unknown_option": 1})
    with pytest.raises(ValueError):
        calculate(_story_fixture(), {"radius_m": 10})
    with pytest.raises(ValueError):
        calculate(_story_fixture(), {"boundary_m": 0})
    with pytest.raises(ValueError):
        calculate(_story_fixture(), {"boundary_m": "near"})


def test_original_demo_output_unchanged():
    from src.business.demo import rows as demo_rows

    result = calculate(demo_rows(), {})
    packets = {p["packet"]: p["visit_order"] for p in result["metrics"]["planned_routes"]
               if not p.get("is_joint")}
    assert packets["YR-01-01"] == ["YM-01", "YM-02"]
    assert packets["YR-02-01"] == ["YM-03", "YM-04"]
    assert packets["YR-03-01"] == ["YM-06", "YM-08"]
    assert result["joint_orders"] == []
    items = {item["case_id"]: item for item in result["items"]}
    assert items["YM-05"]["packet"] is None  # 仅晚间可查的孤立点
    assert items["YM-07"]["packet"] is None  # 孤立点


def test_1500_points_computed_within_six_seconds():
    rng = __import__("random").Random(20261209)
    rows = []
    # 故意构造稠密交界带，给空间网格与有界分组足够压力
    for i in range(1500):
        side = i % 2
        rows.append(_row(
            f"P-{i:04d}", "西苑" if side == 0 else "北苑",
            (294 if side == 0 else 306) + rng.uniform(-4, 4),
            rng.uniform(0, 3000),
            480 + rng.randint(-10, 10), 1440,
            ["curb", "tactile", "button"][i % 3],
        ))
    started = time.perf_counter()
    result = calculate(rows, {})
    elapsed = time.perf_counter() - started
    assert elapsed <= 6.0, f"1500 points took {elapsed:.2f}s"
    assert result["metrics"]["candidate_count"] == 1500
    assert len(result["items"]) == 1500
    assert len({item["case_id"] for item in result["items"]}) == 1500
    json.dumps(result, allow_nan=False)
