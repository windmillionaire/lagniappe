"""
Filter and Query builder for Google Cloud Datastore.

Provides a fluent API for constructing Datastore queries with support for:
- Comparison operators (=, <=, >=, IN)
- AND/OR composite filters
- Pagination with cursors
- Ordering
- Keys-only queries
- Ancestor queries

Example usage:
    from .filter import Filter, Query, Results
    from .core import DATA, KINDS

    # Simple filter
    f = Filter().eq("active", True).eq("type", "page").build()
    q = DATA.datastore.query(kind=KINDS.instances.value)
    q.add_filter(filter=f)

    # Fluent query builder with Results
    r = (
        Query(KINDS.instances)
        .filter(Filter().eq("active", True).eq("type", "page"))
        .order("-modified")
        .limit(25)
        .fetch()
    )
    for page in r:
        print(page)
    if r.next_cursor:
        # fetch next page...

    # OR filter
    f = Filter().any_of(
        Filter().eq("type", "page").eq("categories", category_key),
        Filter().eq("type", "page").eq("model", category_key),
    ).build()

    # Comparison operators
    f = Filter().eq("type", "task").le("due_date", next_week).build()

    # IN filter
    f = Filter().contains("hash", ["abc", "def", "ghi"]).build()
"""

from __future__ import annotations

from enum import Enum, auto
from typing import SupportsIndex, cast, overload
from collections.abc import Iterator

from google.cloud.datastore import Entity, Key, query as datastore_query

from ...restrictions import QueryHashes, Restriction
from .core import DATA, KINDS


class Results[Row]:
    """
    Container for query results with optional pagination cursor.

    Supports list-style access plus pagination metadata:
        # Attribute access
        r = query.fetch()
        for item in r.results:
            ...
        if r.next_cursor:
            ...

        # Iteration (iterates over results)
        for item in query.fetch():
            ...

        # Length
        len(query.fetch())  # returns len(results)
    """

    __slots__ = ("results", "next_cursor")

    def __init__(self, results: list[Row], next_cursor: str | None = None) -> None:
        self.results = results
        self.next_cursor = next_cursor

    def __iter__(self) -> Iterator[Row]:
        """Iterate over results."""
        return iter(self.results)

    def __len__(self) -> int:
        """Return the number of results."""
        return len(self.results)

    def __bool__(self) -> bool:
        """Return True if there are any results."""
        return bool(self.results)

    @overload
    def __getitem__(self, index: SupportsIndex) -> Row: ...

    @overload
    def __getitem__(self, index: slice) -> list[Row]: ...

    def __getitem__(self, index: SupportsIndex | slice) -> Row | list[Row]:
        """Allow indexing into results."""
        return self.results[index]


class _FilterState(Enum):
    DENY_ALL = auto()


_DENY_ALL_FILTER = _FilterState.DENY_ALL
DATASTORE_MAX_DISJUNCTIONS = 30


