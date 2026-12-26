from __future__ import annotations

from typing import Any


class CommerceError(Exception):
    """Structured domain error mapped to both HTTP and MCP error responses."""

    def __init__(
        self,
        code: str,
        message: str,
        *,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details = details or {}

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.details:
            payload["details"] = self.details
        return payload


# Canonical error codes from spec section 9
ALLERGEN_CONFLICT = "ALLERGEN_CONFLICT"
DIET_CONFLICT = "DIET_CONFLICT"
RESTAURANT_CLOSED = "RESTAURANT_CLOSED"
DIFFERENT_RESTAURANT = "DIFFERENT_RESTAURANT"
OUT_OF_CITY = "OUT_OF_CITY"
CONFIRMATION_INVALID = "CONFIRMATION_INVALID"
CONFIRMATION_EXPIRED = "CONFIRMATION_EXPIRED"
CART_CHANGED = "CART_CHANGED"
HIGH_VALUE_ACK_REQUIRED = "HIGH_VALUE_ACK_REQUIRED"
NOT_FOUND = "NOT_FOUND"
CANCEL_NOT_ALLOWED = "CANCEL_NOT_ALLOWED"
EMPTY_CART = "EMPTY_CART"
VALIDATION_ERROR = "VALIDATION_ERROR"
