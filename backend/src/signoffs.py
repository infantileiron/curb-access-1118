"""联巡清单签出记录。

一次成功计算的 run 其 ``runs.result`` 一经写入即不可变；签出（复核通过后
把清单交给两个巡检小组）在这里再落一条带清单校验和的记录。同一 run 的
签出幂等：失败重试或重复点击不会产生第二条，也不会改变包号与主办片区。

不同班组同时提交不同片区划分时，各自的 run/签出互不覆盖；先签出的清单
始终按 ``run_id`` 原样可取，后续重跑只会产生新 run，不能顶掉已签出内容。
"""

import json
from hashlib import sha256

from sqlalchemy import Column, DateTime, ForeignKey, String, Table, func, select
from sqlalchemy.dialects.postgresql import insert

from src.audit import record
from src.runs import runs
from src.storage import metadata

signoffs = Table(
    "signoffs", metadata,
    Column("run_id", ForeignKey(runs.c.id), primary_key=True),
    Column("scope_key", String(160), nullable=False, index=True),
    Column("manifest_checksum", String(64), nullable=False),
    Column("signed_by", String(150), nullable=False),
    Column("note", String(500), nullable=False, server_default=""),
    Column("created_at", DateTime(timezone=True), server_default=func.now(), nullable=False),
)


def manifest_checksum(result):
    """Canonical checksum of a calculation result (stable across retries)."""
    payload = json.dumps(
        result, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    )
    return sha256(payload.encode("utf-8")).hexdigest()


def scope_key_for(result):
    """Stable business scope: the set of joint packages in the manifest."""
    joint_orders = result.get("joint_orders") or []
    if joint_orders:
        body = ",".join(order.get("joint_key") or order.get("packet") or ""
                         for order in joint_orders)
        return "yujing-joint:" + sha256(body.encode("utf-8")).hexdigest()[:24]
    return "yujing-plan:" + manifest_checksum(result)[:24]


def sign_out(conn, run, actor, note):
    """Insert the sign-out row idempotently.

    Returns ``(row_dict, created)``. A concurrent/duplicate sign-out returns
    the existing row with ``created=False``; the first committed sign-out wins
    because ``run_id`` is the primary key with ON CONFLICT DO NOTHING.
    """
    result = run["result"]
    checksum = manifest_checksum(result)
    scope_key = scope_key_for(result)
    statement = (
        insert(signoffs)
        .values(run_id=run["id"], scope_key=scope_key, manifest_checksum=checksum,
                signed_by=actor, note=note or "")
        .on_conflict_do_nothing(index_elements=[signoffs.c.run_id])
        .returning(signoffs)
    )
    saved = conn.execute(statement).mappings().one_or_none()
    if saved is not None:
        record(conn, actor, "plan_signed_out", run["id"])
        return dict(saved), True
    existing = conn.execute(
        select(signoffs).where(signoffs.c.run_id == run["id"])
    ).mappings().one()
    return dict(existing), False


def read_signoff(conn, run_id):
    row = conn.execute(
        select(signoffs).where(signoffs.c.run_id == run_id)
    ).mappings().one_or_none()
    return dict(row) if row is not None else None
