import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import ViewComponent from "../../src/script/views/base/component.ts";
import { createBrowser } from "../utility/js/environment.mjs";

function target(name = "Original", loaded = true) {
	const form = document.createElement("form");
	form.dataset.name = name;
	form.dataset.widget = "Example";
	form.dataset.visible = "true";
	form.setAttribute("lp-load", "");
	if (loaded) form.setAttribute("loaded", "");
	const input = document.createElement("input");
	input.name = "name";
	input.value = name;
	form.append(input);
	document.body.append(form);
	return form;
}

const response = (nextTarget) => ({
	html: { querySelector: () => nextTarget },
});

async function setupFormWidget(t, { name = "Original", loaded = true } = {}) {
	createBrowser(t);
	const initialTarget = target(name, loaded);
	const controllers = [];
	let initialize = async () => {};
	class FormController {
		constructor(widget, options = {}) {
			this.widget = widget;
			this.target = options.target ?? widget.target;
			this.destroyed = 0;
			controllers.push(this);
		}

		async init() {
			await initialize(this);
		}

		destroy() {
			this.destroyed = 1;
		}

		syncOfflineState() {}
	}
	const { FormWidget } = await esmock.strict(
		"../../src/script/widgets/base/formWidget.ts",
		{
			"../../src/script/forms/controller.ts": { FormController },
		},
	);
	return {
		controllers,
		widget: new FormWidget({ target: initialTarget, name: "Example" }),
		setInitialize(callback) {
			initialize = callback;
		},
	};
}

test("test_form_shell_waits_for_html_and_visibility_does_not_rebuild", async (t) => {
	const { controllers, widget } = await setupFormWidget(t, {
		name: "",
		loaded: false,
	});
	await widget.init();
	assert.equal(widget.initialized, false);
	assert.equal(widget.form, null);
	widget.updated({ ...response(target("Saved")), updated: false });
	await widget.prereconcile();
	widget.postreconcile();
	assert.equal(widget.initialized, true);
	assert.equal(widget.target.hasAttribute("initialized"), true);
	assert.equal(widget.formData.get("name"), "Saved");
	assert.equal(widget.revisionBaseline, widget.revisionSnapshot());
	const form = widget.form;
	await widget.prereconcile();
	widget.postreconcile();
	assert.equal(widget.form, form);
	assert.equal(controllers.length, 1);
});

test("test_form_replacements_serialize_and_adopt_only_latest_controls", async (t) => {
	const { controllers, widget, setInitialize } = await setupFormWidget(t);
	await widget.init();
	const live = widget.form;
	let release;
	widget.afterMount = (mount) => {
		mount.handles.selector = { target: mount.target };
	};
	setInitialize(async (controller) => {
		if (controller.target.dataset.name === "First") {
			await new Promise((resolve) => {
				release = resolve;
			});
		}
	});
	widget.updated(response(target("First")));
	const first = widget.prereconcile();
	while (!release) await Promise.resolve();
	assert.equal(widget.target.inert, true);
	assert.equal(
		widget._mount.handles.selector,
		undefined,
		"Detached initialization mutated the live widget",
	);
	widget.updated(response(target("Latest")));
	const second = widget.prereconcile();
	release();
	await Promise.all([first, second]);
	await widget.prereconcile();
	assert.equal(
		controllers.length,
		3,
		"Repeated preparation rebuilt the same response",
	);
	assert.equal(controllers[1].destroyed, 1);
	assert.equal(live.destroyed, 0);
	widget.postreconcile();
	assert.equal(widget.formData.get("name"), "Latest");
	assert.equal(widget._mount.handles.selector.target, widget.target);
	assert.equal(live.destroyed, 1);
	assert.equal(widget.form.destroyed, 0);
	assert.equal(widget.target.inert, false);
	assert.equal(widget.revisionBaseline, widget.revisionSnapshot());
	widget.form.widget.markUnsavedState();
	assert.equal(
		widget.unsavedState,
		true,
		"Adopted controller still writes detached state",
	);
});

