import assert from "node:assert/strict";
import { webcrypto } from "node:crypto";
import { test } from "node:test";
import { setImmediate as nextTurn } from "node:timers/promises";
import esmock from "esmock";

import { BuilderDraft } from "../../src/script/views/builder/draft.ts";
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

test("test_builder_save_releases_for_retry_and_only_acknowledges_submitted_state", async (t) => {
	const requests = [];
	const classes = new Set();
	const button = {
		classList: {
			add: (name) => classes.add(name),
			remove: (name) => classes.delete(name),
		},
		dataset: { saved: "false", kind: "unsaved" },
		disabled: false,
		isConnected: true,
		attributes: {},
		setAttribute(name, value) {
			this.attributes[name] = value;
		},
		removeAttribute(name) {
			delete this.attributes[name];
		},
		focus() {
			document.activeElement = this;
		},
	};
	const nameDisplay = { dataset: {}, textContent: "Retryable Form" };
	const nameInput = {
		dataset: {},
		value: "Retryable Form",
		addEventListener() {},
		removeEventListener() {},
	};
	const nameHidden = { value: "Retryable Form" };
	const schemaForm = { dataset: { route: "/forms/retry/update" } };
	const notification = {
		attributes: {},
		dataset: { visible: "false" },
		textContent: "",
		setAttribute(name, value) {
			this.attributes[name] = value;
		},
		append(link) {
			this.link = link;
		},
	};
	const previewToggle = { dataset: {} };
	const previewPanel = { dataset: {} };
	const documentBoundary = {
		activeElement: button,
		body: {},
		createElement: () => ({ dataset: {} }),
		getElementById(id) {
			return (
				{
					"form-name-display": nameDisplay,
					"form-name-input": nameInput,
					"form-name-hidden": nameHidden,
					"schema-form": schemaForm,
					notification,
					"preview-toggle": previewToggle,
					"preview-panel": previewPanel,
				}[id] ?? null
			);
		},
		querySelector(selector) {
			return selector === "[data-saved]" ? button : null;
		},
	};
	replaceGlobal(t, "document", documentBoundary);
	replaceGlobal(t, "crypto", webcrypto);
	replaceGlobal(
		t,
		"FormData",
		class {
			constructor(form) {
				this.form = form;
			}
		},
	);
	replaceGlobal(t, "clearTimeout", () => {});
	replaceGlobal(t, "setTimeout", () => {
		throw new Error("Persistent save errors must not schedule hiding");
	});
	const request = {
		put(...args) {
			return new Promise((resolve, reject) => {
				requests.push({ resolve, reject, args });
			});
		},
	};
	const { Header } = await esmock.strict(
		"../../src/script/views/builder/panels/header.ts",
		{
			"../../src/script/forms/renderer.ts": { FormRenderer: class {} },
			"../../src/script/shared/index.ts": {
				captureError() {},
				request,
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: (callback) => callback(),
			},
		},
	);
	let schema = [{ id: "first", type: "text" }];
	let restores = 0;
	let settingRefreshes = 0;
	let conditionRefreshes = 0;
	let controlRefreshes = 0;
	const restoredOptions = [];
	const builder = {
		get schema() {
			return schema;
		},
		captureDraft() {
			return {
				schema: structuredClone(schema),
				name: nameHidden.value,
				form_type: "task",
				html_fields: {},
			};
		},
		updateSchema() {
			this.draft.record(this.captureDraft());
			this.draft.dirty ? header.unsaved() : header.saved();
		},
		async draftPayload(state) {
			return structuredClone(state);
		},
		settings: {
			refreshSavedState() {
				settingRefreshes += 1;
			},
		},
		conditions: {
			condition: {
				refreshSavedState() {
					conditionRefreshes += 1;
				},
			},
		},
		refreshDraftControls() {
			controlRefreshes += 1;
			this.draft.dirty ? header.unsaved() : header.saved();
		},
		restoreDraft(options) {
			restores += 1;
			restoredOptions.push(options);
			schema = structuredClone(this.draft.state.schema);
			this.draft.dirty ? header.unsaved() : header.saved();
		},
	};
	builder.draft = new BuilderDraft(builder.captureDraft(), "initial");
	const header = new Header(builder);
	assert.deepEqual(
		{
			describedBy: button.attributes["aria-describedby"],
			role: notification.attributes.role,
			live: notification.attributes["aria-live"],
		},
		{ describedBy: "notification", role: "status", live: "polite" },
		"publishes an accessible save status",
	);

	schema = [{ ...schema[0], title: "Edited notes" }];
	builder.updateSchema();
	assert.deepEqual(
		[builder.draft.dirty, button.disabled, button.attributes["aria-disabled"]],
		[true, false, "false"],
		"enables Save after editing",
	);
	builder.online = false;
	header.unsaved();
	assert.equal(button.attributes["aria-disabled"], "true");
	assert.equal(await header.saveForm(), false, "does not save offline");
	assert.equal(requests.length, 0);
	builder.online = true;
	header.unsaved();
	const first = header.saveForm();
	const duplicate = header.saveForm();
	await nextTurn();
	assert.equal(first, duplicate, "coalesces concurrent saves");
	assert.equal(requests.length, 1);
	assert.deepEqual(
		[
			button.disabled,
			button.attributes["aria-disabled"],
			button.attributes["aria-busy"],
		],
		[false, "true", "true"],
		"stays focusable while pending",
	);
	assert.ok(!classes.has("opacity-50"), "does not dim Save");
	assert.equal(
		requests[0].args[2]?.replaceErrorPage,
		false,
		"preserves retryable page",
	);

	schema = [...schema, { id: "second", type: "number" }];
	builder.updateSchema();
	const firstRequest = requests.shift();
	firstRequest.resolve({
		ok: true,
		draft: firstRequest.args[1],
		baseline: "saved-1",
	});
	assert.equal(await first, true);
	assert.equal(
		button.dataset.saved,
		"false",
		"does not acknowledge newer edits",
	);
	assert.deepEqual(
		[button.disabled, button.attributes["aria-busy"]],
		[false, undefined],
	);
	assert.deepEqual(
		[restores, settingRefreshes, conditionRefreshes, controlRefreshes],
		[0, 1, 1, 1],
		"refreshes restrictions and controls without rebuilding newer edits",
	);
	assert.deepEqual(
		[
			schema.length,
			builder.draft.state.schema.length,
			builder.draft.saved.schema.length,
		],
		[2, 2, 1],
		"keeps newer edits outside saved baseline",
	);

	const rejected = header.saveForm();
	await nextTurn();
	button.dataset.visible = "false";
	requests.shift().reject(new Error("transport failed"));
	assert.equal(await rejected, false);
	assert.equal(button.disabled, false, "releases rejected save");
	assert.equal(
		button.dataset.visible,
		"false",
		"preserves connectivity visibility",
	);
	button.dataset.visible = "true";

	const failed = header.saveForm();
	await nextTurn();
	requests.shift().resolve({ ok: false, error: "Temporary save failure" });
	assert.equal(await failed, false);
	assert.deepEqual(
		[button.disabled, notification.dataset.visible],
		[false, "true"],
	);
	assert.equal(notification.textContent, "Temporary save failure");

	const conflicted = header.saveForm();
	await nextTurn();
	requests.shift().resolve({
		ok: false,
		code: "stale_form_draft",
		error: "Changed elsewhere",
		saved_url: "/forms/current",
	});
	assert.equal(await conflicted, false);
	assert.deepEqual(
		[notification.link?.href, notification.link?.target],
		["/forms/current", "_blank"],
		"links separate saved form after conflict",
	);
	assert.deepEqual(
		[builder.draft.state.schema.length, builder.draft.dirty],
		[2, true],
		"preserves local draft after conflict",
	);

	const retry = header.saveForm();
	await nextTurn();
	assert.notEqual(retry, failed);
	assert.equal(requests.length, 1, "allows retry after release");
	const retriedRequest = requests.shift();
	retriedRequest.resolve({
		ok: true,
		draft: retriedRequest.args[1],
		baseline: "saved-2",
	});
	assert.equal(await retry, true);
	assert.equal(button.dataset.saved, "true", "acknowledges current state");
	assert.deepEqual(
		[notification.dataset.visible, notification.textContent],
		["false", ""],
		"clears prior error",
	);
	assert.deepEqual(
		[button.disabled, button.attributes["aria-disabled"]],
		[false, "true"],
		"keeps saved status focusable",
	);
	assert.deepEqual(
		[restores, settingRefreshes, conditionRefreshes, controlRefreshes],
		[0, 2, 2, 2],
		"refreshes saved controls without rebuilding",
	);
	assert.ok(!classes.has("opacity-50"), "does not leave saved control dimmed");

	const savedRestores = restores;
	const savedRevision = builder.draft.revision;
	assert.equal(await header.saveForm(), true, "treats unchanged form as saved");
	assert.deepEqual(
		[requests.length, restores, builder.draft.revision],
		[0, savedRestores, savedRevision],
		"does not submit or rebuild unchanged draft",
	);
	assert.deepEqual(
		[button.disabled, button.dataset.saved, button.attributes["aria-disabled"]],
		[false, "true", "true"],
	);

	schema = schema.map((field) =>
		field.id === "first"
			? { ...field, title: "   Normalized notes   " }
			: field,
	);
	builder.updateSchema();
	const normalized = header.saveForm();
	await nextTurn();
	const normalizationRequest = requests.shift();
	const accepted = structuredClone(normalizationRequest.args[1]);
	accepted.schema[0].title = "Normalized notes";
	normalizationRequest.resolve({
		ok: true,
		draft: accepted,
		baseline: "saved-3",
	});
	assert.equal(await normalized, true);
	assert.deepEqual([restores, restoredOptions[0]?.preserveFocus], [1, true]);
	assert.deepEqual(
		[schema[0].title, builder.draft.dirty, button.dataset.saved],
		["Normalized notes", false, "true"],
		"reflects normalized saved form",
	);
	assert.deepEqual(
		[settingRefreshes, conditionRefreshes, controlRefreshes],
		[2, 2, 2],
		"uses reconciliation path for normalization",
	);

	schema = schema.map((field) =>
		field.id === "first" ? { ...field, title: "Edited after saving" } : field,
	);
	builder.updateSchema();
	assert.deepEqual(
		[button.disabled, button.attributes["aria-disabled"]],
		[false, "false"],
	);
	const late = header.saveForm();
	await nextTurn();
	header.destroy();
	requests.shift().resolve({ ok: true });
	assert.equal(await late, false, "does not publish after destruction");
});

