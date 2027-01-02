import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import esmock from "esmock";
import {
	createBrowser,
	mockFetch,
	useClock,
} from "../utility/js/environment.mjs";

function deferred() {
	let resolve;
	let reject;
	const promise = new Promise((yes, no) => {
		resolve = yes;
		reject = no;
	});
	return { promise, resolve, reject };
}

function setupSorting(t, headers, rows) {
	return mountSorting(
		t,
		`<table><thead><tr>${headers}</tr><tr data-widget="TableSorting"></tr></thead><tbody>${rows}</tbody></table>`,
	);
}

async function mountSorting(t, table) {
	createBrowser(t);
	const { TableSorting } = await esmock.strict(
		"../../src/script/widgets/tables/sorting.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: (commit) => {
					commit();
					return Promise.resolve();
				},
			},
		},
	);
	document.body.innerHTML = `<main>${table}</main>`;
	const view = {
		elt: document.querySelector("main"),
		hash: "sort-probe",
		mobile: false,
	};
	const component = {
		elt: document.querySelector("table"),
		preload: () => [],
		render: () => {},
	};
	const sorting = new TableSorting({
		view,
		component,
		target: document.querySelector("[data-widget=TableSorting]"),
	});
	t.after(() => sorting.destroy());
	sorting.init();
	function toggle(column) {
		const button = document.querySelector(`th[data-column="${column}"] button`);
		view.elt.dispatchEvent(
			new CustomEvent("toggle-column-filter", { detail: { column, button } }),
		);
	}
	function visibleKeys() {
		return Array.from(document.querySelectorAll("tbody tr[data-key]"))
			.filter((row) => row.dataset.visible !== "false")
			.map((row) => row.dataset.key);
	}
	return { sorting, toggle, visibleKeys };
}

// test_019_table_renderer_parity_http.py verifies this fixture against the renderer.
async function checkRenderedSort(t, column, ascending) {
	const table = readFileSync(
		new URL("../fixtures/table_sort_rows.html", import.meta.url),
		"utf8",
	);
	const { toggle, visibleKeys } = await mountSorting(t, table);
	const original = ["morning", "blank", "evening", "midnight"];
	assert.deepEqual(visibleKeys(), original);
	toggle(column);
	const select = (value) =>
		document.querySelector(`input[name="${column}"][value="${value}"]`).click();
	select("asc");
	assert.deepEqual(visibleKeys(), ascending);
	select("desc");
	assert.deepEqual(visibleKeys(), ascending.toReversed());
	select("none");
	assert.deepEqual(visibleKeys().sort(), original.toSorted());
}

test("test_rendered_numeric_sort_keeps_zero_and_compares_numbers", async (t) =>
	checkRenderedSort(t, "f-num", ["evening", "midnight", "morning"]));

test("test_rendered_time_sort_distinguishes_midnight_from_blank", async (t) =>
	checkRenderedSort(t, "f-time", ["midnight", "morning", "evening"]));

async function sortedRowKeys(t, type, values) {
	const { toggle, visibleKeys } = await setupSorting(
		t,
		`<th data-column="val" data-ordering="${type}"><button data-toggle="filter">Sort</button></th>`,
		values
			.map(
				(v, i) =>
					`<tr data-key="${i}"><td data-column="val" data-sort-value='${JSON.stringify(v)}'>${v}</td></tr>`,
			)
			.join(""),
	);
	toggle("val");
	document.querySelector('input[value="asc"]').click();
	return visibleKeys();
}

test("test_sort_keeps_numeric_zero", async (t) => {
	assert.deepEqual(await sortedRowKeys(t, "numeric", [3, 0, 1]), [
		"1",
		"2",
		"0",
	]);
});
test("test_sort_orders_serialized_time", async (t) => {
	assert.deepEqual(
		await sortedRowKeys(t, "time", [
			"1900-01-01T12:00:00",
			"1900-01-01T09:00:00",
			"1900-01-01T00:00:00",
			null,
		]),
		["2", "1", "0"],
	);
});

async function filteredDueDates(t, preopen = false) {
	const controls = await setupSorting(
		t,
		`<th data-column="assigned_to" data-ordering="categorical"><button data-toggle="filter">Assignee</button></th>
		<th data-column="due_date" data-ordering="date"><button data-toggle="filter">Due date</button></th>`,
		`<tr data-key="late"><td data-column="assigned_to" data-sort-value='{"a":"A"}'></td><td data-column="due_date" data-sort-value="30"></td></tr>
		<tr data-key="early"><td data-column="assigned_to" data-sort-value='{"b":"B"}'></td><td data-column="due_date" data-sort-value="10"></td></tr>
		<tr data-key="middle"><td data-column="assigned_to" data-sort-value='{"a":"A"}'></td><td data-column="due_date" data-sort-value="20"></td></tr>
		<tr data-key="undated"><td data-column="assigned_to" data-sort-value='{"b":"B"}'></td><td data-column="due_date"></td></tr>`,
	);
	const { toggle, visibleKeys } = controls;
	if (preopen) toggle("due_date");
	toggle("assigned_to");
	document.querySelector('input[name="a"]').click();
	assert.deepEqual(visibleKeys(), ["late", "middle"]);
	toggle("due_date");
	document.querySelector('input[value="asc"]').click();
	assert.deepEqual(visibleKeys(), ["middle", "late"]);
	return controls;
}

test("test_clear_filter_restores_rows_when_date_sort_first_opens_while_filtered", async (t) => {
	const { toggle, visibleKeys } = await filteredDueDates(t);
	toggle("assigned_to");
	assert.deepEqual(visibleKeys(), ["early", "middle", "late"]);
	toggle("due_date");
	assert.deepEqual(visibleKeys().sort(), [
		"early",
		"late",
		"middle",
		"undated",
	]);
});

test("test_clear_filter_restores_rows_after_sort_cache_refresh", async (t) => {
	const { sorting, toggle, visibleKeys } = await filteredDueDates(t, true);
	sorting.refreshRows();
	assert.deepEqual(visibleKeys(), ["middle", "late"]);
	toggle("assigned_to");
	assert.deepEqual(visibleKeys(), ["early", "middle", "late"]);
});

test("test_clear_filter_restores_rows_after_categorical_cell_edit", async (t) => {
	const { sorting, toggle, visibleKeys } = await filteredDueDates(t, true);
	const cell = document.querySelector(
		'tr[data-key="middle"] td[data-column="assigned_to"]',
	);
	cell.dataset.sortValue = '{"b":"B"}';
	sorting.updateCell(cell);
	assert.deepEqual(visibleKeys(), ["late"]);
	toggle("assigned_to");
	assert.deepEqual(visibleKeys(), ["early", "middle", "late"]);
});

function rowHtml(key, name = "Original") {
	return (
		'<tr lp-entity data-key="' +
		key +
		'">' +
		'<td data-column="name" data-editable="true" data-edit-value="' +
		JSON.stringify(name).replaceAll('"', "&quot;") +
		'">' +
		name +
		"</td>" +
		'<td data-column="description" data-editable="true" data-edit-value="&quot;Description&quot;">Description</td>' +
		'<td data-column="flag" data-editable="true" data-edit-value="false">No</td></tr>'
	);
}

function response(html) {
	return {
		ok: true,
		html: new DOMParser().parseFromString(html, "text/html"),
	};
}

async function setup(t, { load, patch, transition, expectedErrors = [] } = {}) {
	let editor;
	let table;
	const errors = [];
	t.after(() => {
		editor?.destroy();
		table?.destroy();
		assert.deepEqual(errors, expectedErrors);
	});
	createBrowser(t, {
		html:
			'<main><button lp-show="table:TableEditor">Quick Edit</button>' +
			'<table id="table"><tbody data-widget="IndexTable" loaded>' +
			rowHtml("one") +
			rowHtml("two") +
			"</tbody></table></main>",
	});
	const { getFormElement } = await import(
		"../../src/script/elements/loader.ts"
	);
	const { IndexTable } = await import(
		"../../src/script/widgets/tables/indexTable.ts"
	);
	const fields = [];
	const requests = [];
	const mocks = {
		"../../src/script/elements/loader.ts": {
			getFormElement: async (...args) => {
				if (load) await load(...args);
				const element = await getFormElement(...args);
				t.mock.method(element, "destroy");
				fields.push(element);
				return element;
			},
		},
		"../../src/script/shared/request.ts": {
			request: {
				patch: (route, payload) => {
					requests.push({ route, payload });
					assert.ok(patch, "Unexpected PATCH");
					return patch(route, payload);
				},
			},
		},
		"../../src/script/shared/errors.ts": {
			captureError: (error) => errors.push(error),
		},
	};
	if (transition) {
		mocks["../../src/script/shared/transitions.ts"] = {
			withTransition: transition,
		};
	}
	const { TableEditor } = await esmock.strict(
		"../../src/script/widgets/tables/editor.ts",
		mocks,
	);
	const view = {
		elt: document.querySelector("main"),
		mobile: false,
		addFlash() {},
	};
	const columns = [
		{ field: "name", schema: { type: "input", input: "text" } },
		{ field: "description", schema: { type: "input", input: "text" } },
		{ field: "flag", schema: { type: "checkbox" } },
	];
	const beforeDetach = new Set();
	const rowsCommitted = new Set();
	const component = {
		elt: document.querySelector("table"),
		view,
		kind: "page",
		widgets: {},
		preload: () => columns,
		loadWidget: async (name) => component.widgets[name],
		onBeforeRowsDetach(cb) {
			beforeDetach.add(cb);
			return () => beforeDetach.delete(cb);
		},
		emitBeforeRowsDetach(rows) {
			const filtered = rows.filter(Boolean);
			for (const cb of beforeDetach) cb(filtered);
		},
		onRowsCommitted(cb) {
			rowsCommitted.add(cb);
			return () => rowsCommitted.delete(cb);
		},
		emitRowsCommitted(detail) {
			for (const cb of rowsCommitted) cb(detail);
		},
	};
	table = new IndexTable({
		component,
		view,
		target: document.querySelector("tbody"),
	});
	component.widgets.IndexTable = table;
	table.init();
	editor = new TableEditor({ component, view, visible: true });
	component.widgets.TableEditor = editor;
	await editor.init();
	return {
		editor,
		table,
		component,
		view,
		fields,
		requests,
		cell: (column = "name", key = "one") =>
			document.querySelector(
				`tr[data-key="${key}"] td[data-column="${column}"]`,
			),
	};
}

function close(editor) {
	editor.visible = false;
	editor.postreconcile();
}

async function open(editor) {
	editor.visible = true;
	await editor.prereconcile();
	editor.postreconcile();
}

test("test_table_editor_close_discards_late_input_and_checkbox_fields", async (t) => {
	const gate = deferred();
	const { editor, cell, fields } = await setup(t, { load: () => gate.promise });
	const opening = editor._open(cell());
	const checkboxes = editor.refreshCheckboxes();
	close(editor);
	gate.resolve();
	await Promise.all([opening, checkboxes]);
	assert.equal(document.querySelectorAll("td input").length, 0);
	assert.equal(cell().textContent, "Original");
	assert.equal(editor.activeEdit, null);
	assert.equal(editor.checkboxEdits.size, 0);
	assert.equal(fields.length, 3);
	for (const field of fields) assert.equal(field.destroy.mock.callCount(), 1);
	await open(editor);
	await editor._open(cell());
	assert.equal(cell().querySelector("input").value, "Original");
});

test("test_table_editor_rechecks_ownership_in_queued_commits", async (t) => {
	const queued = [];
	const queuedOpen = deferred();
	const queuedCheckboxes = deferred();
	const { editor, cell, fields } = await setup(t, {
		transition: (commit, { label }) => {
			const gate = deferred();
			queued.push(() => {
				commit();
				gate.resolve();
			});
			if (label.endsWith("open-cell")) queuedOpen.resolve();
			else queuedCheckboxes.resolve();
			return gate.promise;
		},
	});
	const opening = editor._open(cell());
	const checkboxes = editor.refreshCheckboxes();
	await Promise.all([queuedOpen.promise, queuedCheckboxes.promise]);
	close(editor);
	await open(editor);
	for (const commit of queued) commit();
	await Promise.all([opening, checkboxes]);
	assert.equal(cell().querySelector("input"), null);
	assert.equal(document.querySelectorAll("input[type=checkbox]").length, 2);
	assert.equal(editor.activeEdit, null);
	for (const field of fields.slice(0, 3))
		assert.equal(field.destroy.mock.callCount(), 1);
});

test("test_table_editor_latest_cell_open_owns_the_only_editor", async (t) => {
	const first = deferred();
	const second = deferred();
	const { editor, cell, fields } = await setup(t, {
		load: (_renderer, schema) =>
			schema.id === "name" ? first.promise : second.promise,
	});
	const openingFirst = editor._open(cell());
	const openingSecond = editor._open(cell("description"));
	second.resolve();
	await openingSecond;
	first.resolve();
	await openingFirst;
	assert.equal(document.querySelectorAll("td input").length, 1);
	assert.equal(
		cell("description").querySelector("input"),
		document.activeElement,
	);
	assert.equal(cell().textContent, "Original");
	const discarded = fields.find((field) => field.schema.id === "name");
	assert.equal(discarded.destroy.mock.callCount(), 1);
});

