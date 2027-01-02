import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

test("test_section_toggle_renders_sibling_link_and_clear_buttons_without_nesting", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/pages/page-1",
		html: `
			<div class="wrapper">
				<button type="button"
				        data-action="select-form"
				        data-title="Attach Form"
				        data-kind="form"></button>
			</div>
		`,
	});

	const { SectionToggle } = await import(
		"../../src/script/elements/sectionToggle.ts"
	);
	const button = document.querySelector("button[data-action='select-form']");
	let cleared = 0;
	let toggled = 0;

	const parent = {
		button,
		action: "select-form",
		kind: "form",
		index: "form",
		active: true,
		open: false,
		details: {
			id: "form-123",
			kind: "form",
			name: "Monthly Apiary Hive Inspection Checklist",
		},
		clear() {
			cleared += 1;
			this.active = false;
			this.details = {};
			toggle.display();
		},
		toggleVisibility() {
			toggled += 1;
			this.open = !this.open;
			toggle.display();
		},
	};

	const toggle = new SectionToggle(parent, {});
	toggle.display();

	const row = button.parentElement;
	assert.equal(row?.dataset.role, "section-toggle-row");
	assert.equal(
		button.querySelectorAll("button, a").length,
		0,
		"Main section toggle button must never contain nested buttons or links",
	);
	assert.equal(
		button.title,
		"Monthly Apiary Hive Inspection Checklist",
		"Full entity name should be exposed in title tooltip",
	);
	assert.equal(button.getAttribute("aria-expanded"), "false");

	const openLink = row.querySelector(":scope > a[data-role='open-link']");
	assert.ok(openLink, "Active entity should render a sibling open-link");
	assert.equal(
		openLink.getAttribute("href"),
		"https://lagniappe.test/forms/form-123",
	);
	assert.equal(
		openLink.getAttribute("aria-label"),
		"Open Monthly Apiary Hive Inspection Checklist",
	);

	const clearBtn = row.querySelector(":scope > button[data-role='clear']");
	assert.ok(clearBtn, "Active toggle should render a sibling clear button");
	assert.equal(clearBtn.getAttribute("aria-label"), "Clear Attach Form");

	// Opening hides open-link and flips aria-expanded to true.
	button.click();
	assert.equal(toggled, 1);
	assert.equal(button.getAttribute("aria-expanded"), "true");
	assert.equal(row.querySelector(":scope > a[data-role='open-link']"), null);
	assert.equal(
		row
			.querySelector(":scope > button[data-role='clear']")
			?.getAttribute("aria-label"),
		"Close Attach Form",
	);

	// Clearing via sibling button removes active selection.
	row.querySelector(":scope > button[data-role='clear']").click();
	assert.equal(cleared, 1);
	assert.equal(button.title, "Attach Form");
});

test("test_facet_control_converts_button_to_direct_combobox_with_heading_actions", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/pages/page-1",
		html: `
			<div data-role="form-select" data-kind="form">
				<h3 class="select-heading"><span>Attached Form</span></h3>
				<button type="button"
				        lp-select
				        data-action="select-form"
				        data-index="form"
				        data-kind="form"
				        data-title="Attach Form"
				        data-placeholder="attach a form..."
				        data-preload='{"id":"form-123","kind":"form","name":"Inspection Checklist"}'></button>
			</div>
		`,
	});
	window.matchMedia = () => ({
		matches: false,
		addEventListener() {},
		removeEventListener() {},
	});
	const prevIO = globalThis.IntersectionObserver;
	const prevRO = globalThis.ResizeObserver;
	class StubObserver {
		observe() {}
		unobserve() {}
		disconnect() {}
	}
	globalThis.IntersectionObserver = StubObserver;
	globalThis.ResizeObserver = StubObserver;
	t.after(() => {
		globalThis.IntersectionObserver = prevIO;
		globalThis.ResizeObserver = prevRO;
	});

	const { SectionToggle } = await import(
		"../../src/script/elements/sectionToggle.ts"
	);
	const button = document.querySelector("button[data-action='select-form']");
	const control = SectionToggle.facet({}, button);
	control.init();

	try {
		const container = document.querySelector("[data-role='form-select']");
		const heading = container.querySelector(":scope > h3.select-heading");
		const input = container.querySelector("input[role='combobox']");
		assert.ok(input, "Button facet should upgrade to a direct combobox input");
		assert.equal(input.placeholder, "Inspection Checklist");

		const openLink = heading.querySelector(":scope > a[data-role='open-link']");
		assert.ok(openLink, "Open link should live in the heading row");
		assert.ok(openLink.classList.contains("form-field-action"));
		assert.equal(
			openLink.getAttribute("href"),
			"https://lagniappe.test/forms/form-123",
		);

		const clearBtn = heading.querySelector(
			":scope > button[data-role='clear']",
		);
		assert.ok(clearBtn, "Clear button should live in the heading row");
		assert.ok(clearBtn.classList.contains("form-field-action"));
		assert.equal(clearBtn.querySelector("[data-icon]")?.dataset.icon, "clear");

		clearBtn.click();
		assert.equal(
			heading.querySelector(":scope > a[data-role='open-link']"),
			null,
		);
		assert.equal(
			heading.querySelector(":scope > button[data-role='clear']"),
			null,
		);
		assert.equal(input.dataset.values, "false");
	} finally {
		control.destroy();
	}
});

