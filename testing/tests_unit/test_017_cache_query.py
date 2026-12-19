import json
from types import SimpleNamespace

import pytest
from redis import ResponseError
from redis.exceptions import WatchError

from lagniappe.core.definitions import Restriction
from lagniappe.core.tools.cache import add as cache_add
from lagniappe.core.tools.cache import core as cache_core
from lagniappe.core.tools.cache import details as cache_details
from lagniappe.core.tools.cache import query, utility
from lagniappe.core.tools.cache import public_discovery as discovery_cache
from lagniappe.core.tools.cache.core import Cache, CacheJSON
from lagniappe.core.tools.cache.keys import SEARCH_SCORE_FIELD, Keys, Search
from lagniappe.core.tools.hosted_e2e import lease as e2e_lease


def test_runtime_redis_client_uses_shared_tls_options(monkeypatch):
    settings = SimpleNamespace(REDIS_TLS=True)
    calls = []
    expected = object()

    def fake_options(received_settings, **kwargs):
        calls.append((received_settings, kwargs))
        return {"ssl": True, "ssl_cert_reqs": "required"}

    monkeypatch.setattr(cache_core, "redis_connection_kwargs", fake_options)
    monkeypatch.setattr(
        cache_core.redis,
        "Redis",
        lambda **kwargs: calls.append(kwargs) or expected,
    )

    assert cache_core._create_redis_client(settings) is expected
    assert calls == [
        (
            settings,
            {
                "decode_responses": False,
                "max_connections": 8,
                "socket_connect_timeout": 5,
                "socket_timeout": 10,
                "socket_keepalive": True,
                "health_check_interval": 30,
            },
        ),
        {"ssl": True, "ssl_cert_reqs": "required"},
    ]


def _highlight(text):
    return f"{query.HIGHLIGHT_OPEN}{text}{query.HIGHLIGHT_CLOSE}"


def _cached_json(value):
    return json.dumps(value).encode("utf-8")


def test_sitemap_cache_only_publishes_for_unchanged_epoch(monkeypatch):
    built = []
    published = []

    class Pipe:
        attempts = 0

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def watch(self, key):
            assert key == Keys.PUBLIC_DISCOVERY_EPOCH.value

        def get(self, key):
            return b"3"

        def multi(self):
            return None

        def setex(self, key, ttl, value):
            published.append((key, ttl, value))

        def execute(self):
            Pipe.attempts += 1
            if Pipe.attempts == 1:
                published.clear()
                raise WatchError()

    redis = SimpleNamespace(
        get=lambda key: None,
        pipeline=lambda: Pipe(),
    )
    monkeypatch.setattr(discovery_cache.cache, "_redis", redis)

    result = discovery_cache.cached_sitemap(
        lambda: built.append(True) or "<urlset />",
        public_manual=True,
    )

    assert result == "<urlset />"
    assert len(built) == 2
    assert published == [
        (
            discovery_cache._sitemap_cache_key(True),
            discovery_cache.SITEMAP_TTL_SECONDS,
            "<urlset />",
        )
    ]


def test_public_discovery_invalidation_advances_epoch_and_deletes_outputs(monkeypatch):
    commands = []

    class Pipe:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def incr(self, key):
            commands.append(("incr", key))

        def expire(self, key, ttl):
            commands.append(("expire", key, ttl))

        def delete(self, *keys):
            commands.append(("delete", *keys))

        def execute(self):
            commands.append(("execute",))

    monkeypatch.setattr(
        discovery_cache.cache,
        "_redis",
        SimpleNamespace(pipeline=lambda: Pipe()),
    )

    assert discovery_cache.invalidate_public_discovery() is True
    assert commands == [
        ("incr", Keys.PUBLIC_DISCOVERY_EPOCH.value),
        (
            "expire",
            Keys.PUBLIC_DISCOVERY_EPOCH.value,
            discovery_cache.PUBLIC_DISCOVERY_EPOCH_TTL_SECONDS,
        ),
        (
            "delete",
            Keys.PUBLIC_DIRECTORY.value,
            Keys.PUBLIC_FEED.value,
            discovery_cache._sitemap_cache_key(False),
            discovery_cache._sitemap_cache_key(True),
        ),
        ("execute",),
    ]


def test_public_directory_cache_only_publishes_for_unchanged_epoch(monkeypatch):
    snapshot = {
        "schema": 3,
        "site_directory": True,
        "site_indexing": True,
        "feed_enabled": False,
        "home_intro": "",
        "home_links": [],
        "groups": [],
        "sitemap_paths": [],
        "feed_items": [],
    }
    published = []

    class Pipe:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def watch(self, key):
            assert key == Keys.PUBLIC_DISCOVERY_EPOCH.value

        def multi(self):
            return None

        def setex(self, key, ttl, value):
            published.append((key, ttl, json.loads(value)))

        def execute(self):
            return None

    redis = SimpleNamespace(get=lambda _key: None, pipeline=lambda: Pipe())
    monkeypatch.setattr(discovery_cache.cache, "_redis", redis)

    assert discovery_cache.cached_public_directory(lambda: snapshot) is snapshot
    assert published == [
        (
            Keys.PUBLIC_DIRECTORY.value,
            discovery_cache.PUBLIC_DIRECTORY_TTL_SECONDS,
            snapshot,
        )
    ]

    warm = SimpleNamespace(
        get=lambda _key: json.dumps(snapshot).encode(),
        pipeline=lambda: (_ for _ in ()).throw(AssertionError("unexpected rebuild")),
    )
    monkeypatch.setattr(discovery_cache.cache, "_redis", warm)
    assert discovery_cache.cached_public_directory(
        lambda: (_ for _ in ()).throw(AssertionError("unexpected builder"))
    ) == snapshot


def test_public_directory_publish_failure_does_not_repeat_durable_build(monkeypatch):
    snapshot = {
        "schema": 3,
        "site_directory": True,
        "site_indexing": True,
        "feed_enabled": False,
        "home_intro": "",
        "home_links": [],
        "groups": [],
        "sitemap_paths": [],
        "feed_items": [],
    }
    builds = []

    class Pipe:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def watch(self, _key):
            return None

        def multi(self):
            return None

        def setex(self, *_args):
            return None

        def execute(self):
            raise RuntimeError("Redis unavailable")

    monkeypatch.setattr(
        discovery_cache.cache,
        "_redis",
        SimpleNamespace(get=lambda _key: None, pipeline=lambda: Pipe()),
    )
    monkeypatch.setattr(discovery_cache, "capture", lambda *_args, **_kwargs: None)

    result = discovery_cache.cached_public_directory(
        lambda: builds.append(True) or snapshot
    )

    assert result == snapshot
    assert builds == [True]


class _FakeDetailsCache:
    def __init__(self, details):
        self.details = details
        self.hmget_calls = []

    def hmget(self, key, fields):
        self.hmget_calls.append(list(fields))
        return [
            _cached_json(self.details[field]) if field in self.details else None
            for field in fields
        ]


