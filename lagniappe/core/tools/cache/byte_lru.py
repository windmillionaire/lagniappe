"""Process-local LRU for immutable values with a known payload size."""

from collections import OrderedDict
from collections.abc import Callable
from threading import Lock


class ByteLRU[K, V]:
    """Limit payload bytes independently of keys, metadata and Python overhead."""

    def __init__(
        self,
        *,
        size_of: Callable[[V], int],
        max_bytes: int,
        max_entry_bytes: int,
        max_entries: int | None = None,
    ) -> None:
        if max_entries is not None and max_entries < 1:
            raise ValueError("max_entries must be positive")
        self._size_of = size_of
        self._max_bytes = max_bytes
        self._max_entry_bytes = max_entry_bytes
        self._max_entries = max_entries
        self._entries: OrderedDict[K, V] = OrderedDict()
        self._total_bytes = 0
        self._lock = Lock()

    def get(self, key: K) -> V | None:
        with self._lock:
            value = self._entries.get(key)
            if value is not None:
                self._entries.move_to_end(key)
            return value

    def set(self, key: K, value: V) -> None:
        size = self._size_of(value)
        if size <= 0 or size > self._max_entry_bytes or size > self._max_bytes:
            return
        with self._lock:
            old = self._entries.pop(key, None)
            if old is not None:
                self._total_bytes -= self._size_of(old)
            self._entries[key] = value
            self._total_bytes += size
            while self._total_bytes > self._max_bytes or (
                self._max_entries is not None and len(self._entries) > self._max_entries
            ):
                _, evicted = self._entries.popitem(last=False)
                self._total_bytes -= self._size_of(evicted)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._total_bytes = 0

    @property
    def total_bytes(self) -> int:
        with self._lock:
            return self._total_bytes