test("test_facet_control_readonly_renders_multi_value_links_in_single_row", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/pages/page-1",
		html: `
			<div data-role="categories"
			     data-readonly="true"
			     lp-select
			     data-preload='[{"id":"cat-1","kind":"category","name":"Lagniappe"},{"id":"cat-2","kind":"category","name":"Why"}]'>
				<h3>Categories</h3>
				<input data-index="category" data-multiple="true" name="category">
			</div>
			<div data-role="form-select" data-kind="form">
				<h3>Attached Form</h3>
				<button type="button"
				        lp-select
				        data-readonly="true"
				        data-action="select-form"
				        data-index="form"
				        data-kind="form"
				        data-preload='{"id":"form-1","kind":"form","name":"Overview Form"}'></button>
			</div>
			<div data-role="empty-categories"
			     data-readonly="true"
			     lp-select
			     data-preload='[]'>
				<h3>Categories</h3>
				<input data-index="category" data-multiple="true" name="category">
			</div>
		`,
	});

	const { SectionToggle } = await import(
		"../../src/script/elements/sectionToggle.ts"
	);
	const { STYLES } = await import("../../src/script/generated/styles.mjs");

	const categoriesRoot = document.querySelector("[data-role='categories']");
	const categoriesControl = SectionToggle.facet(
		{ readonly: true },
		categoriesRoot,
	);
	categoriesControl.init();

	const categoryRows = categoriesRoot.querySelectorAll(".submission-outline");
	assert.equal(
		categoryRows.length,
		1,
		"Multi-value readonly categories should share one wrapped row instead of stacking touching rows",
	);
	const categoryRow = categoryRows[0];
	assert.equal(categoryRow.dataset.kind, "category");
	assert.ok(categoryRow.classList.contains("flex-wrap"));
	assert.ok(categoryRow.classList.contains("gap-1.5"));

	const chips = Array.from(categoryRow.children);
	assert.equal(chips.length, 2);
	assert.deepEqual(
		chips.map((chip) => chip.className),
		[STYLES.form.submission.chip, STYLES.form.submission.chip],
	);
	assert.deepEqual(
		chips.map((chip) => chip.querySelector("[data-icon]")?.dataset.icon),
		["category", "category"],
	);
	assert.deepEqual(
		chips.map((chip) => ({
			text: chip.querySelector("a")?.textContent,
			href: chip.querySelector("a")?.getAttribute("href"),
		})),
		[
			{ text: "Lagniappe", href: "https://lagniappe.test/categories/cat-1" },
			{ text: "Why", href: "https://lagniappe.test/categories/cat-2" },
		],
	);

	const formButton = document.querySelector(
		"button[data-action='select-form']",
	);
	const formControl = SectionToggle.facet({ readonly: true }, formButton);
	formControl.init();
	const formContainer = document.querySelector("[data-role='form-select']");
	const formRows = formContainer.querySelectorAll(".submission-outline");
	assert.equal(formRows.length, 1);
	assert.equal(formRows[0].classList.contains("flex-wrap"), false);
	assert.equal(
		formRows[0].querySelector("a")?.getAttribute("href"),
		"https://lagniappe.test/forms/form-1",
	);

	const emptyRoot = document.querySelector("[data-role='empty-categories']");
	const emptyControl = SectionToggle.facet({ readonly: true }, emptyRoot);
	emptyControl.init();
	assert.equal(emptyRoot.querySelector("p")?.textContent, "None");
});

test("test_search_results_facets_sync_aria_pressed_on_toggle_and_reset", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/l/search?q=hive&kind=page",
		html: `
			<div lp-view data-kind="results">
				<div data-role="search-summary">4 results for “hive”</div>
				<div data-role="facets" data-has-selection="false">
					<button type="button" data-role="reset" data-selected="true" aria-pressed="true" aria-label="Clear filters" title="Show all results">All <span>10</span></button>
					<button type="button" data-role="attribute" data-kind="page" data-selected="false" aria-pressed="false">Pages</button>
					<button type="button" data-role="attribute" data-kind="task" data-selected="false" aria-pressed="false">Tasks</button>
				</div>
				<div data-role="results"></div>
			</div>
		`,
	});
	window.matchMedia = () => ({
		matches: false,
		addEventListener() {},
		removeEventListener() {},
	});
	const prevIO = globalThis.IntersectionObserver;
	const prevRO = globalThis.ResizeObserver;
	class StubObserver {
		observe() {}
		unobserve() {}
		disconnect() {}
	}
	globalThis.IntersectionObserver = StubObserver;
	globalThis.ResizeObserver = StubObserver;
	t.after(() => {
		globalThis.IntersectionObserver = prevIO;
		globalThis.ResizeObserver = prevRO;
	});

	class ShellViewStub {
		async init() {}
	}
	const { default: Results } = await esmock.strict(
		"../../src/script/views/results.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					async get(url) {
						const summary = url.includes("kind=")
							? "9 results for “hive”"
							: "10 results for “hive”";
						return {
							ok: true,
							html: new DOMParser().parseFromString(
								`<div data-role="search-summary">${summary}</div><div data-role="results"></div>`,
								"text/html",
							),
						};
					},
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: (cb) => cb(),
			},
			"../../src/script/views/base/shell.ts": { default: ShellViewStub },
		},
	);

	const view = new Results();
	await view.init();

	const pageBtn = document.querySelector(
		"[data-role='attribute'][data-kind='page']",
	);
	const taskBtn = document.querySelector(
		"[data-role='attribute'][data-kind='task']",
	);
	const resetBtn = document.querySelector("[data-role='reset']");

	assert.equal(pageBtn.getAttribute("aria-pressed"), "true");
	assert.equal(taskBtn.getAttribute("aria-pressed"), "false");
	assert.equal(resetBtn.dataset.selected, "false");
	assert.equal(resetBtn.getAttribute("aria-pressed"), "false");

	await view.handleFacetClick(new MouseEvent("click"), taskBtn);
	assert.equal(taskBtn.getAttribute("aria-pressed"), "true");
	assert.equal(taskBtn.dataset.selected, "true");
	assert.equal(
		document.querySelector("[data-role='search-summary']").textContent,
		"9 results for “hive”",
	);

	await view.handleResetClick(new MouseEvent("click"));
	assert.equal(pageBtn.getAttribute("aria-pressed"), "false");
	assert.equal(taskBtn.getAttribute("aria-pressed"), "false");
	assert.equal(resetBtn.dataset.selected, "true");
	assert.equal(resetBtn.getAttribute("aria-pressed"), "true");
	assert.equal(
		document.querySelector("[data-role='search-summary']").textContent,
		"10 results for “hive”",
	);
	assert.equal(resetBtn.getAttribute("aria-label"), "Clear filters");
});

