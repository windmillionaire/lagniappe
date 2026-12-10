from dataclasses import dataclass
from enum import Enum

from playwright.sync_api import expect


class DueDateOptions(Enum):
    TODAY = "Today"

    def set(self, form):
        button = form.get_by_role("button", name=self.value)
        expect(button).to_be_visible()
        button.click()


@dataclass
class DueDateDefinition:
    option: DueDateOptions | None = None
    days_from_today: int | None = None