class Filter:
    """
    Fluent builder for Datastore filters.

    Supports all Datastore comparison operators and composite AND/OR filters.
    Chain methods to build complex filters, then call .build() to get the
    final filter object for use with query.add_filter().
    """

    def __init__(self) -> None:
        self._conditions: list[datastore_query.PropertyFilter] = []
        self._or_groups: list[Filter] = []
        self._requires: list | None = None

    # --- Comparison Operators ---

    def eq(self, prop: str, value: object) -> Filter:
        """Equal to (=)"""
        if value is not None:
            self._conditions.append(
                datastore_query.PropertyFilter(prop, "=", value)
            )
        return self

    def is_null(self, prop: str) -> Filter:
        """Equal to null / missing (explicit ``= None`` filter)."""
        self._conditions.append(datastore_query.PropertyFilter(prop, "=", None))
        return self

    def lt(self, prop: str, value: object) -> Filter:
        """Less than (<)"""
        if value is not None:
            self._conditions.append(
                datastore_query.PropertyFilter(prop, "<", value)
            )
        return self

    def le(self, prop: str, value: object) -> Filter:
        """Less than or equal to (<=)"""
        if value is not None:
            self._conditions.append(
                datastore_query.PropertyFilter(prop, "<=", value)
            )
        return self

    def ge(self, prop: str, value: object) -> Filter:
        """Greater than or equal to (>=)"""
        if value is not None:
            self._conditions.append(
                datastore_query.PropertyFilter(prop, ">=", value)
            )
        return self

    def contains(self, prop: str, values: list) -> Filter:
        """IN filter - property value is in the given list"""
        if values:
            self._conditions.append(
                datastore_query.PropertyFilter(prop, "IN", values)
            )
        return self

    # --- Convenience Methods ---

    def requires(self, hashes: QueryHashes | None) -> Filter:
        """
        Add a requires filter for permission-based access.

        This adds an IN filter on the "requires" property to filter
        entities based on user/group hashes.
        """
        if Restriction.is_unrestricted(hashes):
            return self
        if not isinstance(hashes, list):
            raise TypeError("hashes must be Restriction.UNRESTRICTED or a list")
        self._requires = hashes
        return self

    # --- Composite Filters ---

    def any_of(self, *filters: Filter) -> Filter:
        """
        Combine multiple filters with OR.

        Example:
            Filter().any_of(
                Filter().eq("status", "active"),
                Filter().eq("status", "pending"),
            )
        """
        self._or_groups.extend(filters)
        return self

    # --- Build ---

    def disjunction_count(self) -> int:
        """Return the DNF disjunction count of this filter for Datastore limit checks."""
        if self.is_denied:
            return 0
        and_product = 1
        has_and = False
        for condition in self._conditions:
            has_and = True
            if condition.operator == "IN":
                and_product *= len(cast("list[object]", condition.value))
        if self._requires is not None:
            has_and = True
            and_product *= len(self._requires)
        or_sum = 0
        for group in self._or_groups:
            if not group or group.is_denied:
                continue
            group_count = group.disjunction_count()
            if group_count > 0:
                or_sum += group_count
        if or_sum > 0:
            return or_sum * and_product
        return and_product if has_and else 0

    def build(self) -> datastore_query.BaseFilter | _FilterState | None:
        """
        Build and return the final Datastore filter.

        Returns None if no filters were added.
        """
        if self.is_denied:
            return _DENY_ALL_FILTER

        disjunctions = self.disjunction_count()
        if disjunctions > DATASTORE_MAX_DISJUNCTIONS:
            raise ValueError(
                f"Datastore filter has {disjunctions} disjunctions; "
                f"limit is {DATASTORE_MAX_DISJUNCTIONS}."
            )

        all_conditions = list(self._conditions)

        # Add requires filter if set
        if self._requires is not None:
            all_conditions.append(
                datastore_query.PropertyFilter("requires", "IN", self._requires)
            )

        # Handle OR groups
        if self._or_groups:
            or_filters = []
            for f in self._or_groups:
                if not f:
                    continue
                built = f.build()
                if built is _DENY_ALL_FILTER:
                    continue
                if built is not None:
                    or_filters.append(built)

            if or_filters and all_conditions:
                # Combine OR with existing AND conditions
                return datastore_query.And([
                    datastore_query.Or(or_filters),
                    *all_conditions
                ])
            elif or_filters:
                return datastore_query.Or(or_filters)

        # Just AND conditions
        if not all_conditions:
            return None
        elif len(all_conditions) == 1:
            return all_conditions[0]
        else:
            return datastore_query.And(all_conditions)

    @property
    def is_denied(self) -> bool:
        """Return whether this filter represents an explicit deny-all."""
        if self._requires is not None and Restriction.is_denied(self._requires):
            return True

        meaningful_or_groups = [group for group in self._or_groups if group]
        return bool(meaningful_or_groups) and all(
            group.is_denied for group in meaningful_or_groups
        )

    def __bool__(self) -> bool:
        """Return True if any filters have been added."""
        return bool(
            self._conditions or self._or_groups or self._requires is not None
        )


