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