async function loadFormSettings({ request }) {
	return await esmock.strict(
		"../../src/script/views/builder/panels/formSettings.ts",
		{
			"../../src/script/forms/controller.ts": { FormController: class {} },
			"../../src/script/shared/index.ts": {
				captureError() {},
				ENDPOINTS: { createSchema: "/forms/create-schema" },
				Modal: class {},
				request,
			},
		},
	);
}

test("test_builder_generation_failure_stays_visible_and_releases_submitter", async (t) => {
	let finishRequest;
	let requestCount = 0;
	class FormDataBoundary {
		get(name) {
			return name === "description" ? "Create a form" : null;
		}
		append() {}
		set() {}
	}
	replaceGlobal(t, "FormData", FormDataBoundary);
	replaceGlobal(t, "crypto", webcrypto);
	const { FormSettings } = await loadFormSettings({
		request: {
			post() {
				requestCount += 1;
				return new Promise((resolve) => {
					finishRequest = resolve;
				});
			},
		},
	});
	const attributes = {};
	const submitter = {
		dataset: {},
		disabled: false,
		isConnected: true,
		setAttribute(name, value) {
			attributes[name] = value;
		},
		removeAttribute(name) {
			delete attributes[name];
		},
	};
	let error = null;
	let resets = 0;
	const settings = {
		_destroyed: false,
		_generationPromise: null,
		builder: {
			updateSchema() {},
			draft: { revision: 0, baseline: "source" },
			captureDraft: () => ({ schema: [], html_fields: {} }),
			header: {
				saveButton: { dataset: { saved: "true" } },
				persistenceState: { name: "Generated Form", schema: [] },
			},
		},
		generateForm: {
			target: { dataset: { visible: "true" } },
			submitButton: submitter,
			showError(message) {
				error = message;
				submitter.disabled = false;
			},
			resetSubmitButton() {
				resets += 1;
				error = null;
			},
		},
		_updateSchema: FormSettings.prototype._updateSchema,
	};
	const event = { submitter, preventDefault() {}, stopPropagation() {} };
	const first = FormSettings.prototype._generateSchema.call(settings, event);
	const duplicate = FormSettings.prototype._generateSchema.call(
		settings,
		event,
	);
	assert.equal(first, duplicate, "coalesces concurrent generation");
	assert.equal(requestCount, 1);
	assert.deepEqual(
		[submitter.disabled, attributes["aria-busy"]],
		[true, "true"],
	);
	finishRequest({ ok: false, error: "Generation unavailable" });
	assert.equal(await first, false);
	assert.deepEqual(
		[error, resets],
		["Generation unavailable", 0],
		"keeps failure visible",
	);
	assert.deepEqual(
		[submitter.disabled, attributes["aria-busy"]],
		[false, undefined],
	);
});

