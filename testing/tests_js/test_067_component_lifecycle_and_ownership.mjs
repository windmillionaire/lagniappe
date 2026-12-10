import assert from "node:assert/strict";
import test from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

test("test_disposables_handles_listeners_abort_controllers_clear_and_idempotency", async (t) => {
	createBrowser(t);
	const { Disposables } = await import(
		"../../src/script/shared/disposables.ts"
	);

	const log = [];
	const bag = new Disposables();
	const target = document.createElement("button");
	let clicks = 0;

	bag.add(() => log.push("first"));
	const removeClick = bag.listen(target, "click", () => {
		clicks += 1;
	});
	const controller = bag.add(new AbortController());
	controller.signal.addEventListener("abort", () => log.push("aborted"));
	bag.add({ destroy: () => log.push("destroyed") });
	bag.add({ dispose: () => log.push("disposed") });

	target.dispatchEvent(new window.MouseEvent("click"));
	assert.equal(clicks, 1);

	bag.clear();
	assert.deepEqual(log, ["disposed", "destroyed", "aborted", "first"]);
	assert.equal(bag.disposed, false);
	assert.equal(bag.size, 0);

	target.dispatchEvent(new window.MouseEvent("click"));
	assert.equal(clicks, 1);
	removeClick(); // idempotent

	// Reusable after clear(), then permanently closed after dispose().
	bag.add(() => log.push("after-clear"));
	bag.dispose();
	bag.dispose(); // idempotent
	assert.equal(bag.disposed, true);
	assert.deepEqual(log.slice(-1), ["after-clear"]);

	// Late registration after dispose runs immediately.
	let lateRan = 0;
	bag.add(() => {
		lateRan += 1;
	});
	assert.equal(lateRan, 1);
});

test("test_widget_base_class_rebinds_target_derives_readonly_and_clears_expando", async (t) => {
	createBrowser(t);
	const { Widget } = await import("../../src/script/widgets/base/widget.ts");

	const target1 = document.createElement("div");
	const target2 = document.createElement("div");
	const component = { readonly: false, active: null, visible: true };

	const widget = new Widget({
		name: "SampleWidget",
		target: target1,
		component,
		visible: false,
	});
	target1._lp_widget = widget;

	assert.equal(widget.readonly, false);
	component.readonly = true;
	assert.equal(widget.readonly, true);
	widget.readonly = false;
	assert.equal(widget.readonly, false);
	widget.readonly = undefined;
	assert.equal(widget.readonly, true);

	let reconciled = 0;
	widget.postreconcile = () => {
		reconciled += 1;
	};
	widget.enable();
	assert.equal(widget.visible, true);
	assert.equal(widget.modified, true);
	widget.reconcile();
	assert.equal(target1.dataset.visible, "true");
	assert.equal(reconciled, 1);

	widget.rebindTarget(target2);
	assert.equal(target1._lp_widget, undefined);
	assert.equal(target2._lp_widget, widget);
	assert.equal(widget.target, target2);

	let cleaned = 0;
	widget.disposables.add(() => {
		cleaned += 1;
	});
	widget.destroyables.push({
		destroy() {
			cleaned += 10;
		},
	});
	widget.destroy();
	widget.destroy(); // idempotent
	assert.equal(widget._destroyed, true);
	assert.equal(cleaned, 11);
	assert.equal(target2._lp_widget, undefined);
});

