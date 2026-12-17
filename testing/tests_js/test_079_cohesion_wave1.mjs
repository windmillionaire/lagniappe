import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

test("test_checkbox_unchecked_condition_and_hidden_status_trigger_guard", async (t) => {
	createBrowser(t, { html: "<div></div>" });
	const { CheckboxElement } = await import(
		"../../src/script/elements/checkbox.ts"
	);
	const { StatusElement } = await import("../../src/script/elements/status.ts");

	const elements = new Map();
	const renderer = {
		id: "r1",
		kind: "page",
		readonly: false,
		elements,
	};
	const checkbox = new CheckboxElement(
		renderer,
		{ id: "cb1", type: "checkbox", label: "Verified" },
		false,
	);
	void checkbox.elt;
	elements.set("cb1-r1", checkbox);

	assert.equal(checkbox.active(true), false);
	assert.equal(checkbox.active(false), true);

	const status = new StatusElement(renderer, {
		id: "st1",
		type: "status",
		status: [{ id: "cb1", checked: false, text: "Needs verification" }],
	});
	void status.elt;
	status.update();
	assert.equal(status.elt.dataset.visible, "true");
	assert.equal(status.messageElement.textContent, "Needs verification");

	// Hiding the trigger element prevents its status badge from firing.
	checkbox.elt.dataset.visible = "false";
	status.update();
	assert.equal(status.elt.dataset.visible, "false");
	assert.equal(status.messageElement.textContent, "");
});

test("test_entity_tab_change_syncs_url_after_initial_layout", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/pages/p1",
		html: `
			<div id="root">
				<div id="layout"></div>
				<section id="tabs"><section id="info" lp-component data-tab="true"></section></section>
				<nav id="mobile-nav" lp-nav data-nav="mobile"></nav>
			</div>
		`,
	});
	const { default: Entity } = await esmock.strict(
		"../../src/script/views/base/entity.ts",
		{
			"../../src/script/elements/nav.ts": { NavElement: class {} },
			"../../src/script/shared/transitions.ts": {
				withTransition: async (fn) => fn(),
			},
			"../../src/script/views/base/core.ts": {
				default: class {
					constructor(node) {
						this.elt = node;
						this.hash = "page-hash";
						this.components = {};
					}
					async init() {}
				},
			},
		},
	);

	const view = new Entity(document.getElementById("root"));
	const docTab = document.createElement("section");
	docTab.dataset.tab = "true";

	// During initial layout commit, URL is not overwritten.
	view._syncingLayout = true;
	view._tabChange({
		detail: { subcomponent: { name: "document", elt: docTab } },
	});
	assert.equal(window.location.search, "");

	// Subsequent user tab switches sync ?tab= via replaceState.
	view._syncingLayout = false;
	view._tabChange({
		detail: { subcomponent: { name: "document", elt: docTab } },
	});
	assert.equal(window.location.search, "?tab=document");
	assert.equal(localStorage.getItem("page-hash-active"), "document");
});

test("test_submission_manager_offline_unqueueable_update_reenables_and_reports_error", async (t) => {
	createBrowser(t, { html: "<div></div>" });
	const { SubmissionManager } = await esmock.strict(
		"../../src/script/views/base/submission.ts",
		{
			"../../src/script/shared/connectivity.ts": {
				connectivity: { online: false },
			},
		},
	);

	const calls = [];
	const view = {
		online: false,
		components: {},
		offlineQueue: {
			async queueSubmit() {
				return null;
			},
		},
	};
	const component = {
		active: null,
		route: "/tasks/t1",
		enable() {
			calls.push("enable");
		},
		showError(message) {
			calls.push(`error:${message}`);
		},
	};
	const manager = new SubmissionManager(view);
	await manager.update(component, new FormData(), "/tasks/t1");

	assert.ok(calls.includes("enable"));
	assert.ok(calls.some((entry) => entry.startsWith("error:")));
});

