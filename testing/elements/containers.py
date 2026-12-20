import re
from urllib.parse import parse_qsl, urlsplit

from playwright.sync_api import expect

from testing.utility.network import expect_successful_response


LIST_LOAD_TIMEOUT = 15000


class List:
    def __init__(self, list):
        self.list = list

    @property
    def is_loaded(self):
        expect(self.list).to_be_attached()
        expect(self.list).to_have_attribute("loaded", "", timeout=LIST_LOAD_TIMEOUT)
        return True

    @property
    def is_visible(self):
        """Whether Playwright considers the list element visible right now (no wait)."""
        return self.list.is_visible()

    def new_item(self, name, flash=True):
        locator = f"li.flash:has-text('{name}')" if flash else f"li:has-text('{name}')"
        item = self.list.locator(locator)
        expect(item).to_be_visible()
        key = item.get_attribute("data-key")
        if key:
            return self.list.locator(f"li[data-key='{key}']")
        return item

    def new_ai_generated_item(self, flash=True):
        item = self.list.locator("li[ai-generated]")
        if flash:
            expect(item).to_contain_class("flash")
        expect(item).to_be_visible()
        return item

    def get_item(self, entity):
        assert entity.key, "Entity must have a key"

        return self.list.locator(f"li[lp-entity][data-key='{entity.key}']")

    def _click_pagination_control(self, control, visited):
        route = control.get_attribute("data-route")
        target = urlsplit(route)
        with expect_successful_response(
            self.list.page,
            method="GET",
            path=target.path,
            query=dict(parse_qsl(target.query)),
        ) as response:
            control.click()
        url = response.value.url
        assert url not in visited, f"Home pagination returned {url} twice"
        visited.add(url)
        # The response arrives before the widget replaces the outgoing controls.
        outgoing = self.list.locator(f'button[lp-control][data-route="{route}"]')
        expect(outgoing).not_to_be_attached()
        return url

    def find_item(self, entity):
        """Find a named row in a loaded Home list, following its pagination controls."""
        row = self.get_item(entity)
        previous_page = self.list.locator("button[lp-control='previous']")
        next_page = self.list.locator("button[lp-control='next']")
        visited = set()
        # Rewind to page 1 first if the list is currently on a later page.
        while not row.count() and previous_page.count():
            expect(
                previous_page, f"Missing a page containing {entity.name!r}"
            ).to_have_attribute("data-route", re.compile(r"\S+"))
            self._click_pagination_control(previous_page, visited)
        visited.clear()
        while not row.count():
            expect(
                next_page, f"Missing a page containing {entity.name!r}"
            ).to_have_attribute("data-route", re.compile(r"\S+"))
            self._click_pagination_control(next_page, visited)
        return row

    def expect_absent(self, entity):
        """Assert that an entity does not appear on any page of a loaded Home list."""
        row = self.get_item(entity)
        previous_page = self.list.locator("button[lp-control='previous']")
        next_page = self.list.locator("button[lp-control='next']")
        visited = set()
        expect(row).to_have_count(0)
        while previous_page.count():
            expect(previous_page).to_have_attribute("data-route", re.compile(r"\S+"))
            self._click_pagination_control(previous_page, visited)
            expect(row).to_have_count(0)
        visited.clear()
        while next_page.count():
            expect(next_page).to_have_attribute("data-route", re.compile(r"\S+"))
            self._click_pagination_control(next_page, visited)
            expect(row).to_have_count(0)

    def count(self):
        return self.list.count()
