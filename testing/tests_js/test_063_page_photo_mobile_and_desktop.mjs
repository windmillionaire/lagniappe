import assert from "node:assert/strict";
import { test } from "node:test";
import { createBrowser } from "../utility/js/environment.mjs";

function buildDropzoneForm({ hasImage = false, aiCreate = true } = {}) {
	const form = document.createElement("form");
	form.dataset.widget = "PagePhoto";
	form.dataset.aiCreate = aiCreate ? "true" : "false";
	form.innerHTML = `
		<div data-role="dropzone" class="rounded-lg relative">
			<div data-role="existing-image" data-visible="${hasImage ? "true" : "false"}">
				${hasImage ? '<img src="/images/example.png" alt="Page image">' : ""}
			</div>
			<div data-role="new-image" data-visible="${hasImage ? "false" : "true"}">
				<p data-role="feedback">drop image here<br>or click to upload</p>
			</div>
		</div>
	`;
	document.body.append(form);
	return form;
}

test("test_page_photo_keeps_generate_cancel_inside_generate_form_and_adds_generate_chip", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });

	const { PagePhoto } = await import("../../src/script/widgets/pagePhoto.ts");

	let syncCalls = 0;
	const makeView = () => ({
		photoBusy: false,
		photoOpen: true,
		photoGenerationReturnOpen: null,
		setPhotoBusy() {},
		cancelPhotoGeneration: async () => {},
		updatePhotoImage: async () => {},
		successfulResponse: () => true,
		isSecondaryCardVisible: () => true,
		syncPhotoControls() {
			syncCalls += 1;
		},
	});

	// Empty dropzone with AI enabled: Paste + Generate chips, no orphaned form-footer / Cancel.
	const form = buildDropzoneForm({ hasImage: false, aiCreate: true });
	const widget = new PagePhoto({
		target: form,
		view: makeView(),
		component: { elt: form, showError() {} },
		endpoints: {
			upload: "/assets/page-1/add-page-image",
			remove: "/assets/page-1/remove-page-image",
			generate: "/assets/page-1/generate-page-image",
		},
	});
	await widget.init();

	assert.equal(
		form.querySelector("[data-role='form-footer']"),
		null,
		"PagePhoto must not mount a detached form-footer that strands Cancel below the dropzone",
	);
	const generatePanel = form.querySelector("[data-role='generate-image']");
	assert.ok(generatePanel);
	assert.equal(generatePanel.dataset.visible, "false");
	const cancelBtn = form.querySelector("button[data-role='cancel']");
	assert.ok(
		cancelBtn && generatePanel.contains(cancelBtn),
		"Cancel button must remain inside the hidden generate-image panel",
	);

	const actions = Array.from(form.querySelectorAll("[data-upload-action]")).map(
		(el) => el.dataset.uploadAction,
	);
	assert.deepEqual(actions, ["paste", "generate"]);

	widget.showGenerateForm({ transition: false });
	assert.equal(generatePanel.dataset.visible, "true");
	assert.ok(syncCalls >= 1);

	widget.hideGenerateForm({ transition: false });
	assert.equal(generatePanel.dataset.visible, "false");

	// Empty dropzone with AI disabled: only Paste chip, no Generate chip.
	const noAiForm = buildDropzoneForm({ hasImage: false, aiCreate: false });
	const noAiWidget = new PagePhoto({
		target: noAiForm,
		view: makeView(),
		component: { elt: noAiForm, showError() {} },
		endpoints: {
			upload: "/assets/page-1/add-page-image",
			remove: "/assets/page-1/remove-page-image",
			generate: "/assets/page-1/generate-page-image",
		},
	});
	await noAiWidget.init();
	const noAiActions = Array.from(
		noAiForm.querySelectorAll("[data-upload-action]"),
	).map((el) => el.dataset.uploadAction);
	assert.deepEqual(noAiActions, ["paste"]);

	// Existing image dropzone: no overlay chips on the image itself.
	const existingForm = buildDropzoneForm({ hasImage: true, aiCreate: true });
	const existingWidget = new PagePhoto({
		target: existingForm,
		view: makeView(),
		component: { elt: existingForm, showError() {} },
		endpoints: {
			upload: "/assets/page-1/add-page-image",
			remove: "/assets/page-1/remove-page-image",
			generate: "/assets/page-1/generate-page-image",
		},
	});
	await existingWidget.init();
	assert.equal(existingForm.querySelectorAll("[data-upload-action]").length, 0);
});

