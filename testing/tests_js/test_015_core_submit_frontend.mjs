import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

async function setupSubmissionManager(t, formData = "native") {
	createBrowser(t, { formData });
	const capturedErrors = [];
	const captureError = t.mock.fn((...args) => capturedErrors.push(args));
	const connectivity = { online: true };
	const request = {
		get: t.mock.fn(),
		post: t.mock.fn(),
		put: t.mock.fn(),
	};
	const withTransition = t.mock.fn(async (callback) => {
		await callback();
		return true;
	});
	const { SubmissionManager } = await esmock.strict(
		"../../src/script/views/base/submission.ts",
		{
			"../../src/script/shared/connectivity.ts": { connectivity },
			"../../src/script/shared/errors.ts": { captureError },
			"../../src/script/shared/request.ts": { request },
			"../../src/script/shared/transitions.ts": { withTransition },
		},
	);
	return { capturedErrors, connectivity, SubmissionManager, request };
}

async function setupReportForm(t, { withUpload = false } = {}) {
	const { SubmissionManager, request } = await setupSubmissionManager(t, "dom");
	const { default: Core } = await import("../../src/script/views/base/core.ts");
	document.body.innerHTML = `
		<div id="tools" lp-component>
			<form lp-create lp-deferred data-widget="CreateToolReport"
				data-route="/tools/ai" data-destination="tools:ToolReportList">
				<label data-role="auto-execute-control">
					<input type="checkbox" name="auto_execute" value="true">
				</label>
				<div data-role="submit-group">
					<button type="submit" data-role="start-report">Start</button>
				</div>
			</form>
			<div data-widget="ToolReportList"><ul data-role="report-items"></ul></div>
		</div>`;
	window.matchMedia = () => ({ matches: false });
	const view = new Core(document.body);
	const errors = [];
	view.reportStartupError = (error) => errors.push(error);
	t.after(() => assert.deepEqual(errors, []));
	const manager = new SubmissionManager(view);
	view.ensureSubmissionManager = async () => manager;
	view.ensureDeferredOperations = async () => ({ track() {}, scan() {} });
	view.schedulePollingReconciliation = () => {};
	view.elt.addEventListener("submit", view._handleSubmit);
	const form = document.querySelector("form");
	const component = view.getComponent(form);
	await component.activate("CreateToolReport");
	await component.prepareRender(true);
	component.render(true);
	const widget = component.active;
	if (withUpload) {
		const file = new File(["sample"], "report.txt");
		Object.defineProperty(widget.fileInput.element, "files", {
			value: [file],
			writable: true,
		});
		widget.directUploads = [{ token: "original-upload" }];
		widget.directUploadSignature = widget.currentFileSignature();
	}
	const input = widget.context.description;
	const edit = (value) => {
		input.value = value;
		input.dispatchEvent(new Event("input", { bubbles: true }));
	};
	edit("Original");
	const response = Promise.withResolvers();
	request.post.mock.mockImplementation(() => response.promise);
	const start = widget.submitButton;
	start.click();
	const submitted = view._coldActions.get(form);
	await new Promise(setImmediate);
	assert.equal(request.post.mock.callCount(), 1);
	assert.equal(
		request.post.mock.calls[0].arguments[1].get("instructions"),
		"Original",
	);
	assert.equal(start.disabled, true);
	const finish = async (
		result = {
			ok: true,
			deferred: true,
			html: document.createDocumentFragment(),
		},
	) => {
		response.resolve(result);
		await submitted;
	};
	return { view, form, start, input, edit, finish, request, widget };
}

test("test_report_start_stays_locked_and_preserves_edits_until_queued", async (t) => {
	const { form, start, input, edit, finish, request } =
		await setupReportForm(t);
	edit("Next draft");
	assert.equal(start.disabled, true);
	assert.match(start.textContent, /Starting/);
	form.requestSubmit();
	await new Promise(setImmediate);
	assert.equal(request.post.mock.callCount(), 1);
	assert.equal(start.disabled, true);
	await finish();
	assert.equal(input.value, "Next draft");
	assert.equal(start.disabled, false);
	assert.match(start.textContent, /Start$/);
});

