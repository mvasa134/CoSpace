import re
from datetime import datetime, time
from decimal import Decimal
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException

from .. import schemas as s
from ..audit import audit
from ..db import call
from ..deps import can_manage, current_user, get_coworking
from ..schemas import to_db_dt

router = APIRouter(tags=["bookings"])
OPEN_STATES = ("Pending", "Confirmed")
_ROOM_RE = re.compile(r"meet|room|перегов|conf|кабін|кабин", re.I)


def _apply_extra(
    b: Optional[dict],
    extra: dict,
    user_cache: Optional[dict] = None,
    ws_cache: Optional[dict] = None,
) -> Optional[dict]:
    if not b:
        return b
    out = dict(b)

    if out.get("user_id") is not None:
        uid = int(out["user_id"])
        u = user_cache.get(uid) if user_cache is not None else None
        if u is None:
            u = call("usp_User_GetById", one=True, UserId=uid) or {}
            if user_cache is not None:
                user_cache[uid] = u
        out["full_name"] = out.get("full_name") or u.get("full_name")
        out["phone"] = out.get("phone") or u.get("phone")
        out["email"] = out.get("email") or u.get("email")

    if out.get("price_per_hour") is None and out.get("workspace_id") is not None:
        wid = int(out["workspace_id"])
        w = ws_cache.get(wid) if ws_cache is not None else None
        if w is None:
            w = call("usp_Workspace_GetById", one=True, WorkspaceId=wid) or {}
            if ws_cache is not None:
                ws_cache[wid] = w
        if w.get("price_per_hour") is not None:
            out["price_per_hour"] = w["price_per_hour"]
        else:
            p = _payment(out["id"])
            if p and p.get("amount") is not None:
                hrs = max(1, round((out["end_time"] - out["start_time"]).total_seconds() / 3600))
                out["price_per_hour"] = Decimal(str(p["amount"])) / Decimal(hrs)

    out["cancel_requested"] = bool(extra.get("cancel_requested", False))
    out["cancel_reason"] = extra.get("cancel_reason")
    out["refund_percent"] = extra.get("refund_percent")
    out["refund_amount"] = extra.get("refund_amount")
    return out


def enrich_booking(b: Optional[dict]) -> Optional[dict]:
    if not b:
        return b
    extra = call("usp_Booking_ExtraGet", one=True, BookingId=b["id"]) or {}
    return _apply_extra(b, extra)


def enrich_bookings(rows: list[dict]) -> list[dict]:
    if not rows:
        return []
    extra_rows = call("usp_Booking_ExtraGet") or []
    extra_map = {int(r["booking_id"]): r for r in extra_rows}
    u_cache: dict = {}
    w_cache: dict = {}
    return [_apply_extra(r, extra_map.get(int(r["id"]), {}), u_cache, w_cache) for r in rows]


def _check_limits(workspace_id: int, start: datetime, end: datetime) -> None:
    """Години роботи коворкінгу та максимальна тривалість (для переговорних ліміт окремий)."""
    w = call("usp_Workspace_GetById", one=True, WorkspaceId=workspace_id)
    if not w:
        raise HTTPException(404, "Робоче місце не знайдено.")
    cfg = call("usp_Settings_Get", one=True, CoworkingId=w["coworking_id"]) or {}
    open_h, close_h = cfg.get("open_hour", 10), cfg.get("close_hour", 22)
    is_room = bool(_ROOM_RE.search(w.get("type") or ""))
    max_h = cfg.get("max_room_hours", 12) if is_room else cfg.get("max_desk_hours", 3)
    day0 = datetime.combine(start.date(), time.min)
    sh = (start - day0).total_seconds() / 3600
    eh = (end - day0).total_seconds() / 3600
    if sh < open_h or eh > close_h:
        raise HTTPException(422, f"Коворкінг працює з {open_h}:00 до {close_h}:00.")
    if eh - sh > max_h:
        raise HTTPException(422, f"Максимальна тривалість для цього місця: {max_h} год.")


