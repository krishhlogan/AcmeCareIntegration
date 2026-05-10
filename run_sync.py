"""Local runner for manual sync testing.

Usage:
    python run_sync.py                  # happy path (2 pages)
    python run_sync.py --errors         # page with malformed records
    python run_sync.py --rate-limit     # 2 rate-limit errors then success
    python run_sync.py --transient      # 2 transient errors then success
    python run_sync.py --permanent      # permanent error on page 2
    python run_sync.py --loop-trap      # infinite loop guard demo
    python run_sync.py --seeded         # pre-seeded repo (staleness demo)
    python run_sync.py --warn           # unrecognisable care_level warning demo
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from dexter_sync.models import Resident
from dexter_sync.provider_client import FailurePlan, MockCareProvider
from dexter_sync.repository import InMemoryRepository
from dexter_sync.sync import run_sync

DATA_DIR = Path(__file__).parent / "data"


def build_provider(args: argparse.Namespace) -> MockCareProvider:
    if args.errors:
        return MockCareProvider(
            data_dir=DATA_DIR,
            page_files=["provider_page_with_errors.json"],
        )
    if args.loop_trap:
        return MockCareProvider(
            data_dir=DATA_DIR,
            page_files=["provider_page_1.json"],
            duplicate_cursor_trap=True,
        )
    if args.rate_limit:
        plan = FailurePlan(rate_limit_failures_per_cursor={None: 2})
        return MockCareProvider(
            data_dir=DATA_DIR,
            page_files=["provider_page_1.json", "provider_page_2.json"],
            failure_plan=plan,
        )
    if args.transient:
        plan = FailurePlan(transient_failures_per_cursor={None: 2})
        return MockCareProvider(
            data_dir=DATA_DIR,
            page_files=["provider_page_1.json", "provider_page_2.json"],
            failure_plan=plan,
        )
    if args.permanent:
        plan = FailurePlan(permanent_failure_cursors={"page_2"})
        return MockCareProvider(
            data_dir=DATA_DIR,
            page_files=["provider_page_1.json", "provider_page_2.json"],
            failure_plan=plan,
        )
    if args.warn:
        return MockCareProvider(
            data_dir=DATA_DIR,
            page_files=["provider_page_warn.json"],
        )
    # default: happy path
    return MockCareProvider(
        data_dir=DATA_DIR,
        page_files=["provider_page_1.json", "provider_page_2.json"],
    )


def build_repo(args: argparse.Namespace) -> InMemoryRepository:
    repo = InMemoryRepository()
    if args.seeded:
        fixture = DATA_DIR / "existing_residents.json"
        with open(fixture, encoding="utf-8") as f:
            data = json.load(f)
        for raw in data["residents"]:
            repo.upsert_resident(
                Resident(
                    provider_id=raw["provider_id"],
                    full_name=raw["full_name"],
                    date_of_birth=raw.get("date_of_birth"),
                    room=raw.get("room"),
                    care_level=raw.get("care_level"),
                    updated_at=datetime.fromisoformat(raw["updated_at"]),
                    is_active=raw.get("is_active", True),
                )
            )
        print(f"[repo] pre-seeded with {repo.count()} resident(s)\n")
    return repo


def main() -> None:
    parser = argparse.ArgumentParser(description="Run provider sync locally.")
    parser.add_argument("--errors",    action="store_true", help="Use malformed-record fixture")
    parser.add_argument("--rate-limit",action="store_true", help="Simulate 2 rate-limit errors on page 1")
    parser.add_argument("--transient", action="store_true", help="Simulate 2 transient errors on page 1")
    parser.add_argument("--permanent", action="store_true", help="Simulate permanent error on page 2")
    parser.add_argument("--loop-trap", action="store_true", help="Simulate infinite cursor loop")
    parser.add_argument("--seeded",    action="store_true", help="Pre-seed repo (staleness demo)")
    parser.add_argument("--warn",      action="store_true", help="Unrecognisable care_level warning demo")
    args = parser.parse_args()

    provider = build_provider(args)
    repo = build_repo(args)

    print("Running sync...")
    result = run_sync(provider, repo)

    print(f"\n--- SyncResult ---")
    print(f"  created : {result.created}")
    print(f"  updated : {result.updated}")
    print(f"  skipped : {result.skipped}")
    print(f"  failed  : {result.failed}")
    print(f"  total   : {result.total_processed}")

    if result.errors:
        print(f"\n--- Errors ({len(result.errors)}) ---")
        for e in result.errors:
            print(f"  ! {e}")

    if result.warnings:
        print(f"\n--- Warnings ({len(result.warnings)}) ---")
        for w in result.warnings:
            print(f"  ~ {w}")

    print(f"\n--- Repository ({repo.count()} residents) ---")
    for r in repo.list_residents():
        print(
            f"  {r.provider_id:<10} | {r.full_name:<20} | "
            f"room={str(r.room):<10} | care_level={str(r.care_level):<4} | "
            f"active={r.is_active} | updated_at={r.updated_at.date()}"
        )

    print(f"\n[provider] call_count={provider.call_count}")


if __name__ == "__main__":
    main()
