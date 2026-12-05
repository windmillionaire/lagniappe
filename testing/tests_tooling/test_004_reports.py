"""Repository report artifact path checks."""

from pathlib import Path
import sys
import types

import pytest

from testing.utility import (
    browser_review,
    error_tracking,
    test_reporting,
)
from testing.utility.artifacts import (
    BROWSER_REVIEWS_DIR,
    TEST_FAILURES_DIR,
    TEST_REPORTS_DIR,
)

pytestmark = pytest.mark.tooling


def test_test_artifacts_write_under_reports():
    assert Path("reports/test_failures") == TEST_FAILURES_DIR
    assert Path("reports/test_reports") == TEST_REPORTS_DIR
    assert Path("reports/browser_reviews") == BROWSER_REVIEWS_DIR
    assert error_tracking.FAILURES_DIR == TEST_FAILURES_DIR
    assert test_reporting.REPORTS_DIR == TEST_REPORTS_DIR


def test_failure_capture_does_not_mask_screenshot_errors(monkeypatch, tmp_path):
    class Page:
        def screenshot(self, **kwargs):
            raise TimeoutError("screenshot timed out")

        def content(self):
            return "<html><body>ordinary failure</body></html>"

    monkeypatch.setattr(error_tracking, "FAILURES_DIR", tmp_path)

    filename = error_tracking.capture_on_failure(Page(), "failed test")

    assert filename.parent == tmp_path
    assert not list(tmp_path.iterdir())


def test_test_results_writes_one_escaped_report(monkeypatch, tmp_path):
    monkeypatch.setattr(test_reporting, "REPORTS_DIR", tmp_path)
    results = test_reporting.TestResults("unsafe test/name")
    results.record("prompt <label>", "<script>alert('unsafe')</script>")

    report_path = Path(results.finalize())
    html = report_path.read_text(encoding="utf-8")

    assert report_path.parent == tmp_path
    assert report_path.name.startswith("unsafe_test_name_")
    assert "prompt &lt;label&gt;" in html
    assert "&lt;script&gt;alert(&#x27;unsafe&#x27;)&lt;/script&gt;" in html
    assert "<script>alert('unsafe')</script>" not in html
    assert results.finalize() is None
    assert list(tmp_path.iterdir()) == [report_path]


def test_browser_review_dir_is_timestamped_folder(tmp_path):
    review_dir = browser_review.create_review_dir(
        "Home First Load",
        timestamp="20260603_170000",
        root=tmp_path,
    )

    assert review_dir == tmp_path / "home-first-load_20260603_170000"
    assert (review_dir / "screenshots").is_dir()


def test_browser_review_html_is_curated_to_findings(tmp_path):
    report_dir = tmp_path / "home-review"
    screenshots_dir = report_dir / "screenshots"
    screenshots_dir.mkdir(parents=True)
    (screenshots_dir / "finding.png").write_bytes(b"not a real png")

    html = browser_review.render_report(
        {
            "title": "Homepage UX Review",
            "subtitle": "Primary action hierarchy",
            "summary": "The page is usable, but creation actions need clearer labels.",
            "findings": [
                {
                    "severity": "medium",
                    "title": "Icon-only create actions are hard to scan.",
                    "body": "The plus buttons read as detached controls.",
                    "suggestions": ["Add explicit tooltips or adjacent labels."],
                    "screenshots": [
                        {
                            "path": "screenshots/finding.png",
                            "caption": "The create button sits apart from its row label.",
                        }
                    ],
                }
            ],
        },
        report_dir,
    )

    assert "Homepage UX Review" in html
    assert "Medium" in html
    assert "screenshots/finding.png" in html
    assert "Add explicit tooltips" in html
    assert "Diagnostics" not in html


def test_browser_review_html_includes_diagnostics_only_when_present(tmp_path):
    html = browser_review.render_report(
        {
            "title": "Homepage UX Review",
            "findings": [],
            "diagnostics": [
                {
                    "title": "Console error",
                    "content": "error: failed to load module",
                }
            ],
        },
        tmp_path,
    )

    assert "Diagnostics" in html
    assert "Console error" in html
    assert "failed to load module" in html


