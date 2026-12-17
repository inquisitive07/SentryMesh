"""Message schemas for SentryMesh.

Alert fields are SETTLED; names/values are PROPOSED (see README_TEAM.md section 5).
Heartbeat and status messages are new in Phase 1.
"""
import base64
import binascii
import json
from datetime import datetime
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator, model_validator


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
    # Optional bridge fields (node_01), all lenient like threat (a bad value is dropped, never rejects the alert):
    #   consistency  share (0-1) of the last 5 windows whose top class equals the alert class
    #   group        4-group display: background | person | tool | vehicle | unclear ("type unclear")
    #   group_conf   probability of that group (0-1)
    # `verified` is accepted for compatibility, but the backend ignores it for real nodes: only a linked CV Camera
    # event verifies a sensor alert (fusion.py). Simulated nodes (sim_*) keep it.
    consistency: float | None = None
    group: str | None = None
    group_conf: float | None = None

    @field_validator("group", mode="before")
    @classmethod
    def _group_or_none(cls, v):
        return v.strip().lower() if isinstance(v, str) and 0 < len(v.strip()) <= 16 else None

    @field_validator("threat", "consistency", "group_conf", mode="before")
    @classmethod
    def _unit_float_or_none(cls, v):
        if isinstance(v, bool) or not isinstance(v, (int, float, str)):
            return None
        try:
            x = float(v)
        except ValueError:
            return None
        return round(x, 4) if 0.0 <= x <= 1.0 else None


class CVAlertIn(BaseModel):
    """HTTP ingestion payload for edge CV intrusion alerts."""

    model_config = ConfigDict(populate_by_name=True, extra="ignore")

    node_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    timestamp: datetime
    cls: Literal["perimeter_breach"] = Field(alias="class")
    source: Literal["cv"]
    reason: str = Field(min_length=1, max_length=120)
    confidence: float = Field(ge=0.0, le=1.0)
    verified: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)
    event_uid: str | None = Field(default=None, min_length=8, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")
    snapshot_b64: str | None = None
    _snapshot_bytes: bytes | None = PrivateAttr(default=None)

    @field_validator("timestamp")
    @classmethod
    def _require_tz_aware(cls, v: datetime) -> datetime:
        if v.tzinfo is None or v.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
        return v

    @field_validator("metadata")
    @classmethod
    def _validate_metadata_size(cls, v: dict[str, Any]) -> dict[str, Any]:
        try:
            encoded = json.dumps(v).encode("utf-8")
        except (TypeError, ValueError) as exc:
            raise ValueError(f"metadata must be JSON-serializable: {exc}") from exc
        if len(encoded) > 4096:
            raise ValueError("metadata exceeds 4096 bytes when serialized")
        return v

    @model_validator(mode="after")
    def _decode_snapshot(self):
        if self.snapshot_b64 is None:
            self._snapshot_bytes = None
            return self
        if len(self.snapshot_b64) > 2_100_000:
            raise ValueError("snapshot_b64 exceeds maximum length of 2,100,000 characters")
        try:
            raw = base64.b64decode(self.snapshot_b64, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f"snapshot_b64 is not valid base64: {exc}") from exc
        if len(raw) > 1_500_000:
            raise ValueError("decoded snapshot exceeds 1,500,000 bytes")
        if not raw.startswith(b"\xff\xd8\xff"):
            raise ValueError("snapshot_b64 must decode to a JPEG image")
        self._snapshot_bytes = raw
        return self

    def snapshot_bytes(self) -> bytes | None:
        """Return the validated decoded JPEG bytes, or None if no snapshot was provided."""
        return self._snapshot_bytes


class CVHeartbeatIn(BaseModel):
    """Link-status ping from the edge CV publisher (POST /cv/heartbeat). Kept in memory only."""

    model_config = ConfigDict(extra="ignore")

    node_id: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    ip: str | None = Field(default=None, max_length=64)
    fps: float | None = Field(default=None, ge=0, le=1000)
    source_name: str | None = Field(default=None, max_length=128)
    spooled: int | None = Field(default=None, ge=0, le=100000)  # alerts waiting in the edge spool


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
