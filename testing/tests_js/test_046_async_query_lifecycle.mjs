import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { QueryLifecycle } from "../../src/script/shared/queryLifecycle.ts";
import { BuilderDraft } from "../../src/script/views/builder/draft.ts";
import { createBrowser } from "../utility/js/environment.mjs";

function deferred() {
	let resolve;
	const promise = new Promise((done) => {
		resolve = done;
	});
	return { promise, resolve };
}

test("test_query_lifecycle_publishes_only_the_current_request", async () => {
	const lifecycle = new QueryLifecycle();
	const published = [];
	let live = "A";
	const firstA = deferred();
	let firstSignal;
	const first = lifecycle.run(
		"A",
		(token) => {
			firstSignal = token.signal;
			return firstA.promise;
		},
		(value) => published.push(value),
		{ getCurrentKey: () => live },
	);
	live = "B";
	const b = deferred();
	const second = lifecycle.run(
		"B",
		() => b.promise,
		(value) => published.push(value),
		{ getCurrentKey: () => live },
	);
	assert.equal(firstSignal.aborted, true);
	b.resolve("new-B");
	assert.equal(await second, true);
	firstA.resolve("old-A");
	assert.equal(await first, false);
	assert.deepEqual(published, ["new-B"]);

	live = "A";
	const oldA = deferred();
	const third = lifecycle.run(
		"A",
		() => oldA.promise,
		(value) => published.push(value),
		{ getCurrentKey: () => live },
	);
	live = "B";
	const middleB = deferred();
	const fourth = lifecycle.run(
		"B",
		() => middleB.promise,
		(value) => published.push(value),
		{ getCurrentKey: () => live },
	);
	live = "A";
	const newA = deferred();
	const fifth = lifecycle.run(
		"A",
		() => newA.promise,
		(value) => published.push(value),
		{ getCurrentKey: () => live },
	);
	oldA.resolve("repeated-old-A");
	middleB.resolve("middle-B");
	newA.resolve("repeated-new-A");
	assert.equal(await third, false);
	assert.equal(await fourth, false);
	assert.equal(await fifth, true);
	assert.deepEqual(published, ["new-B", "repeated-new-A"]);
});

test("test_query_lifecycle_invalidates_repeated_keys_and_destroyed_owners", async () => {
	let rejectLoader;
	const lifecycle = new QueryLifecycle();
	const pending = lifecycle.run(
		"active",
		() =>
			new Promise((_resolve, reject) => {
				rejectLoader = reject;
			}),
		() => {
			throw new Error("stale publisher ran");
		},
	);
	lifecycle.destroy();
	const abort = new Error("cancelled");
	abort.name = "AbortError";
	rejectLoader(abort);
	assert.equal(await pending, false);
	assert.equal(
		await lifecycle.run(
			"later",
			async () => 1,
			() => {},
		),
		false,
	);
});

test("test_query_lifecycle_propagates_current_loader_errors", async () => {
	const lifecycle = new QueryLifecycle();
	const expected = new Error("loader failed");
	await assert.rejects(
		lifecycle.run(
			"active",
			async () => {
				throw expected;
			},
			() => {},
		),
		(error) => error === expected,
	);
});

