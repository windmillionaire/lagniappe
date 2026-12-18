import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser, installIndexedDB } from "../utility/js/environment.mjs";

registerHooks({
	load(url, context, nextLoad) {
		if (url.endsWith(".css")) {
			return { format: "module", source: "", shortCircuit: true };
		}
		return nextLoad(url, context);
	},
});

function setOfflineOwner(owner = "user-b2") {
	const meta = document.createElement("meta");
	meta.name = "offline-owner";
	meta.content = owner;
	document.head.append(meta);
	return meta;
}

test("test_offline_queue_isolates_conflicts_and_permanent_4xx_while_preserving_retry_and_metadata", async (t) => {
	const dom = createBrowser(t, {
		formData: "native",
		url: "https://lagniappe.test/pages/page-a",
		html: `<nav data-nav="view"><span data-role="title">Pump Station A</span></nav>`,
	});
	installIndexedDB(t, dom.window);
	setOfflineOwner("b2-owner");

	const storage = await import("../../src/script/shared/offline.ts");
	const sent = [];
	let mode = "initial";
	const send = async (route) => {
		sent.push(route);
		if (route === "/pages/page-a/form" && mode === "initial") {
			return { ok: true, conflict: true, message: "Edited by another user." };
		}
		if (route === "/pages/page-gone/form") {
			return { ok: false, status: 404, error: "Page was deleted." };
		}
		return { ok: true };
	};

	const { OfflineQueue } = await esmock.strict(
		"../../src/script/shared/offlineQueue.ts",
		{
			"../../src/script/shared/request.ts": {
				request: { post: send, put: send, delete: send },
			},
		},
	);

	const workEvents = [];
	window.addEventListener("offline-work-changed", () => {
		workEvents.push("changed");
	});

	const queue = new OfflineQueue({ online: true, components: {} });
	await queue.init();

	const formData = new FormData();
	formData.set("body", "Check pressure gauge");
	await queue.queue({
		id: "mut-conflict",
		kind: "page",
		action: "update",
		method: "PUT",
		route: "/pages/page-a/form",
		target_key: "page-a",
		created_at: 1,
		data: formData,
	});
	await queue.queue({
		id: "mut-same-entity-blocked",
		kind: "page",
		action: "update",
		method: "PUT",
		route: "/pages/page-a/form-2",
		target_key: "page-a",
		created_at: 2,
		fields: [],
	});
	await queue.queue({
		id: "mut-404",
		kind: "page",
		action: "update",
		method: "PUT",
		route: "/pages/page-gone/form",
		target_key: "page-gone",
		created_at: 3,
		fields: [],
	});
	await queue.queue({
		id: "mut-note",
		kind: "note",
		action: "create",
		method: "POST",
		route: "/l/notes",
		client_key: "offline:mut-note",
		created_at: 4,
		fields: [["body", "Independent Home note"]],
	});

	assert.equal(queue.records[0].source_url, "/pages/page-a");
	assert.equal(queue.records[0].label, "Pump Station A (update)");
	assert.equal(queue.records[3].label, "Note: Independent Home note");

	// Conflict on page-a blocks page-a's 2nd edit, flags 404 on page-gone,
	// and STILL replays the independent Home note cleanly.
	assert.equal(await queue.replay(), 1);
	assert.deepEqual(sent, [
		"/pages/page-a/form",
		"/pages/page-gone/form",
		"/l/notes",
	]);
	assert.equal(queue.conflicts.length, 2);

	const persisted = await storage.getOfflineMutations();
	const persistedConflict = persisted.find((r) => r.id === "mut-conflict");
	assert.equal(persistedConflict.conflict_state, "conflict");
	assert.equal(persistedConflict.conflict_message, "Edited by another user.");
	assert.equal(persistedConflict.conflictResponse, undefined);
	assert.ok(workEvents.length > 0);

	// retryOne clears conflict_state and replays page-a + its queued follow-up.
	mode = "resolved";
	const retried = await queue.retryOne("mut-conflict");
	assert.equal(retried, 2);
	assert.deepEqual(
		queue.records.map((r) => r.id),
		["mut-404"],
	);
	queue.destroy();
});

