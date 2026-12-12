"""Unit coverage for revisioned Redis document state."""

import json
from importlib import import_module
from unittest.mock import Mock

import pytest

documents = import_module("lagniappe.core.tools.cache.documents")


class _DocumentPipeline:
    def __init__(self, redis):
        self.redis = redis
        self.key = None
        self.pending = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def watch(self, key):
        self.key = key
        self.redis.watched.append(key)

    def get(self, key):
        assert key == self.key
        return self.redis.values.get(key)

    def multi(self):
        return None

    def set(self, key, value, *, ex):
        assert key == self.key
        self.pending = (key, value, ex)

    def execute(self):
        if (
            self.redis.conflict_state is not None
            and not self.redis.conflict_injected
        ):
            self.redis.values[self.key] = json.dumps(
                self.redis.conflict_state,
                separators=(",", ":"),
                sort_keys=True,
            )
            self.redis.conflict_injected = True
            raise documents.WatchError()
        key, value, expires = self.pending
        self.redis.values[key] = value
        self.redis.expirations[key] = expires
        self.redis.sets.append(key)
        return [True]


class _DocumentRedis:
    def __init__(self):
        self.after_getex_state = None
        self.conflict_injected = False
        self.conflict_state = None
        self.expirations = {}
        self.getex_calls = []
        self.sets = []
        self.values = {}
        self.watched = []

    def pipeline(self):
        return _DocumentPipeline(self)

    def getex(self, key, *, ex):
        self.getex_calls.append((key, ex))
        value = self.values.get(key)
        if value is not None:
            self.expirations[key] = ex
        if self.after_getex_state is not None:
            self.values[key] = json.dumps(
                self.after_getex_state,
                separators=(",", ":"),
                sort_keys=True,
            )
            self.after_getex_state = None
        return value


@pytest.mark.unit
def test_document_transactions_are_key_isolated_and_expiring(monkeypatch):
    redis = _DocumentRedis()
    monkeypatch.setattr(documents.cache, "_redis", redis)

    first, _ = documents._mutate(
        "page-one:document",
        {"fingerprint": "first"},
        lambda state: state.update(revision=1),
    )
    second, _ = documents._mutate(
        "page-two:document",
        {"fingerprint": "second"},
        lambda state: state.update(revision=2),
    )

    assert first["fingerprint"] == "first"
    assert second["fingerprint"] == "second"
    first_key = documents.Sync.DOCUMENTS.key("page-one:document")
    second_key = documents.Sync.DOCUMENTS.key("page-two:document")
    assert json.loads(redis.values[first_key])["revision"] == 1
    assert json.loads(redis.values[second_key])["revision"] == 2
    assert redis.expirations == {
        first_key: documents.DOCUMENT_TTL_SECONDS,
        second_key: documents.DOCUMENT_TTL_SECONDS,
    }


@pytest.mark.unit
def test_existing_document_poll_refreshes_ttl_without_full_write(monkeypatch):
    redis = _DocumentRedis()
    state = documents._new_state(
        {"ydoc": "snapshot-0", "fingerprint": "fingerprint-0"}
    )
    document_key = documents.Sync.DOCUMENTS.key("page:document")
    redis.values[document_key] = json.dumps(state)
    monkeypatch.setattr(documents.cache, "_redis", redis)
    seed = Mock(side_effect=AssertionError("Warm polls must not load Storage."))
    monkeypatch.setattr(redis, "pipeline", Mock(side_effect=AssertionError("Unexpected pipeline")))

    payload = documents.poll_document(
        "page:document",
        seed=seed,
    )

    assert payload["generation"] == state["generation"]
    assert payload["ydoc"] == "snapshot-0"
    assert redis.getex_calls == [(document_key, documents.DOCUMENT_TTL_SECONDS)]
    assert redis.expirations[document_key] == documents.DOCUMENT_TTL_SECONDS
    assert redis.watched == []
    assert redis.sets == []
    seed.assert_not_called()


