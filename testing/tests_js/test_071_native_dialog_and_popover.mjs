import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import test from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

registerHooks({
	load(url, context, nextLoad) {
		if (url.endsWith(".css")) {
			return { format: "module", source: "", shortCircuit: true };
		}
		return nextLoad(url, context);
	},
});

const replace = (t, target, key, value) => {
	const descriptor = Object.getOwnPropertyDescriptor(target, key);
	Object.defineProperty(target, key, {
		configurable: true,
		writable: true,
		value,
	});
	t.after(() => {
		if (descriptor) Object.defineProperty(target, key, descriptor);
		else delete target[key];
	});
};

test("test_native_dialog_safari_closedby_fallback_handles_backdrop_and_ignores_drags", async (t) => {
	createBrowser(t, {
		html: '<main><button id="open-btn" type="button">Open</button></main>',
	});

	// Simulate Safari where HTMLDialogElement.prototype.closedBy is not yet implemented.
	const dialogProto = HTMLDialogElement.prototype;
	const origClosedBy = Object.getOwnPropertyDescriptor(dialogProto, "closedBy");
	delete dialogProto.closedBy;
	t.after(() => {
		if (origClosedBy) {
			Object.defineProperty(dialogProto, "closedBy", origClosedBy);
		}
	});

	const { Modal } = await esmock.strict("../../src/script/shared/modal.ts", {
		"../../src/script/shared/transitions.ts": {
			withTransition: async (callback) => {
				callback();
				return true;
			},
		},
	});

	const trigger = document.querySelector("#open-btn");
	trigger.focus();

	const dialog = document.createElement("dialog");
	dialog.id = "modal";
	dialog.setAttribute("closedby", "any");
	dialog.innerHTML =
		'<div id="modal-content"><button id="close-btn" lp-control="close" type="button">Close</button></div>';
	dialog.getBoundingClientRect = () => ({
		left: 100,
		right: 400,
		top: 100,
		bottom: 300,
		width: 300,
		height: 200,
		x: 100,
		y: 100,
		toJSON() {},
	});

	let removeCalls = 0;
	const modal = new Modal({}, trigger);
	const origRemove = modal.remove.bind(modal);
	modal.remove = async () => {
		removeCalls += 1;
		return origRemove();
	};
	await modal.attach(dialog);
	assert.equal(dialog.open, true);

	// 1. Drag starting inside dialog and releasing outside backdrop must NOT dismiss.
	dialog.dispatchEvent(
		new PointerEvent("pointerdown", {
			bubbles: true,
			button: 0,
			clientX: 200,
			clientY: 200,
		}),
	);
	dialog.dispatchEvent(
		new PointerEvent("pointerup", {
			bubbles: true,
			button: 0,
			clientX: 10,
			clientY: 10,
		}),
	);
	assert.equal(dialog.open, true);
	assert.equal(removeCalls, 0);

	// 2. Click with both pointerdown and pointerup outside dialog rect dismisses via modal.remove().
	dialog.dispatchEvent(
		new PointerEvent("pointerdown", {
			bubbles: true,
			button: 0,
			clientX: 10,
			clientY: 10,
		}),
	);
	dialog.dispatchEvent(
		new PointerEvent("pointerup", {
			bubbles: true,
			button: 0,
			clientX: 12,
			clientY: 12,
		}),
	);
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(dialog.open, false);
	assert.equal(dialog.isConnected, false);
	assert.equal(removeCalls, 1);
	assert.equal(document.activeElement, trigger);

	// 3. closedby="closerequest" does NOT light-dismiss on backdrop click.
	const strictDialog = document.createElement("dialog");
	strictDialog.id = "modal";
	strictDialog.setAttribute("closedby", "closerequest");
	strictDialog.innerHTML =
		'<div id="modal-content"><button type="button" lp-control="close">Close</button></div>';
	strictDialog.getBoundingClientRect = dialog.getBoundingClientRect;
	const strictModal = new Modal({}, trigger);
	await strictModal.attach(strictDialog);
	strictDialog.dispatchEvent(
		new PointerEvent("pointerdown", {
			bubbles: true,
			button: 0,
			clientX: 5,
			clientY: 5,
		}),
	);
	strictDialog.dispatchEvent(
		new PointerEvent("pointerup", {
			bubbles: true,
			button: 0,
			clientX: 5,
			clientY: 5,
		}),
	);
	assert.equal(strictDialog.open, true);
	await strictModal.remove();
});

