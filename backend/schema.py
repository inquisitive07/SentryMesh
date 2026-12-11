"""Message schemas for SentryMesh.

Alert fields are SETTLED; names/values are PROPOSED (see README_TEAM.md section 5).
Heartbeat and status messages are new in Phase 1.
"""
import json
from datetime import datetime
from enum import Enum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class IntrusionClass(str, Enum):
    normal_noise = "normal_noise"
    walk_run = "walk_run"
    vehicle = "vehicle"
    digging = "digging"
    climbing_cutting = "climbing_cutting"


class Alert(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    node_id: str
    timestamp: datetime
    # "class" is a reserved word in Python, so the JSON key "class" maps to cls
    cls: IntrusionClass = Field(alias="class")
    confidence: float = Field(ge=0.0, le=1.0)
    verified: bool
    # Optional node threat score (node_01 bridge: 1 - P(normal_noise)), 0-1. Absent = not reported.
    # A malformed or out-of-range value is dropped, never rejects the alert.
    threat: float | None = None

    @field_validator("threat", mode="before")
    @classmethod
    def _unit_float_or_none(cls, v):
        if isinstance(v, bool) or not isinstance(v, (int, float, str)):
            return None
        try:
            x = float(v)
        except ValueError:
            return None
        return round(x, 4) if 0.0 <= x <= 1.0 else None


class Heartbeat(BaseModel):
    """Optional metadata sent on sentrymesh/<node_id>/heartbeat. An empty payload is also a valid heartbeat."""

    model_config = ConfigDict(extra="ignore")

    timestamp: datetime | None = None
    firmware_version: str | None = Field(default=None, max_length=64)
    ip: str | None = Field(default=None, max_length=64)
    uptime_s: int | None = Field(default=None, ge=0)
    # Piezo sensor health from the node's vibration detector: "ok" | "stuck" | "offset". Absent = not reported.
    # A malformed value (not a short string) is dropped, never rejects the heartbeat (the node stays online).
    piezo_health: str | None = None

    @field_validator("piezo_health", mode="before")
    @classmethod
    def _short_text_or_none(cls, v):
        return v.strip().lower() if isinstance(v, str) and 0 < len(v.strip()) <= 16 else None


def parse_status(payload: bytes) -> str | None:
    """Parse a status payload. Accepts plain text 'online'/'offline' or JSON {"status": "online"}.

    Returns 'online', 'offline', or None if the payload is not a valid status.
    """
    text = payload.decode("utf-8", errors="replace").strip()
    if text.startswith("{"):
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return None
        text = str(data.get("status", "")) if isinstance(data, dict) else ""
    text = text.strip().lower()
    return text if text in ("online", "offline") else None
