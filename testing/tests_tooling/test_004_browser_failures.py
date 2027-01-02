"""Tests for the E2E browser-failure collection support."""

from contextlib import contextmanager
import gc
import json
from types import SimpleNamespace

import pytest

from testing.utility.browser_failures import (
    BrowserFailureCollector,
    _COLLECTORS_BY_CONTEXT_TOKEN,
    write_diagnostic_report,
)


pytestmark = pytest.mark.tooling


class FakeContext:
    def __init__(self):
        self.pages = []
        self.listeners = {}

    def on(self, event, callback):
        self.listeners[event] = callback

    def new_page(self, url="http://test.local/page"):
        page = FakePage(self, url)
        self.pages.append(page)
        if "page" in self.listeners:
            self.listeners["page"](page)
        return page


class FakePage:
    def __init__(self, context, url):
        self.context = context
        self.url = url
        self.listeners = {}
        self.delayed_events = []
        self.emitted_events = []

    def on(self, event, callback):
        self.listeners[event] = callback

    def emit(self, event, value):
        self.emitted_events.append((event, value))
        self.listeners[event](value)

    @contextmanager
    def expect_event(self, event, *, predicate, timeout):
        del timeout
        start = len(self.emitted_events)
        yield
        matches = [
            value
            for name, value in self.emitted_events[start:]
            if name == event and predicate(value)
        ]
        if not matches:
            for index, (name, value) in enumerate(self.delayed_events):
                if name == event and predicate(value):
                    self.delayed_events.pop(index)
                    self.emit(name, value)
                    matches.append(value)
                    break
        if not matches:
            raise AssertionError(f"Expected browser event {event!r}")


def _user(page):
    return SimpleNamespace(page=page)


def test_collector_tracks_only_console_errors_on_existing_and_later_context_pages():
    collector = BrowserFailureCollector()
    context = FakeContext()
    page = context.new_page()
    messages = []
    collector.monitor_context(context, label="Owner", console_messages=messages)

    page.emit(
        "console",
        SimpleNamespace(
            type="warning",
            text="ordinary warning",
            location={"url": "http://test.local/app.js", "lineNumber": 3},
        ),
    )
    second = context.new_page("http://test.local/second")
    second.emit(
        "console",
        SimpleNamespace(
            type="error",
            text="broken widget",
            location={"url": "http://test.local/app.js", "lineNumber": 9},
        ),
    )

    assert messages == ["warning: ordinary warning", "error: broken widget"]
    assert [event.as_dict() for event in collector.events] == [
        {
            "kind": "console",
            "context": "Owner",
            "page_url": "http://test.local/second",
            "details": {
                "console_type": "error",
                "text": "broken widget",
                "source_url": "http://test.local/app.js",
                "source_path": "/app.js",
                "line": "9",
            },
            "expected": False,
            "expectation": None,
            "actionable": True,
            "ignored_reason": None,
        }
    ]


@pytest.mark.parametrize("console_first", [False, True])
def test_http_failure_details_preserve_origin_without_changing_error_scopes(console_first):
    collector = BrowserFailureCollector()
    context = FakeContext()
    collector.monitor_context(context, label="Owner")
    page = context.new_page()
    other_tab = context.new_page()
    url = "http://test.local/l/poll"
    message = SimpleNamespace(
        type="error", text="Failed to load resource: the server responded with a status of 503 ()",
        location={"url": url, "lineNumber": 0},
    )
    def forbidden_read():
        pytest.fail("Successful response bodies must not be inspected")
    page.emit("response", SimpleNamespace(status=200, text=forbidden_read))
    assert collector.events == []
    other_tab.emit("console", message)
    with collector.expect_http_error(_user(page), status=503, path="/l/poll", count=1):
        if console_first:
            page.emit("console", message)
        page.emit("response", SimpleNamespace(
            status=503, url=url, request=SimpleNamespace(method="POST"),
            headers={"server": "upstream", "x-lagniappe-upstream-status": "502",
                     "set-cookie": "private", "authorization": "private"},
            text=lambda: "Unavailable " * 300,
        ))
        if not console_first:
            page.emit("console", message)
    assert "http_status" not in collector.events[0].details
    failure = collector.events[1]
    assert failure.expected_by is not None
    assert failure.details["http_status"] == "503"
    assert failure.details["http_method"] == "POST"
    assert json.loads(failure.details["http_headers"]) == {
        "server": "upstream", "x-lagniappe-upstream-status": "502",
    }
    assert len(failure.details["http_body"]) == 2048
    with pytest.raises(AssertionError, match="Unexpected browser failures"):
        collector.assert_clean()