function emptyClass() {
	return class {};
}

async function loadBuilder({ connectivity, generateElementId, ModelElement }) {
	return await esmock.strict("../../src/script/views/builder/builder.ts", {
		"../../src/script/elements/combobox/search.ts": {
			SearchBox: emptyClass(),
		},
		"../../src/script/elements/entityMenu.ts": { EntityMenu: emptyClass() },
		"../../src/script/shared/directUpload.ts": { directUpload() {} },
		"../../src/script/shared/index.ts": {
			captureError() {},
			connectivity,
			DeleteModal: emptyClass(),
			generateElementId,
			HelpModal: emptyClass(),
			OfflineModal: emptyClass(),
			request: {},
		},
		"../../src/script/shared/transitions.ts": {
			withTransition: (callback) => callback(),
		},
		"../../src/script/views/builder/changeStatus.ts": {
			FormChangeStatus: emptyClass(),
		},
		"../../src/script/views/builder/conditions/loader.ts": {
			loadCondition: async () => null,
		},
		"../../src/script/views/builder/draft.ts": { BuilderDraft: emptyClass() },
		"../../src/script/views/builder/migrations.ts": {
			fieldKind: () => null,
			needsMigration: () => false,
			repairConditions: () => {},
		},
		"../../src/script/views/builder/panels/components.ts": {
			ComponentsPanel: emptyClass(),
		},
		"../../src/script/views/builder/panels/condition.ts": {
			ConditionPanel: emptyClass(),
		},
		"../../src/script/views/builder/panels/elementSettings.ts": {
			ElementSettings: emptyClass(),
		},
		"../../src/script/views/builder/panels/formSettings.ts": {
			FormSettings: emptyClass(),
		},
		"../../src/script/views/builder/panels/header.ts": {
			Header: emptyClass(),
		},
		"../../src/script/views/builder/panels/model.ts": {
			ModelElement,
			ModelPanel: emptyClass(),
		},
	});
}

