from enum import Enum

from playwright.sync_api import expect

UPLOAD_MENU = "[data-role='upload-menu']"
PHOTO_MENU_TRIGGER = "[data-photo-menu]:visible"


class UploadDropdown(Enum):
    REMOVE = "Remove"
    REPLACE = "Replace"
    GENERATE = "Generate"
    PASTE = "Paste"

    def select(self, container):
        menu = container.locator(UPLOAD_MENU)
        if menu.is_visible():
            button = menu.get_by_role("button", name=self.value)
            expect(button).to_be_visible()
            button.click()
            return
        page = container.page
        trigger = page.locator(PHOTO_MENU_TRIGGER).first
        expect(trigger).to_be_visible()
        trigger.click()
        menu = page.get_by_role("menu", name="Image actions")
        expect(menu).to_be_visible()
        action = self.name.lower()
        item = menu.locator(f"[data-photo-action='{action}']")
        expect(item).to_be_visible()
        item.click()