@pytest.mark.unit
def test_document_poll_does_not_overwrite_a_concurrent_update(monkeypatch):
    redis = _DocumentRedis()
    initial_state = documents._new_state(
        {"ydoc": "snapshot-0", "fingerprint": "fingerprint-0"}
    )
    updated_state = {
        **initial_state,
        "revision": 1,
        "updates": [
            {"revision": 1, "update": "concurrent-delta", "user_hash": None}
        ],
    }
    document_key = documents.Sync.DOCUMENTS.key("page:document")
    redis.values[document_key] = json.dumps(initial_state)
    redis.after_getex_state = updated_state
    monkeypatch.setattr(documents.cache, "_redis", redis)

    first_payload = documents.poll_document(
        "page:document",
        seed={"ydoc": "stale-seed"},
    )
    next_state = documents._read_document_state(
        "page:document",
        {"ydoc": "stale-seed"},
    )

    assert first_payload["revision"] == 0
    assert next_state["revision"] == 1
    assert next_state["updates"] == updated_state["updates"]
    assert documents._decode(redis.values[document_key])["revision"] == 1
    assert redis.watched == []
    assert redis.sets == []


@pytest.mark.unit
def test_missing_document_poll_initializes_from_durable_seed(monkeypatch):
    redis = _DocumentRedis()
    document_key = documents.Sync.DOCUMENTS.key("page:document")
    monkeypatch.setattr(documents.cache, "_redis", redis)

    payload = documents.poll_document(
        "page:document",
        seed={"ydoc": "durable-snapshot", "fingerprint": "durable-fingerprint"},
    )

    stored = documents._decode(redis.values[document_key])
    assert payload["generation"] == stored["generation"]
    assert payload["ydoc"] == "durable-snapshot"
    assert payload["fingerprint"] == "durable-fingerprint"
    assert redis.getex_calls == [(document_key, documents.DOCUMENT_TTL_SECONDS)]
    assert redis.watched == [document_key]
    assert redis.sets == [document_key]
    assert redis.expirations[document_key] == documents.DOCUMENT_TTL_SECONDS


@pytest.mark.unit
def test_document_poll_initialization_conflict_keeps_winning_generation(monkeypatch):
    redis = _DocumentRedis()
    winning_state = documents._new_state(
        {"ydoc": "winning-snapshot", "fingerprint": "winning-fingerprint"}
    )
    winning_state.update(
        revision=1,
        updates=[{"revision": 1, "update": "concurrent-delta", "user_hash": None}],
    )
    redis.conflict_state = winning_state
    document_key = documents.Sync.DOCUMENTS.key("page:document")
    monkeypatch.setattr(documents.cache, "_redis", redis)
    seed = Mock(return_value={"ydoc": "losing-snapshot"})

    payload = documents.poll_document(
        "page:document",
        seed=seed,
    )

    stored = documents._decode(redis.values[document_key])
    assert payload["generation"] == winning_state["generation"]
    assert payload["ydoc"] == "winning-snapshot"
    assert payload["fingerprint"] == "winning-fingerprint"
    assert payload["revision"] == 1
    assert payload["updates"] == winning_state["updates"]
    assert stored["generation"] == winning_state["generation"]
    assert stored["updates"] == winning_state["updates"]
    assert redis.conflict_injected is True
    assert redis.watched == [document_key, document_key]
    assert redis.sets == [document_key]
    seed.assert_called_once_with()


