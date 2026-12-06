import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";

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

test("test_manual_dropdown_loads_only_in_mobile_mode", async (t) => {
	let mobileMode = false;
	const window = {
		addEventListener() {},
		removeEventListener() {},
	};
	replaceGlobal(t, "window", window);
	class ShellView {
		constructor(element) {
			this.elt = element;
			this.mobile = mobileMode;
			this._destroyed = false;
		}
		async init() {}
		destroy() {
			this._destroyed = true;
		}
	}
	const { default: Manual } = await esmock.strict(
		"../../src/script/views/manual.ts",
		{
			"../../src/script/shared/endpoints.ts": { ENDPOINTS: { manual: {} } },
			"../../src/script/shared/request.ts": { request: {} },
			"../../src/script/shared/transitions.ts": {
				withTransition: (callback) => callback(),
			},
			"../../src/script/views/base/shell.ts": { default: ShellView },
		},
	);
	const createRoot = () => {
		const listeners = new Map();
		return {
			listeners,
			addEventListener(type, listener) {
				listeners.set(type, listener);
			},
			querySelector: () => null,
			removeEventListener(type) {
				listeners.delete(type);
			},
		};
	};
	const desktopRoot = createRoot();
	const desktop = new Manual(desktopRoot);
	let desktopLoads = 0;
	desktop._ensureMobileDropdown = async () => {
		desktopLoads += 1;
	};
	await desktop.init();
	assert.equal(desktopLoads, 0);
	desktop.mobile = true;
	desktopRoot.listeners.get("mobile-resize")();
	assert.equal(desktopLoads, 1);
	desktop.destroy();

	mobileMode = true;
	const mobile = new Manual(createRoot());
	let mobileLoads = 0;
	mobile._ensureMobileDropdown = async () => {
		mobileLoads += 1;
	};
	await mobile.init();
	assert.equal(mobileLoads, 1);
});

test("test_command_copy_falls_back_when_clipboard_is_unavailable", async (t) => {
	let copied = null;
	let textarea = null;
	const document = {
		body: {
			append(node) {
				textarea = node;
			},
		},
		createElement: () => ({
			remove() {
				this.removed = true;
			},
			select() {
				this.selected = true;
			},
			setAttribute() {},
			style: {},
			value: "",
		}),
		execCommand(command) {
			copied = command;
			return true;
		},
	};
	const navigator = {
		clipboard: {
			async writeText() {
				throw new Error("denied");
			},
		},
	};
	replaceGlobal(t, "document", document);
	replaceGlobal(t, "navigator", navigator);
	const { default: ShellView } = await esmock.strict(
		"../../src/script/views/base/shell.ts",
		{
			"../../src/script/shared/connectivity.ts": {
				connectivity: { online: true, hidden: false },
			},
		},
	);
	const shell = {
		querySelector: () => ({ textContent: "gcloud auth login" }),
	};
	const attributes = new Map();
	const button = {
		closest: () => shell,
		focus() {
			this.focused = true;
		},
		isConnected: true,
		setAttribute(name, value) {
			attributes.set(name, value);
		},
		textContent: "Copy",
	};
	const view = Object.create(ShellView.prototype);
	view.copyResetTimers = new Map();
	await view.copyCommand(button);
	assert.equal(copied, "copy");
	assert.equal(textarea?.value, "gcloud auth login");
	assert.equal(textarea.selected, true);
	assert.equal(textarea.removed, true);
	assert.equal(button.focused, true);
	assert.equal(button.textContent, "Copied!");
	assert.equal(attributes.get("aria-label"), "Command copied");
});

