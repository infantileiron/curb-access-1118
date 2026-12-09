from math import isfinite

from .boundary import (
    DEFAULT_BOUNDARY_METERS,
    MAX_BOUNDARY_METERS,
    MIN_BOUNDARY_METERS,
    discover_joint_orders,
)
from .dispatch import prepare
from .proximity import discover


def _number_option(options, key, default, low, high, name):
    value = options.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not isfinite(value):
        raise ValueError(f"{name} 须为有限数字")
    if not low <= value <= high:
        raise ValueError(f"{name} 须为 {low:g} 至 {high:g} 的数字")
    return float(value)


def calculate(rows, options):
    allowed = {"radius_m", "boundary_m"}
    if set(options) - allowed:
        raise ValueError("只支持 radius_m、boundary_m 参数")
    radius = _number_option(options, "radius_m", 85, 40, 200, "radius_m")
    boundary_m = _number_option(
        options, "boundary_m", DEFAULT_BOUNDARY_METERS,
        MIN_BOUNDARY_METERS, MAX_BOUNDARY_METERS, "boundary_m",
    )
    if not 12 <= len(rows) <= 1500:
        raise ValueError("联巡分析需要 12 至 1,500 条街区测点")
    if not any(r["cohort"] == "candidate" for r in rows):
        raise ValueError("请提供候查点")
    cases = sorted(rows, key=lambda r: r["case_id"])
    for row in cases:
        start, end = row["access_from_minute"], row["access_until_minute"]
        if not (start == int(start) and end == int(end) and 0 <= start < end <= 1440):
            raise ValueError(f"{row['case_id']} 的访问窗须为同一天内的分钟整数")
        if max(abs(row["x_m"]), abs(row["y_m"])) > 10_000:
            raise ValueError(f"{row['case_id']} 的平面坐标超出单街区量程")
    labels = discover(cases, radius)
    joint_orders, joint_assignment = discover_joint_orders(cases, boundary_m)
    items, packets, joint_orders = prepare(cases, labels, joint_orders, joint_assignment)
    joint_member_count = sum(len(order["member_case_ids"]) for order in joint_orders)
    return {
        "metrics": {
            "clusters": len(set(labels.tolist()) - {-1}),
            "candidate_count": len(items), "packet_count": len(packets),
            "single_count": sum(item["packet"] is None for item in items),
            "joint_order_count": len(joint_orders),
            "joint_member_count": joint_member_count,
            "planned_routes": packets,
            "saved_walk_meters": round(sum(p["saved_meters"] for p in packets), 1),
        },
        "items": items,
        "joint_orders": joint_orders,
    }
