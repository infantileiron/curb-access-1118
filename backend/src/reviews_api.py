from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from src.business.profile import PROFILE
from src.contracts import ReviewInput, SignOutInput
from src.exports import as_csv
from src.reviews import decide, read_review
from src.runs_api import require_run
from src.security import identity, require_role
from src.settings import JWT_ISSUER
from src.signoffs import manifest_checksum, read_signoff, sign_out
from src.storage import engine

router = APIRouter(prefix="/api/plans")


def _approved_review(conn, run_id):
    review = read_review(conn, run_id)
    if review is None or review["decision"] != "approved":
        raise HTTPException(409, "Approval is required before handoff")
    return review


@router.get("/{run_id}")
def plan(run_id: str, actor=Depends(identity)):
    with engine.connect() as conn:
        run = require_run(conn, run_id, succeeded=True)
        review = read_review(conn, run_id)
        signoff = read_signoff(conn, run_id)
    result = run["result"]
    return {
        "run_id": run_id, "project": PROFILE["title"], "review": review,
        "items": result["items"],
        # 交界联巡单：每张单写清主办片区、协办片区与执行班组，
        # 北苑/西苑两个片区都可在本响应（及 /joint-orders）中查到执行人。
        "joint_orders": result.get("joint_orders", []),
        "metrics": result.get("metrics", {}),
        "manifest_checksum": manifest_checksum(result),
        "signoff": signoff,
    }


@router.get("/{run_id}/joint-orders")
def joint_orders(run_id: str, district: str | None = Query(None, max_length=150),
                 actor=Depends(identity)):
    """List boundary joint patrol orders for a run.

    Pass ``district=北苑`` or ``district=西苑`` to query from either side;
    orders hosted by that district or co-organised with it are returned,
    each carrying the executing team.
    """
    with engine.connect() as conn:
        run = require_run(conn, run_id, succeeded=True)
    orders = run["result"].get("joint_orders", [])
    if district:
        district = district.strip()
        filtered = []
        for order in orders:
            districts = [order.get("host_district")] + list(order.get("assist_districts") or [])
            if order.get("assist_district") and order["assist_district"] not in districts:
                districts.append(order["assist_district"])
            if district in districts:
                filtered.append(order)
        orders = filtered
    return {"run_id": run_id, "district": district or None,
            "count": len(orders), "joint_orders": orders}


@router.get("/{run_id}/joint-orders/export")
def export_joint_orders(run_id: str, actor=Depends(identity)):
    with engine.connect() as conn:
        run = require_run(conn, run_id, succeeded=True)
        _approved_review(conn, run_id)
    orders = run["result"].get("joint_orders", [])
    rows = [_joint_order_csv_row(order) for order in orders]
    keys = [
        "joint_order", "title", "host_district", "executor_team", "executor_team_id",
        "assist_district", "assist_team", "assist_team_id", "assist_mode",
        "member_case_ids", "visit_order", "depart_minute", "return_minute",
        "walk_meters", "saved_meters", "joint_key",
    ]
    return as_csv(rows, f"yujing-joint-{run_id[:8]}.csv", keys=keys)


def _joint_order_csv_row(order):
    return {
        "joint_order": order.get("packet"),
        "title": order.get("title"),
        "host_district": order.get("host_district"),
        "executor_team": order.get("executor"),
        "executor_team_id": order.get("executor_team_id"),
        "assist_district": order.get("assist_district"),
        "assist_team": order.get("assist_team"),
        "assist_team_id": order.get("assist_team_id"),
        "assist_mode": order.get("assist_mode"),
        "member_case_ids": " ".join(order.get("member_case_ids", [])),
        "visit_order": " ".join(order.get("visit_order", [])),
        "depart_minute": order.get("depart_minute"),
        "return_minute": order.get("return_minute"),
        "walk_meters": order.get("walk_meters"),
        "saved_meters": order.get("saved_meters"),
        "joint_key": order.get("joint_key"),
    }


@router.post("/{run_id}/review", status_code=201)
def review_plan(run_id: str, payload: ReviewInput, actor=Depends(require_role("reviewer"))):
    with engine.begin() as conn:
        require_run(conn, run_id, succeeded=True)
        review = decide(conn, run_id, actor["email"], payload.decision, payload.note)
        if review is None:
            raise HTTPException(409, "The plan already has a recorded decision; submit a new run")
    return review


@router.post("/{run_id}/sign-out")
def sign_out_plan(run_id: str, payload: SignOutInput,
                  actor=Depends(require_role("reviewer"))):
    """Sign out (签出) the approved checklist to the patrol teams.

    Idempotent per run: a failed-retry or duplicate request returns the same
    sign-off row and the same manifest checksum / package and host district.
    """
    with engine.begin() as conn:
        run = require_run(conn, run_id, succeeded=True)
        _approved_review(conn, run_id)
        signoff, created = sign_out(conn, run, actor["email"], payload.note)
    return JSONResponse(jsonable_encoder({**signoff, "created": created}),
                        status_code=201 if created else 200)


@router.get("/{run_id}/sign-off")
def sign_off_status(run_id: str, actor=Depends(identity)):
    with engine.connect() as conn:
        require_run(conn, run_id, succeeded=True)
        signoff = read_signoff(conn, run_id)
    return {"run_id": run_id, "signed": signoff is not None, "signoff": signoff}


@router.get("/{run_id}/export")
def export_plan(run_id: str, actor=Depends(identity)):
    with engine.connect() as conn:
        run = require_run(conn, run_id, succeeded=True)
        review = read_review(conn, run_id)
        signoff = read_signoff(conn, run_id)
    if review is None or review["decision"] != "approved":
        raise HTTPException(409, "Approval is required before handoff")
    response = as_csv(run["result"]["items"], f"{JWT_ISSUER}-{run_id[:8]}.csv")
    if signoff is not None:
        response.headers["X-Sign-Out-Checksum"] = signoff["manifest_checksum"]
        response.headers["X-Sign-Out-By"] = signoff["signed_by"]
    return response