test("test_table_checkbox_batches_release_superseded_and_failed_fields", async (t) => {
	const gate = deferred();
	const failure = new Error("Field import failed");
	let fail = false;
	let attempt = 0;
	const { editor, fields } = await setup(t, {
		load: async () => {
			await gate.promise;
			if (fail && attempt++ === 0) throw failure;
		},
		expectedErrors: [failure],
	});
	const first = editor.refreshCheckboxes();
	const second = editor.refreshCheckboxes();
	gate.resolve();
	await Promise.all([first, second]);
	assert.equal(document.querySelectorAll("input[type=checkbox]").length, 2);
	close(editor);
	assert.equal(fields.length, 4);
	for (const field of fields) assert.equal(field.destroy.mock.callCount(), 1);
	fail = true;
	editor.visible = true;
	await editor.refreshCheckboxes();
	assert.equal(document.querySelectorAll("input[type=checkbox]").length, 0);
	for (const field of fields) assert.equal(field.destroy.mock.callCount(), 1);
});

test("test_table_save_after_close_preserves_newer_edit_and_focus", async (t) => {
	let gate;
	const { editor, cell, requests } = await setup(t, {
		patch: () => gate.promise,
	});
	for (const successful of [true, false]) {
		await open(editor);
		await editor._open(cell());
		cell().querySelector("input").value = successful
			? "Accepted"
			: "Rejected attempt";
		gate = deferred();
		const saving = editor._commit(cell());
		close(editor);
		await open(editor);
		await editor._open(cell("description"));
		const newerInput = cell("description").querySelector("input");
		newerInput.value = "Unsaved newer draft";
		gate.resolve(
			successful ? response("Accepted") : { ok: false, error: "Save rejected" },
		);
		assert.equal(await saving, successful);
		assert.equal(editor.activeEdit.cell, cell("description"));
		assert.equal(document.activeElement, newerInput);
		assert.equal(newerInput.value, "Unsaved newer draft");
		assert.equal(cell().hasAttribute("inert"), false);
		if (successful) assert.equal(cell().dataset.editValue, '"Accepted"');
		else
			assert.equal(
				cell().querySelector("[role=alert]").textContent,
				"Save rejected",
			);
		close(editor);
	}
	assert.equal(requests.length, 2);
});

test("test_table_pending_save_is_shared_and_blocks_same_cell_reentry", async (t) => {
	const gate = deferred();
	const { editor, cell, requests } = await setup(t, {
		patch: () => gate.promise,
	});
	await editor._open(cell());
	cell().querySelector("input").value = "Submitted snapshot";
	const first = editor._commit(cell());
	const second = editor._commit(cell());
	assert.equal(requests.length, 1);
	assert.equal(cell().getAttribute("aria-busy"), "true");
	assert.equal(cell().hasAttribute("inert"), true);
	cell().querySelector("input").value = "Later programmatic change";
	assert.equal(requests[0].payload.value, "Submitted snapshot");
	close(editor);
	editor.visible = true;
	await editor._open(cell());
	assert.equal(cell().querySelector("input"), null);
	gate.resolve(response("Submitted snapshot"));
	assert.deepEqual(await Promise.all([first, second]), [true, true]);
	await editor._open(cell());
	assert.equal(cell().querySelector("input").value, "Submitted snapshot");
});

test("test_table_save_failure_keeps_current_draft_and_allows_retry", async (t) => {
	const failure = new Error("Network failed");
	let attempt = 0;
	const { editor, cell, requests } = await setup(t, {
		patch: async () => {
			if (attempt++ === 0) throw failure;
			return response("Retried draft");
		},
		expectedErrors: [failure],
	});
	await editor._open(cell());
	const input = cell().querySelector("input");
	input.value = "Retried draft";
	assert.equal(await editor._commit(cell()), false);
	assert.equal(cell().querySelector("input"), input);
	assert.equal(input.value, "Retried draft");
	assert.equal(cell().hasAttribute("inert"), false);
	assert.match(
		cell().querySelector("[role=alert]").textContent,
		/Could not save/,
	);
	assert.equal(await editor._commit(cell()), true);
	assert.equal(requests.length, 2);
	assert.equal(cell().querySelector("input"), null);
	assert.equal(cell().dataset.editValue, '"Retried draft"');
});

test("test_table_checkbox_save_can_finish_with_editor_closed_or_reopened", async (t) => {
	let gate;
	const { editor, cell } = await setup(t, { patch: () => gate.promise });
	for (const reopen of [false, true]) {
		await open(editor);
		const checkbox = cell("flag").querySelector("input");
		checkbox.checked = !checkbox.checked;
		const value = checkbox.checked;
		gate = deferred();
		const saving = editor._commitCheckbox(cell("flag"));
		close(editor);
		if (reopen) {
			await open(editor);
			assert.equal(cell("flag").querySelector("input"), null);
		}
		gate.resolve(response(value ? "Yes" : "No"));
		assert.equal(await saving, true);
		assert.equal(cell("flag").dataset.editValue, JSON.stringify(value));
		if (reopen) {
			await editor.refreshCheckboxes();
			assert.equal(cell("flag").querySelector("input").checked, value);
		} else {
			assert.equal(cell("flag").querySelector("input"), null);
			assert.equal(cell("flag").textContent, value ? "Yes" : "No");
		}
		close(editor);
		assert.equal(
			cell("flag").querySelector("[data-role=quick-edit-saved]"),
			null,
		);
	}
});

test("test_table_saved_timers_cannot_clear_newer_save_or_survive_destroy", async (t) => {
	const { editor, cell } = await setup(t, {
		patch: async () => response("Saved"),
	});
	const clock = useClock(t);
	await editor._open(cell());
	cell().querySelector("input").value = "First";
	await editor._commit(cell());
	clock.tick(600);
	await editor._open(cell());
	cell().querySelector("input").value = "Second";
	await editor._commit(cell());
	clock.tick(600);
	assert.equal(cell().dataset.editState, "saved");
	assert.ok(cell().querySelector("[data-role=quick-edit-saved]"));
	clock.tick(600);
	assert.equal(cell().dataset.editState, undefined);
	assert.equal(cell().querySelector("[data-role=quick-edit-saved]"), null);
	await editor._open(cell());
	cell().querySelector("input").value = "Third";
	await editor._commit(cell());
	editor.destroy();
	const afterDestroy = cell().outerHTML;
	clock.tick(5000);
	assert.equal(cell().outerHTML, afterDestroy);
	assert.equal(cell().querySelector("[data-role=quick-edit-saved]"), null);
});

test("test_table_refresh_releases_replaced_and_removed_edits", async (t) => {
	const { editor, table, cell, fields } = await setup(t);
	for (const delta of [true, false]) {
		table.target.innerHTML = rowHtml("one") + rowHtml("two");
		await open(editor);
		await editor._open(cell());
		const owned = fields.filter(
			(field) => field.destroy.mock.callCount() === 0,
		);
		assert.equal(owned.length, 3);
		if (delta) {
			table.refreshDelta({
				remove: ["two"],
				upsert: [{ key: "one", html: rowHtml("one", "Refreshed") }],
				order: ["one"],
			});
		} else {
			table.refresh(
				response(
					`<table><tbody>${rowHtml("one", "Refreshed")}</tbody></table>`,
				),
			);
		}
		for (const field of owned) assert.equal(field.destroy.mock.callCount(), 1);
		await editor.refreshCheckboxes();
		assert.equal(cell().textContent, "Refreshed");
		assert.equal(editor.activeEdit, null);
		assert.equal(document.querySelectorAll("input[type=checkbox]").length, 1);
		assert.equal(cell("name", "two"), null);
		close(editor);
	}
});

test("test_table_refresh_rejects_pending_fields_and_save_results", async (t) => {
	const loading = deferred();
	const saving = deferred();
	const { editor, table, cell } = await setup(t, {
		load: (_renderer, schema) =>
			schema.type === "input" ? loading.promise : undefined,
		patch: () => saving.promise,
	});
	const opening = editor._open(cell());
	const replace = (name) =>
		table.refreshDelta({
			upsert: [{ key: "one", html: rowHtml("one", name) }],
			order: ["one", "two"],
		});
	replace("Replacement");
	loading.resolve();
	await opening;
	assert.equal(cell().querySelector("input"), null);
	await editor._open(cell());
	cell().querySelector("input").value = "Obsolete save";
	const pending = editor._commit(cell());
	replace("Authoritative row");
	saving.resolve(response("Obsolete save"));
	assert.equal(await pending, false);
	assert.equal(cell().textContent, "Authoritative row");
	assert.equal(cell().dataset.editValue, '"Authoritative row"');
	assert.equal(cell().querySelector("[data-role=quick-edit-saved]"), null);
	await editor.refreshCheckboxes();
});

test("test_table_refresh_preserves_edits_in_unchanged_rows", async (t) => {
	const { editor, table, cell } = await setup(t);
	await open(editor);
	await editor._open(cell());
	const input = cell().querySelector("input");
	const checkbox = cell("flag").querySelector("input");
	input.value = "Keep this draft";
	table.refreshDelta({
		upsert: [{ key: "two", html: rowHtml("two", "Changed elsewhere") }],
		order: ["one", "two"],
	});
	await editor.refreshCheckboxes();
	assert.equal(cell().querySelector("input"), input);
	assert.equal(input.value, "Keep this draft");
	assert.equal(editor.activeEdit.cell, cell());
	assert.equal(cell("flag").querySelector("input"), checkbox);
	assert.equal(cell("name", "two").textContent, "Changed elsewhere");
});

test("test_table_editor_destroy_releases_fields_listeners_and_pending_work", async (t) => {
	const gate = deferred();
	const { editor, table, cell, fields } = await setup(t, {
		patch: () => gate.promise,
	});
	const remove = t.mock.method(table.target, "removeEventListener");
	await open(editor);
	await editor._open(cell());
	cell().querySelector("input").value = "Pending";
	const pending = editor._commit(cell());
	editor.destroy();
	editor.destroy();
	const afterDestroy = table.target.innerHTML;
	gate.resolve(response("Too late"));
	assert.equal(await pending, false);
	assert.equal(table.target.innerHTML, afterDestroy);
	assert.equal(table.target.querySelector("input"), null);
	assert.deepEqual(
		remove.mock.calls.map(({ arguments: args }) => args[0]).sort(),
		["change", "click", "deactivate", "keydown"],
	);
	for (const field of fields) assert.equal(field.destroy.mock.callCount(), 1);
	await editor.init();
	await editor._open(cell());
	assert.equal(table.target.querySelector("input"), null);
});

test("test_table_refresh_releases_rows_already_removed_by_the_view", async (t) => {
	const { editor, table, cell } = await setup(t);
	await open(editor);
	await editor._open(cell());
	const oldField = editor.activeEdit.element;
	cell().querySelector("input").value = "Removed draft";
	// Deletion reconciliation removes the entity before committing row deltas.
	cell().closest("tr").remove();
	table.refreshDelta({ remove: ["one"], order: ["two"] });
	await editor.refreshCheckboxes();
	await editor._open(cell("name", "two"));
	assert.equal(oldField.destroy.mock.callCount(), 1);
	assert.equal(cell("name", "two").querySelector("input").value, "Original");
	assert.equal(editor.activeEdit.cell, cell("name", "two"));
});

test("test_table_editor_destroy_during_init_or_field_load_cannot_attach", async (t) => {
	const gate = deferred();
	const { editor, table, cell, component, fields } = await setup(t, {
		load: () => gate.promise,
	});
	const opening = editor._open(cell());
	editor.destroy();
	gate.resolve();
	await opening;
	assert.equal(cell().querySelector("input"), null);
	assert.equal(fields[0].destroy.mock.callCount(), 1);
	const rows = deferred();
	component.loadWidget = () => rows.promise;
	const late = new editor.constructor({
		component,
		view: component.view,
		visible: true,
	});
	const add = t.mock.method(table.target, "addEventListener");
	const initialization = late.init();
	late.destroy();
	rows.resolve(table);
	await initialization;
	assert.equal(add.mock.callCount(), 0);
});

