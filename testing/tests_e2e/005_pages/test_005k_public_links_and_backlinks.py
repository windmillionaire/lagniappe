"""End-to-end coverage for public document link rewriting, private warnings, and page backlinks."""

import re
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from testing.definitions import Users
from testing.elements import SpinnerButtons, Tabs
from testing.resources import Page

pytestmark = pytest.mark.e2e


def _open_document_settings(user, page):
    _ = Tabs(user).document
    settings = user.locate(page.DOCUMENT_SETTINGS_FORM)
    if not settings.is_visible():
        user.locate(page.DOCUMENT_SETTINGS_TOGGLE).click()
    expect(settings).to_be_visible()
    return settings


# @template pages/document.html::document_settings
def test_public_document_rewrites_public_links_unwraps_private_and_warns(
    get_admin,
    browser,
    setup_test_server,
):
    owner = get_admin()
    suffix = uuid4().hex[:8]
    category = Entities.CATEGORY.create({"name": f"Public Links Cat {suffix}"})
    category.save()

    target_public = Entities.PAGE.create(
        {"name": f"Published Guide {suffix}", "model": category}
    )
    target_public.is_public = True
    target_public.save()
    target_public.properties.document.save(
        html="<p>Public target body marker.</p>",
        ydoc=None,
    )
    target_public.save()

    target_private = Entities.PAGE.create(
        {"name": f"Private Internal Notes {suffix}", "model": category}
    )
    target_private.save()

    host_entity = Entities.PAGE.create(
        {"name": f"Host Public Page {suffix}", "model": category}
    )
    host_entity.save()
    host_entity.properties.document.save(
        html=(
            f'<p>Read <a href="/pages/{target_public.urlsafe_key}">the published guide</a> '
            f'and keep <a href="/pages/{target_private.urlsafe_key}">internal roadmap</a> private.</p>'
        ),
        ydoc=None,
    )
    host_entity.save()

    host_page = Page(user=owner)
    host_page.entity = host_entity
    try:
        owner.go(host_page)
        settings = _open_document_settings(owner, host_page)
        settings.locator("input[value='public']").check()
        with owner.page.expect_response("**/visibility"):
            SpinnerButtons.UPDATE.click(settings)

        # Publishing settings warns non-blockingly about the private internal link.
        warning = settings.locator("[data-role='private-links-warning']")
        expect(warning).to_be_visible()
        expect(warning).to_contain_text("1 link in this document points to a private item")
        expect(warning).to_contain_text("internal roadmap")
        expect(
            warning.locator(f"a[href='/pages/{target_private.urlsafe_key}']")
        ).to_be_visible()

        public_link = settings.locator("a[href*='/public/']")
        expect(public_link).to_be_visible()
        public_url = public_link.evaluate("(el) => el.href")

        anonymous_context = browser.new_context()
        if setup_test_server.browser_cookies:
            anonymous_context.add_cookies(list(setup_test_server.browser_cookies))
        try:
            anonymous = anonymous_context.new_page()
            response = anonymous.goto(public_url)
            assert response is not None and response.status == 200

            content = anonymous.locator("#content")
            rewritten_link = content.get_by_role(
                "link", name="the published guide", exact=True
            )
            expect(rewritten_link).to_be_visible()
            expect(rewritten_link).to_have_attribute(
                "href",
                re.compile(rf"/pages/public/{re.escape(target_public.public_id)}$"),
            )
            assert target_public.urlsafe_key not in anonymous.content()

            # Private target text remains readable, but its <a> and internal key are stripped.
            expect(content).to_contain_text("internal roadmap")
            expect(
                content.get_by_role("link", name="internal roadmap", exact=True)
            ).to_have_count(0)
            assert target_private.urlsafe_key not in anonymous.content()

            # Clicking the rewritten link reaches the published target anonymously.
            with anonymous.expect_navigation():
                rewritten_link.click()
            expect(anonymous.locator("#content")).to_contain_text(
                "Public target body marker."
            )
        finally:
            anonymous_context.close()
    finally:
        for entity in (host_entity, target_private, target_public, category):
            saved = Entities.fetch_one(entity.key, request=Fetch.direct())
            if saved is not None:
                Entities.delete(saved)


# @template pages/info.html::info_form
def test_page_info_referenced_by_backlinks_filter_by_permission(
    get_admin,
    get_user,
):
    owner = get_admin()
    suffix = uuid4().hex[:8]
    category = Entities.CATEGORY.create({"name": f"Backlinks Cat {suffix}"})
    category.save()

    target_entity = Entities.PAGE.create(
        {"name": f"Core Spec {suffix}", "model": category}
    )
    target_entity.save()

    visible_ref = Entities.PAGE.create(
        {"name": f"Visible Overview {suffix}", "model": category}
    )
    visible_ref.linked_pages = [target_entity]
    visible_ref.save()

    hidden_ref = Entities.PAGE.create(
        {"name": f"Restricted Memo {suffix}", "model": category}
    )
    hidden_ref.properties.restricted_to.materialize(admin_only=True)
    hidden_ref.linked_pages = [target_entity]
    hidden_ref.save()

    try:
        # Admin sees both referencing pages in Info -> Referenced by.
        owner_page = Page(user=owner)
        owner_page.entity = target_entity
        owner.go(owner_page, query_params={"tab": "info"})
        owner_backlinks = Tabs(owner).info.locator("[data-role='referenced-by']")
        expect(owner_backlinks).to_be_visible()
        expect(owner_backlinks).to_contain_text(visible_ref.name)
        expect(owner_backlinks).to_contain_text(hidden_ref.name)

        # Non-admin viewer sees only the referencing page they have permission to view.
        viewer = get_user(Users.general_models_view_only)
        viewer_page = Page(user=viewer)
        viewer_page.entity = target_entity
        viewer.go(viewer_page, query_params={"tab": "info"})
        viewer_backlinks = Tabs(viewer).info.locator("[data-role='referenced-by']")
        expect(viewer_backlinks).to_be_visible()
        expect(viewer_backlinks).to_contain_text(visible_ref.name)
        expect(viewer_backlinks).not_to_contain_text(hidden_ref.name)
    finally:
        for entity in (hidden_ref, visible_ref, target_entity, category):
            saved = Entities.fetch_one(entity.key, request=Fetch.direct())
            if saved is not None:
                Entities.delete(saved)