def test_expected_request_failure_requires_exact_context_bound_count():
    collector = BrowserFailureCollector()
    first_context = FakeContext()
    second_context = FakeContext()
    collector.monitor_context(first_context, label="Owner")
    collector.monitor_context(second_context, label="Collaborator")
    first = first_context.new_page()
    second = second_context.new_page()

    with collector.expect(
        _user(first),
        kind="requestfailed",
        method="POST",
        path="/sync",
    ):
        first.emit(
            "requestfailed",
            SimpleNamespace(
                method="POST",
                url="http://test.local/sync?retry=1",
                failure="net::ERR_FAILED",
            ),
        )
        second.emit(
            "requestfailed",
            SimpleNamespace(
                method="POST",
                url="http://test.local/sync",
                failure="net::ERR_FAILED",
            ),
        )

    with pytest.raises(AssertionError, match="Collaborator"):
        collector.assert_clean()


@pytest.mark.parametrize("console_first", [False, True])
def test_offline_poll_scope_only_accounts_for_one_matching_fallback(console_first: bool) -> None:
    collector = BrowserFailureCollector()
    context = FakeContext()
    collector.monitor_context(context, label="Owner")
    page = context.new_page()
    url = "http://test.local/l/poll"
    fallback = '{"ok":false,"error":"You are offline"}'
    message = SimpleNamespace(
        type="error", text="Failed to load resource: the server responded with a status of 503 ()",
        location={"url": url, "lineNumber": 0},
    )

    def emit_failure(method: str, body: str) -> None:
        if console_first:
            page.emit("console", message)
        page.emit("response", SimpleNamespace(
            status=503, url=url, request=SimpleNamespace(method=method),
            headers={"content-type": "application/json"}, text=lambda: body,
        ))
        if not console_first:
            page.emit("console", message)

    for method, body, expected in [
        ("GET", fallback, False),
        ("POST", "Service Unavailable", False),
        ("POST", fallback, True),
    ]:
        with collector.expect_http_error(
            _user(page), status=503, path="/l/poll", method="POST", body=fallback,
            count=0, max_count=1,
        ):
            emit_failure(method, body)
        assert (collector.events[-1].expected_by is not None) is expected

    with (
        pytest.raises(AssertionError, match="between 0 and 1"),
        collector.expect_http_error(
            _user(page), status=503, path="/l/poll", method="POST", body=fallback,
            count=0, max_count=1,
        ),
    ):
        emit_failure("POST", fallback)
        emit_failure("POST", fallback)


def test_offline_scope_uses_native_ping_failure_and_ignores_late_console_copy():
    collector = BrowserFailureCollector()
    context = FakeContext()
    collector.monitor_context(context, label="Owner")
    page = context.new_page()

    with collector.expect_offline(_user(page)):
        page.delayed_events.append(
            (
                "requestfailed",
                SimpleNamespace(
                    method="HEAD",
                    url="http://test.local/l/ping",
                    failure="net::ERR_INTERNET_DISCONNECTED",
                ),
            )
        )

    page.emit(
        "console",
        SimpleNamespace(
            type="error",
            text="Failed to load resource: net::ERR_INTERNET_DISCONNECTED",
            location={"url": "http://test.local/l/ping", "lineNumber": 0},
        ),
    )

    collector.assert_clean()
    assert collector.events[-1].ignored_reason == (
        "browser-offline-resource-diagnostic"
    )


def test_offline_scope_accepts_an_exact_reload_ping_count():
    collector = BrowserFailureCollector()
    context = FakeContext()
    collector.monitor_context(context, label="Owner")
    page = context.new_page()

    with collector.expect_offline(_user(page), ping_count=2):
        for _ in range(2):
            page.emit(
                "requestfailed",
                SimpleNamespace(
                    method="HEAD",
                    url="http://test.local/l/ping",
                    failure="net::ERR_INTERNET_DISCONNECTED",
                ),
            )
            page.emit(
                "console",
                SimpleNamespace(
                    type="error",
                    text="Failed to load resource: net::ERR_INTERNET_DISCONNECTED",
                    location={"url": "http://test.local/l/ping", "lineNumber": 0},
                ),
            )

    collector.assert_clean()


def test_offline_scope_accepts_a_bounded_reload_ping_count():
    collector = BrowserFailureCollector()
    context = FakeContext()
    collector.monitor_context(context, label="Owner")
    page = context.new_page()

    with collector.expect_offline(
        _user(page),
        ping_count=2,
        max_ping_count=3,
    ):
        for _ in range(3):
            page.emit(
                "requestfailed",
                SimpleNamespace(
                    method="HEAD",
                    url="http://test.local/l/ping",
                    failure="net::ERR_INTERNET_DISCONNECTED",
                ),
            )
            page.emit(
                "console",
                SimpleNamespace(
                    type="error",
                    text="Failed to load resource: net::ERR_INTERNET_DISCONNECTED",
                    location={"url": "http://test.local/l/ping", "lineNumber": 0},
                ),
            )

    collector.assert_clean()


