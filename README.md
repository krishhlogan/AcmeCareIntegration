# Backend Assignment: Provider Sync Reliability Challenge

## Context

At Dexter Health, our backend connects with third-party healthcare software
providers and synchronizes operational care data into our internal systems.

In this assignment, you will work with a small existing Python codebase that
simulates a resident data sync from a third-party provider into a Firestore-like
repository.

The current implementation is a thin happy-path skeleton. Your job is to make
it production-grade enough to be trusted with real care data.

## Setup

Python 3.11 or newer required. On macOS and many Linux distros the system
`python3` is older than 3.11 and the editable install will fail with a
confusing setuptools error — use `python3.11` explicitly to be safe.

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[dev]"
pytest
```

No cloud accounts, Docker, Postgres, Redis, or external services. Everything
runs locally and deterministically.

After setup, `pytest` should report **6 passed, 5 failed**. That is your
starting line — the failing public tests are part of the spec.

## Your Task

Make the running sync trustworthy. The failing public tests and
`docs/PROVIDER_API.md` together describe the gap between what the starter
does and what we need.

In broad strokes:

1. **Reliability** — pagination, retries, rate-limit handling, no infinite
   loops, no silent error swallowing.
2. **Data integrity** — idempotent re-runs, no duplicate residents, no stale
   data overwriting newer internal records, partial failures must not corrupt
   valid data.
3. **Validation & mapping** — read the provider docs carefully. Some fields
   are messier than the starter assumes. Surface validation errors with
   enough context to debug. Map provider `first_name` + `lastName` into the
   internal `full_name` field.
4. **Tests** — add at least 3 meaningful tests beyond the public suite.
   Cover edge cases that aren't already exercised.
5. **Notes & decision memo** — write up your approach, tradeoffs, and the
   design decisions you made when the docs were ambiguous (see
   "Decision memo" at the bottom of this file).

## Assumptions you can make

These corners are intentionally underspecified — exactly like real provider
integrations. Pick a defensible answer and document it. You will not be
punished for a reasonable choice.

- **Stale-write protection:** treating `existing.updated_at >= incoming.updated_at`
  as "skip" is acceptable. Strict `>` is also acceptable. Be consistent.
- **Counter semantics:** `created` for fresh inserts, `updated` for
  newer-overwrites, `skipped` for stale-protected, `failed` for malformed or
  validation errors. A stale-skip increments `skipped`, not `updated=0`.
- **Retry budget:** ≥ 3 attempts on transient / 429 errors is expected.
  Exponential backoff is a plus but not required.
- **Retry timing:** the test simulator uses `retry_after = 0` so retries do
  not wait. If your retry helper layers its own backoff on top, keep the
  per-attempt sleep small (≤ ~1s) — the test grader has a per-test timeout
  and a backoff that ignores `retry_after` may flake.
- **Permanent error mid-pagination:** record it in `result.errors` and stop
  the run cleanly. Do not retry. Do not silently continue.
- **Sync entrypoint signature:** keep
  `run_sync(provider, repository) -> SyncResult` so the grading harness can
  call your code unchanged.

## Timebox

Please block a focused **4-hour window** for the assignment. The timer starts
when you open the PandaDoc briefing we sent you.

It is fine — and expected — that you make tradeoffs to fit the timebox. If
setup issues or life interruptions materially affect your available time, just
note that in your submission. Tell us what you chose to prioritise and what
you would improve with more time.

## AI Tools

You are encouraged to use Claude Code, Codex, Cursor, Copilot, ChatGPT, or
similar tools. Use whatever you would use in a real job.

We evaluate the **final outcome**: reliability, data integrity, tests,
judgment, and your ability to explain the solution. We do not penalise AI
usage.

We will, however, ask you to walk through and defend your solution in the
next interview round, so make sure you understand what you submitted.

## What We Care About

- Correctness and end-to-end reliability
- Data integrity and idempotency
- Validation and graceful failure handling
- Meaningful tests, including for edge cases
- Simple, maintainable code
- Clear tradeoffs, documented decisions, and honest communication

## What We Don't Care About

- Avoiding AI tools
- Perfect architecture
- Unnecessary frameworks
- Real cloud deployment
- Building a full production system
- Adding unrelated features

## Codebase Tour

```
src/dexter_sync/
  models.py            # Pydantic models + provider->internal mapping
  exceptions.py        # Error hierarchy: provider, rate-limit, malformed-record
  provider_client.py   # Mock provider — reads JSON fixtures, simulates failures
  repository.py        # In-memory Firestore-like store, no business logic
  sync.py              # Orchestrator — your main focus
