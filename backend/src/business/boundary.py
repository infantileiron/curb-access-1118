"""交界跨片区联巡（两个片区同一张联巡单）。

榆径街路口被北苑、西苑两个片区分界。原有密度聚类 ``proximity.discover``
按 ``district`` 分别执行 OPTICS，分界线两侧即使只有十几米、可查时段重合、
能一趟走完，也会因为分属不同聚类标签而被拆给两个班组。

本模块在不改动片区内密度聚类主流程的前提下，增加一道“交界近距离可同行”
判定，只合并真正能一趟走完的交界候查点：

* 仅处理 ``cohort == "candidate"`` 的候查点（历史/参考点只供聚类，不派班）；
* 点对必须跨片区，且地面欧氏距离不超过 ``boundary_m``（默认 25 米，
  覆盖业务描述中的“相距十几米”）；
* 同组可访问窗口的公共时段不少于 ``MIN_SHARED_MINUTES`` 分钟；
* ``walking.route`` 按就近顺序估算的逐点到达与查验时间必须全部可行；
* 分组以确定性的“最近跨区可行配对”为种子，再向相邻交界点做有界扩展
  （每张联巡单至多 ``MAX_JOINT_GROUP_SIZE`` 个点），成员互斥不重复派班。

刻意不做“整片合派”：把两个片区全部点压成一包虽然少派一组，却会把北侧
窗口较早/较远的点拖晚；这里只合交界处可同行的点，其余点仍走原流程并按
各自可查时段到场。有界分组也保证 1,500 点一次计算远低于 6 秒。

包号（``LJ-序号``）、内容指纹和主办片区只由输入行与确定排序决定，
同一输入无论计算多少次、失败后由 worker 重试多少次，结果都保持一致。
"""

from hashlib import sha1
from math import hypot

from .walking import route

DEFAULT_BOUNDARY_METERS = 25.0
MIN_BOUNDARY_METERS = 1.0
MAX_BOUNDARY_METERS = 200.0
MIN_SHARED_MINUTES = 15
# 一张交界联巡单只覆盖“一趟能走完”的少量相邻候查点；故事中的典型情形是一对。
MAX_JOINT_GROUP_SIZE = 4

# 片区执行班组名册。故事中的北苑/西苑使用固定班组；
# 其他片区名称（含英文 slug 或测试命名）按名称确定性派生，保证重试一致。
DISTRICT_TEAMS = {
    "北苑": {"team_id": "BY-YJ-TEAM-1", "team_name": "北苑巡检一班"},
    "西苑": {"team_id": "XY-YJ-TEAM-1", "team_name": "西苑巡检一班"},
}


def team_for_district(district):
    """Return the deterministic executing team for a district name."""
    team = DISTRICT_TEAMS.get(district)
    if team is not None:
        return {"district": district, "team_id": team["team_id"], "team_name": team["team_name"]}
    digest = sha1(str(district).encode("utf-8")).hexdigest()[:6].upper()
    return {"district": district, "team_id": f"D-{digest}", "team_name": f"{district}巡检一班"}


def _distance(a, b):
    return hypot(a["x_m"] - b["x_m"], a["y_m"] - b["y_m"])


def _share_window(rows):
    """True when every row shares at least MIN_SHARED_MINUTES of access window."""
    shared = min(r["access_until_minute"] for r in rows) - max(
        r["access_from_minute"] for r in rows
    )
    return shared >= MIN_SHARED_MINUTES


def _trip_feasible(rows):
    """Window overlap plus point-by-point arrival/inspection feasibility."""
    return _share_window(rows) and route(rows) is not None