test("test_shell_toast_supports_actions_hover_focus_pause_and_dialog_deferral", async (t) => {
	const dom = createBrowser(t, {
		html: `<button type="button" id="trigger">Open</button>`,
	});
	const { ShellToast } = await import("../../src/script/shared/toast.ts");
	const toasts = new ShellToast();

	// 1. Toast displays with accessible region, icon, action button, and dismiss button without stealing focus.
	const trigger = document.getElementById("trigger");
	trigger.focus();
	let undone = 0;
	toasts.show({
		id: "undo-1",
		tone: "success",
		message: "Completed “Pump Check”.",
		duration: 0,
		action: {
			label: "Undo",
			onClick: async () => {
				undone += 1;
			},
		},
	});
	assert.equal(document.activeElement, trigger);
	const region = document.getElementById("lp-toast-region");
	assert.ok(region);
	assert.equal(region.getAttribute("role"), "region");
	assert.equal(region.getAttribute("popover"), "manual");
	const toastEl = region.querySelector("[data-role='toast']");
	assert.ok(toastEl);
	assert.equal(
		toastEl.querySelector("[data-role='toast-message']").textContent,
		"Completed “Pump Check”.",
	);

	// Clicking action runs callback and dismisses toast.
	toastEl.querySelector("[data-role='toast-action']").click();
	await new Promise((r) => setTimeout(r, 10));
	assert.equal(undone, 1);
	assert.equal(region.querySelector("[data-role='toast']"), null);

	// 2. While a modal <dialog open> is visible, new toasts defer until dialog closes.
	const dialog = document.createElement("dialog");
	dialog.setAttribute("open", "");
	document.body.append(dialog);
	toasts.show({
		id: "deferred-1",
		tone: "warning",
		message: "Deferred conflict alert",
		duration: 0,
	});
	assert.equal(region.querySelector("[data-role='toast']"), null);

	dialog.removeAttribute("open");
	dialog.dispatchEvent(new dom.window.Event("close", { bubbles: false }));
	assert.equal(
		region.querySelector("[data-role='toast-message']")?.textContent,
		"Deferred conflict alert",
	);

	// 3. Manual dismiss clears toast cleanly.
	region.querySelector("[data-role='toast-dismiss']").click();
	assert.equal(region.querySelector("[data-role='toast']"), null);
	toasts.clear();
});

test("test_core_offline_indicator_and_offline_modal_show_conflicts_retry_and_discard", async (t) => {
	const dom = createBrowser(t, {
		formData: "native",
		html: `
			<button type="button" data-role="offline" data-visible="false" aria-hidden="true" tabindex="-1">
				<span data-role="offline-badge" data-state="hidden"></span>
			</button>
			<div lp-view data-kind="home"></div>
		`,
	});
	installIndexedDB(t, dom.window);
	setOfflineOwner("modal-owner");

	const storage = await import("../../src/script/shared/offline.ts");
	await storage.setOfflineMutation({
		id: "m-conflict",
		kind: "page",
		action: "update",
		method: "PUT",
		route: "/pages/p1/form",
		target_key: "p1",
		label: "Pump Station A (update)",
		source_url: "/pages/p1",
		conflict_state: "conflict",
		conflict_message: "Changed on server.",
		created_at: Date.now() - 120_000,
		fields: [],
		files: [],
	});
	await storage.updateSyncRecord({
		sync_id: "page-hash:document",
		key: "p2",
		ydoc: "draft-bytes",
		source_url: "/pages/p2?tab=document",
		label: "Levee Notes",
		save: true,
	});

	// 1. Core._renderOfflineIndicator stays hidden when online & 0 work, shows conflict badge when conflicts > 0.
	const { default: Core } = await import("../../src/script/views/base/core.ts");
	const coreStub = Object.create(Core.prototype);
	coreStub.online = true;
	coreStub._destroyed = false;
	coreStub.elt = document.querySelector("[lp-view]");
	coreStub.offlineIndicator = document.querySelector("[data-role='offline']");
	coreStub._offlineSummary = {
		mutationCount: 0,
		conflictCount: 0,
		syncCount: 0,
	};
	coreStub._renderOfflineIndicator(false);
	assert.equal(coreStub.offlineIndicator.dataset.visible, "false");

	await coreStub.syncOfflineIndicator({
		mutationCount: 1,
		conflictCount: 1,
		syncCount: 1,
	});
	assert.equal(coreStub.offlineIndicator.dataset.visible, "true");
	const badge = coreStub.offlineIndicator.querySelector(
		"[data-role='offline-badge']",
	);
	assert.equal(badge.dataset.state, "conflict");
	assert.equal(badge.textContent, "1");

	// 2. Upgraded OfflineModal lists both queued conflicts (with Open/Retry/Discard) and pending docs.
	const { OfflineModal } = await import("../../src/script/shared/modal.ts");
	let retriedId = null;
	let cancelledId = null;
	const fakeQueue = {
		records: await storage.getOfflineMutations(),
		async retryOne(id) {
			retriedId = id;
			return 0;
		},
		async cancel(id) {
			cancelledId = id;
			await storage.deleteOfflineMutations([id]);
			this.records = this.records.filter((r) => r.id !== id);
		},
	};
	const modal = new OfflineModal(
		{
			online: true,
			offlineQueue: fakeQueue,
			syncOfflineIndicator: () => coreStub.syncOfflineIndicator(),
		},
		coreStub.offlineIndicator,
	);
	await modal.attach();
	await new Promise((r) => setTimeout(r, 20));

	assert.equal(
		modal.modal.querySelector("[data-role='offline-item-status']")?.textContent,
		"Needs review",
	);
	assert.equal(
		modal.modal
			.querySelector("[data-role='offline-item-open']")
			?.getAttribute("href"),
		"/pages/p1",
	);
	assert.equal(
		modal.modal
			.querySelector("[data-role='offline-sync-open']")
			?.getAttribute("href"),
		"/pages/p2?tab=document",
	);

	modal.modal.querySelector("[data-role='offline-item-retry']").click();
	await new Promise((r) => setTimeout(r, 20));
	assert.equal(retriedId, "m-conflict");

	modal.modal.querySelector("[data-role='offline-item-discard']").click();
	await new Promise((r) => setTimeout(r, 20));
	assert.equal(cancelledId, "m-conflict");
	assert.equal(
		modal.modal.querySelector("[data-role='offline-mutation-item']"),
		null,
	);

	// Discarding a pending document edit deletes the sync record and refreshes the modal.
	modal.modal.querySelector("[data-role='offline-sync-discard']").click();
	await new Promise((r) => setTimeout(r, 20));
	assert.equal(
		modal.modal.querySelector("[data-role='offline-sync-item']"),
		null,
	);
	assert.equal((await storage.getAllSyncRecords()).length, 0);
	modal.destroy();
});