test("test_column_visibility_state_applies_before_lazy_panel", async (t) => {
	const storage = new Map([
		["columns-tasks", JSON.stringify(["name", "owner"])],
	]);
	let toggleListener = null;
	const unrelatedStyle = {};
	class CSSStyleSheet {
		replaceSync(css) {
			this.textContent = css;
		}
	}
	const document = { adoptedStyleSheets: [unrelatedStyle] };
	const localStorage = {
		getItem: (key) => storage.get(key) || null,
		setItem: (key, value) => storage.set(key, value),
	};
	for (const [name, value] of Object.entries({
		CSSStyleSheet,
		document,
		localStorage,
	}))
		replaceGlobal(t, name, value);
	const { TableVisibilityState } = await import(
		"../../src/script/widgets/tables/visibilityState.ts"
	);
	const headers = ["name", "status", "owner", "form-extra"].map((column) => ({
		dataset: { column },
	}));
	const component = {
		elt: { id: "table", querySelectorAll: () => headers },
		widgets: {},
	};
	const view = {
		hash: "tasks",
		elt: {
			addEventListener(_type, listener) {
				toggleListener = listener;
			},
			removeEventListener() {
				toggleListener = null;
			},
		},
	};
	const state = new TableVisibilityState({
		component,
		view,
		selected: [],
		columns: [
			{ field: "name", selected: true },
			{ field: "status", selected: true },
			{ field: "owner", selected: true },
			{ field: "form-extra", selected: false },
		],
	}).init();
	const stylesheet = document.adoptedStyleSheets[1];
	assert.equal(stylesheet.textContent.includes("nth-child(2)"), true);
	assert.equal(stylesheet.textContent.includes("nth-child(4)"), true);
	assert.deepEqual(state.visibleColumns, ["name", "owner"]);
	toggleListener({ detail: { active: true, column: "status" } });
	assert.equal(stylesheet.textContent.includes("nth-child(2)"), false);
	assert.equal(stylesheet.textContent.includes("nth-child(4)"), true);
	assert.equal(
		storage.get("columns-tasks"),
		JSON.stringify(["name", "status", "owner"]),
	);
	state.destroy();
	assert.deepEqual(document.adoptedStyleSheets, [unrelatedStyle]);
	assert.equal(toggleListener, null);

	storage.set("columns-legacy", JSON.stringify([1, 3]));
	const legacyView = { ...view, hash: "legacy" };
	const legacyState = new TableVisibilityState({
		component,
		view: legacyView,
		selected: ["name"],
		columns: [
			{ field: "name", selected: true },
			{ field: "status", selected: false },
			{ field: "owner", selected: false },
			{ field: "form-extra", selected: false },
		],
	}).init();
	assert.deepEqual(legacyState.visibleColumns, ["name"]);
	assert.equal(storage.get("columns-legacy"), JSON.stringify(["name"]));
	legacyState.destroy();

	storage.set(
		"columns-filtered",
		JSON.stringify(["name", "default-note", "contractor-phone"]),
	);
	const filteredHeaders = [
		"name",
		"default-note",
		"contractor-phone",
		"model-score",
	].map((column) => ({ dataset: { column } }));
	const filteredComponent = {
		elt: {
			id: "table",
			querySelectorAll: (selector) =>
				selector === "th[data-column]" ? filteredHeaders : [],
		},
		widgets: {},
	};
	const filteredView = { ...view, hash: "filtered" };
	const filteredState = new TableVisibilityState({
		component: filteredComponent,
		view: filteredView,
		selected: ["name"],
		columns: [
			{ field: "name", selected: true },
			{
				field: "default-note",
				selected: false,
				form_hash: "form-default",
				form_name: "Default Form",
				default_form: true,
			},
			{
				field: "contractor-phone",
				selected: false,
				form_hash: "form-contractor",
				form_name: "Contractor",
				default_form: false,
			},
			{
				field: "model-score",
				selected: false,
				form_hash: "form-inspection",
				form_name: "Inspection",
				default_form: false,
				model_hashes: ["model-inspect"],
			},
		],
	}).init();
	assert.deepEqual(
		filteredState.availableColumns.map((c) => c.field),
		["name", "default-note"],
	);
	assert.deepEqual(filteredState.visibleColumns, ["name", "default-note"]);
	const filteredSheet = document.adoptedStyleSheets[1];
	assert.equal(filteredSheet.textContent.includes("nth-child(3)"), true);
	filteredState.setActiveFilterRefs(["form-contractor"]);
	assert.deepEqual(
		filteredState.availableColumns.map((c) => c.field),
		["name", "default-note", "contractor-phone"],
	);
	assert.deepEqual(filteredState.visibleColumns, [
		"name",
		"default-note",
		"contractor-phone",
	]);
	assert.equal(filteredSheet.textContent.includes("nth-child(3)"), false);
	filteredState.setActiveFilterRefs(["model-inspect"]);
	assert.deepEqual(
		filteredState.availableColumns.map((c) => c.field),
		["name", "default-note", "model-score"],
	);
	assert.equal(filteredSheet.textContent.includes("nth-child(3)"), true);
	filteredState.setActiveSortRefs(["form-contractor"]);
	assert.deepEqual(
		filteredState.availableColumns.map((c) => c.field),
		["name", "default-note", "contractor-phone", "model-score"],
	);
	assert.equal(filteredSheet.textContent.includes("nth-child(3)"), false);
	filteredState.setActiveFilterRefs([]);
	assert.deepEqual(
		filteredState.availableColumns.map((c) => c.field),
		["name", "default-note", "contractor-phone"],
	);
	filteredState.setActiveSortRefs([]);
	assert.deepEqual(
		filteredState.availableColumns.map((c) => c.field),
		["name", "default-note"],
	);
	filteredState.destroy();

	// Legacy empty array ("0 hidden columns" in old format) must fall back to defaults, never an empty table.
	storage.set("columns-forms", JSON.stringify([]));
	const formsState = new TableVisibilityState({
		component,
		view: { ...view, hash: "forms" },
		selected: ["name", "status"],
		columns: [
			{ field: "name", selected: true },
			{ field: "status", selected: true },
			{ field: "owner", selected: false },
			{ field: "form-extra", selected: false },
		],
	}).init();
	assert.deepEqual(formsState.visibleColumns, ["name", "status"]);
	assert.equal(
		storage.get("columns-forms"),
		JSON.stringify(["name", "status"]),
	);
	formsState.destroy();

	// Saved columns that are all currently unavailable fall back to defaults instead of hiding every column.
	storage.set("columns-unavailable", JSON.stringify(["contractor-phone"]));
	const unavailableState = new TableVisibilityState({
		component: filteredComponent,
		view: { ...view, hash: "unavailable" },
		selected: ["name"],
		columns: [
			{ field: "name", selected: true },
			{
				field: "contractor-phone",
				selected: false,
				form_hash: "form-contractor",
				default_form: false,
			},
		],
	}).init();
	assert.deepEqual(unavailableState.visibleColumns, ["name"]);
	unavailableState.destroy();

	// Tables with no selected defaults still show at least Name.
	const unselectedState = new TableVisibilityState({
		component,
		view: { ...view, hash: "unselected" },
		selected: [],
		columns: [
			{ field: "name", selected: false },
			{ field: "status", selected: false },
		],
	}).init();
	assert.deepEqual(unselectedState.visibleColumns, ["name"]);
	unselectedState.destroy();
});