@pytest.mark.unit
def test_search_term_list_normalizes_stopwords_and_special_characters():
    assert query._build_term_list("The A+ R&D plan, in 2024!") == [
        "(@name:plan*)",
        "(@name:2024*)",
    ]
    assert query._build_term_list("alpha/beta and this gamma", expanded=True) == [
        "((@name:alpha*) | (@keywords:alpha*) | (@desc:alpha*) | (@doc:alpha*) | (@values:alpha*))",
        "((@name:beta*) | (@keywords:beta*) | (@desc:beta*) | (@doc:beta*) | (@values:beta*))",
        "((@name:gamma*) | (@keywords:gamma*) | (@desc:gamma*) | (@doc:gamma*) | (@values:gamma*))",
        "~((@kind:{ category | project | page }) "
        "(@name:alpha*) (@name:beta*) (@name:gamma*)) "
        "=> { $weight: 4.0; }",
    ]
    assert query._build_term_list("a an the x y") == []


@pytest.mark.unit
def test_search_snippet_extracts_highlighted_text_and_form_values():
    result = {}
    query._add_snippet(
        result,
        SimpleNamespace(
            desc=f"Description with {_highlight('hit')} and <b>raw</b>",
            doc=f"Document with {_highlight('other')}",
            keys="Ignored",
            values=f"Ignored {_highlight('value')}",
        ),
    )
    assert str(result["text"]) == (
        "Description with <b>hit</b> and &lt;b&gt;raw&lt;/b&gt;"
    )

    result = {}
    query._add_snippet(
        result,
        SimpleNamespace(
            desc="Description without highlight",
            doc=f"Document with {_highlight('<hit>')} and <script>raw</script>",
            values=f"Ignored {_highlight('value')}",
        ),
    )
    assert str(result["text"]) == (
        "Document with <b>&lt;hit&gt;</b> and &lt;script&gt;raw&lt;/script&gt;"
    )

    before = "zero one two three four five six seven eight nine ten eleven"
    after = (
        r"after0 <tail> escaped\|pipe slash\\mark after4 after5 "
        "after6 after7 after8 after9 after10"
    )
    result = {}
    query._add_snippet(
        result,
        SimpleNamespace(
            keys=r"Plain|Escaped\|<Field>",
            values=rf"not this|{before} {_highlight('needle <tag>')} {after}",
        ),
    )

    assert result["form_field"] == "Escaped|<Field>"
    assert str(result["form_value"]) == (
        "... two three four five six seven eight nine ten eleven "
        r"<b>needle &lt;tag&gt;</b> after0 &lt;tail&gt; escaped|pipe "
        r"slash\mark after4 after5 after6 after7 after8 after9 ..."
    )


@pytest.mark.unit
def test_search_snippet_skips_highlighted_value_without_matching_key():
    result = {}
    query._add_snippet(
        result,
        SimpleNamespace(
            keys="Only Field",
            values=f"unmatched first|unmatched {_highlight('second')}",
        ),
    )

    assert "form_field" not in result
    assert "form_value" not in result


@pytest.mark.unit
def test_redis_details_store_parent_key_not_parent_blob():
    entity = SimpleNamespace(entity_kind="page", restricted_to={},
        urlsafe_key="page-id", fingerprint="page-fingerprint", form=None,
        details={
            "id": "page-id",
            "kind": "page",
            "hash": "page-hash",
            "name": "Page",
            "parent": {
                "id": "category-id",
                "kind": "category",
                "hash": "category-hash",
                "name": "Category",
            },
        }
    )

    details = cache_add._redis_details(entity)

    assert details == {
        "id": "page-id",
        "kind": "page",
        "hash": "page-hash",
        "name": "Page",
        "parent_key": "category-hash",
        "fingerprint": "page-fingerprint",
        "form_version": "",
        "form_hash": None,
    }


@pytest.mark.unit
@pytest.mark.parametrize("state", ["attached", "reserved", "none", "missing"])
def test_redis_details_store_own_form_pointer_without_resolving_relations(state):
    form = SimpleNamespace(hash="own-form", version="version-1", reserved=state == "reserved")
    entity = SimpleNamespace(
        entity_kind="task", fingerprint="task-fingerprint", restricted_to={},
        details={"id": "task", "kind": "task"},
        form=form if state in {"attached", "reserved"} else None,
        db={"form": "form-key"} if state != "none" else {},
    )
    details = cache_add._redis_details(entity)
    if state == "missing":
        assert "form_hash" not in details
    else:
        assert details["form_hash"] == ("own-form" if state == "attached" else None)
    assert details["form_version"] == ("version-1" if state in {"attached", "reserved"} else "")


@pytest.mark.unit
def test_redis_details_preserve_restriction_sources():
    entity = SimpleNamespace(
        entity_kind="file", fingerprint="file-fingerprint", owner=None,
        restricted_to={"page": ["b", "a", "b"], "page_form": [], "task_form": ["c"]},
        details={"id": "file-id", "kind": "file", "restricted_to": {"page_form": ["old"]}},
    )

    details = cache_add._redis_details(entity)

    assert details["restricted_to"] == {"page": ["a", "b"], "task_form": ["c"]}
    assert entity.restricted_to["page"] == ["b", "a", "b"]
    entity.restricted_to = {}
    assert "restricted_to" not in cache_add._redis_details(entity)


@pytest.mark.unit
def test_kind_search_score_prioritizes_high_level_entities():
    assert cache_add._kind_search_score("category") == "1.0"
    assert cache_add._kind_search_score("page") == "1.0"
    assert cache_add._kind_search_score("project") == "0.95"
    assert cache_add._kind_search_score("task") == "0.65"
    assert cache_add._kind_search_score("model") == "0.65"
    assert cache_add._kind_search_score("file") == "0.55"
    assert cache_add._kind_search_score("form") == "0.75"


@pytest.mark.unit
def test_cache_update_writes_pointer_search_rows_and_parent_free_details(monkeypatch):
    hset_calls = []

    class FakePipe:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def delete(self, key):
            return None

        def hset(self, key, *args, mapping=None):
            hset_calls.append((key, mapping, args))

        def execute(self):
            return None

    class FakeCache:
        def pipeline(self):
            return FakePipe()

    entity = SimpleNamespace(entity_kind="page", key="page-id", properties={}, db={}, restricted_to={},
        fingerprint="page-fingerprint", form=None,
        hash="page-hash",
        kind="page",
        urlsafe_key="page-id",
        to_cache={
            "id": "page-id",
            "kind": "page",
            "name": "Page",
            "hash": "page-hash",
            "details_key": "page-hash",
            "parent_key": "category-hash",
            "details": '{"legacy": true}',
        },
        details={
            "id": "page-id",
            "kind": "page",
            "hash": "page-hash",
            "name": "Page",
            "parent": {
                "id": "category-id",
                "kind": "category",
                "hash": "category-hash",
                "name": "Category",
            },
        },
    )

    monkeypatch.setattr(cache_add, "cache", FakeCache())

    cache_add.update(entity, update=False)

    search_key = Search.page.key(entity)
    search_mapping = next(
        mapping for key, mapping, args in hset_calls if key == search_key
    )
    assert search_mapping["details_key"] == "page-hash"
    assert search_mapping["parent_key"] == "category-hash"
    assert search_mapping[SEARCH_SCORE_FIELD] == "1.0"
    assert "details" not in search_mapping

    details_call = next(
        (key, args)
        for key, mapping, args in hset_calls
        if key == Keys.ENTITY_HASHES.value
    )
    assert details_call[1][0] == "page-hash"
    details = json.loads(details_call[1][1])
    assert details["parent_key"] == "category-hash"
    assert "parent" not in details


