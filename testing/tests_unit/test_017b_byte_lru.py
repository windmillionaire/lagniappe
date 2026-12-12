"""Payload limits for process-local public documents and binary responses."""

import pytest

from lagniappe.core.tools.cache.byte_lru import ByteLRU


pytestmark = pytest.mark.unit


def test_binary_cache_evicts_by_recency_and_accounts_for_replacements():
    lru = ByteLRU(size_of=len, max_bytes=10, max_entry_bytes=6)
    lru.set(("gs://b/a", "1"), b"12345")
    lru.set(("gs://b/b", "1"), b"abcde")
    assert lru.total_bytes == 10

    # Reading "a" refreshes its recency so inserting "c" evicts "b", not "a".
    assert lru.get(("gs://b/a", "1")) == b"12345"
    lru.set(("gs://b/c", "1"), b"xyz")
    assert lru.get(("gs://b/b", "1")) is None
    assert lru.get(("gs://b/a", "1")) == b"12345"
    assert lru.get(("gs://b/c", "1")) == b"xyz"
    assert lru.total_bytes == 8

    # Oversize and empty payloads are ignored without evicting warm entries.
    lru.set(("gs://b/big", "1"), b"0123456")
    lru.set(("gs://b/empty", "1"), b"")
    assert lru.get(("gs://b/big", "1")) is None
    assert lru.get(("gs://b/a", "1")) == b"12345"
    assert lru.total_bytes == 8

    # Overwriting an existing key updates byte accounting without double-counting.
    lru.set(("gs://b/c", "1"), b"xy")
    assert lru.total_bytes == 7
    lru.set(("gs://b/c", "1"), b"too large")
    assert lru.get(("gs://b/c", "1")) == b"xy"
    assert lru.total_bytes == 7


def test_entry_cap_evicts_the_oldest_even_with_payload_space_remaining():
    lru = ByteLRU(
        size_of=lambda body: len(body.encode()),
        max_bytes=20,
        max_entry_bytes=10,
        max_entries=2,
    )
    lru.set("a", "first")
    lru.set("b", "second")
    lru.set("a", "é")
    assert lru.get("b") == "second"
    assert lru.get("a") == "é"
    lru.set("c", "third")
    assert lru.get("b") is None
    assert lru.get("a") == "é"
    assert lru.get("c") == "third"
    assert lru.total_bytes == 7

    lru.clear()
    assert lru.get("a") is None
    assert lru.get("c") is None
    assert lru.total_bytes == 0


def test_total_budget_can_reject_one_value_or_evict_multiple_entries():
    lru = ByteLRU(size_of=len, max_bytes=6, max_entry_bytes=8)
    lru.set("a", b"12")
    lru.set("b", b"34")
    lru.set("c", b"56")
    lru.set("oversized", b"1234567")
    assert lru.get("oversized") is None
    assert lru.total_bytes == 6

    lru.set("d", b"7890")
    assert lru.get("a") is None
    assert lru.get("b") is None
    assert lru.get("c") == b"56"
    assert lru.get("d") == b"7890"
    assert lru.total_bytes == 6
