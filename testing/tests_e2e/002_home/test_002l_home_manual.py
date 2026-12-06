"""Browser coverage for public manual pages linked from the home page."""

import pytest
from playwright.sync_api import expect

from testing.definitions import Users
from testing.resources import SitePage


# @template manual/content/quickstart.html::disclosure
# @template manual/content/quickstart.html::guide_item
@pytest.mark.e2e
@pytest.mark.parametrize('mobile', [False, True], ids=['desktop', 'mobile'])
def test_quickstart_orientation_disclosures(get_user, mobile):
    anonymous = get_user(Users.ANONYMOUS)
    anonymous.go(SitePage(url='/manual/quickstart'))
    anonymous.mobile = mobile
    content = anonymous.locate('[data-role="manual-content"]')
    expect(content.get_by_text('Documents save themselves', exact=True)).to_be_visible()
    expect(content.get_by_text('Forms wait for you', exact=True)).to_be_visible()
    for title in (
        'Common controls', 'Home', 'Pages', 'Tasks', 'Categories and index tables',
        'Projects', 'Forms and the form builder', 'Files', 'Search, users, and Admin',
    ):
        disclosure = content.locator('details').filter(
            has=anonymous.page.locator('summary').get_by_text(title, exact=True),
        )
        summary = disclosure.locator('summary')
        expect(disclosure).not_to_have_attribute('open', '')
        expect(disclosure.locator('p').first).not_to_be_visible()
        summary.click()
        expect(disclosure.locator('p').first).to_be_visible()
        assert anonymous.page.evaluate('document.documentElement.scrollWidth <= window.innerWidth + 1')
        summary.click()
        expect(disclosure.locator('p').first).not_to_be_visible()