test("test_form_replacement_keeps_running_operation_and_refreshes_saved_baseline", async (t) => {
	const { widget, setInitialize } = await setupFormWidget(t);
	const scans = [];
	widget.view = {
		ensureDeferredOperations: async () => ({
			scan: (node) => scans.push(node.dataset.operation),
		}),
	};
	setInitialize(async (controller) => {
		controller.renderer = {
			_packageSubmission: () => controller.widget.submission,
		};
	});
	widget.schema = [{ id: "notes", type: "textarea" }];
	widget.submission = { notes: "Previously saved" };
	widget.target.dataset.formState = JSON.stringify({
		revision: "before",
		reviews: [],
		stale_autofill: true,
	});
	widget.initialTarget = widget.target.cloneNode(true);
	await widget.init();
	const operation = {
		key: "new-job",
		revision: 3,
		type: "autofill",
		status: "running",
		terminal: false,
		can_cancel: true,
	};
	widget.lockDeferredOperation({
		operation: operation.key,
		revision: 3,
		status: operation,
	});
	assert.equal(widget.reviewState.stale_autofill, false);
	const next = target("Saved");
	next.dataset.schema = "[]";
	next.innerHTML +=
		'<div lp-edited-marker><span data-role="form-operation"></span><button data-role="autofill-cancel">Cancel autofill</button></div>';
	await widget.applyRevision({
		...response(next),
		schema: widget.schema,
		submission: { notes: "" },
		form_state: { revision: "after", reviews: [], operation: null },
	});
	assert.deepEqual(
		widget._baselineSubmission,
		{ notes: "" },
		"An ordinary saved clear becomes the comparison baseline",
	);
	assert.equal(widget.target.dataset.operation, "new-job");
	assert.equal(widget.reviewState.operation.key, "new-job");
	assert.equal(
		widget.target.querySelector("[data-role=autofill-cancel]").hidden,
		false,
	);
	assert.match(
		widget.target.querySelector("[data-role=form-operation]").textContent,
		/running/,
	);
	assert.ok(
		scans.includes("new-job"),
		"The replacement remains subscribed to its running job",
	);
});

test("test_queued_commit_waits_for_newer_replacement", async (t) => {
	const { widget, setInitialize } = await setupFormWidget(t);
	await widget.init();
	widget.target.inert = true;
	const live = widget.form;
	widget.updated(response(target("First")));
	await widget.prereconcile();
	let release;
	setInitialize(
		async () =>
			await new Promise((resolve) => {
				release = resolve;
			}),
	);
	widget.updated(response(target("Latest")));
	widget.postreconcile();
	assert.equal(widget.form, live, "A superseded preparation was committed");
	const pending = widget.prereconcile();
	while (!release) await Promise.resolve();
	widget.modified = false;
	widget.postreconcile();
	assert.equal(widget.modified, true);
	assert.equal(widget._updated, true);
	assert.equal(
		widget.form,
		live,
		"A queued commit interrupted the latest preparation",
	);
	release();
	await pending;
	widget.postreconcile();
	assert.equal(widget.formData.get("name"), "Latest");
	assert.equal(widget._updated, false);
	assert.equal(
		widget.target.inert,
		true,
		"Replacement lost its prior inert state",
	);
});

test("test_form_discard_and_failure_leave_live_controls_intact", async (t) => {
	const { controllers, widget, setInitialize } = await setupFormWidget(t);
	await widget.init();
	const live = widget.form;
	let release;
	setInitialize(
		async () =>
			await new Promise((resolve) => {
				release = resolve;
			}),
	);
	const pending = widget.prepareReset({ nextTarget: target("Discarded") });
	while (!release) await Promise.resolve();
	widget.discardPreparedReset();
	release();
	await pending;
	assert.equal(widget.commitReset(), false);
	assert.equal(controllers[1].destroyed, 1);
	assert.equal(live.destroyed, 0);
	assert.equal(widget.formData.get("name"), "Original");
	setInitialize(async (controller) => {
		controller.target.querySelector("[name='name']").value =
			"Partially initialized";
		throw new Error("control initialization failed");
	});
	widget.updated(response(target("Failed")));
	await assert.rejects(widget.prereconcile(), /control initialization failed/);
	assert.equal(controllers[2].destroyed, 1);
	assert.equal(live.destroyed, 0);
	assert.equal(widget.target.inert, false);
	assert.equal(widget.commitReset(), false);
	setInitialize(async () => {});
	await widget.prereconcile();
	widget.postreconcile();
	assert.equal(
		widget.formData.get("name"),
		"Failed",
		"Retry reused partially initialized markup",
	);
});

test("test_explicit_revision_reset_can_replace_dirty_form", async (t) => {
	const { widget } = await setupFormWidget(t);
	await widget.init();
	widget.target.querySelector("[name='name']").value = "Local draft";
	widget.markUnsavedState();
	const commit = await widget.prepareRevision(
		response(target("Saved elsewhere")),
	);
	assert.equal(widget.formData.get("name"), "Local draft");
	commit();
	assert.equal(widget.formData.get("name"), "Saved elsewhere");
	assert.equal(widget.unsavedState, false);
	assert.equal(widget.revisionBaseline, widget.revisionSnapshot());
});

test("test_validated_html_initializes_cold_widget_without_rebuilding_loaded_widget", async () => {
	const calls = [];
	const widget = {
		name: "GroupPermissions/one",
		route: "/group",
		initialized: false,
		updated(result) {
			calls.push(result);
		},
	};
	const component = Object.create(ViewComponent.prototype);
	component.active = widget;
	component.view = { load: async () => ({ updated: false }) };
	await component.load(widget);
	assert.equal(calls.length, 1);
	widget.initialized = true;
	await component.load(widget);
	assert.equal(calls.length, 1);
});