tests/
  conftest.py
  test_public_sync.py            # behavioural tests — several are red
  test_public_provider_client.py # simulator sanity checks (already green)
docs/
  PROVIDER_API.md      # synthetic provider docs — read this carefully
data/
  provider_page_*.json           # paginated provider fixtures
  provider_page_with_errors.json # malformed records
  provider_page_judgment.json    # ambiguity fixtures (see PROVIDER_API.md)
  existing_residents.json        # pre-seeded internal state for staleness test
logs/
  failed_sync.log                # example log shape — read for context
```

## Submission

Submit either:
1. A GitHub repository link (private or public, both fine), or
2. A zip file with your solution.

Please include in your README:
- What you changed and why
- Tradeoffs you made
- What you would improve with more time
- How you used AI tools (if applicable) and how you verified output
- How you ran and validated your solution
- Your honest time spent

---

## Your Notes

### What I changed and why

**`models.py`**
- `full_name` now combines `first_name + lastName` (the starter only used `first_name`).
- Added `_parse_care_level()` to normalise all three legacy forms (`3`, `"3"`, `"level_3"`) into `int | None`. Unrecognisable strings (e.g. `"high"`) resolve to `None` and emit a `mapping_warning` rather than failing the record — the level is unknown, not the record.
- `date_of_birth` is now parsed from `dob`; an invalid ISO date raises `MalformedRecordError`.
- `last_updated` is guarded: missing or unparseable raises `MalformedRecordError`.
- `is_active` now applies the `deleted_at` override: `effective_is_active = not deleted_at and is_active`. Using `not deleted_at` (rather than `deleted_at is None`) also handles legacy payloads that send `false` or `""` for the field.
- Added `mapping_warnings: list[str]` to `Resident` so per-field warnings can bubble up to `SyncResult.warnings` without aborting the record.

**`sync.py`** (full rewrite of the orchestrator)
- Pagination loop following `next_cursor` until `None`.
- Infinite loop guard via a `seen_cursors` set — duplicate cursor stops the run and records an error.
- `_fetch_with_retry()` retries up to 3 times on `RateLimitError` and `TransientProviderError`, honouring `retry_after`. `PermanentProviderError` is re-raised immediately.
- Per-record `MalformedRecordError` is caught — bad record increments `failed`, appends to `errors`, and sync continues with the next record.
- `_upsert()` implements stale-write protection and correctly increments `created` / `updated` / `skipped`.

**`tests/test_sync_edge_cases.py`** (new file, 20 tests)
Covers retry success, retry exhaustion, permanent error mid-pagination, infinite loop guard, all `care_level` normalization forms, unrecognisable `care_level` warning, `full_name` mapping, `deleted_at` override (including future-dated), and missing/invalid `last_updated`.

---

### Tradeoffs

- **Retry budget is exactly 3.** Simple and meets the spec. Exponential backoff is not implemented — the test harness uses `retry_after=0` and has a per-test timeout, so layering additional sleep would cause flakiness.
- **Stale-write uses `>=`.** `existing.updated_at >= incoming.updated_at` skips same-timestamp re-sends. This is idempotent and conservative — a record already at the same timestamp carries no new information worth overwriting.
- **Unrecognisable `care_level` → `None` + warning**, not a hard failure. The resident's other data is valid; losing care level is preferable to dropping the whole record. The warning surfaces it for ops to investigate.
- **Future `deleted_at` treats the resident as inactive immediately.** The docs do not address scheduled deletions. The conservative choice is to treat the presence of `deleted_at` as the signal, not its value. Documented as a known limitation.
- **`mapping_warnings` on `Resident` model.** Avoids changing `from_provider_payload`'s return type while still letting warnings reach `SyncResult`. The field is not part of the business record — it is transient plumbing.

---

### Known gaps / what I'd improve with more time

- **Future `deleted_at`**: should compare `deleted_at <= now()` before marking inactive. Currently, any non-null `deleted_at` immediately deactivates the resident, which is wrong for scheduled discharges.
- **`deleted_at` un-set on re-sync**: if a provider re-sends a record with `deleted_at` removed, the resident is reactivated based on `is_active`. This could accidentally reinstate a deleted resident. A production system should track deletion state internally and require an explicit reversal signal.
- **`last_modified_by_caregiver` risk**: ignored per docs, but there is a real window where a caregiver tablet edit sits in `last_modified_by_caregiver` before it propagates to `last_updated`. During that window, staleness protection could cause us to skip a newer provider record. Worth monitoring in production.
- **No structured logging.** The `failed_sync.log` example shows the expected log shape. Adding a proper logger with `run_id`, `cursor`, and `residentId` context would make production debugging significantly easier.
- **No test for `care_level` warning reaching `SyncResult.warnings` end-to-end** (only tested at the model level). A full sync-loop test with a fixture containing `"high"` would close that gap.

---

### How I used AI tools

Used Claude Code throughout. It helped with the initial code skeleton, test structure, and wording of the decision memo. All logic was reviewed and understood before accepting — in particular, the `deleted_at is None` vs `not deleted_at` bug was caught during review and corrected. The implementation was verified by running `pytest` (31 passed) and manually running `python run_sync.py` against each failure scenario (`--rate-limit`, `--permanent`, `--loop-trap`, `--seeded`, `--errors`).

---

### How I ran and validated the solution

```bash
python -m venv .venv
source .venv/Scripts/activate
pip install -e ".[dev]"

