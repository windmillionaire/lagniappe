"""Redis cache clients for hash-based (search) and JSON-based (filter) entity storage."""

from collections.abc import Callable, Collection, Iterable
from contextlib import suppress
from datetime import timedelta
from threading import Lock
from typing import TYPE_CHECKING, cast

import redis
from redis import Redis, ResponseError
from redis.client import Pipeline
from redis.commands.search.aggregation import AggregateRequest, AggregateResult
from redis.commands.search.field import NumericField, TagField, TextField
from redis.commands.search.index_definition import IndexDefinition, IndexType
from redis.commands.search.query import Query
from redis.commands.search.result import Result

from config.redis import redis_connection_kwargs
from lagniappe import CONFIG, Config
from lagniappe.core.exceptions import capture
from ..auth.restrictions import RESTRICTION_SOURCES

from .keys import HELP_PREFIX, SEARCH_SCORE_FIELD, Keys, Search


if TYPE_CHECKING:
    from redis.commands.json._util import JsonType


def _create_redis_client(settings: Config = CONFIG) -> Redis:
    """Create the shared runtime Redis client from application settings."""
    client = redis.Redis(
        **redis_connection_kwargs(
            settings,
            decode_responses=False,
            max_connections=8,  # Four request threads, including nested WATCH work.
            socket_connect_timeout=5,
            socket_timeout=10,
            socket_keepalive=True,
            health_check_interval=30,
        )
    )
    if getattr(settings, "EXPERIMENTS_ENABLED", False) and settings.EXPERIMENTS_DIAGNOSTICS != "off":
        from lagniappe.core.tools.measurements import instrument_redis
        instrument_redis(client)
    return client


def _query_context(query):
    """Extract readable context from a RediSearch Query object."""
    if isinstance(query, Query):
        return {
            "query_string": query._query_string,
            "filters": [str(f) for f in getattr(query, "_filters", [])],
            "offset": getattr(query, "_offset", None),
            "num": getattr(query, "_num", None),
            "sort_by": getattr(query, "_sortby", None),
        }
    return {"query": str(query)}


def _capture_search_error(
    index: str,
    method: str,
    error: ResponseError,
    query: Query | str | None = None,
) -> None:
    context: dict[str, object] = {
        "method": method,
        "index": index,
        "error": str(error),
    }
    if query is not None:
        context.update(_query_context(query))
    capture(error, context=context)


def _execute_search(redis_client: Redis, index: str, query: Query | str) -> Result:
    try:
        # A synchronous search on a client returns Result. The SDK also types pipelines and profiles here.
        return cast(Result, redis_client.ft(index).search(query))
    except ResponseError as error:
        _capture_search_error(index, "search", error, query)
        raise error


def _parse_search_result(raw: object, query: Query) -> Result:
    if isinstance(raw, Result):
        return raw
    if isinstance(raw, dict):
        return Result.from_resp3(
            raw,
            duration=0,
            with_scores=query._with_scores,
            field_encodings=query._return_fields_decode_as,
            with_payloads=query._with_payloads,
        )
    return Result(
        cast(list, raw),
        not query._no_content,
        duration=0,
        has_payload=query._with_payloads,
        with_scores=query._with_scores,
        field_encodings=query._return_fields_decode_as,
    )


def _str_if_bytes(value: object) -> object:
    return value.decode("utf-8") if isinstance(value, bytes) else value


def _parse_aggregate_result(raw: object) -> AggregateResult:
    if isinstance(raw, AggregateResult):
        return raw
    if isinstance(raw, dict):
        # RESP3 responses with decode_responses=False use bytes map keys.
        normalized = {_str_if_bytes(key): value for key, value in raw.items()}
        rows: list[list[object]] = []
        for item in normalized.get("results") or ():
            if not isinstance(item, dict):
                continue
            normalized_item = {_str_if_bytes(key): value for key, value in item.items()}
            attrs = normalized_item.get("extra_attributes") or {}
            if not isinstance(attrs, dict):
                continue
            row: list[object] = []
            for key, value in attrs.items():
                row.extend((key, value))
            rows.append(row)
        return AggregateResult(rows, None, None)  # ty: ignore[invalid-argument-type] -- Non-cursor aggregations pass cursor=None in redis-py.
    rows = raw[1:] if isinstance(raw, list) and raw else []
    return AggregateResult(rows, None, None)  # ty: ignore[invalid-argument-type] -- Non-cursor aggregations pass cursor=None in redis-py.