test("test_home_task_list_shows_undo_toast_for_snooze_and_non_recurring_complete", async (t) => {
	createBrowser(t, {
		formData: "native",
		html: `
			<div id="tasks" lp-component data-task-user="u-undo">
				<button type="button" lp-show="tasks:HomeTaskList" data-toggle="true">
					<div data-role="task-count">2</div>
				</button>
				<div data-widget="HomeTaskList" data-route="/l/get/tasks" data-scope="due" data-visible="true">
					<fieldset data-role="task-scope-bar"></fieldset>
					<p data-role="task-empty" hidden></p>
					<ul data-role="task-items">
						<li lp-entity data-key="t-1" data-name="Check pump" data-due-date="2026-12-18" data-postponed-from="">
							<input type="checkbox" data-role="complete" />
							<button type="button" data-role="change-due-date">Snooze</button>
						</li>
						<li lp-entity data-key="t-rec" data-name="Daily log" data-due-date="2026-12-18" data-postponed-from="">
							<input type="checkbox" data-role="complete" />
						</li>
					</ul>
				</div>
			</div>
		`,
	});

	const putCalls = [];
	const { HomeTaskList } = await esmock(
		"../../src/script/widgets/home/tasks.ts",
		{
			"../../src/script/shared/index.ts": {
				request: {
					put: async (route, data) => {
						const entries = Object.fromEntries(data.entries());
						putCalls.push({ route, entries });
						if (entries.restore === "true" || entries.completed === "false") {
							const frag = document.createElement("div");
							frag.innerHTML = `<li lp-entity data-key="t-1" data-name="Check pump" data-due-date="2026-12-18" data-postponed-from="">Restored</li>`;
							return { ok: true, html: frag, count: 2 };
						}
						if (route.includes("t-rec")) {
							return {
								ok: true,
								removed: true,
								completed: true,
								recurring: true,
								count: 1,
							};
						}
						return {
							ok: true,
							removed: true,
							completed: true,
							recurring: false,
							count: 1,
						};
					},
				},
			},
			"../../src/script/elements/combobox/index.ts": {
				Dropdown: class {
					init() {}
					destroy() {}
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (cb) => cb(),
			},
		},
	);

	const toastsShown = [];
	const tasksElt = document.getElementById("tasks");
	const widget = new HomeTaskList({
		target: tasksElt.querySelector("[data-widget='HomeTaskList']"),
		name: "HomeTaskList",
		component: { elt: tasksElt, active: null },
		view: {
			online: true,
			addFlash() {},
			syncHomeSectionState() {},
			showToast(opts) {
				toastsShown.push(opts);
				return Promise.resolve(null);
			},
		},
		endpoints: {
			completeTask: (k) => `/tasks/${k}/complete`,
			changeDueDate: (k) => `/tasks/${k}/due-date`,
		},
		visible: true,
	});
	widget.component.active = widget;
	widget.init();

	// 1. Snooze triggers Undo toast; invoking Undo restores previous due date + postponed_from.
	const t1 = widget.target.querySelector("[data-key='t-1']");
	await widget._postpone(
		t1,
		t1.querySelector("[data-role='change-due-date']"),
		"tomorrow",
	);
	assert.equal(toastsShown.length, 1);
	assert.equal(toastsShown[0].action.label, "Undo");
	await toastsShown[0].action.onClick();
	assert.equal(putCalls[1].entries.restore, "true");
	assert.equal(putCalls[1].entries.restoreDueDate, "2026-12-18");
	assert.ok(widget.target.querySelector("[data-key='t-1']"));

	// 2. Completing a non-recurring task (completed: true, recurring: false) shows Undo;
	// invoking Undo sends completed=false + restore=true + prior due date & postponedFrom.
	const restoredCheckbox = widget.target.querySelector(
		"[data-key='t-1'] [data-role='complete']",
	);
	if (restoredCheckbox) {
		restoredCheckbox.checked = true;
	}
	// Trigger _change directly on a dated task row with checkbox.
	const liComplete = document.createElement("li");
	liComplete.setAttribute("lp-entity", "");
	liComplete.dataset.key = "t-1";
	liComplete.dataset.name = "Check pump";
	liComplete.dataset.dueDate = "2026-12-18";
	liComplete.dataset.postponedFrom = "2026-12-17T12:00:00+00:00";
	const cb = document.createElement("input");
	cb.type = "checkbox";
	cb.dataset.role = "complete";
	cb.checked = true;
	liComplete.append(cb);
	widget.itemsContainer.append(liComplete);
	await widget._change({ target: cb });
	assert.equal(toastsShown.length, 2);
	assert.equal(toastsShown[1].action.label, "Undo");
	await toastsShown[1].action.onClick();
	assert.equal(putCalls.at(-1).entries.completed, "false");
	assert.equal(putCalls.at(-1).entries.restore, "true");
	assert.equal(putCalls.at(-1).entries.restoreDueDate, "2026-12-18");
	assert.equal(
		putCalls.at(-1).entries.restorePostponedFrom,
		"2026-12-17T12:00:00+00:00",
	);

	// 3. Completing a recurring task (completed: true, recurring: true) does NOT show Undo toast.
	const recCb = widget.target.querySelector(
		"[data-key='t-rec'] [data-role='complete']",
	);
	recCb.checked = true;
	await widget._change({ target: recCb });
	assert.equal(toastsShown.length, 2);

	widget.destroy();
});

test("test_automation_polling_uses_polling_coordinator_and_updates_dom_without_reload", async (t) => {
	createBrowser(t, {
		html: `
			<div lp-view data-kind="automation" data-automation-key="auto-1"
			     data-update-route="/automations/auto-1"
			     data-history-route="/automations/auto-1/history"
			     data-status-route="/automations/auto-1/status"
			     data-enabled="true" data-status="running"
			     data-operation-key="op-99" data-operation-revision="2">
				<button type="button" data-automation-action="toggle-enabled">
					<span class="icon"></span><span>Pause schedule</span>
				</button>
				<span data-role="automation-enabled-pill">Active</span>
				<span data-role="detail-running" hidden><span data-role="detail-running-label">Running</span></span>
				<div data-role="detail-history-empty" hidden></div>
				<button type="button" data-role="detail-clear-history"><span data-role="clear-label">Clear run history</span></button>
				<ul data-role="detail-run-list">
					<li data-role="detail-run-item">Run 1</li>
				</ul>
			</div>
		`,
	});

	const postCalls = [];
	const deleteCalls = [];
	const subscriptions = [];
	let unsubscribed = 0;

	class FakeEntity {
		constructor(elt) {
			this.elt = elt;
			this._destroyed = false;
			this.PollingCoordinator = {
				subscribe: (descriptor, options) => {
					subscriptions.push({ descriptor, options });
					return () => {
						unsubscribed += 1;
					};
				},
			};
		}
		hasUnsavedChanges() {
			return false;
		}
		destroy() {
			this._destroyed = true;
		}
	}

	const { default: AutomationView } = await esmock.strict(
		"../../src/script/views/automation.ts",
		{
			"../../src/script/views/base/entity.ts": { default: FakeEntity },
			"../../src/script/shared/request.ts": {
				request: {
					post: async (route, payload) => {
						postCalls.push({ route, payload });
						return { ok: true, automation: { enabled: payload.enabled } };
					},
					delete: async (route) => {
						deleteCalls.push(route);
						return { ok: true };
					},
					get: async () => ({
						ok: true,
						automation: { last_status: "running" },
					}),
				},
			},
		},
	);

	const root = document.querySelector("[lp-view]");
	const view = new AutomationView(root);
	const toasts = [];
	view.showToast = (opts) => {
		toasts.push(opts);
		return Promise.resolve(null);
	};
	view._confirmClearHistory = async () => true;

	// 1. hasUnsavedChanges tracks _dirty.
	assert.equal(view.hasUnsavedChanges(), false);
	view._dirty = true;
	assert.equal(view.hasUnsavedChanges(), true);

	// 2. _toggleEnabled updates pill, menu button, and shows toast without reloading.
	await view._toggleEnabled();
	assert.equal(postCalls.length, 1);
	assert.equal(root.dataset.enabled, "false");
	assert.equal(
		root.querySelector("[data-role='automation-enabled-pill']").textContent,
		"Paused",
	);
	assert.equal(
		root.querySelector(
			"[data-automation-action='toggle-enabled'] > span:last-child",
		).textContent,
		"Resume schedule",
	);
	assert.equal(toasts.at(-1).message, "Schedule paused.");

	// 3. _clearHistory clears rows and shows empty state + toast without reloading.
	await view._clearHistory();
	assert.equal(deleteCalls.length, 1);
	assert.equal(
		root.querySelectorAll("[data-role='detail-run-item']").length,
		0,
	);
	assert.equal(
		root.querySelector("[data-role='detail-history-empty']").hidden,
		false,
	);
	assert.equal(
		root.querySelector("[data-role='detail-clear-history']").hidden,
		true,
	);
	assert.equal(toasts.at(-1).message, "Run history cleared.");

	// 4. _pollUntilSettled subscribes to PollingCoordinator using type: "operation".
	view._pollUntilSettled();
	assert.equal(subscriptions.length, 1);
	assert.deepEqual(subscriptions[0].descriptor, {
		id: "automation-op:op-99",
		type: "operation",
		key: "op-99",
		revision: 2,
	});
	await subscriptions[0].options.onResult({
		status: "changed",
		payload: { phase_label: "Drafting summary", elapsed_seconds: 12 },
	});
	assert.ok(
		root
			.querySelector("[data-role='detail-running-label']")
			.textContent.includes("Drafting summary"),
	);
	view.destroy();
	assert.equal(unsubscribed, 1);
});

test("test_automation_list_subscribes_to_polling_coordinator_and_settles_in_place", async (t) => {
	createBrowser(t, {
		html: `
			<div id="automations">
				<div data-widget="AutomationList">
					<ul data-role="automation-items">
						<li data-role="automation-item"
						    data-automation-key="auto-2"
						    data-status="running"
						    data-operation-key="op-22"
						    data-operation-revision="1"
						    data-status-route="/automations/auto-2/status">
							<div data-role="automation-header">
								<span data-role="automation-status-pill">Running</span>
							</div>
							<button type="button" data-role="automation-play" aria-busy="true"></button>
							<div data-role="automation-progress">
								<span data-role="automation-phase"></span>
								<span data-role="automation-elapsed"></span>
							</div>
							<div data-role="automation-feedback" hidden>
								<span data-role="automation-feedback-text"></span>
								<a data-role="automation-feedback-link"></a>
							</div>
						</li>
					</ul>
				</div>
			</div>
		`,
	});

	const subscriptions = [];
	let unsubscribed = 0;
	const statusGets = [];

	const { AutomationList } = await esmock.strict(
		"../../src/script/widgets/automations.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					get: async (route) => {
						statusGets.push(route);
						return {
							ok: true,
							report_url: "/reports/r-22",
							automation: {
								key: "auto-2",
								name: "Daily digest",
								last_status: "executed",
								last_summary: "Digest complete.",
								enabled: true,
								url: "/automations/auto-2",
							},
						};
					},
				},
			},
		},
	);

	const compElt = document.getElementById("automations");
	const list = new AutomationList({
		target: compElt.querySelector("[data-widget='AutomationList']"),
		name: "AutomationList",
		component: { elt: compElt, name: "automations", active: null },
		view: {
			addFlash() {},
			PollingCoordinator: {
				subscribe(descriptor, options) {
					subscriptions.push({ descriptor, options });
					return () => {
						unsubscribed += 1;
					};
				},
			},
		},
	});
	const row = compElt.querySelector("[data-role='automation-item']");
	list._pollStatus(row);

	assert.equal(subscriptions.length, 1);
	assert.deepEqual(subscriptions[0].descriptor, {
		id: "automation-op:op-22",
		type: "operation",
		key: "op-22",
		revision: 1,
	});

	// Non-terminal update streams phase text without hitting /status.
	await subscriptions[0].options.onResult({
		status: "changed",
		payload: { phase_label: "Collecting tasks", elapsed_seconds: 8 },
	});
	assert.equal(statusGets.length, 0);
	assert.equal(
		row.querySelector("[data-role='automation-phase']").textContent,
		"Collecting tasks",
	);

	// Terminal operation unsubscribes and fetches /status once to render final summary.
	await subscriptions[0].options.onResult({
		status: "changed",
		payload: { phase_label: "Done", terminal: true },
	});
	assert.equal(unsubscribed, 1);
	assert.deepEqual(statusGets, ["/automations/auto-2/status"]);
	assert.equal(row.dataset.status, "executed");
	assert.equal(
		row.querySelector("[data-role='automation-feedback-text']").textContent,
		"Digest complete.",
	);
	list.destroy();
});