@pytest.mark.unit
def test_cache_update_keeps_non_searchable_entity_hash_addressable(monkeypatch):
    deleted = []
    hset_calls = []

    class FakePipe:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def delete(self, key):
            deleted.append(key)

        def hset(self, key, *args, mapping=None):
            hset_calls.append((key, mapping, args))

        def execute(self):
            return None

    monkeypatch.setattr(
        cache_add,
        "cache",
        SimpleNamespace(pipeline=lambda: FakePipe()),
    )
    entity = SimpleNamespace(entity_kind="file", key="staged-file-id", properties={}, owner=None,
        fingerprint="file-fingerprint",
        hash="staged-file-hash",
        kind="file",
        searchable=False,
        urlsafe_key="staged-file-id",
        to_cache={
            "id": "staged-file-id",
            "kind": "file",
            "name": "Staged evidence",
            "hash": "staged-file-hash",
            "details_key": "staged-file-hash",
        },
        details={
            "id": "staged-file-id",
            "kind": "file",
            "hash": "staged-file-hash",
            "name": "Staged evidence",
        },
    )

    cache_add.update(entity, update=False)

    assert deleted == [Search.file.key(entity)]
    assert not any(
        key == Search.file.key(entity) for key, _mapping, _args in hset_calls
    )
    details_call = next(
        (key, args)
        for key, mapping, args in hset_calls
        if key == Keys.ENTITY_HASHES.value
    )
    assert details_call[1][0] == "staged-file-hash"
    assert json.loads(details_call[1][1])["id"] == "staged-file-id"


def test_cache_delete_removes_page_and_user_search_projections(monkeypatch):
    deleted = []

    class FakePipe:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def delete(self, *keys):
            deleted.extend(keys)

        def hdel(self, *_args):
            return None

        def execute(self):
            return None

    def fake_discover(_hashes, *, before_search=None, **_kwargs):
        if before_search:
            before_search(FakePipe())
        return {}, []

    monkeypatch.setattr(
        utility.filter_cache,
        "discover_parents",
        fake_discover,
    )
    page = SimpleNamespace(
        hash="deleted-user-page-hash",
        kind="page",
        urlsafe_key="deleted-user-page-key",
    )

    signaled = []
    monkeypatch.setattr(
        utility,
        "queue_changes",
        lambda _pipe, members: signaled.extend(members) or 2,
    )
    utility.delete([page])
    assert signaled == [page]

    assert set(deleted) == {
        Search.page.key(page),
        Search.user.key(page),
    }


@pytest.mark.unit
def test_get_details_by_hash_hydrates_parent_and_hides_internal_keys(monkeypatch):
    fake_cache = _FakeDetailsCache(
        {
            "page-hash": {
                "id": "page-id",
                "kind": "page",
                "hash": "page-hash",
                "name": "Page",
                "parent_key": "category-hash",
                "form_hash": "own-form-hash",
                "revision_stale": True,
                "fingerprint": "stale-page",
            },
            "category-hash": {
                "id": "category-id",
                "kind": "category",
                "hash": "category-hash",
                "name": "Fresh Category",
                "form_hash": "internal-pointer",
                "revision_stale": True,
                "fingerprint": "stale-parent",
            },
            "orphan-hash": {
                "id": "orphan-id",
                "kind": "page",
                "hash": "orphan-hash",
                "name": "Orphan",
                "parent_key": "missing-hash",
            },
        }
    )
    monkeypatch.setattr(cache_details, "cache", fake_cache)

    details = cache_details.get_details_by_hash("page-hash")

    assert fake_cache.hmget_calls == [["page-hash"], ["category-hash"]]
    assert list(details) == ["page-hash"]
    assert details["page-hash"]["parent"]["name"] == "Fresh Category"
    assert "parent_key" not in details["page-hash"]
    assert "parent_key" not in details["page-hash"]["parent"]
    assert "form_hash" not in details["page-hash"]
    assert "form_hash" not in details["page-hash"]["parent"]
    for item in (details["page-hash"], details["page-hash"]["parent"]):
        assert "revision_stale" not in item
        assert "fingerprint" not in item

    fake_cache.hmget_calls.clear()
    details = cache_details.get_details_by_hash(["page-hash", "category-hash"])

    assert fake_cache.hmget_calls == [["page-hash", "category-hash"]]
    assert set(details) == {"page-hash", "category-hash"}
    assert details["page-hash"]["parent"]["name"] == "Fresh Category"
    assert "parent" not in details["category-hash"]

    fake_cache.hmget_calls.clear()
    details = cache_details.get_details_by_hash("orphan-hash")

    assert fake_cache.hmget_calls == [["orphan-hash"], ["missing-hash"]]
    assert details["orphan-hash"]["name"] == "Orphan"
    assert "parent" not in details["orphan-hash"]
    assert "parent_key" not in details["orphan-hash"]


@pytest.mark.unit
def test_search_results_are_hydrated_from_details_hashes(monkeypatch):
    doc = SimpleNamespace(
        id=Search.page.value.format("page-id"),
        kind="page",
        name="Page",
        details_key="page-hash",
        parent_key="category-hash",
        desc=f"Page description {_highlight('needle')}",
    )

    class FakeCache(_FakeDetailsCache):
        def search(self, redis_query):
            return SimpleNamespace(docs=[doc], total=1)

    fake_cache = FakeCache(
        {
            "page-hash": {
                "id": "page-id",
                "kind": "page",
                "hash": "page-hash",
                "name": "Page",
                "parent_key": "category-hash",
            },
            "category-hash": {
                "id": "category-id",
                "kind": "category",
                "hash": "category-hash",
                "name": "Category",
            },
        }
    )
    monkeypatch.setattr(query, "cache", fake_cache)
    monkeypatch.setattr(cache_details, "cache", fake_cache)

    entity_results = query.entity_search("Page", Restriction.UNRESTRICTED, Restriction.BELONGS_TO_ALL)
    kind_results = query.kind_search(
        "Page", "page", Restriction.UNRESTRICTED, Restriction.BELONGS_TO_ALL, include_users=False
    )
    full_results, total = query.search("Page", Restriction.UNRESTRICTED, Restriction.BELONGS_TO_ALL)

    for result in [entity_results[0], kind_results[0], full_results[0]]:
        assert result["details"]["parent"]["name"] == "Category"
        assert "details_key" not in result
        assert "parent_key" not in result

    assert total == 1
    assert str(full_results[0]["text"]) == "Page description <b>needle</b>"