test("test_view_component_destroy_recursively_clears_descendants_and_guards_inflight_load", async (t) => {
	createBrowser(t, {
		html: `
			<main lp-view>
				<section id="parent" lp-component data-visible="true">
					<header lp-nav data-nav="parent">
						<nav data-nav="parent"><button class="loader" lp-show="parent:Child"></button></nav>
					</header>
					<div data-widget="ParentWidget" data-route="/parent"></div>
					<article id="nested" lp-component data-key="nested-key" data-visible="true">
						<div data-widget="NestedWidget"></div>
					</article>
				</section>
			</main>
		`,
	});
	window.matchMedia = () => ({
		matches: false,
		addEventListener() {},
		removeEventListener() {},
	});
	const { default: Core } = await import("../../src/script/views/base/core.ts");
	const { Widget } = await import("../../src/script/widgets/base/widget.ts");

	const root = document.querySelector("[lp-view]");
	const view = new Core(root);
	const parentElt = document.querySelector("#parent");
	const nestedElt = document.querySelector("#nested");
	const parentTarget = parentElt.querySelector("[data-widget='ParentWidget']");
	const nestedTarget = nestedElt.querySelector("[data-widget='NestedWidget']");

	const parent = view.getComponent(parentElt);
	const nested = view.getComponent(nestedElt);

	const destroyed = [];
	const parentWidget = new Widget({
		name: "ParentWidget",
		component: parent,
		view,
		target: parentTarget,
		route: "/parent",
	});
	parentWidget.disposables.add(() => destroyed.push("parentWidget"));
	parentTarget._lp_widget = parentWidget;
	parent.widgets.ParentWidget = parentWidget;

	const nestedWidget = new Widget({
		name: "NestedWidget",
		component: nested,
		view,
		target: nestedTarget,
	});
	nestedWidget.disposables.add(() => destroyed.push("nestedWidget"));
	nestedTarget._lp_widget = nestedWidget;
	nested.widgets.NestedWidget = nestedWidget;

	// Access parent.nav so it attaches a click listener owned by parent.
	const parentNav = parent.nav;
	assert.ok(parentNav);

	// Start an in-flight load, then destroy parent before load resolves.
	let resolveLoad;
	view.load = () =>
		new Promise((resolve) => {
			resolveLoad = resolve;
		});
	let updatedCalled = false;
	parentWidget.updated = () => {
		updatedCalled = true;
	};
	const pendingLoad = parent.load(parentWidget, "/parent");

	parent.destroy();
	resolveLoad({ ok: true, html: document.implementation.createHTMLDocument() });
	await pendingLoad;

	assert.equal(updatedCalled, false, "Destroyed load must not invoke updated");
	assert.equal(parent._destroyed, true);
	assert.equal(nested._destroyed, true);
	assert.deepEqual(destroyed, ["nestedWidget", "parentWidget"]);
	assert.equal(parentElt._lp_component, undefined);
	assert.equal(nestedElt._lp_component, undefined);
	assert.equal(parentTarget._lp_widget, undefined);
	assert.equal(nestedTarget._lp_widget, undefined);
	assert.equal(view.components.parent, undefined);
	assert.equal(view.components.nested, undefined);
	assert.equal(parentNav._disposables.disposed, true);
	view.destroy();
});

test("test_detached_component_staging_isolates_live_registry_until_commit", async (t) => {
	createBrowser(t, {
		html: `
			<main lp-view>
				<ul>
					<li id="task-1" lp-component data-kind="task" data-key="task-1" data-visible="true"></li>
				</ul>
			</main>
		`,
	});
	window.matchMedia = () => ({
		matches: false,
		addEventListener() {},
		removeEventListener() {},
	});
	const { default: Core } = await import("../../src/script/views/base/core.ts");

	const root = document.querySelector("[lp-view]");
	const view = new Core(root);
	view.TableVisibilityState = {
		availableColumns: [{ field: "name", title: "Name" }],
		visibleColumns: ["name"],
		init() {},
		toggle() {},
		setTemporaryVisible() {},
		destroy() {},
	};
	try {
		const liveElt = document.querySelector("#task-1");
		const live = view.getComponent(liveElt);
		assert.equal(view.components["task-1"], live);

		// Stage a detached replacement with the same ID/key.
		const replacementElt = document.createElement("li");
		replacementElt.id = "task-1";
		replacementElt.setAttribute("lp-component", "");
		replacementElt.dataset.kind = "task";
		replacementElt.dataset.key = "task-1";

		const staged = view.createDetachedComponent(replacementElt);
		assert.ok(staged);
		assert.notEqual(staged, live);
		assert.equal(
			view.components["task-1"],
			live,
			"createDetachedComponent must not overwrite the live registry entry",
		);
		assert.equal(replacementElt._lp_component, staged);

		// Discarding a detached component must not evict the live component.
		staged.destroy();
		assert.equal(view.components["task-1"], live);
		assert.equal(replacementElt._lp_component, undefined);

		// Staging again and attaching atomically swaps the live registry entry.
		const replacement2 = view.createDetachedComponent(replacementElt);
		assert.equal(view.components["task-1"], live);
		liveElt.replaceWith(replacementElt);
		live.destroy();
		view.attachComponent(replacement2);
		assert.equal(view.components["task-1"], replacement2);
	} finally {
		view.destroy();
	}
});