test("test_table_sorting_destroy_removes_controls_and_rejects_queued_toggles", async (t) => {
	createBrowser(t);
	const queued = [];
	const { TableSorting } = await esmock.strict(
		"../../src/script/widgets/tables/sorting.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: (commit) => {
					const gate = deferred();
					queued.push(() => {
						commit();
						gate.resolve();
					});
					return gate.promise;
				},
			},
		},
	);
	for (const mobile of [false, true]) {
		sessionStorage.clear();
		document.body.innerHTML =
			'<main><table><thead><tr><th data-column="name" data-ordering="lexical">' +
			'<button data-toggle="filter">Sort</button></th></tr><tr data-widget="TableSorting"></tr></thead>' +
			"<tbody>" +
			rowHtml("one") +
			"</tbody></table>" +
			'<div id="mobile-controls"><div data-column="name"><button data-toggle="filter">Sort</button></div></div></main>';
		const view = {
			elt: document.querySelector("main"),
			hash: "sort-test",
			mobile,
		};
		const component = {
			elt: document.querySelector("table"),
			preload: () => [],
		};
		const attributes = {
			view,
			component,
			target: document.querySelector("[data-widget=TableSorting]"),
		};
		const sorting = new TableSorting(attributes);
		sorting.init();
		const saved = JSON.stringify({
			lastReorderColumn: "name",
			sorts: { name: { value: "asc" } },
		});
		sessionStorage.setItem("sorts-sort-test", saved);
		assert.equal(
			document.querySelectorAll("[data-sorts]").length,
			0,
			"does not eagerly build hidden sort bars before toggle or saved restore",
		);
		view.elt.dispatchEvent(
			new CustomEvent("toggle-column-filter", { detail: { column: "name" } }),
		);
		assert.equal(queued.length, 1);
		sorting.destroy();
		sorting.destroy();
		queued.shift()();
		view.elt.dispatchEvent(
			new CustomEvent("toggle-column-filter", { detail: { column: "name" } }),
		);
		sorting.init();
		sorting.reset();
		sorting.refreshRows();
		assert.equal(queued.length, 0);
		assert.equal(document.querySelectorAll("[data-sorts]").length, 0);
		assert.equal(sessionStorage.getItem("sorts-sort-test"), saved);
		const replacement = new TableSorting(attributes);
		replacement.init();
		assert.equal(document.querySelectorAll("[data-sorts]").length, 1);
		assert.equal(document.querySelector('input[value="asc"]').checked, true);
		replacement.destroy();
	}
});

test("test_table_sorting_date_and_time_labels_and_mobile_status_states", async (t) => {
	createBrowser(t);
	const { TableSorting } = await esmock.strict(
		"../../src/script/widgets/tables/sorting.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: (commit) => {
					commit();
					return Promise.resolve();
				},
			},
		},
	);

	document.body.innerHTML =
		"<main><table><thead><tr>" +
		'<th data-column="modified" data-ordering="date"><span data-role="title">Modified</span><button data-toggle="filter">Sort</button></th>' +
		'<th data-column="start_time" data-ordering="time"><span data-role="title">Start</span><button data-toggle="filter">Sort</button></th>' +
		'</tr><tr data-widget="TableSorting"></tr></thead><tbody>' +
		'<tr data-key="old"><td data-column="modified" data-sort-value="100">Jan 1</td><td data-column="start_time" data-sort-value="60">09:00</td></tr>' +
		'<tr data-key="new"><td data-column="modified" data-sort-value="200">Feb 1</td><td data-column="start_time" data-sort-value="120">10:00</td></tr>' +
		"</tbody></table>" +
		'<div id="mobile-controls">' +
		'<div data-column="modified"><span data-role="sort-status" data-visible="false"></span><button data-toggle="filter" data-active="false" data-expanded="false" aria-expanded="false">Sort</button></div>' +
		'<div data-column="start_time"><span data-role="sort-status" data-visible="false"></span><button data-toggle="filter" data-active="false" data-expanded="false" aria-expanded="false">Sort</button></div>' +
		"</div></main>";

	const view = {
		elt: document.querySelector("main"),
		hash: "date-time-sort",
		mobile: true,
	};
	const component = {
		elt: document.querySelector("table"),
		preload: () => [],
	};
	const sorting = new TableSorting({
		view,
		component,
		target: document.querySelector("[data-widget=TableSorting]"),
	});
	sorting.init();

	const modToggle = document.querySelector(
		'#mobile-controls [data-column="modified"] button[data-toggle="filter"]',
	);
	const modStatus = document.querySelector(
		'#mobile-controls [data-column="modified"] [data-role="sort-status"]',
	);
	view.elt.dispatchEvent(
		new CustomEvent("toggle-column-filter", { detail: { column: "modified" } }),
	);
	assert.equal(modToggle.dataset.expanded, "true");
	assert.equal(modToggle.getAttribute("aria-expanded"), "true");
	assert.equal(modToggle.dataset.active, "false");
	assert.equal(modStatus.dataset.visible, "false");

	const modLabels = Array.from(
		document.querySelectorAll('#mobile-controls [data-sorts="modified"] label'),
		(elt) => elt.textContent.trim(),
	);
	assert.deepEqual(modLabels, ["None", "Oldest → Newest", "Newest → Oldest"]);
	assert.equal(
		document.querySelector('#mobile-controls [data-sorts="start_time"]'),
		null,
	);
	view.elt.dispatchEvent(
		new CustomEvent("toggle-column-filter", {
			detail: { column: "start_time" },
		}),
	);

	const timeLabels = Array.from(
		document.querySelectorAll(
			'#mobile-controls [data-sorts="start_time"] label',
		),
		(elt) => elt.textContent.trim(),
	);
	assert.deepEqual(timeLabels, [
		"None",
		"Earliest → Latest",
		"Latest → Earliest",
	]);

	const descRadio = document.querySelector(
		'#mobile-controls [data-sorts="modified"] input[value="desc"]',
	);
	descRadio.checked = true;
	descRadio.dispatchEvent(new Event("change", { bubbles: true }));

	assert.equal(modToggle.dataset.active, "true");
	assert.equal(modStatus.dataset.visible, "true");
	assert.equal(modStatus.textContent, "Newest → Oldest");
	assert.deepEqual(
		Array.from(document.querySelectorAll("tbody tr"), (tr) => tr.dataset.key),
		["new", "old"],
	);

	sorting.reset();
	assert.equal(modToggle.dataset.active, "false");
	assert.equal(modToggle.dataset.expanded, "false");
	assert.equal(modStatus.dataset.visible, "false");
	sorting.destroy();
});

test("test_table_sorting_disables_active_visibility_panel_when_opening", async (t) => {
	createBrowser(t);
	const { TableSorting } = await esmock.strict(
		"../../src/script/widgets/tables/sorting.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: (commit) => {
					commit();
					return Promise.resolve();
				},
			},
		},
	);

	document.body.innerHTML =
		"<main><table id='table' data-open='TableVisibility'><thead><tr>" +
		'<th data-column="name" data-ordering="lexical"><span data-role="title">Name</span><button data-toggle="filter">Sort</button></th>' +
		'</tr><tr data-widget="TableVisibility" data-visible="true"></tr>' +
		'<tr data-widget="TableSorting" data-visible="false"></tr></thead>' +
		`<tbody>${rowHtml("one")}</tbody></table></main>`;

	const visibilityTarget = document.querySelector(
		"[data-widget='TableVisibility']",
	);
	const sortingTarget = document.querySelector("[data-widget='TableSorting']");
	const visibility = {
		name: "TableVisibility",
		target: visibilityTarget,
		visible: true,
		disable() {
			this.visible = false;
		},
		reconcile() {
			this.target.dataset.visible = this.visible ? "true" : "false";
		},
	};
	const view = {
		elt: document.querySelector("main"),
		hash: "handoff-test",
		mobile: false,
	};
	const component = {
		elt: document.querySelector("#table"),
		active: visibility,
		widgets: { TableVisibility: visibility },
		preload: () => [],
		render(visible) {
			Object.values(this.widgets).forEach((widget) => {
				widget?.reconcile?.();
			});
			this.elt.dataset.open = visible ? this.active?.name || "true" : "false";
		},
	};
	const sorting = new TableSorting({
		view,
		component,
		target: sortingTarget,
		name: "TableSorting",
		visible: false,
		modified: false,
		enable() {
			this.visible = true;
		},
		disable() {
			this.visible = false;
		},
		reconcile() {
			this.target.dataset.visible = this.visible ? "true" : "false";
		},
	});
	component.widgets.TableSorting = sorting;
	sorting.init();

	view.elt.dispatchEvent(
		new CustomEvent("toggle-column-filter", { detail: { column: "name" } }),
	);
	assert.equal(visibility.visible, false);
	assert.equal(visibilityTarget.dataset.visible, "false");
	assert.equal(component.active, sorting);
	assert.equal(sorting.visible, true);
	assert.equal(component.elt.dataset.open, "TableSorting");
	sorting.destroy();
});

test("test_entity_index_syncs_table_scroll_overflow_attribute", async (t) => {
	createBrowser(t, {
		html: '<div lp-view data-index="tasks"><div data-role="table-scroll" data-overflow-x="false"><table id="table"></table></div></div>',
	});
	window.matchMedia = () => ({
		matches: false,
		addEventListener() {},
		removeEventListener() {},
	});
	const { default: EntityIndex } = await import(
		"../../src/script/views/base/index.ts"
	);

	const root = document.querySelector("[lp-view]");
	const wrapper = document.querySelector("[data-role='table-scroll']");
	const tableElt = document.querySelector("#table");
	const wrapperWidth = 800;
	let tableWidth = 800;
	Object.defineProperty(wrapper, "clientWidth", {
		configurable: true,
		get: () => wrapperWidth,
	});
	Object.defineProperty(tableElt, "scrollWidth", {
		configurable: true,
		get: () => tableWidth,
	});

	const view = new EntityIndex(root);
	const queued = [];
	const canceled = [];
	try {
		view._syncTableScrollOverflow(tableElt);
		assert.equal(wrapper.dataset.overflowX, "false");

		tableWidth = 1120;
		view._syncTableScrollOverflow(tableElt);
		assert.equal(wrapper.dataset.overflowX, "true");
		assert.equal(wrapper.dataset.scrolledX, "false");

		wrapper.scrollLeft = 48;
		view._syncTableScrolledX(wrapper);
		assert.equal(wrapper.dataset.scrolledX, "true");

		view.mobile = true;
		view._syncTableScrollOverflow(tableElt);
		assert.equal(wrapper.dataset.overflowX, "false");
		assert.equal(wrapper.dataset.scrolledX, "false");

		view.mobile = false;
		tableWidth = 800;
		view._syncTableScrollOverflow(tableElt);
		assert.equal(wrapper.dataset.overflowX, "false");

		globalThis.requestAnimationFrame = (callback) => {
			queued.push(callback);
			return queued.length;
		};
		globalThis.cancelAnimationFrame = (id) => {
			canceled.push(id);
		};
		tableWidth = 1120;
		view._scheduleTableScrollOverflow(tableElt);
		view._scheduleTableScrollOverflow(tableElt);
		assert.equal(queued.length, 1);
		assert.equal(wrapper.dataset.overflowX, "false");
		queued[0](0);
		assert.equal(wrapper.dataset.overflowX, "true");

		tableWidth = 800;
		view._scheduleTableScrollOverflow(tableElt);
		assert.equal(queued.length, 2);
	} finally {
		view.destroy();
	}
	assert.deepEqual(canceled, [2]);
});

test("test_entity_index_toggles_full_width_without_persisting_state", async (t) => {
	createBrowser(t, {
		html: `
			<div lp-view data-index="category">
				<div data-role="table-scroll" data-overflow-x="true">
					<table id="table">
						<thead>
							<tr data-role="column-header">
								<th data-column="name">Name</th>
								<th data-column="selector">
									<button type="button"
										data-role="table-expand"
										data-active="false"
										aria-pressed="false"
										aria-label="Expand to full width"
										title="Expand to full width">
										<span class="icon" data-icon="maximize"></span>
										<span class="icon" data-icon="minimize"></span>
									</button>
								</th>
							</tr>
						</thead>
					</table>
				</div>
			</div>
		`,
	});
	window.matchMedia = () => ({
		matches: false,
		addEventListener() {},
		removeEventListener() {},
	});
	const { default: EntityIndex } = await import(
		"../../src/script/views/base/index.ts"
	);

	const root = document.querySelector("[lp-view]");
	const wrapper = document.querySelector("[data-role='table-scroll']");
	const tableElt = document.querySelector("#table");
	const button = document.querySelector("button[data-role='table-expand']");
	const icon = button.querySelector("[data-icon='maximize']");

	Object.defineProperty(wrapper, "clientWidth", {
		configurable: true,
		get: () => (root.dataset.fullWidth === "true" ? 1600 : 1200),
	});
	Object.defineProperty(tableElt, "scrollWidth", {
		configurable: true,
		get: () => 1400,
	});

	const view = new EntityIndex(root);
	try {
		assert.equal(root.dataset.fullWidth, undefined);
		assert.equal(window.localStorage.length, 0);

		const expandEvent = new window.MouseEvent("click", {
			bubbles: true,
			cancelable: true,
		});
		Object.defineProperty(expandEvent, "target", { value: icon });
		view._click(expandEvent);
		await new Promise((resolve) => setImmediate(resolve));

		assert.equal(expandEvent.defaultPrevented, true);
		assert.equal(root.dataset.fullWidth, "true");
		assert.equal(button.dataset.active, "true");
		assert.equal(button.getAttribute("aria-pressed"), "true");
		assert.equal(button.getAttribute("aria-label"), "Exit full width");
		assert.equal(button.title, "Exit full width");
		assert.equal(wrapper.dataset.overflowX, "false");
		assert.equal(window.localStorage.length, 0);

		const collapseEvent = new window.MouseEvent("click", {
			bubbles: true,
			cancelable: true,
		});
		Object.defineProperty(collapseEvent, "target", { value: button });
		view._click(collapseEvent);
		await new Promise((resolve) => setImmediate(resolve));

		assert.equal(root.dataset.fullWidth, "false");
		assert.equal(button.dataset.active, "false");
		assert.equal(button.getAttribute("aria-pressed"), "false");
		assert.equal(button.getAttribute("aria-label"), "Expand to full width");
		assert.equal(button.title, "Expand to full width");
		assert.equal(wrapper.dataset.overflowX, "true");
		assert.equal(window.localStorage.length, 0);
	} finally {
		view.destroy();
	}
});