test("test_page_photo_initializes_only_when_selected_or_visible", async (t) => {
	const storage = new Map();
	const localStorage = {
		getItem: (key) => storage.get(key) || null,
		setItem: (key, value) => storage.set(key, value),
	};
	const idleCallbacks = [];
	const window = {
		location: { pathname: "/pages/page-1", search: "" },
		requestIdleCallback(callback) {
			idleCallbacks.push(callback);
			return idleCallbacks.length;
		},
		cancelIdleCallback() {},
	};
	replaceGlobal(t, "localStorage", localStorage);
	replaceGlobal(t, "window", window);
	class Entity {
		constructor(element) {
			this.elt = element;
			this.hash = "page";
			this.key = "page-1";
		}
		async init() {}
		getComponent() {
			return this.component;
		}
		isSecondaryCardVisible() {
			return this.photoVisible;
		}
	}
	const { default: Page } = await esmock.strict(
		"../../src/script/views/page.ts",
		{
			"../../src/script/shared/icons.ts": { setIcon() {} },
			"../../src/script/shared/transitions.ts": {
				withTransition: (callback) => callback(),
			},
			"../../src/script/views/base/entity.ts": { default: Entity },
		},
	);
	const photo = { dataset: {}, isConnected: true };
	const createPage = ({ active = null, visible = false } = {}) => {
		const page = new Page({
			dataset: {},
			addEventListener() {},
			querySelector: (selector) => (selector === "#photo" ? photo : null),
		});
		let activations = 0;
		page.component = {
			active,
			async activate(name) {
				assert.equal(name, "PagePhoto");
				activations += 1;
			},
		};
		page.photoVisible = visible;
		return { page, activations: () => activations };
	};
	const hidden = createPage();
	await hidden.page.init();
	assert.equal(hidden.activations(), 0);
	assert.equal(idleCallbacks.length, 0);
	const visible = createPage({ visible: true });
	await visible.page.init();
	// Visible secondary #photo defers PagePhoto activation out of blocking Page.init().
	assert.equal(visible.activations(), 0);
	assert.equal(idleCallbacks.length, 1);
	idleCallbacks.shift()();
	assert.equal(visible.activations(), 1);
	const selected = createPage({ active: { name: "PagePhoto" } });
	await selected.page.init();
	assert.equal(selected.activations(), 0);
	assert.equal(idleCallbacks.length, 0);
});