test("test_report_start_resets_only_an_unchanged_draft", async (t) => {
	const { edit, input, finish } = await setupReportForm(t);
	edit("Edited");
	edit("Original");
	await finish();
	assert.equal(input.value, "");
});

test("test_report_start_preserves_auto_execute_edits", async (t) => {
	const { form, input, finish } = await setupReportForm(t);
	const checkbox = form.elements.auto_execute;
	checkbox.click();
	await finish();
	assert.equal(checkbox.checked, true);
	assert.equal(input.value, "Original");
});

test("test_report_start_keeps_new_files_and_drops_consumed_uploads", async (t) => {
	const { widget, request, finish, input } = await setupReportForm(t, {
		withUpload: true,
	});
	const data = request.post.mock.calls[0].arguments[1];
	assert.deepEqual(JSON.parse(data.get("direct_uploads")), [
		{ token: "original-upload" },
	]);
	const added = new File(["added"], "extra.txt");
	widget.fileInput.element.files.push(added);
	await finish();
	assert.equal(input.value, "Original");
	assert.equal(widget.fileInput.element.files[1], added);
	assert.deepEqual(widget.directUploads, []);
	assert.equal(widget.directUploadSignature, null);
});

test("test_report_start_allows_retry_with_edits_after_failure", async (t) => {
	const { view, form, edit, finish, input, start, request } =
		await setupReportForm(t);
	edit("Retry this");
	await finish({ ok: false, error: "Try again" });
	assert.equal(input.value, "Retry this");
	assert.equal(start.disabled, false);
	form.requestSubmit();
	await view._coldActions.get(form);
	assert.equal(request.post.mock.callCount(), 2);
	assert.equal(
		request.post.mock.calls[1].arguments[1].get("instructions"),
		"Retry this",
	);
});

test("test_duplicate_autofill_start_keeps_draft_dirty", async (t) => {
	const { SubmissionManager, request } = await setupSubmissionManager(t);
	const messages = [];
	const widget = {
		target: document.body.appendChild(document.createElement("form")),
		revisionSnapshot: () => "draft",
		form: {
			clearUnsavedState() {
				assert.fail("Rejected start cleared the draft");
			},
		},
		lockDeferredOperation() {},
	};
	const component = {
		active: widget,
		showError: (message) => messages.push(message),
	};
	const tracked = [];
	const manager = new SubmissionManager({
		online: true,
		components: {},
		ensureDeferredOperations: async () => ({
			track: (key) => tracked.push(key),
		}),
	});
	request.put.mock.mockImplementation(async () => ({
		ok: false,
		already_running: true,
		deferred: true,
		operation: "existing",
		message: "Already running",
	}));
	await manager.update(component, new FormData(), "/task/update");
	await new Promise(setImmediate);
	assert.deepEqual(messages, ["Already running"]);
	assert.deepEqual(tracked, ["existing"]);
});

test("test_conflict_review_failure_settles_update_button", async (t) => {
	const { capturedErrors, SubmissionManager, request } =
		await setupSubmissionManager(t);
	const form = document.body.appendChild(document.createElement("form"));
	const submitter = { dataset: {}, disabled: false };
	const messages = [];
	const widget = {
		target: form,
		prepareSubmit: async () => true,
		revisionSnapshot: () => "local draft",
	};
	const component = {
		active: widget,
		formData: new FormData(),
		showError: (message) => messages.push(message),
		widgets: {},
	};
	const manager = new SubmissionManager({
		online: true,
		components: {},
		getComponent: () => component,
		ensureEditWatcher: async () => ({
			async stageConflict() {
				throw new Error("Preview failed");
			},
		}),
	});
	request.put.mock.mockImplementation(async () => ({ conflict: true }));
	await manager.submit({
		target: form,
		submitter,
		detail: { update: true },
		preventDefault() {},
		stopPropagation() {},
	});
	await new Promise(setImmediate);
	assert.equal(submitter.disabled, false);
	assert.deepEqual(messages, [
		"Could not finish the update. Please try again.",
	]);
	assert.equal(capturedErrors.length, 1);
});

