import json
import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query

from .. import schemas as s
from ..audit import audit
from ..db import call
from ..deps import ADMIN, MANAGER, ensure_can_manage, get_coworking, require_roles
from ..schemas import to_db_dt
from .bookings import enrich_bookings
router = APIRouter(tags=["coworkings"])
Staff = require_roles(MANAGER, ADMIN)
log = logging.getLogger("api.coworkings")


def _check_manager_user(user_id: int) -> None:
    u = call("usp_User_GetById", one=True, UserId=user_id)
    if not u:
        raise HTTPException(404, "Користувача не знайдено.")
    if u["role"] not in (MANAGER, ADMIN):
        raise HTTPException(400, "Менеджером може бути лише SpaceManager або PlatformAdmin.")


@router.get("/coworkings", response_model=list[s.CoworkingOut])
def list_coworkings(
    q: Optional[str] = None,
    manager_id: Optional[int] = None,
    offset: int = Query(0, ge=0),
    page_size: int = Query(50, ge=1, le=200),
):
    return call("usp_Coworking_List", Search=q, ManagerId=manager_id, Offset=offset, PageSize=page_size)


def _dump(model, row):
    return model.model_validate(row).model_dump(mode="json")


def _catalogue_item(c: dict) -> dict:
    cid = c["id"]
    def part(proc, model, one=False):
        try:
            data = call(proc, one=one, CoworkingId=cid) if proc != "usp_Workspace_ListByCoworking" \
                else call(proc, CoworkingId=cid, OnlyOpen=0)
            if one:
                return _dump(model, data) if data else None
            return [_dump(model, r) for r in data]
        except Exception as e:  # одна зламана частина не повинна валити весь каталог
            log.warning("catalogue part %s for coworking #%s failed: %s", proc, cid, e)
            return None if one else []
    return {
        **_dump(s.CoworkingOut, c),
        "workspaces": part("usp_Workspace_ListByCoworking", s.WorkspaceOut),
        "layout": part("usp_Layout_List", s.LayoutItemOut),
        "shapes": part("usp_Shape_List", s.ShapeOut),
        "settings": part("usp_Settings_Get", s.SettingsOut, one=True),
    }


@router.get("/catalogue")
def catalogue():
    """Усе, що потрібно для карти, одним запитом: коворкінги + місця + план + стіни + налаштування.
    Замість 1 + 4N окремих запитів з фронтенду; частини вантажаться паралельно."""
    cos = call("usp_Coworking_List", Offset=0, PageSize=200)
    if not cos:
        return []
    with ThreadPoolExecutor(max_workers=min(8, len(cos))) as ex:
        return list(ex.map(_catalogue_item, cos))


@router.post("/coworkings", response_model=s.CoworkingOut, status_code=201)
def create_coworking(body: s.CoworkingIn, user: dict = Depends(Staff)):
    manager_id = user["id"] if user["role"] == MANAGER else body.manager_id
    if manager_id is not None and user["role"] == ADMIN:
        _check_manager_user(manager_id)
    c = call(
        "usp_Coworking_Create", one=True,
        Name=body.name, Address=body.address, Amenities=body.amenities, ManagerId=manager_id,
    )
    audit(user["id"], f"coworking.create #{c['id']}")
    return c


@router.get("/coworkings/{coworking_id}", response_model=s.CoworkingOut)
def get_one_coworking(coworking_id: int):
    return get_coworking(coworking_id)


@router.put("/coworkings/{coworking_id}", response_model=s.CoworkingOut)
def update_coworking(coworking_id: int, body: s.CoworkingUpdateIn, user: dict = Depends(Staff)):
    ensure_can_manage(user, coworking_id)
    call("usp_Coworking_Update", CoworkingId=coworking_id,
         Name=body.name, Address=body.address, Amenities=body.amenities)
    audit(user["id"], f"coworking.update #{coworking_id}")
    return get_coworking(coworking_id)


@router.put("/coworkings/{coworking_id}/manager", response_model=s.CoworkingOut)
def assign_manager(coworking_id: int, body: s.ManagerIn, admin: dict = Depends(require_roles(ADMIN))):
    get_coworking(coworking_id)
    _check_manager_user(body.manager_id)
    call("usp_Coworking_AssignManager", CoworkingId=coworking_id, ManagerId=body.manager_id)
    audit(admin["id"], f"coworking.assign_manager #{coworking_id} -> {body.manager_id}")
    return get_coworking(coworking_id)