@pytest.mark.unit
@pytest.mark.parametrize(
    "durable_seed",
    [
        {"ydoc": "durable-snapshot", "fingerprint": "durable-fingerprint"},
        {"markup": "<p>Legacy document</p>", "fingerprint": "legacy-fingerprint"},
        {},
    ],
    ids=["ydoc", "legacy-html", "empty"],
)
def test_document_poll_lazy_seed_recovers_after_eviction(monkeypatch, durable_seed):
    redis = _DocumentRedis()
    document_key = documents.Sync.DOCUMENTS.key("page:document")
    monkeypatch.setattr(documents.cache, "_redis", redis)
    seed = Mock(return_value=durable_seed)

    initial = documents.poll_document("page:document", seed=seed)
    assert initial["mode"] == "snapshot"
    assert initial["ydoc"] == durable_seed.get("ydoc")
    assert initial["markup"] == durable_seed.get("markup")
    seed.assert_called_once_with()

    warm = documents.poll_document(
        "page:document", seed=seed,
        generation=initial["generation"], revision=initial["revision"],
    )
    assert warm["mode"] == "delta"
    assert warm["updates"] == []
    assert "ydoc" not in warm and "users" not in warm
    seed.assert_called_once_with()

    del redis.values[document_key]
    recovered = documents.poll_document(
        "page:document", seed=seed, generation=initial["generation"], revision=99,
    )
    assert seed.call_count == 2
    assert recovered["generation"] != initial["generation"]
    assert recovered["revision"] == 0
    assert recovered["mode"] == "snapshot"
    assert recovered["ydoc"] == durable_seed.get("ydoc")
    assert recovered["markup"] == durable_seed.get("markup")
    assert recovered["fingerprint"] == durable_seed.get("fingerprint")


@pytest.mark.unit
def test_document_poll_preserves_generation_created_while_loading_seed(monkeypatch):
    redis = _DocumentRedis()
    document_key = documents.Sync.DOCUMENTS.key("page:document")
    winning_state = documents._new_state({"ydoc": "winning-snapshot"})
    winning_state.update(
        revision=1,
        updates=[{"revision": 1, "update": "concurrent-delta", "user_hash": None}],
    )
    monkeypatch.setattr(documents.cache, "_redis", redis)

    def load_seed():
        assert redis.watched == []
        redis.values[document_key] = json.dumps(winning_state)
        return {"ydoc": "stale-snapshot"}

    payload = documents.poll_document(
        "page:document", seed=load_seed,
    )

    assert payload["generation"] == winning_state["generation"]
    assert payload["ydoc"] == "winning-snapshot"
    assert payload["revision"] == 1
    assert payload["updates"] == winning_state["updates"]
    assert documents._decode(redis.values[document_key]) == winning_state


@pytest.mark.unit
def test_document_poll_seed_failure_leaves_cache_uninitialized(monkeypatch):
    redis = _DocumentRedis()
    monkeypatch.setattr(documents.cache, "_redis", redis)
    seed = Mock(side_effect=[RuntimeError("Storage unavailable"), {"ydoc": "saved"}])

    with pytest.raises(RuntimeError, match="Storage unavailable"):
        documents.poll_document("page:document", seed=seed)
    assert redis.values == {}
    assert redis.watched == []

    recovered = documents.poll_document("page:document", seed=seed)
    assert recovered["ydoc"] == "saved"
    assert recovered["mode"] == "snapshot"


@pytest.fixture
def document_state(monkeypatch):
    state = documents._new_state(
        {"ydoc": "snapshot-0", "fingerprint": "fingerprint-0"}
    )

    def mutate(_sync_id, _seed, transform):
        result = transform(state)
        return state, result

    monkeypatch.setattr(documents, "_mutate", mutate)
    monkeypatch.setattr(
        documents,
        "_read_document_state",
        lambda _sync_id, _seed: state,
    )
    return state


@pytest.mark.unit
def test_checkpoint_only_retry_reaches_current_peer_once(document_state):
    cursor = {"generation": document_state["generation"], "revision": 0}
    author = {"hash": "author", "name": "Writer"}
    ack = documents.apply_document_update(
        "page:document", seed={}, **cursor, ydoc="retry", author=author
    )
    assert ack["checkpoint_accepted"] and ack["revision"] == 1
    peer = documents.poll_document(
        "page:document", seed={}, **cursor
    )
    assert peer["mode"] == "snapshot"
    assert peer["ydoc"] == "retry"
    assert peer["user_hash"] == "author"
    assert peer["authors"] == {"author": author}
    repeated = documents.apply_document_update(
        "page:document", seed={}, generation=ack["generation"], revision=1, ydoc="retry"
    )
    assert repeated["checkpoint_accepted"] and repeated["revision"] == 1


