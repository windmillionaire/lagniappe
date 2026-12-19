import re
from uuid import uuid4

import pytest
from playwright.sync_api import expect

from lagniappe.core.entities import Entities
from testing.definitions import Categories, Pages, Submissions
from testing.definitions.page_definitions import PageDefinition
from testing.resources import Page
from testing.resources.category import Category

pytestmark = pytest.mark.e2e

SORTABLE_PAGES = (
    Pages.test_category_sort_zebra_page,
    Pages.test_category_sort_alpha_page,
    Pages.test_category_sort_mango_page,
)
SORTABLE_PAGE_NAMES = tuple(page.value.definition.name for page in SORTABLE_PAGES)
SORTABLE_PAGE_NAME_PATTERN = re.compile(
    rf"^(?:{'|'.join(re.escape(name) for name in SORTABLE_PAGE_NAMES)})$"
)


def _seed_sortable_pages(owner):
    category = Categories.test_create_page.get(owner)
    for page in SORTABLE_PAGES:
        page.get(owner)
    return category


def _visible_sortable_titles(user):
    titles = user.page.locator(
        f"{Category.VISIBLE_DATA_ROW} {Category.VISIBLE_NAME_CELL} "
        "a[data-role='title']"
    ).filter(has_text=SORTABLE_PAGE_NAME_PATTERN)
    expect(titles).to_have_count(len(SORTABLE_PAGE_NAMES))
    return titles


def _assert_visible_sortable_order(user, expected):
    expect(_visible_sortable_titles(user)).to_have_text(expected)


def _open_visibility_panel(user):
    toggle = user.locate(Category.TABLE_VISIBILITY_TOGGLE)
    expect(toggle).to_be_visible()
    toggle.click()
    panel = user.locate("[data-role='columns-popover']")
    expect(panel).to_be_visible()
    return panel


def _open_name_sort_panel(user):
    filter_button = user.locate(
        Category.COLUMN_FILTER_BUTTON.format(column="name"),
    )
    expect(filter_button).to_be_visible()
    filter_button.click()
    panel = user.locate(Category.TABLE_SORTING_PANEL)
    expect(panel.locator('input[type="radio"][name="name"]').first).to_be_visible()
    return panel


def _select_name_sort(user, direction):
    panel = _open_name_sort_panel(user)
    radio = panel.locator(f'input[type="radio"][name="name"][value="{direction}"]')
    expect(radio).to_be_visible()
    radio.check()
    if direction != "none":
        _assert_visible_sortable_order(
            user,
            {
                "asc": ["Alpha Page", "Mango Page", "Zebra Page"],
                "desc": ["Zebra Page", "Mango Page", "Alpha Page"],
            }[direction],
        )


def test_hiding_column_updates_visible_headers_and_cells(get_admin, get_user):
    user = get_admin()
    _seed_sortable_pages(user)
    category = user.go(Categories.test_create_page)

    panel = _open_visibility_panel(user)
    expect(panel.locator("input[type='checkbox'][name='image']")).to_be_visible()
    expect(panel.locator("input[type='checkbox'][name='name']")).to_be_visible()
    expect(panel.locator("input[type='checkbox'][name='form']")).to_be_visible()
    modified = panel.locator("input[type='checkbox'][name='modified']")
    description = panel.locator("input[type='checkbox'][name='description']")
    expect(modified).to_be_visible()
    expect(modified).to_be_checked()
    expect(description).to_be_visible()

    try:
        modified.set_checked(False)
        expect(
            user.locate(Category.COLUMN_HEADER.format(column="modified"))
        ).to_be_hidden()
        expect(
            user.page.locator(f"{Category.TABLE} td[data-column='modified']:visible"),
        ).to_have_count(0)

        description.set_checked(False)
        user.page.reload()
        category.initialize_view()

        expect(
            user.locate(Category.COLUMN_HEADER.format(column="modified"))
        ).to_be_hidden()
        expect(
            user.locate(Category.COLUMN_HEADER.format(column="description"))
        ).to_be_hidden()
        expect(
            user.page.locator(
                f"{Category.TABLE} td[data-column='description']:visible"
            ),
        ).to_have_count(0)

        panel = _open_visibility_panel(user)
        expect(panel.locator("input[type='checkbox'][name='modified']")).not_to_be_checked()
        expect(panel.locator("input[type='checkbox'][name='description']")).not_to_be_checked()
    finally:
        panel = user.locate("[data-role='columns-popover']")
        if not panel.is_visible():
            panel = _open_visibility_panel(user)
        panel.locator("input[type='checkbox'][name='modified']").set_checked(True)
        panel.locator("input[type='checkbox'][name='description']").set_checked(True)
        user.page.keyboard.press("Escape")