test("test_task_chips_tray_toggle_and_apply_update_preserves_open_form", async (t) => {
	createBrowser(t);
	const { setTaskTrayOpen, applyTaskChipUpdate } = await esmock.strict(
		"../../src/script/widgets/taskChips.ts",
		{
			"../../src/script/elements/combobox/facets.ts": {
				FacetsBox: class {},
				isFacetOption: () => false,
			},
			"../../src/script/elements/dueDate.ts": {
				DueDate: class {
					init() {}
				},
			},
			"../../src/script/elements/formatting.ts": { formatting: {} },
			"../../src/script/elements/taskUpload.ts": { TaskUpload: class {} },
			"../../src/script/shared/index.ts": { request: {} },
			"../../src/script/shared/transitions.ts": {
				withTransition: (cb) => cb(),
			},
		},
	);

	document.body.innerHTML = `
		<li id="task-1" data-open="TaskForm" data-name="Before">
			<div lp-nav data-nav="task-1">
				<span data-role="title">Before</span>
				<button data-role="save-toggle" data-saved="false" data-visible="true"></button>
				<button data-role="chip-tray-toggle" data-active="false" aria-expanded="false">
					<span class="icon" data-icon="plus"></span>
				</button>
				<button data-role="chip-close" data-visible="false"></button>
				<div data-role="task-chips" data-tray-open="false"></div>
			</div>
			<form data-widget="TaskForm"><input name="notes" value="unsaved draft"></form>
		</li>
	`;

	const row = document.getElementById("task-1");
	setTaskTrayOpen(row, true);
	const chips = row.querySelector("[data-role='task-chips']");
	const toggle = row.querySelector("[data-role='chip-tray-toggle']");
	assert.equal(chips.dataset.trayOpen, "true");
	assert.equal(toggle.getAttribute("aria-expanded"), "true");
	assert.equal(toggle.querySelector(".icon").dataset.icon, "minus");

	const formNode = row.querySelector("[data-widget='TaskForm']");
	const inputNode = formNode.querySelector("input[name='notes']");
	let reconciledWith = null;
	const task = {
		name: "task-1",
		elt: row,
		widgets: { TaskForm: { name: "TaskForm", unsavedState: true } },
		active: { name: "TaskForm" },
		activeWidget: { name: "TaskForm" },
		nav: {
			reconcile(widget, name) {
				reconciledWith = [widget, name];
			},
		},
		_replaceNav(update) {
			const nextNav = update.querySelector("[lp-nav]");
			row.querySelector("[lp-nav]").replaceWith(nextNav);
		},
	};

	const responseHtml = new DOMParser().parseFromString(
		`<li id="task-1" data-name="After">
			<div lp-nav data-nav="task-1">
				<span data-role="title">After</span>
				<button data-role="save-toggle" data-saved="true" data-visible="false"></button>
				<button data-role="chip-tray-toggle" data-active="false" aria-expanded="false">
					<span class="icon" data-icon="plus"></span>
				</button>
				<button data-role="chip-close" data-visible="false"></button>
				<div data-role="task-chips" data-tray-open="false"></div>
			</div>
			<form data-widget="TaskForm"><input name="notes" value="server value"></form>
		</li>`,
		"text/html",
	);

	await applyTaskChipUpdate(
		task,
		{ ok: true, html: responseHtml },
		{
			chipField: "name",
		},
	);

	assert.equal(row.querySelector("[data-role='title']").textContent, "After");
	assert.equal(
		row.querySelector("[data-role='task-chips']").dataset.trayOpen,
		"true",
	);
	assert.equal(
		row.querySelector("[data-role='chip-tray-toggle'] .icon").dataset.icon,
		"minus",
	);
	assert.equal(
		row.querySelector("[data-widget='TaskForm']"),
		formNode,
		"Non-form chip update must keep the open TaskForm DOM intact",
	);
	assert.equal(inputNode.value, "unsaved draft");
	assert.equal(
		row.querySelector("[data-role='save-toggle']").dataset.visible,
		"true",
	);
	assert.deepEqual(reconciledWith, ["TaskForm", "task-1"]);
});