@pytest.mark.unit
def test_revisioned_document_poll_returns_snapshot_then_deltas(document_state):
    initial = documents.poll_document(
        "page:document",
        seed={},
    )
    assert initial["mode"] == "snapshot"
    assert initial["ydoc"] == "snapshot-0"
    assert "user_hash" not in initial
    assert {"users", "user", "presence_digest"}.isdisjoint(initial)

    acknowledgement = documents.apply_document_update(
        "page:document",
        seed={},
        generation=document_state["generation"],
        revision=0,
        update="delta-1",
        author={"hash": "user-1", "name": "First User"},
    )
    assert acknowledgement["revision"] == 1

    changed = documents.poll_document(
        "page:document",
        seed={},
        generation=document_state["generation"],
        revision=0,
    )
    assert changed["mode"] == "delta"
    assert changed["updates"] == [
        {"revision": 1, "update": "delta-1", "user_hash": "user-1"}
    ]
    assert changed["authors"] == {
        "user-1": {"hash": "user-1", "name": "First User"}
    }
    assert "users" not in changed

    checkpoint = documents.apply_document_update(
        "page:document",
        seed={},
        generation=document_state["generation"],
        revision=1,
        update="delta-2",
        ydoc="snapshot-2",
        author={"hash": "user-1", "name": "First User"},
    )
    assert checkpoint["checkpoint_accepted"] is True

    compacted = documents.poll_document(
        "page:document",
        seed={},
        generation=document_state["generation"],
        revision=1,
    )
    assert compacted["mode"] == "snapshot"
    assert compacted["ydoc"] == "snapshot-2"
    assert compacted["user_hash"] == "user-1"
    assert compacted["authors"] == {
        "user-1": {"hash": "user-1", "name": "First User"}
    }
    assert compacted["updates"] == []

    documents.apply_document_update(
        "page:document",
        seed={},
        generation=document_state["generation"],
        revision=2,
        update="delta-3",
        author={"hash": "user-1", "name": "First User"},
    )
    documents.apply_document_update(
        "page:document",
        seed={},
        generation=document_state["generation"],
        revision=3,
        update="delta-4",
        ydoc="snapshot-4",
        author={"hash": "user-2", "name": "Second User"},
    )
    mixed_authors = documents.poll_document(
        "page:document",
        seed={},
        generation=document_state["generation"],
        revision=2,
    )
    assert mixed_authors["mode"] == "snapshot"
    assert "user_hash" not in mixed_authors
    assert "authors" not in mixed_authors


@pytest.mark.unit
@pytest.mark.parametrize("old_revision", [1, 99])
def test_document_generation_change_returns_all_retained_deltas(document_state, old_revision):
    old_generation = document_state["generation"]
    document_state.clear()
    document_state.update(documents._new_state({"ydoc": "new-base"}))
    for revision in (0, 1):
        documents.apply_document_update(
            "page:document", seed={}, generation=document_state["generation"],
            revision=revision, update=f"delta-{revision + 1}",
            author={"hash": "author", "name": "Author"},
        )

    recovered = documents.poll_document(
        "page:document", seed={},
        generation=old_generation, revision=old_revision,
    )

    assert recovered["generation"] != old_generation
    assert recovered["mode"] == "snapshot"
    assert recovered["ydoc"] == "new-base"
    assert recovered["revision"] == 2
    assert recovered["updates"] == [
        {"revision": 1, "update": "delta-1", "user_hash": "author"},
        {"revision": 2, "update": "delta-2", "user_hash": "author"},
    ]
    assert recovered["authors"] == {"author": {"hash": "author", "name": "Author"}}
    current = documents.poll_document(
        "page:document", seed={},
        generation=recovered["generation"], revision=recovered["revision"],
    )
    assert current["mode"] == "delta"
    assert current["updates"] == []