test("test_declared_controls_are_lazy_owned_and_cleaned_on_failed_initialization", async (t) => {
	createBrowser(t);
	const controls = [];
	let failure = false;
	let release = null;
	class Control {
		constructor(root, options) {
			Object.assign(this, { root, options, destroyed: 0 });
			controls.push(this);
		}

		async init() {
			if (failure) throw new Error("failed control");
			await new Promise((resolve) => {
				release = resolve;
			});
		}

		destroy() {
			this.destroyed = 1;
		}
	}
	const { initFormControls } = await esmock.p(
		"../../src/script/forms/controls/loader.ts",
		{
			"../../src/script/forms/controls/accessRestrictions.ts": {
				default: Control,
			},
		},
	);
	const { FormController } = await esmock.strict(
		"../../src/script/forms/controller.ts",
		{
			"../../src/script/forms/controls/loader.ts": { initFormControls },
		},
	);
	function root(marked = false) {
		const form = document.createElement("form");
		if (marked) form.dataset.formControl = "access-restrictions";
		return form;
	}
	function makeForm(formTarget, readonly = false) {
		const form = new FormController({ target: formTarget, readonly });
		form._initSubmitButton =
			form._initOfflineState =
			form._initUnsavedState =
				() => {};
		return form;
	}

	await makeForm(root()).init();
	assert.equal(controls.length, 0);
	const form = makeForm(root(true), true);
	const pending = form.init();
	while (!release) await Promise.resolve();
	assert.equal(controls[0].options.readonly, true);
	assert.equal(form.destroyables[0], controls[0]);
	form.destroy();
	release();
	await pending;
	assert.equal(controls[0].destroyed, 1);
	failure = true;
	await assert.rejects(makeForm(root(true)).init(), /failed control/);
	assert.equal(controls[1].destroyed, 1);
});

test("test_form_review_notice_stays_above_expanded_autofill_context", async (t) => {
	createBrowser(t);
	const { FormController } = await import(
		"../../src/script/forms/controller.ts"
	);
	const target = document.createElement("form");
	const submitGroup = document.createElement("div");
	submitGroup.dataset.role = "submit-group";
	const submitButton = submitGroup.appendChild(
		document.createElement("button"),
	);
	submitButton.type = "submit";
	const panel = document.createElement("div");
	panel.dataset.role = "autofill";
	panel.dataset.visible = "true";
	const marker = document.createElement("div");
	marker.setAttribute("lp-edited-marker", "");
	target.append(submitGroup, panel, marker);
	document.body.append(target);
	const controller = new FormController({
		target,
		readonly: false,
		schema: [],
		submitGroup,
		submitButton,
	});
	controller._initSubmitButton =
		controller._initOfflineState =
		controller._initUnsavedState =
			() => {};
	await controller.init();
	const footer = target.querySelector(":scope > [data-role='form-footer']");
	const inner = footer?.querySelector(":scope > .form-footer-inner");
	assert.ok(footer?.classList.contains("form-footer"));
	assert.ok(inner);
	assert.deepEqual(Array.from(inner.children), [marker, panel, submitGroup]);
	assert.equal(marker.nextElementSibling, panel);
	assert.equal(panel.dataset.visible, "true");
	const error = controller.error;
	assert.equal(error.parentElement, inner);
	assert.equal(error.nextElementSibling, submitGroup);
});

test("test_form_footer_skips_nested_subforms_and_toolbar_option_forms", async (t) => {
	createBrowser(t);
	const { FormController } = await import(
		"../../src/script/forms/controller.ts"
	);
	const subformTarget = document.createElement("div");
	subformTarget.dataset.role = "autofill";
	const subSubmit = subformTarget.appendChild(document.createElement("button"));
	subSubmit.type = "submit";
	document.body.append(subformTarget);
	const subController = new FormController({
		target: subformTarget,
		submitButton: subSubmit,
	});
	subController._initSubmitButton =
		subController._initOfflineState =
		subController._initUnsavedState =
			() => {};
	await subController.init();
	assert.equal(subformTarget.querySelector("[data-role='form-footer']"), null);

	const optionForm = document.createElement("form");
	optionForm.dataset.option = "addLink";
	const optionSubmit = optionForm.appendChild(document.createElement("button"));
	optionSubmit.type = "submit";
	document.body.append(optionForm);
	const optionController = new FormController({
		target: optionForm,
		submitButton: optionSubmit,
	});
	optionController._initSubmitButton =
		optionController._initOfflineState =
		optionController._initUnsavedState =
			() => {};
	await optionController.init();
	assert.equal(optionForm.querySelector("[data-role='form-footer']"), null);
});

