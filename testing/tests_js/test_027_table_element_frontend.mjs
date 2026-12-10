import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

test("test_table_validation_uses_form_key_for_detached_preview", async (t) => {
	createBrowser(t);
	const { TableElement } = await import("../../src/script/elements/table.ts");
	const renderer = {
		form: {
			key: "page-key",
			target: {
				closest() {
					throw new Error("Detached preview must not depend on DOM ancestry");
				},
			},
		},
		readonly: false,
	};
	const table = new TableElement(renderer, { id: "contacts" }, null);

	assert.equal(
		table._validate,
		"/forms/page-key/validate-row/contacts",
		"Table validation did not use the form key",
	);
});

test("test_table_touch_movement_threshold_distinguishes_tap_from_swipe", async (t) => {
	createBrowser(t, {
		html: `
			<div id="table-edit">
				<table><tbody>
					<tr data-index="0">
						<td>Contact</td>
						<td data-role="row-actions" hidden></td>
					</tr>
				</tbody></table>
			</div>
		`,
	});
	const activeDocumentListeners = new Map();
	const addEventListener = document.addEventListener.bind(document);
	const removeEventListener = document.removeEventListener.bind(document);
	t.mock.method(document, "addEventListener", (type, handler, options) => {
		if (!activeDocumentListeners.has(type)) {
			activeDocumentListeners.set(type, new Set());
		}
		activeDocumentListeners.get(type).add(handler);
		return addEventListener(type, handler, options);
	});
	t.mock.method(document, "removeEventListener", (type, handler, options) => {
		activeDocumentListeners.get(type)?.delete(handler);
		if (activeDocumentListeners.get(type)?.size === 0) {
			activeDocumentListeners.delete(type);
		}
		return removeEventListener(type, handler, options);
	});
	const { TableElement } = await import("../../src/script/elements/table.ts");
	const renderer = { form: { key: "page-key" }, readonly: false };
	const table = new TableElement(renderer, { id: "contacts" }, null);
	table._edit = document.querySelector("#table-edit");
	table._tbody = table._edit.querySelector("tbody");
	const row = table._tbody.querySelector("tr");
	const target = row.querySelector("td:not([data-role])");
	const touch = (pointerId, clientX, clientY) => ({
		pointerType: "touch",
		pointerId,
		clientX,
		clientY,
		target,
	});
	const shown = [];
	let hidden = 0;
	const showActions = table._showActions;
	const hideActions = table._hideActions;
	t.mock.method(table, "_showActions", function (...args) {
		shown.push(args);
		return showActions.call(this, ...args);
	});
	t.mock.method(table, "_hideActions", function (...args) {
		hidden += 1;
		return hideActions.call(this, ...args);
	});

	table._rowPointerDown(touch(1, 100, 100));
	table._rowPointerMove(touch(1, 108, 100));
	table._rowPointerUp(touch(1, 108, 100));

	assert.equal(shown.length, 1, "Tap tolerance did not show row actions");
	assert.equal(shown[0][0], row);
	assert.equal(shown[0][1].pinned, true);
	assert.equal(table._actionsOpen, true);
	assert.equal(table._actionsPinned, true);
	for (const type of ["pointermove", "pointerup", "pointercancel"]) {
		assert.equal(
			activeDocumentListeners.has(type),
			false,
			`Completed tap retained temporary ${type} listener`,
		);
	}
	assert.equal(table._pendingTouchAction, null);

	table._rowPointerDown(touch(2, 100, 100));
	table._rowPointerMove(touch(2, 109, 100));
	table._rowPointerUp(touch(2, 109, 100));

	assert.equal(
		shown.length,
		1,
		"Movement beyond the tap tolerance showed row actions",
	);
	assert.equal(
		hidden,
		1,
		"A swipe did not hide active row actions exactly once",
	);
	assert.equal(table._actionsOpen, false);
	assert.equal(table._pendingTouchAction, null);
	assert.equal(
		activeDocumentListeners.size,
		0,
		"Canceled gesture retained document listeners",
	);
});