def test_search_prunes_stale_rows_without_entity_details(monkeypatch):
    deleted = []
    monkeypatch.setattr(
        query,
        "hydrate_search_results",
        lambda results: results,
    )
    monkeypatch.setattr(
        query.cache,
        "delete",
        lambda *keys: deleted.extend(keys),
    )
    current = {
        "id": "current-page",
        "kind": "page",
        "details": {"hash": "current-hash"},
    }
    stale = {
        "id": "deleted-user-page",
        "kind": "user",
        "details": {},
    }

    results, stale_count = query._current_search_results([current, stale])

    assert results == [current]
    assert stale_count == 1
    assert deleted == [Search.user.value.format("deleted-user-page")]


@pytest.mark.unit
def test_search_queries_use_redis_cloud_compatible_tag_syntax(monkeypatch):
    calls = []

    class FakeCache:
        def search(self, redis_query):
            calls.append(redis_query._query_string)
            return SimpleNamespace(docs=[], total=0)

    monkeypatch.setattr(query, "cache", FakeCache())

    assert (
        query.kind_search("Alpha", "project", ["models", "abc123"], Restriction.BELONGS_TO_NONE, models=True)
        == []
    )

    assert calls[0] == (
        "(@name:Alpha*) (@kind:{ project | model }) "
        "(ismissing(@restricted_to_page)) (ismissing(@restricted_to_page_form)) "
        "(ismissing(@restricted_to_task_form)) (@requires:{ models | abc123 })"
    )

    calls.clear()
    assert (
        query.kind_search(
            "Alpha",
            "project",
            Restriction.UNRESTRICTED,
            Restriction.BELONGS_TO_ALL,
            models=True,
        )
        == []
    )

    assert calls[0] == (
        "(@name:Alpha*) (@kind:{ project | model })"
    )

    calls.clear()
    assert query.kind_search("Alpha", "project", Restriction.UNRESTRICTED, Restriction.BELONGS_TO_NONE) == []
    assert calls[0] == (
        "(@name:Alpha*) (@kind:{ project }) (ismissing(@restricted_to_page)) "
        "(ismissing(@restricted_to_page_form)) (ismissing(@restricted_to_task_form))"
    )


@pytest.mark.unit
@pytest.mark.parametrize(
    "kind,options,clause",
    [
        ("internal", {}, "(-@kind:{ help })"),
        ("page", {"include_users": False}, "(@kind:{ page })"),
        ("project", {"models": True}, "(@kind:{ project | model })"),
        ("form", {"form_type": "task"}, "(@type:{ task })"),
    ],
)
def test_selected_search_uses_fresh_visibility_filters_and_exact_keys(
    monkeypatch, kind, options, clause
):
    entity_kind = "page" if kind == "internal" else kind
    details = {
        key: {"id": f"id-{key}", "hash": key, "kind": entity_kind, "name": key}
        for key in ("current", "hidden", "stale")
    }
    keys = {key: Search[entity_kind].value.format(row["id"]) for key, row in details.items()}
    queries = []

    def search(redis_query):
        queries.append(redis_query)
        if not redis_query._ids:
            return SimpleNamespace(docs=[])
        return cache_core._parse_search_result(
            [
                2,
                keys["current"].encode(), [b"details_key", b"current"],
                keys["stale"].encode(), [b"details_key", b"replacement"],
            ],
            redis_query,
        )

    monkeypatch.setattr(cache_details, "cache", _FakeDetailsCache(details))
    monkeypatch.setattr(query.cache, "search", search)
    args = (["permitted"], ["group1", "group2"])

    def lookup(**kwargs):
        if kind == "internal":
            return query.entity_search("", *args, **kwargs)
        return query.kind_search("", kind, *args, **options, **kwargs)

    assert lookup() == []
    selected = lookup(only_hashes=list(details))
    assert [row["details"]["hash"] for row in selected] == ["current"]
    ordinary, limited = queries
    scope = limited.query_string()
    assert scope == ordinary.query_string()
    assert clause in scope and "@requires:{ permitted }" in scope
    for source in ("page", "page_form", "task_form"):
        assert f"@restricted_to_{source}:{{ group1 | group2 }}" in scope
    command = limited.get_args()
    start = command.index("INKEYS") + 1
    assert command[start] == len(keys)
    assert set(command[start + 1:start + 1 + len(keys)]) == set(keys.values())
    assert command[-3:] == ["LIMIT", 0, len(keys)]


@pytest.mark.unit
def test_selected_search_with_no_access_or_no_keys_never_runs_a_broad_query(monkeypatch):
    fake_cache = _FakeDetailsCache({})
    monkeypatch.setattr(cache_details, "cache", fake_cache)
    monkeypatch.setattr(query.cache, "search", lambda *_: pytest.fail("unbounded search"))
    assert query.entity_search("", [], Restriction.BELONGS_TO_ALL, only_hashes=["known"]) == []
    assert query.kind_search("", "page", [], Restriction.BELONGS_TO_ALL, only_hashes=["known"]) == []
    assert not fake_cache.hmget_calls
    args = (Restriction.UNRESTRICTED, Restriction.BELONGS_TO_ALL)
    assert query.entity_search("", *args, only_hashes=["missing"]) == []
    assert query.kind_search("", "page", *args, only_hashes=[]) == []


@pytest.mark.unit
def test_exact_name_search_is_bounded_permission_and_parent_scoped(monkeypatch):
    captured = {}
    docs = [
        SimpleNamespace(
            id=Search.page.value.format("recovery-key"),
            kind="page",
            name="Recovery",
            details_key="recovery-hash",
        ),
        SimpleNamespace(
            id=Search.page.value.format("recovery-notes-key"),
            kind="page",
            name="Recovery Notes",
            details_key="notes-hash",
        ),
    ]

    class FakeCache:
        def search(self, redis_query):
            captured["query"] = redis_query
            return SimpleNamespace(docs=docs, total=len(docs))

        def delete(self, *_keys):
            return None

    monkeypatch.setattr(query, "cache", FakeCache())
    monkeypatch.setattr(
        query,
        "hydrate_search_results",
        lambda results: [
            {
                **result,
                "details": {
                    "id": result["id"],
                    "hash": result["details_key"],
                    "kind": result["kind"],
                    "name": result["name"],
                },
            }
            for result in results
        ],
    )

    results = query.exact_name_search(
        " recovery ",
        ["models", "actor-hash"],
        ["grouphash"],
        kinds=["page"],
        parent_hash="category-hash",
        limit=3,
    )

    assert [result["name"] for result in results] == ["Recovery"]
    assert captured["query"]._query_string == (
        "(@name:recovery*) (-@kind:{ help }) (@kind:{ page }) (@requires:{ category-hash }) "
        "(@requires:{ models | actor-hash }) "
        "(ismissing(@restricted_to_page) | @restricted_to_page:{ grouphash }) "
        "(ismissing(@restricted_to_page_form) | @restricted_to_page_form:{ grouphash }) "
        "(ismissing(@restricted_to_task_form) | @restricted_to_task_form:{ grouphash })"
    )
    assert captured["query"]._offset == 0
    assert captured["query"]._num == 25


