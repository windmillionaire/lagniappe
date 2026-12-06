import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import {
	createFormSyncState,
	deriveBanner,
	getFormSyncState,
} from "../../src/script/forms/syncState.ts";
import { createBrowser } from "../utility/js/environment.mjs";

const FORM_WITH_MARKER = `
<form data-widget="TaskForm" data-form-state='{"revision":"r1"}'>
	<input name="title" value="Draft answer">
	<button type="button" data-role="autofill-submit">Autofill</button>
	<button type="submit" data-role="save">Update</button>
	<div lp-edited-marker data-edited-route="/tasks/t1/replace" data-visible="false">
		<span data-role="edited-message"></span>
		<span data-role="form-operation" hidden></span>
		<button type="button" data-role="migration-changes" hidden>View changes</button>
		<button type="button" data-role="edited-reset" hidden>Review update</button>
		<button type="button" data-role="autofill-cancel" hidden>Cancel autofill</button>
		<button type="button" data-role="autofill-retry" hidden>Retry autofill</button>
	</div>
</form>`;

function conflictSlice(kind, overrides = {}) {
	return {
		kind,
		response: kind === "reload" ? null : { ok: true },
		fingerprint: null,
		modified: null,
		record: null,
		remoteSnapshot: null,
		schemaChanged: false,
		autofillOnly: false,
		message: null,
		...overrides,
	};
}

test("test_derive_banner_reload_precedence_survives_operations_and_reviews", () => {
	const state = createFormSyncState();
	state.remoteConflict = conflictSlice("reload");
	state.operation = {
		key: "op-1",
		type: "autofill",
		status: "running",
		phase_label: "Generating",
		elapsed_seconds: 8,
		terminal: false,
		can_cancel: true,
	};
	state.reviewState = {
		revision: "r1",
		operation: state.operation,
		reviews: [{ operation: "prior", submission: {} }],
	};

	const banner = deriveBanner(state);
	assert.equal(banner.visible, true);
	assert.deepEqual(banner.primaryAction, {
		mode: "reload",
		label: "Reload page",
		disabled: false,
		busy: false,
	});
	assert.deepEqual(banner.messages, ["Another user has edited this form."]);

	// Even during a form-change lock, reload remains the primary action.
	state.operation = {
		key: "op-2",
		type: "form-change",
		scope: "form-change",
		blocks_edit: true,
		status: "running",
		phase_label: "Updating fields",
		elapsed_seconds: 4,
		terminal: false,
	};
	const lockedBanner = deriveBanner(state);
	assert.equal(lockedBanner.visible, true);
	assert.equal(lockedBanner.lockForm, true);
	assert.equal(lockedBanner.primaryAction?.mode, "reload");
	assert.equal(lockedBanner.primaryAction?.label, "Reload page");
});

test("test_derive_banner_preserves_reset_and_whole_review_labels_with_form_state", () => {
	const resetState = createFormSyncState();
	resetState.reviewState = { revision: "r1", reviews: [] };
	resetState.remoteConflict = conflictSlice("reset", {
		message: "This form changed elsewhere. Reset it to load the saved version.",
	});
	const resetBanner = deriveBanner(resetState);
	assert.equal(resetBanner.visible, true);
	assert.equal(resetBanner.primaryAction?.mode, "reset");
	assert.equal(resetBanner.primaryAction?.label, "Reset form");
	assert.deepEqual(resetBanner.messages, [
		"This form changed elsewhere. Reset it to load the saved version.",
	]);

	const wholeState = createFormSyncState();
	wholeState.reviewState = { revision: "r1", reviews: [] };
	wholeState.remoteConflict = conflictSlice("whole-review", {
		message: "The saved form changed while this update was queued.",
	});
	const wholeBanner = deriveBanner(wholeState);
	assert.equal(wholeBanner.visible, true);
	assert.equal(wholeBanner.primaryAction?.mode, "whole-review");
	assert.equal(wholeBanner.primaryAction?.label, "Review versions");
	assert.deepEqual(wholeBanner.messages, [
		"The saved form changed while this update was queued.",
	]);

	const schemaState = createFormSyncState();
	schemaState.reviewState = { revision: "r1", reviews: [] };
	schemaState.remoteConflict = conflictSlice("review", {
		schemaChanged: true,
		message: "This form's fields have changed.",
	});
	const schemaBanner = deriveBanner(schemaState);
	assert.equal(schemaBanner.primaryAction?.mode, "review");
	assert.equal(schemaBanner.primaryAction?.label, "Review values");
	assert.deepEqual(schemaBanner.messages, ["This form's fields have changed."]);
});