def _load(booking_id: int, user: dict, staff_only: bool = False) -> dict:
    """Бронювання + перевірка прав: власник або менеджер коворкінгу / адмін."""
    b = call("usp_Booking_GetById", one=True, BookingId=booking_id)
    if not b:
        raise HTTPException(404, "Бронювання не знайдено.")
    is_staff = can_manage(user, get_coworking(b["coworking_id"]))
    is_owner = b["user_id"] == user["id"]
    allowed = is_staff if staff_only else (is_staff or is_owner)
    if not allowed:
        raise HTTPException(403, "Немає доступу до цього бронювання.")
    return b


def _payment(booking_id: int):
    return call("usp_Payment_GetByBooking", one=True, BookingId=booking_id)


# ================= Booking =================
@router.post("/bookings", response_model=s.BookingOut, status_code=201)
def create_booking(body: s.BookingCreateIn, user: dict = Depends(current_user)):
    w = call("usp_Workspace_GetById", one=True, WorkspaceId=body.workspace_id)
    if not w:
        raise HTTPException(404, "Робоче місце не знайдено.")
    is_staff = can_manage(user, get_coworking(w["coworking_id"]))
    target_user_id = user["id"]

    if is_staff:
        if body.user_id:
            target_user_id = body.user_id
        elif body.client_name or body.client_phone:
            res = call(
                "usp_User_FindOrCreateClient",
                one=True,
                FullName=(body.client_name or "").strip() or "Клієнт",
                Phone=(body.client_phone or "").strip(),
                Email=(body.client_email or "").strip() or None,
            )
            target_user_id = int(res["id"])
    else:
        _check_limits(body.workspace_id, to_db_dt(body.start_time), to_db_dt(body.end_time))

    b = call(
        "usp_Booking_Create", one=True, UserId=target_user_id, WorkspaceId=body.workspace_id,
        StartTime=to_db_dt(body.start_time), EndTime=to_db_dt(body.end_time),
    )
    audit(user["id"], f"booking.create #{b['id']}")
    return enrich_booking(b)


@router.get("/bookings/my", response_model=list[s.BookingOut])
def my_bookings(status: Optional[s.StatusName] = None, user: dict = Depends(current_user)):
    return enrich_bookings(call("usp_Booking_ListByUser", UserId=user["id"], Status=status))


@router.get("/bookings/{booking_id}", response_model=s.BookingOut)
def get_booking(booking_id: int, user: dict = Depends(current_user)):
    return enrich_booking(_load(booking_id, user))


@router.put("/bookings/{booking_id}", response_model=s.BookingOut)
def update_booking(booking_id: int, body: s.BookingUpdateIn, user: dict = Depends(current_user)):
    b = _load(booking_id, user)
    if b["status"] not in OPEN_STATES:
        raise HTTPException(409, "Змінити можна лише активне бронювання.")
    if not can_manage(user, get_coworking(b["coworking_id"])):
        _check_limits(b["workspace_id"], to_db_dt(body.start_time), to_db_dt(body.end_time))
    call("usp_Booking_Update", BookingId=booking_id,
         StartTime=to_db_dt(body.start_time), EndTime=to_db_dt(body.end_time))
    audit(user["id"], f"booking.update #{booking_id}")
    return enrich_booking(call("usp_Booking_GetById", one=True, BookingId=booking_id))


@router.post("/bookings/{booking_id}/request-cancel", response_model=s.BookingOut)
def request_cancel_booking(
    booking_id: int,
    body: Optional[s.CancelRequestIn] = None,
    user: dict = Depends(current_user),
):
    b = _load(booking_id, user)
    if b["status"] not in OPEN_STATES:
        raise HTTPException(409, "Запит на скасування можливий лише для активного бронювання.")
    reason = (body.reason or "").strip() if body else ""
    call("usp_Booking_RequestCancel", BookingId=booking_id, CancelReason=reason or None)
    audit(user["id"], f"booking.request_cancel #{booking_id}")
    return enrich_booking(call("usp_Booking_GetById", one=True, BookingId=booking_id))


@router.post("/bookings/{booking_id}/dismiss-cancel", response_model=s.BookingOut)
def dismiss_cancel_request(booking_id: int, user: dict = Depends(current_user)):
    _load(booking_id, user, staff_only=True)
    call("usp_Booking_DismissCancel", BookingId=booking_id)
    audit(user["id"], f"booking.dismiss_cancel #{booking_id}")
    return enrich_booking(call("usp_Booking_GetById", one=True, BookingId=booking_id))