def test_visibility_panel_includes_category_form_columns(get_admin, get_user):
    user = get_admin()
    matching_page = Pages.test_category_filter_match_page.get(user)
    public_document_page = Pages.test_category_filter_public_document_page.get(user)
    user.go(Categories.test_category_filter_pages)

    panel = _open_visibility_panel(user)
    expect(
        panel.locator("input[type='checkbox'][name='category-filter-notes']")
    ).to_be_visible()
    expect(
        panel.locator("input[type='checkbox'][name='category-filter-score']")
    ).to_be_visible()
    expect(
        panel.locator("input[type='checkbox'][name='category-filter-flagged']")
    ).to_be_visible()
    expect(
        panel.locator("input[type='checkbox'][name='category-filter-decision']")
    ).to_be_visible()

    notes = panel.locator("input[type='checkbox'][name='category-filter-notes']")
    expect(notes).not_to_be_checked()
    notes.set_checked(True)

    expect(
        user.locate(
            Category.COLUMN_HEADER.format(column="category-filter-notes")
        )
    ).to_be_visible()
    expect(
        user.page.locator(
            f"{Category.TABLE} td[data-column='category-filter-notes']:visible"
        ).first
    ).to_be_visible()

    matching_row = user.page.locator(Category.VISIBLE_DATA_ROW).filter(
        has_text=matching_page.definition.name
    )
    public_row = user.page.locator(Category.VISIBLE_DATA_ROW).filter(
        has_text=public_document_page.definition.name
    )
    expect(
        matching_row.locator("td[data-column='category-filter-notes']")
    ).to_contain_text("Urgent permit packet")
    public_notes = public_row.locator("td[data-column='category-filter-notes']")
    expect(public_notes).to_have_text("")
    expect(public_notes).not_to_contain_text("False")

    image = panel.locator("input[type='checkbox'][name='image']")
    expect(image).to_be_visible()
    image.set_checked(True)

    filter_button = user.locate(
        Category.COLUMN_FILTER_BUTTON.format(column="image"),
    )
    expect(filter_button).to_be_visible()
    filter_button.click()

    sorting = user.locate(Category.TABLE_SORTING_PANEL)
    expect(
        sorting.locator('input[type="radio"][name="image"][value="with"]')
    ).to_be_visible()
    expect(
        sorting.locator('input[type="radio"][name="image"][value="without"]')
    ).to_be_visible()


def test_boolean_column_filter_clear_restores_rows(get_admin, get_user):
    user = get_admin()
    matching_page = Pages.test_category_filter_match_page.get(user)
    nonmatching_page = Pages.test_category_filter_nonmatch_page.get(user)
    user.go(Categories.test_category_filter_pages)

    visibility = _open_visibility_panel(user)
    flagged = visibility.locator(
        "input[type='checkbox'][name='category-filter-flagged']"
    )
    expect(flagged).to_be_visible()
    flagged.set_checked(True)
    user.locate(Category.TABLE_VISIBILITY_TOGGLE).click()
    expect(visibility).to_be_hidden()

    filter_button = user.locate(
        Category.COLUMN_FILTER_BUTTON.format(column="category-filter-flagged"),
    )
    expect(filter_button).to_be_visible()
    filter_button.click()

    sorting = user.locate(Category.TABLE_SORTING_PANEL)
    true_filter = sorting.locator(
        'input[type="radio"][name="category-filter-flagged"][value="true"]'
    )
    false_filter = sorting.locator(
        'input[type="radio"][name="category-filter-flagged"][value="false"]'
    )
    expect(true_filter).to_be_visible()
    expect(false_filter).to_be_visible()
    true_filter.check()

    matching_row = user.page.locator(Category.VISIBLE_DATA_ROW).filter(
        has_text=matching_page.definition.name
    )
    nonmatching_row = user.page.locator(Category.VISIBLE_DATA_ROW).filter(
        has_text=nonmatching_page.definition.name
    )
    expect(matching_row).to_be_visible()
    expect(nonmatching_row).to_be_hidden()

    false_filter.check()
    expect(matching_row).to_be_hidden()
    expect(nonmatching_row).to_be_visible()

    true_filter.check()
    expect(matching_row).to_be_visible()
    expect(nonmatching_row).to_be_hidden()

    sort_header = user.locate(
        Category.COLUMN_HEADER.format(column="category-filter-flagged")
    )
    expect(sort_header).to_have_attribute("data-sorting", "true")
    filter_button.click()

    expect(sort_header).to_have_attribute("data-sorting", "false")
    expect(matching_row).to_be_visible()
    expect(nonmatching_row).to_be_visible()