class Cache:
    """Redis hash cache client with full-text search indexing."""

    def __init__(self) -> None:
        self._redis: Redis | None = None
        self._init_lock = Lock()
        self.INDEX = Keys.SEARCH_INDEX.value

    @property
    def redis(self) -> Redis:
        """Return the Redis connection, initializing if needed."""
        if not self._redis:
            self.initialize()

        assert self._redis is not None
        return self._redis

    def initialize(self) -> None:
        """Establish the Redis connection pool."""
        with self._init_lock:
            if self._redis is None:
                self._redis = _create_redis_client()

    def create_index(self) -> None:
        """Create the RediSearch full-text index if it doesn't exist."""
        try:
            self.redis.ft(self.INDEX).info()
        except ResponseError as error:
            if not any(message in str(error).lower() for message in ("unknown index", "no such index", "index not found")):
                raise
            schema = (
                TextField("name", weight=4, sortable=True),
                TextField("keywords", weight=2, sortable=True),
                TextField("desc", weight=1, sortable=True),
                TextField("doc", weight=0.5, sortable=True),
                TextField("values", weight=0.25, sortable=True),
                TagField("details_key", sortable=True, no_index=True),
                TagField("kind"),
                TagField("help_version"),
                TagField("type"),
                TagField("requires", index_empty=True),
                *(TagField(f"restricted_to_{source}", index_missing=True)
                  for source in RESTRICTION_SOURCES),
            )
            definition = IndexDefinition(
                index_type=IndexType.HASH,
                prefix=[kind.value.format("") for kind in Search if kind.value] + [HELP_PREFIX],
                score_field=SEARCH_SCORE_FIELD,
            )
            try:
                self.redis.ft(self.INDEX).create_index(list(schema), definition=definition)
            except ResponseError as error:
                if "index already exists" not in str(error).lower():
                    raise

    def flush(self) -> None:
        """Flush the entire Redis database."""
        self.redis.flushdb()

    def pipeline(self) -> Pipeline:
        """Return a new Redis pipeline."""
        return self.redis.pipeline()

    def delete(self, *keys: str | bytes) -> None:
        """Delete one or more keys in a pipeline."""
        with self.redis.pipeline() as pipe:
            pipe.delete(*keys)
            pipe.execute()

    def get(self, key: str | bytes) -> str | None:
        """Return the decoded string value for a key, or None."""
        # This client is constructed with decode_responses=False.
        value = cast(bytes | None, self.redis.get(key))
        return value.decode("utf-8") if value else None

    def hget(self, key: str, field: str, expires: int | timedelta | None = None) -> str | None:
        """Return a decoded hash field value, optionally refreshing expiry."""
        with self.pipeline() as pipe:
            pipe.hget(key, field)
            if expires:
                pipe.expire(key, expires)
            result = pipe.execute()

        value = result[0]
        return value.decode("utf-8") if value else None

    def keys(self, pattern: str) -> list[bytes]:
        """Return all keys matching the given pattern."""
        return cast(list[bytes], self.redis.keys(pattern))  # Response decoding is disabled.

    def drop_index(self, index: str) -> None:
        """Drop a RediSearch index."""
        self.redis.ft(index).dropindex()

    def search(self, query: Query | str) -> Result:
        """Execute a RediSearch query against the primary index."""
        return _execute_search(self.redis, self.INDEX, query)

    def search_pipeline(
        self,
        *,
        search_query: Query | None = None,
        aggregate_request: AggregateRequest | None = None,
        check_key: str | None = None,
    ) -> tuple[Result | None, AggregateResult | None, bool]:
        """Run optional help-readiness check, FT.SEARCH, and FT.AGGREGATE in one RTT."""
        if search_query is None and aggregate_request is None and check_key is None:
            return None, None, True

        with self.redis.pipeline(transaction=False) as pipe:
            if check_key is not None:
                pipe.get(check_key)
            if search_query is not None:
                pipe.ft(self.INDEX).search(search_query)
            if aggregate_request is not None:
                pipe.ft(self.INDEX).aggregate(aggregate_request)
            raw_results = pipe.execute(raise_on_error=False)

        cursor = 0
        ready = True
        if check_key is not None:
            ready_raw = raw_results[cursor]
            cursor += 1
            if isinstance(ready_raw, Exception):
                raise ready_raw
            ready = bool(ready_raw)
            if not ready:
                return None, None, False

        search_result: Result | None = None
        if search_query is not None:
            raw_search = raw_results[cursor]
            cursor += 1
            if isinstance(raw_search, ResponseError):
                _capture_search_error(self.INDEX, "search", raw_search, search_query)
                raise raw_search
            if isinstance(raw_search, Exception):
                raise raw_search
            search_result = _parse_search_result(raw_search, search_query)

        aggregate_result: AggregateResult | None = None
        if aggregate_request is not None:
            raw_agg = raw_results[cursor]
            if isinstance(raw_agg, ResponseError):
                _capture_search_error(self.INDEX, "aggregate", raw_agg)
                raise raw_agg
            if isinstance(raw_agg, Exception):
                raise raw_agg
            aggregate_result = _parse_aggregate_result(raw_agg)

        return search_result, aggregate_result, ready

    def hmget(self, key: str, fields: Iterable[str]) -> list[bytes | None]:
        """Return values for multiple hash fields."""
        try:
            return cast(list[bytes | None], self.redis.hmget(key, fields))  # Response decoding is disabled.
        except ResponseError as e:
            capture(
                e,
                context={
                    "method": "hmget",
                    "key": key,
                    "fields": fields,
                    "error": str(e),
                },
            )
            raise e