test("test_autofill_panel_pins_submit_row_and_tracks_mobile_keyboard_inset", async (t) => {
	createBrowser(t);
	const { AutofillUpload } = await import(
		"../../src/script/elements/autofill.ts"
	);

	const listeners = new Map();
	const fakeViewport = {
		height: 844,
		offsetTop: 0,
		scale: 1,
		addEventListener(type, fn) {
			const set = listeners.get(type) ?? new Set();
			set.add(fn);
			listeners.set(type, set);
		},
		removeEventListener(type, fn) {
			listeners.get(type)?.delete(fn);
		},
		emit(type) {
			for (const fn of listeners.get(type) ?? []) fn();
		},
	};
	Object.defineProperty(window, "innerHeight", {
		configurable: true,
		value: 844,
	});
	Object.defineProperty(window, "visualViewport", {
		configurable: true,
		value: fakeViewport,
	});

	const form = document.createElement("form");
	const footer = document.createElement("div");
	footer.dataset.role = "form-footer";
	const inner = document.createElement("div");
	inner.className = "form-footer-inner";

	const submitGroup = document.createElement("div");
	submitGroup.dataset.role = "submit-group";
	const showBtn = document.createElement("button");
	showBtn.type = "button";
	showBtn.dataset.role = "show-autofill";
	submitGroup.append(showBtn);

	const panel = document.createElement("div");
	panel.dataset.role = "autofill";
	panel.dataset.visible = "false";
	const autofillSubmitGroup = document.createElement("div");
	autofillSubmitGroup.dataset.role = "autofill-submit-group";
	const autofillSubmit = document.createElement("button");
	autofillSubmit.type = "submit";
	autofillSubmit.dataset.role = "autofill-submit";
	const cancelBtn = document.createElement("button");
	cancelBtn.type = "button";
	cancelBtn.dataset.role = "cancel-autofill";
	autofillSubmitGroup.append(autofillSubmit, cancelBtn);
	panel.append(autofillSubmitGroup);

	inner.append(panel, submitGroup);
	footer.append(inner);
	form.append(footer);
	document.body.append(form);

	const toggled = [];
	const autofill = new AutofillUpload({
		target: panel,
		parent: {
			target: form,
			form: {
				toggleSubForm(sub) {
					toggled.push(sub ?? null);
				},
			},
		},
	});
	await autofill.init();

	// Open autofill panel.
	await autofill._click(
		new window.MouseEvent("click", { bubbles: true, cancelable: true }),
	);
	assert.equal(panel.dataset.visible, "false");

	const showEvent = new window.MouseEvent("click", {
		bubbles: true,
		cancelable: true,
	});
	Object.defineProperty(showEvent, "target", { value: showBtn });
	await autofill._click(showEvent);

	assert.equal(panel.dataset.visible, "true");
	assert.equal(toggled.at(-1), autofill);
	const contextEl = panel.querySelector("[data-role='autofill-context']");
	assert.ok(contextEl);
	assert.equal(panel.lastElementChild, autofillSubmitGroup);
	assert.equal(
		Boolean(
			contextEl.compareDocumentPosition(autofillSubmitGroup) &
				window.Node.DOCUMENT_POSITION_FOLLOWING,
		),
		true,
	);
	assert.equal(footer.style.getPropertyValue("--autofill-keyboard-inset"), "");
	assert.equal(listeners.get("resize")?.size, 1);

	// Simulate an iOS overlay virtual keyboard reducing visualViewport height.
	fakeViewport.height = 520;
	fakeViewport.offsetTop = 0;
	fakeViewport.emit("resize");
	assert.equal(
		footer.style.getPropertyValue("--autofill-keyboard-inset"),
		"324px",
	);

	// Pinch zoom must not trigger a keyboard inset lift.
	fakeViewport.scale = 1.5;
	fakeViewport.emit("resize");
	assert.equal(footer.style.getPropertyValue("--autofill-keyboard-inset"), "");

	// Restoring scale re-applies the keyboard inset; resetting a file while open keeps it bound.
	fakeViewport.scale = 1;
	fakeViewport.emit("resize");
	assert.equal(
		footer.style.getPropertyValue("--autofill-keyboard-inset"),
		"324px",
	);
	autofill.reset();
	assert.equal(listeners.get("resize")?.size, 1);
	assert.equal(
		footer.style.getPropertyValue("--autofill-keyboard-inset"),
		"324px",
	);

	// Closing via cancel clears the keyboard inset and detaches viewport listeners.
	const cancelEvent = new window.MouseEvent("click", {
		bubbles: true,
		cancelable: true,
	});
	Object.defineProperty(cancelEvent, "target", { value: cancelBtn });
	await autofill._click(cancelEvent);
	assert.equal(panel.dataset.visible, "false");
	assert.equal(footer.style.getPropertyValue("--autofill-keyboard-inset"), "");
	assert.equal(listeners.get("resize")?.size, 0);

	// Post-submit hide + reset also clears any active keyboard inset cleanly.
	await autofill._click(showEvent);
	assert.equal(
		footer.style.getPropertyValue("--autofill-keyboard-inset"),
		"324px",
	);
	panel.dataset.visible = "false";
	autofill.reset();
	assert.equal(footer.style.getPropertyValue("--autofill-keyboard-inset"), "");
	assert.equal(listeners.get("resize")?.size, 0);

	autofill.destroy();
});