test("test_form_controller_queued_clears_unsaved_state_and_whole_form_modal_previews_description_diff", async (t) => {
	createBrowser(t, {
		html: `
			<form>
				<button type="submit"><span data-role="message">Save</span></button>
			</form>
			<div lp-edited-marker>
				<button type="button" data-role="edited-reset">Review</button>
			</div>
		`,
	});

	// 1. FormController.queued() clears unsavedState so navigating away doesn't trigger beforeunload.
	const { FormController } = await import(
		"../../src/script/forms/controller.ts"
	);
	const form = document.querySelector("form");
	const submitButton = form.querySelector("button[type='submit']");
	const widget = {
		target: form,
		submitButton,
		unsavedState: false,
		messages: { submit: "Save", queued: "Queued" },
		view: { elt: form, offline: true },
	};
	const controller = new FormController(widget);
	controller.markUnsavedState();
	assert.equal(widget.unsavedState, true);

	controller.queued();
	assert.equal(controller._queued, true);
	assert.equal(widget.unsavedState, false);

	// Subsequent edits after queuing re-arm unsavedState and clear _queued.
	controller.markUnsavedState();
	assert.equal(controller._queued, false);
	assert.equal(widget.unsavedState, true);
	controller.destroy();

	// 2. WholeFormRevisionModal uses non-overlapping secondary/submit buttons and previews Description diff.
	const { WholeFormRevisionModal } = await esmock.strict(
		"../../src/script/forms/revisions/modals.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: (cb) => {
					cb();
					return Promise.resolve(true);
				},
			},
		},
	);
	const marker = document.querySelector("[lp-edited-marker]");
	const reconciler = {
		view: { kind: "page" },
		_state: () => ({
			record: {
				id: "update:page:p1",
				fields: [["description", "Offline edited description"]],
			},
			response: {
				meta: { description: "Server saved description" },
			},
		}),
		resolveRevision: async () => {},
	};
	const modal = new WholeFormRevisionModal(reconciler, marker, {
		kind: "page",
		target: form,
	});
	await modal.init();
	const dialog = document.querySelector("dialog#modal");
	assert.ok(dialog);
	assert.equal(
		dialog.querySelector("[data-preview-role='queued'] p")?.textContent,
		"Offline edited description",
	);
	assert.equal(
		dialog.querySelector("[data-preview-role='saved'] p")?.textContent,
		"Server saved description",
	);
	const buttons = Array.from(dialog.querySelectorAll("button")).filter(
		(btn) => btn.getAttribute("lp-control") !== "close",
	);
	assert.equal(buttons.length, 2);
	assert.equal(buttons[0].className.includes("size-6"), false);
	assert.equal(buttons[0].className.includes("action-button-secondary"), true);
	assert.equal(buttons[1].className.includes("action-button"), true);
	modal.destroy();
});