test("test_date_picker_popover_calendar_and_selection", async (t) => {
	createBrowser(t);
	const { buildCalendarMonth, enhanceDateInput } = await esmock.strict(
		"../../src/script/elements/datePicker.ts",
		{
			"@floating-ui/dom": {
				autoUpdate: (_ref, _floating, cb) => {
					cb();
					return () => {};
				},
				computePosition: async () => ({ x: 120, y: 240 }),
				flip: () => ({}),
				offset: () => ({}),
				shift: () => ({}),
			},
		},
	);

	// Feb 2026 starts on Sunday (0) and has 28 days -> exact 28 cells (4 rows).
	const feb2026 = buildCalendarMonth(2026, 1);
	assert.equal(feb2026.length, 28);
	assert.equal(feb2026[0].iso, "2026-02-01");
	assert.equal(feb2026[27].iso, "2026-02-28");

	const input = document.createElement("input");
	input.type = "date";
	input.value = "2026-02-10";
	const wrap = enhanceDateInput(input);
	document.body.appendChild(wrap);

	const trigger = wrap.querySelector("[data-role='date-picker-trigger']");
	let inputEvents = 0;
	let changeEvents = 0;
	input.addEventListener("input", () => {
		inputEvents += 1;
	});
	input.addEventListener("change", () => {
		changeEvents += 1;
	});

	trigger.click();
	const popover = document.querySelector("[data-role='date-picker-popover']");
	assert.ok(popover, "Clicking trigger opens the calendar popover");
	assert.equal(trigger.getAttribute("aria-expanded"), "true");
	assert.equal(
		popover.querySelectorAll("select").length,
		0,
		"DatePicker uses custom month/year grids instead of native select elements",
	);

	// Switch to custom month grid and pick March, then year grid and pick 2027.
	const monthToggle = popover.querySelector("[data-role='dp-month-btn']");
	monthToggle.focus();
	monthToggle.click();
	assert.equal(
		popover.contains(document.activeElement),
		true,
		"Switching to month grid retains keyboard focus inside popover",
	);
	const marchBtn = popover.querySelector(
		"[data-role='dp-month-grid'] button[data-month='2']",
	);
	assert.ok(marchBtn);
	marchBtn.click();
	assert.equal(
		popover.contains(document.activeElement),
		true,
		"Picking a month restores focus into the days grid",
	);
	assert.ok(popover.querySelector("button[data-date='2026-03-15']"));

	const nextBtn = popover.querySelector("[data-role='dp-next']");
	nextBtn.focus();
	nextBtn.click();
	assert.equal(
		document.activeElement?.dataset.role,
		"dp-next",
		"Stepping month keeps keyboard focus on Next button",
	);
	popover.querySelector("[data-role='dp-prev']").click();

	popover.querySelector("[data-role='dp-year-btn']").click();
	assert.equal(
		popover.contains(document.activeElement),
		true,
		"Switching to year grid retains keyboard focus inside popover",
	);
	const y2027 = popover.querySelector(
		"[data-role='dp-year-grid'] button[data-year='2027']",
	);
	assert.ok(y2027);
	y2027.click();
	assert.equal(
		popover.contains(document.activeElement),
		true,
		"Picking a year restores focus into the days grid",
	);
	const dayBtn = popover.querySelector("button[data-date='2027-03-18']");
	assert.ok(dayBtn);
	dayBtn.click();

	assert.equal(input.value, "2027-03-18");
	assert.equal(inputEvents, 1);
	assert.equal(changeEvents, 1);
	assert.equal(
		document.querySelector("[data-role='date-picker-popover']"),
		null,
		"Selecting a date closes the popover",
	);
	assert.equal(trigger.getAttribute("aria-expanded"), "false");

	// Reopen and clear via footer Clear button.
	trigger.click();
	const clearBtn = document.querySelector("[data-role='dp-clear']");
	assert.ok(clearBtn);
	clearBtn.click();
	assert.equal(input.value, "");
	assert.equal(inputEvents, 2);
	assert.equal(changeEvents, 2);

	// Reopen and close via Escape.
	trigger.click();
	assert.ok(document.querySelector("[data-role='date-picker-popover']"));
	document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
	assert.equal(
		document.querySelector("[data-role='date-picker-popover']"),
		null,
	);
});