test("test_google_signin_width_matches_login_card_without_overflow", async (t) => {
	createBrowser(t);
	const { computeGoogleSignInWidth, syncGoogleSignInButtonWidths } =
		await import("../../src/script/login.ts");

	assert.equal(computeGoogleSignInWidth(1280), 398);
	assert.equal(computeGoogleSignInWidth(390), 308);
	assert.equal(computeGoogleSignInWidth(360), 278);
	assert.equal(computeGoogleSignInWidth(280), 240);

	const root = document.createElement("div");
	root.innerHTML =
		'<div class="g_id_signin" data-width="280"></div><div class="g_id_signin" data-width="280"></div>';
	assert.equal(syncGoogleSignInButtonWidths(root, 1280), 398);
	for (const node of root.querySelectorAll(".g_id_signin")) {
		assert.equal(node.getAttribute("data-width"), "398");
	}
	assert.equal(syncGoogleSignInButtonWidths(root, 390), 308);
	for (const node of root.querySelectorAll(".g_id_signin")) {
		assert.equal(node.getAttribute("data-width"), "308");
	}
});

test("test_form_controller_submitting_state_waits_for_submit_event_and_cleans_up", async (t) => {
	createBrowser(t);
	const { FormController } = await import(
		"../../src/script/forms/controller.ts"
	);
	const form = document.body.appendChild(document.createElement("form"));
	const required = form.appendChild(document.createElement("input"));
	required.required = true;
	const submitButton = form.appendChild(document.createElement("button"));
	submitButton.type = "submit";

	const controller = new FormController({
		target: form,
		submitButton,
		messages: { submit: "Save", submitting: "Saving…" },
	});
	await controller.init();

	// Raw click without a passing submit event (e.g. blocked by HTML5 validation)
	// must not flip the button into a stuck "Saving…" state.
	submitButton.dispatchEvent(
		new window.MouseEvent("click", { bubbles: true, cancelable: true }),
	);
	assert.equal(
		submitButton.querySelector("[data-role='text']").textContent,
		"Save",
	);

	form.dispatchEvent(
		new window.Event("submit", { bubbles: true, cancelable: true }),
	);
	assert.equal(
		submitButton.querySelector("[data-role='text']").textContent,
		"Saving…",
	);

	controller.destroy();
	controller.setSubmitButton({ message: "submit" });
	form.dispatchEvent(
		new window.Event("submit", { bubbles: true, cancelable: true }),
	);
	assert.equal(
		submitButton.querySelector("[data-role='text']").textContent,
		"Save",
	);
});

test("test_signature_reset_button_is_non_submit_and_destroy_cancels_debounced_save", async (t) => {
	createBrowser(t);
	class StubObserver {
		observe() {}
		disconnect() {}
	}
	const prevIO = globalThis.IntersectionObserver;
	const prevRO = globalThis.ResizeObserver;
	globalThis.IntersectionObserver = StubObserver;
	globalThis.ResizeObserver = StubObserver;
	t.after(() => {
		globalThis.IntersectionObserver = prevIO;
		globalThis.ResizeObserver = prevRO;
	});

	const { SignatureElement } = await import(
		"../../src/script/elements/signature.ts"
	);
	const element = new SignatureElement(
		{ id: "sig-form", readonly: false },
		{ id: "sig", type: "signature", title: "Signature" },
		null,
	);
	const edit = document.body.appendChild(element.edit);
	const resetButton = edit.querySelector("[data-role='reset-signature']");
	assert.equal(resetButton.type, "button");
	assert.equal(resetButton.getAttribute("aria-label"), "Clear signature");

	let saveCalled = 0;
	element.signature.saveSignature = async () => {
		saveCalled += 1;
	};
	element.signature.debouncedSave();
	element.destroy();
	await new Promise((resolve) => setTimeout(resolve, 350));
	assert.equal(saveCalled, 0);
});