test("test_table_creation_defaults_columns_for_unsaved_preview", async () => {
	const ModelElement = { table: (schema) => ({ id: schema.id }) };
	const { default: FormBuilder } = await loadBuilder({
		connectivity: { hidden: false, online: true },
		generateElementId: (type) => `${type}-1`,
		ModelElement,
	});
	const builder = { elements: new Map(), settings: { create: () => ({}) } };
	const schema = { type: "table" };
	const element = FormBuilder.prototype.createElement.call(builder, schema);
	assert.equal(schema.id, "table-1");
	assert.deepEqual(schema.columns, [], "defaults table columns");
	assert.equal(
		builder.elements.get(schema.id)?.schema,
		schema,
		"retains normalized schema",
	);
	assert.equal(element.id, schema.id, "renders normalized schema");
});

test("test_builder_sync_uses_shared_connectivity_without_orphaned_global_state", async (t) => {
	const search = { dataset: {} };
	const indicator = {
		dataset: {},
		setAttribute(name, value) {
			this[name] = value;
		},
	};
	const saveButton = {
		dataset: {},
		getAttribute(name) {
			return this[name] ?? null;
		},
		setAttribute(name, value) {
			this[name] = value;
		},
	};
	const connectivity = { hidden: false, online: true };
	replaceGlobal(t, "document", {
		hidden: false,
		querySelector: (selector) => (selector === "[lp-search]" ? search : null),
	});
	replaceGlobal(t, "window", {});
	const { default: FormBuilder } = await loadBuilder({
		connectivity,
		generateElementId: (type) => `${type}-1`,
		ModelElement: {},
	});
	const builder = {
		_independentDocuments: new Set(),
		flushIndependentDocuments: FormBuilder.prototype.flushIndependentDocuments,
		header: { saveButton },
		hidden: false,
		offline: FormBuilder.prototype.offline,
		offlineIndicator: indicator,
		online: true,
	};
	connectivity.online = false;
	await FormBuilder.prototype.sync.call(builder, { hidden: true });
	assert.deepEqual([builder.online, builder.hidden], [false, true]);
	assert.deepEqual(
		[
			indicator.dataset.visible,
			search.dataset.visible,
			saveButton.dataset.visible,
			saveButton["aria-disabled"],
		],
		["true", "false", "true", "true"],
		"enters offline state",
	);
	connectivity.online = true;
	await FormBuilder.prototype.sync.call(builder, { hidden: false });
	assert.deepEqual([builder.online, builder.hidden], [true, false]);
	assert.deepEqual(
		[
			indicator.dataset.visible,
			search.dataset.visible,
			saveButton.dataset.visible,
			saveButton["aria-disabled"],
		],
		["false", "true", "true", "false"],
		"recovers online state",
	);
	assert.ok(
		!Object.hasOwn(window, "__LP_OFFLINE__"),
		"does not publish orphaned global state",
	);
});

class TestNode {
	constructor(tagName) {
		this.tagName = tagName.toUpperCase();
		this.children = [];
		this.dataset = {};
		this.className = "";
		this.classList = {
			add: (...classes) => {
				this.className = `${this.className} ${classes.join(" ")}`.trim();
			},
		};
	}
	appendChild(child) {
		this.children.push(child);
		return child;
	}
	append(...children) {
		this.children.push(...children);
	}
}