@pytest.mark.unit
def test_search_empty_access_returns_without_querying_redis(monkeypatch):
    class FailingCache:
        def search(self, _redis_query):
            pytest.fail("deny-all search must not query Redis")

    monkeypatch.setattr(query, "cache", FailingCache())

    assert query.entity_search("Alpha", [], []) == []
    assert query.kind_search("Alpha", "project", [], [], models=True) == []
    assert query.search("Alpha", [], [], kinds=["task"]) == ([], 0)


@pytest.mark.unit
def test_search_permission_fragments_validate_scope_and_membership():
    with pytest.raises(TypeError, match="Required must be a list"):
        query._add_required("models")

    with pytest.raises(ValueError, match="at least one hash"):
        query._add_required([])

    with pytest.raises(TypeError, match="Group membership must be hashes"):
        query._add_restricted_to("group")

    with pytest.raises(TypeError, match="Group membership must be hashes"):
        query._add_restricted_to(Restriction.UNRESTRICTED)

    with pytest.raises(TypeError, match="Required must be a list"):
        query.search("Alpha", False, [])


@pytest.mark.parametrize("groups", [["a", "b", "c"], ["c", "a", "b", "a"]])
@pytest.mark.unit
def test_search_restrictions_require_membership_in_each_source(monkeypatch, groups):
    # Constructing the permission clause requires only viewer memberships.
    monkeypatch.setattr(query, "cache", object())
    assert query._add_restricted_to(groups) == (
        "(ismissing(@restricted_to_page) | @restricted_to_page:{ a | b | c }) "
        "(ismissing(@restricted_to_page_form) | @restricted_to_page_form:{ a | b | c }) "
        "(ismissing(@restricted_to_task_form) | @restricted_to_task_form:{ a | b | c })"
    )
    assert query._add_restricted_to(Restriction.BELONGS_TO_ALL) == ""
    for ungrouped in ([], Restriction.BELONGS_TO_NONE):
        assert query._add_restricted_to(ungrouped) == (
            "(ismissing(@restricted_to_page)) (ismissing(@restricted_to_page_form)) "
            "(ismissing(@restricted_to_task_form))"
        )


@pytest.mark.unit
def test_model_expansion_keeps_viewer_restrictions(monkeypatch):
    calls = []
    project = SimpleNamespace(id="project", hash="projecthash")
    monkeypatch.setattr(query, "cache", SimpleNamespace(
        search=lambda request: calls.append(request._query_string) or SimpleNamespace(docs=[]),
    ))
    clause = query._add_restricted_to(["a", "b"])
    assert query._add_models(SimpleNamespace(docs=[project]), [project.hash], clause) == [project]
    assert calls == [f"@kind:{{ model }} @requires:{{ projecthash }} {clause}"]


@pytest.mark.unit
def test_search_index_indexes_empty_requires_tags():
    captured = {}

    class FakeSearch:
        def info(self):
            raise ResponseError("unknown index name")

        def create_index(self, schema, definition=None):
            captured["schema"] = schema
            captured["definition"] = definition

    class FakeRedis:
        def ft(self, index):
            return FakeSearch()

    cache = Cache()
    cache._redis = FakeRedis()

    cache.create_index()

    requires = next(field for field in captured["schema"] if field.name == "requires")
    text_weights = {
        field.name: field.redis_args()[field.redis_args().index("WEIGHT") + 1]
        for field in captured["schema"]
        if "WEIGHT" in field.redis_args()
    }
    assert text_weights == {
        "name": 4,
        "keywords": 2,
        "desc": 1,
        "doc": 0.5,
        "values": 0.25,
    }
    assert "INDEXEMPTY" in requires.redis_args()
    restriction_fields = {
        field.name: field for field in captured["schema"]
        if field.name.startswith("restricted_to")
    }
    assert set(restriction_fields) == {
        "restricted_to_page", "restricted_to_page_form", "restricted_to_task_form",
    }
    assert all("INDEXMISSING" in field.redis_args() for field in restriction_fields.values())
    pointer = next(field for field in captured["schema"] if field.name == "details_key")
    assert "SORTABLE" in pointer.redis_args() and "NOINDEX" in pointer.redis_args()
    assert "SCORE_FIELD" in captured["definition"].args
    assert SEARCH_SCORE_FIELD in captured["definition"].args


@pytest.mark.unit
def test_cache_search_delegates_to_redisearch_client():
    captured = {}
    expected = SimpleNamespace(total=1, docs=[])

    class FakeSearch:
        def search(self, redis_query):
            captured["query"] = redis_query
            return expected

    class FakeRedis:
        def ft(self, index):
            captured["index"] = index
            return FakeSearch()

    cache = Cache()
    cache._redis = FakeRedis()
    redis_query = query.Query("(@name:Marc*)").paging(0, 10)

    results = cache.search(redis_query)

    assert results is expected
    assert captured == {"index": cache.INDEX, "query": redis_query}


@pytest.mark.unit
def test_json_parent_lookup_skips_empty_parent_query():
    assert CacheJSON().discover_parents([], new_parent_hashes=[]) == ({}, [])


@pytest.mark.unit
def test_json_parent_lookup_includes_matches_beyond_default_search_page(monkeypatch):
    from redis.commands.search.query import Query

    client = CacheJSON()
    parents = [f"JSON:project{index}:all-v3" for index in range(14)]
    first_page = SimpleNamespace(total=len(parents), docs=[SimpleNamespace(id=p) for p in parents[:10]])
    all_results = SimpleNamespace(total=len(parents), docs=[SimpleNamespace(id=p) for p in parents])
    pages = []

    def search(query):
        arguments = list(query.get_args())
        limit = arguments[arguments.index("LIMIT") + 2]
        pages.append(limit)
        return all_results

    monkeypatch.setattr(client, "search", search)
    query_obj = Query("@hash:{ project0 }").no_content()
    assert client._parent_ids(query_obj, first_page) == parents
    assert pages == [14]


@pytest.mark.unit
def test_delete_cache_flushes_db_and_recreates_indexes(monkeypatch):
    from lagniappe.core.tools.cache import help as help_cache
    calls = []
    monkeypatch.setattr(help_cache, "ensure_help", lambda: calls.append(("help",)))

    class FakeCache:
        INDEX = "search-idx"

        def create_index(self):
            calls.append(("create", self.INDEX))

        def flush(self):
            calls.append(("flush", self.INDEX))

    class FakeFilterCache:
        INDEX = "filter-idx"

        def create_index(self):
            calls.append(("create", self.INDEX))

    monkeypatch.setattr(utility, "cache", FakeCache())
    monkeypatch.setattr(utility, "filter_cache", FakeFilterCache())
    monkeypatch.setattr(utility, "CONFIG", SimpleNamespace(PREFIX=""))

    utility.delete_cache()

    assert calls == [
        ("flush", "search-idx"),
        ("create", "search-idx"),
        ("create", "filter-idx"),
        ("help",),
    ]


