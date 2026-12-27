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

const emptyButtons = { active: () => null };
const emptyRequest = {};
class EmptySiteSetting {}
class EmptySelectBox {}

test("test_site_deployment_summarizes_class_and_instance_counts", async () => {
	const { SiteDeployment } = await esmock.strict(
		"../../src/script/widgets/siteSettings/deployment.ts",
		{
			"../../src/script/elements/buttons.ts": { buttons: emptyButtons },
			"../../src/script/elements/combobox/index.ts": {
				SelectBox: EmptySelectBox,
			},
			"../../src/script/shared/index.ts": { request: emptyRequest },
			"../../src/script/widgets/siteSettings/base.ts": {
				SiteSetting: EmptySiteSetting,
			},
		},
	);
	const deployment = Object.create(SiteDeployment.prototype);
	let summary;
	deployment.updateSummary = (text) => {
		summary = text;
	};
	deployment._updateDeploymentSummary(deployment._normalizeDeployment({}));
	assert.equal(summary, "Automatic · F2 · 0 min · 1 max instance");
	deployment._updateDeploymentSummary(
		deployment._normalizeDeployment({
			DEPLOY_SCALING_TYPE: "basic",
			DEPLOY_INSTANCE_CLASS: "B2",
			DEPLOY_MIN_INSTANCES: "1",
			DEPLOY_MAX_INSTANCES: "1",
		}),
	);
	assert.equal(summary, "Automatic · F2 · 0 min · 1 max instance");
	deployment._updateDeploymentSummary(
		deployment._normalizeDeployment({
			DEPLOY_SCALING_TYPE: "automatic",
			DEPLOY_INSTANCE_CLASS: "F4",
			DEPLOY_MIN_INSTANCES: "0",
			DEPLOY_MAX_INSTANCES: "2",
		}),
	);
	assert.equal(summary, "Automatic · F4 · 0 min · 2 max instances");
});

test("test_site_settings_coordinates_section_widgets", async (t) => {
	class FakeToggle {
		constructor() {
			this.dataset = {};
			this.attributes = {};
			this.title = "";
		}
		setAttribute(name, value) {
			this.attributes[name] = value;
		}
	}
	class FakeSection {
		constructor(name) {
			this.dataset = { section: name, open: "false" };
			this.body = { dataset: { visible: "false" } };
			this.toggle = new FakeToggle();
		}
		querySelector(selector) {
			if (selector === "[data-role='section-body']") return this.body;
			if (selector === "[data-role='expand']") return this.toggle;
			return null;
		}
	}
	const names = [
		"maintenance",
		"administrators",
		"installation-access",
		"public-pages",
		"deployment",
		"ai-models",
		"service-providers",
		"site-image",
	];
	const sections = names.map((name) => new FakeSection(name));
	const target = {
		attributes: {},
		listeners: {},
		querySelectorAll: () => sections,
		addEventListener(type, listener) {
			this.listeners[type] = listener;
		},
		removeEventListener(type, listener) {
			if (this.listeners[type] === listener) delete this.listeners[type];
		},
		setAttribute(name, value) {
			this.attributes[name] = value;
		},
	};
	const loaded = [];
	const widgets = new Map();
	const component = {
		async loadWidget(name) {
			loaded.push(name);
			const widget = {
				modified: false,
				responses: [],
				openedCount: 0,
				updated(response) {
					this.responses.push(response);
				},
				async opened() {
					this.openedCount += 1;
				},
			};
			widgets.set(name, widget);
			return widget;
		},
	};
	const storage = new Map([["lagniappe:site-settings-section", "missing"]]);
	replaceGlobal(t, "localStorage", {
		getItem: (key) => storage.get(key) || null,
		setItem: (key, value) => storage.set(key, value),
		removeItem: (key) => storage.delete(key),
	});
	const { SiteSettings } = await esmock.strict(
		"../../src/script/widgets/siteSettings.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: async (callback) => await callback(),
			},
		},
	);
	const settings = new SiteSettings({ component, target });
	await settings.init();
	const expectedWidgets = [
		"SiteMaintenance",
		"SiteAdministrators",
		"SiteInstallationAccess",
		"SitePublicPages",
		"SiteDeployment",
		"SiteAiModels",
		"SiteServiceProviders",
		"SiteImage",
	];
	assert.deepEqual(
		loaded.sort(),
		expectedWidgets.sort(),
		"loads every section widget",
	);
	assert.equal(
		target.attributes.initialized,
		"",
		"publishes after initialization",
	);
	assert.deepEqual(
		[sections[0].dataset.open, sections[0].body.dataset.visible],
		["true", "true"],
		"invalid saved state falls back to Maintenance",
	);
	const response = { deployment: { DEPLOY_SCALING_TYPE: "automatic" } };
	settings.updated(response);
	for (const widget of widgets.values()) {
		assert.equal(widget.responses[0], response, "forwards aggregate response");
		assert.equal(widget.modified, true, "marks child modified");
	}
	await settings._toggleSection("site-image");
	assert.deepEqual(
		{
			opened: widgets.get("SiteImage").openedCount,
			stored: storage.get("lagniappe:site-settings-section"),
			image: sections.at(-1).dataset.open,
			maintenance: sections[0].dataset.open,
		},
		{ opened: 1, stored: "site-image", image: "true", maintenance: "false" },
		"opens one section and persists it",
	);
	await settings._toggleSection("site-image");
	assert.ok(
		!storage.has("lagniappe:site-settings-section"),
		"clears collapsed state",
	);
	assert.ok(
		sections.every((section) => section.dataset.open === "false"),
		"collapses active section",
	);
	settings.destroy();
	assert.equal(
		target.listeners.click,
		undefined,
		"removes coordinator listener",
	);
});

