import re
from urllib.parse import urlsplit

from playwright.sync_api import expect

from lagniappe.core.definitions import General, Site, Specific
from testing.utility.network import expect_successful_response

from .combobox import Select
from .forms_common import SpinnerButtons


class PermissionsForm:
    """Form for managing user, group, and public permissions."""

    PAGE_SELECT = "[data-section='pages'] [data-role='permission-picker']"
    PAGE_SECTION = "[data-section='pages']"
    CATEGORY_SELECT = "[data-section='categories'] [data-role='permission-picker']"
    CATEGORY_SECTION = "[data-section='categories']"
    PROJECT_SELECT = "[data-section='projects'] [data-role='permission-picker']"
    PROJECT_SECTION = "[data-section='projects']"
    GROUP_SELECT = "[data-section='groups'] [data-role='permission-picker']"
    GROUP_SECTION = "[data-section='groups']"

    def __init__(self, user, group=None, form=None):
        self.form = (
            form if form is not None else user.locate(f"form[data-key='{group.key}']")
        )
        expect(self.form).to_be_visible()
        expect(self.form).to_have_attribute("initialized", "")
        expect(self.form).to_have_attribute("rendered", "")
        self.group = group
        self.user = user

    def _section_name(self, kind: str) -> str:
        return Specific.section(kind).value

    def section(self, kind):
        return f"[data-section='{self._section_name(kind)}']"

    def select(self, kind):
        return f"{self.section(kind)} [data-role='permission-picker']"

    def _is_entity_resource(self, resource) -> bool:
        entity = getattr(resource, "entity", None)
        return getattr(entity, "kind", None) in {"page", "category", "project", "group"}

    def specific_permission_rows(self, resource):
        return self.form.locator(f"{self.section(resource.entity.kind)} li")

    def specific_permission_row(self, resource):
        name = resource.definition.name
        return self.specific_permission_rows(resource).filter(
            has=self.user.page.locator(
                "[data-role='permission-name']",
                has_text=re.compile(rf"^{re.escape(name)}$"),
            )
        )

    def _option_input(self, resource, level):
        if isinstance(resource, (General, Site)):
            return self.form.locator(
                f"[data-section='{resource.value}'] input[value='{level.value}']"
            )
        if self._is_entity_resource(resource):
            return self.specific_permission_row(resource).locator(
                f"input[value='{level.value}']"
            )
        raise TypeError(f"Unsupported permission target: {resource!r}")

    def _option_label(self, resource, level):
        if isinstance(resource, (General, Site)):
            return self.form.locator(
                f"[data-section='{resource.value}'] label:has(input[value='{level.value}'])"
            )
        if self._is_entity_resource(resource):
            return self.specific_permission_row(resource).locator(
                f"label:has(input[value='{level.value}'])"
            )
        raise TypeError(f"Unsupported permission target: {resource!r}")

    def set(self, resource, level):
        if isinstance(resource, (General, Site)):
            self._option_label(resource, level).click()
            expect(self._option_input(resource, level)).to_be_checked()
        elif self._is_entity_resource(resource):
            kind = resource.entity.kind
            row = self.specific_permission_row(resource)
            if row.count() == 0:
                select = Select(self.form.locator(self.select(kind)))
                select.select_by_key(resource.key, query=resource.definition.name)
            expect(row).to_have_count(1)
            expect(row.locator("[data-role='permission-name']")).to_have_text(
                resource.definition.name
            )
            self._option_label(resource, level).click()
            expect(self._option_input(resource, level)).to_be_checked()
        else:
            raise TypeError(f"Unsupported permission target: {resource!r}")

    def remove(self, resource):
        if not self._is_entity_resource(resource):
            raise TypeError(f"Cannot remove non-entity permission target: {resource!r}")
        row = self.specific_permission_row(resource)
        expect(row).to_have_count(1)
        row.locator("button[data-role='remove-permission']").click()
        expect(row).to_have_count(0)

    def verify(self, resource, level):
        expect(self._option_input(resource, level)).to_be_checked()

    def submit(self):
        route = self.form.get_attribute("data-route") or "/group-permissions/"
        with expect_successful_response(
            self.user.page,
            method="PUT",
            path=urlsplit(route).path,
            entity_key=self.group.key if self.group is not None else None,
        ) as response_info:
            SpinnerButtons.UPDATE.click(self.form)
        assert SpinnerButtons.UPDATE_SUCCESS.successful(self.form)
        return response_info.value