/* @style button.actionRow button.compactCancel */
test("test_image_generate_forms_use_single_row_submit_and_compact_cancel", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });

	const { STYLES } = await import("../../src/script/generated/styles.mjs");
	const { sections } = await import("../../src/script/elements/sections.ts");
	const { uploadElement } = await import("../../src/script/elements/upload.ts");

	const pageForm = sections.generateImageForm();
	const docForm = uploadElement.generateDocumentImage();

	for (const [label, form] of [
		["page image generate", pageForm],
		["document image generate", docForm],
	]) {
		const submitGroup = form.submitGroup;
		assert.equal(
			submitGroup.className,
			STYLES.button.actionRow,
			`${label} must use single-row button.actionRow instead of wrapping`,
		);
		assert.equal(
			submitGroup.classList.contains("flex-wrap"),
			false,
			`${label} submit group must not stack full-width buttons via flex-wrap`,
		);

		const buttons = Array.from(submitGroup.querySelectorAll("button"));
		assert.equal(buttons.length, 2, `${label} should render Generate + Cancel`);
		const [generateBtn, cancelBtn] = buttons;
		assert.equal(generateBtn.dataset.role, "generate");
		assert.equal(generateBtn.type, "submit");
		assert.equal(cancelBtn.dataset.role, "cancel");
		assert.equal(cancelBtn.type, "button");
		assert.equal(cancelBtn.dataset.kind, "default");
		assert.equal(cancelBtn.className, STYLES.button.compactCancel);
		assert.equal(cancelBtn.getAttribute("aria-label"), "Cancel");
		assert.equal(cancelBtn.title, "Cancel");
		assert.ok(
			cancelBtn.querySelector("[data-icon='close']"),
			`${label} cancel button should render the compact close icon`,
		);
	}
});

test("test_page_photo_show_error_uses_semantic_delete_default_class", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });

	const { PagePhoto } = await import("../../src/script/widgets/pagePhoto.ts");

	const makeWidget = (hasImage) => {
		const form = buildDropzoneForm({ hasImage, aiCreate: false });
		return {
			form,
			widget: new PagePhoto({
				target: form,
				view: {
					photoBusy: false,
					photoOpen: true,
					photoGenerationReturnOpen: null,
					setPhotoBusy() {},
					cancelPhotoGeneration: async () => {},
					updatePhotoImage: async () => {},
					successfulResponse: () => true,
				},
				component: { elt: form, showError() {} },
				endpoints: {
					upload: "/assets/page-1/add-page-image",
					remove: "/assets/page-1/remove-page-image",
					generate: "/assets/page-1/generate-page-image",
				},
			}),
		};
	};

	// Empty dropzone: error replaces feedback with semantic text-delete-default class.
	const empty = makeWidget(false);
	await empty.widget.init();
	empty.widget.showError("Upload failed");
	await new Promise((resolve) => setTimeout(resolve, 0));
	const feedbackError = empty.form.querySelector("[data-role='feedback'] span");
	assert.ok(feedbackError);
	assert.equal(feedbackError.textContent, "Upload failed");
	assert.equal(feedbackError.classList.contains("text-delete-default"), true);
	assert.equal(feedbackError.classList.contains("text-delete"), false);
	assert.equal(feedbackError.classList.contains("text-base"), true);
	assert.equal(feedbackError.classList.contains("italic"), true);

	// Existing image dropzone: error renders as [data-role='image-error'] with text-delete-default.
	const existing = makeWidget(true);
	await existing.widget.init();
	existing.widget.showError("Could not remove image");
	existing.widget.showError("Removal failed");
	await new Promise((resolve) => setTimeout(resolve, 0));
	const imageErrors = existing.form.querySelectorAll(
		"[data-role='image-error']",
	);
	assert.equal(imageErrors.length, 1);
	assert.equal(imageErrors[0].textContent, "Removal failed");
	assert.equal(imageErrors[0].classList.contains("text-delete-default"), true);
	assert.equal(imageErrors[0].classList.contains("text-delete"), false);
	existing.widget.hideError();
	assert.equal(existing.form.querySelector("[data-role='image-error']"), null);
});