test("test_remote_combobox_invalidates_before_debounce_and_on_destroy", async () => {
	class ElementBoundary {
		constructor() {
			this.listeners = new Map();
			this.attributes = new Map();
			this.value = "A";
		}
		addEventListener(type, callback) {
			this.listeners.set(type, callback);
		}
		removeEventListener(type, callback) {
			if (this.listeners.get(type) === callback) this.listeners.delete(type);
		}
		setAttribute(name, value) {
			this.attributes.set(name, value);
		}
		removeAttribute(name) {
			this.attributes.delete(name);
		}
	}
	class Combobox {
		constructor(element) {
			this._destroyed = false;
			this.element = element;
			this.options = [];
			this.focusedIndex = -1;
			this.panelOpen = true;
			this.shows = 0;
		}
		init() {}
		hidePanel() {
			this.panelOpen = false;
			this.element.value = "";
		}
		showPanel() {
			this.shows += 1;
			return Promise.resolve(true);
		}
		destroy() {
			this._destroyed = true;
		}
	}
	const debounce = (callback) => {
		let pending = null;
		const delayed = (...args) => {
			pending = args;
		};
		delayed.fire = () => {
			const args = pending;
			pending = null;
			if (args) callback(...args);
		};
		delayed.cancel = () => {
			pending = null;
		};
		return delayed;
	};
	const { RemoteQueryCombobox } = await esmock.strict(
		"../../src/script/elements/combobox/remote.ts",
		{
			"../../src/script/shared/errors.ts": {
				captureError: (error) => {
					throw error;
				},
			},
			"../../src/script/shared/queryLifecycle.ts": { QueryLifecycle },
			"../../src/script/shared/utilities.ts": { debounce },
			"../../src/script/elements/combobox/combobox.ts": { Combobox },
		},
	);
	let inputs = 0;
	class TestBox extends RemoteQueryCombobox {
		_input() {
			inputs += 1;
		}
	}
	const element = new ElementBoundary();
	const box = new TestBox(element);
	box.init();
	assert.equal(element.attributes.get("aria-busy"), "false");
	let resolveRequest;
	let requestSignal;
	let publications = 0;
	const request = box.runQuery(
		"A",
		(token) => {
			requestSignal = token.signal;
			return new Promise((resolve) => {
				resolveRequest = resolve;
			});
		},
		() => {
			publications += 1;
		},
	);
	assert.equal(await box.showPanel(), false);
	assert.equal(box.shows, 0);
	assert.equal(element.attributes.get("aria-busy"), "true");
	element.value = "B";
	element.listeners.get("input")({ target: element });
	assert.equal(requestSignal.aborted, true);
	assert.equal(box.panelOpen, false);
	assert.equal(element.value, "B");
	assert.equal(inputs, 0);
	box.destroy();
	assert.equal(element.attributes.has("aria-busy"), false);
	box._debouncedInput.fire();
	assert.equal(inputs, 0);
	assert.equal(element.listeners.has("input"), false);
	resolveRequest("old-A");
	assert.equal(await request, false);
	assert.equal(publications, 0);
});

test("test_search_threshold_settles_stale_work_and_restores_recent_results", async () => {
	const calls = [];
	class RemoteQueryCombobox {
		constructor(element) {
			this.element = element;
			this.styles = {};
		}
		init() {}
		settleQueryInput(options = {}) {
			calls.push(["settle", options.clear === true]);
		}
		updatePanel(html) {
			calls.push(["update", html]);
		}
		showPanel() {
			calls.push(["show"]);
		}
	}
	class Results {
		create() {
			return "recent-results";
		}
	}
	const { SearchBox } = await esmock.strict(
		"../../src/script/elements/combobox/search.ts",
		{
			"../../src/script/generated/styles.mjs": {
				STYLES: { dropdown: { panel: "panel" } },
			},
			"../../src/script/shared/endpoints.ts": {
				ENDPOINTS: { search: { bar: "/l/search-bar", page: "/l/search-page" } },
			},
			"../../src/script/shared/request.ts": { request: {} },
			"../../src/script/elements/combobox/remote.ts": { RemoteQueryCombobox },
			"../../src/script/elements/combobox/results.ts": { Results },
		},
	);
	const box = new SearchBox({ value: "" });
	box._search = (query) => calls.push(["search", query]);
	box._input({ target: { value: "a" } });
	box._input({ target: { value: "" } });
	box._input({ target: { value: "ab" } });
	assert.deepEqual(calls, [
		["settle", true],
		["settle", false],
		["update", "recent-results"],
		["show"],
		["search", "ab"],
	]);
});