test("test_baselist_handles_offline_page_note_queue_and_cancel", async (t) => {
	createBrowser(t, {
		html: `<ul data-widget="BaseList" data-offline-surface="page" data-route="/pages/p1/notes" data-persistent="true"></ul>`,
	});
	const { BaseList } = await import(
		"../../src/script/elements/base/baseList.ts"
	);
	const ul = document.querySelector("ul");
	const list = new BaseList({
		target: ul,
		name: "BaseList",
		component: { active: null },
		view: { addFlash() {} },
	});
	list.init();

	const record = {
		id: "rec-1",
		kind: "note",
		action: "create",
		route: "/pages/p1/notes",
		client_key: "offline:rec-1",
		fields: [
			["body", "Offline page note"],
			["visibility", "everyone"],
		],
	};
	const queue = {
		field: (rec, name) => rec.fields.find(([k]) => k === name)?.[1] || "",
		response: (element) => {
			const doc = document.implementation.createHTMLDocument("");
			doc.body.appendChild(element);
			return { ok: true, html: doc };
		},
	};

	const queuedResponse = list.handleOfflineQueue({
		phase: "queued",
		queue,
		record,
	});
	assert.ok(queuedResponse?.html);
	list.created(queuedResponse);
	list.postreconcile();
	assert.equal(ul.querySelectorAll("li[data-key='offline:rec-1']").length, 1);
	assert.match(ul.textContent, /Offline page note/);
	assert.match(ul.textContent, /Pending sync/);

	await list.handleOfflineQueue({ phase: "cancelled", queue, record });
	assert.equal(ul.querySelectorAll("li[data-key='offline:rec-1']").length, 0);
	list.destroy();
});