test("test_stale_online_update_opens_prepared_review", async (t) => {
	const { SubmissionManager, request } = await setupSubmissionManager(t);
	const form = document.body.appendChild(document.createElement("form"));
	const submitter = { dataset: {}, disabled: false };
	const calls = [];
	const widget = {
		target: form,
		prepareSubmit: async () => true,
		revisionSnapshot: () => "unsaved draft",
		form: { resetSubmitButton: () => calls.push("reset") },
	};
	const component = {
		active: widget,
		formData: new FormData(),
		widgets: {},
	};
	const manager = new SubmissionManager({
		online: true,
		components: {},
		getComponent: () => component,
		ensureEditWatcher: async () => ({
			async stageConflict(received, { response }) {
				assert.equal(received, widget);
				assert.equal(response.conflict, true);
				calls.push("stage");
				return true;
			},
			async openConflictReview(received) {
				assert.equal(received, widget);
				calls.push("open");
			},
		}),
	});
	request.put.mock.mockImplementation(async () => ({ conflict: true }));
	await manager.submit({
		target: form,
		submitter,
		detail: { update: true, onSettled() {} },
		preventDefault() {},
		stopPropagation() {},
	});
	assert.deepEqual(calls, ["stage", "open", "reset"]);
	assert.equal(widget.revisionSnapshot(), "unsaved draft");
	assert.equal(submitter.disabled, false);
});

test("test_stale_autofill_start_opens_review_with_prestart_context", async (t) => {
	const { SubmissionManager, request } = await setupSubmissionManager(t);
	const { FormController } = await import(
		"../../src/script/forms/controller.ts"
	);
	const form = document.body.appendChild(document.createElement("form"));
	const submitGroup = form.appendChild(document.createElement("div"));
	const submitter = submitGroup.appendChild(document.createElement("button"));
	submitter.type = "submit";
	submitter.dataset.role = "autofill-submit";
	const widget = {
		target: form,
		prepareSubmit: async () => true,
		revisionSnapshot: () => "unsaved draft",
	};
	widget.form = new FormController(widget);
	widget.form._subForm = {
		submitGroup,
		submitButton: submitter,
		messages: { submit: "Autofill Form", submitting: "Starting…" },
		icon: "generate",
	};
	widget.form.setSubmitButton({ message: "submitting", icon: "spinner" });
	assert.equal(
		submitter.querySelector("[data-role='text']").textContent,
		"Starting…",
	);
	const component = {
		active: widget,
		formData: new FormData(),
		widgets: {},
	};
	let reviewOptions;
	const manager = new SubmissionManager({
		online: true,
		components: {},
		getComponent: () => component,
		ensureEditWatcher: async () => ({
			async stageConflict() {
				return true;
			},
			async openConflictReview(received, options) {
				assert.equal(received, widget);
				reviewOptions = options;
			},
		}),
	});
	request.put.mock.mockImplementation(async (_route, data) => {
		assert.equal(data.get("role"), "autofill-submit");
		return { conflict: true };
	});
	await manager.submit({
		target: form,
		submitter,
		detail: { update: true, onSettled() {} },
		preventDefault() {},
		stopPropagation() {},
	});
	assert.deepEqual(reviewOptions, { blockedAction: "autofill" });
	assert.equal(widget.revisionSnapshot(), "unsaved draft");
	assert.equal(
		submitter.querySelector("[data-role='text']").textContent,
		"Autofill Form",
	);
	assert.equal(submitter.disabled, false);
});