# Full test suite — 31 passed
pytest -v

# Manual runs
python run_sync.py                 # happy path
python run_sync.py --seeded        # staleness demo (RES-9000 skipped)
python run_sync.py --rate-limit    # retry demo
python run_sync.py --permanent     # mid-pagination abort
python run_sync.py --loop-trap     # infinite loop guard
python run_sync.py --errors        # malformed record handling
```

---

### Decision memo

1. **`care_level` polymorphism** — `_parse_care_level(val)` normalises all three legacy forms: integers pass through, numeric strings are cast with `int()`, `"level_N"` strings have the prefix stripped (case-insensitively) then cast, and `null` / missing maps to `None`. Any unrecognisable string (e.g. `"high"`) also maps to `None` and emits a `mapping_warning` rather than failing the record.

2. **`deleted_at` vs `is_active`** — `deleted_at` wins. `effective_is_active = not deleted_at and is_active`. The PROVIDER_API.md v2.0 binding rule is explicit: *"When `deleted_at` is set, treat the resident as inactive even if `is_active` is `true`."* `deleted_at` is the newer, authoritative mechanism; `is_active` predates v2.0 and was never retrofitted on legacy records. Using `not deleted_at` rather than `deleted_at is None` also handles legacy payloads that send `false` or `""`.

3. **Staleness key** — `last_updated`, mapped to `Resident.updated_at`. The v1.8 binding rule is unambiguous: `last_modified_by_caregiver` is informational only. Using it would also introduce inconsistency across pre-v1.8 records that lack the field entirely.

4. **Undocumented edge cases:**
   - *`care_level`*: A free-text label like `"high"` or `"critical"` — not covered by the docs. My code maps it to `None` and emits a warning. This is safe but silently loses intent; a production system should alert and investigate the new variant.
   - *`deleted_at`*: A future-dated timestamp (e.g. a scheduled discharge date). The docs only say "if set, treat as inactive" — they do not qualify by time. My code treats any non-null `deleted_at` as inactive immediately, which is conservative but wrong for scheduled future deletions. Documented as a known limitation.
   - *`last_modified_by_caregiver`*: A caregiver edits a record on tablet at `09:00`; the provider's server-side `last_updated` doesn't propagate until `09:30` due to queue backlog. A sync at `09:15` sees `last_updated=08:00` and, using only that field, may overwrite a newer internal record with a stale-looking provider one — the exact failure staleness protection is meant to prevent. My code ignores this per the docs, but flags it as a known risk worth monitoring.