test("test_site_public_pages_reads_initial_state_from_site_settings_response", async () => {
	const getCalls = [];
	const { SitePublicPages } = await esmock.strict(
		"../../src/script/widgets/siteSettings/publicPages.ts",
		{
			"../../src/script/elements/buttons.ts": {
				buttons: {
					active: () => ({ activate() {}, deactivate() {} }),
				},
			},
			"../../src/script/generated/styles.mjs": {
				STYLES: { input: "mock-input" },
			},
			"../../src/script/shared/index.ts": {
				request: {
					get: async (...args) => {
						getCalls.push(args);
						return { ok: true };
					},
					post: async () => ({ ok: true }),
				},
			},
		},
	);
	const checkbox = { checked: false };
	const summary = { textContent: "" };
	const form = {
		listeners: {},
		querySelector(selector) {
			if (selector === "[name='PUBLIC_PAGE_INDEXING']") return checkbox;
			if (selector === "button[type='submit']") return {};
			return null;
		},
		addEventListener(type, fn) {
			this.listeners[type] = fn;
		},
		removeEventListener(type, fn) {
			if (this.listeners[type] === fn) delete this.listeners[type];
		},
	};
	const target = {
		querySelector: (selector) =>
			selector === "[data-role='public-page-settings']" ? form : null,
		closest: () => ({
			querySelector: (selector) =>
				selector === "[data-role='section-summary']" ? summary : null,
		}),
	};
	const widget = new SitePublicPages({ target, endpoints: {} });
	widget.init();
	assert.deepEqual(
		getCalls,
		[],
		"SitePublicPages.init() must not issue a separate GET waterfall",
	);
	widget.updated({ public_pages: { PUBLIC_PAGE_INDEXING: true } });
	widget.postreconcile();
	assert.equal(checkbox.checked, true);
	assert.equal(summary.textContent, "Public homepage on · Search indexing on");
	widget.destroy();
	assert.equal(form.listeners.submit, undefined);
});