test("test_retry_feedback_settles_only_after_start_response", async (t) => {
	const { SubmissionManager, request } = await setupSubmissionManager(t);
	const form = document.body.appendChild(document.createElement("form"));
	const widget = {
		target: form,
		prepareSubmit: async () => true,
		revisionSnapshot: () => "draft",
	};
	const errors = [];
	const component = {
		active: widget,
		formData: new FormData(),
		showError: (message) => errors.push(message),
	};
	const manager = new SubmissionManager({
		online: true,
		components: {},
		getComponent: () => component,
	});
	let resolveResponse;
	request.put.mock.mockImplementation(
		() =>
			new Promise((resolve) => {
				resolveResponse = resolve;
			}),
	);
	let settled = 0;
	const submitting = manager.submit({
		target: form,
		detail: {
			role: "autofill-submit",
			update: true,
			onSettled: () => (settled += 1),
		},
		preventDefault() {},
		stopPropagation() {},
	});
	await new Promise(setImmediate);
	assert.equal(typeof resolveResponse, "function");
	assert.equal(
		settled,
		0,
		"The button stays pending while the request is in flight",
	);
	resolveResponse({ ok: false, error: "Retry rejected" });
	await submitting;
	assert.equal(settled, 1);
	assert.deepEqual(errors, ["Retry rejected"]);
});

test("test_autofill_ack_preserves_edits_made_during_request", async (t) => {
	const { SubmissionManager, request } = await setupSubmissionManager(t);
	const form = document.body.appendChild(document.createElement("form"));
	let value = "Submitted";
	const baseline = { title: "Original saved value" };
	const initialTarget = form.cloneNode(true);
	initialTarget.dataset.submission = JSON.stringify(baseline);
	const widget = {
		target: form,
		initialTarget,
		submission: baseline,
		revisionSnapshot: () => value,
		captureFormState: () => ({ renderer_submission: { title: value } }),
		form: {
			clearUnsavedState() {
				assert.fail("A newer edit must remain dirty");
			},
		},
		lockDeferredOperation() {},
	};
	const manager = new SubmissionManager({
		online: true,
		components: {},
		ensureDeferredOperations: async () => ({ track() {} }),
	});
	request.put.mock.mockImplementation(async () => {
		value = "Typed while waiting";
		return {
			ok: true,
			deferred: true,
			operation: "job",
			scope: "form-autofill",
			locked: true,
			form_revision: "saved",
			submission: { title: "Submitted" },
		};
	});
	await manager.update({ active: widget }, new FormData(), "/task/update");
	assert.equal(value, "Typed while waiting");
	assert.equal(widget.reviewState.revision, "saved");
	assert.deepEqual(widget.submission, baseline);
	assert.deepEqual(JSON.parse(initialTarget.dataset.submission), baseline);
});

test("test_ordinary_save_updates_comparison_baseline_without_losing_later_draft", async (t) => {
	const { SubmissionManager, request } = await setupSubmissionManager(t);
	let value = "Submitted clear";
	const widget = {
		target: document.body.appendChild(document.createElement("form")),
		_baselineSubmission: { title: "Previously saved" },
		unsavedState: true,
		revisionSnapshot: () => value,
		form: {
			clearUnsavedState() {
				assert.fail("Later edits must remain dirty");
			},
		},
	};
	let staged;
	const manager = new SubmissionManager({
		online: true,
		components: {},
		ensureEditWatcher: async () => ({
			stageConflict: async (received, { response }) => {
				assert.equal(received, widget);
				staged = response;
			},
		}),
	});
	request.put.mock.mockImplementation(async () => {
		value = "Typed while saving";
		return { ok: true, submission: { title: "" } };
	});
	await manager.update({ active: widget }, new FormData(), "/task/update");
	assert.equal(value, "Typed while saving");
	assert.equal(widget.unsavedState, true);
	assert.deepEqual(widget._baselineSubmission, { title: "" });
	assert.deepEqual(staged.submission, { title: "" });
});

