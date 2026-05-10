"""Edge case tests beyond the public suite.

Covers:
- Retry on rate-limit / transient errors
- Retry exhaustion stops cleanly
- Permanent error mid-pagination (page 1 persists, page 2 aborts)
- Infinite loop guard (duplicate cursor)
- care_level normalization (all three legacy forms) + unrecognisable warning
- full_name mapping (first_name + lastName)
- deleted_at supersedes is_active (including future-dated deleted_at)
- missing last_updated raises MalformedRecordError
"""
from __future__ import annotations

import pytest

from dexter_sync.exceptions import MalformedRecordError
from dexter_sync.models import Resident, _parse_care_level
from dexter_sync.provider_client import FailurePlan, MockCareProvider
from dexter_sync.repository import InMemoryRepository
from dexter_sync.sync import run_sync


# ---------------------------------------------------------------------------
# Retry behaviour
# ---------------------------------------------------------------------------

def test_retry_on_rate_limit_succeeds(data_dir):
    """2 rate-limit errors on page 1 then success — record is still saved."""
    plan = FailurePlan(rate_limit_failures_per_cursor={None: 2})
    provider = MockCareProvider(
        data_dir=data_dir,
        page_files=["provider_page_1.json"],
        failure_plan=plan,
    )
    repo = InMemoryRepository()
    result = run_sync(provider, repo)
    assert repo.count() == 5
    assert result.created == 5
    assert result.failed == 0
    assert result.errors == []


def test_retry_on_transient_error_succeeds(data_dir):
    """2 transient errors on page 1 then success — record is still saved."""
    plan = FailurePlan(transient_failures_per_cursor={None: 2})
    provider = MockCareProvider(
        data_dir=data_dir,
        page_files=["provider_page_1.json"],
        failure_plan=plan,
    )
    repo = InMemoryRepository()
    result = run_sync(provider, repo)
    assert repo.count() == 5
    assert result.created == 5
    assert result.errors == []


def test_retry_exhausted_records_error_and_stops(data_dir):
    """3 transient errors (exhausts MAX_RETRIES=3) — sync stops, error recorded."""
    plan = FailurePlan(transient_failures_per_cursor={None: 3})
    provider = MockCareProvider(
        data_dir=data_dir,
        page_files=["provider_page_1.json"],
        failure_plan=plan,
    )
    repo = InMemoryRepository()
    result = run_sync(provider, repo)
    assert repo.count() == 0
    assert len(result.errors) >= 1
    assert "transient" in result.errors[0].lower() or "exhausted" in result.errors[0].lower()


# ---------------------------------------------------------------------------
# Permanent error mid-pagination
# ---------------------------------------------------------------------------

def test_permanent_error_mid_pagination_preserves_page1(data_dir):
    """Page 1 succeeds (5 records saved); page 2 raises PermanentProviderError.
    Sync stops cleanly — page 1 records are kept and error is recorded.
    """
    plan = FailurePlan(permanent_failure_cursors={"page_2"})
    provider = MockCareProvider(
        data_dir=data_dir,
        page_files=["provider_page_1.json", "provider_page_2.json"],
        failure_plan=plan,
    )
    repo = InMemoryRepository()
    result = run_sync(provider, repo)
    assert repo.count() == 5
    assert result.created == 5
    assert len(result.errors) == 1
    assert "permanent" in result.errors[0].lower()


# ---------------------------------------------------------------------------
# Infinite loop guard
# ---------------------------------------------------------------------------

def test_infinite_loop_guard_terminates(data_dir):
    """duplicate_cursor_trap causes every page to return its own cursor.
    Sync must terminate (not hang) and record the loop detection error.
    """
    provider = MockCareProvider(
        data_dir=data_dir,
        page_files=["provider_page_1.json"],
        duplicate_cursor_trap=True,
    )
    repo = InMemoryRepository()
    result = run_sync(provider, repo)
    assert len(result.errors) >= 1
    assert "duplicate cursor" in result.errors[0].lower()


# ---------------------------------------------------------------------------
# care_level normalization
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("raw_val,expected", [
    (3,         3),
    ("3",       3),
    ("level_3", 3),
    ("Level_3", 3),    # case-insensitive
    (None,      None),
    ("level_0", 0),
    ("unknown", None), # unrecognisable -> None
])
def test_care_level_normalization(raw_val, expected):
    assert _parse_care_level(raw_val) == expected


