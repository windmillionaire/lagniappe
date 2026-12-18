"""Resolve the active user for request, background-worker, and unit-test code paths."""

from contextlib import contextmanager
from contextvars import ContextVar
from typing import TYPE_CHECKING, Literal, cast, overload

if TYPE_CHECKING:
    from collections.abc import Generator
    from lagniappe.core.entities.user import User
    from werkzeug.local import LocalProxy

from flask import g, has_request_context
from flask_login import current_user

from lagniappe import CONFIG


_ACTING_USER: ContextVar[User | None] = ContextVar("lagniappe_acting_user", default=None)


@contextmanager
def acting_as_user(user: User | None) -> Generator[None]:
    """Bind ``user`` as the active context user for background workers and AI tools."""
    token = _ACTING_USER.set(user)
    try:
        yield
    finally:
        _ACTING_USER.reset(token)


@overload
def current_context_user(user: User | None = None) -> User | None: ...
@overload
def current_context_user(user: LocalProxy[User | None]) -> LocalProxy[User | None]: ...
@overload
def current_context_user(user: Literal[False]) -> Literal[False]: ...


def current_context_user(
    user: User | LocalProxy[User | None] | Literal[False] | None = None,
) -> User | LocalProxy[User | None] | Literal[False] | None:
    """Return the explicit, acting-worker, bearer, browser-session, or configured test user."""
    if user is not None:
        return user

    acting = _ACTING_USER.get()
    if acting is not None:
        return acting

    if has_request_context():
        agent_api_user = getattr(g, "agent_api_user", None)
        if agent_api_user is not None:
            return agent_api_user
        return cast("User", current_user)

    return getattr(CONFIG, "TEST_CURRENT_USER", None)