test("test_report_loads_base_form_only_for_present_forms_and_in_parallel", async (t) => {
	const events = [];
	const pending = new Map();
	class FakeBaseForm {
		constructor({ target }) {
			this.target = target;
		}
		init() {
			events.push(`start:${this.target.dataset.role}`);
			return new Promise((resolve) =>
				pending.set(this.target.dataset.role, resolve),
			);
		}
	}
	class Entity {
		constructor(element) {
			this.elt = element;
		}
		async init() {}
	}
	const window = { addEventListener() {} };
	replaceGlobal(t, "window", window);
	const { default: Report } = await esmock.strict.p(
		"../../src/script/views/report.ts",
		{
			"../../src/script/generated/styles.mjs": {
				STYLES: { card: { primary: "card-primary" } },
			},
			"../../src/script/shared/icons.ts": {
				createIcon() {},
				setIcon() {},
			},
			"../../src/script/shared/request.ts": { request: {} },
			"../../src/script/shared/transitions.ts": {
				withTransition: (callback) => callback(),
			},
			"../../src/script/views/base/entity.ts": { default: Entity },
			"../../src/script/forms/controller.ts": {
				FormController: FakeBaseForm,
			},
		},
	);
	const createTarget = (role) => ({
		dataset: { role },
		addEventListener() {},
	});
	const targets = {
		run: createTarget("run-report-form"),
		revise: createTarget("revise-report-form"),
	};
	const formsRoot = {
		addEventListener() {},
		querySelector(selector) {
			if (selector.includes(",")) return targets.run;
			if (selector.includes("run-report-form")) return targets.run;
			if (selector.includes("revise-report-form")) return targets.revise;
			return null;
		},
		removeEventListener() {},
	};
	const empty = new Report({
		addEventListener() {},
		querySelector: () => null,
		removeEventListener() {},
	});
	await empty.init();
	assert.equal(events.length, 0);
	const report = new Report(formsRoot);
	const initializing = report.init();
	for (let index = 0; index < 4; index += 1) await Promise.resolve();
	await new Promise((resolve) => setImmediate(resolve));
	assert.equal(events.length, 2);
	assert.deepEqual(
		new Set(events),
		new Set(["start:run-report-form", "start:revise-report-form"]),
	);
	for (const resolve of pending.values()) resolve();
	await initializing;
});

test("test_page_document_tab_warms_editor_chunk_on_hover_or_focus_and_cleans_up", async (t) => {
	replaceGlobal(t, "localStorage", {
		getItem: () => null,
		setItem() {},
	});
	replaceGlobal(t, "window", {
		location: { pathname: "/pages/page-1", search: "" },
	});
	class Entity {
		constructor(elt) {
			this.elt = elt;
			this.hash = "page-hash";
			this.components = {};
		}
		async init() {}
		getComponent() {
			return null;
		}
		isSecondaryCardVisible() {
			return false;
		}
		destroy() {
			this._destroyed = true;
		}
	}
	const { default: Page } = await esmock.strict(
		"../../src/script/views/page.ts",
		{
			"../../src/script/shared/icons.ts": { setIcon() {} },
			"../../src/script/shared/transitions.ts": {
				withTransition: (callback) => callback(),
			},
			"../../src/script/views/base/entity.ts": { default: Entity },
		},
	);
	const makeButton = () => {
		const listeners = new Map();
		return {
			listeners,
			addEventListener(type, fn) {
				listeners.set(type, fn);
			},
			removeEventListener(type, fn) {
				if (listeners.get(type) === fn) listeners.delete(type);
			},
		};
	};
	const desktopBtn = makeButton();
	const mobileBtn = makeButton();
	const page = new Page({
		dataset: {},
		addEventListener() {},
		querySelector: () => null,
		querySelectorAll: (selector) =>
			selector === "button[lp-show='document:active']"
				? [desktopBtn, mobileBtn]
				: [],
	});
	let loadCalls = 0;
	page._loadDocumentChunk = () => {
		loadCalls += 1;
		return Promise.resolve(null);
	};
	await page.init();
	assert.equal(desktopBtn.listeners.has("pointerenter"), true);
	assert.equal(desktopBtn.listeners.has("focusin"), true);
	assert.equal(mobileBtn.listeners.has("pointerenter"), true);

	desktopBtn.listeners.get("pointerenter")();
	assert.equal(loadCalls, 1);
	assert.equal(desktopBtn.listeners.size, 0);
	assert.equal(mobileBtn.listeners.size, 0);

	const destroyedBtn = makeButton();
	const second = new Page({
		dataset: {},
		addEventListener() {},
		querySelector: () => null,
		querySelectorAll: () => [destroyedBtn],
	});
	second._loadDocumentChunk = () => {
		loadCalls += 1;
		return Promise.resolve(null);
	};
	await second.init();
	assert.equal(destroyedBtn.listeners.size, 2);
	second.destroy();
	assert.equal(destroyedBtn.listeners.size, 0);
	assert.equal(loadCalls, 1);
});