test("test_site_public_pages_manages_homepage_options_links_and_submission", async (t) => {
	const { createBrowser } = await import("../utility/js/environment.mjs");
	createBrowser(t, {
		url: "https://lagniappe.test/l/site-settings",
		html: `
			<section data-role="site-settings-section" data-section="public-pages">
				<span data-role="section-summary"></span>
				<div data-widget="SitePublicPages">
					<form data-role="public-page-settings">
						<input type="checkbox" name="PUBLIC_DIRECTORY_ENABLED" />
						<div data-role="public-homepage-options" hidden>
							<textarea name="PUBLIC_HOME_INTRO"></textarea>
							<div data-role="public-home-links"></div>
							<button type="button" data-role="add-public-link">Add link</button>
							<input type="checkbox" name="PUBLIC_FEED_ENABLED" />
						</div>
						<input type="checkbox" name="PUBLIC_PAGE_INDEXING" />
						<a data-role="public-feed-link" href="/public/feed.xml" hidden>feed.xml</a>
						<p data-role="public-pages-error" data-visible="false"></p>
						<button type="submit">Save Public Page Settings</button>
					</form>
				</div>
			</section>
		`,
	});

	const postCalls = [];
	let nextResponse = null;
	const { SitePublicPages } = await esmock.strict(
		"../../src/script/widgets/siteSettings/publicPages.ts",
		{
			"../../src/script/elements/buttons.ts": {
				buttons: {
					active: () => ({ activate() {}, deactivate() {} }),
				},
			},
			"../../src/script/generated/styles.mjs": {
				STYLES: { input: "mock-input" },
			},
			"../../src/script/shared/index.ts": {
				request: {
					post: async (url, data) => {
						postCalls.push({ url, data });
						return nextResponse;
					},
				},
			},
		},
	);

	const target = document.querySelector("[data-widget='SitePublicPages']");
	const summary = document.querySelector("[data-role='section-summary']");
	const form = target.querySelector("[data-role='public-page-settings']");
	const dirBox = form.querySelector("[name='PUBLIC_DIRECTORY_ENABLED']");
	const indexingBox = form.querySelector("[name='PUBLIC_PAGE_INDEXING']");
	const feedBox = form.querySelector("[name='PUBLIC_FEED_ENABLED']");
	const introField = form.querySelector("[name='PUBLIC_HOME_INTRO']");
	const options = form.querySelector("[data-role='public-homepage-options']");
	const feedLink = form.querySelector("[data-role='public-feed-link']");
	const addLinkBtn = form.querySelector("[data-role='add-public-link']");
	const errorEl = form.querySelector("[data-role='public-pages-error']");

	const widget = new SitePublicPages({ target, endpoints: {} });
	widget.init();
	widget.updated({
		public_pages: {
			PUBLIC_DIRECTORY_ENABLED: true,
			PUBLIC_PAGE_INDEXING: false,
			PUBLIC_FEED_ENABLED: true,
			PUBLIC_HOME_INTRO: "Public notes and articles.",
			PUBLIC_HOME_LINKS: [
				{ label: "GitHub", url: "https://github.com/example/lagniappe" },
				{ label: "Manual", url: "/manual/" },
			],
		},
	});
	widget.postreconcile();

	assert.equal(dirBox.checked, true);
	assert.equal(indexingBox.checked, false);
	assert.equal(feedBox.checked, true);
	assert.equal(introField.value, "Public notes and articles.");
	assert.equal(options.hidden, false);
	assert.equal(feedLink.hidden, false);
	assert.equal(
		summary.textContent,
		"Public homepage on · Search indexing off · Feed on",
	);
	assert.equal(
		form.querySelectorAll("[data-role='public-home-link-row']").length,
		2,
	);
	assert.equal(addLinkBtn.hidden, false);

	// Toggling homepage off hides nested options and feed quick link.
	dirBox.checked = false;
	dirBox.dispatchEvent(new Event("change", { bubbles: true }));
	assert.equal(options.hidden, true);
	assert.equal(feedLink.hidden, true);
	dirBox.checked = true;
	dirBox.dispatchEvent(new Event("change", { bubbles: true }));
	assert.equal(options.hidden, false);
	assert.equal(feedLink.hidden, false);

	// Adding rows caps at 4 and hides the add button; removing restores it.
	addLinkBtn.click();
	addLinkBtn.click();
	const rows = form.querySelectorAll("[data-role='public-home-link-row']");
	assert.equal(rows.length, 4);
	assert.equal(addLinkBtn.hidden, true);
	rows[2].querySelector("input[data-field='label']").value = "Docs";
	rows[2].querySelector("input[data-field='url']").value =
		"https://docs.example.test";
	rows[3].querySelector("[data-role='remove-public-link']").click();
	assert.equal(
		form.querySelectorAll("[data-role='public-home-link-row']").length,
		3,
	);
	assert.equal(addLinkBtn.hidden, false);

	// Failed save renders error message.
	nextResponse = {
		ok: false,
		error: "Link 3 must use https://, mailto:, or a site path.",
	};
	await widget._save(new Event("submit", { cancelable: true }));
	assert.equal(errorEl.dataset.visible, "true");
	assert.match(errorEl.textContent, /Link 3 must use/);

	// Successful save submits all split fields and serialized links JSON.
	nextResponse = {
		ok: true,
		public_pages: {
			PUBLIC_DIRECTORY_ENABLED: true,
			PUBLIC_PAGE_INDEXING: true,
			PUBLIC_FEED_ENABLED: true,
			PUBLIC_HOME_INTRO: "Updated intro.",
			PUBLIC_HOME_LINKS: [
				{ label: "GitHub", url: "https://github.com/example/lagniappe" },
				{ label: "Manual", url: "/manual/" },
				{ label: "Docs", url: "https://docs.example.test" },
			],
		},
	};
	indexingBox.checked = true;
	introField.value = "Updated intro.";
	await widget._save(new Event("submit", { cancelable: true }));
	assert.equal(errorEl.dataset.visible, "false");
	const submitted = postCalls.at(-1);
	assert.equal(submitted.url, "/l/site-settings/public-pages");
	assert.equal(submitted.data.get("PUBLIC_DIRECTORY_ENABLED"), "true");
	assert.equal(submitted.data.get("PUBLIC_PAGE_INDEXING"), "true");
	assert.equal(submitted.data.get("PUBLIC_FEED_ENABLED"), "true");
	assert.equal(submitted.data.get("PUBLIC_HOME_INTRO"), "Updated intro.");
	assert.deepEqual(JSON.parse(submitted.data.get("PUBLIC_HOME_LINKS")), [
		{ label: "GitHub", url: "https://github.com/example/lagniappe" },
		{ label: "Manual", url: "/manual/" },
		{ label: "Docs", url: "https://docs.example.test" },
	]);
	assert.equal(
		summary.textContent,
		"Public homepage on · Search indexing on · Feed on",
	);

	widget.destroy();
});