cache = Cache()


class CacheJSON:
    """Redis JSON cache client for filter and relationship data."""

    ttl = timedelta(days=1)

    def __init__(self) -> None:
        self._redis: Redis | None = None
        self.INDEX = Keys.JSON_INDEX.value

    @property
    def redis(self) -> Redis:
        """Return the Redis connection, initializing if needed."""
        if not self._redis:
            self.initialize()

        assert self._redis is not None
        return self._redis

    def initialize(self) -> None:
        """Bind to the shared Redis connection from the hash cache."""
        self._redis = cache.redis

    def create_index(self) -> None:
        """Create the JSON search index if it doesn't exist."""
        try:
            self.redis.ft(self.INDEX).info()
        except ResponseError:
            schema = (
                TagField("$.access.hash", as_name="hash"),
                TagField("$..cache_key", as_name="cache_key"),
                NumericField("$..refresh", as_name="refresh"),
            )
            definition = IndexDefinition(
                index_type=IndexType.JSON,
                prefix=[f"{CONFIG.PREFIX}JSON:"],
            )
            with suppress(ResponseError):
                self.redis.ft(self.INDEX).create_index(list(schema), definition=definition)

    def search(self, query: Query | str) -> Result:
        """Execute a RediSearch query against the JSON index."""
        return _execute_search(self.redis, self.INDEX, query)

    def query(self, key: str, json_path: str) -> JsonType:
        """Return a JSON value at a specific path within a key."""
        try:
            return self.redis.json().get(key, f"{json_path}")
        except ResponseError as e:
            capture(e, context={"method": "query", "key": key, "json_path": json_path})
            raise e

    def _parent_ids(self, query: Query, result: Result) -> list[str]:
        # RediSearch returns ten documents by default. A category-backed Page
        # or a batch spanning Projects can match more parent caches.
        if result.total > len(result.docs):
            result = self.search(query.paging(0, result.total))
        return [doc.id for doc in result.docs]

    def discover_parents(
        self,
        member_hashes: Collection[str],
        *,
        new_parent_hashes: Iterable[str] = (),
        before_search: Callable[[Pipeline], int] | None = None,
    ) -> tuple[dict[str, list[str]], list[str]]:
        """Discover existing and destination JSON filter caches in one pipeline.

        Optional ``before_search`` queues commands strictly ahead of the
        RediSearch queries in the same non-transactional pipeline RTT, returning
        the number of leading responses to skip before parsing search results.
        """
        member_queries = {
            h: Query(f"@cache_key:{{{h}}}").no_content() for h in member_hashes
        }
        new_hashes = list(new_parent_hashes)
        new_query = (
            Query(f"@hash:{{ {' | '.join(new_hashes)} }}").no_content()
            if new_hashes
            else None
        )
        if not member_queries and new_query is None and before_search is None:
            return {}, []

        with self.redis.pipeline(transaction=False) as pipe:
            prefix_count = before_search(pipe) if before_search else 0
            for query in member_queries.values():
                pipe.ft(self.INDEX).search(query)
            if new_query is not None:
                pipe.ft(self.INDEX).search(new_query)
            results = pipe.execute()

        cursor = prefix_count
        existing: dict[str, list[str]] = {}
        for entity_hash, query in member_queries.items():
            raw = results[cursor]
            cursor += 1
            result = (
                Result.from_resp3(raw)
                if isinstance(raw, dict)
                else Result(raw, hascontent=False)
            )
            if result.docs:
                existing[entity_hash] = self._parent_ids(query, result)

        new_parents: list[str] = []
        if new_query is not None:
            raw = results[cursor]
            result = (
                Result.from_resp3(raw)
                if isinstance(raw, dict)
                else Result(raw, hascontent=False)
            )
            new_parents = self._parent_ids(new_query, result)

        return existing, new_parents


filter_cache = CacheJSON()


def initialize() -> None:
    """Initialize both cache clients and create their search indexes."""
    cache.initialize()
    filter_cache.initialize()

    cache.create_index()
    filter_cache.create_index()
    from .help import ensure_help

    ensure_help()
