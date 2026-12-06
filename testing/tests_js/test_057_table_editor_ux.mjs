import assert from "node:assert/strict";
import { test } from "node:test";
import { createBrowser } from "../utility/js/environment.mjs";

function installCssStyleSheetStub() {
	globalThis.CSSStyleSheet = class {
		constructor() {
			this.rulesText = "";
		}
		replaceSync(text) {
			this.rulesText = text;
		}
	};
	Object.defineProperty(document, "adoptedStyleSheets", {
		value: [],
		writable: true,
		configurable: true,
	});
}

test("test_task_table_editor_temporarily_reveals_completed_and_shows_header_status", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/tasks/index",
		html: `
			<div lp-view data-index="tasks" data-kind="task">
				<nav data-role="page-header">
					<span data-role="title">Active Tasks</span>
					<div data-role="actions">
						<button type="button"
						        lp-show="table:TableEditor"
						        aria-label="Edit table"
						        title="Edit table"></button>
					</div>
				</nav>
				<table id="table" data-kind="task">
					<thead>
						<tr data-role="column-header">
							<th data-column="completed">Completed</th>
							<th data-column="name">Name</th>
							<th data-column="due_date">Due Date</th>
						</tr>
						<tr data-widget="TableVisibility" data-visible="false"></tr>
					</thead>
					<tbody data-widget="IndexTable" loaded>
						<tr lp-entity data-key="task-1">
							<td data-column="completed" data-editable="true" data-edit-value="false">No</td>
							<td data-column="name" data-editable="true" data-edit-value="&quot;Inspect hive&quot;">Inspect hive</td>
							<td data-column="due_date" data-editable="true" data-edit-value="&quot;2026-09-01&quot;">Sep 1</td>
						</tr>
					</tbody>
				</table>
			</div>
		`,
	});
	installCssStyleSheetStub();

	const { TableVisibilityState } = await import(
		"../../src/script/widgets/tables/visibilityState.ts"
	);
	const { TableVisibility } = await import(
		"../../src/script/widgets/tables/visibility.ts"
	);
	const { TableEditor } = await import(
		"../../src/script/widgets/tables/editor.ts"
	);

	const root = document.querySelector("[lp-view]");
	const tableElt = document.querySelector("#table");
	const tbody = tableElt.querySelector("tbody");
	const columns = [
		{ field: "completed", title: "Completed", schema: { type: "checkbox" } },
		{ field: "name", title: "Name", selected: true, schema: { type: "input" } },
		{
			field: "due_date",
			title: "Due Date",
			selected: true,
			schema: { type: "input", input: "date" },
		},
	];
	const component = {
		elt: tableElt,
		kind: "task",
		widgets: {},
		preload(key) {
			if (key === "columns") return columns;
			if (key === "selected") return ["name", "due_date"];
			return null;
		},
		async loadWidget(name) {
			if (name === "IndexTable") return { target: tbody };
			return null;
		},
	};
	const view = { elt: root, hash: "tasks-index" };

	const visibilityState = new TableVisibilityState({
		component,
		view,
		selected: ["name", "due_date"],
		columns,
	}).init();
	view.TableVisibilityState = visibilityState;

	const visibility = new TableVisibility({
		component,
		view,
		target: tableElt.querySelector("[data-widget='TableVisibility']"),
		kind: "task",
	});
	visibility.init();
	component.widgets.TableVisibility = visibility;

	const editor = new TableEditor({
		component,
		view,
		kind: "task",
		visible: false,
	});
	component.widgets.TableEditor = editor;

	try {
		await editor.init();
		const editBtn = root.querySelector("button[lp-show='table:TableEditor']");
		const completedCheckbox = () =>
			tableElt.querySelector(
				"[data-widget='TableVisibility'] input[name='completed']",
			);

		// Initially, Completed is hidden by default.
		assert.deepEqual(visibilityState.visibleColumns, ["name", "due_date"]);
		assert.equal(completedCheckbox().checked, false);
		const savedBefore = localStorage.getItem("columns-tasks-index");

		// Entering Edit table temporarily reveals Completed without mutating localStorage.
		editor.visible = true;
		await editor.prereconcile();
		editor.postreconcile();

		assert.deepEqual(visibilityState.visibleColumns, [
			"completed",
			"name",
			"due_date",
		]);
		assert.equal(completedCheckbox().checked, true);
		assert.equal(
			localStorage.getItem("columns-tasks-index"),
			savedBefore,
			"Temporary Completed reveal must not overwrite saved column prefs",
		);
		assert.ok(
			tbody.querySelector("td[data-column='completed'] input[type='checkbox']"),
			"Completed column should mount live checkboxes in edit mode",
		);
		assert.equal(editBtn.getAttribute("aria-label"), "Done editing table");
		assert.ok(
			editBtn.textContent.includes("Done"),
			"Active table-edit toggle should display Done",
		);
		const statusChip = root.querySelector(
			"[data-role='actions'] [data-role='table-edit-status']",
		);
		assert.ok(
			statusChip,
			"Edit mode should show compact Editable chip inside header actions",
		);
		assert.equal(statusChip.textContent, "Editable");

		// Exiting Edit table hides Completed again, restores original icon, and removes Editable chip.
		editor.visible = false;
		await editor.prereconcile();
		editor.postreconcile();

		assert.deepEqual(visibilityState.visibleColumns, ["name", "due_date"]);
		assert.equal(completedCheckbox().checked, false);
		assert.equal(editBtn.getAttribute("aria-label"), "Edit table");
		assert.equal(editBtn.textContent.includes("Done"), false);
		assert.equal(root.querySelector("[data-role='table-edit-status']"), null);

		// If the user explicitly enabled Completed in column visibility, exiting edit keeps it visible.
		visibilityState.toggle("completed", true);
		assert.deepEqual(visibilityState.visibleColumns, [
			"completed",
			"name",
			"due_date",
		]);
		editor.visible = true;
		await editor.prereconcile();
		editor.postreconcile();
		editor.visible = false;
		await editor.prereconcile();
		editor.postreconcile();
		assert.deepEqual(visibilityState.visibleColumns, [
			"completed",
			"name",
			"due_date",
		]);
	} finally {
		editor.destroy();
		visibility.destroy();
		visibilityState.destroy();
	}
});