test("test_autofill_ack_does_not_decorate_new_active_widget", async (t) => {
	const { SubmissionManager, request } = await setupSubmissionManager(t);
	const form = document.body.appendChild(document.createElement("form"));
	const widget = { target: form, revisionSnapshot: () => "submitted" };
	const replacement = {
		lockDeferredOperation() {
			assert.fail("Decorated another form");
		},
		form: {
			clearUnsavedState() {
				assert.fail("Cleared another draft");
			},
		},
	};
	const component = { active: widget };
	const tracked = [];
	const manager = new SubmissionManager({
		online: true,
		components: {},
		ensureDeferredOperations: async () => ({
			track: (...args) => tracked.push(args),
		}),
	});
	request.put.mock.mockImplementation(async () => {
		component.active = replacement;
		return {
			ok: true,
			deferred: true,
			operation: "job",
			scope: "form-autofill",
			locked: true,
		};
	});
	await manager.update(component, new FormData(), "/task/update");
	assert.equal(tracked[0][0], "job");
	assert.equal(tracked[0][1].node, undefined);
});

function createComponentElement(component) {
	return {
		_lp_component: component,
		closest(selector) {
			return selector === "[lp-component]" ? this : null;
		},
		dataset: {},
		hasAttribute(name) {
			return name === "lp-component";
		},
		id: "tools",
		matches() {
			return false;
		},
		setAttribute() {},
	};
}

function createSubmitEvent({ detail = {}, form, submitter }) {
	return {
		detail,
		preventDefault() {},
		stopPropagation() {},
		submitter,
		target: form,
	};
}

test("test_submit_abandons_stale_widget_after_async_prepare", async (t) => {
	const { capturedErrors, SubmissionManager } = await setupSubmissionManager(t);
	const events = [];
	const submitter = { dataset: { role: "organize" }, disabled: false };
	const component = {
		active: null,
		get route() {
			return this.active?.route || "/component-route";
		},
		showError(message) {
			events.push(`error:${message}`);
		},
		widgets: {},
	};
	const componentElement = createComponentElement(component);
	const submitForm = {
		isConnected: true,
		closest(selector) {
			return selector === "[lp-component]" ? componentElement : null;
		},
	};
	let formDataReads = 0;
	const widget = {
		form: { syncOfflineState: () => false },
		get formData() {
			formDataReads += 1;
			throw new Error("stale widget formData was read");
		},
		async prepareSubmit() {
			assert.equal(submitter.disabled, true);
			events.push("prepare");
			component.active = null;
			submitForm.isConnected = false;
			widget.target.isConnected = false;
			return true;
		},
		route: "/tools/organize",
		target: {
			isConnected: true,
			hasAttribute: (name) => name === "lp-create",
		},
	};
	component.active = widget;
	const view = {
		components: {},
		getComponent: () => component,
		online: true,
		operationId: () => "operation-1",
	};
	const manager = new SubmissionManager(view);
	const create = t.mock.method(manager, "create", () => {});
	const update = t.mock.method(manager, "update", async () => {});
	const event = createSubmitEvent({ form: submitForm, submitter });
	event.preventDefault = () => events.push("prevent");
	event.stopPropagation = () => events.push("stop");

	await manager.submit(event);

	assert.deepEqual(events, ["prevent", "stop", "prepare"]);
	assert.equal(formDataReads, 0);
	assert.equal(create.mock.callCount(), 0);
	assert.equal(update.mock.callCount(), 0);
	assert.equal(submitter.disabled, false);
	assert.equal(capturedErrors.length, 0);
});

test("test_submit_does_not_show_upload_error_after_stale_prepare", async (t) => {
	const { capturedErrors, SubmissionManager } = await setupSubmissionManager(t);
	const events = [];
	const submitter = { dataset: { role: "organize" }, disabled: false };
	const component = {
		active: null,
		get route() {
			return this.active?.route || "/component-route";
		},
		showError(message) {
			events.push(`error:${message}`);
		},
		widgets: {},
	};
	const componentElement = createComponentElement(component);
	const submitForm = {
		isConnected: true,
		closest: (selector) =>
			selector === "[lp-component]" ? componentElement : null,
	};
	const widget = {
		form: { syncOfflineState: () => false },
		async prepareSubmit() {
			events.push("prepare");
			component.active = null;
			submitForm.isConnected = false;
			widget.target.isConnected = false;
			throw new Error("upload failed");
		},
		route: "/tools/organize",
		target: {
			isConnected: true,
			hasAttribute: (name) => name === "lp-create",
		},
	};
	component.active = widget;
	const manager = new SubmissionManager({
		components: {},
		getComponent: () => component,
		online: true,
		operationId: () => "operation-1",
	});
	const event = createSubmitEvent({ form: submitForm, submitter });
	event.preventDefault = () => events.push("prevent");
	event.stopPropagation = () => events.push("stop");

	await manager.submit(event);

	assert.deepEqual(events, ["prevent", "stop", "prepare"]);
	assert.equal(submitter.disabled, false);
	assert.equal(capturedErrors.length, 0);
});