test("test_sync_manager_discard_local_draft_blocks_rewrites_and_flags_active_editor", async (t) => {
	const dom = createBrowser(t, { formData: "native" });
	installIndexedDB(t, dom.window);
	setOfflineOwner("sync-discard-owner");

	const storage = await import("../../src/script/shared/offline.ts");
	const { SyncManager } = await import("../../src/script/shared/sync.ts");

	await storage.updateSyncRecord({
		sync_id: "active-doc",
		key: "p1",
		ydoc: "local-bytes",
		save: true,
	});
	await storage.updateSyncRecord({
		sync_id: "other-doc",
		key: "p2",
		ydoc: "other-bytes",
		save: true,
	});

	let unsubscribed = 0;
	const activeWidget = {
		syncId: "active-doc",
		key: "p1",
		syncData: { ydoc: "local-bytes" },
		checkpoint: () => ({ status: "ready", payload: { ydoc: "local-bytes" } }),
	};
	const manager = new SyncManager({
		components: { doc: { widgets: { Document: activeWidget } } },
		PollingCoordinator: null,
	});
	manager._subscriptions.set("active-doc", () => {
		unsubscribed += 1;
	});

	// Discarding an unmounted draft returns false and deletes only that record.
	assert.equal(await manager.discardLocalDraft("other-doc"), false);
	assert.equal(await storage.getSyncRecord("other-doc"), null);
	assert.ok(await storage.getSyncRecord("active-doc"));

	// Discarding the mounted editor's draft returns true, unsubscribes, deletes it, and blocks re-writes.
	assert.equal(await manager.discardLocalDraft("active-doc"), true);
	assert.equal(unsubscribed, 1);
	assert.equal(await storage.getSyncRecord("active-doc"), null);
	await manager._writeSyncRecord({
		sync_id: "active-doc",
		key: "p1",
		ydoc: "should-not-rewrite",
		save: true,
	});
	assert.equal(await storage.getSyncRecord("active-doc"), null);
	assert.deepEqual(manager._collect(true), []);
	manager.destroy();
});