test("test_page_photo_controls_hide_prompt_on_mobile_and_toggle_mobile_header_menu", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });

	const { default: Page } = await import("../../src/script/views/page.ts");

	const root = document.createElement("div");
	root.innerHTML = `
		<div data-nav="mobile">
			<div data-role="header">
				<span data-role="title">Image</span>
				<span lp-menu="photo" data-role="mobile-photo-menu" data-visible="false">
					<button type="button" data-role="menu-trigger" data-photo-menu="mobile"></button>
				</span>
			</div>
			<button type="button" lp-show="photo:active" hidden></button>
		</div>
		<div id="photo">
			<div data-role="generate-image" data-visible="false"></div>
		</div>
		<div data-role="photo-prompt" data-visible="true">
			<div data-role="photo-empty-actions" data-visible="true">
				<button type="button" data-role="photo-upload"></button>
			</div>
			<div data-role="photo-existing-actions" data-visible="false">
				<button type="button" data-role="photo-toggle">
					<span data-icon="visibility.visible"></span>
					<span data-role="photo-toggle-label">Hide</span>
				</button>
			</div>
		</div>
	`;
	document.body.append(root);

	const page = Object.create(Page.prototype);
	page.elt = root;
	page.mobile = true;
	page.photoHasImage = false;
	page.photoOpen = false;
	page.photoBusy = false;
	page.photoActiveTab = "info";

	// On mobile, Image tab is always available even without an image, and photo-prompt is hidden.
	assert.equal(page.secondaryCard, root.querySelector("#photo"));
	page._syncPhotoControls("info");
	assert.equal(
		root.querySelector("[data-role='photo-prompt']").dataset.visible,
		"false",
	);
	assert.equal(
		root.querySelector("button[lp-show='photo:active']").hidden,
		false,
	);
	assert.equal(
		root.querySelector("[data-role='mobile-photo-menu']").dataset.visible,
		"false",
	);

	// On mobile Image tab with NO image: mobile header menu stays hidden (dropzone handles actions).
	page._syncPhotoControls("photo");
	assert.equal(
		root.querySelector("[data-role='mobile-photo-menu']").dataset.visible,
		"false",
	);

	// On mobile Image tab WITH an image: mobile header menu is visible.
	page.photoHasImage = true;
	page._syncPhotoControls("photo");
	assert.equal(
		root.querySelector("[data-role='mobile-photo-menu']").dataset.visible,
		"true",
	);

	// While Generate form is open on mobile: mobile header menu hides cleanly.
	root.querySelector("[data-role='generate-image']").dataset.visible = "true";
	page._syncPhotoControls("photo");
	assert.equal(
		root.querySelector("[data-role='mobile-photo-menu']").dataset.visible,
		"false",
	);

	// Switching away to Info hides mobile header menu.
	root.querySelector("[data-role='generate-image']").dataset.visible = "false";
	page._syncPhotoControls("info");
	assert.equal(
		root.querySelector("[data-role='mobile-photo-menu']").dataset.visible,
		"false",
	);

	// On desktop, photo-prompt is visible and mobile header menu is hidden.
	page.mobile = false;
	page.photoOpen = true;
	page._syncPhotoControls("info");
	assert.equal(
		root.querySelector("[data-role='photo-prompt']").dataset.visible,
		"true",
	);
	assert.equal(
		root.querySelector("[data-role='mobile-photo-menu']").dataset.visible,
		"false",
	);
});

test("test_page_photo_activation_defers_until_interaction_or_idle_and_skips_readonly", async (t) => {
	createBrowser(t, { url: "https://lagniappe.test/pages/page-1" });
	const { default: Page } = await import("../../src/script/views/page.ts");

	const makePage = (readonly = false) => {
		const root = document.createElement("div");
		const photo = document.createElement("div");
		photo.id = "photo";
		if (readonly) photo.dataset.readonly = "true";
		root.append(photo);
		document.body.append(root);

		const activations = [];
		const component = {
			active: null,
			activate: async (widget) => {
				activations.push(widget);
				component.active = { name: widget };
				return component.active;
			},
		};
		const page = Object.create(Page.prototype);
		page.elt = root;
		page._destroyed = false;
		page.getComponent = (el) => (el === photo ? component : null);
		return { page, photo, component, activations };
	};

	let idleCallback = null;
	let cancelledIdle = 0;
	const testWindow = window;
	const origRequestIdle = testWindow.requestIdleCallback;
	const origCancelIdle = testWindow.cancelIdleCallback;
	testWindow.requestIdleCallback = (cb) => {
		idleCallback = cb;
		return 77;
	};
	testWindow.cancelIdleCallback = (id) => {
		if (id === 77) cancelledIdle += 1;
	};
	t.after(() => {
		testWindow.requestIdleCallback = origRequestIdle;
		testWindow.cancelIdleCallback = origCancelIdle;
	});

	// Readonly #photo does not schedule PagePhoto activation at all.
	const ro = makePage(true);
	ro.page._schedulePhotoActivation(ro.photo);
	assert.equal(idleCallback, null);
	assert.equal(ro.activations.length, 0);

	// Editable #photo schedules deferred activation and activates on pointerenter (cancelling idle).
	const editable = makePage(false);
	editable.page._schedulePhotoActivation(editable.photo);
	assert.equal(editable.activations.length, 0);
	assert.equal(typeof idleCallback, "function");
	editable.photo.dispatchEvent(new window.Event("pointerenter"));
	await Promise.resolve();
	assert.deepEqual(editable.activations, ["PagePhoto"]);
	assert.equal(cancelledIdle, 1);

	// Idle callback activates when no interaction occurs first.
	idleCallback = null;
	const idleCase = makePage(false);
	idleCase.page._schedulePhotoActivation(idleCase.photo);
	assert.equal(idleCase.activations.length, 0);
	idleCallback();
	await Promise.resolve();
	assert.deepEqual(idleCase.activations, ["PagePhoto"]);
});