test("test_submit_stops_before_appending_when_form_data_is_missing", async (t) => {
	const { capturedErrors, SubmissionManager } = await setupSubmissionManager(t);
	const componentElement = createComponentElement(null);
	const submitForm = {
		isConnected: true,
		closest: (selector) =>
			selector === "[lp-component]" ? componentElement : null,
	};
	const submitter = { dataset: {}, disabled: false };
	const widget = {
		form: { syncOfflineState: () => false },
		target: { isConnected: true, hasAttribute: () => false },
	};
	const component = {
		active: widget,
		formData: undefined,
		widgets: {},
	};
	componentElement._lp_component = component;
	const manager = new SubmissionManager({
		components: {},
		getComponent: () => component,
		online: true,
	});
	const create = t.mock.method(manager, "create", () => {});
	const update = t.mock.method(manager, "update", () => {});

	await manager.submit(
		createSubmitEvent({
			detail: { update: true },
			form: submitForm,
			submitter,
		}),
	);

	assert.equal(capturedErrors.length, 1);
	assert.equal(capturedErrors[0][0]?.message, "No form data found");
	assert.equal(create.mock.callCount(), 0);
	assert.equal(update.mock.callCount(), 0);
	assert.equal(submitter.disabled, false);
});

test("test_submit_uses_explicit_action_route_over_active_widget_route", async (t) => {
	const { SubmissionManager } = await setupSubmissionManager(t);
	const componentElement = createComponentElement(null);
	const submitForm = {
		isConnected: true,
		closest: (selector) =>
			selector === "[lp-component]" ? componentElement : null,
	};
	const submitter = {
		dataset: { role: "complete-toggle" },
		disabled: false,
	};
	const widget = {
		form: { syncOfflineState: () => false },
		route: "/tasks/task/history",
		target: { isConnected: true, hasAttribute: () => false },
	};
	const component = {
		active: widget,
		formData: new FormData(),
		route: widget.route,
		widgets: {},
	};
	componentElement._lp_component = component;
	const manager = new SubmissionManager({
		components: {},
		getComponent: () => component,
		online: true,
	});
	const update = t.mock.method(manager, "update", async () => {});

	await manager.submit(
		createSubmitEvent({
			detail: {
				update: true,
				role: "complete-toggle",
				route: "/tasks/task/update",
			},
			form: submitForm,
			submitter,
		}),
	);

	assert.equal(update.mock.callCount(), 1);
	assert.equal(update.mock.calls[0].arguments[2], "/tasks/task/update");
});

test("test_deferred_background_create_does_not_decorate_source_form", async (t) => {
	const { SubmissionManager } = await setupSubmissionManager(t);
	const tracked = [];
	const created = [];
	const source = { dataset: {} };
	const component = {
		active: { target: source },
		async created(response) {
			created.push(response.html);
		},
	};
	const manager = new SubmissionManager({
		components: {},
		async ensureDeferredOperations() {
			return {
				track(key, options) {
					tracked.push([key, options.node]);
				},
			};
		},
		async ensureNotifications() {
			return { upsertNotification() {} };
		},
	});

	await manager._deferredCreated(
		{
			background: true,
			deferred: true,
			html: "<table><tr></tr></table>",
			notification: "<li></li>",
			operation: "operation-1",
		},
		component,
	);

	assert.deepEqual(tracked, [["operation-1", null]]);
	assert.deepEqual(created, ["<table><tr></tr></table>"]);
});