def test_offline_scope_rejects_ping_counts_above_the_bound():
    collector = BrowserFailureCollector()
    context = FakeContext()
    collector.monitor_context(context, label="Owner")
    page = context.new_page()

    with (
        pytest.raises(AssertionError, match="between 2 and 3 browser failure"),
        collector.expect_offline(
            _user(page),
            ping_count=2,
            max_ping_count=3,
        ),
    ):
        for _ in range(4):
            page.emit(
                "requestfailed",
                SimpleNamespace(
                    method="HEAD",
                    url="http://test.local/l/ping",
                    failure="net::ERR_INTERNET_DISCONNECTED",
                ),
            )
            page.emit(
                "console",
                SimpleNamespace(
                    type="error",
                    text=(
                        "Failed to load resource: "
                        "net::ERR_INTERNET_DISCONNECTED"
                    ),
                    location={
                        "url": "http://test.local/l/ping",
                        "lineNumber": 0,
                    },
                ),
            )


@pytest.mark.parametrize("count", [0, 2])
def test_bounded_scope_can_allow_an_optional_exact_failure(count):
    collector = BrowserFailureCollector()
    context = FakeContext()
    collector.monitor_context(context, label="Owner")
    page = context.new_page()

    with collector.expect(
        _user(page),
        kind="console",
        count=0,
        max_count=2,
        console_type="error",
        text_contains="status of 503",
        source_path="/notifications",
    ):
        for _ in range(count):
            page.emit(
                "console",
                SimpleNamespace(
                    type="error",
                    text="Failed to load resource: status of 503",
                    location={
                        "url": "http://test.local/notifications",
                        "lineNumber": 0,
                    },
                ),
            )

    collector.assert_clean()


def test_http_error_scope_matches_status_path_and_count():
    collector = BrowserFailureCollector()
    context = FakeContext()
    collector.monitor_context(context, label="Owner")
    page = context.new_page()

    with collector.expect_http_error(
        _user(page),
        status=422,
        path="http://test.local/poll?source=test",
        count=2,
    ):
        for reason in ("UNPROCESSABLE ENTITY", "Unprocessable Content"):
            page.emit(
                "console",
                SimpleNamespace(
                    type="error",
                    text=(
                        "Failed to load resource: the server responded with a "
                        f"status of 422 ({reason})"
                    ),
                    location={"url": "http://test.local/poll", "lineNumber": 0},
                ),
            )

    collector.assert_clean()


@pytest.mark.parametrize("count", [0, 1, 3])
def test_http_error_scope_supports_optional_console_reporting(count):
    collector = BrowserFailureCollector()
    context = FakeContext()
    collector.monitor_context(context, label="Owner")
    page = context.new_page()

    with collector.expect_http_error(
        _user(page),
        status=400,
        path="http://test.local/auth",
    ):
        for _ in range(count):
            page.emit("console", SimpleNamespace(
                type="error",
                text="Failed to load resource: the server responded with a status of 400 ()",
                location={"url": "http://test.local/auth", "lineNumber": 0},
            ))

    collector.assert_clean()


@pytest.mark.parametrize("status,path", [(403, "/auth"), (400, "/elsewhere")])
def test_optional_http_diagnostic_does_not_hide_other_errors(status, path):
    collector = BrowserFailureCollector()
    context = FakeContext()
    collector.monitor_context(context, label="Owner")
    page = context.new_page()
    with collector.expect_http_error(_user(page), status=400, path="/auth"):
        page.emit("console", SimpleNamespace(
            type="error",
            text=f"Failed to load resource: the server responded with a status of {status} ()",
            location={"url": f"http://test.local{path}", "lineNumber": 0},
        ))
    with pytest.raises(AssertionError, match="Unexpected browser failures"):
        collector.assert_clean()


@pytest.mark.parametrize("count", [0, 2])
def test_expected_scope_fails_when_failure_count_is_not_exact(count):
    collector = BrowserFailureCollector()
    context = FakeContext()
    collector.monitor_context(context, label="Owner")
    page = context.new_page()

    with (
        pytest.raises(AssertionError, match="Expected 1 browser failure"),
        collector.expect(_user(page), kind="pageerror", message="sentinel"),
    ):
        for _ in range(count):
            page.emit("pageerror", RuntimeError("sentinel"))

    collector.assert_clean()


def test_unexpected_events_report_request_and_page_details():
    collector = BrowserFailureCollector()
    context = FakeContext()
    collector.monitor_context(context, label="Owner")
    page = context.new_page("http://test.local/home")
    page.emit("pageerror", RuntimeError("unhandled sentinel"))

    with pytest.raises(AssertionError) as error:
        collector.assert_clean()

    assert "pageerror" in str(error.value)
    assert "http://test.local/home" in str(error.value)
    assert "unhandled sentinel" in str(error.value)