@router.delete("/coworkings/{coworking_id}", status_code=204)
def delete_coworking(coworking_id: int, user: dict = Depends(Staff)):
    ensure_can_manage(user, coworking_id)
    call("usp_Coworking_Delete", CoworkingId=coworking_id)
    audit(user["id"], f"coworking.delete #{coworking_id}")


@router.get("/coworkings/{coworking_id}/workspaces", response_model=list[s.WorkspaceOut])
def list_workspaces(coworking_id: int, only_open: bool = False):
    get_coworking(coworking_id)
    return call("usp_Workspace_ListByCoworking", CoworkingId=coworking_id, OnlyOpen=int(only_open))


@router.get("/coworkings/{coworking_id}/workspaces/available", response_model=list[s.WorkspaceOut])
def available_workspaces(
    coworking_id: int,
    start: datetime,
    end: datetime,
    type: Optional[str] = None,
):
    if to_db_dt(end) <= to_db_dt(start):
        raise HTTPException(422, "end має бути пізніше за start.")
    get_coworking(coworking_id)
    return call("usp_Workspace_FindAvailable", CoworkingId=coworking_id,
                From=to_db_dt(start), To=to_db_dt(end), Type=type)


@router.post("/coworkings/{coworking_id}/workspaces", response_model=s.WorkspaceOut, status_code=201)
def create_workspace(coworking_id: int, body: s.WorkspaceCreateIn, user: dict = Depends(Staff)):
    ensure_can_manage(user, coworking_id)
    w = call("usp_Workspace_Create", one=True, CoworkingId=coworking_id, Type=body.type,
             PricePerHour=body.price_per_hour, IsOpenForBooking=int(body.is_open_for_booking))
    audit(user["id"], f"workspace.create #{w['id']}")
    return w


def _workspace_for_manager(workspace_id: int, user: dict) -> dict:
    w = call("usp_Workspace_GetById", one=True, WorkspaceId=workspace_id)
    if not w:
        raise HTTPException(404, "Робоче місце не знайдено.")
    ensure_can_manage(user, w["coworking_id"])
    return w


@router.get("/workspaces/{workspace_id}", response_model=s.WorkspaceOut)
def get_workspace(workspace_id: int):
    w = call("usp_Workspace_GetById", one=True, WorkspaceId=workspace_id)
    if not w:
        raise HTTPException(404, "Робоче місце не знайдено.")
    return w


@router.put("/workspaces/{workspace_id}", response_model=s.WorkspaceOut)
def update_workspace(workspace_id: int, body: s.WorkspaceUpdateIn, user: dict = Depends(Staff)):
    _workspace_for_manager(workspace_id, user)
    call("usp_Workspace_Update", WorkspaceId=workspace_id, Type=body.type, PricePerHour=body.price_per_hour)
    audit(user["id"], f"workspace.update #{workspace_id}")
    return call("usp_Workspace_GetById", one=True, WorkspaceId=workspace_id)


@router.put("/workspaces/{workspace_id}/open", response_model=s.WorkspaceOut)
def set_workspace_open(workspace_id: int, body: s.OpenIn, user: dict = Depends(Staff)):
    _workspace_for_manager(workspace_id, user)
    call("usp_Workspace_SetOpen", WorkspaceId=workspace_id, IsOpenForBooking=int(body.is_open_for_booking))
    audit(user["id"], f"workspace.set_open #{workspace_id} = {body.is_open_for_booking}")
    return call("usp_Workspace_GetById", one=True, WorkspaceId=workspace_id)


@router.delete("/workspaces/{workspace_id}", status_code=204)
def delete_workspace(workspace_id: int, user: dict = Depends(Staff)):
    _workspace_for_manager(workspace_id, user)
    call("usp_Workspace_Delete", WorkspaceId=workspace_id)
    audit(user["id"], f"workspace.delete #{workspace_id}")


@router.get("/coworkings/{coworking_id}/layout", response_model=list[s.LayoutItemOut])
def get_layout(coworking_id: int):
    get_coworking(coworking_id)
    return call("usp_Layout_List", CoworkingId=coworking_id)


