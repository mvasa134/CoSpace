from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query

from .. import schemas as s
from ..db import call
from ..deps import ADMIN, require_roles
from ..schemas import to_db_dt

router = APIRouter(prefix="/audit", tags=["audit"])


@router.get("", response_model=list[s.AuditOut])
def list_audit(
    user_id: Optional[int] = None,
    date_from: Optional[datetime] = Query(None, alias="from"),
    date_to: Optional[datetime] = Query(None, alias="to"),
    offset: int = Query(0, ge=0),
    page_size: int = Query(100, ge=1, le=500),
    _: dict = Depends(require_roles(ADMIN)),
):
    return call(
        "usp_AuditLog_List", UserId=user_id,
        From=to_db_dt(date_from) if date_from else None,
        To=to_db_dt(date_to) if date_to else None,
        Offset=offset, PageSize=page_size,
    )