test("test_modal_owns_exact_node_and_rejects_late_attachment", async (t) => {
	createBrowser(t);
	const listeners = new Map();
	const add = document.addEventListener.bind(document);
	const remove = document.removeEventListener.bind(document);
	t.mock.method(document, "addEventListener", (type, callback, options) => {
		listeners.set(type, callback);
		add(type, callback, options);
	});
	t.mock.method(document, "removeEventListener", (type, callback, options) => {
		if (listeners.get(type) === callback) listeners.delete(type);
		remove(type, callback, options);
	});
	let resolveLoad;
	const { DeleteModal, Modal, OfflineModal } = await esmock.strict(
		"../../src/script/shared/modal.ts",
		{
			"../../src/script/generated/styles.mjs": {
				STYLES: {
					modal: { wrapper: "", content: "", header: "" },
					button: { close: "" },
				},
			},
			"../../src/script/shared/endpoints.ts": {
				ENDPOINTS: { delete: () => "", help: () => "" },
			},
			"../../src/script/shared/errors.ts": {
				captureError: (error) => {
					throw error;
				},
			},
			"../../src/script/shared/request.ts": {
				request: {
					get: () =>
						new Promise((resolve) => {
							resolveLoad = resolve;
						}),
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (callback) => {
					callback();
					return true;
				},
			},
		},
	);
	const first = document.createElement("dialog");
	first.id = "modal";
	const modalListeners = new Map();
	const addOnModal = first.addEventListener.bind(first);
	const removeOnModal = first.removeEventListener.bind(first);
	first.addEventListener = (type, callback, options) => {
		modalListeners.set(type, callback);
		addOnModal(type, callback, options);
	};
	first.removeEventListener = (type, callback, options) => {
		if (modalListeners.get(type) === callback) modalListeners.delete(type);
		removeOnModal(type, callback, options);
	};
	const modal = new Modal({}, null);
	assert.equal(await modal.attach(first), first);
	assert.equal(modal.modal, first);
	assert.equal(first.open, true);
	assert.equal(first.matches(":modal"), true);
	assert.equal(listeners.size, 0);
	assert.equal(modalListeners.size, 3);
	await modal.remove();
	assert.equal(first.open, false);
	assert.equal(first.isConnected, false);
	assert.equal(modal.modal, null);
	assert.equal(modalListeners.size, 0);
	const triggerListeners = new Set();
	const trigger = {
		addEventListener(type, callback) {
			if (type === "click") triggerListeners.add(callback);
		},
		removeEventListener(type, callback) {
			if (type === "click") triggerListeners.delete(callback);
		},
	};
	const offline = new OfflineModal({}, trigger);
	offline.enable();
	offline.enable();
	assert.equal(triggerListeners.size, 1);
	offline.disable();
	offline.disable();
	assert.equal(triggerListeners.size, 0);
	offline.enable();
	offline.destroy();
	offline.destroy();
	assert.equal(triggerListeners.size, 0);
	const late = document.createElement("dialog");
	late.id = "modal";
	const pending = new Modal({}, { disabled: false });
	const loading = pending.load("/late");
	pending.destroy();
	resolveLoad({ html: late });
	assert.equal(await loading, null);
	assert.equal(late.isConnected, false);
	assert.equal(pending.modal, null);

	// DeleteModal focuses the safe Cancel button instead of the destructive Delete button.
	const host = document.createElement("div");
	host.setAttribute("lp-entity", "");
	host.dataset.key = "task-1";
	const deleteTrigger = document.createElement("button");
	host.append(deleteTrigger);
	document.body.append(host);
	const deleteDialog = document.createElement("dialog");
	deleteDialog.id = "modal";
	deleteDialog.setAttribute("closedby", "any");
	deleteDialog.setAttribute("aria-labelledby", "modal-title");
	deleteDialog.innerHTML =
		'<div id="modal-content">' +
		'<h2 id="modal-title">Delete Task</h2>' +
		'<button type="button" lp-control="close">Cancel</button>' +
		'<button type="button" data-role="delete" data-route="/delete">Delete</button>' +
		"</div>";
	const deleteModal = new DeleteModal({}, deleteTrigger);
	const deleteInit = deleteModal.init();
	resolveLoad({ html: deleteDialog });
	await deleteInit;
	assert.equal(
		document.activeElement,
		deleteDialog.querySelector("[lp-control='close']"),
	);
	deleteModal.destroy();
	host.remove();
});

test("test_builder_destroys_owned_search_modal_and_panels_during_startup", async (t) => {
	createBrowser(t, {
		html: `
			<input name="schema" value="[]">
			<div data-role="offline"></div>
			<input lp-search>
			<section id="builder" data-key="form-key" data-schema="[]"></section>
		`,
	});
	let resolveSearch;
	const searchReady = new Promise((resolve) => {
		resolveSearch = resolve;
	});
	const destroyed = [];
	const panelClass = (name) =>
		class {
			constructor() {
				this.name = name;
				this.saveButton = {
					dataset: {},
					getAttribute: () => null,
					setAttribute() {},
				};
				this.nameHidden = { value: "Form" };
			}
			init() {}
			saved() {}
			unsaved() {}
			destroy() {
				destroyed.push(name);
			}
		};
	class SearchBox {
		constructor() {
			SearchBox.instance = this;
			this.destroyed = 0;
			this._destroyed = false;
		}
		init() {
			return searchReady;
		}
		destroy() {
			if (this._destroyed) return;
			this._destroyed = true;
			this.destroyed += 1;
		}
	}
	class OfflineModal {
		constructor() {
			OfflineModal.instance = this;
			this.destroyed = 0;
		}
		enable() {}
		destroy() {
			this.destroyed += 1;
		}
	}
	class EntityMenu {
		destroy() {
			destroyed.push("entity-menu");
		}
	}
	const ComponentsPanel = panelClass("components");
	const ConditionPanel = panelClass("conditions");
	const ElementSettings = panelClass("settings");
	const FormSettings = panelClass("form-settings");
	const Header = panelClass("header");
	const ModelPanel = panelClass("model");
	const documentListeners = new Map();
	const add = document.addEventListener.bind(document);
	const remove = document.removeEventListener.bind(document);
	t.mock.method(document, "addEventListener", (type, callback, options) => {
		documentListeners.set(type, callback);
		add(type, callback, options);
	});
	t.mock.method(document, "removeEventListener", (type, callback, options) => {
		if (documentListeners.get(type) === callback)
			documentListeners.delete(type);
		remove(type, callback, options);
	});
	const { default: FormBuilder } = await esmock.strict(
		"../../src/script/views/builder/builder.ts",
		{
			"../../src/script/elements/combobox/search.ts": { SearchBox },
			"../../src/script/elements/entityMenu.ts": { EntityMenu },
			"../../src/script/shared/directUpload.ts": { directUpload: {} },
			"../../src/script/shared/index.ts": {
				captureError: (error) => {
					throw error;
				},
				connectivity: { online: true, hidden: false },
				DeleteModal: class {},
				generateElementId: () => "generated",
				HelpModal: class {},
				OfflineModal,
				request: {},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (callback) => callback(),
			},
			"../../src/script/views/builder/changeStatus.ts": {
				FormChangeStatus: class {},
			},
			"../../src/script/views/builder/conditions/loader.ts": {
				loadCondition: async () => null,
			},
			"../../src/script/views/builder/draft.ts": { BuilderDraft },
			"../../src/script/views/builder/migrations.ts": {
				fieldKind: () => "",
				needsMigration: () => false,
				repairConditions: () => {},
			},
			"../../src/script/views/builder/panels/components.ts": {
				ComponentsPanel,
			},
			"../../src/script/views/builder/panels/condition.ts": { ConditionPanel },
			"../../src/script/views/builder/panels/elementSettings.ts": {
				ElementSettings,
			},
			"../../src/script/views/builder/panels/formSettings.ts": {
				FormSettings,
			},
			"../../src/script/views/builder/panels/header.ts": { Header },
			"../../src/script/views/builder/panels/model.ts": {
				ModelElement: {},
				ModelPanel,
			},
		},
	);
	const builder = new FormBuilder(document.querySelector("#builder"));
	await builder.init();
	assert.equal(builder.SearchBox, SearchBox.instance);
	assert.equal(documentListeners.has("click"), true);
	builder.destroy();
	resolveSearch();
	await builder._searchPromise;
	assert.equal(SearchBox.instance.destroyed, 1);
	assert.equal(OfflineModal.instance.destroyed, 1);
	assert.deepEqual(
		destroyed.sort(),
		[
			"components",
			"conditions",
			"entity-menu",
			"form-settings",
			"header",
			"model",
			"settings",
		].sort(),
	);
	assert.equal(documentListeners.has("click"), false);
	assert.equal(builder.SearchBox, null);
});

test("test_delete_modal_binds_confirm_listener_before_mount", async (t) => {
	createBrowser(t);
	const deleteRoutes = [];
	let finishTransition;
	const { DeleteModal } = await esmock.strict(
		"../../src/script/shared/modal.ts",
		{
			"../../src/script/generated/styles.mjs": {
				STYLES: {
					modal: { wrapper: "", content: "", header: "" },
					button: { close: "" },
				},
			},
			"../../src/script/shared/endpoints.ts": {
				ENDPOINTS: { delete: (key) => `/l/delete/${key}`, help: () => "" },
			},
			"../../src/script/shared/errors.ts": {
				captureError: (error) => {
					throw error;
				},
			},
			"../../src/script/shared/request.ts": {
				request: {
					get: async () => {
						const modal = document.createElement("dialog");
						modal.id = "modal";
						modal.innerHTML =
							'<div id="modal-content">' +
							'<button type="button" lp-control="close">Cancel</button>' +
							'<button type="button" data-role="delete" data-route="/pages/page-1/delete">' +
							'<span id="spinner" data-visible="false"></span>Delete</button>' +
							"</div>";
						return { ok: true, html: modal };
					},
					delete: async (route) => {
						deleteRoutes.push(route);
						return { ok: true };
					},
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: (callback) => {
					callback();
					return new Promise((resolve) => {
						finishTransition = () => resolve(true);
					});
				},
			},
		},
	);

	const host = document.createElement("div");
	host.setAttribute("lp-entity", "");
	host.dataset.key = "page-1";
	const trigger = document.createElement("button");
	host.append(trigger);
	document.body.append(host);

	const modal = new DeleteModal({}, trigger);
	const initPromise = modal.init();
	await new Promise((resolve) => setTimeout(resolve, 0));

	const confirm = document.querySelector("#modal [data-role='delete']");
	assert.ok(confirm);
	confirm.click();
	assert.deepEqual(deleteRoutes, ["/pages/page-1/delete"]);

	finishTransition();
	await initPromise;
	finishTransition?.();
	modal.destroy();
	host.remove();
});

test("test_offline_and_revision_modals_expose_dialog_aria_semantics", async (t) => {
	createBrowser(t);
	const { OfflineModal } = await esmock.strict(
		"../../src/script/shared/modal.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: (callback) => {
					callback();
					return Promise.resolve(true);
				},
			},
		},
	);

	const trigger = document.createElement("button");
	trigger.type = "button";
	trigger.dataset.role = "offline";
	document.body.append(trigger);

	const offline = new OfflineModal({ online: false }, trigger);
	await offline.attach();
	const dialog = document.querySelector("dialog#modal");
	assert.ok(dialog instanceof HTMLDialogElement);
	assert.equal(dialog.open, true);
	assert.equal(dialog.matches(":modal"), true);
	assert.equal(dialog.getAttribute("closedby"), "any");
	assert.equal(dialog.getAttribute("role"), null);
	assert.equal(dialog.getAttribute("aria-modal"), null);
	assert.equal(dialog.getAttribute("aria-labelledby"), "modal-title");
	assert.equal(
		dialog.querySelector("#modal-title")?.textContent,
		"Offline & Sync",
	);
	assert.equal(
		dialog.querySelector("button[lp-control='close']")?.getAttribute("type"),
		"button",
	);
	assert.match(dialog.textContent, /saved locally and sync when you reconnect/);
	assert.doesNotMatch(
		dialog.textContent,
		/documents and forms will be in read-only mode/,
	);
	offline.destroy();
	trigger.remove();

	const { WholeFormRevisionModal } = await esmock.strict(
		"../../src/script/forms/revisions/modals.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: (callback) => {
					callback();
					return Promise.resolve(true);
				},
			},
		},
	);
	const marker = document.createElement("div");
	marker.innerHTML =
		'<button type="button" data-role="edited-reset">Review</button>';
	document.body.append(marker);
	const revisionModal = new WholeFormRevisionModal(
		{ view: { kind: "page" }, resolveRevision: async () => {} },
		marker,
		{ kind: "page" },
	);
	await revisionModal.init();
	const revDialog = document.querySelector("dialog#modal");
	assert.ok(revDialog instanceof HTMLDialogElement);
	assert.equal(revDialog.open, true);
	assert.equal(revDialog.matches(":modal"), true);
	assert.equal(revDialog.getAttribute("closedby"), "any");
	assert.equal(revDialog.getAttribute("role"), null);
	assert.equal(revDialog.getAttribute("aria-modal"), null);
	assert.equal(revDialog.getAttribute("aria-labelledby"), "modal-title");
	assert.equal(
		revDialog.querySelector("#modal-title")?.textContent,
		"Choose form version",
	);
	revisionModal.destroy();
	marker.remove();
});

