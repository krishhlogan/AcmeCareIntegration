"""Sync orchestrator.

Reads residents from a provider, writes them to a repository, and returns a
SyncResult describing what happened.

Handles:
- Multi-page pagination (follows next_cursor until None)
- Infinite loop guard (duplicate cursor detection)
- Retries on transient and rate-limit errors (up to MAX_RETRIES attempts)
- Permanent errors mid-pagination (record and stop cleanly)
- Per-record validation errors (skip bad record, continue sync)
- Stale-write protection (existing.updated_at >= incoming.updated_at -> skip)
- SyncResult counter tracking (created / updated / skipped / failed)
"""
from __future__ import annotations

import time
from typing import Any

from dexter_sync.exceptions import (
    MalformedRecordError,
    PermanentProviderError,
    RateLimitError,
    TransientProviderError,
)
from dexter_sync.models import Resident, SyncResult
from dexter_sync.provider_client import MockCareProvider
from dexter_sync.repository import InMemoryRepository

MAX_RETRIES = 3


def _fetch_with_retry(provider: MockCareProvider, cursor: str | None) -> dict[str, Any]:
    """Fetch one page, retrying on transient and rate-limit errors.

    Raises:
        PermanentProviderError: immediately, without retrying.
        TransientProviderError / RateLimitError: after MAX_RETRIES attempts.
    """
    last_exc: Exception | None = None
    for attempt in range(MAX_RETRIES):
        try:
            return provider.list_residents(cursor=cursor)
        except PermanentProviderError:
            raise
        except RateLimitError as exc:
            last_exc = exc
            if exc.retry_after > 0:
                time.sleep(exc.retry_after)
        except TransientProviderError as exc:
            last_exc = exc
    raise last_exc  # type: ignore[misc]


def _upsert(
    resident: Resident,
    repository: InMemoryRepository,
    result: SyncResult,
) -> None:
    """Write resident to repository with stale-write protection.

    - New record  -> created
    - Incoming newer than existing -> updated
    - Incoming same age or older   -> skipped
    """
    existing = repository.get_resident(resident.provider_id)
    if existing is None:
        repository.upsert_resident(resident)
        result.created += 1
    elif existing.updated_at >= resident.updated_at:
        result.skipped += 1
    else:
        repository.upsert_resident(resident)
        result.updated += 1


def run_sync(
    provider: MockCareProvider,
    repository: InMemoryRepository,
) -> SyncResult:
    """Sync residents from the provider into the repository."""
    result = SyncResult()
    cursor: str | None = None
    seen_cursors: set[str | None] = set()

    while True:
        # Infinite loop guard: stop if we've already processed this cursor.
        if cursor in seen_cursors:
            result.errors.append(
                f"duplicate cursor detected ({cursor!r}); stopping to avoid infinite loop"
            )
            break
        seen_cursors.add(cursor)

        try:
            page = _fetch_with_retry(provider, cursor)
        except PermanentProviderError as exc:
            result.errors.append(f"permanent error at cursor={cursor!r}: {exc}")
            break
        except (TransientProviderError, RateLimitError) as exc:
            result.errors.append(
                f"transient error exhausted retries at cursor={cursor!r}: {exc}"
            )
            break

        for raw in page.get("residents", []):
            try:
                resident = Resident.from_provider_payload(raw)
            except MalformedRecordError as exc:
                result.failed += 1
                result.errors.append(
                    f"malformed record (residentId={raw.get('residentId')!r}): {exc}"
                )
                continue

            result.warnings.extend(resident.mapping_warnings)
            _upsert(resident, repository, result)

        cursor = page.get("next_cursor")
        if cursor is None:
            break

    return result