async function loadAiModels() {
	return await esmock.strict(
		"../../src/script/widgets/siteSettings/aiModels.ts",
		{
			"../../src/script/elements/buttons.ts": { buttons: emptyButtons },
			"../../src/script/elements/combobox/index.ts": {
				SelectBox: EmptySelectBox,
			},
			"../../src/script/shared/index.ts": { request: emptyRequest },
			"../../src/script/shared/transitions.ts": {
				withTransition: async (callback) => await callback(),
			},
			"../../src/script/widgets/siteSettings/base.ts": {
				SiteSetting: EmptySiteSetting,
			},
		},
	);
}

test("test_site_settings_initializes_ai_selects_before_syncing_saved_values", async () => {
	const { SiteAiModels } = await loadAiModels();
	const calls = [];
	const settings = Object.create(SiteAiModels.prototype);
	settings.aiForm = { querySelector: () => null };
	settings._initAiSelectBoxes = () => calls.push("init");
	settings._populateAiModelSelect = (name) => calls.push(`populate:${name}`);
	settings._setAiField = (name, value) => calls.push(`set:${name}:${value}`);
	settings.updateSummary = () => calls.push("summary");
	settings._renderAiSettings(
		{
			AI_MODEL: "saved-primary",
			AI_UTILITY_MODEL: "saved-utility",
			AI_IMAGE_MODEL: "saved-image",
			AI_LOCATION: "global",
		},
		{ text: [], image: [] },
	);
	assert.equal(calls[0], "init", "initializes selects first");
	const firstSet = calls.findIndex((call) => call.startsWith("set:"));
	const lastPopulate = calls.reduce(
		(index, call, current) => (call.startsWith("populate:") ? current : index),
		-1,
	);
	assert.ok(
		firstSet > lastPopulate,
		"syncs saved values after populating options",
	);
	assert.ok(
		calls.includes("set:AI_MODEL:saved-primary"),
		"syncs primary model",
	);
	assert.ok(
		calls.includes("set:AI_UTILITY_MODEL:saved-utility"),
		"syncs utility model",
	);
});

test("test_site_settings_ai_submission_uses_visible_combobox_values", async (t) => {
	class FormDataBoundary {
		constructor(form) {
			this.data = new Map(form.initialData);
		}
		get(name) {
			return this.data.get(name);
		}
		set(name, value) {
			this.data.set(name, value);
		}
	}
	replaceGlobal(t, "FormData", FormDataBoundary);
	const { SiteAiModels } = await loadAiModels();
	const primary = {
		name: "AI_MODEL",
		value: "stale-native-primary",
		closest: () => ({ _lp_combobox: { values: new Set(["visible-primary"]) } }),
	};
	const utility = {
		name: "AI_UTILITY_MODEL",
		value: "native-utility",
		closest: () => ({ _lp_combobox: { values: new Set() } }),
	};
	const autoExecuteInput = { checked: true };
	const form = {
		initialData: [
			["AI_MODEL", "stale-form-primary"],
			["AI_UTILITY_MODEL", "stale-form-utility"],
			["AI_IMAGE_MODEL", "saved-image"],
			["AI_LOCATION", "global"],
		],
		querySelectorAll: () => [primary, utility],
		querySelector: (selector) =>
			selector === "[name='AI_AUTO_EXECUTE']" ? autoExecuteInput : null,
	};
	const settings = Object.create(SiteAiModels.prototype);
	settings.aiForm = form;
	const data = settings._aiSettingsFormData();
	assert.equal(
		data.get("AI_MODEL"),
		"visible-primary",
		"submits visible selection",
	);
	assert.equal(
		data.get("AI_UTILITY_MODEL"),
		"native-utility",
		"uses native fallback",
	);
	assert.deepEqual(
		[data.get("AI_IMAGE_MODEL"), data.get("AI_LOCATION")],
		["saved-image", "global"],
		"preserves non-combobox fields",
	);
	assert.equal(
		data.get("AI_AUTO_EXECUTE"),
		"true",
		"submits AI_AUTO_EXECUTE checkbox state",
	);
	autoExecuteInput.checked = false;
	assert.equal(
		settings._aiSettingsFormData().get("AI_AUTO_EXECUTE"),
		"false",
		"submits false when AI_AUTO_EXECUTE is unchecked",
	);
});