@pytest.mark.unit
def test_delete_cache_clears_only_prefixed_keys_and_recreates_indexes(monkeypatch):
    from lagniappe.core.tools.cache import help as help_cache
    calls = []
    monkeypatch.setattr(help_cache, "ensure_help", lambda: calls.append(("help",)))

    class FakeCache:
        INDEX = "test-search-idx"

        def create_index(self):
            calls.append(("create", self.INDEX))

        def flush(self):
            pytest.fail("a prefixed cache rebuild must not flush the Redis database")

        def keys(self, pattern):
            calls.append(("keys", pattern))
            return ["test-one", "test-two"]

        def delete(self, *keys):
            calls.append(("delete", keys))

        def drop_index(self, index):
            calls.append(("drop", index))

    class FakeFilterCache:
        INDEX = "test-filter-idx"

        def create_index(self):
            calls.append(("create", self.INDEX))

    monkeypatch.setattr(utility, "cache", FakeCache())
    monkeypatch.setattr(utility, "filter_cache", FakeFilterCache())
    monkeypatch.setattr(utility, "CONFIG", SimpleNamespace(PREFIX="test-"))

    utility.delete_cache()

    assert calls == [
        ("keys", "test-*"),
        ("delete", ("test-one", "test-two")),
        ("drop", "test-search-idx"),
        ("drop", "test-filter-idx"),
        ("create", "test-search-idx"),
        ("create", "test-filter-idx"),
        ("help",),
    ]


@pytest.mark.unit
def test_cleanup_test_data_ignores_redis_missing_search_index_errors(monkeypatch):
    missing_index_messages = (
        "Unknown Index name",
        "SEARCH_INDEX_NOT_FOUND Index not found: search-idx",
    )

    for missing_index_message in missing_index_messages:
        calls = []

        class FakeCache:
            INDEX = "search-idx"

            def keys(self, pattern, *, calls=calls):
                calls.append(("keys", pattern))
                return ["test-one"]

            def delete(self, *keys, calls=calls):
                calls.append(("delete", keys))

            def drop_index(self, index, *, calls=calls, missing_index_message=missing_index_message):
                calls.append(("drop", index))
                raise ResponseError(missing_index_message)

        monkeypatch.setattr(utility, "CONFIG", SimpleNamespace(PREFIX="test-"))
        monkeypatch.setattr(utility, "cache", FakeCache())
        monkeypatch.setattr(
            utility,
            "filter_cache",
            SimpleNamespace(INDEX="filter-idx"),
        )

        utility.cleanup_test_data()

        assert calls == [
            ("keys", "test-*"),
            ("delete", ("test-one",)),
            ("drop", "search-idx"),
            ("drop", "filter-idx"),
        ]


@pytest.mark.unit
def test_cleanup_test_data_reraises_unexpected_drop_index_errors(monkeypatch):
    class FakeCache:
        INDEX = "idx"

        def keys(self, pattern):
            return []

        def drop_index(self, index):
            raise ResponseError("Redis is unavailable")

    monkeypatch.setattr(utility, "CONFIG", SimpleNamespace(PREFIX="test-"))
    monkeypatch.setattr(utility, "cache", FakeCache())
    monkeypatch.setattr(utility, "filter_cache", SimpleNamespace(INDEX="filter-idx"))

    with pytest.raises(ResponseError, match="Redis is unavailable"):
        utility.cleanup_test_data()


class _LeaseRedis:
    def __init__(self):
        self.values = {}
        self.ttls = {}

    def set(self, key, value, *, nx=False, ex=None):
        if nx and key in self.values:
            return False
        self.values[key] = str(value)
        self.ttls[key] = ex
        return True

    def get(self, key):
        return self.values.get(key)

    def eval(self, script, count, key, run_id, *arguments):
        assert count == 1
        if self.values.get(key) != run_id:
            return 0
        if "expire" in script:
            self.ttls[key] = arguments[0]
            return 1
        del self.values[key]
        self.ttls.pop(key, None)
        return 1


def test_e2e_lease_key_is_outside_test_cleanup_prefix(monkeypatch):
    monkeypatch.setattr(
        e2e_lease,
        "CONFIG",
        SimpleNamespace(GOOGLE_CLOUD_PROJECT="project-1", PREFIX="test-"),
    )

    key = e2e_lease.e2e_lease_key()

    assert key.startswith("lagniappe:e2e:lease:")
    assert not key.startswith("test-")


def test_e2e_lease_acquire_heartbeat_and_owner_release(monkeypatch):
    monkeypatch.setattr(
        e2e_lease,
        "CONFIG",
        SimpleNamespace(GOOGLE_CLOUD_PROJECT="project-1", PREFIX="test-"),
    )
    client = _LeaseRedis()
    owner = "owner_abcdefghijklmnopqrstuvwxyz"
    contender = "contender_abcdefghijklmnopqrstuv"

    assert e2e_lease.acquire_e2e_lease(owner, client=client)
    lease_key = e2e_lease.e2e_lease_key()
    assert client.ttls[lease_key] == e2e_lease.DEFAULT_LEASE_SECONDS
    assert not e2e_lease.acquire_e2e_lease(contender, client=client)
    assert e2e_lease.heartbeat_e2e_lease(owner, client=client)
    assert client.ttls[lease_key] == e2e_lease.DEFAULT_LEASE_SECONDS
    version = "e2e-abcdef1234567890"
    source = "b" * 40
    assert e2e_lease.bind_e2e_deployment(
        owner,
        version,
        source,
        client=client,
    )
    assert e2e_lease.DEFAULT_DEPLOYMENT_BINDING_SECONDS in client.ttls.values()
    assert e2e_lease.e2e_deployment_lease_active(
        version,
        source,
        run_id=owner,
        client=client,
    )
    assert not e2e_lease.e2e_deployment_lease_active(
        version,
        source,
        run_id=contender,
        client=client,
    )
    digest = "a" * 64
    assert e2e_lease.consume_e2e_bootstrap_token(digest, owner, client=client)
    assert 10 * 60 in client.ttls.values()
    assert not e2e_lease.consume_e2e_bootstrap_token(digest, owner, client=client)
    assert not e2e_lease.release_e2e_lease(contender, client=client)
    assert e2e_lease.e2e_lease_active(owner, client=client)
    assert e2e_lease.release_e2e_lease(owner, client=client)
    assert e2e_lease.current_e2e_lease(client=client) is None
    assert not e2e_lease.e2e_deployment_lease_active(
        version,
        source,
        client=client,
    )
    assert e2e_lease.acquire_e2e_lease(contender, client=client)
    assert e2e_lease.consume_e2e_bootstrap_token(
        digest,
        contender,
        client=client,
    )
    assert e2e_lease.release_e2e_lease(contender, client=client)

    with e2e_lease.E2ELease(
        owner,
        client=client,
        heartbeat_seconds=100,
    ) as lease:
        lease.assert_active()
    assert e2e_lease.current_e2e_lease(client=client) is None


