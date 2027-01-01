import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { incompatibleSchema } from "../../src/script/forms/representation.ts";

const areEqual = (left, right) =>
	JSON.stringify(left) === JSON.stringify(right);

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

async function loadEditOwners({
	request = {},
	withTransition = async (callback) => callback(),
	captureError = (error) => {
		throw error;
	},
} = {}) {
	const { EditReconciler } = await esmock.strict(
		"../../src/script/forms/revisions/reconciler.ts",
		{
			"../../src/script/shared/errors.ts": {
				captureError,
			},
			"../../src/script/shared/request.ts": { request },
			"../../src/script/shared/transitions.ts": { withTransition },
			"../../src/script/shared/utilities.ts": { areEqual },
			"../../src/script/forms/representation.ts": { incompatibleSchema },
			"../../src/script/forms/revisions/modals.ts": {
				FormRevisionModal: class {},
				WholeFormRevisionModal: class {},
			},
		},
	);
	const { EditWatcher } = await esmock.strict(
		"../../src/script/forms/revisions/watcher.ts",
		{
			"../../src/script/shared/errors.ts": {
				captureError,
			},
			"../../src/script/forms/revisions/reconciler.ts": { EditReconciler },
		},
	);
	return { EditReconciler, EditWatcher };
}

test("test_base_form_tracks_unsaved_state_without_sync", async () => {
	const listeners = new Map();
	const target = {
		addEventListener(type, listener) {
			listeners.set(type, listener);
		},
		removeEventListener(type) {
			listeners.delete(type);
		},
		hasAttribute: () => false,
		querySelector: () => null,
	};
	const widget = {
		target,
		submitButton: { disabled: false },
		readonly: false,
		schema: [],
		submission: {},
		messages: { submit: "Save", submitting: "Saving", submitted: "Saved" },
		unsavedState: false,
	};
	const { FormController } = await esmock.strict(
		"../../src/script/forms/controller.ts",
		{
			"../../src/script/elements/primitives.ts": {
				primitives: { error: () => ({}) },
			},
			"../../src/script/shared/icons.ts": { createIcon: () => ({}) },
			"../../src/script/shared/transitions.ts": {
				withTransition: (callback) => callback(),
			},
			"../../src/script/shared/utilities.ts": { showBriefly() {} },
			"../../src/script/forms/controls/loader.ts": {
				initFormControls: async () => [],
			},
			"../../src/script/forms/renderer.ts": { FormRenderer: class {} },
		},
	);
	const form = new FormController(widget);
	form.setSubmitButton = (state) => {
		form.lastState = state;
	};
	form.hideError = () => {};
	form._initUnsavedState();
	assert.equal(listeners.has("input"), true);
	assert.equal(listeners.has("change"), true);
	listeners.get("input")({
		target: { disabled: false, matches: () => true },
	});
	assert.equal(widget.unsavedState, true);
	assert.equal(form.lastState.icon, "builder.unsaved");
	form.success();
	assert.equal(widget.unsavedState, false);
	listeners.get("change")({
		target: { disabled: false, matches: () => true },
	});
	listeners.get("reset")();
	await Promise.resolve();
	assert.equal(widget.unsavedState, false);
});

test("test_form_revision_snapshot_is_canonical_and_memory_only", async () => {
	class FakeFormData {
		constructor(entries = []) {
			this.values = entries;
		}
		entries() {
			return this.values[Symbol.iterator]();
		}
	}
	const target = {
		cloneNode() {
			return this;
		},
		getAttribute: () => null,
		setAttribute() {},
	};
	const { FormWidget } = await esmock.strict(
		"../../src/script/widgets/base/formWidget.ts",
		{
			"../../src/script/forms/controller.ts": { FormController: class {} },
			"../../src/script/forms/migrationNotice.ts": {
				installMigrationNotice() {},
			},
			"../../src/script/forms/representation.ts": {
				compatibleField: () => true,
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (callback) => callback(),
			},
		},
	);
	const widget = new FormWidget({ target });
	Object.defineProperty(widget, "formData", {
		configurable: true,
		get: () =>
			new FakeFormData([
				["category", "second"],
				["name", "Example"],
				["category", "first"],
			]),
	});
	const first = widget.revisionSnapshot();
	Object.defineProperty(widget, "formData", {
		configurable: true,
		get: () =>
			new FakeFormData([
				["category", "first"],
				["category", "second"],
				["name", "Example"],
			]),
	});
	const second = widget.revisionSnapshot();
	assert.equal(first, second);
	widget.commitRevisionBaseline();
	assert.equal(widget.revisionBaseline, second);
	assert.equal(Boolean(target.dataset?.revisionFingerprint), false);
});