@pytest.mark.parametrize(
    ("keep_failed", "exists_after_failure"),
    [(False, False), (True, True)],
)
def test_browser_review_capture_cleans_failed_folder(
    monkeypatch, tmp_path, keep_failed, exists_after_failure
):
    review_dir = tmp_path / "failed-review"
    monkeypatch.setenv("FLASK_ENV", "tooling-test")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "isolated-home")
    monkeypatch.setattr(
        browser_review,
        "SETTINGS",
        types.SimpleNamespace(test_config={"BASE_URL": "http://127.0.0.1:9876"}),
    )

    def fake_create_review_dir(name):
        (review_dir / "screenshots").mkdir(parents=True)
        return review_dir

    class FailingChromium:
        def launch(self, **kwargs):
            raise RuntimeError("chromium failed")

    class FakePlaywright:
        chromium = FailingChromium()

    class FakePlaywrightContext:
        def __enter__(self):
            return FakePlaywright()

        def __exit__(self, exc_type, exc, traceback):
            return False

    fake_sync_api = types.ModuleType("playwright.sync_api")
    fake_sync_api.sync_playwright = lambda: FakePlaywrightContext()
    attachments = []
    fake_testing = types.ModuleType("runner.testing")
    fake_testing.attach_browser_review = (
        lambda command: attachments.append(("attach", command)) or "attachment-1"
    )
    fake_testing.detach_browser_review = (
        lambda attachment_id: attachments.append(("detach", attachment_id))
    )

    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_sync_api)
    monkeypatch.setitem(sys.modules, "runner.testing", fake_testing)
    monkeypatch.setattr(browser_review, "create_review_dir", fake_create_review_dir)

    args = types.SimpleNamespace(
        name="failed-review",
        path="/",
        viewport=["desktop"],
        login_admin=False,
        wait_for=None,
        settle_ms=0,
        timeout=1,
        title=None,
        focus=None,
        keep_failed=keep_failed,
    )

    with pytest.raises(RuntimeError, match="chromium failed"):
        browser_review.capture_review(args)

    assert review_dir.exists() is exists_after_failure
    assert [event[0] for event in attachments] == ["attach", "detach"]


def test_browser_review_color_scheme_parsing_and_capture(monkeypatch, tmp_path):
    assert browser_review.parse_color_schemes("light") == ["light"]
    assert browser_review.parse_color_schemes("dark") == ["dark"]
    assert browser_review.parse_color_schemes("both") == ["light", "dark"]
    with pytest.raises(ValueError, match="Unknown color scheme"):
        browser_review.parse_color_schemes("sepia")

    parsed = browser_review.parse_args(
        ["capture", "--name", "home", "--color-scheme", "both"]
    )
    assert parsed.color_scheme == "both"
    assert parsed.viewport == ["desktop", "mobile"]

    review_dir = tmp_path / "dual-scheme-review"
    monkeypatch.setenv("FLASK_ENV", "tooling-test")
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "isolated-home")
    monkeypatch.setattr(
        browser_review,
        "SETTINGS",
        types.SimpleNamespace(test_config={"BASE_URL": "http://127.0.0.1:9876"}),
    )

    def fake_create_review_dir(name):
        (review_dir / "screenshots").mkdir(parents=True)
        return review_dir

    emulated_schemes = []
    screenshot_paths = []

    class FakePage:
        url = "http://127.0.0.1:9876/"

        def on(self, event, callback):
            return None

        def emulate_media(self, *, color_scheme=None):
            emulated_schemes.append(color_scheme)

        def set_viewport_size(self, viewport):
            return None

        def goto(self, url, **kwargs):
            return types.SimpleNamespace(status=200)

        def screenshot(self, *, path, full_page=False):
            screenshot_paths.append(Path(path).name)
            Path(path).write_bytes(b"png")

        def title(self):
            return "Home"

        def close(self):
            return None

    class FakeContext:
        def new_page(self):
            return FakePage()

        def close(self):
            return None

    class FakeBrowser:
        def new_context(self):
            return FakeContext()

        def close(self):
            return None

    class FakeChromium:
        def launch(self, **kwargs):
            return FakeBrowser()

    class FakePlaywright:
        chromium = FakeChromium()

    class FakePlaywrightContext:
        def __enter__(self):
            return FakePlaywright()

        def __exit__(self, exc_type, exc, traceback):
            return False

    fake_sync_api = types.ModuleType("playwright.sync_api")
    fake_sync_api.sync_playwright = lambda: FakePlaywrightContext()
    fake_testing = types.ModuleType("runner.testing")
    fake_testing.attach_browser_review = lambda command: "attachment-dual"
    fake_testing.detach_browser_review = lambda attachment_id: True

    monkeypatch.setitem(sys.modules, "playwright.sync_api", fake_sync_api)
    monkeypatch.setitem(sys.modules, "runner.testing", fake_testing)
    monkeypatch.setattr(browser_review, "create_review_dir", fake_create_review_dir)

    args = types.SimpleNamespace(
        name="home-dual",
        path="/",
        viewport=["desktop"],
        color_scheme="both",
        login_admin=False,
        wait_for=None,
        settle_ms=0,
        timeout=1,
        title=None,
        focus=None,
        keep_failed=False,
    )

    assert browser_review.capture_review(args) == 0
    assert emulated_schemes == ["light", "dark"]
    assert screenshot_paths == [
        "home-dual_desktop_light.png",
        "home-dual_desktop_dark.png",
    ]
    capture_meta = (review_dir / "capture.json").read_text(encoding="utf-8")
    assert '"color_schemes": [\n    "light",\n    "dark"\n  ]' in capture_meta
    assert '"color_scheme": "dark"' in capture_meta