test("test_whole_form_retry_applies_queued_draft_and_preserves_lp_select_inputs", async (t) => {
	createBrowser(t, {
		formData: "native",
		html: `
			<form data-widget="PageInfo" data-description="Saved online">
				<textarea name="description">Saved online</textarea>
				<div data-role="categories" lp-select data-preload='[{"id":"cat-key-1","name":"Wave 1 testing"}]'>
					<input name="category" data-index="category" data-multiple="true" />
				</div>
				<div lp-edited-marker></div>
			</form>
		`,
	});

	const { FormWidget } = await import(
		"../../src/script/widgets/base/formWidget.ts"
	);
	const form = document.querySelector("form[data-widget='PageInfo']");
	const widget = new FormWidget({
		target: form,
		name: "PageInfo",
		view: { elt: document.body, online: true },
	});

	let capturedNextTarget = null;
	widget.prepareMount = async ({ nextTarget }) => {
		capturedNextTarget = nextTarget;
		return { commit: () => true, discard: () => {} };
	};

	const serverHtml = new DOMParser().parseFromString(
		`<form data-widget="PageInfo" data-description="Saved online">
			<div data-role="categories" lp-select data-preload='[{"id":"cat-key-1","name":"Wave 1 testing"}]'>
				<input name="category" data-index="category" data-multiple="true" />
			</div>
			<input type="text" name="custom_text" value="Server text" />
			<div lp-edited-marker></div>
		</form>`,
		"text/html",
	);
	const queuedRecord = {
		id: "update:page:p1",
		fields: [
			["description", "Queued offline description"],
			["category", "ahVsYWduaWFwcGUtZXhwZXJpbWVudHM"],
			["custom_text", "Queued text"],
		],
		form_controls: [
			{
				name: "category",
				options: [
					{
						id: "ahVsYWduaWFwcGUtZXhwZXJpbWVudHM",
						name: "Wave 1 testing",
					},
				],
			},
		],
	};

	await widget.prepareLocalRevision(
		{ html: serverHtml, schema: null, submission: null },
		{ draft: queuedRecord },
	);

	assert.ok(capturedNextTarget);
	assert.equal(
		capturedNextTarget.dataset.description,
		"Queued offline description",
	);
	assert.equal(
		capturedNextTarget.querySelector("input[name='custom_text']")?.value,
		"Queued text",
	);
	const categoryInput = capturedNextTarget.querySelector(
		"input[name='category']",
	);
	assert.equal(categoryInput?.value, "");
	assert.equal(categoryInput?.getAttribute("value"), null);
	assert.deepEqual(
		JSON.parse(
			capturedNextTarget.querySelector("[data-role='categories']")?.dataset
				.preload || "[]",
		),
		[
			{
				id: "ahVsYWduaWFwcGUtZXhwZXJpbWVudHM",
				name: "Wave 1 testing",
			},
		],
	);
});