test("test_date_picker_enforces_min_max_bounds_and_clamps_keyboard_navigation", async (t) => {
	createBrowser(t);
	const { enhanceDateInput } = await esmock.strict(
		"../../src/script/elements/datePicker.ts",
		{
			"@floating-ui/dom": {
				autoUpdate: (_ref, _floating, cb) => {
					cb();
					return () => {};
				},
				computePosition: async () => ({ x: 100, y: 200 }),
				flip: () => ({}),
				offset: () => ({}),
				shift: () => ({}),
			},
		},
	);

	const input = document.createElement("input");
	input.type = "date";
	input.min = "2028-04-10";
	input.max = "2028-06-20";
	const wrap = enhanceDateInput(input);
	document.body.appendChild(wrap);
	const trigger = wrap.querySelector("[data-role='date-picker-trigger']");

	// Empty input when today is outside [min, max] opens clamped to min's month.
	trigger.click();
	const popover = document.querySelector("[data-role='date-picker-popover']");
	assert.ok(popover);
	assert.match(
		popover.querySelector("[data-role='dp-month-btn']").textContent,
		/^April/,
	);
	assert.match(
		popover.querySelector("[data-role='dp-year-btn']").textContent,
		/^2028/,
	);
	assert.equal(document.activeElement?.dataset.date, "2028-04-10");

	// Previous month button and out-of-range days + Today are aria-disabled and ignore clicks.
	const prevBtn = popover.querySelector("[data-role='dp-prev']");
	assert.equal(prevBtn.getAttribute("aria-disabled"), "true");
	prevBtn.click();
	assert.match(
		popover.querySelector("[data-role='dp-month-btn']").textContent,
		/^April/,
	);

	const outOfRangeDay = popover.querySelector("button[data-date='2028-04-09']");
	assert.equal(outOfRangeDay.getAttribute("aria-disabled"), "true");
	outOfRangeDay.click();
	assert.equal(input.value, "");
	assert.ok(document.querySelector("[data-role='date-picker-popover']"));

	const todayBtn = popover.querySelector("[data-role='dp-today']");
	assert.equal(todayBtn.getAttribute("aria-disabled"), "true");
	todayBtn.click();
	assert.equal(input.value, "");

	// ArrowLeft at min boundary clamps to min instead of stepping out of range.
	const minDay = popover.querySelector("button[data-date='2028-04-10']");
	minDay.focus();
	minDay.dispatchEvent(
		new KeyboardEvent("keydown", { key: "ArrowLeft", bubbles: true }),
	);
	assert.equal(document.activeElement?.dataset.date, "2028-04-10");

	// PageDown from 2028-04-25 twice clamps at max (2028-06-20) and disables Next.
	const april25 = popover.querySelector("button[data-date='2028-04-25']");
	april25.focus();
	april25.dispatchEvent(
		new KeyboardEvent("keydown", { key: "PageDown", bubbles: true }),
	);
	assert.equal(document.activeElement?.dataset.date, "2028-05-25");
	document.activeElement.dispatchEvent(
		new KeyboardEvent("keydown", { key: "PageDown", bubbles: true }),
	);
	assert.equal(document.activeElement?.dataset.date, "2028-06-20");
	assert.equal(
		popover
			.querySelector("[data-role='dp-next']")
			.getAttribute("aria-disabled"),
		"true",
	);
	assert.equal(
		popover
			.querySelector("button[data-date='2028-06-21']")
			.getAttribute("aria-disabled"),
		"true",
	);

	// Month and year grids disable out-of-range periods and ignore clicks on them.
	popover.querySelector("[data-role='dp-month-btn']").click();
	const marchBtn = popover.querySelector(
		"[data-role='dp-month-grid'] button[data-month='2']",
	);
	const mayBtn = popover.querySelector(
		"[data-role='dp-month-grid'] button[data-month='4']",
	);
	assert.equal(marchBtn.getAttribute("aria-disabled"), "true");
	assert.equal(mayBtn.getAttribute("aria-disabled"), null);
	marchBtn.click();
	assert.ok(
		popover.querySelector("[data-role='dp-month-grid']"),
		"clicking disabled month does not leave month grid",
	);

	popover.querySelector("[data-role='dp-year-btn']").click();
	const y2029 = popover.querySelector(
		"[data-role='dp-year-grid'] button[data-year='2029']",
	);
	const y2028 = popover.querySelector(
		"[data-role='dp-year-grid'] button[data-year='2028']",
	);
	assert.equal(y2029.getAttribute("aria-disabled"), "true");
	assert.equal(y2028.getAttribute("aria-disabled"), null);
	y2029.click();
	assert.ok(popover.querySelector("[data-role='dp-year-grid']"));
	y2028.click();

	// Selecting an in-range date succeeds, and Clear remains usable.
	popover.querySelector("button[data-date='2028-06-15']").click();
	assert.equal(input.value, "2028-06-15");
	trigger.click();
	document.querySelector("[data-role='dp-clear']").click();
	assert.equal(input.value, "");
});

test("test_date_picker_announces_view_and_mode_changes_via_persistent_live_region", async (t) => {
	createBrowser(t);
	const { enhanceDateInput } = await esmock.strict(
		"../../src/script/elements/datePicker.ts",
		{
			"@floating-ui/dom": {
				autoUpdate: (_ref, _floating, cb) => {
					cb();
					return () => {};
				},
				computePosition: async () => ({ x: 100, y: 200 }),
				flip: () => ({}),
				offset: () => ({}),
				shift: () => ({}),
			},
		},
	);

	const input = document.createElement("input");
	input.type = "date";
	input.value = "2026-04-15";
	const wrap = enhanceDateInput(input);
	document.body.appendChild(wrap);
	const trigger = wrap.querySelector("[data-role='date-picker-trigger']");

	trigger.click();
	const popover = document.querySelector("[data-role='date-picker-popover']");
	const liveRegion = popover.querySelector("[data-role='dp-live-region']");
	assert.ok(liveRegion);
	assert.equal(liveRegion.getAttribute("aria-live"), "polite");
	assert.equal(liveRegion.getAttribute("aria-atomic"), "true");
	assert.equal(
		liveRegion.textContent,
		"",
		"initial open must not double-announce the initial month",
	);

	// Stepping months updates the same live-region node in place.
	popover.querySelector("[data-role='dp-next']").click();
	assert.equal(
		popover.querySelector("[data-role='dp-live-region']"),
		liveRegion,
		"live region node must persist across popover re-renders",
	);
	assert.equal(liveRegion.textContent, "May 2026");

	// PageUp across month boundary announces the new month.
	const may15 = popover.querySelector("button[data-date='2026-05-15']");
	may15.focus();
	may15.dispatchEvent(
		new KeyboardEvent("keydown", { key: "PageUp", bubbles: true }),
	);
	assert.equal(liveRegion.textContent, "April 2026");

	// Switching modes announces mode context.
	popover.querySelector("[data-role='dp-month-btn']").click();
	assert.equal(liveRegion.textContent, "2026 — choose month");

	popover.querySelector("[data-role='dp-year-btn']").click();
	assert.equal(liveRegion.textContent, "2016 to 2027 — choose year");

	popover.querySelector("[data-role='dp-next']").click();
	assert.equal(liveRegion.textContent, "2028 to 2039 — choose year");

	popover
		.querySelector("[data-role='dp-year-grid'] button[data-year='2028']")
		.click();
	assert.equal(
		popover.querySelector("[data-role='dp-live-region']"),
		liveRegion,
	);
	assert.equal(liveRegion.textContent, "April 2028");
});