def test_e2e_lease_handoff_keeps_owner_for_heartbeat_adoption(monkeypatch):
    monkeypatch.setattr(
        e2e_lease,
        "CONFIG",
        SimpleNamespace(GOOGLE_CLOUD_PROJECT="project-1", PREFIX="test-"),
    )
    client = _LeaseRedis()
    owner = "owner_abcdefghijklmnopqrstuvwxyz"
    lease = e2e_lease.E2ELease(
        owner,
        client=client,
        heartbeat_seconds=100,
    )
    lease.__enter__()

    assert lease.handoff() == owner
    lease.__exit__(None, None, None)
    assert e2e_lease.current_e2e_lease(client=client) == owner

    with e2e_lease.E2ELeaseHeartbeat(
        owner,
        client=client,
        heartbeat_seconds=100,
    ) as adopter:
        adopter.assert_active()
    assert e2e_lease.current_e2e_lease(client=client) == owner
    assert e2e_lease.release_e2e_lease(owner, client=client)


@pytest.mark.parametrize("protocol", [2, 3])
def test_existing_filter_parents_execute_before_pipeline_closes(monkeypatch, protocol):
    from redis.client import Pipeline

    class ProviderPipeline(Pipeline):
        def execute(self, *args, **kwargs):
            commands = self.command_stack[:]
            self.reset()
            if protocol == 2:
                return [[1, b"JSON:parent:all-v2"] for _command in commands]
            return [{b"total_results": 1, b"results": [{b"id": b"JSON:parent:all-v2"}]} for _command in commands]

    provider = SimpleNamespace(
        pipeline=lambda transaction=True: ProviderPipeline(None, {}, transaction, None),
    )
    cache = CacheJSON()
    cache._redis = provider
    assert cache.discover_parents(["page-one", "page-two"]) == (
        {
            "page-one": ["JSON:parent:all-v2"],
            "page-two": ["JSON:parent:all-v2"],
        },
        [],
    )
    assert cache.discover_parents([]) == ({}, [])


@pytest.mark.unit
def test_search_with_facets_aggregates_kinds_and_folds_models_into_tasks(monkeypatch):
    from lagniappe.core.definitions import Restriction

    captured = []

    def fake_pipeline(*, search_query=None, aggregate_request=None, check_key=None):
        captured.append((aggregate_request.build_args(), check_key))
        return (
            SimpleNamespace(docs=[], total=0),
            SimpleNamespace(
                rows=[
                    [b"kind", b"page", b"count", b"4"],
                    [b"kind", b"task", b"count", b"10"],
                    [b"kind", b"model", b"count", b"5"],
                    [b"kind", b"help", b"count", b"2"],
                ]
            ),
            True,
        )

    monkeypatch.setattr(query.cache, "search_pipeline", fake_pipeline)
    monkeypatch.setattr(query, "help_ready_key", lambda: ("v1", "HELP:READY:v1"))

    _results, _total, counts = query.search_with_facets(
        "Hive",
        Restriction.UNRESTRICTED,
        Restriction.BELONGS_TO_ALL,
        include_help=True,
    )

    assert counts == {"page": 4, "task": 15, "help": 2}
    assert len(captured) == 1
    assert captured[0][1] == "HELP:READY:v1"
    assert "GROUPBY" in captured[0][0]
    assert "@kind" in captured[0][0]

    assert (
        query.search_with_facets(
            "Hive",
            [],
            Restriction.BELONGS_TO_NONE,
            include_help=False,
        )
        == ([], 0, {})
    )


@pytest.mark.unit
def test_hydrate_search_results_skips_grandparent_hmget_for_preloaded_parents(monkeypatch):
    fake_cache = _FakeDetailsCache(
        {
            "task-1": {
                "id": "task-key-1",
                "kind": "task",
                "hash": "task-1",
                "name": "Inspect hive",
                "parent_key": "page-1",
            },
            "page-1": {
                "id": "page-key-1",
                "kind": "page",
                "hash": "page-1",
                "name": "Yard A",
                "parent_key": "category-1",
            },
            "category-1": {
                "id": "cat-key-1",
                "kind": "category",
                "hash": "category-1",
                "name": "Apiaries",
            },
        }
    )
    monkeypatch.setattr(cache_details, "cache", fake_cache)

    # Task result preloads its parent page-1, but must NOT trigger a 2nd HMGET for grandparent category-1.
    task_only = cache_details.hydrate_search_results(
        [{"details_key": "task-1", "parent_key": "page-1"}]
    )
    assert fake_cache.hmget_calls == [["task-1", "page-1"]]
    assert task_only[0]["details"]["parent"]["name"] == "Yard A"

    # When page-1 is ALSO a direct search result, its parent category-1 IS fetched cleanly.
    fake_cache.hmget_calls.clear()
    both = cache_details.hydrate_search_results(
        [
            {"details_key": "task-1", "parent_key": "page-1"},
            {"details_key": "page-1", "parent_key": None},
        ]
    )
    assert fake_cache.hmget_calls == [["task-1", "page-1"], ["category-1"]]
    assert both[1]["details"]["parent"]["name"] == "Apiaries"


@pytest.mark.unit
def test_search_with_facets_pipelines_help_ready_search_and_aggregate_with_cold_retry(monkeypatch):
    calls = []
    ensured = []

    class FakePipe:
        def __init__(self, responses):
            self.commands = []
            self._responses = responses

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def get(self, key):
            self.commands.append(("get", key))

        def ft(self, index):
            pipe = self

            class FT:
                def search(self, q):
                    pipe.commands.append(("search", index, q._query_string))

                def aggregate(self, agg):
                    pipe.commands.append(("aggregate", index, agg.build_args()))

            return FT()

        def execute(self, raise_on_error=True):
            calls.append((list(self.commands), raise_on_error))
            return next(self._responses)

    # First call: HELP:READY missing & index error -> triggers ensure_help(), then retries cleanly.
    responses = iter(
        [
            [None, ResponseError("Unknown index name"), ResponseError("Unknown index name")],
            [
                [1, b"SEARCH:help:v1:tasks", [b"kind", b"help", b"topic_id", b"tasks", b"name", b"Tasks", b"desc", b"Task docs", b"doc", b"Task docs"]],
                [1, [b"kind", b"help", b"count", b"1"]],
            ],
        ]
    )
    monkeypatch.setattr(
        query.cache,
        "_redis",
        SimpleNamespace(pipeline=lambda transaction=True: FakePipe(responses)),
    )
    monkeypatch.setattr(query, "help_ready_key", lambda: ("v1", "HELP:READY:v1"))
    monkeypatch.setattr(query, "ensure_help", lambda: ensured.append("v1") or "v1")
    monkeypatch.setattr(query, "hydrate_search_results", lambda rows: rows)

    results, total, counts = query.search_with_facets(
        "tasks",
        [],
        Restriction.BELONGS_TO_NONE,
        kinds=None,
        include_help=True,
    )

    assert ensured == ["v1"]
    assert len(calls) == 2
    assert [cmd[0] for cmd in calls[0][0]] == ["get", "search", "aggregate"]
    assert [cmd[0] for cmd in calls[1][0]] == ["search", "aggregate"]
    assert total == 1
    assert len(results) == 1
    assert counts == {"help": 1}