test("test_delete_modal_locks_dismissal_in_flight_and_surfaces_inline_errors", async (t) => {
	createBrowser(t);
	let pendingDelete = null;
	const capturedErrors = [];
	const requestOptions = [];
	const { DeleteModal } = await esmock.strict(
		"../../src/script/shared/modal.ts",
		{
			"../../src/script/shared/errors.ts": {
				captureError: (error) => capturedErrors.push(error),
			},
			"../../src/script/shared/request.ts": {
				request: {
					get: async () => {
						const doc = new DOMParser().parseFromString(
							'<dialog id="modal"><div id="modal-content">' +
								'<section><div><p data-role="delete-error" role="alert" hidden></p>' +
								'<p data-role="delete-status" role="status" hidden></p></div></section>' +
								'<button type="button" lp-control="close">Cancel</button>' +
								'<button type="button" data-role="delete" data-route="/categories/cat-1">' +
								'<span id="spinner" data-visible="false"></span>Delete</button>' +
								"</div></dialog>",
							"text/html",
						);
						return { ok: true, html: doc };
					},
					delete: async (_route, _data, options) => {
						requestOptions.push(options);
						return await new Promise((resolve) => {
							pendingDelete = resolve;
						});
					},
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: (callback) => {
					callback();
					return Promise.resolve(true);
				},
			},
		},
	);

	const host = document.createElement("div");
	host.setAttribute("lp-entity", "");
	host.dataset.key = "cat-1";
	const trigger = document.createElement("button");
	host.append(trigger);
	document.body.append(host);

	const modal = new DeleteModal({}, trigger);
	await modal.init();
	const dialog = document.querySelector("dialog#modal");
	const closeBtn = dialog.querySelector("button[lp-control='close']");
	const confirmBtn = dialog.querySelector("button[data-role='delete']");
	const errorEl = dialog.querySelector("[data-role='delete-error']");
	assert.equal(dialog.getAttribute("closedby"), "any");

	const deletePromise = modal.delete();
	assert.equal(confirmBtn.disabled, true);
	assert.equal(closeBtn.disabled, true);
	assert.equal(dialog.getAttribute("closedby"), "none");
	assert.equal(dialog.getAttribute("aria-busy"), "true");

	// Escape/cancel event is blocked while deletion is in flight.
	const cancelEvent = new window.Event("cancel", { cancelable: true });
	dialog.dispatchEvent(cancelEvent);
	assert.equal(cancelEvent.defaultPrevented, true);
	assert.equal(dialog.isConnected, true);

	// Failed response unlocks dismissal, keeps modal open, and renders inline error.
	pendingDelete({ ok: false, error: "Category is busy." });
	await deletePromise;

	assert.equal(requestOptions[0]?.replaceErrorPage, false);
	assert.equal(dialog.isConnected, true);
	assert.equal(dialog.getAttribute("closedby"), "any");
	assert.equal(dialog.getAttribute("aria-busy"), null);
	assert.equal(closeBtn.disabled, false);
	assert.equal(confirmBtn.disabled, false);
	assert.equal(errorEl.hidden, false);
	assert.equal(errorEl.textContent, "Category is busy.");
	assert.equal(capturedErrors.length, 0);

	modal.destroy();
	host.remove();
});