test("test_toggle_reopens_mobile_controls_when_dom_target_is_hidden", async (t) => {
	createBrowser(t, {
		html:
			'<div lp-view data-index="forms">' +
			'<button type="button" lp-show="table:MobileTableControls" data-toggle="true">Controls</button>' +
			'<div id="mobile-controls" data-widget="MobileTableControls" data-visible="false"></div>' +
			'<div data-role="table-scroll" data-overflow-x="false"><table id="table" lp-component data-preload="{}"><thead><tr><th>Name</th></tr></thead><tbody></tbody></table></div>' +
			"</div>",
	});
	window.matchMedia = () => ({
		matches: true,
		addEventListener() {},
		removeEventListener() {},
	});
	const { default: Core } = await import("../../src/script/views/base/core.ts");

	const root = document.querySelector("[lp-view]");
	const trigger = document.querySelector(
		"button[lp-show='table:MobileTableControls']",
	);
	const mobileControls = document.querySelector("#mobile-controls");
	const view = new Core(root);
	await view.init();

	try {
		const table = view.getComponent(document.querySelector("#table"));
		const widget = {
			name: "MobileTableControls",
			target: mobileControls,
			visible: true,
			modified: false,
			enable() {
				this.modified = true;
				this.visible = true;
			},
			disable() {
				this.modified = true;
				this.visible = false;
			},
			async prepareReconcile() {},
			reconcile() {
				this.target.dataset.visible = this.visible ? "true" : "false";
			},
		};
		table.widgets.MobileTableControls = widget;
		table.active = widget;

		await view.renderComponent(trigger);
		assert.equal(widget.visible, true);
		assert.equal(mobileControls.dataset.visible, "true");
	} finally {
		view.destroy();
	}
});

test("test_index_table_apply_filtered_rows_initializes_sorting_lazily", async (t) => {
	createBrowser(t, {
		html: '<div lp-view><table id="project-tasks-table" data-kind="task"><thead><tr><th data-column="name">Name</th></tr></thead><tbody></tbody></table></div>',
	});
	const { IndexTable } = await import(
		"../../src/script/widgets/tables/indexTable.ts"
	);
	const tbody = document.querySelector("tbody");
	const tableEl = document.querySelector("#project-tasks-table");
	const rowsCommitted = new Set();
	const sortingEvents = [];
	const sortingWidget = {
		initialized: false,
		async init() {
			this.initialized = true;
			sortingEvents.push("init");
			component.onRowsCommitted(() => this.refreshRows());
		},
		refreshRows() {
			sortingEvents.push("refreshRows");
		},
	};
	const component = {
		name: "table",
		elt: tableEl,
		widgets: {},
		onRowsCommitted(cb) {
			rowsCommitted.add(cb);
			return () => rowsCommitted.delete(cb);
		},
		emitRowsCommitted(detail) {
			for (const cb of rowsCommitted) cb(detail);
		},
		async loadWidget(name) {
			assert.equal(name, "TableSorting");
			sortingEvents.push("loadWidget");
			this.widgets.TableSorting = sortingWidget;
			return sortingWidget;
		},
		async load() {},
	};
	const indexTable = new IndexTable({
		target: tbody,
		component,
		view: { elt: document.querySelector("[lp-view]"), addFlash() {} },
	});
	try {
		const doc1 = new DOMParser().parseFromString(
			'<table><tbody><tr lp-entity data-key="t1"><td data-column="name">One</td></tr></tbody></table>',
			"text/html",
		);
		assert.equal(indexTable.applyFilteredRows(doc1), 1);
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.deepEqual(sortingEvents, ["loadWidget", "init"]);

		const doc2 = new DOMParser().parseFromString(
			'<table><tbody><tr lp-entity data-key="t2"><td data-column="name">Two</td></tr></tbody></table>',
			"text/html",
		);
		assert.equal(indexTable.applyFilteredRows(doc2), 1);
		assert.deepEqual(sortingEvents, ["loadWidget", "init", "refreshRows"]);
	} finally {
		indexTable.destroy();
	}
});

test("test_table_sorting_lazy_categorical_toggles_and_targeted_cell_update", async (t) => {
	createBrowser(t);
	const { TableSorting } = await esmock.strict(
		"../../src/script/widgets/tables/sorting.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: (commit) => {
					commit();
					return Promise.resolve();
				},
			},
		},
	);
	document.body.innerHTML =
		"<main><table><thead><tr>" +
		'<th data-column="completed" data-ordering="boolean"><span data-role="title">Completed</span><button data-toggle="filter">Sort</button></th>' +
		'<th data-column="tags" data-ordering="categorical"><span data-role="title">Tags</span><button data-toggle="filter">Sort</button></th>' +
		'<th data-column="empty_tags" data-ordering="categorical"><span data-role="title">Empty</span><button data-toggle="filter">Sort</button></th>' +
		'</tr><tr data-widget="TableSorting"></tr></thead><tbody>' +
		'<tr data-key="a"><td data-column="completed" data-sort-value="false">No</td><td data-column="tags" data-sort-value=\'{"ops":"Ops"}\'>Ops</td><td data-column="empty_tags" data-sort-value="{}"></td></tr>' +
		'<tr data-key="b"><td data-column="completed" data-sort-value="true">Yes</td><td data-column="tags" data-sort-value="{}"></td><td data-column="empty_tags" data-sort-value="{}"></td></tr>' +
		"</tbody></table></main>";
	const view = {
		elt: document.querySelector("main"),
		hash: "lazy-sort",
		mobile: false,
	};
	const component = {
		elt: document.querySelector("table"),
		preload: () => [],
		render() {},
	};
	const sorting = new TableSorting({
		view,
		component,
		target: document.querySelector("[data-widget='TableSorting']"),
	});
	sorting.init();
	try {
		// Toggles reflect empty vs non-empty categorical columns without building DOM.
		assert.equal(document.querySelectorAll("[data-sorts]").length, 0);
		assert.equal(
			document.querySelector("th[data-column='tags'] button").dataset.visible,
			"true",
		);
		assert.equal(
			document.querySelector("th[data-column='empty_tags'] button").dataset
				.visible,
			"false",
		);

		// Open completed sort and filter to completed=true.
		view.elt.dispatchEvent(
			new CustomEvent("toggle-column-filter", {
				detail: { column: "completed" },
			}),
		);
		const completedContainer = document.querySelector(
			"[data-sorts='completed']",
		);
		assert.ok(completedContainer);
		const trueRadio = completedContainer.querySelector("input[value='true']");
		trueRadio.checked = true;
		trueRadio.dispatchEvent(new Event("change", { bubbles: true }));
		assert.equal(
			document.querySelector("tr[data-key='a']").dataset.visible,
			"false",
		);
		assert.equal(
			document.querySelector("tr[data-key='b']").dataset.visible,
			"true",
		);

		// Targeted updateCell re-evaluates completed without replacing the container DOM.
		const cellA = document.querySelector(
			"tr[data-key='a'] td[data-column='completed']",
		);
		cellA.dataset.sortValue = "true";
		sorting.updateCell(cellA);
		assert.equal(
			document.querySelector("[data-sorts='completed']"),
			completedContainer,
			"updateCell preserves sort container instead of rebuilding all columns",
		);
		assert.equal(
			document.querySelector("tr[data-key='a']").dataset.visible,
			"true",
		);
	} finally {
		sorting.destroy();
	}
});

test("test_index_table_clear_restores_detached_snapshot_in_zero_rtts_and_invalidates_on_dirty", async (t) => {
	createBrowser(t);
	const hadDocument = "Document" in globalThis;
	const prevDocument = globalThis.Document;
	globalThis.Document = window.Document;
	t.after(() => {
		if (hadDocument) globalThis.Document = prevDocument;
		else delete globalThis.Document;
	});
	const getCalls = [];
	mockFetch(t, ({ url }) => {
		getCalls.push(url.pathname);
		return new Response(
			'<table><tbody><tr lp-entity data-key="r-fresh"><td>Fresh</td></tr></tbody></table>',
			{
				status: 200,
				headers: { "content-type": "text/html" },
			},
		);
	});
	const { IndexTable } = await import(
		"../../src/script/widgets/tables/indexTable.ts"
	);

	document.body.innerHTML =
		'<main lp-view data-fingerprint="fp-1" data-collection-revision="rev-1">' +
		'<span data-role="table-row-count" data-for="table"></span>' +
		'<table id="table" data-kind="page"><thead><tr><th>Name</th></tr></thead>' +
		'<tbody data-route="/categories/c1/rows" loaded="">' +
		'<tr lp-entity data-key="p1"><td>Alpha 1</td></tr>' +
		'<tr lp-entity data-key="p2"><td>Beta 2</td></tr>' +
		'<tr lp-entity data-key="p3"><td>Beta 3</td></tr>' +
		"</tbody></table></main>";

	const viewElt = document.querySelector("[lp-view]");
	const tableEl = document.querySelector("#table");
	const tbody = tableEl.querySelector("tbody");
	let sortRefreshes = 0;
	let checkboxRefreshes = 0;
	const beforeDetach = new Set();
	const rowsCommitted = new Set();
	const sortingWidget = {
		initialized: true,
		refreshRows() {
			sortRefreshes += 1;
		},
	};
	const editorWidget = {
		releaseRows() {},
		async refreshCheckboxes() {
			checkboxRefreshes += 1;
		},
	};
	const component = {
		name: "table",
		elt: tableEl,
		widgets: { TableSorting: sortingWidget, TableEditor: editorWidget },
		onBeforeRowsDetach(cb) {
			beforeDetach.add(cb);
			return () => beforeDetach.delete(cb);
		},
		emitBeforeRowsDetach(rows) {
			const filtered = rows.filter(Boolean);
			for (const cb of beforeDetach) cb(filtered);
		},
		onRowsCommitted(cb) {
			rowsCommitted.add(cb);
			return () => rowsCommitted.delete(cb);
		},
		emitRowsCommitted(detail) {
			for (const cb of rowsCommitted) cb(detail);
		},
		async loadWidget() {
			return sortingWidget;
		},
		async load() {},
	};
	component.onBeforeRowsDetach((rows) => editorWidget.releaseRows(rows));
	component.onRowsCommitted(() => {
		sortingWidget.refreshRows();
		void editorWidget.refreshCheckboxes();
	});
	const indexTable = new IndexTable({
		target: tbody,
		component,
		view: { elt: viewElt, addFlash() {} },
	});

	const makeFiltered1 = () =>
		new DOMParser().parseFromString(
			'<table><tbody><tr lp-entity data-key="p1"><td>Alpha 1</td></tr></tbody></table>',
			"text/html",
		);
	const makeFiltered2 = () =>
		new DOMParser().parseFromString(
			'<table><tbody><tr data-role="empty"><td>No matching pages</td></tr></tbody></table>',
			"text/html",
		);

	try {
		const originalFirstRow = tbody.querySelector("tr[data-key='p1']");

		// 1. Apply filter 1, then filter 2 (stacked); Clear restores exact detached rows in 0 RTTs.
		assert.equal(indexTable.applyFilteredRows(makeFiltered1()), 1);
		assert.equal(indexTable.applyFilteredRows(makeFiltered2()), 0);

		const sortBefore = sortRefreshes;
		const cbBefore = checkboxRefreshes;
		await indexTable.clearFilteredRows();
		assert.deepEqual(getCalls, []);
		assert.equal(tbody.querySelectorAll("tr[lp-entity]").length, 3);
		assert.equal(tbody.querySelector("tr[data-key='p1']"), originalFirstRow);
		assert.equal(tbody.hasAttribute("loaded"), true);
		assert.equal(sortRefreshes, sortBefore + 1);
		assert.equal(checkboxRefreshes, cbBefore + 1);

		// 2. Poll revision change while filtered invalidates snapshot -> Clear reloads from server.
		assert.equal(indexTable.applyFilteredRows(makeFiltered1()), 1);
		viewElt.dataset.fingerprint = "fp-2";
		await indexTable.clearFilteredRows();
		assert.deepEqual(getCalls, ["/categories/c1/rows"]);
		assert.deepEqual(
			Array.from(tbody.querySelectorAll("tr[lp-entity]"), (r) => r.dataset.key),
			["r-fresh"],
		);

		// 3. Local mutation invalidation while filtered forces server reload on Clear.
		getCalls.length = 0;
		assert.equal(indexTable.applyFilteredRows(makeFiltered1()), 1);
		indexTable.invalidateUnfilteredSnapshot();
		await indexTable.clearFilteredRows();
		assert.deepEqual(getCalls, ["/categories/c1/rows"]);

		// 4. Collection refresh check (refreshDescriptor) while filtered invalidates snapshot.
		getCalls.length = 0;
		assert.equal(indexTable.applyFilteredRows(makeFiltered1()), 1);
		assert.equal(indexTable.refreshDescriptor(), null);
		await indexTable.clearFilteredRows();
		assert.deepEqual(getCalls, ["/categories/c1/rows"]);

		// 5. Partially loaded unfiltered table (has tr[lp-load]) never captures a snapshot.
		getCalls.length = 0;
		const loadMore = document.createElement("tr");
		loadMore.setAttribute("lp-load", "");
		tbody.append(loadMore);
		assert.equal(indexTable.applyFilteredRows(makeFiltered1()), 1);
		await indexTable.clearFilteredRows();
		assert.deepEqual(getCalls, ["/categories/c1/rows"]);
	} finally {
		indexTable.destroy();
		assert.equal(indexTable._unfilteredSnapshot, null);
	}
});