test("test_builder_schema_lists_use_button_surfaces_and_centered_actions", async (t) => {
	const styles = {
		builder: {
			settings: {
				item: "builder-setting-item",
				open: "builder-setting-open",
				section: "",
				title: "",
				toggle: { container: "action-icon-button size-5", icon: "icon-xs" },
			},
		},
	};
	replaceGlobal(t, "document", {
		createElement: (tagName) => new TestNode(tagName),
		getElementById: () => new TestNode("div"),
	});
	const primitives = {
		toggle({ styles: toggleStyles, data }) {
			const button = new TestNode("button");
			button.className = toggleStyles.container;
			Object.assign(button.dataset, data);
			return button;
		},
		label({ tag = "label", role = "label", styles: labelStyles = {} }) {
			const outer = new TestNode(tag);
			outer.className = labelStyles.label || "";
			const inner = outer.appendChild(new TestNode("div"));
			inner.dataset.role = role;
			inner.className = labelStyles.container || "";
			return outer;
		},
	};
	const { ElementSettings } = await esmock.strict(
		"../../src/script/views/builder/panels/elementSettings.ts",
		{
			"../../src/script/elements/primitives.ts": { primitives },
			"../../src/script/generated/styles.mjs": { STYLES: styles },
			"../../src/script/shared/transitions.ts": {
				withTransition: (callback) => callback(),
			},
			"../../src/script/views/builder/config.ts": {
				CONFIG: {
					DEFAULT_SETTINGS: {
						conditional: ["visibility"],
						select: ["options"],
						table: ["columns"],
					},
					PRESENTATION_DEFAULTS: {},
				},
			},
		},
	);
	const settings = new ElementSettings({
		elements: new Map([["trigger", { schema: { title: "Approved" } }]]),
		savedField: () => null,
	});
	const conditionSection = settings.create({
		type: "conditional",
		visibility: [{ id: "trigger", checked: true }],
	})[0];
	const optionSection = settings.create({
		type: "select",
		options: [{ label: "First" }, { label: "Second" }],
	})[0];
	const columnSection = settings.create({
		type: "table",
		columns: [
			{ name: "Amount", input: "number" },
			{ name: "Notes", input: "text" },
		],
	})[0];
	const condition = conditionSection.children[1].children[0];
	const option = optionSection.children[1].children[0];
	const column = columnSection.children[1].children[0];
	for (const [name, row] of [
		["condition", condition],
		["option", option],
		["column", column],
	]) {
		const open = row.children[0];
		assert.equal(open.tagName, "BUTTON", `${name} editor uses button`);
		assert.equal(open.type, "button", `${name} editor cannot submit form`);
		assert.equal(
			open.className,
			styles.builder.settings.open,
			`${name} uses shared surface`,
		);
	}
	assert.equal(column.tagName, "LI", "table columns use semantic list items");
	const actions = [
		conditionSection.children[0].children[1],
		condition.children[1],
		...option.children[1].children,
		...column.children[1].children,
	];
	for (const action of actions) {
		assert.equal(
			action.type,
			"button",
			`${action.dataset.role} cannot submit form`,
		);
		const classes = action.className.split(/\s+/);
		assert.ok(
			classes.includes("action-icon-button"),
			`${action.dataset.role} has button geometry`,
		);
		assert.ok(
			classes.includes("size-5"),
			`${action.dataset.role} has centered size`,
		);
	}
});

test("test_restriction_save_submits_snapshot_and_releases_failed_submitter", async (t) => {
	const requests = [];
	let settle;
	class FormDataBoundary {
		constructor(form) {
			this.groups = [...form.groups];
		}
		*[Symbol.iterator]() {
			for (const group of this.groups) yield ["group-key", group];
		}
	}
	replaceGlobal(t, "FormData", FormDataBoundary);
	const { FormSettings } = await loadFormSettings({
		request: {
			put(route, data) {
				requests.push({ route, data });
				return new Promise((resolve) => {
					settle = resolve;
				});
			},
		},
	});
	const messages = [];
	const button = { disabled: false };
	const settings = {
		_destroyed: false,
		_restrictionPromise: null,
		restrictions: {
			dataset: { route: "/forms/example/restrictions" },
			groups: ["group-one"],
		},
		restrictionForm: {
			submitButton: button,
			submitting: () => messages.push("spinner"),
			success: () => messages.push("saved"),
			resetSubmitButton: () => messages.push("reset"),
			markUnsavedState: () => messages.push("unsaved"),
			showError: (error) => messages.push(error),
		},
	};
	const event = { preventDefault() {}, stopPropagation() {} };
	const save = () =>
		FormSettings.prototype._saveRestrictions.call(settings, event);
	const first = save();
	assert.equal(save(), first, "coalesces restriction saves");
	assert.equal(requests.length, 1);
	assert.equal(button.disabled, true);
	assert.equal(messages[0], "spinner");
	settings.restrictions.groups.push("group-two");
	assert.equal(requests[0].data.groups.length, 1, "submits captured snapshot");
	settle({ ok: false, error: "Queue unavailable" });
	await first;
	assert.equal(button.disabled, false);
	assert.equal(messages.at(-1), "Queue unavailable");
	const retry = save();
	assert.equal(requests.length, 2);
	assert.equal(
		requests[1].data.groups.length,
		2,
		"retry captures current groups",
	);
	settle({ ok: true });
	await retry;
	assert.equal(button.disabled, false);
	assert.equal(messages.at(-1), "saved");
	const pending = save();
	settings.restrictions.groups.push("group-three");
	settle({ ok: true });
	await pending;
	assert.equal(
		messages.at(-1),
		"unsaved",
		"does not mark changed snapshot saved",
	);
	assert.equal(button.disabled, false);
});

