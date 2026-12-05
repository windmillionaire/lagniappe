"""End-to-end verification of the seeded Starter Workspace, AI Plan chips, Automation shortcut, and dismissal."""

from __future__ import annotations

import re

from playwright.sync_api import expect
import pytest

from lagniappe import CONFIG
from lagniappe.core.definitions import Fetch
from lagniappe.core.entities import Entities
from lagniappe.core.tools.database import site as site_database
from lagniappe.core.tools.database.core import DATA
from lagniappe.core.tools.site import starter_templates
from testing.definitions import SitePages, Users
from testing.utility.network import expect_successful_response

pytestmark = pytest.mark.e2e


def _cleanup_starter_seed() -> None:
    marker = site_database.starter_templates()
    if marker is not None:
        raw_entities = marker.get("entities") or []
        for entry in raw_entities:
            key = entry.get("key") if isinstance(entry, dict) else None
            if not key:
                continue
            entity = Entities.fetch_one(key, request=Fetch.direct())
            if entity is not None:
                if isinstance(entity, Entities.CATEGORY) and entity.form is not None:
                    form = entity.form
                    Entities.delete(entity)
                    if Entities.fetch_one(form.urlsafe_key, request=Fetch.direct()) is not None:
                        Entities.delete(form)
                else:
                    Entities.delete(entity)
        auto_key = marker.get("automation_key")
        if auto_key:
            automation = Entities.fetch_one(str(auto_key), request=Fetch.direct())
            if automation is not None:
                Entities.delete(automation)
        DATA.datastore.delete(site_database.key(starter_templates.STARTER_MARKER_ID))
        site_database.bump_fingerprint("home")


# @template home/starter.html::welcome
@pytest.mark.e2e_group("owner")
def test_starter_workspace_welcome_card_links_plan_prefill_automation_and_dismiss(
    get_user,
):
    owner = get_user(Users.OWNER)

    _cleanup_starter_seed()
    try:
        assert starter_templates.seed_fresh_install_starters(force=True) is True
        starter_templates.ensure_owner_starter_setup(owner.entity, force=True)

        owner.go(SitePages.HOME)
        card = owner.page.locator("[data-role='starter-welcome']")
        expect(card).to_be_visible()

        for slug, name in (
            ("movies", "Movies"),
            ("vehicles", "Vehicles"),
            ("vehicle-maintenance", "Vehicle Maintenance"),
            ("housecleaning", "Housecleaning"),
        ):
            expect(
                card.locator(
                    f"[data-role='starter-template-link'][data-slug='{slug}']",
                    has_text=name,
                )
            ).to_be_visible()

        if getattr(CONFIG, "AI_ENABLED", False):
            expect(card.locator("[data-role='starter-ai-suggestions']")).to_be_visible()
            expect(card.locator("[data-role='starter-manual-tip']")).to_have_count(0)
            plan_chip = card.locator(
                "[data-role='starter-plan-prompt']", has_text="Add my car"
            )
            expect(plan_chip).to_be_visible()
            plan_chip.click()

            plan_textarea = owner.page.locator(
                "[data-widget='CreateToolReport'] textarea[name='instructions']"
            )
            expect(plan_textarea).to_be_visible()
            expect(plan_textarea).to_have_value(
                "Add my car to Vehicles and set up recurring Vehicle Maintenance "
                "tasks for oil changes and registration: "
            )

            auto_btn = card.locator("[data-role='starter-open-automation']")
            expect(auto_btn).to_be_visible()
            expect(auto_btn).to_have_attribute("data-automation-key", re.compile(r".+"))
            automation_key = auto_btn.get_attribute("data-automation-key")
            auto_btn.click()

            automation_item = owner.page.locator(
                f"[data-role='automation-item'][data-automation-key='{automation_key}']"
            )
            expect(automation_item).to_have_count(1)
            capture = automation_item.locator("[data-role='automation-capture']")
            expect(capture).to_be_visible()
            expect(capture.locator("input, textarea").first).to_be_visible()
        else:
            expect(card.locator("[data-role='starter-ai-suggestions']")).to_have_count(0)
            expect(card.locator("[data-role='starter-plan-prompt']")).to_have_count(0)
            expect(card.locator("[data-role='starter-open-automation']")).to_have_count(0)
            manual_tip = card.locator("[data-role='starter-manual-tip']")
            expect(manual_tip).to_be_visible()
            expect(manual_tip).to_contain_text(
                "Open any category or project above to add your first page or task"
            )

        # Dismiss permanently hides the card across page reload.
        dismiss_btn = card.locator("[data-role='dismiss-starter-welcome']")
        with expect_successful_response(
            owner.page, method="POST", path="/l/starter-welcome/dismiss"
        ):
            dismiss_btn.click()
        expect(card).to_have_count(0)

        owner.page.reload()
        expect(owner.page.locator("[data-role='starter-welcome']")).to_have_count(0)
    finally:
        _cleanup_starter_seed()