test("test_table_visibility_syncs_aria_expanded_and_escape_restores_trigger_focus", async (t) => {
	createBrowser(t);
	const { BaseTable } = await esmock.strict(
		"../../src/script/elements/base/baseTable.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: (cb) => cb(),
			},
		},
	);
	const { TableVisibility } = await esmock.strict(
		"../../src/script/widgets/tables/visibility.ts",
		{
			"../../src/script/widgets/tables/columnPopover.ts": {
				attachPopoverPositioning: () => () => {},
			},
		},
	);

	document.body.innerHTML = `
		<main>
			<button type="button" lp-show="table:TableVisibility" aria-expanded="false">Columns</button>
			<table id="table" data-open="TableVisibility">
				<thead>
					<tr><th data-column="name">Name</th></tr>
					<tr data-widget="TableVisibility" data-visible="true"></tr>
				</thead>
				<tbody></tbody>
			</table>
		</main>
	`;

	const main = document.querySelector("main");
	const trigger = document.querySelector(
		"button[lp-show='table:TableVisibility']",
	);
	const tableElt = document.querySelector("#table");
	const visibilityRow = document.querySelector(
		"[data-widget='TableVisibility']",
	);
	const view = {
		elt: main,
		hash: "vis-a11y",
		mobile: false,
		TableVisibilityState: {
			availableColumns: [{ field: "name", title: "Name" }],
			visibleColumns: ["name"],
			init() {},
			toggle() {},
			destroy() {},
		},
	};
	const component = {
		name: "table",
		elt: tableElt,
		active: null,
		widgets: {},
		preload: (key) =>
			key === "columns"
				? [{ field: "name", title: "Name" }]
				: key === "selected"
					? ["name"]
					: [],
	};
	const visibility = new TableVisibility({
		view,
		component,
		target: visibilityRow,
		visible: true,
	});
	visibility.disable = () => {
		visibility.visible = false;
	};
	visibility.reconcile = () => {
		visibilityRow.dataset.visible = visibility.visible ? "true" : "false";
		visibility.postreconcile();
	};
	visibility.init();
	component.widgets.TableVisibility = visibility;
	component.active = visibility;
	visibility.postreconcile();

	assert.equal(trigger.getAttribute("aria-expanded"), "true");

	const baseTable = new BaseTable({
		view,
		component,
		target: tableElt.querySelector("tbody"),
	});
	baseTable.init();

	const escapeEvent = new window.KeyboardEvent("keydown", {
		key: "Escape",
		bubbles: true,
		cancelable: true,
	});
	document.dispatchEvent(escapeEvent);

	assert.equal(escapeEvent.defaultPrevented, true);
	assert.equal(visibility.visible, false);
	assert.equal(trigger.getAttribute("aria-expanded"), "false");
	assert.equal(document.activeElement, trigger);

	baseTable.destroy();
	visibility.destroy();
});

test("test_table_sorting_single_form_unlocks_form_columns_and_clears_stale_sorts", async (t) => {
	createBrowser(t, {
		html: `
			<div lp-view data-index="category">
				<table id="table" data-kind="page">
					<thead>
						<tr data-role="column-header">
							<th data-column="name" data-ordering="lexical"><span data-role="title">Name</span><button type="button" data-toggle="filter"></button></th>
							<th data-column="form" data-ordering="categorical"><span data-role="title">Form</span><button type="button" data-toggle="filter"></button></th>
							<th data-column="rating" data-ordering="categorical"><span data-role="title">Rating</span><button type="button" data-toggle="filter"></button></th>
							<th data-column="director" data-ordering="lexical"><span data-role="title">Director</span><button type="button" data-toggle="filter"></button></th>
							<th data-column="selector"></th>
						</tr>
						<tr data-widget="TableVisibility" data-visible="false"></tr>
						<tr data-widget="TableSorting" data-visible="false"></tr>
					</thead>
					<tbody>
						<tr lp-entity data-key="p1">
							<td data-column="name" data-sort-value='"signs"'>Signs</td>
							<td data-column="form" data-sort-value='{"form-movies":"Movies"}'>Movies</td>
							<td data-column="rating" data-sort-value='{"good":"Good"}'>Good</td>
							<td data-column="director" data-sort-value='"shyamalan"'>Shyamalan</td>
						</tr>
						<tr lp-entity data-key="p2">
							<td data-column="name" data-sort-value='"jaws"'>Jaws</td>
							<td data-column="form" data-sort-value='{"form-movies":"Movies"}'>Movies</td>
							<td data-column="rating" data-sort-value='{"great":"Great"}'>Great</td>
							<td data-column="director" data-sort-value='"spielberg"'>Spielberg</td>
						</tr>
						<tr lp-entity data-key="p3">
							<td data-column="name" data-sort-value='"dune"'>Dune</td>
							<td data-column="form" data-sort-value='{"form-books":"Books"}'>Books</td>
							<td data-column="rating"></td>
							<td data-column="director"></td>
						</tr>
					</tbody>
				</table>
			</div>
		`,
	});
	const { TableVisibilityState } = await import(
		"../../src/script/widgets/tables/visibilityState.ts"
	);
	const { TableSorting } = await import(
		"../../src/script/widgets/tables/sorting.ts"
	);

	const previousCSSStyleSheet = globalThis.CSSStyleSheet;
	globalThis.CSSStyleSheet = window.CSSStyleSheet;
	t.after(() => {
		globalThis.CSSStyleSheet = previousCSSStyleSheet;
	});

	// Persist "rating" as previously checked so unlocking form-movies restores it,
	// while "director" stays unchecked in the Columns picker.
	window.localStorage.setItem(
		"columns-cat-sort-form",
		JSON.stringify(["name", "form", "rating"]),
	);

	const root = document.querySelector("[lp-view]");
	const tableElt = document.querySelector("#table");
	const sortingTarget = tableElt.querySelector("[data-widget='TableSorting']");
	const columns = [
		{ field: "name", title: "Name", selected: true },
		{ field: "form", title: "Form", selected: true },
		{
			field: "rating",
			title: "Rating",
			selected: false,
			form_hash: "form-movies",
			form_name: "Movies",
			default_form: false,
		},
		{
			field: "director",
			title: "Director",
			selected: false,
			form_hash: "form-movies",
			form_name: "Movies",
			default_form: false,
		},
	];
	let visibilitySyncCount = 0;
	let columnChangeEvents = 0;
	root.addEventListener("table-columns-changed", () => {
		columnChangeEvents += 1;
	});

	const component = {
		elt: tableElt,
		widgets: {
			TableVisibility: {
				syncColumns() {
					visibilitySyncCount += 1;
				},
			},
		},
		preload: (key) => (key === "columns" ? columns : ["name", "form"]),
	};
	const view = {
		elt: root,
		hash: "cat-sort-form",
		mobile: false,
		TableVisibilityState: null,
	};
	const visibilityState = new TableVisibilityState({
		component,
		view,
		selected: ["name", "form"],
		columns,
	}).init();
	view.TableVisibilityState = visibilityState;

	const sorting = new TableSorting({
		view,
		component,
		target: sortingTarget,
		kind: "page",
	});
	sorting.init();

	try {
		assert.deepEqual(
			visibilityState.availableColumns.map((c) => c.field),
			["name", "form"],
		);
		assert.deepEqual(visibilityState.visibleColumns, ["name", "form"]);

		// Select a single form in the Form header sort -> unlocks Movies columns.
		const formSort = sorting.sorts.get("form");
		sorting._enableSort(formSort);
		const moviesCheckbox = sorting.containers
			.get("form")
			.querySelector("input[name='form-movies']");
		moviesCheckbox.checked = true;
		moviesCheckbox.dispatchEvent(new window.Event("change", { bubbles: true }));

		assert.deepEqual(
			visibilityState.availableColumns.map((c) => c.field),
			["name", "form", "rating", "director"],
		);
		assert.deepEqual(
			visibilityState.visibleColumns,
			["name", "form", "rating"],
			"Previously checked form field should reappear while unchecked ones stay hidden",
		);
		assert.ok(visibilitySyncCount >= 1);
		assert.ok(columnChangeEvents >= 1);

		// Apply a sort on the unlocked Movies column "rating", then add a second form ->
		// Movies columns hide again AND the stale "rating" sort clears so Movies rows reappear.
		const ratingSort = sorting.sorts.get("rating");
		sorting._enableSort(ratingSort);
		const greatCheckbox = sorting.containers
			.get("rating")
			.querySelector("input[name='great']");
		greatCheckbox.checked = true;
		greatCheckbox.dispatchEvent(new window.Event("change", { bubbles: true }));
		assert.equal(
			tableElt.querySelector("tr[data-key='p1']").dataset.visible,
			"false",
		);
		assert.equal(
			tableElt.querySelector("tr[data-key='p2']").dataset.visible,
			"true",
		);

		const booksCheckbox = sorting.containers
			.get("form")
			.querySelector("input[name='form-books']");
		booksCheckbox.checked = true;
		booksCheckbox.dispatchEvent(new window.Event("change", { bubbles: true }));

		assert.deepEqual(
			visibilityState.availableColumns.map((c) => c.field),
			["name", "form"],
			"Selecting multiple forms should not unlock single-form columns",
		);
		assert.equal(ratingSort.active, false);
		assert.equal(
			tableElt.querySelector("tr[data-key='p1']").dataset.visible,
			"true",
			"Clearing the unavailable form column's sort should restore hidden rows",
		);

		// Uncheck Books -> back to single Movies form -> unlocks again.
		booksCheckbox.checked = false;
		booksCheckbox.dispatchEvent(new window.Event("change", { bubbles: true }));
		assert.deepEqual(
			visibilityState.availableColumns.map((c) => c.field),
			["name", "form", "rating", "director"],
		);

		// Verify FilterBar refs are preserved when TableSorting resets.
		visibilityState.setActiveFilterRefs(["form-movies"]);
		sorting.reset();
		assert.deepEqual(
			visibilityState.availableColumns.map((c) => c.field),
			["name", "form", "rating", "director"],
		);
		visibilityState.setActiveFilterRefs([]);
		assert.deepEqual(
			visibilityState.availableColumns.map((c) => c.field),
			["name", "form"],
		);
	} finally {
		sorting.destroy();
	}

	// Restoring a single-form sort from sessionStorage unlocks those columns on init().
	window.sessionStorage.setItem(
		"sorts-cat-sort-form",
		JSON.stringify({ sorts: { form: { values: ["form-movies"] } } }),
	);
	const restoredSorting = new TableSorting({
		view,
		component,
		target: sortingTarget,
		kind: "page",
	});
	try {
		restoredSorting.init();
		assert.deepEqual(
			visibilityState.availableColumns.map((c) => c.field),
			["name", "form", "rating", "director"],
		);
	} finally {
		restoredSorting.destroy();
		assert.deepEqual(
			visibilityState.availableColumns.map((c) => c.field),
			["name", "form"],
		);
		visibilityState.destroy();
	}
});