@router.post("/bookings/{booking_id}/cancel", response_model=s.BookingOut)
def cancel_booking(booking_id: int, user: dict = Depends(current_user)):
    b = _load(booking_id, user)
    p = _payment(booking_id)
    if b["status"] == "Cancelled" and p and p["status"] == "Refunded":
        call("usp_Booking_DismissCancel", BookingId=booking_id)
        return enrich_booking(b)
    if b["status"] not in OPEN_STATES:
        raise HTTPException(409, "Скасувати можна лише активне бронювання.")
    if p and p["status"] == "Paid":
        raise HTTPException(409, "Бронювання оплачене: спочатку потрібне повернення коштів.")
    call("usp_Booking_Cancel", BookingId=booking_id)
    call("usp_Booking_DismissCancel", BookingId=booking_id)
    audit(user["id"], f"booking.cancel #{booking_id}")
    return enrich_booking(call("usp_Booking_GetById", one=True, BookingId=booking_id))


@router.post("/bookings/{booking_id}/confirm", response_model=s.BookingOut)
def confirm_booking(booking_id: int, user: dict = Depends(current_user)):
    _load(booking_id, user, staff_only=True)
    call("usp_Booking_Confirm", BookingId=booking_id)
    audit(user["id"], f"booking.confirm #{booking_id}")
    return enrich_booking(call("usp_Booking_GetById", one=True, BookingId=booking_id))


@router.post("/bookings/{booking_id}/complete", response_model=s.BookingOut)
def complete_booking(booking_id: int, user: dict = Depends(current_user)):
    _load(booking_id, user, staff_only=True)
    call("usp_Booking_Complete", BookingId=booking_id)
    audit(user["id"], f"booking.complete #{booking_id}")
    return enrich_booking(call("usp_Booking_GetById", one=True, BookingId=booking_id))


# ================= Payment =================
@router.get("/bookings/{booking_id}/payment", response_model=s.PaymentOut)
def get_payment(booking_id: int, user: dict = Depends(current_user)):
    _load(booking_id, user)
    p = _payment(booking_id)
    if not p:
        raise HTTPException(404, "Оплати для цього бронювання ще немає.")
    return p


@router.post("/bookings/{booking_id}/payment", response_model=s.PaymentOut, status_code=201)
def create_payment(booking_id: int, user: dict = Depends(current_user)):
    _load(booking_id, user)
    p = call("usp_Payment_Create", one=True, BookingId=booking_id)
    audit(user["id"], f"payment.create booking #{booking_id}")
    return p


@router.post("/bookings/{booking_id}/pay", response_model=s.PaymentOut)
def pay(booking_id: int, user: dict = Depends(current_user)):
    """Проводить оплату й підтверджує бронювання."""
    _load(booking_id, user)
    if not _payment(booking_id):
        call("usp_Payment_Create", BookingId=booking_id)
    p = call("usp_Payment_Pay", one=True, BookingId=booking_id)
    audit(user["id"], f"payment.pay booking #{booking_id}")
    return p


@router.post("/bookings/{booking_id}/payment/fail", response_model=s.PaymentOut)
def fail_payment(booking_id: int, user: dict = Depends(current_user)):
    _load(booking_id, user, staff_only=True)
    call("usp_Payment_Fail", BookingId=booking_id)
    audit(user["id"], f"payment.fail booking #{booking_id}")
    return _payment(booking_id)


@router.post("/bookings/{booking_id}/payment/refund", response_model=s.PaymentOut)
def refund_payment(
    booking_id: int,
    body: Optional[s.RefundIn] = None,
    user: dict = Depends(current_user),
):
    _load(booking_id, user, staff_only=True)
    call(
        "usp_Payment_Refund",
        BookingId=booking_id,
        RefundAmount=body.refund_amount if body else None,
        RefundPercent=body.refund_percent if body else None,
    )
    extra = call("usp_Booking_ExtraGet", one=True, BookingId=booking_id) or {}
    audit(
        user["id"],
        f"payment.refund booking #{booking_id} amount={extra.get('refund_amount')} ({extra.get('refund_percent')}%)",
    )
    p = _payment(booking_id)
    res = dict(p)
    if extra.get("refund_amount") is not None:
        res["amount"] = extra["refund_amount"]
    return res