test("test_nested_popovers_and_modal_overlays_stack_and_escape_in_lifo_order", async (t) => {
	createBrowser(t, {
		html: `
			<main>
				<div data-role="add-popover" popover="auto">
					<span data-role="date-input-wrap">
						<input id="filter-date" type="date">
						<button id="date-trigger" type="button" aria-expanded="false">Pick</button>
					</span>
				</div>
				<dialog id="modal" closedby="any">
					<div id="modal-content">
						<div id="recipient-box"><input id="recipient-input" type="search"></div>
					</div>
				</dialog>
			</main>
		`,
	});
	class IntersectionObserver {
		observe() {}
		disconnect() {}
	}
	replace(t, globalThis, "IntersectionObserver", IntersectionObserver);
	replace(t, window, "IntersectionObserver", IntersectionObserver);
	replace(t, window, "matchMedia", () => ({ matches: false }));

	const floatingMock = {
		autoUpdate: (_ref, _panel, cb) => {
			cb();
			return () => {};
		},
		computePosition: async () => ({ x: 12, y: 24 }),
		flip: () => ({}),
		offset: () => ({}),
		shift: () => ({}),
	};
	const { DatePicker } = await esmock.strict(
		"../../src/script/elements/datePicker.ts",
		{
			"@floating-ui/dom": floatingMock,
			"../../src/script/generated/styles.mjs": {
				STYLES: {
					datePicker: {
						popover: "lp-dp-popover",
						wrap: "",
						trigger: "",
					},
				},
			},
			"../../src/script/shared/icons.ts": { setIcon() {} },
		},
	);
	const { Combobox } = await esmock.strict(
		"../../src/script/elements/combobox/combobox.ts",
		{
			"@floating-ui/dom": floatingMock,
			"../../src/script/generated/styles.mjs": {
				STYLES: { dropdown: { panel: "lp-popover-panel", option: {} } },
			},
		},
	);

	// 1. DatePicker opened inside an open FilterBar popover mounts inside it so
	// native popover="auto" nesting keeps the parent open and Escape closes LIFO.
	const parentPopover = document.querySelector("[data-role='add-popover']");
	parentPopover.showPopover();
	assert.equal(parentPopover.matches(":popover-open"), true);

	const dateInput = document.querySelector("#filter-date");
	const dateTrigger = document.querySelector("#date-trigger");
	const picker = new DatePicker(dateInput, dateTrigger);
	dateTrigger.click();
	assert.equal(picker.isOpen, true);

	const datePopover = document.querySelector(
		"[data-role='date-picker-popover']",
	);
	assert.ok(datePopover);
	assert.equal(datePopover.popover, "auto");
	assert.equal(
		datePopover.parentElement,
		parentPopover,
		"DatePicker mounts inside ancestor open popover",
	);
	assert.equal(datePopover.matches(":popover-open"), true);
	assert.equal(
		parentPopover.matches(":popover-open"),
		true,
		"Opening nested DatePicker keeps parent popover open",
	);

	// First Escape closes only DatePicker, leaving parentPopover open.
	document.dispatchEvent(
		new KeyboardEvent("keydown", {
			key: "Escape",
			bubbles: true,
			cancelable: true,
		}),
	);
	assert.equal(
		document.querySelector("[data-role='date-picker-popover']"),
		null,
	);
	assert.equal(parentPopover.matches(":popover-open"), true);

	// Second Escape closes parentPopover.
	document.dispatchEvent(
		new KeyboardEvent("keydown", {
			key: "Escape",
			bubbles: true,
			cancelable: true,
		}),
	);
	assert.equal(parentPopover.matches(":popover-open"), false);

	// 2. Combobox opened inside an open modal <dialog> mounts inside the <dialog>
	// (so it is not made inert by showModal) and Escape closes only the listbox.
	const dialog = document.querySelector("dialog#modal");
	dialog.showModal();
	assert.equal(dialog.open, true);

	const box = document.querySelector("#recipient-box");
	const combobox = new Combobox(box);
	combobox.selectOption = () => {};
	combobox.init();
	combobox.items = [{ id: "u-1", name: "Alice" }];
	combobox.updatePanel('<button role="option" data-index="0">Alice</button>');
	await combobox.showPanel();
	assert.equal(combobox.panel.popover, "manual");
	assert.equal(combobox.panel.matches(":popover-open"), true);
	assert.equal(
		combobox.panel.parentElement,
		dialog,
		"Combobox panel mounts inside open <dialog> so it stays interactive",
	);

	// Escape closes the manual combobox panel and prevents closing the modal <dialog>.
	document.dispatchEvent(
		new KeyboardEvent("keydown", {
			key: "Escape",
			bubbles: true,
			cancelable: true,
		}),
	);
	assert.equal(combobox.panelOpen, false);
	assert.equal(combobox.panel.matches(":popover-open"), false);
	assert.equal(dialog.open, true);

	combobox.destroy();
	dialog.close();
});

