"""Shift handover interface: assemble the eight-per-form reference kit,
report coverage distances, withdraw samples atomically, and expose intake
state.  Path aliases (``/handovers``) mirror the same contract so callers can
use either wording.
"""
from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import handover, shape_readings

router = APIRouter(tags=["Shift handover"])


@router.post("/shift-handovers", status_code=201)
@router.post("/handovers", status_code=201)
@router.post("/shift-handover", status_code=201)
def create_handover(body: dict, actor=Depends(allow("operator", "admin"))):
    """Submit a shift handover, optionally with simultaneous withdrawals and
    an explicit eight-sample selection per form.  Without ``picks`` the server
    assembles the kit optimally around the sealed samples."""
    with transaction() as conn:
        return handover.submit(conn, body, actor["username"])


@router.get("/shift-handovers")
@router.get("/handovers")
def list_handovers(_user=Depends(allow())):
    with transaction() as conn:
        return handover.list_sets(conn)


@router.get("/shift-handovers/status")
@router.get("/handovers/status")
@router.get("/handover/status")
@router.get("/shift-handover/status")
@router.get("/shift-handovers/intake")
@router.get("/handovers/intake")
@router.get("/shift-handovers/state")
@router.get("/handovers/state")
def handover_status(_user=Depends(allow())):
    with transaction() as conn:
        state = handover.intake_state(conn)
        active = state.get("active")
        return {
            "intake_status": state["status"],
            "status": state["status"],
            "intake_open": state["intake_open"],
            "accepting_orders": state["intake_open"],
            "paused_refs": state["paused_refs"],
            "active_handover": active["code"] if active else None,
            "active_set": dict(active) if active else None,
        }


@router.get("/shift-handovers/current")
@router.get("/handovers/current")
@router.get("/shift-handover/current")
def current_handover(_user=Depends(allow())):
    with transaction() as conn:
        report = handover.current_report(conn)
        if report is None:
            from core.errors import DomainError
            raise DomainError(404, "No shift handover set has been assembled yet")
        return report


@router.get("/shift-handovers/{code}")
@router.get("/handovers/{code}")
@router.get("/shift-handover/{code}")
def handover_detail(code: str, _user=Depends(allow())):
    with transaction() as conn:
        return handover.get_report(conn, code)


# --------------------------------------------------------------------------- #
# Reference sample library: listing, sealing and withdrawal
# --------------------------------------------------------------------------- #

@router.get("/shape-references")
def list_references(_user=Depends(allow())):
    with transaction() as conn:
        return shape_readings.all_rows(conn)


@router.post("/shape-references/{ref}/seal")
def seal_reference(ref: str, body: dict | None = None, actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return handover.set_sealed(conn, ref, True, actor["username"])


@router.post("/shape-references/{ref}/unseal")
def unseal_reference(ref: str, _user=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return handover.set_sealed(conn, ref, False, _user["username"])


@router.post("/shape-references/{ref}/withdraw")
@router.post("/shape-references/{ref}/retire")
def withdraw_reference(ref: str, body: dict | None = None, actor=Depends(allow("operator", "admin"))):
    reason = (body or {}).get("reason")
    with transaction() as conn:
        return handover.withdraw_one(conn, ref, actor["username"], reason)


@router.delete("/shape-references/{ref}", status_code=200)
def delete_reference(ref: str, actor=Depends(allow("operator", "admin"))):
    with transaction() as conn:
        return handover.withdraw_one(conn, ref, actor["username"])


@router.patch("/shape-references/{ref}")
@router.put("/shape-references/{ref}")
def patch_reference(ref: str, body: dict, actor=Depends(allow("operator", "admin"))):
    if "sealed" not in body or not isinstance(body["sealed"], bool):
        from core.errors import DomainError
        raise DomainError(422, "PATCH /shape-references/{ref} expects a boolean 'sealed' field")
    with transaction() as conn:
        return handover.set_sealed(conn, ref, body["sealed"], actor["username"])