def test_phone_column_lexical_sort_orders_populated_phone_values(get_admin, get_user):
    user = get_admin()
    suffix = uuid4().hex[:8]
    early_phone = Page(
        user=user,
        definition=PageDefinition(
            name=f"Phone Early Page {suffix}",
            category=Categories.test_basic_inputs_submission,
            submission=Submissions.basic_inputs,
        ),
    ).create()
    early_phone.entity.submission = {
        **(early_phone.entity.submission or {}),
        "input-telkl12": "2025550101",
    }
    Entities.save(early_phone.entity)
    late_phone = Page(
        user=user,
        definition=PageDefinition(
            name=f"Phone Late Page {suffix}",
            category=Categories.test_basic_inputs_submission,
            submission=Submissions.basic_inputs,
        ),
    ).create()
    late_phone.entity.submission = {
        **(late_phone.entity.submission or {}),
        "input-telkl12": "9175550199",
    }
    Entities.save(late_phone.entity)
    without_phone = Page(
        user=user,
        definition=PageDefinition(
            name=f"Phone Missing Page {suffix}",
            category=Categories.test_basic_inputs_submission,
        ),
    ).create()
    user.go(Categories.test_basic_inputs_submission)

    visibility = _open_visibility_panel(user)
    phone = visibility.locator("input[type='checkbox'][name='input-telkl12']")
    expect(phone).to_be_visible()
    phone.set_checked(True)
    user.locate(Category.TABLE_VISIBILITY_TOGGLE).click()
    expect(visibility).to_be_hidden()

    filter_button = user.locate(
        Category.COLUMN_FILTER_BUTTON.format(column="input-telkl12"),
    )
    expect(filter_button).to_be_visible()
    filter_button.click()

    sorting = user.locate(Category.TABLE_SORTING_PANEL)
    none_sort = sorting.locator('input[type="radio"][name="input-telkl12"][value="none"]')
    asc_sort = sorting.locator('input[type="radio"][name="input-telkl12"][value="asc"]')
    desc_sort = sorting.locator('input[type="radio"][name="input-telkl12"][value="desc"]')
    expect(asc_sort).to_be_visible()
    expect(desc_sort).to_be_visible()

    seeded_pattern = re.compile(
        rf"^(?:{re.escape(early_phone.definition.name)}|"
        rf"{re.escape(late_phone.definition.name)}|"
        rf"{re.escape(without_phone.definition.name)})$"
    )
    seeded_titles = user.page.locator(
        f"{Category.VISIBLE_DATA_ROW} {Category.VISIBLE_NAME_CELL} a[data-role='title']"
    ).filter(has_text=seeded_pattern)
    blank_row = user.page.locator(Category.VISIBLE_DATA_ROW).filter(
        has_text=without_phone.definition.name
    )

    asc_sort.check()
    expect(seeded_titles).to_have_text(
        [
            early_phone.definition.name,
            late_phone.definition.name,
        ]
    )
    expect(blank_row).to_have_count(0)

    desc_sort.check()
    expect(seeded_titles).to_have_text(
        [
            late_phone.definition.name,
            early_phone.definition.name,
        ]
    )
    expect(blank_row).to_have_count(0)

    none_sort.click()
    expect(blank_row).to_be_visible()


def test_name_column_sort_ascending_reorders_rows(get_admin, get_user):
    user = get_admin()
    _seed_sortable_pages(user)
    category = user.go(Categories.test_create_page)

    _select_name_sort(user, "asc")

    alpha_row = user.page.locator(Category.VISIBLE_DATA_ROW).filter(
        has_text="Alpha Page"
    ).first
    expect(alpha_row).to_be_visible()
    alpha_row.locator("td[data-column='name'] a[data-role='title']").click()
    expect(user.locate("[lp-view][data-kind='page']")).to_have_attribute(
        "initialized", ""
    )

    user.page.go_back()
    category.initialize_view()

    _assert_visible_sortable_order(
        user, ["Alpha Page", "Mango Page", "Zebra Page"]
    )
    sort_header = user.locate(Category.COLUMN_HEADER.format(column="name"))
    expect(sort_header).to_have_attribute("data-sorting", "true")

    user.locate(Category.COLUMN_FILTER_BUTTON.format(column="name")).click()
    expect(sort_header).to_have_attribute("data-sorting", "false")


def test_name_column_sort_descending_reorders_rows(get_admin, get_user):
    user = get_admin()
    _seed_sortable_pages(user)
    user.go(Categories.test_create_page)

    initial_order = _visible_sortable_titles(user).all_inner_texts()

    _select_name_sort(user, "desc")

    filter_button = user.locate(
        Category.COLUMN_FILTER_BUTTON.format(column="name"),
    )
    expect(filter_button).to_be_visible()
    filter_button.click()

    expect(_visible_sortable_titles(user)).to_have_text(initial_order)


# @template table.html::table
def test_category_table_visibility_escape_returns_focus_and_syncs_aria_expanded(
    get_admin,
):
    user = get_admin()
    user.go(Categories.test_create_page)

    toggle = user.locate(Category.TABLE_VISIBILITY_TOGGLE)
    panel = user.locate("[data-role='columns-popover']")
    expect(toggle).to_be_visible()
    expect(toggle).to_have_attribute("aria-expanded", "false")

    toggle.click()
    expect(panel).to_be_visible()
    expect(toggle).to_have_attribute("aria-expanded", "true")

    user.page.keyboard.press("Escape")
    expect(panel).to_be_hidden()
    expect(toggle).to_have_attribute("aria-expanded", "false")
    expect(toggle).to_be_focused()

    toggle.click()
    expect(panel).to_be_visible()
    expect(toggle).to_have_attribute("aria-expanded", "true")

    user.locate(Category.CATEGORY_TITLE).click()
    expect(panel).to_be_hidden()
    expect(toggle).to_have_attribute("aria-expanded", "false")