test("test_trigger_toggle_guard_prevents_light_dismiss_reopen_race", async (t) => {
	createBrowser(t, {
		html: `
			<main>
				<button id="dropdown-btn" type="button">Menu</button>
			</main>
		`,
	});
	class IntersectionObserver {
		observe() {}
		disconnect() {}
	}
	replace(t, globalThis, "IntersectionObserver", IntersectionObserver);
	replace(t, window, "IntersectionObserver", IntersectionObserver);
	replace(t, window, "matchMedia", () => ({ matches: false }));

	const { Dropdown } = await esmock.strict(
		"../../src/script/elements/combobox/dropdown.ts",
		{
			"@floating-ui/dom": {
				autoUpdate: (_ref, _panel, cb) => {
					cb();
					return () => {};
				},
				computePosition: async () => ({ x: 0, y: 0 }),
				flip: () => ({}),
				offset: () => ({}),
				shift: () => ({}),
			},
			"../../src/script/generated/styles.mjs": {
				STYLES: {
					dropdown: {
						panel: "lp-popover-panel",
						option: { action: "dropdown-option-action" },
						icon: "icon",
					},
				},
			},
			"../../src/script/shared/icons.ts": { setIcon() {} },
		},
	);

	const trigger = document.querySelector("#dropdown-btn");
	const dropdown = new Dropdown(trigger).init({
		items: [{ id: "a", name: "Item A" }],
		popupRole: "menu",
		optionRole: "menuitem",
		triggerRole: null,
	});

	// Open via normal pointer sequence.
	trigger.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
	trigger.dispatchEvent(new PointerEvent("pointerup", { bubbles: true }));
	trigger.dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await dropdown.panelReady;
	assert.equal(dropdown.panelOpen, true);
	assert.equal(dropdown.panel.popover, "auto");
	assert.equal(dropdown.panel.matches(":popover-open"), true);

	// Second click on the same trigger: pointerup light-dismisses before click runs;
	// trigger toggle guard must keep the dropdown closed instead of reopening it.
	trigger.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true }));
	trigger.dispatchEvent(new PointerEvent("pointerup", { bubbles: true }));
	assert.equal(dropdown.panelOpen, false);
	trigger.dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(
		dropdown.panelOpen,
		false,
		"Clicking trigger while open must stay closed after native light-dismiss",
	);
	assert.equal(dropdown.panel.matches(":popover-open"), false);

	dropdown.destroy();
});