test("test_table_editor_edits_radio_as_select_and_single_and_multi_select", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/categories/cat-1",
		html: `
			<div lp-view data-hash="cat-1" data-kind="page">
				<table id="table" data-kind="page">
					<thead>
						<tr data-role="column-header">
							<th data-column="name">Name</th>
							<th data-column="radio-priority">Priority</th>
							<th data-column="select-stage">Stage</th>
							<th data-column="select-tags">Tags</th>
						</tr>
					</thead>
					<tbody data-widget="IndexTable" data-editing="true" loaded>
						<tr lp-entity data-key="page-1">
							<td data-column="name" data-editable="true" data-edit-value="&quot;Page One&quot;">Page One</td>
							<td data-column="radio-priority" data-editable="true" data-edit-value="&quot;low&quot;" data-form-generation="1"><p>Low</p></td>
							<td data-column="select-stage" data-editable="true" data-edit-value="null" data-form-generation="1"></td>
							<td data-column="select-tags" data-editable="true" data-edit-value="[&quot;alpha&quot;]" data-form-generation="1"><p>Alpha</p></td>
						</tr>
					</tbody>
				</table>
			</div>
		`,
	});
	globalThis.IntersectionObserver = class {
		observe() {}
		disconnect() {}
	};
	globalThis.ResizeObserver = class {
		observe() {}
		disconnect() {}
	};
	window.matchMedia = () => ({ matches: false });

	const { request } = await import("../../src/script/shared/request.ts");
	const originalPatch = request.patch;
	const patches = [];
	request.patch = async (route, payload) => {
		patches.push({ route, payload });
		const label = Array.isArray(payload.value)
			? payload.value.map((v) => `<p>${v}</p>`).join("")
			: payload.value
				? `<p>${payload.value}</p>`
				: "";
		return { ok: true, html: label };
	};
	t.after(() => {
		request.patch = originalPatch;
	});

	const { TableEditor } = await import(
		"../../src/script/widgets/tables/editor.ts"
	);

	const root = document.querySelector("[lp-view]");
	const tableElt = document.querySelector("#table");
	const tbody = tableElt.querySelector("tbody");
	const columns = [
		{ field: "name", title: "Name", selected: true, schema: { type: "input" } },
		{
			field: "radio-priority",
			title: "Priority",
			selected: true,
			schema: {
				type: "radio",
				options: [
					{ value: "low", label: "Low" },
					{ value: "high", label: "High" },
				],
			},
		},
		{
			field: "select-stage",
			title: "Stage",
			selected: true,
			schema: {
				type: "select",
				multiple: false,
				options: [
					{ value: "draft", label: "Draft" },
					{ value: "live", label: "Live" },
				],
			},
		},
		{
			field: "select-tags",
			title: "Tags",
			selected: true,
			schema: {
				type: "select",
				multiple: true,
				options: [
					{ value: "alpha", label: "Alpha" },
					{ value: "beta", label: "Beta" },
				],
			},
		},
	];
	const component = {
		elt: tableElt,
		kind: "page",
		widgets: {},
		preload(key) {
			if (key === "columns") return columns;
			return null;
		},
		async loadWidget(name) {
			if (name === "IndexTable") return { target: tbody };
			return null;
		},
	};
	const editor = new TableEditor({
		component,
		view: { elt: root },
		kind: "page",
		visible: true,
	});
	component.widgets.TableEditor = editor;

	try {
		await editor.init();

		// 1. Radio field renders as a compact SelectBox combobox in cell-edit mode and commits on single selection.
		const radioCell = tbody.querySelector("td[data-column='radio-priority']");
		await editor._open(radioCell);
		const radioInput = radioCell.querySelector(
			"[lp-select] input[role='combobox']",
		);
		assert.ok(
			radioInput,
			"Radio cell should render a SelectBox combobox in edit mode",
		);
		assert.equal(radioInput.size, 1);
		assert.equal(
			radioCell.querySelector("[data-role='cell-select-clear']"),
			null,
			"Clear control should live in the dropdown menu, not inside the cell",
		);
		assert.equal(
			radioCell.querySelectorAll("input[type='radio']").length,
			0,
			"Radio cell should not render radio inputs in table edit mode",
		);
		const radioCombobox = editor.activeEdit.element.combobox;
		assert.equal(radioCombobox.panelOpen, true);
		const highOption = radioCombobox.panel.querySelector("[data-id='high']");
		radioCombobox.selectOption(highOption);
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(patches.length, 1);
		assert.equal(patches[0].route, "/pages/page-1/patch");
		assert.equal(patches[0].payload.schema_id, "radio-priority");
		assert.equal(patches[0].payload.value, "high");
		assert.equal(radioCell.dataset.editValue, '"high"');

		// 2. Menu Clear option appears at the bottom when a value is set and clears to null immediately.
		await editor._open(radioCell);
		const radioPanel = editor.activeEdit.element.combobox.panel;
		const radioOptions = Array.from(
			radioPanel.querySelectorAll("[role='option']"),
		);
		const clearOption = radioOptions.at(-1);
		assert.equal(clearOption?.dataset.role, "cell-select-clear");
		assert.equal(clearOption?.textContent, "Clear");
		editor.activeEdit.element.combobox.selectOption(clearOption);
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(patches.length, 2);
		assert.equal(patches[1].payload.value, null);
		assert.equal(radioCell.dataset.editValue, "null");

		// 3. Empty single select leaves the cell blank, omits Clear from the menu, and cancels cleanly on Escape.
		const stageCell = tbody.querySelector("td[data-column='select-stage']");
		await editor._open(stageCell);
		const stageInput = stageCell.querySelector(
			"[lp-select] input[role='combobox']",
		);
		assert.equal(stageInput.size, 1);
		assert.equal(stageInput.placeholder, "");
		const stageCombobox = editor.activeEdit.element.combobox;
		assert.equal(stageCombobox.panelOpen, true);
		assert.equal(
			stageCombobox.panel.querySelector("[data-role='cell-select-clear']"),
			null,
			"Empty select should not show Clear in the menu",
		);
		stageCombobox.deactivate("escape");
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(patches.length, 2, "Escape must cancel without saving");
		assert.equal(editor.activeEdit, null);

		await editor._open(stageCell);
		const liveOption =
			editor.activeEdit.element.combobox.panel.querySelector(
				"[data-id='live']",
			);
		editor.activeEdit.element.combobox.selectOption(liveOption);
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(patches.length, 3);
		assert.equal(patches[2].payload.schema_id, "select-stage");
		assert.equal(patches[2].payload.value, "live");

		// 4. Multi-select stays open while toggling options, syncs menu Clear visibility, and commits on outside click or Clear.
		const tagsCell = tbody.querySelector("td[data-column='select-tags']");
		await editor._open(tagsCell);
		const tagsCombobox = editor.activeEdit.element.combobox;
		assert.ok(
			tagsCombobox.panel.querySelector("[data-role='cell-select-clear']"),
			"Non-empty multi-select should include Clear at the bottom of the menu",
		);
		const alphaOption = tagsCombobox.panel.querySelector("[data-id='alpha']");
		tagsCombobox.selectOption(alphaOption);
		assert.equal(
			tagsCombobox.panel.querySelector("[data-role='cell-select-clear']"),
			null,
			"Unchecking the last multi-select option should hide Clear while open",
		);
		tagsCombobox.selectOption(alphaOption);
		assert.ok(
			tagsCombobox.panel.querySelector("[data-role='cell-select-clear']"),
			"Re-checking a multi-select option should restore Clear",
		);
		const betaOption = tagsCombobox.panel.querySelector("[data-id='beta']");
		tagsCombobox.selectOption(betaOption);
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(
			patches.length,
			3,
			"Multi-select toggle must keep editing until closed",
		);
		assert.equal(tagsCombobox.panelOpen, true);
		tagsCombobox.deactivate("outside-click");
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(patches.length, 4);
		assert.equal(patches[3].payload.schema_id, "select-tags");
		assert.deepEqual(patches[3].payload.value, ["alpha", "beta"]);

		await editor._open(tagsCell);
		const tagsCombobox2 = editor.activeEdit.element.combobox;
		const multiClearOption = tagsCombobox2.panel.querySelector(
			"[data-role='cell-select-clear']",
		);
		assert.equal(multiClearOption?.textContent, "Clear");
		tagsCombobox2.selectOption(multiClearOption);
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(patches.length, 5);
		assert.equal(patches[4].payload.schema_id, "select-tags");
		assert.equal(patches[4].payload.value, null);
		assert.equal(tagsCell.dataset.editValue, "null");

		// 5. Required select never shows Clear even when a value is selected.
		columns[2].schema.required = true;
		await editor._open(stageCell);
		assert.equal(
			editor.activeEdit.element.combobox.panel.querySelector(
				"[data-role='cell-select-clear']",
			),
			null,
			"Required select should not render Clear in the menu",
		);
		editor.activeEdit.element.combobox.deactivate("escape");
	} finally {
		editor.destroy();
	}
});