test("test_submit_saves_closed_dirty_task_form_via_save_toggle", async (t) => {
	const { SubmissionManager, request } = await setupSubmissionManager(t);
	const form = document.body.appendChild(document.createElement("form"));
	const cleared = [];
	const updated = [];
	const closedWidget = {
		name: "TaskForm",
		target: form,
		unsavedState: true,
		prepareSubmit: async () => true,
		form: {
			syncOfflineState: () => false,
			clearUnsavedState: () => {
				closedWidget.unsavedState = false;
				cleared.push(true);
			},
		},
	};
	const component = {
		active: null,
		formData: new FormData(),
		route: "/tasks/task-1/update",
		widgets: { TaskForm: closedWidget },
		async updated(response) {
			updated.push(response);
		},
	};
	const componentElement = createComponentElement(component);
	const saveButton = {
		isConnected: true,
		closest: (selector) =>
			selector === "[lp-component]" ? componentElement : null,
	};
	const manager = new SubmissionManager({
		components: {},
		getComponent: () => component,
		online: true,
	});
	request.put.mock.mockImplementation(async (route, data) => {
		assert.equal(route, "/tasks/task-1/update");
		assert.equal(data.get("role"), "save-toggle");
		return { ok: true, html: "<li></li>" };
	});

	await manager.submit(
		createSubmitEvent({
			detail: {
				update: true,
				role: "save-toggle",
				route: "/tasks/task-1/update",
			},
			form: saveButton,
		}),
	);
	await new Promise(setImmediate);

	assert.equal(request.put.mock.callCount(), 1);
	assert.equal(cleared.length, 1);
	assert.equal(updated.length, 1);
});

test("test_submit_queues_offline_immediately_when_connectivity_transitions_offline", async (t) => {
	const { connectivity, SubmissionManager, request } =
		await setupSubmissionManager(t);
	connectivity.online = false;
	const queuedCalls = [];
	const formQueued = [];
	const widget = {
		target: document.body.appendChild(document.createElement("form")),
		form: {
			queued: () => formQueued.push(true),
		},
	};
	const component = { active: widget, route: "/pages/p1/update" };
	const manager = new SubmissionManager({
		components: {},
		online: true,
		offlineQueue: {
			queueSubmit: async (comp, _data, route, method) => {
				queuedCalls.push([comp, route, method]);
				return { queued: true };
			},
		},
	});

	await manager.update(component, new FormData(), "/pages/p1/update");

	assert.equal(request.put.mock.callCount(), 0);
	assert.equal(queuedCalls.length, 1);
	assert.deepEqual(queuedCalls[0].slice(1), ["/pages/p1/update", "PUT"]);
	assert.equal(formQueued.length, 1);
});

