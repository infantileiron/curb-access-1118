from collections import defaultdict

from .walking import route

MIN_SHARED_MINUTES = 15


def _share_window(rows):
    return min(r["access_until_minute"] for r in rows) - max(
        r["access_from_minute"] for r in rows
    ) >= MIN_SHARED_MINUTES


def _groups(members):
    packets = []
    for row in sorted(members, key=lambda r: (r["access_until_minute"], r["case_id"])):
        for packet in packets:
            proposed = packet + [row]
            if _share_window(proposed) and route(proposed):
                packet.append(row)
                break
        else:
            packets.append([row])
    return packets


def prepare(cases, labels, joint_orders=None, joint_assignment=None):
    joint_orders = joint_orders or []
    joint_assignment = joint_assignment or {}
    joint_member_ids = set(joint_assignment)
    rows_by_id = {row["case_id"]: row for row in cases}

    groups = defaultdict(list)
    singles, packets, items = [], [], []
    for row, label in zip(cases, labels):
        if row["cohort"] != "candidate":
            continue
        if row["case_id"] in joint_member_ids:
            # 交界跨片区联巡成员统一在下面的联巡单分支出项，避免重复派班。
            continue
        if label < 0:
            singles.append((row, "无相邻密度簇"))
        else:
            groups[int(label)].append(row)
    for label, members in sorted(groups.items()):
        for offset, packet in enumerate(_groups(members), 1):
            if len(packet) == 1:
                singles.append((packet[0], "簇内缺少时段和到场时间兼容的候查点"))
                continue
            packet_id = f"YR-{label + 1:02d}-{offset:02d}"
            plan = route(packet)
            packets.append({
                "packet": packet_id, "visit_order": [r["case_id"] for r, _ in plan["stops"]],
                "depart_minute": plan["departed"], "return_minute": plan["returned"],
                "walk_meters": plan["meters"], "saved_meters": plan["saved_meters"],
            })
            for i, (row, arrival) in enumerate(plan["stops"], 1):
                items.append({
                    "case_id": row["case_id"], "district": row["district"], "asset_kind": row["asset_kind"],
                    "x_m": row["x_m"], "y_m": row["y_m"],
                    "action": "签发联巡", "packet": packet_id, "visit_order": i,
                    "arrival_minute": int(arrival), "reason": "时空密度与进场窗口均匹配",
                    "depart_minute": plan["departed"], "return_minute": plan["returned"],
                    "walk_meters": plan["meters"],
                })
    for order in joint_orders:
        # 联巡单本身就是一张完整 packet（含路由字段与主办/协办/执行信息）。
        packets.append(order)
        for case_id in order["member_case_ids"]:
            joint_order, visit_order, arrival = joint_assignment[case_id]
            row = rows_by_id[case_id]
            items.append({
                "case_id": case_id, "district": row["district"], "asset_kind": row["asset_kind"],
                "x_m": row["x_m"], "y_m": row["y_m"],
                "action": "签发交界联巡", "packet": order["packet"],
                "visit_order": visit_order, "arrival_minute": arrival,
                "reason": "地处片区交界、相距近且可查时段重合，逐点到达可行，编入同一张跨片区联巡单",
                "depart_minute": order["depart_minute"], "return_minute": order["return_minute"],
                "walk_meters": order["walk_meters"],
                # 两个片区都能据此查到这趟由谁执行、对方如何协办
                "joint_order": order["packet"], "is_joint": True,
                "order_type": order["order_type"],
                "host_district": order["host_district"],
                "assist_district": order["assist_district"],
                "executor": order["executor"],
                "executor_team_id": order["executor_team_id"],
                "assist_team": order["assist_team"],
                "assist_team_id": order["assist_team_id"],
                "assist_mode": order["assist_mode"],
            })
    for row, reason in singles:
        solo = route([row])
        items.append({
            "case_id": row["case_id"], "district": row["district"], "asset_kind": row["asset_kind"],
            "x_m": row["x_m"], "y_m": row["y_m"],
            "action": "安排单点巡检" if solo else "补确认可访问时段",
            "packet": None, "visit_order": None, "arrival_minute": int(solo["stops"][0][1]) if solo else None,
            "depart_minute": solo["departed"] if solo else None,
            "return_minute": solo["returned"] if solo else None,
            "walk_meters": solo["meters"] if solo else None,
            "reason": reason if solo else "按步速和查验耗时来不及在窗口内完成",
        })
    return sorted(items, key=lambda r: r["case_id"]), packets, joint_orders
