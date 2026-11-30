import logging

from fastapi import HTTPException

from .db import call

log = logging.getLogger("api.audit")


def audit(user_id: int, action: str) -> None:
    """Best-effort: збій аудиту не ламає основну операцію."""
    try:
        call("usp_AuditLog_Add", UserId=user_id, Action=action[:255])
    except Exception as e:
        log.warning("audit failed: %s", action)