test("test_derive_banner_distinguishes_form_change_and_autofill_lifecycle_states", () => {
	const state = createFormSyncState();
	state.reviewState = {
		revision: "r1",
		reviews: [{ operation: "ai-old", submission: {} }],
	};
	state.operation = {
		key: "mig-1",
		type: "form-change",
		scope: "form-change",
		blocks_edit: true,
		status: "running",
		phase_label: "Migrating answers",
		elapsed_seconds: 7,
		terminal: false,
	};
	state.ui.pollDelayed = true;

	const activeMig = deriveBanner(state);
	assert.equal(activeMig.visible, true);
	assert.equal(activeMig.lockForm, true);
	assert.equal(activeMig.disableAutofillSubmit, true);
	assert.equal(activeMig.primaryAction, null);
	assert.equal(
		activeMig.operationLine,
		"Form update is running · Migrating answers · 7s · Status check delayed. Retrying.",
	);

	// Terminal form-change failure must NEVER claim "Autofill failed".
	state.ui.pollDelayed = false;
	state.operation = {
		key: "mig-1",
		type: "form-change",
		scope: "form-change",
		blocks_edit: true,
		status: "failed",
		error: "Migration timed out.",
		terminal: true,
	};
	const failedMig = deriveBanner(state);
	assert.equal(failedMig.lockForm, false);
	assert.equal(failedMig.disableAutofillSubmit, false);
	assert.equal(
		failedMig.operationLine,
		"Form update failed. Migration timed out.",
	);
	assert.doesNotMatch(failedMig.operationLine, /Autofill|uploaded file/i);

	state.operation = {
		key: "mig-1",
		type: "form-change",
		status: "cancelled",
		terminal: true,
	};
	assert.equal(deriveBanner(state).operationLine, "Form update cancelled.");

	// Autofill active + poll delay + cancelling + openingReview + stale + migration notice.
	state.operation = {
		key: "ai-2",
		type: "autofill",
		status: "running",
		phase_label: "Reading document",
		elapsed_seconds: 11,
		can_cancel: true,
		terminal: false,
	};
	state.ui.pollDelayed = true;
	state.migrationNotice = [
		{ label: "Field A", before: "1", after: "2", reason: "converted" },
	];
	const activeAi = deriveBanner(state);
	assert.equal(activeAi.lockForm, false);
	assert.equal(activeAi.disableAutofillSubmit, true);
	assert.equal(activeAi.showMigrationChanges, true);
	assert.deepEqual(activeAi.messages, ["This form's fields have changed."]);
	assert.equal(
		activeAi.operationLine,
		"Autofill is running · Reading document · 11s · Status check delayed. Retrying.",
	);
	assert.deepEqual(activeAi.cancelAction, {
		label: "Cancel autofill",
		disabled: false,
	});

	state.ui.cancelling = true;
	const cancellingAi = deriveBanner(state);
	assert.equal(cancellingAi.operationLine, "Cancellation requested…");
	assert.deepEqual(cancellingAi.cancelAction, {
		label: "Cancelling…",
		disabled: true,
	});

	state.ui.cancelling = false;
	state.ui.pollDelayed = false;
	state.operation = {
		key: "ai-2",
		type: "autofill",
		status: "failed",
		error: "Quota exceeded.",
		terminal: true,
	};
	state.reviewState.stale_autofill = true;
	state.reviewState.retry_operation = "ai-2";
	state.ui.openingReview = true;
	state.ui.retrying = true;
	const terminalAi = deriveBanner(state);
	assert.match(
		terminalAi.operationLine,
		/^Autofill failed\. Quota exceeded\. Saved answers were unchanged\. Retry can reuse the uploaded file\.$/,
	);
	assert.deepEqual(terminalAi.primaryAction, {
		mode: "review",
		label: "Opening review…",
		disabled: true,
		busy: true,
	});
	assert.deepEqual(terminalAi.retryAction, {
		label: "Retrying…",
		disabled: true,
	});
	assert.ok(
		terminalAi.messages.includes("Run Autofill again for new suggestions."),
	);
});