test("test_nav_menu_popovertarget_toggles_and_syncs_aria_expanded", async (t) => {
	createBrowser(t, {
		html: `
			<!doctype html>
			<html>
			<head><meta name="mode" content="public"></head>
			<body>
			<nav class="main-nav">
				<div data-role="nav-menu">
					<button type="button"
						data-role="nav-menu-trigger"
						popovertarget="nav-menu-panel"
						aria-expanded="false">Menu</button>
					<div id="nav-menu-panel"
						data-role="nav-menu-panel"
						popover="auto"
						role="menu">
						<a href="/home" role="menuitem">Home</a>
						<a href="/tasks" role="menuitem">Tasks</a>
					</div>
				</div>
			</nav>
			<main></main>
			</body>
			</html>
		`,
	});
	window.__INITIALIZED__ = false;
	const { initialize } = await esmock.strict("../../src/script/main.ts", {
		"../../src/script/shared/analytics.ts": {
			analytics: { view() {} },
		},
		"../../src/script/shared/connectivity.ts": {
			connectivity: {
				hidden: false,
				online: true,
				snapshot: () => ({
					browser: "online",
					server: "unknown",
					visibility: "visible",
					controller: "uncontrolled",
				}),
				transition() {
					return false;
				},
				update() {
					return false;
				},
			},
		},
		"../../src/script/shared/upstreamUnavailable.ts": {
			installUpstreamUnavailableBanner() {},
		},
		"../../src/script/shared/user.ts": {
			updateUserData() {},
		},
		"../../src/script/viewRegistry.ts": {
			loadView: async () => null,
		},
	});
	initialize();

	const trigger = document.querySelector("[data-role='nav-menu-trigger']");
	const panel = document.querySelector("[data-role='nav-menu-panel']");
	const items = panel.querySelectorAll("[role='menuitem']");

	trigger.getBoundingClientRect = () => ({
		left: 352,
		right: 404,
		top: 12,
		bottom: 52,
		width: 52,
		height: 40,
		x: 352,
		y: 12,
		toJSON() {},
	});

	assert.equal(panel.matches(":popover-open"), false);
	assert.equal(trigger.getAttribute("aria-expanded"), "false");

	// Without CSS Anchor Positioning, beforetoggle positions synchronously before open/paint.
	let positionedDuringBeforeToggle = null;
	panel.addEventListener(
		"beforetoggle",
		() => {
			positionedDuringBeforeToggle = {
				left: panel.style.left,
				top: panel.style.top,
				openYet: panel.matches(":popover-open"),
			};
		},
		false,
	);

	// Declarative popovertarget opens panel and syncs aria-expanded.
	trigger.click();
	assert.deepEqual(positionedDuringBeforeToggle, {
		left: "352px",
		top: "60px",
		openYet: false,
	});
	assert.equal(panel.matches(":popover-open"), true);
	assert.equal(trigger.getAttribute("aria-expanded"), "true");

	// ArrowDown moves roving focus across menu items.
	document.dispatchEvent(
		new KeyboardEvent("keydown", {
			key: "ArrowDown",
			bubbles: true,
			cancelable: true,
		}),
	);
	assert.equal(document.activeElement, items[0]);
	document.dispatchEvent(
		new KeyboardEvent("keydown", {
			key: "ArrowDown",
			bubbles: true,
			cancelable: true,
		}),
	);
	assert.equal(document.activeElement, items[1]);

	// Escape closes popover and restores focus to the trigger.
	document.dispatchEvent(
		new KeyboardEvent("keydown", {
			key: "Escape",
			bubbles: true,
			cancelable: true,
		}),
	);
	assert.equal(panel.matches(":popover-open"), false);
	assert.equal(trigger.getAttribute("aria-expanded"), "false");
	assert.equal(document.activeElement, trigger);

	// When native CSS Anchor Positioning is supported, JS skips inline coordinates
	// so CSS `position-area` positions the popover before first paint.
	panel.style.left = "";
	panel.style.top = "";
	replace(t, globalThis, "CSS", {
		supports: (query) =>
			query === "position-area: block-end" || query === "anchor-name: --a",
	});
	trigger.click();
	assert.equal(panel.matches(":popover-open"), true);
	assert.equal(panel.style.left, "");
	assert.equal(panel.style.top, "");
});