test("test_edit_watcher_compares_and_resets_each_form_independently", async (t) => {
	const events = [];
	const focusedElement = {};
	const anchor = {
		dataset: {
			key: "entity-key",
			fingerprint: "old",
			modified: "2026-07-22T10:00:00+00:00",
		},
	};
	const makeMarker = (route, widget) => {
		const button = { disabled: false, textContent: "Reset form" };
		const message = { textContent: "This form changed elsewhere." };
		const form = { dataset: { widget: widget.name }, _lp_widget: widget };
		const marker = {
			dataset: { visible: "false", editedRoute: route },
			querySelector(selector) {
				return selector === "[data-role='edited-message']" ? message : button;
			},
			closest(selector) {
				if (selector === "[lp-entity]") return anchor;
				if (selector === "form[data-widget]") return form;
				return null;
			},
		};
		button.closest = (selector) =>
			selector === "[lp-edited-marker]" ? marker : null;
		widget.target = {
			querySelector: () => marker,
			contains: (element) =>
				widget.focused === true && element === focusedElement,
		};
		return { marker, button };
	};
	const widget = (name, snapshot) => ({
		name,
		revisionBaseline: name === "FormA" ? "same" : "old",
		revisionSnapshot: () => snapshot,
		canApplyRevision: () => true,
		extractRemoteSnapshot: (response) => response.remote,
		projectLocalSnapshot: (_response, local) => local.response.remote,
		buildLocalRevision: (response) => ({
			response: { ...response, remote: name === "FormA" ? "local-a" : "old" },
		}),
		commitRevisionBaseline() {
			events.push({ type: `commit-${name.at(-1).toLowerCase()}` });
		},
		async applyRevision(response) {
			events.push({ type: `apply-${name.at(-1).toLowerCase()}`, response });
		},
	});
	const widgetA = widget("FormA", "local-dirty");
	const widgetB = Object.assign(widget("FormB", "old"), { unsavedState: true });
	const widgetC = Object.assign(widget("FormC", "old"), { focused: true });
	widgetA.component = { active: null, visible: false };
	widgetA.visible = false;
	for (const current of [widgetB, widgetC]) {
		current.component = { active: current, visible: true };
		current.visible = true;
	}
	const { marker: markerA } = makeMarker("/form-a", widgetA);
	const { marker: markerB, button: buttonB } = makeMarker("/form-b", widgetB);
	const { marker: markerC } = makeMarker("/form-c", widgetC);
	const markers = [markerA, markerB, markerC];
	const pollSubscriptions = new Map();
	const pollTriggers = [];
	const view = {
		key: "root-key",
		online: true,
		hidden: false,
		elt: {
			dataset: anchor.dataset,
			addEventListener() {},
			removeEventListener() {},
			querySelectorAll: (selector) =>
				selector === "[lp-edited-marker]" ? markers : [],
		},
		addFlash(marker) {
			events.push({ type: "flash", marker });
		},
		PollingCoordinator: {
			subscribe(descriptor, hooks) {
				pollSubscriptions.set(descriptor.id, { descriptor, hooks });
				return () => pollSubscriptions.delete(descriptor.id);
			},
			acknowledge(id, revision) {
				const subscription = pollSubscriptions.get(id);
				if (subscription) subscription.descriptor.revision = revision;
			},
			async trigger(ids) {
				pollTriggers.push(ids);
				for (const id of ids) {
					const subscription = pollSubscriptions.get(id);
					if (!subscription) continue;
					await subscription.hooks.onResult(
						subscription.descriptor.type === "entity"
							? {
									status: "changed",
									revision: "new",
									payload: {
										fingerprint: "new",
										modified: "2026-07-22T11:00:00+00:00",
									},
								}
							: { status: "unchanged", revision: "unlocked" },
					);
				}
				return [];
			},
		},
	};
	replaceGlobal(t, "document", { activeElement: focusedElement });
	replaceGlobal(t, "window", {
		addEventListener() {},
		removeEventListener() {},
		location: {
			reload() {
				events.push({ type: "reload" });
			},
		},
	});
	const request = {
		async get(url, _params, options) {
			events.push({ type: "form-request", url, options });
			return { ok: true, remote: url === "/form-a" ? "same" : "new" };
		},
	};
	const { EditWatcher } = await loadEditOwners({
		request,
		withTransition(callback) {
			events.push({ type: "transition" });
			return callback();
		},
	});
	const watcher = new EditWatcher(view);
	await watcher.check();
	assert.equal(pollSubscriptions.size, 2);
	assert.equal(pollTriggers[0].length, 2);
	assert.equal(markerA.dataset.visible, "false");
	assert.equal(
		events.some(({ type }) => type === "apply-a"),
		false,
	);
	assert.equal(markerB.dataset.visible, "true");
	assert.equal(markerC.dataset.visible, "true");
	assert.equal(
		events.some(({ type }) => type === "apply-c"),
		false,
	);
	assert.equal(anchor.dataset.fingerprint, "new");
	const probes = events.filter(({ type }) => type === "form-request");
	assert.equal(probes.length, 2);
	assert.equal(
		probes.some(({ url }) => url === "/form-a"),
		false,
	);
	assert.equal(
		probes.some(({ options }) => options.acknowledgeEntities !== false),
		false,
	);
	assert.equal(
		events.some(({ type }) => type === "reload"),
		false,
	);

	widgetA.component.active = widgetA;
	widgetA.component.visible = true;
	widgetA.visible = true;
	await watcher.reconcileSubscriptions();
	assert.equal(
		events.filter(
			({ type, url }) => type === "form-request" && url === "/form-a",
		).length,
		1,
	);
	assert.equal(markerA.dataset.visible, "false");
	assert.equal(
		events.some(({ type }) => type === "apply-a"),
		false,
	);

	const probesBefore = events.filter(
		({ type }) => type === "form-request",
	).length;
	const scheduled = t.mock.method(globalThis, "setTimeout", () => 0);
	watcher.acknowledge({ key: "entity-key", fingerprint: "new" });
	assert.equal(
		scheduled.mock.callCount(),
		0,
		"Unchanged local acknowledgement scheduled revalidation",
	);
	watcher.acknowledge({ key: "entity-key", fingerprint: "acknowledged" });
	assert.equal(
		scheduled.mock.callCount(),
		0,
		"Local acknowledgement scheduled revalidation",
	);
	scheduled.mock.restore();
	assert.equal(anchor.dataset.fingerprint, "acknowledged");
	assert.equal(markerB.dataset.visible, "true");
	assert.equal(
		events.filter(({ type }) => type === "form-request").length,
		probesBefore,
	);
	markers.splice(0);
	watcher.acknowledge({ key: "root-key", fingerprint: "newer" });
	assert.equal(view.elt.dataset.fingerprint, "newer");

	watcher._reconciler._state(markerB).mode = "reset";
	await watcher._click({ target: { closest: () => buttonB } });
	assert.equal(
		events.some(({ type }) => type === "apply-b"),
		true,
	);
	assert.equal(
		events.some(({ type }) => type === "reload"),
		false,
	);
	watcher._reconciler._state(markerB).mode = "reload";
	await watcher._click({ target: { closest: () => buttonB } });
	assert.equal(events.filter(({ type }) => type === "reload").length, 1);
	const triggersBefore = pollTriggers.length;
	markers.push(markerA, markerB, markerC);
	await watcher.check();
	assert.equal(pollTriggers.length, triggersBefore + 1);
});

