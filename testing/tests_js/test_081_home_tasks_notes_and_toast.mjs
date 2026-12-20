import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";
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

test("test_home_task_list_scopes_persist_paginate_and_fallback_legacy_all", async (t) => {
	const dom = createBrowser(t, {
		html: `
			<div lp-view data-kind="home" data-user="u-scope">
				<div id="tasks" lp-component data-task-user="u-scope">
					<button type="button" lp-show="tasks:HomeTaskList" data-toggle="true">
						<div data-role="task-count">0</div>
					</button>
					<div data-role="task-feedback" data-visible="false">
						<span data-role="task-feedback-text"></span>
					</div>
					<form data-widget="CreateUserTask">
						<input type="hidden" name="scope" value="due" data-role="task-scope-input">
					</form>
					<div data-widget="HomeTaskList" data-route="/l/get/tasks" data-scope="due" data-has-more="false" data-has-back="false" data-visible="true">
						<fieldset data-role="task-scope-bar">
							<label data-role="task-scope" data-scope="overdue" data-active="false"><input type="radio" name="home-task-scope" value="overdue"></label>
							<label data-role="task-scope" data-scope="due" data-active="true"><input type="radio" name="home-task-scope" value="due" checked></label>
							<label data-role="task-scope" data-scope="unscheduled" data-active="false"><input type="radio" name="home-task-scope" value="unscheduled"></label>
						</fieldset>
						<p data-role="task-empty" hidden></p>
						<ul data-role="task-items"></ul>
					</div>
				</div>
			</div>
		`,
	});

	// Legacy saved "all" preference falls back cleanly to "due".
	localStorage.setItem("home-task-scope:u-scope", JSON.stringify("all"));

	const requestedRoutes = [];
	const { HomeTaskList } = await esmock(
		"../../src/script/widgets/home/tasks.ts",
		{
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

	const makeFragment = ({
		scope,
		items,
		hasMore = false,
		hasBack = false,
		nextCursor = "",
	}) => {
		const frag = document.createElement("div");
		const listItems = items
			.map(
				(item) =>
					`<li lp-entity data-key="${item.key}" data-due-date="${item.dueDate}">${item.name}</li>`,
			)
			.join("");
		const pagination =
			hasMore || hasBack
				? `<div data-role="task-pagination">
						${hasBack ? `<button type="button" lp-control="previous" data-route="/l/get/tasks?scope=${scope}"></button>` : ""}
						${hasMore ? `<button type="button" lp-control="next" data-route="/l/get/tasks?scope=${scope}&cursor=${nextCursor}"></button>` : ""}
				   </div>`
				: "";
		frag.innerHTML = `
			<div data-widget="HomeTaskList" data-route="/l/get/tasks" data-scope="${scope}" data-has-more="${hasMore}" data-has-back="${hasBack}" data-visible="true">
				<fieldset data-role="task-scope-bar">
					<label data-role="task-scope" data-scope="overdue" data-active="${scope === "overdue"}"><input type="radio" name="home-task-scope" value="overdue"></label>
					<label data-role="task-scope" data-scope="due" data-active="${scope === "due"}"><input type="radio" name="home-task-scope" value="due"></label>
					<label data-role="task-scope" data-scope="unscheduled" data-active="${scope === "unscheduled"}"><input type="radio" name="home-task-scope" value="unscheduled"></label>
				</fieldset>
				<p data-role="task-empty" hidden></p>
				<ul data-role="task-items">${listItems}</ul>
				${pagination}
			</div>
		`;
		return frag;
	};

	const tasksElt = document.querySelector("#tasks");
	const target = tasksElt.querySelector("[data-widget='HomeTaskList']");
	const widget = new HomeTaskList({
		target,
		name: "HomeTaskList",
		component: { elt: tasksElt, active: null },
		view: {
			online: true,
			addFlash() {},
			syncHomeSectionState() {},
			async _refreshHomeWidget(_comp, w) {
				requestedRoutes.push(w.route);
				const items =
					w.scope === "overdue"
						? Array.from({ length: 10 }, (_, idx) => ({
								key: `t-ov-${idx}`,
								dueDate: "2026-12-01",
								name: `Overdue ${idx}`,
							}))
						: [{ key: "t-uns-1", dueDate: "", name: "Undated" }];
				const frag = makeFragment({
					scope: w.scope,
					items,
					hasMore: w.scope === "overdue",
					nextCursor: w.scope === "overdue" ? "ov-p2" : "",
				});
				w.refresh({ ok: true, html: frag });
				return true;
			},
		},
		endpoints: {
			completeTask: (k) => `/tasks/${k}/complete`,
			changeDueDate: (k) => `/tasks/${k}/due`,
		},
		visible: true,
	});
	widget.component.active = widget;
	widget.init();
	assert.equal(widget.scope, "due");
	assert.equal(widget.route, "/l/get/tasks?scope=due");

	// Switch to Overdue via radio change -> renders past header and "10+" count badge.
	const overdueRadio = target.querySelector("input[value='overdue']");
	overdueRadio.checked = true;
	overdueRadio.dispatchEvent(new dom.window.Event("change", { bubbles: true }));
	await new Promise((r) => setTimeout(r, 0));

	assert.equal(widget.scope, "overdue");
	assert.deepEqual(requestedRoutes, ["/l/get/tasks?scope=overdue"]);
	assert.equal(
		JSON.parse(localStorage.getItem("home-task-scope:u-scope")),
		"overdue",
	);
	assert.equal(
		tasksElt.querySelector("[data-role='task-scope-input']").value,
		"overdue",
	);
	assert.equal(
		tasksElt.querySelector("[data-role='task-scope-input']").defaultValue,
		"overdue",
	);
	const countEl = tasksElt.querySelector("[data-role='task-count']");
	assert.equal(countEl.textContent, "10+");
	assert.equal(countEl.dataset.kind, "task");
	const headers = Array.from(
		widget.target.querySelectorAll("[data-role='date-header']"),
	);
	assert.equal(headers.length, 1);
	assert.equal(headers[0].dataset.due, "past");

	// Paginate to page 2 of Overdue -> badge stays "10+", Previous button points back to page 1 route.
	const paginatedUrls = [];
	await widget.paginate(
		"next",
		"/l/get/tasks?scope=overdue&cursor=ov-p2",
		async (url) => {
			paginatedUrls.push(url);
			return {
				ok: true,
				html: makeFragment({
					scope: "overdue",
					items: [
						{ key: "t-ov-11", dueDate: "2026-12-05", name: "Overdue 11" },
					],
					hasMore: false,
					hasBack: true,
				}),
			};
		},
	);
	assert.deepEqual(paginatedUrls, ["/l/get/tasks?scope=overdue&cursor=ov-p2"]);
	assert.equal(countEl.textContent, "10+");
	assert.equal(
		widget.target.querySelector("[lp-control='previous']").dataset.route,
		"/l/get/tasks?scope=overdue",
	);

	// Switching scope resets pagination stack and shows exact count on single-page tab.
	const unscheduledRadio = widget.target.querySelector(
		"input[value='unscheduled']",
	);
	unscheduledRadio.checked = true;
	unscheduledRadio.dispatchEvent(
		new dom.window.Event("change", { bubbles: true }),
	);
	await new Promise((r) => setTimeout(r, 0));
	assert.equal(widget.scope, "unscheduled");
	assert.deepEqual(widget._paginationStack, []);
	assert.equal(countEl.textContent, "1");
	assert.equal(
		widget.target.querySelectorAll("[data-role='date-header']").length,
		0,
	);

	// Verify created() feedback qualifiers across Overdue, Due Soon, and No Due Date.
	widget.scope = "overdue";
	widget.created({
		removed: true,
		name: "Pay rent",
		scheduled: true,
		overdue: false,
	});
	widget.postreconcile();
	assert.equal(
		tasksElt.querySelector("[data-role='task-feedback-text']").textContent,
		"“Pay rent” saved to My Page (not overdue).",
	);

	widget.scope = "due";
	widget.created({
		removed: true,
		name: "Old chore",
		scheduled: true,
		overdue: true,
	});
	widget.postreconcile();
	assert.equal(
		tasksElt.querySelector("[data-role='task-feedback-text']").textContent,
		"“Old chore” saved to My Page (overdue).",
	);

	// CreateUserTask.formData always stamps the live active scope even when the hidden input was reset to "due".
	const { CreateUserTask } = await import(
		"../../src/script/widgets/taskSettings.ts"
	);
	const createForm = tasksElt.querySelector("[data-widget='CreateUserTask']");
	const hiddenScope = createForm.querySelector(
		"[data-role='task-scope-input']",
	);
	hiddenScope.value = "due";
	widget.scope = "unscheduled";
	const createStub = Object.create(CreateUserTask.prototype);
	createStub.target = createForm;
	createStub.form = { formData: new dom.window.FormData(createForm) };
	createStub.component = { elt: tasksElt, widgets: { HomeTaskList: widget } };
	assert.equal(createStub.formData.get("scope"), "unscheduled");

	widget.destroy();
});

test("test_inline_note_editor_and_home_note_promotion", async (t) => {
	const dom = createBrowser(t, {
		html: `
			<div lp-view data-kind="home" data-user="u-note">
				<div id="notes" lp-component>
					<ul data-widget="HomeActivityList">
						<li data-key="n-1" data-kind="note" data-scope="home" data-visibility="private"
						    data-has-photo="false" data-allow-everyone="true" data-edit-route="/l/notes/n-1">
							<div data-role="note-content">
								<p data-role="note-body">Fix generator relay\nInspect contacts and replace fuse</p>
							</div>
							<div data-role="note-actions">
								<button type="button" data-action="edit-note">Edit</button>
							</div>
						</li>
					</ul>
				</div>
				<div id="tasks" lp-component>
					<button type="button" lp-show="tasks:CreateUserTask">+</button>
					<form data-widget="CreateUserTask" data-visible="false">
						<input type="text" name="name" />
						<textarea name="description"></textarea>
					</form>
				</div>
				<div id="pages" lp-component>
					<button type="button" lp-show="pages:CreatePage">+</button>
					<form data-widget="CreatePage" data-visible="false">
						<input type="text" name="name" />
						<textarea name="description"></textarea>
					</form>
				</div>
				<div id="tools" lp-component>
					<button type="button" lp-show="tools:CreateToolReport">+</button>
					<form data-widget="CreateToolReport" data-visible="false">
						<textarea name="instructions"></textarea>
					</form>
				</div>
			</div>
		`,
	});

	const patchCalls = [];
	const { openInlineNoteEditor, splitNoteForPromotion } = await esmock(
		"../../src/script/shared/noteEditor.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					patch: async (url, payload) => {
						patchCalls.push({ url, payload });
						const frag = document.createElement("div");
						frag.innerHTML = `<li data-key="n-1" data-kind="note" data-scope="home" data-visibility="${payload.visibility}" data-has-photo="false" data-allow-everyone="true"><div data-role="note-content"><p data-role="note-body">${payload.body}</p></div><div data-role="note-actions"><button type="button" data-action="edit-note">Edit</button></div></li>`;
						return { ok: true, html: frag };
					},
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (cb) => cb(),
			},
		},
	);

	const split = splitNoteForPromotion("First line\nSecond line\nThird line");
	assert.equal(split.title, "First line");
	assert.equal(split.description, "Second line\nThird line");

	// Inline editor opens, cancels cleanly on Escape, then saves on Ctrl+Enter.
	const item = document.querySelector("li[data-key='n-1']");
	const form1 = openInlineNoteEditor(item, { online: true });
	assert.ok(form1);
	assert.equal(item.dataset.editing, "true");
	form1
		.querySelector("textarea")
		.dispatchEvent(
			new dom.window.KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
		);
	assert.equal(item.dataset.editing, undefined);

	let savedCalled = false;
	const form2 = openInlineNoteEditor(item, {
		online: true,
		onSaved: () => {
			savedCalled = true;
		},
	});
	form2.querySelector("textarea").value = "Updated relay note";
	form2.querySelector("input[value='everyone']").checked = true;
	form2.querySelector("textarea").dispatchEvent(
		new dom.window.KeyboardEvent("keydown", {
			key: "Enter",
			ctrlKey: true,
			bubbles: true,
		}),
	);
	await new Promise((r) => setTimeout(r, 0));
	assert.equal(patchCalls.length, 1);
	assert.deepEqual(patchCalls[0], {
		url: "/l/notes/n-1",
		payload: { body: "Updated relay note", visibility: "everyone" },
	});
	assert.equal(savedCalled, true);
	assert.equal(
		document.querySelector("li[data-key='n-1'] [data-role='note-body']")
			.textContent,
		"Updated relay note",
	);

	// Home.promoteNote prefills Task, Page, and AI Plan non-destructively.
	class FakeCore {
		constructor(elt) {
			this.elt = elt;
			this.components = {};
			this._destroyed = false;
		}
		getComponent(elt) {
			return elt ? { elt, name: elt.id, active: null, widgets: {} } : null;
		}
		async renderComponent() {}
		destroy() {}
	}
	const { default: Home } = await esmock("../../src/script/views/home.ts", {
		"../../src/script/views/base/core.ts": { default: FakeCore },
		"../../src/script/shared/transitions.ts": {
			withTransition: async (cb) => cb(),
		},
	});
	const home = new Home(document.querySelector("[lp-view]"));
	await home.promoteNote(
		"task",
		"Replace belt\nOrder 42-inch V-belt from supplier",
	);
	assert.equal(
		document.querySelector("#tasks input[name='name']").value,
		"Replace belt",
	);
	assert.equal(
		document.querySelector("#tasks textarea[name='description']").value,
		"Order 42-inch V-belt from supplier",
	);

	await home.promoteNote("page", "Boiler Room Checklist\nDaily startup steps");
	assert.equal(
		document.querySelector("#pages input[name='name']").value,
		"Boiler Room Checklist",
	);
	assert.equal(
		document.querySelector("#pages textarea[name='description']").value,
		"Daily startup steps",
	);

	await home.promoteNote("ai", "Summarize maintenance logs from this week");
	assert.equal(
		document.querySelector("#tools textarea[name='instructions']").value,
		"Summarize maintenance logs from this week",
	);
	// Original note remains intact.
	assert.ok(document.querySelector("li[data-key='n-1']"));
});

test("test_shell_toast_supports_actions_hover_focus_pause_and_dialog_deferral", async (t) => {
	const dom = createBrowser(t, {
		html: `<button type="button" id="trigger">Open</button>`,
	});
	const { ShellToast } = await import("../../src/script/shared/toast.ts");
	const toasts = new ShellToast();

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

	toastEl.querySelector("[data-role='toast-action']").click();
	await new Promise((r) => setTimeout(r, 10));
	assert.equal(undone, 1);
	assert.equal(region.querySelector("[data-role='toast']"), null);

	// While a modal <dialog open> is visible, new toasts defer until dialog closes.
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

	region.querySelector("[data-role='toast-dismiss']").click();
	assert.equal(region.querySelector("[data-role='toast']"), null);
	toasts.clear();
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

	// 2. Completing a non-recurring task (completed: true, recurring: false) shows Undo.
	const restoredCheckbox = widget.target.querySelector(
		"[data-key='t-1'] [data-role='complete']",
	);
	if (restoredCheckbox) {
		restoredCheckbox.checked = true;
	}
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