test("test_form_controller_synchronizes_aria_invalid_and_describedby_without_premature_errors", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	const { FormController } = await import(
		"../../src/script/forms/controller.ts"
	);

	const form = document.createElement("form");
	form.innerHTML = `
		<div class="form-field" data-field-id="email">
			<input type="email" name="email" required aria-describedby="email-hint" />
			<span id="email-hint">Work email</span>
			<span data-role="field-error">Enter a valid email</span>
		</div>
		<div class="form-field" data-field-id="server-flagged">
			<input type="text" name="code" aria-invalid="true" value="bad" />
		</div>
	`;
	document.body.append(form);

	const controller = new FormController({ target: form, readonly: false });
	controller._initSubmitButton =
		controller._initOfflineState =
		controller._initUnsavedState =
			() => {};
	await controller.init();

	const email = form.querySelector("input[name='email']");
	const fieldError = form.querySelector("[data-role='field-error']");
	const serverField = form.querySelector("input[name='code']");

	// Initial load: required empty field is aria-invalid="false"; server-set aria-invalid="true" preserved.
	assert.equal(email.getAttribute("aria-invalid"), "false");
	assert.equal(email.getAttribute("aria-describedby"), "email-hint");
	assert.equal(serverField.getAttribute("aria-invalid"), "true");

	// Blurring an untouched empty required field does not prematurely flag invalid.
	email.dispatchEvent(new window.Event("blur"));
	assert.equal(email.getAttribute("aria-invalid"), "false");

	// Typing an invalid value and blurring marks aria-invalid="true" and links field-error while keeping hint.
	email.value = "not-an-email";
	email.dispatchEvent(new window.Event("input", { bubbles: true }));
	email.dispatchEvent(new window.Event("blur"));
	assert.equal(email.getAttribute("aria-invalid"), "true");
	assert.ok(fieldError.id);
	assert.equal(
		email.getAttribute("aria-describedby"),
		`email-hint ${fieldError.id}`,
	);

	// Fixing the value clears aria-invalid and unlinks field-error live on input.
	email.value = "user@example.com";
	email.dispatchEvent(new window.Event("input", { bubbles: true }));
	assert.equal(email.getAttribute("aria-invalid"), "false");
	assert.equal(email.getAttribute("aria-describedby"), "email-hint");

	// Native invalid event (e.g., failed submit) immediately marks aria-invalid="true".
	email.value = "";
	email.dispatchEvent(new window.Event("invalid", { cancelable: true }));
	assert.equal(email.getAttribute("aria-invalid"), "true");
	assert.equal(
		email.getAttribute("aria-describedby"),
		`email-hint ${fieldError.id}`,
	);

	// Server-flagged field stays invalid on blur, then clears once edited to a valid value.
	serverField.dispatchEvent(new window.Event("blur"));
	assert.equal(serverField.getAttribute("aria-invalid"), "true");
	serverField.value = "fixed";
	serverField.dispatchEvent(new window.Event("input", { bubbles: true }));
	assert.equal(serverField.getAttribute("aria-invalid"), "false");

	// Form reset clears invalid state and unlinks field-error.
	form.dispatchEvent(new window.Event("reset", { bubbles: true }));
	await Promise.resolve();
	assert.equal(email.getAttribute("aria-invalid"), "false");
	assert.equal(email.getAttribute("aria-describedby"), "email-hint");

	// Form error container exposes polite live region semantics.
	const errorBanner = controller.error;
	assert.equal(errorBanner.getAttribute("role"), "status");
	assert.equal(errorBanner.getAttribute("aria-live"), "polite");
	assert.equal(errorBanner.getAttribute("aria-atomic"), "true");
	assert.ok(errorBanner.id);

	controller.destroy();
});

test("test_form_widget_subclasses_use_explicit_mount_builders_not_fragment_getters", async (t) => {
	createBrowser(t);
	const { WIDGETS } = await import("../../src/script/widgets/loader.ts");
	const { FormWidget } = await import(
		"../../src/script/widgets/base/formWidget.ts"
	);

	const offenders = [];
	for (const [name, load] of Object.entries(WIDGETS)) {
		const mod = await load();
		const WidgetClass = mod[name];
		if (!(WidgetClass?.prototype instanceof FormWidget)) continue;
		for (const prop of ["html", "prepend", "append"]) {
			let proto = WidgetClass.prototype;
			while (proto && proto !== Object.prototype) {
				const descriptor = Object.getOwnPropertyDescriptor(proto, prop);
				if (descriptor?.get) {
					offenders.push(`${name}.${prop}`);
					break;
				}
				proto = Object.getPrototypeOf(proto);
			}
		}
	}
	assert.deepEqual(
		offenders,
		[],
		`FormWidget subclasses must use buildHtml/buildPrepend/buildAppend instead of getters: ${offenders.join(", ")}`,
	);
});

test("test_task_form_build_prepend_registers_listeners_on_mount_disposables", async (t) => {
	createBrowser(t, {
		html: `
			<form data-widget="TaskForm" data-key="task-1">
				<div data-role="archived-submission-controls">
					<button type="button" data-role="load-archived-submission" data-route="/archived"></button>
					<div data-role="archived-submission-detail" hidden></div>
				</div>
				<div data-role="original-completion-controls">
					<button type="button" data-role="view-original-completion" data-route="/original"></button>
					<div data-role="completion-submission-options">
						<input type="radio" name="completion_submission" value="original" />
					</div>
					<div data-role="original-completion-detail" hidden></div>
				</div>
			</form>
		`,
	});
	const { TaskForm } = await import("../../src/script/widgets/taskForm.ts");
	const target = document.querySelector("[data-widget='TaskForm']");
	const widget = new TaskForm({
		target,
		name: "TaskForm",
		key: "task-1",
	});

	let archivedClicks = 0;
	let originalClicks = 0;
	let optionChanges = 0;
	widget._showArchivedSubmission = () => {
		archivedClicks += 1;
	};
	widget._showOriginalCompletion = () => {
		originalClicks += 1;
	};
	widget._selectCompletionSubmission = () => {
		optionChanges += 1;
	};

	const mount = widget._ensureMount();
	widget.buildPrepend(mount);

	const archivedBtn = target.querySelector(
		"[data-role='load-archived-submission']",
	);
	const originalBtn = target.querySelector(
		"[data-role='view-original-completion']",
	);
	const radio = target.querySelector("input[name='completion_submission']");

	archivedBtn.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
	originalBtn.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
	radio.dispatchEvent(new window.Event("change", { bubbles: true }));
	assert.deepEqual([archivedClicks, originalClicks, optionChanges], [1, 1, 1]);

	widget.destroy();

	archivedBtn.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
	originalBtn.dispatchEvent(new window.MouseEvent("click", { bubbles: true }));
	radio.dispatchEvent(new window.Event("change", { bubbles: true }));
	assert.deepEqual(
		[archivedClicks, originalClicks, optionChanges],
		[1, 1, 1],
		"TaskForm prepend listeners must be removed when mount disposables are disposed",
	);
});

