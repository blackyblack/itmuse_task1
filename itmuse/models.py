from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Permission = Literal[
    "PAYMENT_INFORMATION",
    "TAX_PAYMENT",
    "INCOME_LIST",
    "INCOME_SUMMARY",
    "CANCEL_INCOME",
    "CANCEL_ANY_INCOME",
    "TAXPAYER_UPDATE",
    "PERMISSIONS_MGMT",
    "INCOME_REGISTRATION",
]


class BindRequest(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    full_name: str = Field(min_length=1)
    inn: str = Field(min_length=12, max_length=12)
    phone: str = Field(min_length=8, max_length=16)
    permissions: list[Permission] = Field(min_length=1)

    @field_validator("inn")
    @classmethod
    def validate_inn(cls, value: str) -> str:
        if not (value.isascii() and value.isdigit()):
            raise ValueError("INN must contain only digits")
        return value

    @field_validator("phone")
    @classmethod
    def validate_phone(cls, value: str) -> str:
        digits = value[1:]
        if not value.startswith("+") or digits.startswith("0"):
            raise ValueError("Phone must start with + followed by a nonzero country code")
        if not (digits.isascii() and digits.isdigit()):
            raise ValueError("Phone must contain only digits after +")
        return value


class User(BaseModel):
    full_name: str
    inn: str
    phone: str
    status: Literal["PENDING", "IN_PROGRESS", "COMPLETED", "FAILED"]
    requested_permissions: list[Permission]
    permissions: list[Permission]
    error: str | None