test("test_edit_watcher_coalesces_overlapping_revision_probes", async (t) => {
	const requests = [];
	const applications = [];
	const anchor = {
		dataset: {
			key: "entity-key",
			fingerprint: "old",
			modified: "2026-07-22T10:00:00+00:00",
		},
	};
	const button = { textContent: "", disabled: false };
	const message = { textContent: "" };
	const widget = {
		name: "FormA",
		visible: false,
		unsavedState: false,
		form: { _queued: false },
		revisionBaseline: "old",
		canApplyRevision: () => true,
		extractRemoteSnapshot: (response) => response.snapshot,
		projectLocalSnapshot: (_response, local) => local.response.snapshot,
		revisionSnapshot: () => "old",
		buildLocalRevision: (response) => ({
			response: { ...response, snapshot: "old" },
		}),
		commitRevisionBaseline() {},
		async applyRevision(response) {
			applications.push(response);
		},
	};
	widget.component = { active: null };
	const form = { dataset: { widget: "FormA" }, _lp_widget: widget };
	const marker = {
		isConnected: true,
		dataset: { visible: "false", editedRoute: "/form-a" },
		querySelector: (selector) =>
			selector === "[data-role='edited-message']" ? message : button,
		closest(selector) {
			if (selector === "[lp-entity]") return anchor;
			if (selector === "form[data-widget]") return form;
			return null;
		},
	};
	widget.target = { querySelector: () => marker, contains: () => false };
	replaceGlobal(t, "document", { activeElement: null });
	replaceGlobal(t, "window", {
		addEventListener() {},
		removeEventListener() {},
	});
	const request = {
		get(url, _params, options) {
			return new Promise((resolve) => requests.push({ url, options, resolve }));
		},
	};
	const { EditWatcher } = await loadEditOwners({
		request,
	});
	const watcher = new EditWatcher({
		addFlash() {},
		components: {},
		elt: { addEventListener() {}, querySelectorAll: () => [] },
	});
	const first = watcher._reconciler.probe(
		marker,
		"fingerprint-one",
		"2026-07-22T11:00:00+00:00",
	);
	const duplicate = watcher._reconciler.probe(
		marker,
		"fingerprint-one",
		"2026-07-22T11:00:00+00:00",
	);
	const followup = watcher._reconciler.probe(
		marker,
		"fingerprint-two",
		"2026-07-22T12:00:00+00:00",
	);
	assert.equal(requests.length, 1);
	requests[0].resolve({ ok: true, snapshot: "saved-one" });
	while (requests.length < 2) {
		await new Promise((resolve) => setImmediate(resolve));
	}
	requests[1].resolve({ ok: true, unchanged: true });
	await Promise.all([first, duplicate, followup]);
	assert.equal(requests.length, 2);
	assert.equal(
		requests.some(({ options }) => options.acknowledgeEntities !== false),
		false,
	);
	assert.equal(applications.length, 1);
	assert.equal(applications[0].snapshot, "saved-one");
	assert.equal(
		watcher._markerRevisions.get(marker)?.fingerprint,
		"fingerprint-two",
	);
});