test("test_site_settings_external_only_mode_renders_auto_execute_without_models", async () => {
	const { SiteAiModels } = await loadAiModels();
	const summaries = [];
	const autoExecuteInput = { checked: false };
	const settings = Object.create(SiteAiModels.prototype);
	settings._hasModelFields = false;
	settings.aiForm = {
		querySelector: (selector) =>
			selector === "[name='AI_AUTO_EXECUTE']" ? autoExecuteInput : null,
	};
	settings._initAiSelectBoxes = () => {
		throw new Error(
			"should not initialize model selects in external-only mode",
		);
	};
	settings.updateSummary = (text) => summaries.push(text);
	settings._renderAiSettings({ AI_AUTO_EXECUTE: true }, {});
	assert.equal(autoExecuteInput.checked, true);
	assert.deepEqual(summaries, ["Safe auto-execute enabled"]);
	settings._renderAiSettings({ AI_AUTO_EXECUTE: false }, {});
	assert.equal(autoExecuteInput.checked, false);
	assert.deepEqual(summaries, [
		"Safe auto-execute enabled",
		"Browser review required",
	]);
});

test("test_renderer_visibility_requires_canonical_condition_lists", async () => {
	const { FormRenderer } = await esmock.strict(
		"../../src/script/forms/renderer.ts",
		{
			"../../src/script/elements/loader.ts": {
				getFormElement: async () => null,
			},
			"../../src/script/shared/errors.ts": {
				captureError(error) {
					throw error;
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (callback) => await callback(),
			},
			"../../src/script/shared/utilities.ts": {
				generateElementId: () => "renderer-test",
			},
		},
	);
	const triggerNode = {};
	const targetNode = { dataset: {} };
	const trigger = {
		id: "trigger-renderer-test",
		schema: { id: "trigger", type: "checkbox" },
		elt: triggerNode,
		active: (value) => value === true,
	};
	const target = {
		id: "conditional-renderer-test",
		schema: {
			id: "conditional",
			type: "input",
			visibility: [{ id: "trigger", value: true }],
		},
		elt: targetNode,
	};
	const renderer = new FormRenderer({
		target: { dataset: {} },
		readonly: false,
	});
	renderer.elements.set(trigger.id, trigger);
	renderer.elements.set(target.id, target);
	await renderer._initVisibilityTriggers();
	renderer._updateDerivedState();
	assert.equal(
		targetNode.dataset.visible,
		"true",
		"matches canonical visibility",
	);
	assert.ok(
		renderer.visibilityTriggers.get(trigger)?.has(target),
		"registers trigger owner",
	);
	target.schema.visibility = { id: "trigger", value: true };
	await assert.rejects(
		renderer._initVisibilityTriggers(),
		/filter/,
		"rejects legacy object visibility",
	);
});

class BuilderNode {
	constructor() {
		this.children = [];
		this.dataset = {};
		this.classList = { add() {} };
	}
	appendChild(child) {
		this.children.push(child);
		return child;
	}
}

test("test_builder_model_defaults_are_presentation_only", async (t) => {
	const calls = [];
	const primitive = (kind) => (attributes) => {
		calls.push({ kind, attributes });
		return new BuilderNode();
	};
	replaceGlobal(t, "document", {
		createElement: () => new BuilderNode(),
		getElementById: () => new BuilderNode(),
	});
	const { ModelElement } = await esmock.strict(
		"../../src/script/views/builder/panels/model.ts",
		{
			sortablejs: { default: { create: () => ({ destroy() {} }) } },
			"../../src/script/elements/primitives.ts": {
				primitives: {
					badge: primitive("badge"),
					checkbox: primitive("checkbox"),
					input: primitive("input"),
					label: primitive("label"),
					radio: primitive("radio"),
					select: primitive("select"),
					textarea: primitive("textarea"),
				},
			},
			"../../src/script/generated/styles.mjs": {
				STYLES: {
					badge: { builder: "" },
					builder: { model: "" },
					radio: { fieldset: { column: "" }, label: "" },
				},
			},
			"../../src/script/views/builder/config.ts": {
				CONFIG: {
					PRESENTATION_DEFAULTS: {
						input: { title: "Input", input: "text" },
						link: { title: "Link", location: "out" },
					},
				},
			},
		},
	);
	const inputSchema = { id: "field", type: "input" };
	const linkSchema = { id: "link", type: "link" };
	const before = JSON.stringify([inputSchema, linkSchema]);
	ModelElement.input(inputSchema);
	ModelElement.link(linkSchema);
	assert.equal(
		JSON.stringify([inputSchema, linkSchema]),
		before,
		"does not mutate schema",
	);
	const inputCall = calls.find((call) => call.kind === "input");
	const linkCall = calls.find((call) => call.kind === "label");
	assert.deepEqual(
		[inputCall?.attributes?.label, inputCall?.attributes?.type],
		["Input", "text"],
		"applies input presentation defaults",
	);
	assert.deepEqual(
		[linkCall?.attributes?.label, linkCall?.attributes?.icon],
		["Link", "out"],
		"applies link presentation defaults",
	);
});

class FakeNode {
	constructor() {
		this.textContent = "";
		this.dataset = {};
		this.children = [];
		this.nodes = {};
		this.events = {};
		this.disabled = false;
		this.open = false;
	}
	querySelector(selector) {
		return this.nodes[selector] || null;
	}
	replaceChildren() {
		this.children = [];
	}
	appendChild(child) {
		this.children.push(child);
		return child;
	}
	addEventListener(name, callback) {
		this.events[name] = callback;
	}
	get childElementCount() {
		return this.children.length;
	}
}

function maintenanceTarget() {
	const title = new FakeNode();
	const summary = new FakeNode();
	const results = new FakeNode();
	const errors = new FakeNode();
	const updateButton = new FakeNode();
	const cacheButton = new FakeNode();
	const migrationPanel = new FakeNode();
	migrationPanel.nodes = {
		"[data-role='migration-status-title']": title,
		"[data-role='migration-status-summary']": summary,
		"[data-role='migration-status-results']": results,
		"[data-role='migration-status-errors']": errors,
	};
	const cacheTitle = new FakeNode();
	const cacheSummary = new FakeNode();
	const cacheErrors = new FakeNode();
	const cachePanel = new FakeNode();
	cachePanel.nodes = {
		"[data-role='cache-status-title']": cacheTitle,
		"[data-role='cache-status-summary']": cacheSummary,
		"[data-role='cache-status-errors']": cacheErrors,
	};
	const target = new FakeNode();
	target.nodes = {
		"[data-role='migration-status']": migrationPanel,
		"[data-role='cache-status']": cachePanel,
		"[data-role='site-update']": updateButton,
		"[data-role='rebuild-cache']": cacheButton,
	};
	return {
		cacheButton,
		cacheErrors,
		cachePanel,
		cacheSummary,
		cacheTitle,
		errors,
		migrationPanel,
		results,
		summary,
		target,
		title,
		updateButton,
	};
}

const maintenanceStyles = {
	link: { emphasized: "link-emphasized" },
	disclosure: {
		summary: "disclosure-summary",
		chevron: "disclosure-chevron",
	},
	siteSettings: {
		migration: {
			migrationList: "migration-list",
			completion: "completion",
			attemptList: "attempt-list",
		},
	},
};

const maintenancePrimitives = {
	disclosure({ title, open = false }) {
		const details = new FakeNode();
		details.open = open;
		const summary = new FakeNode();
		summary.textContent = title;
		details.appendChild(summary);
		return { details, summary, body: null };
	},
};

async function loadMaintenance({
	buttons = emptyButtons,
	request = emptyRequest,
	clear = () => {},
} = {}) {
	return await esmock.strict(
		"../../src/script/widgets/siteSettings/maintenance.ts",
		{
			"../../src/script/elements/buttons.ts": { buttons },
			"../../src/script/elements/primitives.ts": {
				primitives: maintenancePrimitives,
			},
			"../../src/script/generated/styles.mjs": { STYLES: maintenanceStyles },
			"../../src/script/shared/index.ts": { Modal: class {}, request },
			"../../src/script/shared/storage.ts": {
				clearRecentSearchResults: clear,
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (callback) => await callback(),
			},
			"../../src/script/widgets/siteSettings/base.ts": {
				SiteSetting: EmptySiteSetting,
			},
		},
	);
}

const completedMigration = {
	id: "FSM-001",
	sequence: 1,
	introduced_in: "0.1",
	label: "Canonical form schemas",
	state: "complete",
	completed_at: "2026-07-14T00:00:00+00:00",
	completed_version: "0.1",
	completed_build_id: "old-build",
	attempts: [
		{
			status: "failed",
			totals: { changed: 0, repaired: 0, failed: 1 },
			repairs: [],
			errors: [
				{
					key: "stale-error-key",
					message: "A failure resolved by the later attempt",
					url: "/forms/already-repaired-form",
					link_label: "Open form",
				},
			],
		},
		{
			status: "complete",
			totals: { changed: 1, repaired: 1, failed: 0 },
			repairs: [
				{
					key: "long-repair-key",
					message: "Removed invalid schema data",
					url: "/forms/repairable-form",
					link_label: "Open form",
				},
			],
			errors: [],
		},
	],
};

/**
 * @template home/site_settings.html::site_settings
 */
test("test_site_settings_migration_status_uses_generic_release_states", async (t) => {
	replaceGlobal(t, "document", { createElement: () => new FakeNode() });
	const { SiteMaintenance } = await loadMaintenance();
	const ui = maintenanceTarget();
	const settings = Object.create(SiteMaintenance.prototype);
	settings.target = ui.target;
	settings._renderMigrationStatus({
		status: "current",
		current_version: "0.3.0",
		cache_refresh_allowed: true,
		counts: { complete: 3, total: 3 },
		migrations: [
			{ ...completedMigration, source: "fresh-install" },
			{ ...completedMigration, id: "MSG-001", source: "fresh-install" },
			{ ...completedMigration, id: "AST-001", source: "fresh-install" },
		],
	});
	assert.equal(
		ui.summary.textContent,
		"Version 0.3.0. No site updates are required.",
	);
	assert.equal(
		ui.results.childElementCount,
		0,
		"hides fresh-install baselines",
	);

	settings._renderMigrationStatus({
		status: "current",
		current_version: "0.3",
		cache_refresh_allowed: true,
		counts: { complete: 1, total: 1 },
		migrations: [completedMigration],
	});
	assert.equal(ui.title.textContent, "Site updates are current");
	assert.deepEqual(
		[ui.updateButton.disabled, ui.cacheButton.disabled],
		[true, false],
	);
	const completedRelease = ui.results.children[0].children[0];
	assert.equal(
		completedRelease.open,
		false,
		"collapses completed release history",
	);
	assert.equal(
		completedRelease.children[0].textContent,
		"Version 0.1 — 1/1 completed",
	);
	const completedItem = completedRelease.children[1].children[0];
	assert.match(
		completedItem.children[0].textContent,
		/version 0\.1, build old-build/,
	);
	const repairNotes = completedItem.children[2];
	const repairLink = repairNotes.children[0].children[0];
	assert.deepEqual(
		[repairLink?.href, repairLink?.textContent],
		["/forms/repairable-form", "Open form"],
	);
	assert.ok(!repairNotes.children[0].textContent.includes("long-repair-key"));
	assert.equal(
		ui.errors.childElementCount,
		0,
		"does not expose resolved errors",
	);

	settings._renderMigrationStatus({
		status: "current",
		current_version: "0.3",
		cache_refresh_allowed: true,
		counts: { complete: 1, total: 1 },
		migrations: [
			{
				...completedMigration,
				id: "MSG-001",
				label: "Messaging notification aggregates",
			},
		],
	});
	const messagingItem =
		ui.results.children[0].children[0].children[1].children[0];
	assert.equal(
		messagingItem.children.length,
		2,
		"omits routine MSG-001 repairs",
	);

	const pending = {
		id: "NEXT-001",
		sequence: 2,
		introduced_in: "0.3",
		label: "Next durable update",
		state: "pending",
		attempts: [],
	};
	settings._renderMigrationStatus({
		status: "pending",
		current_version: "0.3",
		cache_refresh_allowed: false,
		counts: { complete: 1, pending: 1, failed: 0, interrupted: 0, blocked: 0 },
		migrations: [completedMigration, pending],
	});
	assert.deepEqual(
		[ui.title.textContent, ui.summary.textContent],
		["Site updates are ready", "Version 0.3. 1 pending site update."],
	);
	assert.deepEqual(
		[
			ui.updateButton.disabled,
			ui.cacheButton.disabled,
			ui.results.childElementCount,
		],
		[false, true, 2],
		"gates pending controls and preserves release ordering",
	);
	assert.equal(
		ui.results.children[1].children[0].open,
		true,
		"expands pending release",
	);

	const failed = {
		...pending,
		state: "failed",
		attempts: [
			{
				status: "failed",
				totals: { changed: 0, repaired: 0, failed: 1 },
				repairs: [],
				errors: [
					{
						key: "long-error-key",
						message: "schema is not valid JSON",
						url: "/forms/unreadable-form",
						link_label: "Open form",
					},
				],
			},
		],
	};
	settings._renderMigrationStatus({
		status: "failed",
		current_version: "0.3",
		cache_refresh_allowed: false,
		counts: { complete: 1, failed: 1, interrupted: 0, blocked: 1, pending: 0 },
		migrations: [
			completedMigration,
			failed,
			{ ...pending, id: "LAST-001", sequence: 3, state: "blocked" },
		],
	});
	assert.deepEqual(
		[ui.title.textContent, ui.updateButton.disabled, ui.cacheButton.disabled],
		["Site updates need attention", false, true],
	);
	assert.deepEqual(
		[
			ui.errors.children[0].children[0]?.href,
			ui.errors.children[0].children[0]?.textContent,
		],
		["/forms/unreadable-form", "Open form"],
		"links affected form",
	);

	settings._renderMigrationStatus({
		status: "failed",
		cache_refresh_allowed: false,
		counts: { failed: 1 },
		migrations: [
			{
				...failed,
				id: "FIL-001",
				attempts: [
					{
						status: "failed",
						errors: [
							{
								key: "raw-file-key",
								message: "File has multiple owners",
								url: "/files/encoded-file",
								link_label: "Invoice <original>",
							},
						],
					},
				],
			},
		],
	});
	const fileError = ui.errors.children[0];
	assert.equal(fileError.textContent, "FIL-001: File has multiple owners ");
	assert.deepEqual(
		[fileError.children[0]?.href, fileError.children[0]?.textContent],
		["/files/encoded-file", "Invoice <original>"],
		"uses named file link instead of raw key",
	);

	settings._renderMigrationStatus({
		status: "running",
		current_version: "0.3",
		cache_refresh_allowed: false,
		counts: { running: 1 },
		migrations: [{ ...pending, state: "running" }],
	});
	assert.deepEqual(
		[ui.title.textContent, ui.updateButton.disabled],
		["Site updates are running", true],
		"blocks concurrent update",
	);
	settings._renderMigrationStatus({
		status: "audit-error",
		current_version: "0.3",
		cache_refresh_allowed: false,
		counts: { audit_error: 1 },
		migrations: [
			{
				...pending,
				state: "audit-error",
				audit_error: "Stored sequence does not match",
			},
		],
	});
	assert.deepEqual(
		[
			ui.title.textContent,
			ui.updateButton.disabled,
			ui.errors.childElementCount,
		],
		["Site update history needs repair", true, 1],
		"renders blocking audit repair",
	);
});

/**
 * @template home/site_settings.html::site_settings
 */
test("test_site_settings_cache_refresh_displays_linked_failures", async (t) => {
	replaceGlobal(t, "document", { createElement: () => new FakeNode() });
	let response = {
		ok: true,
		cache_status: {
			status: "partial",
			processed: 7,
			failed: 2,
			errors: [
				{
					message: "Missing task parent",
					url: "/tasks/broken",
					link_label: "Broken task",
				},
			],
		},
	};
	let cleared = 0;
	const buttons = {
		active: ({ existingButton, completedText }) => ({
			element: existingButton,
			activate() {},
			deactivate(text) {
				existingButton.textContent = text || completedText;
			},
		}),
	};
	const { SiteMaintenance } = await loadMaintenance({
		buttons,
		request: { post: async () => response },
		clear: () => {
			cleared += 1;
		},
	});
	const ui = maintenanceTarget();
	const settings = Object.create(SiteMaintenance.prototype);
	settings.target = ui.target;
	settings.endpoints = { rebuildCache: "/l/rebuild-cache" };
	settings._initActions();
	await ui.cacheButton.events.click();
	assert.equal(ui.cachePanel.dataset.visible, "true");
	assert.equal(ui.cacheTitle.textContent, "Cache refreshed with errors");
	assert.match(ui.cacheSummary.textContent, /7 records processed; 2 skipped/);
	assert.match(ui.cacheSummary.textContent, /Showing 1 errors/);
	assert.deepEqual(
		[
			ui.cacheErrors.children[0].children[0].href,
			ui.cacheErrors.children[0].children[0].textContent,
		],
		["/tasks/broken", "Broken task"],
	);
	assert.match(ui.cacheButton.textContent, /Review Errors/);
	assert.equal(cleared, 1);
	settings.postreconcile();
	assert.equal(
		ui.cacheErrors.children.length,
		1,
		"retains partial failure after reconcile",
	);
	response = {
		ok: true,
		cache_status: { status: "complete", processed: 9, failed: 0, errors: [] },
	};
	await ui.cacheButton.events.click();
	assert.equal(ui.cacheTitle.textContent, "Cache refreshed");
	assert.equal(ui.cacheErrors.children.length, 0);
	assert.equal(ui.cacheButton.textContent, "Cache Refreshed");
});