test("test_table_editor_mode_coexists_with_table_visibility_overlay", async (t) => {
	createBrowser(t, {
		html: `
			<main lp-view data-kind="page">
				<nav data-nav="view"><div data-role="actions">
					<button type="button" lp-show="table:TableEditor" data-toggle="true">Edit</button>
					<button type="button" lp-show="table:TableVisibility" data-toggle="true" aria-expanded="false">Columns</button>
				</div></nav>
				<table id="table" lp-component data-kind="page" data-visible="true" data-persistent="true" data-preload='{"columns":[{"field":"name","title":"Name"}],"selected":["name"]}'>
					<thead>
						<tr><th data-column="name">Name</th></tr>
						<tr data-widget="TableVisibility" data-visible="false"></tr>
					</thead>
					<tbody data-widget="IndexTable" data-editing="false" loaded="">
						<tr lp-entity data-key="p1"><td data-column="name">Alpha</td></tr>
					</tbody>
				</table>
			</main>
		`,
	});
	window.matchMedia = () => ({
		matches: false,
		addEventListener() {},
		removeEventListener() {},
	});

	const { default: Core } = await import("../../src/script/views/base/core.ts");
	const { IndexTable } = await import(
		"../../src/script/widgets/tables/indexTable.ts"
	);
	const { TableEditor } = await import(
		"../../src/script/widgets/tables/editor.ts"
	);
	const { TableVisibility } = await esmock.strict(
		"../../src/script/widgets/tables/visibility.ts",
		{
			"../../src/script/widgets/tables/columnPopover.ts": {
				attachPopoverPositioning: () => () => {},
			},
		},
	);

	const root = document.querySelector("[lp-view]");
	const tableElt = document.querySelector("#table");
	const tbody = tableElt.querySelector("tbody");
	const visRow = tableElt.querySelector("[data-widget='TableVisibility']");
	const editBtn = root.querySelector("button[lp-show='table:TableEditor']");
	const colsBtn = root.querySelector("button[lp-show='table:TableVisibility']");

	const view = new Core(root);
	view.TableVisibilityState = {
		availableColumns: [{ field: "name", title: "Name" }],
		visibleColumns: ["name"],
		init() {},
		toggle() {},
		setTemporaryVisible() {},
		destroy() {},
	};
	try {
		const table = view.getComponent(tableElt);
		const indexTable = new IndexTable({
			name: "IndexTable",
			component: table,
			view,
			target: tbody,
			visible: true,
		});
		indexTable.init();
		table.widgets.IndexTable = indexTable;

		const editor = new TableEditor({
			name: "TableEditor",
			component: table,
			view,
			visible: false,
		});
		await editor.init();
		table.widgets.TableEditor = editor;

		const visibility = new TableVisibility({
			name: "TableVisibility",
			component: table,
			view,
			target: visRow,
			visible: false,
		});
		visibility.init();
		table.widgets.TableVisibility = visibility;

		// 1. Open Quick Edit (mode layer).
		await view.renderComponent(editBtn);
		assert.equal(editor.visible, true);
		assert.equal(tbody.dataset.editing, "true");
		assert.equal(table.modes.has(editor), true);

		// 2. Open Columns popover (overlay layer) — Quick Edit must stay open!
		await view.renderComponent(colsBtn);
		assert.equal(visibility.visible, true);
		assert.equal(visRow.dataset.visible, "true");
		assert.equal(table.overlays.has(visibility), true);
		assert.equal(editor.visible, true);
		assert.equal(tbody.dataset.editing, "true");

		// 3. Dismiss Columns popover via Escape — Quick Edit must stay open!
		document.dispatchEvent(
			new window.KeyboardEvent("keydown", {
				key: "Escape",
				bubbles: true,
				cancelable: true,
			}),
		);
		await new Promise((resolve) => setTimeout(resolve, 0));
		assert.equal(visibility.visible, false);
		assert.equal(visRow.dataset.visible, "false");
		assert.equal(table.overlays.has(visibility), false);
		assert.equal(editor.visible, true);
		assert.equal(tbody.dataset.editing, "true");
		assert.equal(tableElt.dataset.open, "TableEditor");

		// 4. Re-open Columns popover and toggle it off via Columns button — Quick Edit stays open.
		await view.renderComponent(colsBtn);
		assert.equal(visibility.visible, true);
		await view.renderComponent(colsBtn);
		assert.equal(visibility.visible, false);
		assert.equal(editor.visible, true);
		assert.equal(tbody.dataset.editing, "true");

		// 5. Toggle Quick Edit off via Edit button — exits cleanly.
		await view.renderComponent(editBtn);
		assert.equal(editor.visible, false);
		assert.equal(tbody.dataset.editing, "false");
		assert.equal(table.modes.has(editor), false);
		assert.equal(tableElt.dataset.open, "false");
	} finally {
		view.destroy();
	}
});