@pytest.mark.unit
def test_revisioned_document_update_preserves_stale_branch_delta(document_state):
    current = documents.apply_document_update(
        "page:document",
        seed={},
        generation=document_state["generation"],
        revision=0,
        update="delta-current",
    )
    stale = documents.apply_document_update(
        "page:document",
        seed={},
        generation=document_state["generation"],
        revision=0,
        update="delta-stale",
        ydoc="stale-checkpoint",
    )

    assert current["revision"] == 1
    assert stale["revision"] == 2
    assert stale["checkpoint_accepted"] is False
    assert document_state["ydoc"] == "snapshot-0"
    assert [item["update"] for item in document_state["updates"]] == [
        "delta-current",
        "delta-stale",
    ]


@pytest.mark.unit
def test_revisioned_document_asset_refresh_keeps_live_generation(document_state):
    generation = document_state["generation"]
    document_state["updates"].append({"revision": 1, "update": "delta"})
    documents.update_document_asset(
        "page:document",
        seed={"fingerprint": "fingerprint-1", "markup": "<p>Saved</p>"},
    )

    assert document_state["generation"] == generation
    assert document_state["fingerprint"] == "fingerprint-1"
    assert document_state["updates"] == [{"revision": 1, "update": "delta"}]


@pytest.mark.unit
def test_apply_document_update_lazy_seed_and_reconciliation(monkeypatch):
    from lagniappe.core.tools import document_crdt as crdt

    redis = _DocumentRedis()
    monkeypatch.setattr(documents.cache, "_redis", redis)
    baseline, _ = crdt.append_fragment(None, "<p>Base</p>", "initial")
    document_key = documents.Sync.DOCUMENTS.key("page:document")
    initial = documents._new_state({"ydoc": baseline, "fingerprint": "fp-1"})
    redis.values[document_key] = json.dumps(initial)

    live = crdt.load_document(baseline)
    live["default"].children[0].children[0].insert(4, " draft")
    delta_update = crdt.encode_document(live)

    seed = Mock(side_effect=AssertionError("Matching fingerprint must not load Storage."))
    ack = documents.apply_document_update(
        "page:document",
        seed=seed,
        generation=initial["generation"],
        revision=0,
        update=delta_update,
        reconcile=True,
        durable_fingerprint="fp-1",
    )

    assert ack["generation"] == initial["generation"]
    assert ack["revision"] == 1
    assert ack["fingerprint"] == "fp-1"
    assert redis.getex_calls == []
    seed.assert_not_called()

    # Durable fingerprint changed out-of-band: reconcile once even across WatchError retry.
    appended, _ = crdt.append_fragment(baseline, "<p>Appended</p>", "append")
    redis.conflict_state = documents._decode(redis.values[document_key])
    reconcile_seed = Mock(return_value={"ydoc": appended, "fingerprint": "fp-2"})
    reconciled_ack = documents.apply_document_update(
        "page:document",
        seed=reconcile_seed,
        generation=initial["generation"],
        revision=1,
        update=delta_update,
        ydoc=baseline,
        reconcile=True,
        durable_fingerprint="fp-2",
    )

    reconcile_seed.assert_called_once_with()
    assert reconciled_ack["generation"] != initial["generation"]
    assert reconciled_ack["fingerprint"] == "fp-2"
    assert reconciled_ack["checkpoint_accepted"] is False
    stored = documents._decode(redis.values[document_key])
    assert (
        str(crdt.load_document(stored["ydoc"])["default"])
        == "<paragraph>Base draft</paragraph><paragraph>Appended</paragraph>"
    )
    assert len(stored["updates"]) == 1
