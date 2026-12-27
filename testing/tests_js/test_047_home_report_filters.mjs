import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

function replaceGlobal(t, name, value) {
	const descriptor = Object.getOwnPropertyDescriptor(globalThis, name);
	Object.defineProperty(globalThis, name, {
		configurable: true,
		writable: true,
		value,
	});
	t.after(() => {
		if (descriptor) Object.defineProperty(globalThis, name, descriptor);
		else delete globalThis[name];
	});
}

async function loadToolReportList() {
	let stored = null;
	const { ToolReportList } = await esmock.strict(
		"../../src/script/widgets/home/lists.ts",
		{
			"../../src/script/shared/storage.ts": {
				localStore: {
					getJSON: () => stored,
					setJSON: (_key, value) => {
						stored = value;
					},
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (commit) => await commit(),
			},
		},
	);
	return {
		ToolReportList,
		getStored: () => stored,
		setStored: (value) => {
			stored = value;
		},
	};
}

function fixture(ToolReportList) {
	const items = [];
	const flashed = [];
	const buttons = ["active", "executed", "answers"].map((filter) => ({
		dataset: { filter },
		count: {},
		radio: { checked: filter === "active" },
		setAttribute(name, value) {
			this[name] = value;
		},
		querySelector(selector) {
			if (selector === "input[type='radio']") return this.radio;
			return this.count;
		},
	}));
	const empty = {};
	const clear = {};
	const result = {};
	const target = {
		dataset: {},
		setAttribute() {},
		querySelectorAll(selector) {
			return selector.includes("report-filter") ? buttons : items;
		},
		querySelector(selector) {
			const key = selector.match(/^\[data-key="(.+)"\]$/)?.[1];
			if (key) return items.find((item) => item.dataset.key === key) || null;
			const filterMatch = selector.match(
				/^\[data-role='report-filter'\]\[data-filter='(\w+)'\]$/,
			);
			if (filterMatch) {
				return (
					buttons.find((button) => button.dataset.filter === filterMatch[1]) ||
					null
				);
			}
			return (
				{
					"[data-role='report-empty']": empty,
					"[data-role='delete-reports']": clear,
					"[data-role='report-delete-result']": result,
					"[data-role='report-items']": {
						prepend: (...rows) => items.unshift(...rows),
					},
				}[selector] || null
			);
		},
	};
	const component = {
		elt: {
			dataset: { reportUser: "user-1" },
			querySelector: () => null,
		},
	};
	const view = {
		addFlash(row) {
			flashed.push(row.dataset.key);
		},
		async _refreshHomeWidget() {},
		async refreshAutomations() {},
	};
	const widget = new ToolReportList({
		target,
		component,
		view,
		name: "ToolReportList",
		visible: true,
	});
	component.active = widget;
	function add(key, tool, status) {
		const item = {
			dataset: { key, outputKind: tool, status },
			remove() {
				items.splice(items.indexOf(this), 1);
			},
		};
		items.push(item);
		return item;
	}
	return { widget, items, flashed, buttons, empty, clear, result, add, target };
}

test("test_missing_report_delete_dialog_preserves_the_list_and_refreshes_only_on_404", async (t) => {
	createBrowser(t, {
		html: `<main><div data-widget="ToolReportList">
			<li lp-entity data-kind="report" data-key="obsolete"><button>Delete</button></li>
		</div></main>`,
	});
	const { ToolReportList } = await loadToolReportList();
	const { widget, result } = fixture(ToolReportList);
	const refresh = t.mock.method(widget.view, "_refreshHomeWidget");
	const trigger = document.querySelector("button");
	trigger.closest("[data-widget]")._lp_widget = widget;
	const captureError = t.mock.fn();
	let status = 404;
	const { DeleteModal } = await esmock.strict(
		"../../src/script/shared/modal.ts",
		{
			"../../src/script/shared/errors.ts": { captureError },
			"../../src/script/shared/request.ts": {
				request: {
					get: async (url, _params, options) => {
						assert.equal(url, "/l/delete/obsolete");
						assert.equal(options.replaceErrorPage, false);
						return { ok: false, status };
					},
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (commit) => commit(),
			},
		},
	);
	await new DeleteModal(widget.view, trigger).init();
	assert.equal(refresh.mock.callCount(), 1);
	assert.equal(result.hidden, false);
	assert.match(result.textContent, /no longer available/);
	assert.equal(trigger.disabled, false);
	status = 500;
	await new DeleteModal(widget.view, trigger).init();
	assert.equal(refresh.mock.callCount(), 1);
	assert.match(result.textContent, /try again/i);
	assert.equal(captureError.mock.callCount(), 0);
});

test("test_report_list_flashes_each_new_row_in_a_batch", async (t) => {
	createBrowser(t);
	const { ToolReportList } = await loadToolReportList();
	const f = fixture(ToolReportList);
	const html = new DOMParser().parseFromString(
		`<ul>
			<li lp-entity data-kind="report" data-key="first" data-output-kind="answer" data-status="complete"></li>
			<li lp-entity data-kind="report" data-key="second" data-output-kind="answer" data-status="complete"></li>
		</ul>`,
		"text/html",
	);
	f.widget.created({ html });
	f.widget.postreconcile();
	assert.deepEqual(new Set(f.flashed), new Set(["first", "second"]));
});

function renderedCategory(ToolReportList, dataset) {
	const f = fixture(ToolReportList);
	f.add("report", dataset.outputKind, dataset.status);
	f.widget._renderFilters();
	const populated = f.buttons.filter(
		(button) => button.count.textContent === "1",
	);
	assert.equal(populated.length, 1);
	return populated[0].dataset.filter;
}

test("test_report_categories_and_saved_filter_selection", async () => {
	const state = await loadToolReportList();
	for (const status of [
		"pending",
		"ready",
		"failed",
		"revising",
		"running",
		"undoing",
		"undone",
		"undo_failed",
		"draft",
		"complete",
	]) {
		assert.equal(
			renderedCategory(state.ToolReportList, {
				outputKind: "answer",
				status,
			}),
			"answers",
		);
		assert.equal(
			renderedCategory(state.ToolReportList, {
				outputKind: "proposal",
				status,
			}),
			status === "complete" ? "executed" : "active",
		);
	}
	assert.equal(
		renderedCategory(state.ToolReportList, {
			outputKind: "unknown",
			status: "complete",
		}),
		"active",
	);
	for (const invalid of [null, "invalid", {}, ["obsolete"], []]) {
		state.setStored(invalid);
		assert.equal(fixture(state.ToolReportList).widget.filter, "active");
	}
	// Legacy multi-select arrays migrate cleanly to a single active segment.
	state.setStored(["active", "answers"]);
	assert.equal(fixture(state.ToolReportList).widget.filter, "active");
	state.setStored(["executed"]);
	assert.equal(fixture(state.ToolReportList).widget.filter, "executed");
	state.setStored(["answers"]);
	assert.equal(fixture(state.ToolReportList).widget.filter, "answers");
	state.setStored("executed");
	assert.equal(fixture(state.ToolReportList).widget.filter, "executed");
	assert.equal(
		fixture(state.ToolReportList).widget.storageKey,
		"home-report-filters:user-1",
	);
});

test("test_report_filters_count_hidden_categories_and_empty_selections", async (t) => {
	createBrowser(t);
	const state = await loadToolReportList();
	const f = fixture(state.ToolReportList);
	const ready = f.add("ready", "proposal", "ready");
	const executed = f.add("done", "proposal", "complete");
	const answer = f.add("answer", "answer", "complete");
	f.widget.postreconcile();
	assert.equal(ready.hidden, false);
	assert.equal(executed.hidden, true);
	assert.equal(answer.hidden, true);
	assert.deepEqual(
		f.buttons.map((button) => button.count.textContent),
		["1", "1", "1"],
	);
	assert.equal(f.clear.hidden, false);
	for (const selection of ["active", "executed", "answers"]) {
		f.widget.filter = selection;
		f.widget._renderFilters();
		assert.equal(f.clear.hidden, false);
		assert.equal(f.empty.hidden, true);
		assert.deepEqual(
			f.buttons.map((button) => button.radio.checked),
			["active", "executed", "answers"].map((value) => value === selection),
		);
	}

	// In-progress items alone do not enable the bulk delete button.
	ready.dataset.status = "pending";
	f.widget.filter = "active";
	f.widget._renderFilters();
	assert.equal(f.clear.hidden, true);
	ready.dataset.status = "ready";

	f.widget.filter = "executed";
	executed.remove();
	f.widget.postreconcile();
	assert.equal(f.empty.textContent, "No executed proposals.");
	assert.equal(f.empty.hidden, false);
	assert.equal(f.clear.hidden, true);
	assert.equal(f.target.dataset.visible, "true");

	ready.dataset.status = "complete";
	f.widget.postreconcile();
	assert.equal(ready.hidden, false);
	assert.deepEqual(
		f.buttons.map((button) => button.count.textContent),
		["0", "1", "1"],
	);
	const html = new DOMParser().parseFromString(
		'<ul><li lp-entity data-kind="report" data-key="new" data-output-kind="answer" data-status="pending"></li></ul>',
		"text/html",
	);
	const created = html.querySelector("li");
	f.widget.created({ html });
	f.widget.postreconcile();
	assert.equal(created.hidden, false);
	assert.equal(f.widget.filter, "answers");

	f.widget.filter = "executed";
	f.widget.created({ html });
	f.widget.postreconcile();
	assert.equal(f.items.filter((item) => item.dataset.key === "new").length, 1);
	assert.equal(created.hidden, false);
	assert.equal(f.widget.filter, "answers");
	assert.equal(state.getStored(), "answers");
});

test("test_paginated_report_list_uses_tab_wide_delete_labels_across_all_tabs", async () => {
	const state = await loadToolReportList();
	const f = fixture(state.ToolReportList);
	const clearLabel = { textContent: "" };
	f.clear.querySelector = (selector) =>
		selector === "[data-role='delete-reports-label']" ? clearLabel : null;
	const originalQuery = f.target.querySelector.bind(f.target);
	f.target.querySelector = (selector) => {
		if (selector === "[lp-control='next'], [lp-control='previous']") {
			return { dataset: { route: "/internal/get/tools?cursor=next" } };
		}
		return originalQuery(selector);
	};
	f.add("ready-1", "proposal", "ready");
	f.add("done-1", "proposal", "complete");
	f.add("answer-1", "answer", "complete");
	f.widget.filter = "active";
	f.widget._renderFilters();
	assert.equal(f.clear.hidden, false);
	assert.equal(clearLabel.textContent, "Delete all active proposals");

	f.widget.filter = "executed";
	f.widget._renderFilters();
	assert.equal(f.clear.hidden, false);
	assert.equal(clearLabel.textContent, "Delete all executed proposals");

	f.widget.filter = "answers";
	f.widget._renderFilters();
	assert.equal(f.clear.hidden, false);
	assert.equal(clearLabel.textContent, "Delete all answers");

	// Empty paginated tab still clarifies page-scoped empty state.
	f.items.splice(
		f.items.findIndex((item) => item.dataset.key === "ready-1"),
		1,
	);
	f.widget.filter = "active";
	f.widget._renderFilters();
	assert.equal(f.empty.hidden, false);
	assert.equal(f.empty.textContent, "No active proposals on this page.");
});

test("test_bulk_delete_recovers_from_partial_and_network_failures", async (t) => {
	replaceGlobal(t, "DOMParser", class {});
	const { request } = await import("../../src/script/shared/request.ts");
	const originalDelete = request.delete;
	t.after(() => {
		request.delete = originalDelete;
	});
	const state = await loadToolReportList();
	const f = fixture(state.ToolReportList);
	f.widget.filter = "active";
	f.target.dataset.snapshotAt = "2026-12-18T12:00:00+00:00";
	f.add("deleted", "proposal", "ready");
	f.add("failed", "proposal", "ready");
	f.add("new-arrival", "proposal", "ready");
	const refreshAutomations = t.mock.method(f.widget.view, "refreshAutomations");
	const spinner = { dataset: { visible: "false" } };
	const confirm = { querySelector: () => spinner };
	const error = {};
	const statusEl = { textContent: "", hidden: true };
	const busyStates = [];
	const modal = {
		modal: {
			querySelector: (selector) => {
				if (selector.includes("error")) return error;
				if (selector.includes("delete-status")) return statusEl;
				return confirm;
			},
		},
		setBusy(busy) {
			busyStates.push(busy);
		},
		async remove() {
			this.modal = null;
		},
	};
	request.delete = async (route, data, options) => {
		assert.equal(route, "/tools/reports/bulk");
		assert.deepEqual(data, {
			category: "active",
			before: "2026-12-18T12:00:00+00:00",
			visible_keys: ["deleted", "failed", "changed"],
		});
		assert.equal(options?.replaceErrorPage, false);
		assert.equal(confirm.disabled, true);
		assert.equal(spinner.dataset.visible, "true");
		assert.equal(busyStates.at(-1), true);
		return {
			ok: true,
			deleted: ["deleted"],
			skipped: ["changed"],
			skipped_in_progress: 1,
			failed: ["failed"],
		};
	};
	await f.widget._deleteReports(
		"active",
		["deleted", "failed", "changed"],
		"/tools/reports/bulk",
		modal,
	);
	assert.deepEqual(
		f.items.map((item) => item.dataset.key),
		["failed", "new-arrival"],
	);
	assert.match(f.result.textContent, /1 in-progress item was kept/);
	assert.match(f.result.textContent, /1 could not be deleted/);
	assert.equal(f.clear.disabled, false);
	assert.equal(spinner.dataset.visible, "false");
	assert.deepEqual(busyStates, [true, false]);
	assert.equal(refreshAutomations.mock.callCount(), 1);

	modal.modal = {
		querySelector: (selector) => {
			if (selector.includes("error")) return error;
			if (selector.includes("delete-status")) return statusEl;
			return confirm;
		},
	};
	for (const failure of ["network", "http"]) {
		request.delete = async () => {
			assert.equal(confirm.disabled, true);
			assert.equal(spinner.dataset.visible, "true");
			if (failure === "network") throw new Error("offline");
			return { ok: false, error: "Server busy" };
		};
		await f.widget._deleteReports(
			"executed",
			["failed"],
			"/tools/reports/bulk",
			modal,
		);
		assert.equal(error.hidden, false);
		assert.equal(confirm.disabled, false);
		assert.equal(spinner.dataset.visible, "false");
		assert.equal(busyStates.at(-1), false);
		assert.deepEqual(
			f.items.map((item) => item.dataset.key),
			["failed", "new-arrival"],
		);
	}
	// Failed/executed deletes did not re-trigger refreshAutomations.
	assert.equal(refreshAutomations.mock.callCount(), 1);
});

test("test_report_bulk_delete_modal_copy_handles_in_progress_and_overflow_counts", async (t) => {
	createBrowser(t, {
		html: `<div id="tools" lp-component data-report-user="user-1">
			<div data-widget="ToolReportList" data-server-filtered="true" data-has-more-reports="true" data-total-reports="205">
				<label data-role="report-filter" data-filter="active" data-total-count="4" data-deletable-count="2">
					<input type="radio" name="report-filter" value="active" checked />
					<span data-role="report-count">4</span>
				</label>
				<label data-role="report-filter" data-filter="executed" data-total-count="12" data-deletable-count="12">
					<input type="radio" name="report-filter" value="executed" />
					<span data-role="report-count">12</span>
				</label>
				<label data-role="report-filter" data-filter="answers" data-total-count="1" data-deletable-count="1">
					<input type="radio" name="report-filter" value="answers" />
					<span data-role="report-count">1</span>
				</label>
				<button type="button" data-role="delete-reports" data-route="/tools/reports/bulk">
					<span data-role="delete-reports-label">Delete all</span>
				</button>
				<ul data-role="report-items">
					<li lp-entity data-kind="report" data-key="a1" data-output-kind="proposal" data-status="ready"></li>
					<li lp-entity data-kind="report" data-key="a2" data-output-kind="proposal" data-status="pending"></li>
				</ul>
				<template data-role="report-delete-template">
					<dialog id="modal">
						<div id="modal-content">
							<h2 id="report-delete-title">Delete reports</h2>
							<p data-role="report-delete-description"></p>
							<p data-role="report-delete-error" hidden></p>
							<p data-role="delete-status" hidden></p>
							<button type="button" lp-control="close">Cancel</button>
							<button type="button" data-role="confirm-delete-reports">
								<span id="spinner" data-visible="false"></span>
								<span data-role="text">Delete</span>
							</button>
						</div>
					</dialog>
				</template>
			</div>
		</div>`,
	});
	const { ToolReportList } = await loadToolReportList();
	const componentElt = document.querySelector("#tools");
	const target = componentElt.querySelector("[data-widget='ToolReportList']");
	const widget = new ToolReportList({
		target,
		component: { elt: componentElt, active: null },
		view: {
			online: true,
			addFlash() {},
			async _refreshHomeWidget() {},
		},
		name: "ToolReportList",
		visible: true,
	});
	const trigger = target.querySelector("[data-role='delete-reports']");
	widget.filter = "active";
	await widget._openDelete(trigger);
	const dialog = document.querySelector("dialog#modal");
	assert.ok(dialog);
	assert.equal(
		dialog.querySelector("#report-delete-title")?.textContent,
		"Delete active proposals",
	);
	assert.match(
		dialog.querySelector("[data-role='report-delete-description']")
			?.textContent || "",
		/Delete all 2\+ active proposals\?.*2 in-progress proposals will not be deleted\./,
	);
	assert.equal(
		dialog.querySelector(
			"[data-role='confirm-delete-reports'] [data-role='text']",
		)?.textContent,
		"Delete 2+ proposals",
	);
	widget.destroy();
});

test("test_server_filtered_report_list_threads_filters_on_segment_change", async (t) => {
	createBrowser(t);
	const state = await loadToolReportList();
	const f = fixture(state.ToolReportList);
	f.widget.route = "/l/get/tools";
	f.target.dataset.serverFiltered = "true";
	f.target.dataset.totalReports = "37";
	f.buttons[0].dataset.totalCount = "0";
	f.buttons[1].dataset.totalCount = "35";
	f.buttons[2].dataset.totalCount = "2";

	// Default route requests the active segment.
	assert.equal(f.widget.route, "/l/get/tools?filters=active");
	f.widget._renderFilters();
	assert.deepEqual(
		f.buttons.map((button) => button.count.textContent),
		["0", "35", "2"],
	);
	assert.equal(f.empty.textContent, "No active proposals.");

	// Selecting executed refreshes via view._refreshHomeWidget with updated filters.
	let refreshedRoute = null;
	f.widget.view.online = true;
	f.widget.view._refreshHomeWidget = async (_component, widget) => {
		refreshedRoute = widget.route;
		return true;
	};
	const execLabel = document.createElement("label");
	execLabel.dataset.role = "report-filter";
	execLabel.dataset.filter = "executed";
	const execRadio = document.createElement("input");
	execRadio.type = "radio";
	execRadio.name = "report-filter";
	execRadio.value = "executed";
	execRadio.checked = true;
	execLabel.appendChild(execRadio);
	f.target.contains = (node) => node === execLabel || node === execRadio;
	f.widget._change({ target: execRadio });
	assert.equal(refreshedRoute, "/l/get/tools?filters=executed");
});

test("test_watched_pending_report_follows_completion_to_answers", async (t) => {
	createBrowser(t);
	const state = await loadToolReportList();
	const f = fixture(state.ToolReportList);
	const html = new DOMParser().parseFromString(
		'<ul><li lp-entity data-kind="report" data-key="ask-1" data-output-kind="proposal" data-status="pending"></li></ul>',
		"text/html",
	);
	f.widget.created({ html });
	f.widget.postreconcile();
	assert.equal(f.widget.filter, "active");

	// Inline completion transitions the watched item from proposal/pending to answer/complete.
	const item = f.items.find((entry) => entry.dataset.key === "ask-1");
	item.dataset.outputKind = "answer";
	item.dataset.status = "complete";
	f.widget.postreconcile();
	assert.equal(f.widget.filter, "answers");
	assert.equal(item.hidden, false);

	// Server-filtered completion triggers a refresh for the Answers segment when the item moves out of Active.
	const f2 = fixture(state.ToolReportList);
	f2.widget.route = "/l/get/tools";
	f2.target.dataset.serverFiltered = "true";
	f2.buttons[2].dataset.totalCount = "1";
	const origQuery = f2.target.querySelector.bind(f2.target);
	f2.target.querySelector = (selector) => {
		if (selector === "[data-role='report-filter'][data-filter='answers']") {
			return f2.buttons[2];
		}
		return origQuery(selector);
	};
	let refreshedRoute = null;
	f2.widget.view.online = true;
	f2.widget.view._refreshHomeWidget = async (_component, widget) => {
		refreshedRoute = widget.route;
		return true;
	};
	const html2 = new DOMParser().parseFromString(
		'<ul><li lp-entity data-kind="report" data-key="ask-2" data-output-kind="proposal" data-status="pending"></li></ul>',
		"text/html",
	);
	f2.widget.created({ html: html2 });
	f2.widget.postreconcile();
	assert.equal(f2.widget.filter, "active");

	// Simulate server refresh for ?filters=active where ask-2 graduated to Answers.
	f2.items.length = 0;
	f2.buttons[2].dataset.totalCount = "2";
	f2.widget.postreconcile();
	assert.equal(f2.widget.filter, "answers");
	assert.equal(refreshedRoute, "/l/get/tools?filters=answers");
});

test("test_quiet_connector_runs_are_hidden_by_default_in_executed_and_revealed_by_toggle", async (t) => {
	createBrowser(t, { url: "https://example.test/home" });
	const state = await loadToolReportList();
	const f = fixture(state.ToolReportList);
	f.widget.route = "/l/get/tools";

	const toggleCheckbox = { checked: false };
	const toggleLabel = { textContent: "Show connector runs" };
	const toggleContainer = {
		hidden: true,
		querySelector(selector) {
			if (selector === "input[data-role='show-connector-runs']")
				return toggleCheckbox;
			if (selector === "label > span") return toggleLabel;
			return null;
		},
	};
	const baseQuery = f.target.querySelector.bind(f.target);
	f.target.querySelector = (selector) =>
		selector === "[data-role='connector-reports-toggle']"
			? toggleContainer
			: baseQuery(selector);

	const regularExec = f.add("exec-1", "proposal", "complete");
	const quietExec = f.add("conn-1", "proposal", "complete");
	quietExec.dataset.quietConnector = "true";
	const failedQuiet = f.add("conn-fail", "proposal", "failed");
	failedQuiet.dataset.quietConnector = "true";

	// Active tab: failed quiet connector run is always visible; toggle stays hidden.
	f.widget.filter = "active";
	f.widget._renderFilters();
	assert.equal(failedQuiet.hidden, false);
	assert.equal(toggleContainer.hidden, true);
	assert.equal(f.buttons[1].count.textContent, "1");

	// Executed tab: routine quiet connector run is hidden by default, toggle is shown with count.
	f.widget.filter = "executed";
	f.widget._renderFilters();
	assert.equal(regularExec.hidden, false);
	assert.equal(quietExec.hidden, true);
	assert.equal(toggleContainer.hidden, false);
	assert.equal(toggleLabel.textContent, "Show connector runs (1)");
	assert.equal(f.widget.route, "/l/get/tools?filters=executed");

	// Checking the toggle reveals quiet connector runs and updates count & route.
	f.widget._toggleConnectorRuns(true);
	assert.equal(quietExec.hidden, false);
	assert.equal(f.buttons[1].count.textContent, "2");
	assert.equal(f.widget.route, "/l/get/tools?filters=executed&connectors=1");
});