test("test_page_form_detached_mount_builder_isolates_handles_and_disposables", async (t) => {
	const markup = `
		<form data-widget="CreatePage" data-name="Live Page" data-description="Live desc">
			<div data-role="related-forms">
				<button type="button" data-role="related-form" data-form-id="form-1" data-details='{"id":"form-1","name":"Checklist"}'>Checklist</button>
			</div>
			<button type="button" data-action="select-form" data-index="form" data-title="Form" data-kind="form"></button>
		</form>
	`;
	createBrowser(t, { html: markup });
	const { CreatePage } = await import("../../src/script/widgets/pageInfo.ts");
	const { Disposables } = await import(
		"../../src/script/shared/disposables.ts"
	);

	const liveTarget = document.querySelector("[data-widget='CreatePage']");
	const widget = new CreatePage({
		target: liveTarget,
		name: "CreatePage",
		key: "page-1",
	});
	const liveMount = widget._ensureMount();
	widget.buildHtml(liveMount);
	const liveFormSelect = widget.formSelect;
	const liveDisposablesCount = liveMount.disposables.size;
	assert.ok(liveFormSelect);
	assert.ok(liveDisposablesCount > 0);

	// Build fragments against a detached mount without mutating the live mount.
	const detachedTarget = document.createElement("form");
	detachedTarget.innerHTML = liveTarget.innerHTML;
	detachedTarget.dataset.name = "Detached Page";
	const detachedMount = {
		target: detachedTarget,
		initialTarget: null,
		form: null,
		disposables: new Disposables(),
		destroyables: [],
		initialized: false,
		loaded: undefined,
		reviewBar: null,
		migrationNotice: null,
		revisionBaseline: null,
		baselineSubmission: {},
		schema: null,
		submission: null,
		handles: {},
	};

	const fragments = widget.buildHtml(detachedMount);
	assert.equal(fragments.length, 5);
	assert.equal(
		widget.formSelect,
		liveFormSelect,
		"building a detached mount must not overwrite live widget.formSelect",
	);
	assert.equal(
		liveMount.disposables.size,
		liveDisposablesCount,
		"building a detached mount must not add listeners to live mount disposables",
	);
	assert.ok(detachedMount.handles.formSelect);
	assert.notEqual(detachedMount.handles.formSelect, liveFormSelect);
	assert.ok(detachedMount.disposables.size > 0);

	detachedMount.disposables.dispose();
	for (const item of detachedMount.destroyables) item.destroy?.();
	widget.destroy();
});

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

test("test_form_controller_ignores_transient_picker_inputs_for_unsaved_state", async (t) => {
	createBrowser(t, {
		html: `<form>
				<input type="text" name="name" value="Reviewers">
				<input type="text" data-role="permission-picker" name="pages-picker">
				<input type="text" data-role="restrict-group-input" name="group-picker">
				<button type="submit">Update</button>
			</form>`,
	});
	const { FormController } = await import(
		"../../src/script/forms/controller.ts"
	);
	const formElt = document.querySelector("form");
	const widget = {
		target: formElt,
		readonly: false,
		unsavedState: false,
		markUnsavedState() {
			this.unsavedState = true;
		},
		clearUnsavedState() {
			this.unsavedState = false;
		},
	};
	const controller = new FormController(widget);
	const permissionPicker = formElt.querySelector(
		"[data-role='permission-picker']",
	);
	const restrictPicker = formElt.querySelector(
		"[data-role='restrict-group-input']",
	);
	const nameInput = formElt.querySelector("[name='name']");

	controller.markUnsavedState({ target: permissionPicker });
	assert.equal(widget.unsavedState, false);

	controller.markUnsavedState({ target: restrictPicker });
	assert.equal(widget.unsavedState, false);

	controller.markUnsavedState({ target: nameInput });
	assert.equal(widget.unsavedState, true);

	controller.clearUnsavedState();
	assert.equal(widget.unsavedState, false);

	controller.markUnsavedState();
	assert.equal(widget.unsavedState, true);
});