test("test_deferred_operations_routes_form_change_and_poll_delay_through_single_banner", async (t) => {
	createBrowser(t, { html: FORM_WITH_MARKER });
	const { DeferredOperationManager } = await import(
		"../../src/script/shared/deferredOperations.ts"
	);
	const { renderBanner } = await import("../../src/script/forms/reviewBar.ts");

	const form = document.querySelector("form");
	form.dataset.operation = "mig-op";
	form.dataset.operationRevision = "1";
	form.dataset.operationScope = "form-change";
	form.dataset.deferredLock = "form";

	const widget = {
		target: form,
		component: { active: null, isVisibleInTree: () => true },
		visible: true,
		view: {},
	};
	widget.component.active = widget;
	form._lp_widget = widget;

	const handlers = new Map();
	const manager = new DeferredOperationManager({
		elt: document.body,
		PollingCoordinator: {
			subscribe(descriptor, options) {
				handlers.set(descriptor.id, options);
				return () => handlers.delete(descriptor.id);
			},
			trigger() {},
			reschedule() {},
			blur() {},
		},
		reconcileChange: async () => {},
	});
	manager.scan();
	await new Promise(setImmediate);

	// Single banner only: zero duplicate <p data-role="deferred-progress"> injected!
	assert.equal(form.querySelector("[data-role='deferred-progress']"), null);
	const marker = form.querySelector("[lp-edited-marker]");
	const opLine = marker.querySelector("[data-role='form-operation']");
	const input = form.querySelector("input[name='title']");
	const save = form.querySelector("[data-role='save']");

	assert.equal(marker.dataset.visible, "true");
	assert.equal(form.getAttribute("aria-busy"), "true");
	assert.equal(input.disabled, true);
	assert.equal(save.disabled, true);
	assert.match(
		opLine.textContent,
		/Form update is running · Schema migration in progress/,
	);

	// Poll delay writes into [data-role='form-operation'] via syncState.ui.pollDelayed.
	await handlers.get("operation:mig-op").onResult({ status: "unavailable" });
	assert.match(opLine.textContent, /Status check delayed\. Retrying\./);

	// Next poll clears delay and keeps lock active.
	await manager.receive({
		key: "mig-op",
		revision: 2,
		type: "form-change",
		scope: "form-change",
		blocks_edit: true,
		status: "running",
		phase_label: "Converting rows",
		elapsed_seconds: 5,
		terminal: false,
	});
	assert.equal(
		opLine.textContent,
		"Form update is running · Converting rows · 5s",
	);
	assert.equal(input.disabled, true);

	// Reload conflict set by reconciler survives subsequent poll ticks.
	getFormSyncState(widget).remoteConflict = conflictSlice("reload");
	renderBanner(widget);
	const resetBtn = marker.querySelector("[data-role='edited-reset']");
	assert.equal(resetBtn.hidden, false);
	assert.equal(resetBtn.textContent, "Reload page");
	assert.equal(resetBtn.disabled, false);

	await manager.receive({
		key: "mig-op",
		revision: 3,
		type: "form-change",
		scope: "form-change",
		blocks_edit: true,
		status: "failed",
		error: "Schema error.",
		terminal: true,
		entity_key: "task-1",
	});
	assert.equal(resetBtn.hidden, false);
	assert.equal(resetBtn.textContent, "Reload page");
	assert.equal(opLine.textContent, "Form update failed. Schema error.");
	assert.equal(input.disabled, false);
	assert.equal(save.disabled, false);
	assert.equal(form.hasAttribute("aria-busy"), false);

	manager.destroy();
});