test("test_index_table_lazy_continuation_chunks_retry_snapshot_and_refresh_guard", async (t) => {
	createBrowser(t);
	const hadDocument = "Document" in globalThis;
	const prevDocument = globalThis.Document;
	globalThis.Document = window.Document;
	t.after(() => {
		if (hadDocument) globalThis.Document = prevDocument;
		else delete globalThis.Document;
	});

	const getCalls = [];
	const responses = new Map();
	mockFetch(t, ({ url }) => {
		const route = `${url.pathname}${url.search}`;
		getCalls.push(route);
		const handler = responses.get(route);
		const result = typeof handler === "function" ? handler() : handler;
		if (!result || result.status >= 400) {
			return new Response(result?.body || "Temporary failure", {
				status: result?.status || 503,
				headers: { "content-type": "text/plain" },
			});
		}
		return new Response(`<table><tbody>${result.body}</tbody></table>`, {
			status: 200,
			headers: { "content-type": "text/html" },
		});
	});
	const { IndexTable } = await import(
		"../../src/script/widgets/tables/indexTable.ts"
	);

	const parseDoc = (markup) =>
		new DOMParser().parseFromString(
			`<table><tbody>${markup}</tbody></table>`,
			"text/html",
		);

	document.body.innerHTML =
		'<main lp-view data-fingerprint="fp-1" data-collection-revision="rev-1">' +
		'<span data-role="table-row-count" data-for="table"></span>' +
		'<div data-role="table-scroll">' +
		'<table id="table" data-kind="page"><thead><tr><th>Name</th></tr></thead>' +
		'<tbody data-route="/categories/c1/rows" loaded="">' +
		'<tr lp-entity data-key="p1"><td>Alpha 1</td></tr>' +
		'<tr lp-entity data-key="p2"><td>Beta 2</td></tr>' +
		'<tr lp-load data-route="/categories/c1/rows?cursor=c2" data-lazy="true" class="hidden"></tr>' +
		"</tbody></table></div></main>";

	const viewElt = document.querySelector("[lp-view]");
	const tableEl = document.querySelector("#table");
	const tbody = tableEl.querySelector("tbody");
	let commitEvents = 0;
	const component = {
		name: "table",
		elt: tableEl,
		widgets: {},
		emitBeforeRowsDetach() {},
		emitRowsCommitted() {
			commitEvents += 1;
		},
		async loadWidget() {
			return null;
		},
		async load() {},
	};

	const indexTable = new IndexTable({
		target: tbody,
		component,
		view: { elt: viewElt, key: "c1", addFlash() {} },
	});

	try {
		// 1. Lazy continuation marker is adopted without firing requests; bar mounts after table-scroll.
		assert.deepEqual(getCalls, []);
		assert.equal(indexTable.hasMore, true);
		assert.equal(tbody.querySelector("tr[lp-load]"), null);
		assert.equal(indexTable.refreshDescriptor(), null);
		const bar = document.querySelector("[data-role='table-continuation']");
		assert.ok(bar);
		assert.equal(
			bar.previousElementSibling.getAttribute("data-role"),
			"table-scroll",
		);
		assert.equal(
			bar.querySelector("[data-role='continuation-status']").textContent,
			"Showing 2+ pages",
		);

		// 2. Filter -> Clear restores BOTH loaded rows and pending lazy continuation in 0 RTTs.
		const filtered = parseDoc(
			'<tr lp-entity data-key="p1"><td>Alpha 1</td></tr>',
		);
		assert.equal(indexTable.applyFilteredRows(filtered), 1);
		assert.equal(
			document.querySelector("[data-role='table-continuation']"),
			null,
		);
		await indexTable.clearFilteredRows();
		assert.deepEqual(getCalls, []);
		assert.equal(tbody.querySelectorAll("tr[lp-entity]").length, 2);
		assert.equal(indexTable.hasMore, true);
		assert.ok(document.querySelector("[data-role='table-continuation']"));

		// 3. Invalidated snapshot Clear fallback stops at the lazy continuation cursor (no full drain).
		responses.set("/categories/c1/rows", {
			status: 200,
			body:
				'<tr lp-entity data-key="p1"><td>Alpha 1</td></tr>' +
				'<tr lp-entity data-key="p2"><td>Beta 2</td></tr>' +
				'<tr lp-load data-route="/categories/c1/rows?cursor=c2" data-lazy="true" class="hidden"></tr>',
		});
		indexTable.applyFilteredRows(filtered);
		viewElt.dataset.fingerprint = "fp-2";
		await indexTable.clearFilteredRows();
		assert.deepEqual(getCalls, ["/categories/c1/rows"]);
		assert.equal(indexTable.hasMore, true);

		// 4. Failed Load more preserves cursor and shows retryable alert; retry appends deduplicated rows.
		getCalls.length = 0;
		let attempts = 0;
		responses.set("/categories/c1/rows?cursor=c2", () => {
			attempts += 1;
			if (attempts === 1) return { status: 503, body: "Temporary failure" };
			return {
				status: 200,
				body:
					'<tr lp-entity data-key="p2"><td>Beta 2 dup</td></tr>' +
					'<tr lp-entity data-key="p3"><td>Gamma 3</td></tr>' +
					'<tr lp-load data-route="/categories/c1/rows?cursor=c3" data-lazy="true" class="hidden"></tr>',
			};
		});
		assert.equal(await indexTable.loadNextChunk(), false);
		const errorEl = document.querySelector("[data-role='continuation-error']");
		assert.equal(errorEl.hidden, false);
		assert.ok(errorEl.textContent.length > 0);
		assert.equal(indexTable.hasMore, true);

		assert.equal(await indexTable.loadNextChunk(), true);
		assert.deepEqual(
			Array.from(tbody.querySelectorAll("tr[lp-entity]"), (r) => r.dataset.key),
			["p1", "p2", "p3"],
		);
		assert.equal(
			document.querySelector("[data-role='continuation-error']").hidden,
			true,
		);

		// 5. Load all drains remaining chunks with a single commit notification and removes bar.
		const scans = t.mock.method(tbody, "querySelectorAll");
		const progress = [];
		const recordProgress = () => {
			progress.push({
				status: viewElt.querySelector("[data-role='continuation-status']")
					.textContent,
				label: viewElt.querySelector("[data-role='table-row-count']")
					.textContent,
				scans: scans.mock.callCount(),
			});
		};
		responses.set("/categories/c1/rows?cursor=c3", () => {
			recordProgress();
			return {
				status: 200,
				body:
					'<tr lp-entity data-key="p4"><td>Delta 4</td></tr>' +
					'<tr lp-entity data-key="p4"><td>Duplicate</td></tr>' +
					'<tr lp-load data-route="/categories/c1/rows?cursor=c4" data-lazy="true" class="hidden"></tr>',
			};
		});
		responses.set("/categories/c1/rows?cursor=c4", () => {
			recordProgress();
			// A row arrived locally while the next request was in flight.
			tbody.insertAdjacentHTML(
				"beforeend",
				'<tr lp-entity data-key="p5"><td>Local edit</td></tr>',
			);
			return {
				status: 200,
				body: '<tr lp-entity data-key="p5"><td>Epsilon 5</td></tr>',
			};
		});
		const commitsBefore = commitEvents;
		assert.equal(await indexTable.loadAllRows(), true);
		assert.deepEqual(
			progress.map(({ status, label }) => [status, label]),
			[
				["Loading remaining pages… (3 loaded)", "3+ pages"],
				["Loading remaining pages… (4 loaded)", "4+ pages"],
			],
		);
		assert.ok(
			progress[1].scans - progress[0].scans <= 1,
			"Progress should reuse the duplicate check's scan of loaded rows",
		);
		assert.equal(tbody.lastElementChild.textContent, "Local edit");
		assert.equal(
			viewElt.querySelector("[data-role='table-row-count']").textContent,
			"5 pages",
		);
		assert.equal(commitEvents, commitsBefore + 1);
		assert.equal(indexTable.hasMore, false);
		assert.equal(
			document.querySelector("[data-role='table-continuation']"),
			null,
		);
		assert.deepEqual(
			Array.from(tbody.querySelectorAll("tr[lp-entity]"), (r) => r.dataset.key),
			["p1", "p2", "p3", "p4", "p5"],
		);
		// Now fully loaded -> refreshDescriptor reports the complete row manifest.
		assert.equal(indexTable.refreshDescriptor().rows.length, 5);
	} finally {
		indexTable.destroy();
		assert.equal(
			document.querySelector("[data-role='table-continuation']"),
			null,
		);
	}
});

test("test_table_sorting_drains_lazy_rows_on_demand_for_toggle_and_saved_sort", async (t) => {
	createBrowser(t);
	const { TableSorting } = await esmock.strict(
		"../../src/script/widgets/tables/sorting.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: (cb) => cb(),
			},
		},
	);

	document.body.innerHTML = `
		<main lp-view>
			<table id="table">
				<thead>
					<tr>
						<th data-column="name" data-ordering="lexical" data-sorting="false">
							<span data-role="title">Name</span>
							<button type="button" data-toggle="filter" data-visible="false"></button>
						</th>
						<th data-column="tag" data-ordering="categorical" data-sorting="false">
							<span data-role="title">Tag</span>
							<button type="button" data-toggle="filter" data-visible="false"></button>
						</th>
					</tr>
					<tr data-widget="TableSorting" data-visible="false"></tr>
				</thead>
				<tbody>
					<tr lp-entity data-key="p1">
						<td data-column="name" data-sort-value='"Beta"'>Beta</td>
						<td data-column="tag" data-sort-value='{}'></td>
					</tr>
				</tbody>
			</table>
		</main>
	`;

	const viewElt = document.querySelector("[lp-view]");
	const tableElt = document.querySelector("#table");
	const tbody = tableElt.querySelector("tbody");
	const sortingTarget = tableElt.querySelector(
		"tr[data-widget='TableSorting']",
	);
	const rowsCommitted = new Set();
	let loadAllCalls = 0;
	const indexTableStub = {
		hasMore: true,
		isFiltered: false,
		async loadAllRows() {
			loadAllCalls += 1;
			if (!this.hasMore) return true;
			const tr = document.createElement("tr");
			tr.setAttribute("lp-entity", "");
			tr.dataset.key = "p2";
			tr.innerHTML =
				'<td data-column="name" data-sort-value=\'"Alpha"\'>Alpha</td>' +
				'<td data-column="tag" data-sort-value=\'{"t1":"Sci-Fi"}\'>Sci-Fi</td>';
			tbody.append(tr);
			this.hasMore = false;
			for (const cb of rowsCommitted) cb({ rowsChanged: true });
			return true;
		},
	};
	const component = {
		elt: tableElt,
		widgets: { IndexTable: indexTableStub },
		active: null,
		preload: () => [],
		deactivateOverlays() {},
		render(visible) {
			sortingTarget.dataset.visible = visible ? "true" : "false";
		},
		onRowsCommitted(cb) {
			rowsCommitted.add(cb);
			return () => rowsCommitted.delete(cb);
		},
		onCellUpdated() {
			return () => {};
		},
	};
	const view = { elt: viewElt, hash: "cat-lazy-sort", mobile: false };
	const sorting = new TableSorting({
		view,
		component,
		target: sortingTarget,
		kind: "page",
	});

	try {
		sorting.init();
		// Categorical toggle stays visible while more rows remain unloaded (even if first batch is empty).
		assert.equal(loadAllCalls, 0);
		assert.equal(
			tableElt.querySelector(
				"th[data-column='tag'] button[data-toggle='filter']",
			).dataset.visible,
			"true",
		);

		// Clicking sort toggle drains remaining rows on demand before opening the drawer.
		const tagButton = tableElt.querySelector(
			"th[data-column='tag'] button[data-toggle='filter']",
		);
		await sorting._toggleColumn("tag", tagButton);
		assert.equal(loadAllCalls, 1);
		assert.equal(indexTableStub.hasMore, false);
		assert.equal(sorting.visible, true);
		assert.ok(
			sortingTarget.querySelector("input[type='checkbox'][name='t1']"),
			"Categorical option discovered from lazily loaded chunk",
		);
	} finally {
		sorting.destroy();
	}

	// Saved sort in sessionStorage automatically drains lazy rows and applies saved order.
	tbody.querySelector("tr[data-key='p2']").remove();
	indexTableStub.hasMore = true;
	loadAllCalls = 0;
	window.sessionStorage.setItem(
		"sorts-cat-lazy-sort",
		JSON.stringify({
			lastReorderColumn: "name",
			sorts: { name: { value: "asc" } },
		}),
	);
	const restored = new TableSorting({
		view,
		component,
		target: sortingTarget,
		kind: "page",
	});
	try {
		restored.init();
		// Wait for async on-demand drain + restore.
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(loadAllCalls, 1);
		assert.deepEqual(
			Array.from(tbody.querySelectorAll("tr[lp-entity]"), (r) => r.dataset.key),
			["p2", "p1"],
		);
	} finally {
		restored.destroy();
		window.sessionStorage.removeItem("sorts-cat-lazy-sort");
	}
});