test("test_conflict_preview_failure_offers_reload_without_losing_draft", async () => {
	const errors = [];
	const { EditReconciler } = await loadEditOwners({
		captureError(error) {
			errors.push(error.message);
		},
	});
	const button = { dataset: {}, textContent: "", hidden: true };
	const message = { textContent: "" };
	const marker = {
		dataset: { visible: "false" },
		querySelector(selector) {
			return selector === "[data-role='edited-reset']" ? button : message;
		},
		closest(selector) {
			return selector === "[lp-entity]"
				? { dataset: { fingerprint: "old", modified: "before" } }
				: null;
		},
	};
	const widget = {
		key: "task-key",
		target: { querySelector: () => marker },
		revisionBaseline: "local draft",
		schema: [],
		submission: {},
		canApplyRevision: () => true,
		extractRemoteSnapshot() {
			throw new TypeError("Malformed replacement HTML");
		},
		_offlineConflict: { record: { id: "queued" } },
	};
	const reconciler = new EditReconciler({});
	assert.equal(
		await reconciler.stageConflict(widget, {
			response: { conflict: true, schema: [], submission: {} },
		}),
		false,
	);
	assert.equal(marker.dataset.visible, "true");
	assert.equal(button.textContent, "Reload page");
	assert.equal(button.hidden, false);
	assert.deepEqual(errors, ["Malformed replacement HTML"]);
	assert.equal(widget._offlineConflict.record.id, "queued");
	assert.equal(reconciler._state(marker).conflictPromise, null);
});