test("test_row_lifecycle_subscriptions_notify_and_unsubscribe_on_destroy", async (t) => {
	createBrowser(t, {
		html: `
			<main lp-view>
				<table id="table" lp-component data-kind="page" data-preload="{}">
					<thead><tr><th data-column="name">Name</th></tr></thead>
					<tbody data-widget="IndexTable" loaded="">
						<tr lp-entity data-key="a"><td data-column="name">Alpha</td></tr>
					</tbody>
				</table>
			</main>
		`,
	});
	window.matchMedia = () => ({
		matches: false,
		addEventListener() {},
		removeEventListener() {},
	});
	const { default: Core } = await import("../../src/script/views/base/core.ts");
	const { IndexTable } = await import(
		"../../src/script/widgets/tables/indexTable.ts"
	);

	const root = document.querySelector("[lp-view]");
	const view = new Core(root);
	view.TableVisibilityState = {
		availableColumns: [{ field: "name", title: "Name" }],
		visibleColumns: ["name"],
		init() {},
		toggle() {},
		setTemporaryVisible() {},
		destroy() {},
	};
	try {
		const table = view.getComponent(document.querySelector("#table"));
		const indexTable = new IndexTable({
			name: "IndexTable",
			component: table,
			view,
			target: document.querySelector("tbody"),
			visible: true,
		});
		table.widgets.IndexTable = indexTable;

		const detachedKeys = [];
		const commits = [];
		const unsubDetach = table.onBeforeRowsDetach((rows) => {
			detachedKeys.push(...rows.map((r) => r.dataset.key));
		});
		const unsubCommit = table.onRowsCommitted((detail) => {
			commits.push(detail);
		});

		indexTable.refreshDelta({
			upsert: [
				{
					key: "a",
					html: '<tr lp-entity data-key="a"><td data-column="name">Updated</td></tr>',
				},
			],
			order: ["a"],
		});
		assert.deepEqual(detachedKeys, ["a"]);
		assert.equal(commits.length, 1);

		unsubDetach();
		unsubCommit();

		indexTable.refreshDelta({ remove: ["a"], order: [] });
		assert.deepEqual(detachedKeys, ["a"]);
		assert.equal(commits.length, 1);
	} finally {
		view.destroy();
	}
});

