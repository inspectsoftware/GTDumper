"""Tests that the CDN hunter guesses the bucket names Ubisoft really used."""

from __future__ import annotations

import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from gtdumper.trackers.cdn_hunter import bucket_ids_for_day, generate_candidate_bucket_ids

REAL_BUCKETS = {
    "0202409190": date(2024, 9, 19),
    "0251220240": date(2024, 12, 25),
    "020120250": date(2025, 1, 2),
    "0120220264": date(2026, 2, 12),
    "0190520268": date(2026, 5, 19),
    "010620263": date(2026, 6, 1),
    "0250620268": date(2026, 6, 25),
    "024920264": date(2026, 9, 24),
    "141020263": date(2026, 10, 14),
    "0171220264": date(2026, 12, 17),
    "0171220260": date(2026, 12, 17),
    "1712020261": date(2026, 12, 17),
    "181220260": date(2026, 12, 18),
}


def test_real_buckets_are_guessed_from_their_upload_day() -> None:
    missed = [bucket for bucket, day in REAL_BUCKETS.items() if bucket not in bucket_ids_for_day(day)]
    assert not missed, missed


def test_live_bucket_day_is_probed_in_every_spelling() -> None:
    candidates = generate_candidate_bucket_ids("0171220264", days_back=0, days_forward=0)
    assert candidates[0] == "0171220264"
    assert {"0171220260", "1712020261"} <= set(candidates)
    assert len(candidates) == len(set(candidates))


def test_undated_live_and_custom_buckets_are_kept() -> None:
    candidates = generate_candidate_bucket_ids("252141026", days_back=0, days_forward=0, extra_ids=[" 150726456789 "])
    assert candidates[0] == "252141026" and candidates[-1] == "150726456789"


if __name__ == "__main__":
    test_real_buckets_are_guessed_from_their_upload_day()
    test_live_bucket_day_is_probed_in_every_spelling()
    test_undated_live_and_custom_buckets_are_kept()
    print("PASS: known bucket spellings are probed")