test("test_metadata_only_revision_preserves_clean_and_dirty_forms", async (t) => {
	replaceGlobal(t, "document", { activeElement: null });
	const { EditReconciler } = await loadEditOwners();
	for (const dirty of [false, true]) {
		for (const schema of [[], [{ id: "title" }]]) {
			let replacements = 0;
			const marker = {
				dataset: { visible: "true" },
				querySelector: () => null,
				closest: () => ({
					dataset: { fingerprint: "old", modified: "before" },
				}),
			};
			const widget = {
				schema,
				submission: { title: "saved" },
				revisionBaseline: "saved",
				canApplyRevision: () => true,
				extractRemoteSnapshot: (response) => response.snapshot,
				projectLocalSnapshot: (_response, local) => local.response.snapshot,
				revisionSnapshot: () => (dirty ? "draft" : "saved"),
				buildLocalRevision: (response) => ({
					response: { ...response, snapshot: "draft" },
				}),
				async applyRevision() {
					replacements += 1;
				},
				unsavedState: dirty,
				visible: true,
				form: schema.length ? { renderer: {} } : {},
				target: { contains: () => true },
			};
			widget.component = { active: widget };
			const reconciler = new EditReconciler({ addFlash() {} });
			await reconciler._stageRevision(
				marker,
				widget,
				{ schema, submission: { title: "saved" }, snapshot: "saved" },
				{ fingerprint: "image-updated", modified: "after" },
			);
			assert.equal(replacements, 0, "Metadata-only update replaced the form");
			assert.equal(marker.dataset.visible, "false");
			assert.equal(widget.unsavedState, dirty);
			assert.equal(widget.revisionSnapshot(), dirty ? "draft" : "saved");
			await reconciler._stageRevision(
				marker,
				widget,
				{ schema, submission: { title: "remote" }, snapshot: "remote" },
				{ fingerprint: "concurrent-edit", modified: "later" },
			);
			assert.equal(replacements, 0, "Concurrent edit replaced an active form");
			assert.equal(marker.dataset.visible, "true");
		}
	}
});

test("test_reloaded_saved_form_does_not_cancel_different_queued_answers", async (t) => {
	replaceGlobal(t, "document", { activeElement: null });
	const { EditReconciler } = await loadEditOwners();
	const button = { textContent: "", hidden: false };
	const message = { textContent: "" };
	const marker = {
		dataset: { visible: "false" },
		querySelector(selector) {
			return selector === "[data-role='edited-reset']" ? button : message;
		},
		closest() {
			return { dataset: { fingerprint: "before", modified: "before" } };
		},
	};
	const schema = [{ id: "summary", type: "input" }];
	const record = {
		id: "update:task:one",
		target_key: "one",
		fingerprint: "before",
		modified: "before",
		renderer_submission: { summary: "QUEUED A" },
	};
	let receivedRecord = null;
	let cancelled = false;
	const widget = {
		key: "one",
		schema,
		submission: { summary: "SAVED B" },
		revisionBaseline: "saved",
		revisionSnapshot: () => "saved",
		canApplyRevision: () => true,
		extractRemoteSnapshot: (response) => response.snapshot,
		projectLocalSnapshot: (_response, local) => local.response.snapshot,
		buildLocalRevision(response, state) {
			receivedRecord = state;
			return {
				response: {
					...response,
					snapshot: "queued",
					submission: state.renderer_submission,
				},
			};
		},
		form: { renderer: {} },
		target: { contains: () => false },
	};
	widget.component = { active: widget };
	const reconciler = new EditReconciler({
		addFlash() {},
		offlineQueue: {
			async cancel() {
				cancelled = true;
			},
		},
	});
	await reconciler._stageRevision(
		marker,
		widget,
		{
			schema,
			submission: { summary: "SAVED B" },
			snapshot: "saved",
		},
		{ fingerprint: "after", modified: "after", record },
	);
	assert.equal(receivedRecord, record);
	assert.equal(cancelled, false);
	assert.equal(marker.dataset.visible, "true");
	assert.equal(button.textContent, "Review values");
	assert.equal(reconciler._state(marker).record, record);
});

