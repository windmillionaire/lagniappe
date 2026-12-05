"""
Form-specific UI element helpers.

Provides helpers for form interactions including action buttons with dropdowns
and submit buttons with loading states.

Related Files:
    Templates (organized by feature):
        - lagniappe/web/templates/forms/: Form builder templates
        - lagniappe/web/templates/categories/: Category forms
        - lagniappe/web/templates/pages/: Page forms

    Scripts:
        - src/script/views/: View-specific JavaScript modules

Usage:
    # Select buttons open dropdowns for entity selection
    FormSelect.select(widget, form_entity)
    DateSelect.select(widget, due_date)

    # Submit, then assert the story's saved result or final feedback
    SpinnerButtons.CREATE.click(form)
"""

import re
from enum import Enum

from playwright.sync_api import expect

from .combobox import Select


class SelectButton:
    """
    Action buttons that open selection dropdowns.

    These buttons use data-action-type attributes and open combobox/select
    dropdowns for choosing related entities.

    Members:
        FORM_SELECT: Select a form to attach
        PROJECT_SELECT: Select a project
        DATE_SELECT: Open date picker
        USER_SELECT: Select a user
        FILE_SELECT: Select a file

    Usage:
        # Select an entity by name
        FormSelect.select(widget, form_entity)

        # Get the dropdown form for custom interaction
        date_form = DateSelect.form(widget)
    """

    CLEAR_BUTTON = "[data-role='clear']"
    CLEAR_ICON = "[data-icon='x']"

    _element = None
    _form = None

    def __init__(self, form):
        self._form = form
        self._element = form.locator(self.value)
        expect(self._element).to_be_visible()

    @property
    def button(self):
        return self._element

    def _is_direct_combobox(self):
        return self._element.locator("input[role='combobox']").count() > 0

    def _expect_selection_text(self, text):
        if self._is_direct_combobox():
            expect(self._element.locator("input[role='combobox']")).to_have_attribute(
                "placeholder", re.compile(re.escape(text))
            )
        else:
            expect(self._element).to_contain_text(text)

    def contains(self, resource):
        """
        Check if the select button contains the item.

        Args:
            element: Parent element containing the select button
            resource: Resource with .definition.name to check
        """
        self._expect_selection_text(resource.definition.name)
        return True

    def panel(self, fill=False):
        """
        Open the dropdown and return the combobox panel.

        Args:
            element: Parent element containing the select button
            fill: Value to fill the combobox input with
        """
        combobox = Select(self._element)
        if self._is_direct_combobox():
            combobox.open()
        else:
            self._element.click()
        if fill:
            combobox.fill(fill)
        return combobox.panel

    def select(self, item):
        """
        Search by name, then select the exact persisted entity.

        Args:
            element: Parent element containing the select button
            item: Entity with .definition.name to select
        """
        combobox = Select(self._element)
        combobox.select_by_key(self.selection_key(item), query=item.definition.name)

        self._expect_selection_text(item.definition.name)

    def select_by_key(self, item):
        """Open dropdown and select an item by its persisted entity key."""
        combobox = Select(self._element)
        combobox.select_by_key(self.selection_key(item))

        self._expect_selection_text(item.definition.name)

    @staticmethod
    def selection_key(item):
        return item.key

    def form(self):
        """
        Click button and return the opened dropdown form.

        Args:
            element: Parent element containing the select button

        Returns:
            Locator: The dropdown form element for custom interaction
        """
        self.button.click()

        form = self._form.locator(self.form_value)
        expect(form).to_be_visible()
        return form

    def clear(self):
        """
        Clear the selected item by clicking the Clear action button.

        When a select control has a value (preloaded or selected), it shows
        a clear button (data-role='clear') that removes the selection.

        Args:
            element: Parent element containing the select button

        See Also:
            src/script/elements/sectionToggle.ts: select button behavior
        """
        expect(self._element).to_be_visible()
        clear_button = self._element.locator(self.CLEAR_BUTTON)
        if clear_button.count() == 0:
            row = self._element.locator(
                "xpath=ancestor-or-self::*[@data-role='section-toggle-row'][1]"
            )
            if row.count() > 0 and row.locator(self.CLEAR_BUTTON).count() > 0:
                clear_button = row.locator(self.CLEAR_BUTTON)
            else:
                clear_button = self._element.locator(
                    "xpath=ancestor::*[.//*[@data-role='clear']][1]"
                ).locator(self.CLEAR_BUTTON)
        expect(clear_button).to_be_visible()
        clear_button.click()
        if self._is_direct_combobox():
            expect(Select(self._element).input).to_have_attribute(
                "data-values", "false"
            )
        else:
            expect(self._element).to_contain_text(self.default_text)


class FormSelect(SelectButton):
    value = '[data-role="form-select"]'
    default_text = "Form"


class ProjectSelect(SelectButton):
    value = '[data-role="project-select"]'
    default_text = "Project"


class DateSelect(SelectButton):
    value = '[data-action="schedule"]'
    default_text = "Schedule"
    form_value = '[data-role="date-form"]'


class UserSelect(SelectButton):
    value = '[data-role="user-select"]'
    default_text = "Assign"

    @staticmethod
    def selection_key(item):
        """Assignments select a User's personal Page, not its User record."""
        return item.entity.page.urlsafe_key


class FileSelect(SelectButton):
    value = '[data-role="file-select"]'
    form_value = '[data-role="file-form"]'
    default_text = "File"


class SpinnerButtons(Enum):
    """
    Submit buttons that show loading spinners during submission.

    These buttons change text and show a spinner icon while the form
    is being submitted. Callers assert the final result or feedback; the
    transient loading state can finish before the browser observes it.

    Members:
        CREATE: "Create" → "Creating..." with spinner
        UPLOAD: "Upload" → "Uploading..." with spinner
        UPDATE: "Update" → "Updating..." with spinner

    Usage:
        SpinnerButtons.CREATE.click(form)
    """

    CREATE = "button[type='submit']:has-text('Create')"
    UPLOAD = "button[type='submit']:has-text('Upload')"
    UPDATE = "button[type='submit']:has-text('Update')"
    UPDATE_SUCCESS = "button[type='submit']:has-text('Updated')"

    def click(self, element):
        """
        Click submit; the caller checks the operation's durable outcome.

        Args:
            element: Form or widget containing the submit button
        """
        submit_button = element.locator(self.value)
        expect(submit_button).to_be_visible()
        submit_button.click()

    def successful(self, element):
        """
        Verify the submit button reached its durable successful message.

        The check icon deliberately fades out, so it is not a stable
        post-response assertion for fast or long-running suites.

        Args:
            element: Form or widget containing the submit button
        """
        successful_button = element.locator(self.value)
        expect(successful_button).to_be_visible()
        return True
