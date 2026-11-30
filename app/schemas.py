from datetime import datetime, timezone
from decimal import Decimal
from typing import Literal, Optional

from pydantic import BaseModel, EmailStr, Field, model_validator

RoleName = Literal["Client", "SpaceManager", "PlatformAdmin"]
StatusName = Literal["Pending", "Confirmed", "Completed", "Cancelled"]


def to_db_dt(dt: datetime) -> datetime:
    """Час зберігаємо в UTC без tzinfo, з точністю до секунди (DATETIME2(0))."""
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.replace(microsecond=0)


# ---------- auth ----------
class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    full_name: Optional[str] = Field(min_length=1, max_length=128)
    phone: Optional[str] = Field(min_length=1, max_length=30)


class LoginIn(BaseModel):
    email: EmailStr
    password: str
    totp_code: Optional[str] = Field(None, min_length=6, max_length=8)
    recovery_code: Optional[str] = Field(None, max_length=32)


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    totp_setup_required: bool = False


class ChangePasswordIn(BaseModel):
    old_password: str
    new_password: str = Field(min_length=8, max_length=128)


class PasswordIn(BaseModel):
    password: str


class TotpCodeIn(BaseModel):
    code: str = Field(min_length=6, max_length=8)


class TotpSetupOut(BaseModel):
    secret: str
    otpauth_uri: str


class RecoveryCodesOut(BaseModel):
    recovery_codes: list[str]


class MessageOut(BaseModel):
    detail: str


class EmailIn(BaseModel):
    email: EmailStr


class TokenIn(BaseModel):
    token: str = Field(min_length=10, max_length=200)


class ResetPasswordIn(TokenIn):
    new_password: str = Field(min_length=8, max_length=128)


# ---------- users ----------
class UserOut(BaseModel):
    id: int
    email: str
    full_name: Optional[str] = None
    phone: Optional[str] = None
    role: RoleName
    is_blocked: bool
    is_email_verified: bool = False
    is_totp_enabled: Optional[bool] = None
    created_at: datetime


class RoleIn(BaseModel):
    role: RoleName


class BlockedIn(BaseModel):
    is_blocked: bool


# ---------- coworking / workspace ----------
class CoworkingUpdateIn(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    address: str = Field(min_length=1, max_length=255)
    amenities: Optional[str] = Field(None, max_length=500)


class CoworkingIn(CoworkingUpdateIn):
    manager_id: Optional[int] = None   # лише PlatformAdmin; для SpaceManager = він сам


class CoworkingOut(BaseModel):
    id: int
    name: str
    address: str
    amenities: Optional[str] = None
    manager_id: Optional[int] = None
    workspace_count: Optional[int] = None


class ManagerIn(BaseModel):
    manager_id: int


class WorkspaceCreateIn(BaseModel):
    type: str = Field(min_length=1, max_length=50)
    price_per_hour: Decimal = Field(ge=0, max_digits=10, decimal_places=2)
    is_open_for_booking: bool = True


class WorkspaceUpdateIn(BaseModel):
    type: str = Field(min_length=1, max_length=50)
    price_per_hour: Decimal = Field(ge=0, max_digits=10, decimal_places=2)


class OpenIn(BaseModel):
    is_open_for_booking: bool


class WorkspaceOut(BaseModel):
    id: int
    coworking_id: int
    type: str
    price_per_hour: Decimal
    is_open_for_booking: bool


class BlacklistIn(BaseModel):
    user_id: int
    reason: Optional[str] = Field(None, max_length=500)


class BlacklistOut(BaseModel):
    id: int
    user_id: int
    email: Optional[str] = None
    coworking_id: Optional[int] = None
    reason: Optional[str] = None


# ---------- booking / payment ----------
class _TimeRange(BaseModel):
    start_time: datetime
    end_time: datetime

    @model_validator(mode="after")
    def _check(self):
        if to_db_dt(self.end_time) <= to_db_dt(self.start_time):
            raise ValueError("end_time має бути пізніше за start_time")
        return self


class BookingCreateIn(_TimeRange):
    workspace_id: int
    user_id: Optional[int] = None
    client_name: Optional[str] = Field(None, max_length=128)
    client_phone: Optional[str] = Field(None, max_length=30)
    client_email: Optional[str] = Field(None, max_length=128)

class CancelRequestIn(BaseModel):
    reason: Optional[str] = Field(None, max_length=500)

class BookingUpdateIn(_TimeRange):
    pass

class BookingOut(BaseModel):
    id: int
    user_id: Optional[int] = None
    email: Optional[str] = None
    full_name: Optional[str] = None
    phone: Optional[str] = None
    workspace_id: int
    workspace_type: Optional[str] = None
    coworking_id: Optional[int] = None
    coworking_name: Optional[str] = None
    price_per_hour: Optional[Decimal] = None
    start_time: datetime
    end_time: datetime
    status: StatusName
    cancel_requested: bool = False
    cancel_reason: Optional[str] = None
    refund_percent: Optional[int] = None
    refund_amount: Optional[Decimal] = None

class RefundIn(BaseModel):
    refund_percent: Optional[int] = Field(None, ge=0, le=100)
    refund_amount: Optional[Decimal] = Field(None, ge=0)

class PaymentOut(BaseModel):
    id: int
    booking_id: int
    amount: Decimal
    status: str
    paid_at: Optional[datetime] = None


class AuditOut(BaseModel):
    id: int
    user_id: int
    action: str
    created_at: datetime


# ---------- план залу ----------
class LayoutItemIn(BaseModel):
    workspace_id: int
    x: float = Field(ge=0, le=100)
    y: float = Field(ge=0, le=100)
    code: Optional[str] = Field(None, max_length=20)
    features: str = Field("s", max_length=3, pattern="^[swp]*$")   # s=розетка, w=вікно, p=ПК
    capacity: int = Field(1, ge=1, le=50)
    hall: str = Field("Основний зал", min_length=1, max_length=60)


class LayoutIn(BaseModel):
    items: list[LayoutItemIn] = Field(max_length=500)

    @model_validator(mode="after")
    def _unique(self):
        ids = [i.workspace_id for i in self.items]
        if len(ids) != len(set(ids)):
            raise ValueError("Одне робоче місце вказано на плані двічі")
        return self


class LayoutItemOut(LayoutItemIn):
    pass


class ShapeIn(BaseModel):
    kind: Literal["wall", "door", "zone"]
    hall: str = Field(min_length=1, max_length=60)
    x1: float = Field(ge=0, le=100)
    y1: float = Field(ge=0, le=100)
    x2: float = Field(ge=0, le=100)
    y2: float = Field(ge=0, le=100)
    label: Optional[str] = Field(None, max_length=40)


class ShapesIn(BaseModel):
    items: list[ShapeIn] = Field(max_length=1000)


class ShapeOut(ShapeIn):
    pass


# ---------- налаштування коворкінгу ----------
class SettingsIn(BaseModel):
    open_hour: int = Field(ge=0, le=23)
    close_hour: int = Field(ge=1, le=24)
    max_desk_hours: int = Field(ge=1, le=24)
    max_room_hours: int = Field(ge=1, le=24)

    @model_validator(mode="after")
    def _check(self):
        if self.close_hour <= self.open_hour:
            raise ValueError("close_hour має бути пізніше за open_hour")
        return self


class SettingsOut(SettingsIn):
    pass