test("test_table_form_lifecycle_destroys_columns_guards_duplicate_open_and_commits_on_submit", async (t) => {
	createBrowser(t);
	let destroyedCount = 0;
	let resolveColumn;
	let columnCalls = 0;
	const validatedCalls = [];
	const { TableElement } = await esmock.strict(
		"../../src/script/elements/table.ts",
		{
			"../../src/script/elements/loader.ts": {
				getFormElement: async () => {
					columnCalls += 1;
					await new Promise((resolve) => {
						resolveColumn = resolve;
					});
					const edit = document.createElement("div");
					const input = edit.appendChild(document.createElement("input"));
					input.name = "title";
					input.value = "Row A";
					return {
						edit,
						destroy() {
							destroyedCount += 1;
						},
					};
				},
			},
			"../../src/script/shared/request.ts": {
				request: {
					get: async (route, data) => {
						validatedCalls.push({ route, title: data.get("title") });
						return { ok: true, row: { title: data.get("title") } };
					},
				},
			},
		},
	);

	const table = new TableElement(
		{ id: "tbl", readonly: false, form: { key: "form-1" } },
		{
			id: "items",
			title: "Items",
			type: "table",
			columns: [{ id: "title", title: "Title", type: "input" }],
		},
		null,
	);
	const editRoot = document.body.appendChild(table.edit);
	const createBtn = editRoot.querySelector("button[data-role='create']");

	// Double-clicking Add Row while async form() is pending mounts only one form.
	createBtn.click();
	createBtn.click();
	resolveColumn();
	await new Promise((resolve) => setTimeout(resolve, 0));

	assert.equal(columnCalls, 1);
	assert.equal(editRoot.querySelectorAll("form").length, 1);
	const cancelBtn = editRoot.querySelector("button[data-role='cancel']");
	const submitBtn = editRoot.querySelector("button[data-role='validate']");
	assert.equal(cancelBtn.type, "button");
	assert.equal(submitBtn.type, "submit");

	// Submitting the row form (e.g. pressing Enter) validates and destroys column elements.
	const rowForm = editRoot.querySelector("form");
	rowForm.dispatchEvent(
		new window.Event("submit", { bubbles: true, cancelable: true }),
	);
	await new Promise((resolve) => setTimeout(resolve, 0));

	assert.equal(validatedCalls.length, 1);
	assert.equal(destroyedCount, 1);
	assert.equal(editRoot.querySelectorAll("form").length, 0);
	table.destroy();
});

test("test_table_edit_form_hides_actions_scrolls_and_discards_stale_requests", async (t) => {
	createBrowser(t);
	window.matchMedia = () => ({ matches: true });
	const transitionLabels = [];
	const pendingResolvers = [];
	let destroyedCount = 0;
	const { TableElement } = await esmock.strict(
		"../../src/script/elements/table.ts",
		{
			"../../src/script/elements/loader.ts": {
				getFormElement: async (_renderer, column, value) => {
					await new Promise((resolve) => {
						pendingResolvers.push(resolve);
					});
					const edit = document.createElement("div");
					const input = edit.appendChild(document.createElement("input"));
					input.name = column.id;
					input.value = String(value ?? "");
					return {
						edit,
						destroy() {
							destroyedCount += 1;
						},
					};
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (callback, options = {}) => {
					if (options.label) transitionLabels.push(options.label);
					callback();
					return true;
				},
			},
		},
	);

	const table = new TableElement(
		{ id: "tbl", readonly: false, form: { key: "form-1" } },
		{
			id: "items",
			title: "Items",
			type: "table",
			columns: [{ id: "title", title: "Title", type: "input" }],
		},
		{ rows: [{ title: "First" }, { title: "Second" }] },
	);
	let scrollCalls = 0;
	t.mock.method(table, "_scrollFormIntoView", () => {
		scrollCalls += 1;
	});

	const editRoot = document.body.appendChild(table.edit);
	const rows = editRoot.querySelectorAll("tbody tr");
	table._showActions(rows[0], { pinned: true });
	assert.equal(table._actionsOpen, true);

	// Start editing row 0, then supersede with row 1 before row 0 resolves.
	rows[0].querySelector("button[data-role='edit']").click();
	assert.equal(table._actionsOpen, false, "edit hides active row actions");
	rows[1].querySelector("button[data-role='edit']").click();

	pendingResolvers.shift()();
	pendingResolvers.shift()();
	await new Promise((resolve) => setTimeout(resolve, 0));

	assert.equal(destroyedCount, 1, "stale row-0 column element is destroyed");
	assert.equal(editRoot.querySelectorAll("form").length, 1);
	assert.equal(editRoot.querySelector("form").dataset.index, "1");
	assert.equal(editRoot.querySelector("form input").value, "Second");
	assert.deepEqual(transitionLabels, ["embedded-form:edit"]);
	assert.equal(scrollCalls, 1, "edit scrolls mounted form into view");
	assert.equal(table._formRequestId, 0);

	// Cancel and open create form: uses create label and does not scroll into view.
	editRoot.querySelector("button[data-role='cancel']").click();
	editRoot.querySelector("button[data-role='create']").click();
	pendingResolvers.shift()();
	await new Promise((resolve) => setTimeout(resolve, 0));

	assert.deepEqual(transitionLabels, [
		"embedded-form:edit",
		"embedded-form:create",
	]);
	assert.equal(scrollCalls, 1, "create does not call _scrollFormIntoView");
	assert.equal(table._formRequestId, 0);
	table.destroy();
});