@router.put("/coworkings/{coworking_id}/layout", response_model=list[s.LayoutItemOut])
def save_layout(coworking_id: int, body: s.LayoutIn, user: dict = Depends(Staff)):
    ensure_can_manage(user, coworking_id)
    payload = json.dumps([i.model_dump() for i in body.items], ensure_ascii=False)
    call("usp_Layout_Save", CoworkingId=coworking_id, Json=payload)
    audit(user["id"], f"layout.save coworking #{coworking_id} ({len(body.items)} items)")
    return call("usp_Layout_List", CoworkingId=coworking_id)


@router.get("/coworkings/{coworking_id}/shapes", response_model=list[s.ShapeOut])
def get_shapes(coworking_id: int):
    get_coworking(coworking_id)
    return call("usp_Shape_List", CoworkingId=coworking_id)


@router.put("/coworkings/{coworking_id}/shapes", response_model=list[s.ShapeOut])
def save_shapes(coworking_id: int, body: s.ShapesIn, user: dict = Depends(Staff)):
    ensure_can_manage(user, coworking_id)
    payload = json.dumps([i.model_dump() for i in body.items], ensure_ascii=False)
    call("usp_Shape_Save", CoworkingId=coworking_id, Json=payload)
    audit(user["id"], f"shapes.save coworking #{coworking_id} ({len(body.items)} items)")
    return call("usp_Shape_List", CoworkingId=coworking_id)


@router.get("/coworkings/{coworking_id}/settings", response_model=s.SettingsOut)
def get_settings(coworking_id: int):
    get_coworking(coworking_id)
    return call("usp_Settings_Get", one=True, CoworkingId=coworking_id)


@router.put("/coworkings/{coworking_id}/settings", response_model=s.SettingsOut)
def save_settings(coworking_id: int, body: s.SettingsIn, user: dict = Depends(Staff)):
    ensure_can_manage(user, coworking_id)
    call("usp_Settings_Save", CoworkingId=coworking_id, OpenHour=body.open_hour, CloseHour=body.close_hour,
         MaxDeskHours=body.max_desk_hours, MaxRoomHours=body.max_room_hours)
    audit(user["id"], f"settings.save coworking #{coworking_id}")
    return call("usp_Settings_Get", one=True, CoworkingId=coworking_id)


@router.get("/coworkings/{coworking_id}/blacklist", response_model=list[s.BlacklistOut])
def list_blacklist(coworking_id: int, user: dict = Depends(Staff)):
    ensure_can_manage(user, coworking_id)
    return call("usp_Blacklist_ListByCoworking", CoworkingId=coworking_id)


@router.post("/coworkings/{coworking_id}/blacklist", response_model=s.BlacklistOut, status_code=201)
def add_to_blacklist(coworking_id: int, body: s.BlacklistIn, user: dict = Depends(Staff)):
    ensure_can_manage(user, coworking_id)
    row = call("usp_Blacklist_Add", one=True, CoworkingId=coworking_id,
               UserId=body.user_id, Reason=body.reason)
    audit(user["id"], f"blacklist.add coworking #{coworking_id} user #{body.user_id}")
    return row


@router.delete("/coworkings/{coworking_id}/blacklist/{user_id}", status_code=204)
def remove_from_blacklist(coworking_id: int, user_id: int, user: dict = Depends(Staff)):
    ensure_can_manage(user, coworking_id)
    call("usp_Blacklist_Remove", CoworkingId=coworking_id, UserId=user_id)
    audit(user["id"], f"blacklist.remove coworking #{coworking_id} user #{user_id}")


@router.get("/coworkings/{coworking_id}/bookings", response_model=list[s.BookingOut])
def coworking_bookings(
    coworking_id: int,
    date_from: Optional[datetime] = Query(None, alias="from"),
    date_to: Optional[datetime] = Query(None, alias="to"),
    status: Optional[s.StatusName] = None,
    user: dict = Depends(Staff),
):
    ensure_can_manage(user, coworking_id)
    rows = call(
        "usp_Booking_ListByCoworking", CoworkingId=coworking_id,
        From=to_db_dt(date_from) if date_from else None,
        To=to_db_dt(date_to) if date_to else None,
        Status=status,
    )
    return enrich_bookings(rows)