test("test_readonly_builder_skips_beforeunload_and_title_rename", async (t) => {
	const nameDisplay = {
		textContent: "Hive",
		dataset: { visible: "true" },
	};
	const nameInput = {
		value: "Hive",
		dataset: { visible: "false" },
		focused: false,
		selected: false,
		addEventListener() {},
		removeEventListener() {},
		focus() {
			this.focused = true;
		},
		select() {
			this.selected = true;
		},
	};
	const elementsById = {
		"builder-draft": null,
		"builder-conversions": null,
		"form-name-display": nameDisplay,
		"form-name-input": nameInput,
		"form-name-hidden": { value: "Hive" },
		"schema-form": null,
		notification: {
			dataset: {},
			textContent: "",
			setAttribute() {},
		},
		"preview-toggle": { dataset: {}, setAttribute() {} },
		"preview-panel": { dataset: {} },
	};
	replaceGlobal(t, "document", {
		hidden: false,
		getElementById: (id) => elementsById[id] ?? null,
		querySelector: (selector) => {
			if (selector === 'input[name="schema"]') return { value: "[]" };
			if (selector === "[data-saved]") return null;
			return null;
		},
	});
	replaceGlobal(t, "window", {});
	const { default: FormBuilder } = await loadBuilder({
		connectivity: { hidden: false, online: true },
		generateElementId: (type) => `${type}-1`,
		ModelElement: {},
	});
	const readonlyBuilder = new FormBuilder({
		dataset: { key: "form-key", readonly: "true" },
	});
	readonlyBuilder.draft = { dirty: true };

	let prevented = false;
	const readonlyEvent = {
		returnValue: undefined,
		preventDefault() {
			prevented = true;
		},
	};
	readonlyBuilder.beforeUnload(readonlyEvent);
	assert.equal(
		prevented,
		false,
		"read-only builder must not trigger beforeunload",
	);
	assert.equal(readonlyEvent.returnValue, undefined);

	// Editable builder (with saveButton and readonly != "true") still warns when dirty.
	const editableBuilder = new FormBuilder({
		dataset: { key: "form-key", readonly: "false" },
	});
	editableBuilder.header = { saveButton: {} };
	editableBuilder.draft = { dirty: true };
	let editablePrevented = false;
	const editableEvent = {
		returnValue: undefined,
		preventDefault() {
			editablePrevented = true;
		},
	};
	editableBuilder.beforeUnload(editableEvent);
	assert.equal(
		editablePrevented,
		true,
		"editable dirty builder triggers beforeunload",
	);
	assert.equal(editableEvent.returnValue, "");

	// Read-only Header.editFormName() is a no-op.
	const { Header } = await esmock.strict(
		"../../src/script/views/builder/panels/header.ts",
		{
			"../../src/script/forms/renderer.ts": { FormRenderer: emptyClass() },
			"../../src/script/shared/index.ts": {
				captureError() {},
				request: {},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: (fn) => fn(),
			},
		},
	);
	const header = new Header({ readOnly: true, pendingChange: null });
	header.editFormName();
	assert.equal(nameDisplay.dataset.visible, "true");
	assert.equal(nameInput.dataset.visible, "false");
	assert.equal(nameInput.focused, false);
	header.destroy();
});

test("test_builder_link_location_toggle_rebuilds_canvas_preview_in_both_directions", async (t) => {
	createBrowser(t, {
		html:
			'<div id="default-panel"></div>' +
			'<div id="model-panel"></div>' +
			'<div id="settings-panel"></div>',
	});
	const [{ ModelElement, ModelPanel }, { ElementSettings }] = await Promise.all(
		[
			import("../../src/script/views/builder/panels/model.ts"),
			import("../../src/script/views/builder/panels/elementSettings.ts"),
		],
	);

	const schema = {
		id: "link-1",
		type: "link",
		title: "Related Page",
		location: "out",
		visibility: [{ id: "flag", checked: true }],
	};
	const initialItem = ModelElement.link(schema);
	document.getElementById("model-panel").appendChild(initialItem);

	const element = { id: schema.id, schema, item: initialItem, settings: [] };
	let schemaUpdates = 0;
	const builder = {
		elements: new Map([[schema.id, element]]),
		selectedElement: element,
		formSettings: { visible: false },
		savedField: () => null,
		updateSchema() {
			schemaUpdates += 1;
		},
	};
	builder.model = new ModelPanel(builder);
	const settings = new ElementSettings(builder);
	settings.init();
	t.after(() => settings.destroy());

	builder.model.selectItem();
	settings.selectItem();

	assert.ok(element.item.querySelector("h3"), "external link starts with h3");
	assert.equal(
		element.item.querySelector("[data-role='field-preview-hint']")?.textContent,
		"External link",
	);
	assert.equal(element.item.querySelector("input[type='text']"), null);
	assert.ok(element.item.querySelector("[data-role='conditional-badge']"));

	const selectLocation = async (value) => {
		const radio = document.querySelector(
			`#settings-panel [data-setting='location'] input[value='${value}']`,
		);
		assert.ok(radio, `expected location radio for ${value}`);
		radio.checked = true;
		radio.dispatchEvent(new window.Event("change", { bubbles: true }));
		await nextTurn();
	};

	// Switching out -> in must replace the h3 + hint preview with the internal search input.
	await selectLocation("in");
	assert.equal(element.schema.location, "in");
	assert.equal(element.item.dataset.selected, "true");
	assert.equal(element.item.querySelector("h3"), null);
	assert.equal(
		element.item.querySelector("[data-role='field-preview-hint']"),
		null,
	);
	assert.ok(
		element.item.querySelector("input[type='text']"),
		"internal link preview renders disabled search input",
	);
	assert.ok(
		element.item.querySelector("[data-role='conditional-badge']"),
		"conditional badge survives out -> in rebuild",
	);

	// Switching in -> out must rebuild back to the h3 + External link hint preview.
	await selectLocation("out");
	assert.equal(element.schema.location, "out");
	assert.equal(element.item.dataset.selected, "true");
	assert.ok(
		element.item.querySelector("h3"),
		"external link preview restores h3 heading",
	);
	assert.equal(
		element.item.querySelector("[data-role='field-preview-hint']")?.textContent,
		"External link",
	);
	assert.equal(element.item.querySelector("input[type='text']"), null);
	assert.ok(
		element.item.querySelector("[data-role='conditional-badge']"),
		"conditional badge survives in -> out rebuild",
	);
	assert.equal(schemaUpdates, 2);
});