test("test_passive_migration_notice_does_not_trip_form_widget_or_component_protection", async (t) => {
	createBrowser(t, { html: FORM_WITH_MARKER });
	const { FormWidget } = await esmock.strict(
		"../../src/script/widgets/base/formWidget.ts",
		{
			"../../src/script/forms/controller.ts": {
				FormController: class {
					constructor(widget, options = {}) {
						this.target = options.target ?? widget.target;
					}
					async init() {}
					destroy() {}
					syncOfflineState() {}
				},
			},
			"../../src/script/forms/migrationNotice.ts": {
				installMigrationNotice: () => ({ destroy() {} }),
			},
		},
	);
	const { default: ViewComponent } = await import(
		"../../src/script/views/base/component.ts"
	);

	const form = document.querySelector("form");
	form.dataset.migrationNotice = JSON.stringify([
		{ label: "Qty", before: "nine", after: "", reason: "invalid" },
	]);
	const component = Object.create(ViewComponent.prototype);
	component.active = null;
	component.elt = document.body;
	component.view = { readonly: false };
	component._protectionGuards = new Set();

	const widget = new FormWidget({
		target: form,
		name: "TaskForm",
		component,
		visible: false,
	});
	component.widgets = { TaskForm: widget };
	await widget.init();

	const marker = widget.target.querySelector("[lp-edited-marker]");
	assert.equal(
		marker.dataset.visible,
		"true",
		"Passive migration notice renders visibly in the banner",
	);
	assert.equal(
		widget.protectionState(),
		"clean",
		"Passive migration notice must not protect a clean closed form",
	);
	assert.equal(component.hasProtectedState({ includeActive: false }), false);

	// Staging a real remote conflict immediately protects the form.
	widget.syncState.remoteConflict = conflictSlice("review");
	assert.equal(widget.protectionState(), "conflict");
	assert.equal(component.hasProtectedState({ includeActive: false }), true);

	widget.syncState.remoteConflict = null;
	assert.equal(widget.protectionState(), "clean");
	widget.destroy();
});

test("test_prepare_revision_stages_off_dom_without_mutating_live_widget_before_commit", async (t) => {
	createBrowser(t);
	const destroyedControllers = [];
	class StubFormController {
		constructor(widget, options = {}) {
			this.widget = widget;
			this.target = options.target ?? widget.target;
			this.schema = options.schema ?? widget.schema ?? [];
			this.submission = options.submission ?? widget.submission ?? {};
			this.renderer = {
				_packageSubmission: () => structuredClone(this.submission),
			};
		}
		async init() {}
		releaseMountOverrides() {}
		destroy() {
			destroyedControllers.push(this.target.dataset.name);
		}
		syncOfflineState() {}
	}
	const { FormWidget } = await esmock.strict(
		"../../src/script/widgets/base/formWidget.ts",
		{
			"../../src/script/forms/controller.ts": {
				FormController: StubFormController,
			},
		},
	);

	const makeForm = (name) => {
		const el = document.createElement("form");
		el.dataset.widget = "PageInfo";
		el.dataset.name = name;
		el.dataset.schema = "[]";
		el.dataset.submission = "{}";
		const input = document.createElement("input");
		input.name = "name";
		input.value = name;
		el.append(input);
		return el;
	};

	const liveTarget = makeForm("Live");
	document.body.append(liveTarget);
	const widget = new FormWidget({
		target: liveTarget,
		name: "PageInfo",
		schema: [{ id: "f1", type: "input" }],
		submission: { f1: "live" },
	});
	await widget.init();
	const mountedTarget = widget.target;
	const originalInitialTarget = widget.initialTarget;

	// Prepare a revision off-DOM; live widget must remain completely unchanged.
	const stagedTarget = makeForm("Remote");
	const commit = await widget.prepareRevision({
		ok: true,
		html: { querySelector: () => stagedTarget },
		schema: [
			{ id: "f1", type: "input" },
			{ id: "f2", type: "input" },
		],
		submission: { f1: "remote", f2: "added" },
	});

	assert.equal(widget.target, mountedTarget);
	assert.equal(widget.initialTarget, originalInitialTarget);
	assert.equal(widget.schema.length, 1);
	assert.deepEqual(widget.submission, { f1: "live" });
	assert.equal(widget._updated, false);
	assert.equal(widget.formData.get("name"), "Live");

	// Commit swaps cleanly and destroys the old mount.
	commit();
	assert.equal(widget.target.dataset.name, "Remote");
	assert.equal(widget.schema.length, 2);
	assert.deepEqual(widget.submission, { f1: "remote", f2: "added" });
	assert.equal(widget.formData.get("name"), "Remote");
	assert.deepEqual(destroyedControllers, ["Live"]);

	// Discarding a prepareMount leaves the committed mount untouched and cleans up.
	const discardedTarget = makeForm("Discarded");
	const prepared = await widget.prepareMount({ nextTarget: discardedTarget });
	assert.ok(prepared);
	prepared.discard();
	assert.equal(widget.target.dataset.name, "Remote");
	assert.deepEqual(destroyedControllers, ["Live", "Discarded"]);

	widget.destroy();
});