test("test_index_table_back_to_top_button_scroll_focus_and_cleanup", async (t) => {
	createBrowser(t, {
		html:
			'<div lp-view data-kind="category">' +
			'  <div data-role="table-scroll" data-overflow-x="false">' +
			'    <table id="table" data-kind="page" data-visible="true">' +
			'      <thead><tr data-role="column-header"><th>Name</th></tr></thead>' +
			'      <tbody data-widget="IndexTable" loaded>' +
			'        <tr lp-entity data-key="p1"><td>Alpha</td></tr>' +
			'        <tr lp-entity data-key="p2"><td>Beta</td></tr>' +
			"      </tbody>" +
			"    </table>" +
			"  </div>" +
			"</div>",
	});

	let ioCallback = null;
	let observedEl = null;
	let disconnected = false;
	const prevIO = globalThis.IntersectionObserver;
	globalThis.IntersectionObserver = class {
		constructor(callback) {
			ioCallback = callback;
		}
		observe(el) {
			observedEl = el;
		}
		unobserve() {}
		disconnect() {
			disconnected = true;
		}
	};
	t.after(() => {
		globalThis.IntersectionObserver = prevIO;
	});

	let reducedMotion = false;
	window.matchMedia = (query) => ({
		matches: query === "(prefers-reduced-motion: reduce)" && reducedMotion,
		media: query,
		onchange: null,
		addListener() {},
		removeListener() {},
		addEventListener() {},
		removeEventListener() {},
		dispatchEvent() {
			return false;
		},
	});

	const windowScrollCalls = [];
	window.scrollTo = (options) => {
		windowScrollCalls.push(options);
	};

	const scrollWrapper = document.querySelector("[data-role='table-scroll']");
	const containerScrollCalls = [];
	scrollWrapper.scrollTo = (options) => {
		containerScrollCalls.push(options);
		scrollWrapper.scrollTop = options.top ?? 0;
	};

	const { IndexTable } = await import(
		"../../src/script/widgets/tables/indexTable.ts"
	);
	const viewElt = document.querySelector("[lp-view]");
	const tableElt = document.getElementById("table");
	const tbody = tableElt.querySelector("tbody");
	const indexTable = new IndexTable({
		name: "IndexTable",
		target: tbody,
		kind: "page",
		view: { elt: viewElt, mobile: false, addFlash() {} },
		component: {
			name: "table",
			elt: tableElt,
			widgets: {},
			load: async () => null,
			loadWidget: async () => null,
		},
	});

	try {
		const sentinel = document.querySelector("[data-role='table-top-sentinel']");
		const button = document.querySelector("button[data-role='back-to-top']");
		assert.ok(sentinel, "Expected top sentinel before table scroll wrapper");
		assert.ok(button, "Expected floating back-to-top button");
		assert.equal(observedEl, sentinel);
		assert.equal(button.dataset.visible, "false");
		assert.equal(button.getAttribute("aria-hidden"), "true");
		assert.equal(button.tabIndex, -1);
		assert.equal(button.getAttribute("aria-label"), "Back to top");

		// Scrolling the sentinel above the viewport reveals the button.
		ioCallback([
			{
				isIntersecting: false,
				boundingClientRect: { top: -120 },
			},
		]);
		assert.equal(button.dataset.visible, "true");
		assert.equal(button.getAttribute("aria-hidden"), "false");
		assert.equal(button.tabIndex, 0);

		// Clicking scrolls smoothly to top and moves focus to the top sentinel if focused.
		button.focus();
		button.click();
		assert.deepEqual(windowScrollCalls.at(-1), { top: 0, behavior: "smooth" });
		assert.equal(document.activeElement, sentinel);

		// Respects prefers-reduced-motion: reduce and resets inner table-scroll container too.
		reducedMotion = true;
		const scans = t.mock.method(tbody, "querySelectorAll");
		scrollWrapper.scrollTop = 240;
		scrollWrapper.dispatchEvent(new window.Event("scroll"));
		assert.equal(scans.mock.callCount(), 0, "Scrolling must not scan all rows");
		assert.equal(button.dataset.visible, "true");
		button.click();
		assert.deepEqual(containerScrollCalls.at(-1), { top: 0, behavior: "auto" });
		assert.deepEqual(windowScrollCalls.at(-1), { top: 0, behavior: "auto" });

		// Returning to the top hides the button and recovers focus if still held.
		scrollWrapper.scrollTop = 0;
		scrollWrapper.dispatchEvent(new window.Event("scroll"));
		button.focus();
		ioCallback([
			{
				isIntersecting: true,
				boundingClientRect: { top: 24 },
			},
		]);
		assert.equal(button.dataset.visible, "false");
		assert.equal(button.getAttribute("aria-hidden"), "true");
		assert.equal(button.tabIndex, -1);
		assert.equal(document.activeElement, sentinel);

		// Neither placeholder rows nor rows of an expanded table count.
		tbody.querySelector("tr[data-key='p2']").remove();
		tbody.insertAdjacentHTML(
			"afterbegin",
			'<tr data-role="empty" hidden></tr>' +
				'<tr data-embedded="true"><td><table><tbody><tr lp-entity></tr></tbody></table></td></tr>',
		);
		ioCallback([
			{
				isIntersecting: false,
				boundingClientRect: { top: -120 },
			},
		]);
		assert.equal(button.dataset.visible, "false");
		tbody.insertAdjacentHTML("beforeend", '<tr lp-entity data-key="p3"></tr>');
		scrollWrapper.dispatchEvent(new window.Event("scroll"));
		assert.equal(button.dataset.visible, "true");
	} finally {
		indexTable.destroy();
	}

	assert.equal(disconnected, true);
	assert.equal(
		document.querySelector("[data-role='table-top-sentinel']"),
		null,
	);
	assert.equal(document.querySelector("button[data-role='back-to-top']"), null);
});

test("test_index_table_back_to_top_survives_lazy_continuation_completion_and_no_thrash", async (t) => {
	createBrowser(t, {
		html:
			'<div lp-view data-kind="category">' +
			'  <div data-role="table-scroll" data-overflow-x="false">' +
			'    <table id="table" data-kind="page" data-visible="true">' +
			'      <thead><tr data-role="column-header"><th>Name</th></tr></thead>' +
			'      <tbody data-widget="IndexTable" data-route="/categories/c1/rows" loaded>' +
			'        <tr lp-entity data-key="p1"><td>Alpha</td></tr>' +
			'        <tr lp-entity data-key="p2"><td>Beta</td></tr>' +
			'        <tr lp-load data-route="/categories/c1/rows?cursor=c2" data-lazy="true" class="hidden"></tr>' +
			"      </tbody>" +
			"    </table>" +
			"  </div>" +
			"</div>",
	});

	let ioCreations = 0;
	let ioDisconnects = 0;
	let ioCallback = null;
	const prevIO = globalThis.IntersectionObserver;
	globalThis.IntersectionObserver = class {
		constructor(callback) {
			ioCreations += 1;
			ioCallback = callback;
		}
		observe() {}
		unobserve() {}
		disconnect() {
			ioDisconnects += 1;
		}
	};
	t.after(() => {
		globalThis.IntersectionObserver = prevIO;
	});

	const responses = new Map();
	t.mock.method(globalThis, "fetch", async (url) => {
		const route = new URL(String(url), window.location.href);
		const key = `${route.pathname}${route.search}`;
		const entry = responses.get(key);
		if (!entry) return new Response("Not Found", { status: 404 });
		return new Response(entry.body, {
			status: entry.status ?? 200,
			headers: { "content-type": "text/html" },
		});
	});

	const { IndexTable } = await import(
		"../../src/script/widgets/tables/indexTable.ts"
	);
	const viewElt = document.querySelector("[lp-view]");
	const tableElt = document.getElementById("table");
	const tbody = tableElt.querySelector("tbody");
	const indexTable = new IndexTable({
		name: "IndexTable",
		target: tbody,
		kind: "page",
		view: { elt: viewElt, key: "c1", mobile: false, addFlash() {} },
		component: {
			name: "table",
			elt: tableElt,
			widgets: {},
			emitBeforeRowsDetach() {},
			emitRowsCommitted() {},
			load: async () => null,
			loadWidget: async () => null,
		},
	});

	try {
		const initialButton = document.querySelector(
			"button[data-role='back-to-top']",
		);
		const initialSentinel = document.querySelector(
			"[data-role='table-top-sentinel']",
		);
		assert.ok(
			initialButton,
			"Back-to-Top button mounts while lazy continuation is active",
		);
		assert.ok(
			initialSentinel,
			"Top sentinel mounts while lazy continuation is active",
		);
		assert.equal(ioCreations, 1);

		// 1. Finishing the final chunk via _fetchNextChunk() removes the continuation bar
		//    but MUST preserve the Back-to-Top button and sentinel (FV-BUG-1).
		responses.set("/categories/c1/rows?cursor=c2", {
			status: 200,
			body: '<tr lp-entity data-key="p3"><td>Gamma</td></tr>',
		});
		assert.equal(await indexTable._fetchNextChunk(), true);
		assert.equal(indexTable.hasMore, false);
		assert.equal(
			document.querySelector("[data-role='table-continuation']"),
			null,
		);
		assert.equal(
			document.querySelector("button[data-role='back-to-top']"),
			initialButton,
			"Back-to-Top button must survive _fetchNextChunk() completion",
		);
		assert.equal(
			document.querySelector("[data-role='table-top-sentinel']"),
			initialSentinel,
		);
		assert.equal(ioCreations, 1, "must not recreate IntersectionObserver");
		assert.equal(ioDisconnects, 0, "must not disconnect IntersectionObserver");

		// 2. Repeated setEmptyRowVisibility() on a non-continued table must not thrash Back-to-Top.
		indexTable.setEmptyRowVisibility();
		indexTable.setEmptyRowVisibility();
		assert.equal(
			document.querySelector("button[data-role='back-to-top']"),
			initialButton,
		);
		assert.equal(
			ioCreations,
			1,
			"non-continued table must not thrash observer",
		);
		assert.equal(ioDisconnects, 0);

		// 3. Draining multiple chunks via loadAllRows() also keeps Back-to-Top mounted and working.
		indexTable._setContinuationRoute("/categories/c1/rows?cursor=c3");
		responses.set("/categories/c1/rows?cursor=c3", {
			status: 200,
			body:
				'<tr lp-entity data-key="p4"><td>Delta</td></tr>' +
				'<tr lp-load data-route="/categories/c1/rows?cursor=c4" data-lazy="true" class="hidden"></tr>',
		});
		responses.set("/categories/c1/rows?cursor=c4", {
			status: 200,
			body: '<tr lp-entity data-key="p5"><td>Epsilon</td></tr>',
		});
		assert.equal(await indexTable.loadAllRows(), true);
		assert.equal(indexTable.hasMore, false);
		assert.equal(
			document.querySelector("[data-role='table-continuation']"),
			null,
		);
		const buttonAfterLoadAll = document.querySelector(
			"button[data-role='back-to-top']",
		);
		assert.equal(
			buttonAfterLoadAll,
			initialButton,
			"Back-to-Top button must survive loadAllRows() completion",
		);
		ioCallback([
			{
				isIntersecting: false,
				boundingClientRect: { top: -150 },
			},
		]);
		assert.equal(buttonAfterLoadAll.dataset.visible, "true");
	} finally {
		indexTable.destroy();
	}

	assert.equal(ioDisconnects, 1);
	assert.equal(document.querySelector("button[data-role='back-to-top']"), null);
	assert.equal(
		document.querySelector("[data-role='table-top-sentinel']"),
		null,
	);
});

test("test_embedded_table_visibility_cleans_up_on_replace_reset_and_external_bar_destroy", async (t) => {
	createBrowser(t, {
		html:
			'<main><div id="history-root"><div data-role="table"></div></div>' +
			'<div data-role="history-group">' +
			'<button type="button" data-role="embedded-table-visibility">Columns</button>' +
			'<div data-role="visibility-anchor"><div data-widget="TableVisibility"></div></div>' +
			'<table id="external-table" data-kind="task" data-preload=\'{"columns":[{"field":"name","title":"Name","selected":true},{"field":"notes","title":"Notes","selected":true}]}\'>' +
			'<thead><tr data-role="column-header"><th data-column="name">Name</th><th data-column="notes">Notes</th></tr></thead>' +
			'<tbody><tr><td data-column="name">A</td><td data-column="notes">B</td></tr></tbody>' +
			"</table></div></main>",
	});

	const [{ TaskHistory }, { EmbeddedTableVisibility }] = await Promise.all([
		import("../../src/script/widgets/taskHistory.ts"),
		import("../../src/script/elements/embeddedTable.ts"),
	]);

	const makeTableHtml = (id) =>
		`<table id="${id}" data-kind="task" data-preload='{"columns":[{"field":"name","title":"Name","selected":true},{"field":"notes","title":"Notes","selected":true}]}'>` +
		'<thead><tr data-role="column-header"><th data-column="name">Name</th><th data-column="notes">Notes</th></tr>' +
		'<tr data-widget="TableVisibility"></tr></thead>' +
		'<tbody><tr><td data-column="name">Row</td><td data-column="notes">Note</td></tr></tbody></table>';

	// 1. EmbeddedTableVisibility removes its popover change listener on destroy().
	const externalTable = document.getElementById("external-table");
	const externalVisibility = new EmbeddedTableVisibility(externalTable);
	externalVisibility.init();
	const popoverHost = document.querySelector(
		"[data-role='visibility-anchor'] > [data-widget='TableVisibility']",
	);
	const notesCheckbox = popoverHost.querySelector("input[name='notes']");
	assert.ok(notesCheckbox, "external visibility bar renders column checkboxes");

	notesCheckbox.checked = false;
	notesCheckbox.dispatchEvent(new window.Event("change", { bubbles: true }));
	assert.equal(
		externalTable.querySelector("td[data-column='notes']").hidden,
		true,
	);

	externalVisibility.destroy();
	notesCheckbox.checked = true;
	notesCheckbox.dispatchEvent(new window.Event("change", { bubbles: true }));
	assert.equal(
		externalTable.querySelector("td[data-column='notes']").hidden,
		true,
		"destroyed visibility controller must not react to subsequent popover changes",
	);

	// 3. TaskHistory with multiple tables keeps every table's visibility active until cleared.
	const history = new TaskHistory({
		view: { elt: document.querySelector("main") },
		component: { name: "task-1" },
		target: document.getElementById("history-root"),
	});
	history.init();
	t.after(() => history.destroy());

	await history.updated(
		response(
			`<div data-role="completion-history">${makeTableHtml("hist-1")}${makeTableHtml("hist-2")}</div>`,
		),
	);
	history.postreconcile();
	assert.equal(history._visibilities.length, 2);
	const [v1, v2] = history._visibilities;
	assert.ok(
		v1.popover && v2.popover,
		"both history tables keep active visibility controllers",
	);
	const v1Destroy = t.mock.method(v1, "destroy");
	const v2Destroy = t.mock.method(v2, "destroy");
	history.destroy();
	assert.equal(v1Destroy.mock.callCount(), 1);
	assert.equal(v2Destroy.mock.callCount(), 1);
});