test("test_builder_element_settings_preserves_radio_kinds_empty_columns_and_list_mutations", async (t) => {
	createBrowser(t, { html: '<div id="settings-panel"></div>' });
	const { ElementSettings } = await import(
		"../../src/script/views/builder/panels/elementSettings.ts"
	);

	let schemaUpdates = 0;
	let modelUpdates = 0;
	const optionSchema = {
		id: "select-1",
		type: "select",
		title: "Priority",
		options: [
			{ value: "o1", label: "First" },
			{ value: "o2", label: "Second" },
		],
	};
	const selectedElement = {
		id: optionSchema.id,
		schema: optionSchema,
		item: document.createElement("div"),
		settings: [],
	};
	const builder = {
		elements: new Map([[optionSchema.id, selectedElement]]),
		selectedElement,
		formSettings: { visible: false },
		savedField: () => null,
		model: {
			updateItem() {
				modelUpdates += 1;
			},
		},
		updateSchema() {
			schemaUpdates += 1;
		},
	};
	const settings = new ElementSettings(builder);
	settings.init();
	t.after(() => settings.destroy());

	const inputSections = settings.create({
		id: "input-1",
		type: "input",
		input: "email",
	});
	const inputFieldset = inputSections
		.find((section) => section.dataset.setting === "input")
		?.querySelector("fieldset");
	assert.equal(inputFieldset?.dataset.kind, "base");

	const linkSections = settings.create({
		id: "link-1",
		type: "link",
		location: "in",
	});
	const linkFieldset = linkSections
		.find((section) => section.dataset.setting === "location")
		?.querySelector("fieldset");
	assert.equal(linkFieldset?.dataset.kind, "form");

	const emptyColumnsSection = settings
		.create({ id: "table-1", type: "table", columns: [] })
		.find((section) => section.dataset.setting === "columns");
	assert.equal(
		emptyColumnsSection?.querySelector("ul"),
		null,
		"empty table columns omit the list element",
	);

	const emptyOptionsSection = settings
		.create({ id: "select-empty", type: "select", options: [] })
		.find((section) => section.dataset.setting === "options");
	assert.ok(
		emptyOptionsSection?.querySelector("ul"),
		"empty options array still renders its list container",
	);

	settings.selectItem();
	const moveDown = document.querySelector(
		"#settings-panel [data-setting='options'] [data-index='0'] [data-role='moveDown']",
	);
	moveDown.click();
	await nextTurn();
	assert.deepEqual(
		optionSchema.options.map((opt) => opt.label),
		["Second", "First"],
		"moveDown reorders schema list items",
	);
	assert.equal(schemaUpdates, 1);
	assert.equal(modelUpdates, 1);

	const removeFirst = document.querySelector(
		"#settings-panel [data-setting='options'] [data-index='0'] [data-role='remove']",
	);
	removeFirst.click();
	await nextTurn();
	assert.deepEqual(
		optionSchema.options.map((opt) => opt.label),
		["First"],
		"remove deletes schema list item and rebuilds settings",
	);
	assert.equal(schemaUpdates, 2);
	assert.equal(modelUpdates, 2);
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

test("test_builder_show_condition_guards_errors_selection_races_and_tokens", async () => {
	const captured = [];
	const messages = [];
	let loadBehavior = async () => {
		throw new Error("chunk failed");
	};
	let transitionBehavior = async (callback) => callback();
	const { default: FormBuilder } = await esmock.strict(
		"../../src/script/views/builder/builder.ts",
		{
			"../../src/script/elements/combobox/search.ts": {
				SearchBox: emptyClass(),
			},
			"../../src/script/elements/entityMenu.ts": { EntityMenu: emptyClass() },
			"../../src/script/shared/directUpload.ts": { directUpload() {} },
			"../../src/script/shared/index.ts": {
				captureError: (error, _target, context) =>
					captured.push([error.message, context?.condition]),
				connectivity: { hidden: false, online: true },
				DeleteModal: emptyClass(),
				generateElementId: (type) => `${type}-1`,
				HelpModal: emptyClass(),
				OfflineModal: emptyClass(),
				request: {},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: (callback) => transitionBehavior(callback),
			},
			"../../src/script/views/builder/changeStatus.ts": {
				FormChangeStatus: emptyClass(),
			},
			"../../src/script/views/builder/conditions/loader.ts": {
				loadCondition: (builder, name) => loadBehavior(builder, name),
			},
			"../../src/script/views/builder/draft.ts": { BuilderDraft: emptyClass() },
			"../../src/script/views/builder/migrations.ts": {
				fieldKind: () => null,
				needsMigration: () => false,
				repairConditions: () => {},
			},
			"../../src/script/views/builder/panels/components.ts": {
				ComponentsPanel: emptyClass(),
			},
			"../../src/script/views/builder/panels/condition.ts": {
				ConditionPanel: emptyClass(),
			},
			"../../src/script/views/builder/panels/elementSettings.ts": {
				ElementSettings: emptyClass(),
			},
			"../../src/script/views/builder/panels/formSettings.ts": {
				FormSettings: emptyClass(),
			},
			"../../src/script/views/builder/panels/header.ts": {
				Header: emptyClass(),
			},
			"../../src/script/views/builder/panels/model.ts": {
				ModelElement: {},
				ModelPanel: emptyClass(),
			},
		},
	);

	const opened = [];
	const element = { schema: { id: "el-1", type: "input" } };
	const otherElement = { schema: { id: "el-2", type: "input" } };
	const builder = {
		_destroyed: false,
		elt: {},
		selectedElement: element,
		header: {
			message: (text, options) => messages.push([text, options?.persistent]),
		},
		conditions: {
			loading: false,
			_loadToken: null,
			open(condition) {
				opened.push(condition);
				this.loading = false;
				this._loadToken = null;
			},
		},
	};

	// 1. Rejected loadCondition resets loading and surfaces error cleanly.
	await FormBuilder.prototype.showCondition.call(builder, "visibility");
	assert.equal(builder.conditions.loading, false);
	assert.equal(builder.conditions._loadToken, null);
	assert.deepEqual(captured.at(-1), ["chunk failed", "visibility"]);
	assert.equal(messages.at(-1)?.[1], true);

	// 2. Rejected condition.init destroys and drops newly created condition.
	let destroyed = 0;
	const brokenCondition = {
		init: async () => {
			throw new Error("init failed");
		},
		destroy: () => {
			destroyed += 1;
		},
	};
	loadBehavior = async () => brokenCondition;
	await FormBuilder.prototype.showCondition.call(builder, "visibility");
	assert.equal(destroyed, 1);
	assert.equal(element.conditions.visibility, undefined);
	assert.equal(builder.conditions.loading, false);
	assert.deepEqual(captured.at(-1), ["init failed", "visibility"]);

	// 3. Selection change during loadCondition cleans up and does not open or report error.
	const messageCountBeforeRace = messages.length;
	let staleDestroyed = 0;
	loadBehavior = async () => {
		builder.selectedElement = otherElement;
		return {
			init: async () => {
				assert.fail("stale condition should not initialize");
			},
			destroy: () => {
				staleDestroyed += 1;
			},
		};
	};
	await FormBuilder.prototype.showCondition.call(builder, "visibility");
	assert.equal(staleDestroyed, 1);
	assert.equal(element.conditions.visibility, undefined);
	assert.equal(builder.conditions.loading, false);
	assert.equal(opened.length, 0);
	assert.equal(messages.length, messageCountBeforeRace);

	// 4. Early return inside withTransition cleans up newly created condition and unlocks.
	builder.selectedElement = element;
	let transitionDestroyed = 0;
	loadBehavior = async () => ({
		init: async () => {},
		destroy: () => {
			transitionDestroyed += 1;
		},
	});
	transitionBehavior = async (callback) => {
		builder.selectedElement = otherElement;
		callback();
	};
	await FormBuilder.prototype.showCondition.call(builder, "status");
	assert.equal(transitionDestroyed, 1);
	assert.equal(element.conditions.status, undefined);
	assert.equal(builder.conditions.loading, false);
	assert.equal(opened.length, 0);

	// 5. Stale load finally does not clear a newer token's loading flag.
	builder.selectedElement = element;
	transitionBehavior = async (callback) => callback();
	const pendingLoad = Promise.withResolvers();
	loadBehavior = () => pendingLoad.promise;
	const firstOpen = FormBuilder.prototype.showCondition.call(
		builder,
		"visibility",
	);
	const newerToken = Symbol("newer-load");
	builder.conditions._loadToken = newerToken;
	builder.conditions.loading = true;
	pendingLoad.reject(new Error("late failure"));
	await firstOpen;
	assert.equal(builder.conditions._loadToken, newerToken);
	assert.equal(builder.conditions.loading, true);

	// 6. Retry succeeds after clearing loading flag.
	builder.conditions._loadToken = null;
	builder.conditions.loading = false;
	const goodCondition = { init: async () => {}, destroy: () => {} };
	loadBehavior = async () => goodCondition;
	await FormBuilder.prototype.showCondition.call(builder, "visibility");
	assert.deepEqual(opened, [goodCondition]);
	assert.equal(builder.conditions.loading, false);
});
