"""Concurrent requests sharing one Datastore client keep their own transactions."""

from concurrent.futures import ThreadPoolExecutor
from itertools import count
from threading import Barrier
from types import SimpleNamespace

from google.auth.credentials import AnonymousCredentials
from google.cloud import datastore
from google.cloud.datastore_v1.types import CommitResponse
import pytest

from lagniappe.core.tools.database import migrations


@pytest.mark.unit
def test_overlapping_commit_and_rollback_keep_separate_mutations(monkeypatch):
    client = datastore.Client(project="offline", credentials=AnonymousCredentials())
    ids = count(1)
    committed = {}
    rolled_back = []

    def commit(request):
        committed[request["transaction"]] = [
            mutation.upsert.key.path[-1].name for mutation in request["mutations"]
        ]
        return CommitResponse()

    transport = SimpleNamespace(
        begin_transaction=lambda request: SimpleNamespace(transaction=bytes([next(ids)])),
        commit=commit,
        rollback=lambda request: rolled_back.append(request["transaction"]),
    )
    monkeypatch.setattr(client, "_datastore_api_internal", transport)
    overlap = Barrier(2, timeout=5)

    def run(name):
        transaction_id = None

        def operation(transaction):
            nonlocal transaction_id
            transaction_id = transaction.id
            overlap.wait()
            assert client.current_transaction is transaction
            client.put(datastore.Entity(client.key("fixture", name)))
            overlap.wait()
            if name == "discard":
                raise ValueError("discard fixture")

        if name == "discard":
            with pytest.raises(ValueError, match="discard fixture"):
                migrations._run_transaction(client, operation)
        else:
            migrations._run_transaction(client, operation)
        assert client.current_transaction is None
        return transaction_id

    with ThreadPoolExecutor(max_workers=2) as threads:
        keep, discard = threads.map(run, ["keep", "discard"])
    assert keep != discard
    assert committed == {keep: ["keep"]}
    assert rolled_back == [discard]