def test_unrecognisable_care_level_emits_warning(data_dir):
    """An unrecognisable care_level string (e.g. 'high') should not fail the
    record, but must appear in result.warnings so ops can investigate.
    """
    provider = MockCareProvider(
        data_dir=data_dir,
        page_files=["provider_page_judgment.json"],
    )
    repo = InMemoryRepository()

    # Inject an unrecognisable care_level via a minimal raw payload directly
    raw = {
        "residentId": "RES-WARN",
        "first_name": "Test",
        "lastName": "Warn",
        "last_updated": "2024-01-01T00:00:00+00:00",
        "care_level": "high",
    }
    resident = Resident.from_provider_payload(raw)
    assert resident.care_level is None
    assert len(resident.mapping_warnings) == 1
    assert "unrecognised care_level" in resident.mapping_warnings[0]


# ---------------------------------------------------------------------------
# full_name mapping
# ---------------------------------------------------------------------------

def test_full_name_combines_first_and_last():
    raw = {
        "residentId": "RES-TEST",
        "first_name": "Alex",
        "lastName": "Carter",
        "last_updated": "2024-01-10T08:00:00+00:00",
    }
    resident = Resident.from_provider_payload(raw)
    assert resident.full_name == "Alex Carter"


def test_full_name_strips_whitespace():
    raw = {
        "residentId": "RES-TEST",
        "first_name": "  Alex  ",
        "lastName": "  Carter  ",
        "last_updated": "2024-01-10T08:00:00+00:00",
    }
    resident = Resident.from_provider_payload(raw)
    assert resident.full_name == "Alex Carter"


# ---------------------------------------------------------------------------
# deleted_at supersedes is_active
# ---------------------------------------------------------------------------

def test_deleted_at_overrides_is_active_true():
    """deleted_at set + is_active=True -> effective is_active must be False."""
    raw = {
        "residentId": "RES-DEL",
        "first_name": "Gone",
        "lastName": "User",
        "last_updated": "2024-03-04T08:00:00+00:00",
        "is_active": True,
        "deleted_at": "2024-03-05T08:00:00+00:00",
    }
    resident = Resident.from_provider_payload(raw)
    assert resident.is_active is False


def test_is_active_false_without_deleted_at():
    """is_active=False with no deleted_at -> effective is_active is False."""
    raw = {
        "residentId": "RES-INACT",
        "first_name": "Inactive",
        "lastName": "User",
        "last_updated": "2024-03-05T08:00:00+00:00",
        "is_active": False,
    }
    resident = Resident.from_provider_payload(raw)
    assert resident.is_active is False


def test_deleted_at_future_date_treats_as_inactive():
    """deleted_at set to a future date -> resident is treated as inactive immediately.

    Known limitation: we do not compare deleted_at to now(). A future-dated
    deleted_at is treated the same as a past one — the presence of the field
    is the signal, not its value. Documented in the decision memo.
    """
    raw = {
        "residentId": "RES-FUTURE-DEL",
        "first_name": "Future",
        "lastName": "Delete",
        "last_updated": "2024-03-04T08:00:00+00:00",
        "is_active": True,
        "deleted_at": "2099-01-01T00:00:00+00:00",
    }
    resident = Resident.from_provider_payload(raw)
    assert resident.is_active is False


# ---------------------------------------------------------------------------
# last_updated validation
# ---------------------------------------------------------------------------

def test_missing_last_updated_raises_malformed():
    """A record without last_updated must raise MalformedRecordError."""
    raw = {
        "residentId": "RES-NO-TS",
        "first_name": "No",
        "lastName": "Timestamp",
    }
    with pytest.raises(MalformedRecordError, match="missing last_updated"):
        Resident.from_provider_payload(raw)


def test_invalid_last_updated_raises_malformed():
    """A record with a non-ISO last_updated must raise MalformedRecordError."""
    raw = {
        "residentId": "RES-BAD-TS",
        "first_name": "Bad",
        "lastName": "Timestamp",
        "last_updated": "not-a-datetime",
    }
    with pytest.raises(MalformedRecordError, match="invalid last_updated"):
        Resident.from_provider_payload(raw)