class Query:
    """
    Fluent query builder for Datastore.

    Wraps Filter with additional query options like ordering, pagination,
    projection, and ancestor queries.

    Example:
        # Using Results object
        r = (
            Query(KINDS.instances)
            .filter(Filter().eq("active", True).eq("type", "page"))
            .order("-modified")
            .limit(25)
            .cursor(start_cursor)
            .fetch()
        )
        for item in r:
            print(item)
        if r.next_cursor:
            # fetch next page

        # Server-side count
        count = Query(KINDS.instances).filter(f).count()
    """

    def __init__(self, kind: KINDS | str, ancestor: Key | None = None) -> None:
        """
        Initialize a query for the given kind.

        Args:
            kind: Entity kind (KINDS enum or string)
            ancestor: Optional ancestor key for ancestor queries
        """
        self._kind = kind.value if isinstance(kind, KINDS) else kind
        self._ancestor = ancestor
        self._filter: Filter | None = None
        self._order: list[str] = []
        self._limit: int | None = None
        self._cursor: str | None = None
        self._keys_only: bool = False

    def filter(self, f: Filter) -> Query:
        """Set the filter for this query."""
        self._filter = f
        return self

    def order(self, *properties: str) -> Query:
        """
        Add ordering to the query.

        Prefix with "-" for descending order.

        Example:
            .order("-modified", "name")  # descending modified, ascending name
        """
        self._order.extend(properties)
        return self

    def limit(self, n: int | None) -> Query:
        """Set the maximum number of results to return."""
        self._limit = n
        return self

    def cursor(self, token: str | None) -> Query:
        """Set the start cursor for pagination."""
        self._cursor = token
        return self

    def keys_only(self) -> Query:
        """
        Fetch only entity keys (no properties).

        Useful when only entity identities are needed.
        """
        self._keys_only = True
        return self

    def ancestor(self, key: Key | None) -> Query:
        """Set the ancestor for an ancestor query."""
        self._ancestor = key
        return self

    def _build_query(self) -> datastore_query.Query | None:
        """Build the underlying Datastore query object."""
        built_filter = self._filter.build() if self._filter else None
        if built_filter is _DENY_ALL_FILTER:
            return None

        q = DATA.datastore.query(kind=self._kind, ancestor=self._ancestor)

        if built_filter is not None:
            q.add_filter(filter=built_filter)

        if self._order:
            q.order = self._order

        if self._keys_only:
            q.keys_only()

        return q

    def fetch(self) -> Results[Entity]:
        """
        Execute the query and return Results with optional pagination cursor.

        Returns:
            Results object with .results list and .next_cursor (None if no more results).
        """
        q = self._build_query()
        if q is None:
            return Results([], None)

        if self._limit:
            q_iter = q.fetch(start_cursor=self._cursor, limit=self._limit)
            results = list(next(q_iter.pages))
            token = q_iter.next_page_token
            next_cursor = token.decode() if token else None
            return Results(results, next_cursor)
        elif self._cursor:
            return Results(list(q.fetch(start_cursor=self._cursor)))
        else:
            return Results(list(q.fetch()))

    def fetch_all(self) -> list[Entity]:
        """Execute the query and return all results (no pagination)."""
        q = self._build_query()
        if q is None:
            return []
        return list(q.fetch())

    def fetch_one(self) -> Entity | None:
        """Execute the query and return the first result or None."""
        q = self._build_query()
        if q is None:
            return None
        results = list(q.fetch(limit=1))
        return results[0] if results else None

    def fetch_iter(self) -> Iterator[Entity]:
        """Execute the query and return an iterator over results."""
        q = self._build_query()
        if q is None:
            return iter(())
        return q.fetch(start_cursor=self._cursor, limit=self._limit)

    def count(self) -> int:
        """Count all matching entities in Datastore, ignoring pagination."""
        self._keys_only = True
        q = self._build_query()
        if q is None:
            return 0
        aggregation = DATA.datastore.aggregation_query(q).count(alias="total")
        result = next(aggregation.fetch())
        return int(result[0].value)