test("test_edit_reconciler_serializes_resolution_and_guards_destroy_and_stale_conflicts", async (t) => {
	replaceGlobal(t, "document", { activeElement: null });
	const makeMarkerAndWidget = (route = "/form-x") => {
		const button = {
			textContent: "Review values",
			disabled: false,
			isConnected: true,
			removeAttribute() {},
			setAttribute() {},
		};
		const message = { textContent: "" };
		const marker = {
			isConnected: true,
			dataset: { visible: "true", editedRoute: route },
			querySelector(selector) {
				return selector === "[data-role='edited-reset']" ? button : message;
			},
			closest() {
				return null;
			},
		};
		const widget = {
			key: "form-x",
			schema: [{ id: "summary", type: "input" }],
			submission: { summary: "local" },
			revisionBaseline: "local",
			revisionSnapshot: () => "local",
			canApplyRevision: () => true,
			extractRemoteSnapshot: (response) => response.snapshot,
			projectLocalSnapshot: (_response, local) => local.response.snapshot,
			buildLocalRevision: (response) => ({ response }),
			commitRevisionBaseline() {},
			target: {
				isConnected: true,
				querySelector: () => marker,
				contains: () => false,
			},
		};
		widget.component = { active: widget };
		marker.closest = (selector) =>
			selector === "form[data-widget]" ? { _lp_widget: widget } : null;
		return { marker, button, widget };
	};

	// 1. Double-click / concurrent resolveRevision executes only once.
	const cancelCalls = [];
	const commits = [];
	const cancelGate = Promise.withResolvers();
	const { EditReconciler } = await loadEditOwners({
		request: { get: async () => ({ ok: true, unchanged: true }) },
	});
	const view = {
		_destroyed: false,
		addFlash() {},
		offlineQueue: {
			async cancel(id) {
				cancelCalls.push(id);
				await cancelGate.promise;
			},
			async rebaseSubmit() {
				return false;
			},
			async replay() {},
		},
	};
	const reconciler = new EditReconciler(view);
	const firstCase = makeMarkerAndWidget();
	firstCase.widget.prepareRevision = async () => () => commits.push("server");
	reconciler._setConflict(firstCase.marker, firstCase.widget, {
		kind: "reset",
		response: { ok: true, snapshot: "saved-1" },
		fingerprint: "fp-1",
		modified: "m-1",
		record: { id: "rec-1", target_key: "form-x" },
		remoteSnapshot: "saved-1",
		schemaChanged: false,
		autofillOnly: false,
		message: "Changed",
	});
	const p1 = reconciler.resolveRevision(firstCase.marker, "server");
	const p2 = reconciler.resolveRevision(firstCase.marker, "server");
	assert.equal(await p2, false, "concurrent resolveRevision is ignored");
	assert.deepEqual(cancelCalls, ["rec-1"]);
	cancelGate.resolve();
	assert.equal(await p1, true);
	assert.deepEqual(commits, ["server"]);

	// 2. Superseded conflict during prepareRevision aborts commit.
	const secondCase = makeMarkerAndWidget();
	const prepareGate = Promise.withResolvers();
	let staleCommitted = false;
	secondCase.widget.prepareRevision = async () => {
		await prepareGate.promise;
		return () => {
			staleCommitted = true;
		};
	};
	reconciler._setConflict(secondCase.marker, secondCase.widget, {
		kind: "reset",
		response: { ok: true, snapshot: "saved-1" },
		fingerprint: "fp-1",
		modified: "m-1",
		record: null,
		remoteSnapshot: "saved-1",
		schemaChanged: false,
		autofillOnly: false,
		message: "Changed",
	});
	const staleResolve = reconciler.resolveRevision(secondCase.marker, "server");
	reconciler._setConflict(secondCase.marker, secondCase.widget, {
		kind: "review",
		response: { ok: true, snapshot: "saved-2" },
		fingerprint: "fp-2",
		modified: "m-2",
		record: null,
		remoteSnapshot: "saved-2",
		schemaChanged: false,
		autofillOnly: false,
		message: "Newer change",
	});
	prepareGate.resolve();
	assert.equal(await staleResolve, false);
	assert.equal(staleCommitted, false);

	// 3. View destroy during _activateAction refresh GET skips modal and button mutation.
	const refreshGate = Promise.withResolvers();
	const modalInits = [];
	const { EditReconciler: ModalGuardedReconciler } = await esmock.strict(
		"../../src/script/forms/revisions/reconciler.ts",
		{
			"../../src/script/shared/errors.ts": {
				captureError(error) {
					throw error;
				},
			},
			"../../src/script/shared/request.ts": {
				request: { get: () => refreshGate.promise },
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (cb) => cb(),
			},
			"../../src/script/shared/utilities.ts": { areEqual },
			"../../src/script/forms/representation.ts": { incompatibleSchema },
			"../../src/script/forms/revisions/modals.ts": {
				FormRevisionModal: class {
					async init() {
						modalInits.push("form");
						return true;
					}
				},
				WholeFormRevisionModal: class {
					async init() {
						modalInits.push("whole");
					}
				},
			},
		},
	);
	const destroyView = { _destroyed: false, addFlash() {} };
	const destroyReconciler = new ModalGuardedReconciler(destroyView);
	const thirdCase = makeMarkerAndWidget();
	thirdCase.button.textContent = "Original";
	destroyReconciler._setConflict(thirdCase.marker, thirdCase.widget, {
		kind: "review",
		response: { ok: true, snapshot: "saved-1" },
		fingerprint: "fp-1",
		modified: "m-1",
		record: null,
		remoteSnapshot: "saved-1",
		schemaChanged: false,
		autofillOnly: false,
		message: "Changed",
	});
	const activatePromise = destroyReconciler._activateAction(
		thirdCase.marker,
		thirdCase.button,
		{ refresh: true },
	);
	destroyView._destroyed = true;
	destroyReconciler.destroy();
	const textAtDestroy = thirdCase.button.textContent;
	const disabledAtDestroy = thirdCase.button.disabled;
	refreshGate.resolve({ ok: true, unchanged: true });
	await activatePromise;
	assert.deepEqual(modalInits, []);
	assert.equal(thirdCase.button.textContent, textAtDestroy);
	assert.equal(thirdCase.button.disabled, disabledAtDestroy);

	// 4. stageConflict aborts when view is destroyed during probeRunner.active.
	const probeGate = Promise.withResolvers();
	const stageView = { _destroyed: false, addFlash() {} };
	const stageReconciler = new EditReconciler(stageView);
	const fourthCase = makeMarkerAndWidget();
	stageReconciler._slot(fourthCase.marker).probeRunner = {
		active: probeGate.promise,
		destroy() {},
	};
	const stagePromise = stageReconciler.stageConflict(fourthCase.widget, {
		response: { conflict: true, schema: [], submission: {} },
	});
	stageView._destroyed = true;
	probeGate.resolve();
	assert.equal(await stagePromise, false);
});