test("test_readonly_document_toolbar_shows_only_utility_tools_and_find_without_replace", async (t) => {
	createBrowser(t, { html: "<div></div>" });
	const { independentEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { Toolbar } = await import(
		"../../src/script/elements/editor/toolbar.ts"
	);

	const tabWrapper = document.body.appendChild(document.createElement("div"));
	tabWrapper.dataset.visible = "true";
	const widget = tabWrapper.appendChild(document.createElement("div"));
	const editorHost = widget.appendChild(document.createElement("div"));
	const editor = independentEditor(
		editorHost,
		"<h1>Overview</h1><p>Findable phrase here.</p><h2>Details</h2><p>More text.</p>",
		{ editable: false },
	);
	const toolbar = new Toolbar({
		target: widget,
		container: editorHost,
		editor,
		kind: "page",
		readonly: true,
	});
	toolbar.init();
	widget.prepend(toolbar.element);

	try {
		assert.equal(toolbar.element.dataset.readonly, "true");
		assert.equal(
			toolbar.element.querySelector("[data-role='toolbar-menus']"),
			null,
		);
		assert.equal(
			toolbar.element.querySelector("[data-role='save-status']"),
			null,
		);
		const utilityButtons = Array.from(
			toolbar.element.querySelectorAll(
				"[data-role='toolbar-utilities'] > button",
			),
		).map((btn) => btn.title);
		assert.deepEqual(utilityButtons, [
			"Document Outline",
			"Find in document",
			"Toggle Focus",
		]);
		const outlineBtn = toolbar.element.querySelector(
			"button[data-action='documentOutline']",
		);
		assert.equal(outlineBtn.hidden, false);

		// Cmd/Ctrl+F at document level opens Find-only bar on read-only docs (where editor DOM cannot focus).
		const findShortcut = new window.KeyboardEvent("keydown", {
			key: "f",
			ctrlKey: true,
			bubbles: true,
			cancelable: true,
		});
		document.dispatchEvent(findShortcut);
		assert.equal(findShortcut.defaultPrevented, true);
		await new Promise((resolve) => setTimeout(resolve, 20));
		const findPanel = toolbar.element.querySelector(
			"[data-role='editor-find-replace']",
		);
		assert.ok(findPanel);
		assert.equal(toolbar.element.dataset.openForm, "findReplace");
		assert.equal(
			findPanel.querySelector("button[data-action='toggle-replace']").hidden,
			true,
		);
		assert.equal(
			findPanel.querySelector("[data-role='replace-row']").hidden,
			true,
		);

		// Hidden Document tab must not hijack Cmd/Ctrl+F.
		await toolbar.closeForm("findReplace");
		tabWrapper.dataset.visible = "false";
		const hiddenShortcut = new window.KeyboardEvent("keydown", {
			key: "f",
			ctrlKey: true,
			bubbles: true,
			cancelable: true,
		});
		document.dispatchEvent(hiddenShortcut);
		assert.equal(hiddenShortcut.defaultPrevented, false);
		tabWrapper.dataset.visible = "true";

		// Outline jump uses sticky resting top + height instead of unstuck rect.bottom.
		outlineBtn.click();
		await new Promise((resolve) => setTimeout(resolve, 20));
		assert.ok(toolbar.outline?.visible);
		let scrolledTo = null;
		window.scrollTo = (opts) => {
			scrolledTo = opts;
		};
		toolbar.element.style.position = "sticky";
		toolbar.element.style.top = "64px";
		toolbar.element.getBoundingClientRect = () => ({
			top: 240,
			bottom: 304,
			height: 64,
			left: 0,
			right: 1280,
			width: 1280,
			x: 0,
			y: 240,
			toJSON() {},
		});
		const h2El = editor.view.dom.querySelector("h2");
		h2El.getBoundingClientRect = () => ({
			top: 900,
			bottom: 932,
			height: 32,
			left: 0,
			right: 800,
			width: 800,
			x: 0,
			y: 900,
			toJSON() {},
		});
		const items = Array.from(
			toolbar.outline.panel.querySelectorAll("button[data-heading-pos]"),
		);
		items[1].click();
		// 900 - (64 sticky top + 64 height) - 16 gap = 756 (not 900 - 304 - 16 = 580)
		assert.equal(scrolledTo?.top, 756);
	} finally {
		toolbar.destroy();
		editor.destroy();
	}
});

test("test_inline_rename_and_description_edit_surface_errors_on_patch_failure", async (t) => {
	createBrowser(t, {
		html: `
			<div id="view" data-can-edit="true">
				<div data-nav="view">
					<div data-menu-anchor><span data-role="title">Project Alpha</span></div>
				</div>
				<div data-role="description" data-description="Old desc" hidden></div>
			</div>
		`,
	});
	const { startProjectDescriptionEdit, startProjectRename } =
		await esmock.strict(
			"../../src/script/widgets/projectHeader.ts",
			{},
			{
				"../../src/script/shared/index.ts": {
					request: {
						async patch() {
							return { ok: false, error: "Permission denied" };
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
	renameForm.querySelector("input[name='name']").value = "Renamed";
	renameForm.dispatchEvent(
		new window.Event("submit", { bubbles: true, cancelable: true }),
	);
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.ok(elt.querySelector("[data-role='rename-form']"));
	assert.equal(
		elt.querySelector("[data-role='rename-error']")?.textContent,
		"Permission denied",
	);

	startProjectDescriptionEdit(view);
	const descForm = elt.querySelector("[data-role='description-editor']");
	descForm.querySelector("textarea[name='description']").value = "New desc";
	descForm.dispatchEvent(
		new window.Event("submit", { bubbles: true, cancelable: true }),
	);
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.ok(elt.querySelector("[data-role='description-editor']"));
	assert.equal(
		elt.querySelector("[data-role='description-error']")?.textContent,
		"Permission denied",
	);
});

test("test_form_renderer_clears_status_when_visibility_hides_trigger", async (t) => {
	createBrowser(t, { html: `<div id="host"></div>` });
	const { FormRenderer } = await esmock.strict(
		"../../src/script/forms/renderer.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: (fn) => fn(),
			},
		},
	);
	const { CheckboxElement } = await import(
		"../../src/script/elements/checkbox.ts"
	);
	const { StatusElement } = await import("../../src/script/elements/status.ts");

	const host = document.getElementById("host");
	const schema = [
		{ id: "gate", type: "checkbox", title: "Gate" },
		{
			id: "nested",
			type: "checkbox",
			title: "Conditional",
			visibility: [{ id: "gate", type: "checkbox", checked: true }],
		},
		{
			id: "st",
			type: "status",
			status: [
				{
					id: "nested",
					type: "checkbox",
					checked: true,
					text: "conditional checked",
				},
			],
		},
	];
	const renderer = new FormRenderer({
		id: "f1",
		kind: "task",
		readonly: false,
		schema,
		submission: { gate: true, nested: true },
		target: host,
	});
	const gate = new CheckboxElement(renderer, schema[0], true);
	const nested = new CheckboxElement(renderer, schema[1], true);
	const status = new StatusElement(renderer, schema[2]);
	host.append(gate.elt, nested.elt, status.elt);
	renderer.elements.set(gate.id, gate);
	renderer.elements.set(nested.id, nested);
	renderer.elements.set(status.id, status);
	await renderer._initStatusTriggers();
	await renderer._initVisibilityTriggers();
	renderer._updateDerivedState();

	assert.equal(nested.elt.dataset.visible, "true");
	assert.equal(status.elt.dataset.visible, "true");
	assert.equal(status.messageElement.textContent, "conditional checked");

	// Unchecking Gate hides Conditional and clears the dependent Status badge.
	const gateInput = gate.elt.querySelector("input[type='checkbox']");
	gateInput.checked = false;
	renderer._onChange({ target: gateInput });
	assert.equal(nested.elt.dataset.visible, "false");
	assert.equal(status.elt.dataset.visible, "false");
	assert.equal(status.messageElement.textContent, "");

	// Re-checking Gate restores Conditional and re-triggers the Status badge.
	gateInput.checked = true;
	renderer._onChange({ target: gateInput });
	assert.equal(nested.elt.dataset.visible, "true");
	assert.equal(status.elt.dataset.visible, "true");
	assert.equal(status.messageElement.textContent, "conditional checked");
});

test("test_builder_preserves_default_titles_uses_unchecked_icon_and_centers_checkbox_badge", async (t) => {
	createBrowser(t, { html: "<div></div>" });
	const { default: FormBuilder } = await import(
		"../../src/script/views/builder/builder.ts"
	);
	const { ConditionTarget } = await import(
		"../../src/script/views/builder/conditions/base.ts"
	);
	const { ModelElement } = await import(
		"../../src/script/views/builder/panels/model.ts"
	);

	// FormBuilder.createElement seeds presentation defaults onto new schemas.
	const stubBuilder = {
		elements: new Map(),
		htmlFields: {},
		selectedElement: null,
	};
	const createdCheckbox = FormBuilder.prototype.createElement.call(
		stubBuilder,
		{ type: "checkbox" },
	);
	assert.ok(createdCheckbox);
	const createdEntry = Array.from(stubBuilder.elements.values())[0];
	assert.equal(createdEntry.schema.title, "Checkbox");

	const createdInput = FormBuilder.prototype.createElement.call(stubBuilder, {
		type: "input",
	});
	assert.ok(createdInput);
	const inputEntry = Array.from(stubBuilder.elements.values())[1];
	assert.equal(inputEntry.schema.title, "Input");
	assert.equal(inputEntry.schema.input, "text");

	// Explicit empty title is respected without re-seeding defaults.
	FormBuilder.prototype.createElement.call(stubBuilder, {
		id: "custom-1",
		type: "input",
		title: "",
	});
	assert.equal(stubBuilder.elements.get("custom-1").schema.title, "");

	// Condition targets reflect the seeded default title instead of blank labels.
	const targets =
		FormBuilder.prototype.getEligibleConditionTargets.call(stubBuilder);
	assert.equal(targets.length, 1);
	assert.equal(targets[0].label, "Checkbox");
	assert.equal(targets[0].details.name, "Checkbox");

	// Checkbox condition selector uses distinct unchecked icon ("unselected").
	const cond = Object.create(ConditionTarget.prototype);
	cond.setting = {};
	cond.options = new Map();
	cond.destroyables = [];
	cond.showProgress = () => {};
	cond.addCheckboxTarget();
	const checkboxSelect = cond.options.get("checkbox");
	const uncheckedOption = Array.from(
		checkboxSelect.querySelectorAll("option"),
	).find((opt) => opt.value === "false");
	assert.equal(JSON.parse(uncheckedOption.dataset.details).icon, "unselected");
	for (const d of cond.destroyables) {
		d.destroy?.();
	}

	// Builder checkbox conditional badge sits inside a vertically centered label.
	const modelEl = ModelElement.checkbox({
		id: "cb-cond",
		type: "checkbox",
		title: "Conditional",
		visibility: [{ id: "other", checked: true }],
	});
	const label = modelEl.querySelector("[data-role='label']");
	assert.ok(label.classList.contains("items-center"));
	assert.ok(label.querySelector("[data-role='conditional-badge']"));
});

test("test_automation_clear_history_modal_matches_delete_layout_and_filterbar_styles_errors", async (t) => {
	createBrowser(t, { html: "<div></div>" });
	const { default: AutomationView } = await import(
		"../../src/script/views/automation.ts"
	);
	const { FilterBar } = await import("../../src/script/widgets/filterBar.ts");

	// Confirm Clear run history modal matches standard delete modal structure.
	const view = Object.create(AutomationView.prototype);
	const modalPromise = view._confirmClearHistory();
	const dialog = document.querySelector(
		"dialog[data-role='confirm-clear-history']",
	);
	assert.ok(dialog);
	assert.ok(dialog.querySelector("h2 span[data-icon='error']"));
	const closeBtn = dialog.querySelector("button[lp-control='close']");
	assert.equal(closeBtn?.textContent, "Cancel");
	assert.ok(dialog.querySelector(".bg-delete-bg.border-delete-light"));
	const confirmBtn = dialog.querySelector(
		"button[data-role='confirm-clear-history-submit']",
	);
	assert.equal(confirmBtn?.dataset.kind, "delete");
	closeBtn.click();
	assert.equal(await modalPromise, false);

	// FilterBar styles error status in red alert text and resets on normal counts.
	const bar = Object.create(FilterBar.prototype);
	bar.matchStatus = document.createElement("span");
	bar.matchStatus.className = "text-xs font-medium text-base-medium";
	bar._setMatchStatus("You are offline", true);
	assert.equal(bar.matchStatus.textContent, "You are offline");
	assert.equal(bar.matchStatus.getAttribute("role"), "alert");
	assert.ok(bar.matchStatus.classList.contains("text-delete-default"));
	assert.ok(!bar.matchStatus.classList.contains("text-base-medium"));

	bar._setMatchStatus("2 matches");
	assert.equal(bar.matchStatus.getAttribute("role"), null);
	assert.ok(!bar.matchStatus.classList.contains("text-delete-default"));
	assert.ok(bar.matchStatus.classList.contains("text-base-medium"));
});

test("test_category_default_form_offline_import_failure_surfaces_inline_error", async (t) => {
	createBrowser(t, {
		html: `
			<div id="view" data-can-edit="true" data-can-view-forms="true">
				<div data-role="default-form" hidden></div>
			</div>
		`,
	});
	const { startCategoryDefaultFormEdit } = await esmock.strict(
		"../../src/script/widgets/categoryHeader.ts",
		{
			"../../src/script/elements/combobox/facets.ts": {
				FacetsBox: class {
					constructor() {
						throw new TypeError("Failed to fetch dynamically imported module");
					}
				},
			},
		},
	);
	const elt = document.getElementById("view");
	startCategoryDefaultFormEdit({
		elt,
		key: "cat-1",
		successfulResponse: () => true,
	});
	await new Promise((resolve) => setTimeout(resolve, 10));
	const errorEl = elt.querySelector("[data-role='default-form-error']");
	assert.ok(errorEl);
	assert.ok(!errorEl.classList.contains("hidden"));
	assert.match(errorEl.textContent, /offline/i);
});

test("test_file_info_detects_processing_option_changes_and_boosts_entity_poll", async (t) => {
	createBrowser(t, {
		html: `<form data-widget="FileInfo" data-options='{"extract":{"enabled":true,"complete":false,"status":"Extracting text..."}}' data-has-text="false"></form>`,
	});
	const { FileInfo } = await import("../../src/script/widgets/fileInfo.ts");

	const boosts = [];
	let reloadNotices = 0;
	const target = document.querySelector("form[data-widget='FileInfo']");
	const info = Object.create(FileInfo.prototype);
	info.target = target;
	info._refreshExtractOnReconcile = false;
	info.options = {
		extract: { enabled: true, complete: false, status: "Extracting text..." },
	};
	info.view = {
		key: "file-123",
		PollingCoordinator: {
			boost(id, opts) {
				boosts.push({ id, opts });
				return true;
			},
		},
		showExtractReloadNotice() {
			reloadNotices += 1;
		},
	};

	info._boostProcessingPoll();
	assert.equal(boosts.length, 1);
	assert.equal(boosts[0].id, "view:entity:file-123");
	assert.equal(boosts[0].opts.pollAfterMs, 3000);

	// Completed remote options are flagged as metadata changes so reconciler applies them.
	const doc = document.implementation.createHTMLDocument("");
	doc.body.innerHTML = `<form data-widget="FileInfo" data-options='{"extract":{"enabled":true,"complete":true,"status":"Text extracted successfully."}}' data-has-text="true"></form>`;
	assert.equal(info.hasRemoteMetadataChange({ html: doc }), true);

	// Identical remote options return false so clean no-op polls stay skipped.
	const sameDoc = document.implementation.createHTMLDocument("");
	sameDoc.body.innerHTML = `<form data-widget="FileInfo" data-options='{"extract":{"enabled":true,"complete":false,"status":"Extracting text..."}}' data-has-text="false"></form>`;
	assert.equal(info.hasRemoteMetadataChange({ html: sameDoc }), false);

	// Reconciler commit mount triggers showExtractReloadNotice when extraction completes without a #text tab.
	const completedTarget = doc.querySelector("form[data-widget='FileInfo']");
	info.onAfterMountCommit({ target: completedTarget });
	assert.equal(reloadNotices, 1);
	assert.equal(boosts.length, 1);

	// Subsequent commits when extraction was already complete do not re-trigger reload notice.
	info.onAfterMountCommit({ target: completedTarget });
	assert.equal(reloadNotices, 1);

	// Extraction completing with empty text (data-has-text="false") does not prompt reload.
	info.options = {
		extract: { enabled: true, complete: false, status: "Extracting text..." },
	};
	const emptyDoc = document.implementation.createHTMLDocument("");
	emptyDoc.body.innerHTML = `<form data-widget="FileInfo" data-options='{"extract":{"enabled":true,"complete":true,"status":"No text found."}}' data-has-text="false"></form>`;
	info.onAfterMountCommit({
		target: emptyDoc.querySelector("form[data-widget='FileInfo']"),
	});
	assert.equal(reloadNotices, 1);
});

test("test_request_returns_friendly_offline_and_transient_network_errors", async (t) => {
	createBrowser(t, { html: `<input id="token" value="tok">` });
	const { request } = await esmock.strict(
		"../../src/script/shared/request.ts",
		{
			"../../src/script/shared/errors.ts": {
				captureNetworkError() {},
			},
		},
	);
	const origFetch = globalThis.fetch;
	const origOnline = Object.getOwnPropertyDescriptor(
		window.navigator,
		"onLine",
	);
	t.after(() => {
		globalThis.fetch = origFetch;
		if (origOnline)
			Object.defineProperty(window.navigator, "onLine", origOnline);
	});
	globalThis.fetch = async () => {
		throw new TypeError("Failed to fetch (lagniappe-experiments.example)");
	};

	Object.defineProperty(window.navigator, "onLine", {
		configurable: true,
		get: () => false,
	});
	const offlineResult = await request.patch("/categories/c1/patch", {
		schema_id: "name",
		value: "New",
	});
	assert.equal(offlineResult.ok, false);
	assert.equal(offlineResult.error, "You are offline");

	Object.defineProperty(window.navigator, "onLine", {
		configurable: true,
		get: () => true,
	});
	const transientResult = await request.patch("/categories/c1/patch", {
		schema_id: "name",
		value: "New",
	});
	assert.equal(transientResult.ok, false);
	assert.match(transientResult.error, /Could not reach the server/i);
});