@pytest.mark.unit
def test_cache_update_combines_signal_discovery_and_json_plus_hash_writes_into_two_rtts(monkeypatch):
    executed_batches = []

    class FakePipe:
        def __init__(self, transaction=True):
            self.transaction = transaction
            self.commands = []

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def lpush(self, key, value):
            self.commands.append(("lpush", key, value))

        def ltrim(self, key, start, end):
            self.commands.append(("ltrim", key, start, end))

        def delete(self, *keys):
            self.commands.append(("delete", keys))

        def hset(self, key, field=None, value=None, mapping=None):
            self.commands.append(("hset", key, field, mapping))

        def ft(self, index):
            pipe = self

            class FT:
                def search(self, q):
                    pipe.commands.append(("ft.search", index, q._query_string))

            return FT()

        def json(self):
            pipe = self

            class J:
                def set(self, key, path, value, **_kw):
                    pipe.commands.append(("json.set", key, path, value))

                def delete(self, key, path):
                    pipe.commands.append(("json.del", key, path))

            return J()

        def execute(self):
            executed_batches.append((self.transaction, list(self.commands)))
            # Discovery batch returns [lpush, ltrim, existing_search, new_search].
            if any(cmd[0] == "ft.search" for cmd in self.commands):
                return [1, True, [0], [1, b"JSON:proj-1:all-v4"]]
            return [True] * len(self.commands)

    fake_redis = SimpleNamespace(pipeline=lambda transaction=True: FakePipe(transaction))
    monkeypatch.setattr(cache_add.cache, "_redis", fake_redis)
    monkeypatch.setattr(cache_add.filter_cache, "_redis", fake_redis)

    task = SimpleNamespace(
        kind="task",
        entity_kind="task",
        hash="task-1",
        urlsafe_key="task-key-1",
        project=SimpleNamespace(hash="proj-1"),
        db={"active": True},
        details={"id": "task-key-1", "kind": "task", "name": "Do it", "hash": "task-1"},
        fingerprint="fp-1",
        form=None,
        to_cache={"kind": "task", "name": "Do it", "details_key": "task-1"},
    )

    cache_add.update(task)

    assert len(executed_batches) == 2
    # RTT 1: LPUSH/LTRIM strictly ahead of both FT.SEARCH queries.
    rtt1_ops = [cmd[0] for cmd in executed_batches[0][1]]
    assert executed_batches[0][0] is False
    assert rtt1_ops == ["lpush", "ltrim", "ft.search", "ft.search"]
    # RTT 2: JSON refresh stub + search hash DEL/HSET + ENTITY_HASHES HSET in one pipeline.
    rtt2_ops = [cmd[0] for cmd in executed_batches[1][1]]
    assert "json.set" in rtt2_ops
    assert "delete" in rtt2_ops
    assert rtt2_ops.count("hset") == 2


@pytest.mark.unit
def test_rate_limit_check_limit_runs_single_atomic_pipeline(monkeypatch):
    from lagniappe.core.tools.cache import rate_limit

    recorded = []
    responses = iter([(1, True, 60), (2, False, 45), (3, True, -1)])

    class Pipe:
        def __init__(self):
            self.commands = []

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def incr(self, key):
            self.commands.append(("incr", key))

        def expire(self, key, seconds, *, nx=False):
            self.commands.append(("expire", key, seconds, nx))

        def ttl(self, key):
            self.commands.append(("ttl", key))

        def execute(self):
            recorded.append(list(self.commands))
            return next(responses)

    monkeypatch.setattr(rate_limit.cache, "pipeline", lambda: Pipe())

    first = rate_limit.check_limit("api", "198.51.100.1", limit=2, window_seconds=60)
    second = rate_limit.check_limit("api", "198.51.100.1", limit=2, window_seconds=60)
    third = rate_limit.check_limit("api", "198.51.100.1", limit=2, window_seconds=60)

    assert first == {"allowed": True, "count": 1, "remaining": 1, "retry_after": 60}
    assert second == {"allowed": True, "count": 2, "remaining": 0, "retry_after": 45}
    assert third == {"allowed": False, "count": 3, "remaining": 0, "retry_after": 60}
    assert len(recorded) == 3
    for commands in recorded:
        assert [cmd[0] for cmd in commands] == ["incr", "expire", "ttl"]
        assert commands[1][2:] == (60, True)


@pytest.mark.unit
def test_parse_aggregate_result_handles_resp3_bytes_keys():
    from lagniappe.core.tools.cache.core import _parse_aggregate_result

    raw_resp3 = {
        b"results": [
            {b"extra_attributes": {b"kind": b"project", b"count": b"1"}},
            {b"extra_attributes": {b"kind": b"category", b"count": b"2"}},
            {b"extra_attributes": {b"kind": b"model", b"count": b"3"}},
        ]
    }
    parsed = _parse_aggregate_result(raw_resp3)
    assert query._parse_facet_counts(parsed) == {
        "project": 1,
        "category": 2,
        "task": 3,
    }


@pytest.mark.unit
def test_page_field_search_queries_values_and_extracts_exact_unescaped_field_value(
    monkeypatch,
):
    recorded_queries = []

    def fake_search(redis_query):
        recorded_queries.append(redis_query._query_string)
        return SimpleNamespace(
            docs=[
                SimpleNamespace(
                    id=f"{query.CONFIG.PREFIX}page:page-1",
                    kind="page",
                    name="Generator Unit",
                    details_key="hash-page-1",
                    keys="Notes|Pseudonym|Escaped\\|Label",
                    values="Mentions Delta-One|Delta-One|A\\|B",
                ),
                SimpleNamespace(
                    id=f"{query.CONFIG.PREFIX}page:page-2",
                    kind="page",
                    name="Other Unit",
                    details_key="hash-page-2",
                    keys="Notes",
                    values="Mentions Delta-One in notes only",
                ),
            ]
        )

    monkeypatch.setattr(query.cache, "search", fake_search)
    monkeypatch.setattr(
        query,
        "hydrate_search_results",
        lambda rows: [
            {**row, "details": {"id": row["id"], "kind": "page", "name": row["name"]}}
            for row in rows
        ],
    )

    hits = query.page_field_search(
        "Delta-One",
        "Pseudonym",
        Restriction.UNRESTRICTED,
        Restriction.BELONGS_TO_ALL,
    )
    assert recorded_queries[-1] == (
        "(@values:Delta*) (@values:One*) (@kind:{ page })"
    )
    assert len(hits) == 1
    assert hits[0]["id"] == "page-1"
    assert hits[0]["form_field"] == "Pseudonym"
    assert hits[0]["form_value"] == "Delta-One"

    escaped_hits = query.page_field_search(
        "A|B",
        "Escaped|Label",
        Restriction.UNRESTRICTED,
        Restriction.BELONGS_TO_ALL,
    )
    assert escaped_hits[0]["form_field"] == "Escaped|Label"
    assert escaped_hits[0]["form_value"] == "A|B"
