from enum import Enum

from playwright.sync_api import expect

from testing.utility.local_time import local_date_plus_days_iso

from .due_date_definitions import (
    DueDateDefinition,
    DueDateOptions,
)


class DueDates(Enum):
    personal_task_due_today = DueDateDefinition(
        option=DueDateOptions.TODAY,
    )
    personal_task_due_in_four_days = DueDateDefinition(
        days_from_today=4,
    )

    def set(self, form):
        if self.value.days_from_today is not None:
            due_date = local_date_plus_days_iso(self.value.days_from_today)
            due_date_input = form.locator('[name="due-date"]')
            expect(due_date_input).to_be_visible()
            due_date_input.fill(due_date)

        if self.value.option:
            self.value.option.set(form)