test("test_embedded_table_scopes_click_listener_to_target_not_document", async (t) => {
	createBrowser(t, {
		html:
			'<main><button type="button" id="outside" data-role="expand"></button>' +
			'<div id="table-host"><button type="button" id="inside" data-role="expand"></button></div></main>',
	});
	const { EmbeddedTable } = await import(
		"../../src/script/elements/base/baseTable.ts"
	);
	const host = document.getElementById("table-host");
	const widget = new EmbeddedTable({
		view: { elt: document.querySelector("main") },
		component: {},
		target: host,
	});
	const clickSpy = t.mock.method(widget, "_clickExpandedTableCell");
	const expandSpy = t.mock.method(widget, "_expandTableCell", async () => {});
	widget.init();
	t.after(() => widget.destroy());

	document.getElementById("outside").click();
	assert.equal(
		clickSpy.mock.callCount(),
		0,
		"outside clicks do not invoke EmbeddedTable click handler",
	);

	document.getElementById("inside").click();
	assert.equal(clickSpy.mock.callCount(), 1);
	assert.equal(expandSpy.mock.callCount(), 1);
});

test("test_base_table_handles_thead_sort_clicks_and_outside_dismissal", async (t) => {
	createBrowser(t, {
		html:
			'<main><div id="outside">Outside</div>' +
			'<table id="table"><thead>' +
			'<tr><th data-column="name" data-ordering="alpha">' +
			'<button type="button" id="sort-btn" data-toggle="filter">Sort</button>' +
			"</th></tr>" +
			"</thead><tbody id='tbody'></tbody></table></main>",
	});
	const { BaseTable } = await import(
		"../../src/script/elements/base/baseTable.ts"
	);
	const table = document.getElementById("table");
	const tbody = document.getElementById("tbody");
	const deactivated = [];
	const sortingPanel = { visible: true, disable() {}, reconcile() {} };
	const visibilityPanel = { visible: false, disable() {}, reconcile() {} };
	const component = {
		elt: table,
		active: sortingPanel,
		deactivateOverlay(widget) {
			deactivated.push(widget);
			widget.visible = false;
			return true;
		},
		widgets: { TableSorting: sortingPanel, TableVisibility: visibilityPanel },
	};
	const widget = new BaseTable({
		view: { elt: document.querySelector("main") },
		component,
		target: tbody,
	});
	const dispatched = [];
	tbody.addEventListener("toggle-column-filter", (event) => {
		dispatched.push(event.detail);
	});
	widget.init();
	t.after(() => widget.destroy());

	document.getElementById("sort-btn").click();
	assert.equal(dispatched.length, 1);
	assert.equal(dispatched[0].column, "name");
	assert.equal(dispatched[0].button, document.getElementById("sort-btn"));

	// Clicking outside does not close the inline TableSorting bar (closed via × or Escape).
	document.getElementById("outside").click();
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.deepEqual(deactivated, []);
	assert.equal(sortingPanel.visible, true);

	// Pressing Escape closes the open TableSorting bar.
	document.dispatchEvent(
		new window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
	);
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(sortingPanel.visible, false);
	assert.ok(deactivated.includes(sortingPanel));

	// Clicking outside still closes TableVisibility if open.
	deactivated.length = 0;
	visibilityPanel.visible = true;
	document.getElementById("outside").click();
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.deepEqual(deactivated, [visibilityPanel]);
});

test("test_index_table_clear_handles_errors_truncation_missing_route_and_destroy", async (t) => {
	createBrowser(t, {
		html:
			'<main lp-view data-fingerprint="fp-1">' +
			'<span data-role="table-row-count" data-for="table"></span>' +
			'<div data-role="table-scroll">' +
			'<table id="table" data-kind="page"><thead><tr><th>Name</th></tr></thead>' +
			'<tbody data-route="/categories/c1/rows" loaded="">' +
			'<tr lp-entity data-key="p1"><td>Alpha 1</td></tr>' +
			"</tbody></table></div></main>",
	});
	const parseDoc = (html) =>
		new DOMParser().parseFromString(
			`<table><tbody>${html}</tbody></table>`,
			"text/html",
		);
	const responses = new Map();
	mockFetch(t, ({ url }) => {
		const route = `${url.pathname}${url.search}`;
		const handler = responses.get(route);
		const result = typeof handler === "function" ? handler() : handler;
		if (result && typeof result.then === "function") return result;
		return result;
	});
	const { IndexTable } = await import(
		"../../src/script/widgets/tables/indexTable.ts"
	);
	const viewElt = document.querySelector("[lp-view]");
	const tableEl = document.querySelector("#table");
	const tbody = tableEl.querySelector("tbody");
	let committed = 0;
	const component = {
		name: "table",
		elt: tableEl,
		widgets: { TableSorting: { initialized: true, refreshRows() {} } },
		emitBeforeRowsDetach() {},
		emitRowsCommitted() {
			committed += 1;
		},
		async loadWidget() {
			return null;
		},
	};
	const indexTable = new IndexTable({
		target: tbody,
		component,
		view: { elt: viewElt, addFlash() {} },
	});

	// 1. Chunk 1 failure with error-envelope HTML: do not parse decoy rows, stay unloaded, offer Retry.
	assert.equal(
		indexTable.applyFilteredRows(
			parseDoc('<tr lp-entity data-key="f1"><td>Filtered</td></tr>'),
		),
		1,
	);
	indexTable.invalidateUnfilteredSnapshot();
	responses.set(
		"/categories/c1/rows",
		new Response(
			JSON.stringify({
				error: "Server unavailable",
				html: '<table><tbody><tr lp-entity data-key="decoy"><td>Decoy</td></tr></tbody></table>',
			}),
			{ status: 503, headers: { "content-type": "application/json" } },
		),
	);
	const beforeFailCommit = committed;
	assert.equal(await indexTable.clearFilteredRows(), false);
	assert.equal(tbody.querySelectorAll("tr[lp-entity]").length, 0);
	assert.equal(indexTable.loaded, false);
	assert.equal(tbody.hasAttribute("loaded"), false);
	assert.equal(indexTable._continuationRoute, "/categories/c1/rows");
	assert.equal(indexTable._continuationError, "Server unavailable");
	assert.equal(committed, beforeFailCommit + 1);
	const bar1 = document.querySelector("[data-role='table-continuation']");
	assert.ok(bar1);
	assert.equal(
		bar1.querySelector("[data-role='load-more']").textContent,
		"Retry",
	);
	assert.equal(bar1.querySelector("[data-role='load-all']").hidden, true);
	assert.equal(
		bar1.querySelector("[data-role='continuation-error']").textContent,
		"Server unavailable",
	);

	// Retrying chunk 1 recovers cleanly and marks table loaded.
	responses.set(
		"/categories/c1/rows",
		() =>
			new Response(
				'<table><tbody><tr lp-entity data-key="p-retry"><td>Recovered</td></tr></tbody></table>',
				{ status: 200, headers: { "content-type": "text/html" } },
			),
	);
	assert.equal(await indexTable.loadNextChunk(), true);
	assert.equal(indexTable.loaded, true);
	assert.equal(tbody.hasAttribute("loaded"), true);
	assert.deepEqual(
		Array.from(tbody.querySelectorAll("tr[lp-entity]"), (r) => r.dataset.key),
		["p-retry"],
	);
	assert.equal(indexTable._continuationError, null);

	// 2. Chunk 2 failure during non-lazy reload: keep chunk 1 rows and retain chunk 2 route for retry.
	assert.equal(
		indexTable.applyFilteredRows(
			parseDoc('<tr lp-entity data-key="f2"><td>Filtered 2</td></tr>'),
		),
		1,
	);
	indexTable.invalidateUnfilteredSnapshot();
	responses.set(
		"/categories/c1/rows",
		() =>
			new Response(
				'<table><tbody><tr lp-entity data-key="c1"><td>Chunk 1</td></tr>' +
					'<tr lp-load data-route="/categories/c1/rows?cursor=c2"></tr></tbody></table>',
				{ status: 200, headers: { "content-type": "text/html" } },
			),
	);
	responses.set(
		"/categories/c1/rows?cursor=c2",
		() =>
			new Response(JSON.stringify({ error: "Chunk 2 failed" }), {
				status: 503,
				headers: { "content-type": "application/json" },
			}),
	);
	assert.equal(await indexTable.clearFilteredRows(), false);
	assert.deepEqual(
		Array.from(tbody.querySelectorAll("tr[lp-entity]"), (r) => r.dataset.key),
		["c1"],
	);
	assert.equal(indexTable.loaded, true);
	assert.equal(tbody.hasAttribute("loaded"), true);
	assert.equal(indexTable._continuationRoute, "/categories/c1/rows?cursor=c2");
	assert.equal(indexTable._continuationError, "Chunk 2 failed");

	responses.set(
		"/categories/c1/rows?cursor=c2",
		() =>
			new Response(
				'<table><tbody><tr lp-entity data-key="c2"><td>Chunk 2</td></tr></tbody></table>',
				{ status: 200, headers: { "content-type": "text/html" } },
			),
	);
	assert.equal(await indexTable.loadNextChunk(), true);
	assert.deepEqual(
		Array.from(tbody.querySelectorAll("tr[lp-entity]"), (r) => r.dataset.key),
		["c1", "c2"],
	);

	// 3. Missing route still emits rowsCommitted and returns true.
	assert.equal(
		indexTable.applyFilteredRows(
			parseDoc('<tr lp-entity data-key="f3"><td>Filtered 3</td></tr>'),
		),
		1,
	);
	indexTable.invalidateUnfilteredSnapshot();
	indexTable.route = null;
	delete tbody.dataset.route;
	const beforeNoRouteCommit = committed;
	assert.equal(await indexTable.clearFilteredRows(), true);
	assert.equal(committed, beforeNoRouteCommit + 1);

	// 4. Destroy mid-clear stops without mutating DOM or emitting rowsCommitted.
	tbody.dataset.route = "/categories/c1/rows";
	assert.equal(
		indexTable.applyFilteredRows(
			parseDoc('<tr lp-entity data-key="f4"><td>Filtered 4</td></tr>'),
		),
		1,
	);
	indexTable.invalidateUnfilteredSnapshot();
	const pendingClear = Promise.withResolvers();
	responses.set("/categories/c1/rows", () => pendingClear.promise);
	const clearPromise = indexTable.clearFilteredRows();
	await new Promise((r) => setTimeout(r, 0));
	const beforeDestroyCommit = committed;
	indexTable.destroy();
	pendingClear.resolve(
		new Response(
			'<table><tbody><tr lp-entity data-key="late"><td>Late</td></tr></tbody></table>',
			{ status: 200, headers: { "content-type": "text/html" } },
		),
	);
	assert.equal(await clearPromise, false);
	assert.equal(tbody.querySelectorAll("tr[lp-entity]").length, 0);
	assert.equal(committed, beforeDestroyCommit);
});

test("test_filter_bar_surfaces_error_when_clear_filtered_rows_fails", async (t) => {
	createBrowser(t, {
		html: `<div id="filter-bar" lp-component data-default="FilterBar">
			<div data-widget="FilterBar" data-key="proj-1" data-kind="task">
				<div data-role="saved-anchor">
					<button type="button" data-role="saved-trigger"></button>
					<div data-role="saved-popover"></div>
				</div>
				<div data-role="add-anchor">
					<button type="button" data-role="add-trigger"></button>
					<div data-role="add-popover"></div>
				</div>
				<div data-role="chips"></div>
				<div data-role="bar-actions">
					<span data-role="match-status"></span>
					<button type="button" data-role="clear-filters"></button>
				</div>
			</div>
		</div>`,
	});
	const { FilterBar } = await esmock.strict(
		"../../src/script/widgets/filterBar.ts",
		{ "../../src/script/shared/index.ts": { request: {} } },
	);
	const fakeTable = {
		_destroyed: false,
		_continuationError: "Temporary reload failure",
		async clearFilteredRows() {
			return false;
		},
	};
	const widget = new FilterBar({
		target: document.querySelector("[data-widget='FilterBar']"),
		component: {},
		key: "proj-1",
		kind: "task",
		view: {
			elt: document.body,
			components: { table: { widgets: { IndexTable: fakeTable } } },
			successfulResponse: () => true,
		},
	});
	widget.init();
	await widget._runFilter();
	assert.equal(widget.matchStatus.textContent, "Temporary reload failure");
	assert.equal(widget.matchStatus.getAttribute("role"), "alert");
	widget.destroy();
});