def test_navigation_cancellations_are_reported_but_do_not_fail_teardown():
    collector = BrowserFailureCollector()
    context = FakeContext()
    collector.monitor_context(context, label="Owner")
    page = context.new_page()
    page.emit(
        "requestfailed",
        SimpleNamespace(
            method="GET",
            url="http://test.local/activity",
            failure="net::ERR_ABORTED",
        ),
    )

    collector.assert_clean()
    assert collector.events[0].ignored_reason == "browser-navigation-cancellation"


@pytest.mark.parametrize("message", [
    "Transition was skipped",
    "Transition was aborted because of invalid state. ViewTransition opt-in disabled",
])
def test_view_transition_skips_are_reported_but_do_not_fail_teardown(message):
    collector = BrowserFailureCollector()
    context = FakeContext()
    collector.monitor_context(context, label="Owner")
    page = context.new_page()
    page.emit("pageerror", RuntimeError(message))

    collector.assert_clean()
    assert collector.events[0].ignored_reason == "browser-view-transition-skip"
    page.emit("pageerror", RuntimeError("Transition was aborted: duplicate view-transition-name"))
    with pytest.raises(AssertionError, match="Unexpected browser failures"):
        collector.assert_clean()


def test_diagnostic_report_preserves_expected_and_unexpected_events(tmp_path):
    collector = BrowserFailureCollector()
    context = FakeContext()
    collector.monitor_context(context, label="Owner")
    page = context.new_page()
    with collector.expect(_user(page), kind="pageerror", message="expected"):
        page.emit("pageerror", RuntimeError("expected"))
    page.emit("pageerror", RuntimeError("unexpected"))

    path = tmp_path / "browser-failures.json"
    write_diagnostic_report([collector.diagnostic_record("test_node")], path=path)
    payload = json.loads(path.read_text())

    assert payload["schema_version"] == 1
    assert payload["tests"][0]["nodeid"] == "test_node"
    assert [event["expected"] for event in payload["tests"][0]["events"]] == [
        True,
        False,
    ]


def test_reused_context_and_page_addresses_keep_listeners_and_distinct_records():
    collector = BrowserFailureCollector()
    seen_context_ids: set[int] = set()
    seen_page_ids: set[int] = set()
    iterations = 40

    for index in range(iterations):
        context = FakeContext()
        collector.monitor_context(context, label=f"User-{index}")
        page = context.new_page(f"http://test.local/page-{index}")
        seen_context_ids.add(id(context))
        seen_page_ids.add(id(page))
        url = f"http://test.local/api/{index}"
        page.emit(
            "response",
            SimpleNamespace(
                status=503,
                url=url,
                request=SimpleNamespace(method="GET"),
                headers={},
                text=lambda: "Unavailable",
            ),
        )
        page.emit(
            "console",
            SimpleNamespace(
                type="error",
                text="Failed to load resource: the server responded with a status of 503 ()",
                location={"url": url, "lineNumber": 0},
            ),
        )
        assert BrowserFailureCollector.for_page(page) is collector
        assert collector.matches_page(collector.events[-1], page)
        assert len(collector.events) == index + 1
        del page, context
        gc.collect()

    assert len(seen_context_ids) < iterations
    assert len(seen_page_ids) < iterations
    assert len({event.context_id for event in collector.events}) == iterations
    assert len({event.page_id for event in collector.events}) == iterations
    assert collector._contexts == {}
    assert collector._pages == set()
    assert collector._http_failures == {}
    assert _COLLECTORS_BY_CONTEXT_TOKEN == {}


def test_close_events_release_context_and_page_tracking_and_ignore_late_events():
    collector = BrowserFailureCollector()
    context = FakeContext()
    collector.monitor_context(context, label="Owner")
    page = context.new_page("http://test.local/home")
    url = "http://test.local/api/fail"
    page.emit(
        "response",
        SimpleNamespace(
            status=503,
            url=url,
            request=SimpleNamespace(method="GET"),
            headers={},
            text=lambda: "Unavailable",
        ),
    )
    page.emit(
        "console",
        SimpleNamespace(
            type="error",
            text="Failed to load resource: the server responded with a status of 503 ()",
            location={"url": url, "lineNumber": 0},
        ),
    )

    page.emit("close", page)
    context.listeners["close"](context)

    assert collector._pages == set()
    assert collector._http_failures == {}
    assert collector._contexts == {}
    assert BrowserFailureCollector.for_page(page) is None
    assert collector.matches_page(collector.events[0], page)

    # Late console event after close must not raise KeyError.
    page.emit(
        "console",
        SimpleNamespace(
            type="error",
            text="late after close",
            location={"url": url, "lineNumber": 0},
        ),
    )
    assert len(collector.events) == 1