test("test_modal_shell_builder_and_offline_modal_close_button_delegation", async (t) => {
	createBrowser(t, {
		html: '<main><button id="offline-trigger" type="button">Offline</button></main>',
	});

	const { createModalDialog } = await import(
		"../../src/script/shared/modalShell.ts"
	);
	const { OfflineModal } = await esmock.strict(
		"../../src/script/shared/modal.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: async (callback) => {
					callback();
					return true;
				},
			},
		},
	);

	// 1. ariaLabel suppresses default titleId/aria-labelledby and preserves section/header tags.
	const labelled = createModalDialog({
		title: "Form changes",
		ariaLabel: "Form changes",
		widthClass: "w-[min(48rem,calc(100vw-2rem))]",
		kind: "page",
		contentTag: "section",
		headerTag: "header",
		bodyClass: "space-y-4 p-4 sm:p-6",
	});
	assert.equal(labelled.modal.getAttribute("aria-label"), "Form changes");
	assert.equal(labelled.modal.getAttribute("aria-labelledby"), null);
	assert.equal(labelled.modal.dataset.kind, "page");
	assert.equal(labelled.titleEl.id, "");
	assert.equal(labelled.content.tagName, "SECTION");
	assert.equal(labelled.header.tagName, "HEADER");
	assert.equal(
		labelled.content.classList.contains("w-[min(48rem,calc(100vw-2rem))]"),
		true,
	);
	assert.equal(labelled.body.className, "space-y-4 p-4 sm:p-6");

	// 2. omitBody + contentHtml keeps <form> directly under #modal-content with custom titleId/titleClass/role.
	const bodyless = createModalDialog({
		title: "New message",
		titleId: "message-composer-title",
		titleClass: "text-xl font-bold text-base-dark",
		widthClass: "w-[min(32rem,calc(100vw-2rem))]",
		kind: "user",
		role: "message-composer",
		omitBody: true,
		contentHtml: '<form data-role="message-compose-form"></form>',
	});
	assert.equal(bodyless.body, null);
	assert.equal(bodyless.modal.dataset.role, "message-composer");
	assert.equal(
		bodyless.modal.getAttribute("aria-labelledby"),
		"message-composer-title",
	);
	assert.equal(bodyless.titleEl?.id, "message-composer-title");
	assert.equal(bodyless.titleEl?.classList.contains("text-xl"), true);
	assert.equal(
		bodyless.content?.querySelector(":scope > form")?.dataset.role,
		"message-compose-form",
	);

	// 3. OfflineModal relies on Modal._click delegation for [lp-control='close'] (no inline onclick).
	const trigger = document.querySelector("#offline-trigger");
	trigger.focus();
	const offline = new OfflineModal({}, trigger);
	await offline.attach();
	const dialog = document.querySelector("dialog#modal");
	assert.ok(dialog);
	const closeBtn = dialog.querySelector("button[lp-control='close']");
	assert.ok(closeBtn);
	assert.equal(closeBtn.onclick, null);
	closeBtn.click();
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(dialog.open, false);
	assert.equal(dialog.isConnected, false);
	assert.equal(document.activeElement, trigger);
});

test("test_entity_menu_collapses_dividers_and_dropdown_renders_native_hr", async (t) => {
	createBrowser(t, {
		html: `
			<div data-key="p1">
				<span lp-menu="title">
					<button type="button" data-role="menu-trigger">Menu</button>
					<span data-role="menu-items" hidden>
						<hr data-menu-divider hidden />
						<button type="button" data-menu-item>Rename</button>
						<hr data-menu-divider hidden />
						<hr data-menu-divider hidden />
						<button type="button" data-menu-item disabled>Hidden Action</button>
						<hr data-menu-divider hidden />
						<button type="button" data-menu-item>Share</button>
						<hr data-menu-divider hidden />
					</span>
				</span>
			</div>
		`,
	});

	const { EntityMenu } = await import(
		"../../src/script/elements/entityMenu.ts"
	);
	const { Dropdown } = await import(
		"../../src/script/elements/combobox/dropdown.ts"
	);

	const menu = new EntityMenu({});
	const container = document.querySelector("[lp-menu='title']");
	const items = menu._items(container);

	assert.equal(items.length, 2);
	assert.equal(items[0].dividerBefore, false);
	assert.equal(items[1].dividerBefore, true);

	const trigger = container.querySelector("[data-role='menu-trigger']");
	const dropdown = new Dropdown(trigger).init({
		items,
		popupRole: "menu",
		optionRole: "menuitem",
	});
	dropdown._renderOptions();
	const hrs = dropdown.panel.querySelectorAll("hr");
	const menuItems = dropdown.panel.querySelectorAll("[role='menuitem']");
	assert.equal(hrs.length, 1);
	assert.equal(hrs[0].getAttribute("aria-hidden"), "true");
	assert.equal(menuItems.length, 2);
	assert.equal(menuItems[0].dataset.index, "0");
	assert.equal(menuItems[1].dataset.index, "1");
	dropdown.destroy();
});