test("test_resolve_revision_local_passes_draft_clears_conflict_before_replay_and_clears_queued_button", async (t) => {
	const dom = createBrowser(t, {
		formData: "native",
		html: `
			<div lp-entity data-key="page-1" data-fingerprint="fp-2">
				<form data-widget="PageInfo" lp-offline>
					<div lp-edited-marker data-visible="true">
						<span data-role="edited-message"></span>
						<button type="button" data-role="edited-reset">Review versions</button>
					</div>
				</form>
			</div>
		`,
	});
	installIndexedDB(t, dom.window);
	setOfflineOwner("reconcile-local-owner");

	const { EditReconciler } = await esmock.strict(
		"../../src/script/forms/revisions/reconciler.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: (cb) => {
					cb();
					return Promise.resolve(true);
				},
			},
		},
	);
	const { OfflineQueue } = await esmock.strict(
		"../../src/script/shared/offlineQueue.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					put: async () => ({ ok: true }),
				},
			},
		},
	);

	const form = document.querySelector("form[data-widget='PageInfo']");
	const marker = form.querySelector("[lp-edited-marker]");
	const queuedRecord = {
		id: "update:page:page-1",
		action: "update",
		kind: "page",
		method: "PUT",
		route: "/pages/page-1/info",
		target_key: "page-1",
		fingerprint: "fp-1",
		fields: [["description", "Queued offline"]],
		created_at: 1,
	};

	let receivedDraft = null;
	let conflictDuringRebase = "unset";
	let replayedCount = 0;
	let invalidatedKey = null;

	const widget = {
		key: "page-1",
		target: form,
		formData: new FormData(),
		form: { _queued: false },
		async prepareLocalRevision(_response, options) {
			receivedDraft = options.draft ?? null;
			return () => {};
		},
		handleOfflineQueue({ phase }) {
			if (phase === "queued") this.form._queued = true;
			if (phase === "replayed") {
				this.form._queued = false;
				replayedCount += 1;
			}
		},
	};
	form._lp_widget = widget;

	const view = {
		online: true,
		elt: document.body,
		components: { info: { widgets: { PageInfo: widget } } },
		EditWatcher: {
			invalidate: async (key) => {
				invalidatedKey = key;
				// Simulate a poll that returned unchanged and did not remount the form.
			},
		},
	};
	const queue = new OfflineQueue(view);
	await queue.queue(queuedRecord);
	view.offlineQueue = queue;

	const reconciler = new EditReconciler(view);
	const origRebase = queue.rebaseSubmit.bind(queue);
	queue.rebaseSubmit = async (...args) => {
		conflictDuringRebase = reconciler._conflictFor(marker, widget);
		return origRebase(...args);
	};

	reconciler._setConflict(marker, widget, {
		kind: "whole-review",
		response: { meta: { description: "Saved online" } },
		fingerprint: "fp-2",
		modified: "2026-12-17T21:40:00+00:00",
		record: queue.records[0],
		remoteSnapshot: "snap-remote",
		schemaChanged: false,
		autofillOnly: false,
		message: "The saved form changed while this update was queued.",
	});

	await reconciler.resolveRevision(marker, "local");

	assert.equal(receivedDraft?.id, "update:page:page-1");
	assert.equal(conflictDuringRebase, null);
	assert.equal(invalidatedKey, "page-1");
	assert.equal(replayedCount, 1);
	assert.equal(widget.form._queued, false);
	assert.deepEqual(queue.records, []);
	queue.destroy();
	reconciler.destroy();
});