test("test_entity_destroy_cancels_debounced_resize_and_removes_listeners", async (t) => {
	createBrowser(t, {
		html: `
			<main lp-view data-hash="entity-destroy">
				<div id="layout">
					<section id="tabs" lp-component>
						<nav lp-nav data-nav="mobile"></nav>
						<div id="info" lp-component data-tab="true" data-visible="true"></div>
					</section>
				</div>
			</main>
		`,
	});
	window.matchMedia = () => ({
		matches: false,
		addEventListener() {},
		removeEventListener() {},
	});
	const { default: Entity } = await import(
		"../../src/script/views/base/entity.ts"
	);

	const root = document.querySelector("[lp-view]");
	const view = new Entity(root);
	let renderCalls = 0;
	view.updateLayout = async () => {
		renderCalls += 1;
		return { activeTabId: "info", layoutChanged: false, result: null };
	};
	await view.init();
	assert.equal(renderCalls, 1);

	// Trigger debounced resize, then destroy before 100ms elapses.
	root.dispatchEvent(new window.Event("mobile-resize"));
	view.destroy();
	await new Promise((resolve) => setTimeout(resolve, 140));
	assert.equal(
		renderCalls,
		1,
		"Pending debounced mobile-resize must be cancelled on Entity.destroy()",
	);

	// Subsequent set-subcomponent events must not write to localStorage.
	localStorage.removeItem("entity-destroy-active");
	root.dispatchEvent(
		new window.CustomEvent("set-subcomponent", {
			detail: {
				subcomponent: { elt: { dataset: { tab: "true" } }, name: "tasks" },
			},
		}),
	);
	assert.equal(localStorage.getItem("entity-destroy-active"), null);
});

test("test_all_registered_widgets_extend_widget_base_class", async (t) => {
	createBrowser(t);
	const { WIDGETS } = await import("../../src/script/widgets/loader.ts");
	const { Widget } = await import("../../src/script/widgets/base/widget.ts");

	const entries = Object.entries(WIDGETS);
	assert.ok(entries.length >= 60, "expected full widget registry");

	const nonWidgets = [];
	for (const [name, load] of entries) {
		const mod = await load();
		const WidgetClass = mod[name];
		if (
			typeof WidgetClass !== "function" ||
			!(WidgetClass.prototype instanceof Widget)
		) {
			nonWidgets.push(name);
		}
	}
	assert.deepEqual(
		nonWidgets,
		[],
		`every registered widget must extend Widget; found: ${nonWidgets.join(", ")}`,
	);
});

test("test_load_widget_rejects_non_widget_classes", async (t) => {
	createBrowser(t, {
		html: `<section id="settings"><div data-widget="__NonWidgetTest"></div></section>`,
	});
	const { WIDGETS, loadWidget } = await import(
		"../../src/script/widgets/loader.ts"
	);
	WIDGETS.__NonWidgetTest = async () => ({
		__NonWidgetTest: class PlainClass {},
	});
	try {
		const component = {
			elt: document.getElementById("settings"),
			view: {},
			readonly: false,
		};
		await assert.rejects(() => loadWidget(component, "__NonWidgetTest"), {
			name: "TypeError",
			message: /Widget "__NonWidgetTest" must extend Widget/,
		});
	} finally {
		delete WIDGETS.__NonWidgetTest;
	}
});

