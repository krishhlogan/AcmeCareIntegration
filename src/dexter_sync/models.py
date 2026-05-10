"""Internal data models.

Resident is the internal representation persisted to the repository.
SyncResult summarizes a sync run.

The provider's payload schema is documented in `docs/PROVIDER_API.md` —
read it before extending the mapping below.
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from dexter_sync.exceptions import MalformedRecordError


def _parse_care_level(val: Any) -> int | None:
    """Normalize care_level from int, numeric string, or level-prefixed string.

    Accepted forms (per PROVIDER_API.md v2.1):
        3           -> 3
        "3"         -> 3
        "level_3"   -> 3  (case-insensitive prefix)
        None        -> None
    Anything unrecognisable is treated as unassessed (None).
    """
    if val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str):
        lower = val.strip().lower()
        if lower.startswith("level_"):
            try:
                return int(lower[len("level_"):])
            except ValueError:
                return None
        try:
            return int(lower)
        except ValueError:
            return None
    return None


class Resident(BaseModel):
    """Internal resident record."""

    model_config = ConfigDict(frozen=False, str_strip_whitespace=True)

    provider_id: str
    full_name: str
    date_of_birth: date | None = None
    room: str | None = None
    care_level: int | None = None
    updated_at: datetime
    is_active: bool = True
    # Populated during mapping; drained into SyncResult.warnings by the sync loop.
    mapping_warnings: list[str] = Field(default_factory=list)

    @classmethod
    def from_provider_payload(cls, raw: dict[str, Any]) -> "Resident":
        """Map a raw provider payload into the internal Resident model."""
        mapping_warnings: list[str] = []

        provider_id = raw.get("residentId")
        if not provider_id:
            raise MalformedRecordError("missing residentId", raw=raw)

        # full_name: combine first_name + lastName (both documented as required)
        first_name = (raw.get("first_name") or "").strip()
        last_name = (raw.get("lastName") or "").strip()
        full_name = f"{first_name} {last_name}".strip()
        if not full_name:
            raise MalformedRecordError("missing first_name and lastName", raw=raw)

        # last_updated is required — used as the canonical staleness key
        if "last_updated" not in raw or raw["last_updated"] is None:
            raise MalformedRecordError("missing last_updated", raw=raw)
        try:
            updated_at = datetime.fromisoformat(raw["last_updated"])
        except (ValueError, TypeError) as exc:
            raise MalformedRecordError(
                f"invalid last_updated: {raw['last_updated']!r}", raw=raw
            ) from exc

        # dob is optional; if present it must be a valid ISO date
        dob_raw = raw.get("dob")
        if dob_raw is not None:
            try:
                date_of_birth: date | None = date.fromisoformat(dob_raw)
            except (ValueError, TypeError) as exc:
                raise MalformedRecordError(
                    f"invalid dob: {dob_raw!r}", raw=raw
                ) from exc
        else:
            date_of_birth = None

        # care_level: normalise all legacy forms; warn if value is unrecognisable
        raw_care_level = raw.get("care_level")
        care_level = _parse_care_level(raw_care_level)
        if raw_care_level is not None and care_level is None and not isinstance(raw_care_level, int):
            mapping_warnings.append(
                f"residentId={provider_id!r}: unrecognised care_level {raw_care_level!r}, treating as unassessed"
            )

        # deleted_at supersedes is_active (PROVIDER_API.md v2.0 binding rule).
        # Use `not deleted_at` so that legacy false / "" payloads are also treated
        # as "not deleted", consistent with None.
        deleted_at = raw.get("deleted_at")
        effective_is_active = not deleted_at and bool(raw.get("is_active", True))

        return cls(
            provider_id=str(provider_id),
            full_name=full_name,
            date_of_birth=date_of_birth,
            room=raw.get("room"),
            care_level=care_level,
            updated_at=updated_at,
            is_active=effective_is_active,
            mapping_warnings=mapping_warnings,
        )


class SyncResult(BaseModel):
    """Outcome of a sync run."""

    created: int = 0
    updated: int = 0
    skipped: int = 0
    failed: int = 0
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

    @property
    def total_processed(self) -> int:
        return self.created + self.updated + self.skipped + self.failed