test("test_lock_conflict_kind_routes_to_lock_handler_never_conflict_review", async (t) => {
	const { SubmissionManager, request } = await setupSubmissionManager(t);
	const messages = [];
	const locked = [];
	const tracked = [];
	const widget = {
		target: document.body.appendChild(document.createElement("form")),
		revisionSnapshot: () => "draft",
		lockDeferredOperation: (descriptor) => locked.push(descriptor),
	};
	const component = {
		active: widget,
		showError: (message) => messages.push(message),
	};
	const manager = new SubmissionManager({
		online: true,
		components: {},
		ensureEditWatcher: async () => ({
			async stageConflict() {
				assert.fail("Lock conflict must never enter EditWatcher.stageConflict");
			},
		}),
		ensureDeferredOperations: async () => ({
			track: (key) => tracked.push(key),
		}),
	});
	request.put.mock.mockImplementation(async () => ({
		ok: false,
		status: 409,
		conflict: true,
		conflict_kind: "lock",
		operation: "schema-migration-1",
		scope: "form-change",
		blocks_edit: true,
		message: "This Form is being updated.",
	}));
	await manager.update(component, new FormData(), "/page/update");
	await new Promise(setImmediate);
	assert.equal(locked.length, 1);
	assert.equal(locked[0].operation, "schema-migration-1");
	assert.deepEqual(tracked, ["schema-migration-1"]);
	assert.deepEqual(messages, ["This Form is being updated."]);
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

test("test_submission_manager_owns_concurrent_submitters_and_awaits_lp_update", async (t) => {
	const { SubmissionManager, request } = await setupSubmissionManager(t);
	const resolvers = new Map();
	request.put.mock.mockImplementation(
		(route) =>
			new Promise((resolve) => {
				resolvers.set(route, resolve);
			}),
	);

	const makeForm = (route, { buttonDisabled = false } = {}) => {
		const form = document.body.appendChild(document.createElement("form"));
		form.setAttribute("lp-update", "");
		const submitButton = document.createElement("button");
		submitButton.type = "submit";
		submitButton.disabled = buttonDisabled;
		form.appendChild(submitButton);
		const widget = {
			target: form,
			route,
			prepareSubmit: async () => true,
			form: {
				submitButton,
				syncOfflineState: () => false,
				clearUnsavedState() {},
			},
		};
		const component = {
			active: widget,
			route,
			formData: new FormData(),
			widgets: { Form: widget },
			async updated() {},
		};
		return { form, submitButton, component };
	};

	const formA = makeForm("/forms/a/update");
	const formB = makeForm("/forms/b/update");
	const directC = makeForm("/forms/c/complete");
	const lockedD = makeForm("/forms/d/locked", { buttonDisabled: true });

	const components = {
		a: formA.component,
		b: formB.component,
		c: directC.component,
		d: lockedD.component,
	};
	const manager = new SubmissionManager({
		online: true,
		components,
		getComponent(target) {
			return Object.values(components).find((c) => c.active.target === target);
		},
	});

	let settledA = false;
	let settledB = false;
	const submitA = manager
		.submit(
			createSubmitEvent({
				form: formA.form,
				submitter: formA.submitButton,
			}),
		)
		.then(() => {
			settledA = true;
		});
	// Omit event.submitter on Form B to verify lp-update falls back to form.submitButton.
	const submitB = manager
		.submit(createSubmitEvent({ form: formB.form, submitter: null }))
		.then(() => {
			settledB = true;
		});
	// Already-disabled fallback button must not be claimed or unlocked.
	const submitLocked = manager.submit(
		createSubmitEvent({ form: lockedD.form, submitter: null }),
	);
	await new Promise(setImmediate);

	assert.equal(formA.submitButton.disabled, true);
	assert.equal(formB.submitButton.disabled, true);
	assert.equal(settledA, false, "ordinary lp-update A stays awaited");
	assert.equal(settledB, false, "ordinary lp-update B stays awaited");
	assert.equal(lockedD.submitButton.disabled, true);

	// Direct view.update() (e.g., complete-toggle) must not unlock Form B.
	const updateC = manager.update(
		directC.component,
		new FormData(),
		"/forms/c/complete",
	);
	await new Promise(setImmediate);
	resolvers.get("/forms/c/complete")({ ok: true });
	await updateC;
	assert.equal(formA.submitButton.disabled, true);
	assert.equal(formB.submitButton.disabled, true);

	// Settling Form A releases only Form A, not Form B.
	resolvers.get("/forms/a/update")({ ok: true });
	await submitA;
	assert.equal(settledA, true);
	assert.equal(formA.submitButton.disabled, false);
	assert.equal(formB.submitButton.disabled, true);

	// Settling locked form keeps its pre-existing disabled button locked.
	resolvers.get("/forms/d/locked")({ ok: true });
	await submitLocked;
	assert.equal(lockedD.submitButton.disabled, true);

	// Settling Form B releases Form B.
	resolvers.get("/forms/b/update")({ ok: true });
	await submitB;
	assert.equal(settledB, true);
	assert.equal(formB.submitButton.disabled, false);

	// destroy() releases any still-active submitters.
	const submitE = manager.submit(
		createSubmitEvent({ form: formA.form, submitter: formA.submitButton }),
	);
	await new Promise(setImmediate);
	assert.equal(formA.submitButton.disabled, true);
	manager.destroy();
	assert.equal(formA.submitButton.disabled, false);
	resolvers.get("/forms/a/update")({ ok: true });
	await submitE;
});