test("test_migrated_widgets_reconcile_and_dispose_listeners_via_widget_base", async (t) => {
	createBrowser(t, {
		html: `
			<section id="auto">
				<form data-widget="CreateAutomation" data-visible="false">
					<input type="radio" name="trigger" data-role="automation-field-trigger" value="manual" checked>
					<input type="radio" name="trigger" data-role="automation-field-trigger" value="weekly">
					<div data-role="automation-field-schedule-fields"></div>
					<div data-role="automation-field-weekly-fields"></div>
					<div data-role="automation-field-monthly-fields"></div>
					<div data-role="automation-field-monthly-day-wrap"></div>
					<div data-role="automation-field-input-fields"></div>
					<div data-role="automation-field-location-note"></div>
					<div data-role="automation-field-placeholder"></div>
					<button type="button" data-role="automation-draft-submit"></button>
					<textarea data-role="automation-description"></textarea>
					<p data-role="automation-draft-error" hidden></p>
				</form>
			</section>
			<section id="filters">
				<form data-widget="Filters" data-key="page-1" data-kind="page">
					<div data-role="conditions"></div>
					<div data-role="form-conditions"></div>
					<div data-role="options"></div>
					<div data-role="filters"></div>
					<div data-role="feedback"></div>
					<div data-role="error"></div>
					<div data-role="buttons">
						<button type="button" data-role="run">Run</button>
					</div>
				</form>
			</section>
		`,
	});

	const { Widget } = await import("../../src/script/widgets/base/widget.ts");
	const { CreateAutomation } = await import(
		"../../src/script/widgets/automations.ts"
	);
	const { Filters } = await import("../../src/script/widgets/filters.ts");
	const { loadHeadlessWidget } = await import(
		"../../src/script/elements/editor/headless.ts"
	);

	// 1. CreateAutomation syncs dynamic fields on postreconcile() and disposes listeners on destroy().
	const autoForm = document.querySelector("[data-widget='CreateAutomation']");
	const createAuto = new CreateAutomation({
		target: autoForm,
		component: { elt: document.getElementById("auto"), name: "auto" },
		view: {},
		name: "CreateAutomation",
		visible: false,
		modified: false,
	});
	assert.ok(createAuto instanceof Widget);
	await createAuto.init();
	createAuto.enable();
	createAuto.reconcile();
	assert.equal(createAuto.active, true);
	assert.equal(
		autoForm.querySelector("[data-role='automation-field-schedule-fields']")
			.hidden,
		true,
	);
	createAuto.destroy();
	const draftError = autoForm.querySelector(
		"[data-role='automation-draft-error']",
	);
	autoForm
		.querySelector("[data-role='automation-draft-submit']")
		.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
	assert.equal(
		draftError.hidden,
		true,
		"destroyed CreateAutomation must not handle draft button clicks",
	);

	// 2. Filters extends Widget, disposes listeners, and destroys _entitySelect on destroy().
	const filtersForm = document.querySelector("[data-widget='Filters']");
	const filters = new Filters({
		target: filtersForm,
		component: { elt: document.getElementById("filters"), widgets: {} },
		view: { successfulResponse: () => true, components: {} },
		key: "page-1",
		kind: "page",
		conditions: [],
		endpoints: {
			options: "/options",
			condition: "/condition",
			save: "/save",
			test: "/test",
		},
	});
	assert.ok(filters instanceof Widget);
	await filters.init();
	assert.ok(filters._entitySelect);
	filters.destroy();
	assert.equal(filters._entitySelect, null);
	filtersForm
		.querySelector("button[data-role='run']")
		.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
	assert.equal(
		filtersForm.querySelector("[data-role='error']").dataset.visible,
		"false",
		"destroyed Filters must not handle run button clicks",
	);

	// 3. CollaborativeDocument headless replay preserves readonly: true via Widget setter.
	const headlessDoc = await loadHeadlessWidget({
		sync_id: "page-1:document",
		remote: { key: "page-1", fingerprint: "fp-1" },
	});
	assert.ok(headlessDoc instanceof Widget);
	assert.equal(headlessDoc.readonly, true);
	headlessDoc.destroy();
});