test("test_results_preserves_selection_on_error_guards_races_and_handles_popstate", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/search?q=hive",
		html: `
			<div data-role="facets">
				<button type="button" data-role="reset" data-selected="true" aria-pressed="true">All</button>
				<button type="button" data-role="attribute" data-kind="page" data-selected="false" aria-pressed="false">Pages</button>
				<button type="button" data-role="attribute" data-kind="task" data-selected="false" aria-pressed="false">Tasks</button>
			</div>
			<div data-role="search-summary">Initial</div>
			<div data-role="results"></div>
		`,
	});
	const pending = [];
	const { default: Results } = await esmock.strict(
		"../../src/script/views/results.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					get(url) {
						return new Promise((resolve) => {
							pending.push({ url, resolve });
						});
					},
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: (cb) => cb(),
			},
			"../../src/script/views/base/shell.ts": {
				default: class {
					async init() {}
				},
			},
		},
	);

	const view = new Results();
	await view.init();
	const pageBtn = document.querySelector("[data-kind='page']");
	const taskBtn = document.querySelector("[data-kind='task']");

	// Failed response must leave view.selected untouched.
	const failedClick = view.handleFacetClick(new MouseEvent("click"), pageBtn);
	pending.shift().resolve({ ok: false, html: null });
	await failedClick;
	assert.equal(view.selected.size, 0);
	assert.equal(pageBtn.dataset.selected, "false");

	// Out-of-order response from an earlier facet click must be ignored.
	const slowPage = view.handleFacetClick(new MouseEvent("click"), pageBtn);
	const fastTask = view.handleFacetClick(new MouseEvent("click"), taskBtn);
	const req1 = pending.shift();
	const req2 = pending.shift();
	req2.resolve({
		ok: true,
		html: new DOMParser().parseFromString(
			'<div data-role="search-summary">Task results</div><div data-role="results"></div>',
			"text/html",
		),
	});
	await fastTask;
	req1.resolve({
		ok: true,
		html: new DOMParser().parseFromString(
			'<div data-role="search-summary">Stale page results</div><div data-role="results"></div>',
			"text/html",
		),
	});
	await slowPage;
	assert.deepEqual([...view.selected], ["task"]);
	assert.equal(
		document.querySelector("[data-role='search-summary']").textContent,
		"Task results",
	);

	// Browser Back/Forward (popstate) syncs facets and results with window.location.
	window.history.replaceState(
		{},
		"",
		"https://lagniappe.test/search?q=hive&kind=page",
	);
	window.dispatchEvent(new window.PopStateEvent("popstate"));
	assert.equal(pending.length, 1);
	pending.shift().resolve({
		ok: true,
		html: new DOMParser().parseFromString(
			'<div data-role="search-summary">Popped page results</div><div data-role="results"></div>',
			"text/html",
		),
	});
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.deepEqual([...view.selected], ["page"]);
	assert.equal(pageBtn.dataset.selected, "true");
	assert.equal(taskBtn.dataset.selected, "false");
	assert.equal(
		document.querySelector("[data-role='search-summary']").textContent,
		"Popped page results",
	);
	view.destroy();
});

test("test_task_chips_escape_respects_body_portaled_nested_overlays", async (t) => {
	createBrowser(t);
	const { TaskChipController } = await esmock.strict(
		"../../src/script/widgets/taskChips.ts",
		{
			"../../src/script/elements/combobox/facets.ts": {
				FacetsBox: class {},
				isFacetOption: () => false,
			},
			"../../src/script/elements/dueDate.ts": {
				DueDate: class {
					init() {}
				},
			},
			"../../src/script/elements/formatting.ts": { formatting: {} },
			"../../src/script/elements/taskUpload.ts": { TaskUpload: class {} },
			"../../src/script/shared/index.ts": { request: {} },
			"../../src/script/shared/transitions.ts": {
				withTransition: (cb) => cb(),
			},
		},
	);

	document.body.innerHTML = `
		<div lp-view>
			<li id="task-escape" data-key="task-escape" data-can-edit-chips="true">
				<div lp-nav data-nav="task-escape">
					<button data-role="chip-tray-toggle" data-active="false" aria-expanded="false">
						<span class="icon" data-icon="plus"></span>
					</button>
					<button data-role="chip-close" data-visible="false"></button>
					<div data-role="task-chips" data-tray-open="false"></div>
				</div>
				<div data-role="chip-drawer" data-visible="false"></div>
			</li>
		</div>
	`;

	const viewElt = document.querySelector("[lp-view]");
	const taskRow = document.getElementById("task-escape");
	const drawer = taskRow.querySelector("[data-role='chip-drawer']");
	const controller = new TaskChipController({ elt: viewElt });

	await controller.openChip(taskRow, "description");
	assert.equal(drawer.dataset.visible, "true");

	// A body-portaled combobox listbox must prevent Escape from closing the drawer.
	const listbox = document.createElement("div");
	listbox.setAttribute("role", "listbox");
	listbox.dataset.visible = "true";
	document.body.append(listbox);

	drawer.dispatchEvent(
		new window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
	);
	assert.equal(drawer.dataset.visible, "true");
	listbox.remove();

	// A body-portaled date picker popover must also prevent Escape from closing the drawer.
	const datePopover = document.createElement("div");
	datePopover.dataset.role = "date-picker-popover";
	document.body.append(datePopover);

	drawer.dispatchEvent(
		new window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
	);
	assert.equal(drawer.dataset.visible, "true");
	datePopover.remove();

	// Once no nested overlay is open, Escape closes the chip drawer.
	drawer.dispatchEvent(
		new window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
	);
	assert.equal(drawer.dataset.visible, "false");
	controller.closeAll();
});