def cross_boundary_graph(candidates, boundary_m):
    """Build cross-district close-neighbour adjacency with a spatial grid.

    ``adj[i]`` is a list of ``(j, distance_m)`` for cross-district candidates
    within ``boundary_m``. Cell size equals the threshold so only the 3x3
    neighbouring cells need checking; the worst case degrades to a bounded
    O(n^2) pair scan (n <= 1,500 by model validation).
    """
    grid = {}
    for i, row in enumerate(candidates):
        cell = (int(row["x_m"] // boundary_m), int(row["y_m"] // boundary_m))
        grid.setdefault(cell, []).append(i)

    adjacency = [[] for _ in candidates]
    for i, row in enumerate(candidates):
        cx = int(row["x_m"] // boundary_m)
        cy = int(row["y_m"] // boundary_m)
        for gx in (cx - 1, cx, cx + 1):
            for gy in (cy - 1, cy, cy + 1):
                for j in grid.get((gx, gy), ()):
                    if j <= i:
                        continue
                    other = candidates[j]
                    if other["district"] == row["district"]:
                        continue
                    distance = _distance(row, other)
                    if distance <= boundary_m + 1e-9:
                        adjacency[i].append((j, distance))
                        adjacency[j].append((i, distance))
    for neighbours in adjacency:
        neighbours.sort(key=lambda item: (item[1], candidates[item[0]]["case_id"]))
    return adjacency


def _host_district(members):
    """Deterministic host rule.

    主办片区取“最早可进场”的候查点所属片区（窗口起点相同按 case_id）：
    该片区的可查时段最先驱动这趟联巡，也由其班组统一执行。
    """
    anchor = min(members, key=lambda r: (r["access_from_minute"], r["case_id"]))
    host = anchor["district"]
    assists = []
    for row in sorted(members, key=lambda r: r["case_id"]):
        if row["district"] != host and row["district"] not in assists:
            assists.append(row["district"])
    return host, assists


def build_joint_order(seq, members, plan, boundary_m):
    """Build the serializable 联巡单 dict with host/assist/executor detail."""
    members = sorted(members, key=lambda r: r["case_id"])
    member_ids = [r["case_id"] for r in members]
    host_district, assist_districts = _host_district(members)
    host_team = team_for_district(host_district)
    assist_teams = [team_for_district(district) for district in assist_districts]
    primary_assist = assist_districts[0]
    primary_assist_team = assist_teams[0]

    host_side_ids = [r["case_id"] for r in members if r["district"] == host_district]
    assist_side_ids = [
        r["case_id"] for r in members if r["district"] == primary_assist
    ]
    order_id = f"LJ-{seq:02d}"
    content_key = "J-" + sha1("|".join(member_ids).encode("utf-8")).hexdigest()[:12]

    if len(assist_districts) == 1:
        assist_sentence = (
            f"{primary_assist}片区协办：不另派班组重复跑这一趟，由{host_district}片区主办、"
            f"{host_team['team_name']}（班组编号 {host_team['team_id']}）作为本联巡单执行班组，"
            f"按就近顺序一趟走完交界两侧 {len(member_ids)} 个候查点；"
            f"{primary_assist}片区{primary_assist_team['team_name']}"
            f"（{primary_assist_team['team_id']}）负责其侧点位 "
            f"{'、'.join(assist_side_ids)} 按各自可查时段到场配合，"
            "完成设施初核、现场确认与异常回填，并在联巡单上签认协办。"
        )
    else:
        assist_desc = "；".join(
            f"{district}片区{team['team_name']}负责其侧点位 "
            f"{'、'.join(r['case_id'] for r in members if r['district'] == district)} "
            f"按时段到场配合与签认"
            for district, team in zip(assist_districts, assist_teams)
        )
        assist_sentence = (
            f"{host_district}片区主办、{host_team['team_name']}"
            f"（{host_team['team_id']}）统一执行本趟联巡；协办安排：{assist_desc}。"
        )

    cooperation = {
        "host": {
            "district": host_district,
            "team_id": host_team["team_id"],
            "team_name": host_team["team_name"],
            "case_ids": host_side_ids,
            "role": "主办片区：牵头组单并由本片区班组统一执行一趟走访",
        },
        "assists": [
            {
                "district": district,
                "team_id": team["team_id"],
                "team_name": team["team_name"],
                "case_ids": [r["case_id"] for r in members if r["district"] == district],
                "role": "协办片区：其侧候查点按可查时段到场，配合现场复核、异常回填与联巡单签认",
            }
            for district, team in zip(assist_districts, assist_teams)
        ],
    }

    return {
        # 与普通 packet 相同的路由键，可直接进入 metrics.planned_routes 与 CSV
        "packet": order_id,
        "visit_order": [row["case_id"] for row, _arrival in plan["stops"]],
        "depart_minute": plan["departed"],
        "return_minute": plan["returned"],
        "walk_meters": plan["meters"],
        "saved_meters": plan["saved_meters"],
        # 联巡单业务字段
        "joint_key": content_key,
        "order_no": order_id,
        "order_type": "boundary_cross_district_joint",
        "kind": "joint_patrol_order",
        "is_joint": True,
        "title": f"榆径街路口{host_district}—{primary_assist}交界联巡单",
        "member_case_ids": member_ids,
        "boundary_m": boundary_m,
        "host_district": host_district,
        "host_team_id": host_team["team_id"],
        "host_team_name": host_team["team_name"],
        "executor_district": host_district,
        "executor_team_id": host_team["team_id"],
        "executor": host_team["team_name"],
        "executing_team": host_team["team_name"],
        "assist_district": primary_assist,
        "assist_districts": assist_districts,
        "assist_team_id": primary_assist_team["team_id"],
        "assist_team": primary_assist_team["team_name"],
        "assist_teams": [
            {"district": team["district"], "team_id": team["team_id"], "team_name": team["team_name"]}
            for team in assist_teams
        ],
        "assist_mode": assist_sentence,
        "cooperation": cooperation,
    }


def _seed_and_extend(candidates, adjacency, start, used):
    """Create one disjoint joint group seeded by ``start``'s nearest cross pair."""
    for neighbour, _distance in adjacency[start]:
        if neighbour in used:
            continue
        seed_rows = [candidates[start], candidates[neighbour]]
        if not _trip_feasible(seed_rows):
            continue
        group_indices = [start, neighbour]
        used.update(group_indices)

        # 有界扩展：把与组内任一成员跨区相邻、且仍能一趟走完的点纳入同单。
        while len(group_indices) < MAX_JOINT_GROUP_SIZE:
            frontier = {}
            for member in group_indices:
                for candidate_index, distance in adjacency[member]:
                    if candidate_index in used or candidate_index in frontier:
                        continue
                    frontier[candidate_index] = distance
            if not frontier:
                break
            next_index = min(
                frontier,
                key=lambda idx: (frontier[idx], candidates[idx]["case_id"]),
            )
            proposed = [candidates[i] for i in group_indices] + [candidates[next_index]]
            if not _trip_feasible(proposed):
                # 该点加入后不可行；其余更远的候选只会更差，结束扩展。
                break
            group_indices.append(next_index)
            used.add(next_index)
        return group_indices
    return None


def discover_joint_orders(cases, boundary_m=DEFAULT_BOUNDARY_METERS):
    """Find boundary joint orders among candidate rows.

    Returns ``(orders, assignment)`` where ``assignment[case_id]`` is
    ``(order_dict, visit_order_index, arrival_minute)``.
    """
    candidates = sorted(
        (row for row in cases if row.get("cohort") == "candidate"),
        key=lambda row: row["case_id"],
    )
    if len(candidates) < 2:
        return [], {}

    adjacency = cross_boundary_graph(candidates, boundary_m)
    if not any(adjacency):
        return [], {}

    used = set()
    groups = []
    for start in range(len(candidates)):
        if start in used or not adjacency[start]:
            continue
        group = _seed_and_extend(candidates, adjacency, start, used)
        if group is not None:
            groups.append(group)

    # 序号只取决于内容的稳定排序，重试/重跑得到同一包号与主办片区。
    groups.sort(key=lambda group: min(candidates[i]["case_id"] for i in group))

    orders = []
    assignment = {}
    for seq, group_indices in enumerate(groups, start=1):
        members = [candidates[i] for i in group_indices]
        plan = route(members)
        if plan is None:  # 种子/扩展时已校验，这里再保一道
            continue
        order = build_joint_order(seq, members, plan, boundary_m)
        orders.append(order)
        for visit_index, (row, arrival) in enumerate(plan["stops"], start=1):
            assignment[row["case_id"]] = (order, visit_index, int(arrival))
    return orders, assignment