test("test_signature_and_native_field_clears_emit_change_and_mark_form_unsaved", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	class StubObserver {
		observe() {}
		disconnect() {}
	}
	const prevIO = globalThis.IntersectionObserver;
	const prevRO = globalThis.ResizeObserver;
	globalThis.IntersectionObserver = StubObserver;
	globalThis.ResizeObserver = StubObserver;
	t.after(() => {
		globalThis.IntersectionObserver = prevIO;
		globalThis.ResizeObserver = prevRO;
	});

	const [
		{ FormController },
		{ InputElement },
		{ TextareaElement },
		{ RadioElement },
		{ LinkElement },
		{ SignatureElement },
	] = await Promise.all([
		import("../../src/script/forms/controller.ts"),
		import("../../src/script/elements/input.ts"),
		import("../../src/script/elements/textarea.ts"),
		import("../../src/script/elements/radio.ts"),
		import("../../src/script/elements/link.ts"),
		import("../../src/script/elements/signature.ts"),
	]);

	const form = document.createElement("form");
	const submitButton = document.createElement("button");
	submitButton.type = "submit";
	form.append(submitButton);
	document.body.append(form);

	const renderer = { id: "dirty-form", readonly: false, kind: "page" };
	const inputEl = new InputElement(
		renderer,
		{ id: "title", type: "input", title: "Title" },
		"Initial",
	);
	const bareInputEl = new InputElement(
		renderer,
		{ id: "bare", type: "input" },
		"Bare value",
	);
	const textareaEl = new TextareaElement(
		renderer,
		{ id: "notes", type: "textarea", title: "Notes" },
		"Some notes",
	);
	const radioEl = new RadioElement(
		renderer,
		{
			id: "choice",
			type: "radio",
			title: "Choice",
			options: [
				{ value: "a", label: "A" },
				{ value: "b", label: "B" },
			],
		},
		"a",
	);
	const linkEl = new LinkElement(
		renderer,
		{ id: "ext", type: "link", title: "External", location: "out" },
		{ url: "https://example.com", title: "Example" },
	);
	const signatureEl = new SignatureElement(
		renderer,
		{ id: "sig", type: "signature", title: "Signature" },
		null,
	);

	form.prepend(
		inputEl.edit,
		bareInputEl.edit,
		textareaEl.edit,
		radioEl.edit,
		linkEl.edit,
		signatureEl.edit,
	);

	const widget = {
		target: form,
		submitButton,
		readonly: false,
		unsavedState: false,
		markUnsavedState() {
			this.unsavedState = true;
		},
		clearUnsavedState() {
			this.unsavedState = false;
		},
	};
	const controller = new FormController(widget);
	controller._initUnsavedState();

	let inputCount = 0;
	let changeCount = 0;
	form.addEventListener("input", () => {
		inputCount += 1;
	});
	form.addEventListener("change", () => {
		changeCount += 1;
	});

	const resetCounts = () => {
		controller.clearUnsavedState();
		inputCount = 0;
		changeCount = 0;
	};

	// Seed a drawn signature first so clear() has a value to remove.
	const signaturePad = signatureEl.edit.querySelector(
		"[data-role='signature']",
	);
	signaturePad.dispatchEvent(new CustomEvent("updated", { bubbles: true }));
	assert.equal(widget.unsavedState, true, "signature draw marks form unsaved");
	assert.equal(inputCount, 1);
	assert.equal(changeCount, 1);

	for (const [label, el] of [
		["input", inputEl],
		["bare input", bareInputEl],
		["textarea", textareaEl],
		["link", linkEl],
		["signature", signatureEl],
	]) {
		resetCounts();
		el.clear();
		assert.equal(
			widget.unsavedState,
			true,
			`${label} clear marks form unsaved`,
		);
		assert.ok(inputCount >= 1, `${label} clear emits bubbling input`);
		assert.ok(changeCount >= 1, `${label} clear emits bubbling change`);

		resetCounts();
		el.clear();
		assert.equal(
			widget.unsavedState,
			false,
			`${label} second clear does not re-dirty form`,
		);
		assert.equal(inputCount, 0);
		assert.equal(changeCount, 0);
	}

	resetCounts();
	radioEl.clear();
	assert.equal(widget.unsavedState, true, "radio clear marks form unsaved");
	assert.equal(changeCount, 1, "radio clear emits a single bubbling change");

	resetCounts();
	radioEl.clear();
	assert.equal(widget.unsavedState, false, "radio second clear is silent");
	assert.equal(changeCount, 0);

	// Drawing a signature (including redrawing over an existing value) marks unsaved.
	resetCounts();
	signaturePad.dispatchEvent(new CustomEvent("updated", { bubbles: true }));
	assert.equal(widget.unsavedState, true);
	assert.equal(inputCount, 1);
	assert.equal(changeCount, 1);

	resetCounts();
	signaturePad.dispatchEvent(new CustomEvent("updated", { bubbles: true }));
	assert.equal(widget.unsavedState, true, "redraw still marks form unsaved");
	assert.equal(inputCount, 1);
	assert.equal(changeCount, 1);

	controller.destroy();
	signatureEl.destroy();
});