test("test_inline_rename_keep_open_replaced_and_stop_propagation", async (t) => {
	createBrowser(t, {
		html: `
			<div id="outer">
				<div data-menu-anchor>
					<span data-role="title">Initial Task</span>
					<span lp-menu="title">Menu</span>
				</div>
			</div>
		`,
	});
	const { startInlineRename } = await import(
		"../../src/script/widgets/inlineRename.ts"
	);
	const outer = document.getElementById("outer");
	const anchor = outer.querySelector("[data-menu-anchor]");
	const titleSpan = anchor.querySelector("[data-role='title']");
	let outerSubmits = 0;
	let outerEscapes = 0;
	outer.addEventListener("submit", () => {
		outerSubmits += 1;
	});
	outer.addEventListener("keydown", (event) => {
		if (event.key === "Escape") outerEscapes += 1;
	});

	let calls = 0;
	startInlineRename({
		anchor,
		ariaLabel: "Task name",
		stopPropagation: true,
		onSave: async (nextName, ctx) => {
			calls += 1;
			assert.equal(ctx.titleSpan, titleSpan);
			if (calls === 1) return "keep-open";
			titleSpan.textContent = nextName;
			return "replaced";
		},
	});

	const form = anchor.querySelector("[data-role='rename-form']");
	const input = form.querySelector("input[name='name']");
	assert.equal(titleSpan.hidden, true);

	// 1. keep-open re-enables and focuses input without restoring titleSpan.
	input.value = "Retry Name";
	form.dispatchEvent(
		new window.Event("submit", { bubbles: true, cancelable: true }),
	);
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(calls, 1);
	assert.equal(outerSubmits, 0);
	assert.equal(input.disabled, false);
	assert.equal(document.activeElement, input);
	assert.equal(form.isConnected, true);
	assert.equal(titleSpan.hidden, true);

	// 2. Second submit returns "replaced": skips restore so caller owns DOM swap.
	input.value = "Final Name";
	form.dispatchEvent(
		new window.Event("submit", { bubbles: true, cancelable: true }),
	);
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(calls, 2);
	assert.equal(titleSpan.textContent, "Final Name");
	assert.equal(form.isConnected, true);
	form.remove();
	titleSpan.hidden = false;

	// 3. Escape respects stopPropagation and restores titleSpan.
	startInlineRename({
		anchor,
		ariaLabel: "Task name",
		stopPropagation: true,
		onSave: () => {},
	});
	const escInput = anchor.querySelector("input[name='name']");
	escInput.dispatchEvent(
		new window.KeyboardEvent("keydown", {
			key: "Escape",
			bubbles: true,
			cancelable: true,
		}),
	);
	assert.equal(outerEscapes, 0);
	assert.equal(anchor.querySelector("[data-role='rename-form']"), null);
	assert.equal(titleSpan.hidden, false);
});

test("test_entity_header_description_edit_and_metadata_sync", async (t) => {
	createBrowser(t, {
		html: `
			<div id="view" data-can-edit="true" data-fingerprint="fp-1">
				<div data-nav="view">
					<div data-menu-anchor><span data-role="title">Old Project</span></div>
				</div>
				<p data-role="description" data-description="Old details">Old details</p>
				<span data-role="description-action-label">Edit description</span>
			</div>
		`,
	});
	const patchCalls = [];
	const { startProjectDescriptionEdit, startProjectRename } =
		await esmock.strict(
			"../../src/script/widgets/projectHeader.ts",
			{},
			{
				"../../src/script/shared/index.ts": {
					request: {
						async patch(route, payload) {
							patchCalls.push({ route, payload });
							if (payload.schema_id === "name") {
								return { ok: true, name: payload.value, fingerprint: "fp-2" };
							}
							return {
								ok: true,
								description: payload.value,
								fingerprint: "fp-3",
							};
						},
					},
				},
			},
		);

	const elt = document.getElementById("view");
	const view = {
		elt,
		key: "proj-1",
		successfulResponse: (response) => Boolean(response?.ok),
	};

	startProjectRename(view);
	const renameForm = elt.querySelector("[data-role='rename-form']");
	renameForm.querySelector("input[name='name']").value = "Renamed Project";
	renameForm.dispatchEvent(
		new window.Event("submit", { bubbles: true, cancelable: true }),
	);
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(
		elt.querySelector("[data-role='title']").textContent,
		"Renamed Project",
	);
	assert.equal(elt.dataset.fingerprint, "fp-2");

	startProjectDescriptionEdit(view);
	const editor = elt.querySelector("[data-role='description-editor']");
	assert.ok(editor);
	const removeBtn = editor.querySelector("[data-role='description-remove']");
	assert.ok(removeBtn);
	removeBtn.click();
	await new Promise((resolve) => setTimeout(resolve, 0));

	assert.equal(elt.querySelector("[data-role='description-editor']"), null);
	assert.equal(
		elt.querySelector("[data-role='description']").dataset.description,
		"",
	);
	assert.equal(
		elt.querySelector("[data-role='description-action-label']").textContent,
		"Add description",
	);
	assert.equal(elt.dataset.fingerprint, "fp-3");
	assert.deepEqual(patchCalls, [
		{
			route: "/projects/proj-1/patch",
			payload: { schema_id: "name", value: "Renamed Project" },
		},
		{
			route: "/projects/proj-1/patch",
			payload: { schema_id: "description", value: "" },
		},
	]);
});