test("test_whole_form_revision_modal_disables_buttons_and_resets_in_finally", async (t) => {
	const { createBrowser } = await import("../utility/js/environment.mjs");
	createBrowser(t, { html: "<div lp-edited-marker></div>" });
	const captured = [];
	const { WholeFormRevisionModal } = await esmock.strict(
		"../../src/script/forms/revisions/modals.ts",
		{
			"../../src/script/shared/errors.ts": {
				captureError: (error) => captured.push(error),
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: (cb) => {
					cb();
					return Promise.resolve(true);
				},
			},
		},
	);
	const resolveGate = Promise.withResolvers();
	let calls = 0;
	const marker = document.querySelector("[lp-edited-marker]");
	const modal = new WholeFormRevisionModal(
		{
			view: { kind: "page" },
			_state: () => ({}),
			resolveRevision: async () => {
				calls += 1;
				return resolveGate.promise;
			},
		},
		marker,
		{ kind: "page", target: document.createElement("form") },
	);
	await modal.init();
	const dialog = document.querySelector("dialog#modal");
	const [retry, saved] = Array.from(dialog.querySelectorAll("button")).filter(
		(btn) => btn.getAttribute("lp-control") !== "close",
	);
	retry.click();
	saved.click();
	assert.equal(calls, 1, "double click while resolving is ignored");
	assert.equal(retry.disabled, true);
	assert.equal(saved.disabled, true);

	resolveGate.reject(new Error("boom"));
	await new Promise((resolve) => setImmediate(resolve));
	await new Promise((resolve) => setImmediate(resolve));
	assert.equal(captured.length, 1);
	assert.equal(captured[0].message, "boom");
	assert.equal(retry.disabled, false);
	assert.equal(saved.disabled, false);
	modal.destroy();
});