test("test_task_chips_destroys_upload_when_closed_mid_init_and_preserves_newer_session_on_stale_save", async (t) => {
	createBrowser(t);
	const initGate = Promise.withResolvers();
	let uploadDestroyed = 0;
	class FakeTaskUpload {
		constructor(anchor) {
			this.anchor = anchor;
			this.target = document.createElement("div");
			this._destroyed = false;
			anchor.insertAdjacentElement("afterend", this.target);
		}
		async init() {
			await initGate.promise;
		}
		destroy() {
			this._destroyed = true;
			uploadDestroyed += 1;
		}
	}
	const putGate = Promise.withResolvers();
	const { TaskChipController } = await esmock.strict(
		"../../src/script/widgets/taskChips.ts",
		{
			"../../src/script/elements/combobox/facets.ts": {
				FacetsBox: class {},
				isFacetOption: () => false,
			},
			"../../src/script/elements/dueDate.ts": {
				DueDate: class {
					init() {}
				},
			},
			"../../src/script/elements/formatting.ts": { formatting: {} },
			"../../src/script/elements/taskUpload.ts": {
				TaskUpload: FakeTaskUpload,
			},
			"../../src/script/shared/index.ts": {
				request: {
					put: () => putGate.promise,
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: (cb) => cb(),
			},
		},
	);

	document.body.innerHTML = `
		<div lp-view>
			<li id="task-race" data-key="task-race" data-route="/tasks/task-race" data-can-edit-chips="true" data-description="Old">
				<div lp-nav data-nav="task-race">
					<button data-role="chip-tray-toggle" data-active="false" aria-expanded="false">
						<span class="icon" data-icon="plus"></span>
					</button>
					<button data-role="chip-close" data-visible="false"></button>
					<div data-role="task-chips" data-tray-open="false">
						<button data-chip="files"></button>
						<button data-chip="description"></button>
						<button data-chip="schedule"></button>
					</div>
				</div>
				<div data-role="chip-drawer" data-visible="false"></div>
			</li>
		</div>
	`;

	const viewElt = document.querySelector("[lp-view]");
	const taskRow = document.getElementById("task-race");
	const drawer = taskRow.querySelector("[data-role='chip-drawer']");
	const taskComponent = {
		name: "task-race",
		elt: taskRow,
		widgets: {},
		active: null,
		activeWidget: null,
		_destroyed: false,
		_replaceNav(update) {
			const nextNav = update.querySelector("[lp-nav]");
			taskRow.querySelector("[lp-nav]").replaceWith(nextNav);
		},
	};
	const controller = new TaskChipController({
		elt: viewElt,
		getComponent: () => taskComponent,
	});

	// 1. Closing Files chip during upload.init() destroys the orphaned upload immediately.
	const openingFiles = controller.openChip(taskRow, "files");
	controller.closeChip(taskRow);
	initGate.resolve();
	await openingFiles;
	assert.equal(uploadDestroyed, 1);

	// 2. Switching to schedule while a description PUT is in flight keeps the newer drawer session alive.
	await controller.openChip(taskRow, "description");
	const descData = new FormData();
	descData.append("description", "New");
	const savingDesc = controller._saveChip(taskRow, drawer, descData, {
		chipField: "description",
	});
	await controller.openChip(taskRow, "schedule");
	const activeSession = controller.sessions.get(taskRow);
	assert.equal(activeSession.field, "schedule");
	const responseHtml = new DOMParser().parseFromString(
		`<li id="task-race" data-description="New">
			<div lp-nav data-nav="task-race">
				<button data-role="chip-tray-toggle" data-active="false" aria-expanded="false">
					<span class="icon" data-icon="plus"></span>
				</button>
				<button data-role="chip-close" data-visible="false"></button>
				<div data-role="task-chips" data-tray-open="false">
					<button data-chip="files"></button>
					<button data-chip="description"></button>
					<button data-chip="schedule"></button>
				</div>
			</div>
		</li>`,
		"text/html",
	);
	putGate.resolve({ ok: true, html: responseHtml });
	assert.equal(await savingDesc, true);
	assert.equal(controller.sessions.get(taskRow), activeSession);
	assert.equal(drawer.dataset.visible, "true");
	assert.equal(drawer.dataset.chipField, "schedule");
	assert.equal(taskRow.dataset.description, "New");
	assert.equal(
		taskRow.querySelector("[data-chip='schedule']").dataset.editing,
		"true",
	);
	controller.closeAll();

	// 3. Detached/destroyed task rejects late _saveChip update without mutating dataset/nav.
	const detachedPut = Promise.withResolvers();
	const { TaskChipController: DetachedController } = await esmock.strict(
		"../../src/script/widgets/taskChips.ts",
		{
			"../../src/script/elements/combobox/facets.ts": {
				FacetsBox: class {},
				isFacetOption: () => false,
			},
			"../../src/script/elements/dueDate.ts": {
				DueDate: class {
					init() {}
				},
			},
			"../../src/script/elements/formatting.ts": { formatting: {} },
			"../../src/script/elements/taskUpload.ts": {
				TaskUpload: FakeTaskUpload,
			},
			"../../src/script/shared/index.ts": {
				request: {
					put: () => detachedPut.promise,
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: (cb) => cb(),
			},
		},
	);
	const detachedController = new DetachedController({
		elt: viewElt,
		getComponent: () => taskComponent,
	});
	await detachedController.openChip(taskRow, "description");
	const detachedSave = detachedController._saveChip(taskRow, drawer, descData, {
		chipField: "description",
	});
	taskComponent._destroyed = true;
	detachedPut.resolve({
		ok: true,
		html: new DOMParser().parseFromString(
			'<li id="task-race" data-description="StaleAfterDestroy"></li>',
			"text/html",
		),
	});
	assert.equal(await detachedSave, false);
	assert.equal(taskRow.dataset.description, "New");
	detachedController.closeAll();
});
