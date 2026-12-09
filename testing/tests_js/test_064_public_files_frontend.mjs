import assert from "node:assert/strict";
import { test } from "node:test";
import { createBrowser } from "../utility/js/environment.mjs";

function stubBrowserGlobals(t) {
	window.matchMedia = () => ({
		matches: false,
		addEventListener() {},
		removeEventListener() {},
	});
	class FakeIntersectionObserver {
		observe() {}
		disconnect() {}
	}
	const prevGlobal = globalThis.IntersectionObserver;
	globalThis.IntersectionObserver = FakeIntersectionObserver;
	window.IntersectionObserver = FakeIntersectionObserver;
	t.after(() => {
		globalThis.IntersectionObserver = prevGlobal;
	});
}

test("test_document_settings_adapts_copy_for_public_files", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/files/file-1",
		html: `
			<form data-widget="DocumentSettings"
			      data-entity-label="file"
			      data-directory-default-label="Public Files"
			      data-url="/files/public/abc123"
			      data-public-settings='{"allow_indexing":true,"show_in_directory":true,"title":"Public Guide"}'
			      data-preview-images='[]'
			      data-directory-categories='[{"id":"cat-1","name":"Guides"}]'
			      data-site-indexing="true"
			      data-site-image="/images/logo-512x512.png">
				<button type="submit"></button>
			</form>
		`,
	});
	stubBrowserGlobals(t);

	const copiedUrls = [];
	Object.defineProperty(navigator, "clipboard", {
		configurable: true,
		value: {
			async writeText(text) {
				copiedUrls.push(text);
			},
		},
	});

	const { DocumentSettings } = await import(
		"../../src/script/widgets/documentSettings.ts"
	);
	const form = document.querySelector("form[data-widget='DocumentSettings']");
	const widget = new DocumentSettings({ target: form, kind: "file" });

	assert.equal(widget.messages.submit, "Update Public File");
	const [status, visibility, discovery] = widget.html;
	form.prepend(status, visibility, discovery);
	assert.match(status.textContent, /This file is public/);
	assert.match(status.textContent, /\/files\/public\/abc123/);
	assert.equal(discovery.hidden, false);
	assert.match(discovery.textContent, /Show this file on the public homepage/);
	assert.match(
		discovery.textContent,
		/Allow this file to appear in search results/,
	);
	assert.match(
		discovery.textContent,
		/Only categories already attached to this file's page are available/,
	);
	const titleInput = discovery.querySelector("input[name='public-title']");
	assert.equal(titleInput?.placeholder, "Uses the file name when blank");
	const descInput = discovery.querySelector(
		"textarea[name='public-description']",
	);
	assert.equal(descInput?.placeholder, "Uses the file summary when blank");

	// Copy link button copies the absolute URL and updates feedback.
	const copyButton = status.querySelector(
		"button[data-role='copy-public-link']",
	);
	assert.ok(copyButton);
	copyButton.click();
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.deepEqual(copiedUrls, ["https://lagniappe.test/files/public/abc123"]);
	assert.equal(
		copyButton.querySelector("[data-role='copy-label']")?.textContent,
		"Copied",
	);
	assert.equal(
		status.querySelector("[data-role='copy-status']")?.textContent,
		"Public link copied",
	);

	// Unchecking homepage visibility hides directory placement without touching search indexing.
	const showOnHome = discovery.querySelector("input[name='show-in-directory']");
	const placement = discovery.querySelector(
		"[data-role='directory-placement']",
	);
	const allowIndexing = discovery.querySelector("input[name='allow-indexing']");
	assert.equal(placement?.hidden, false);
	showOnHome.checked = false;
	showOnHome.dispatchEvent(new Event("change", { bubbles: true }));
	assert.equal(placement?.hidden, true);
	assert.equal(allowIndexing?.checked, true);

	// Switching to Private hides public options; switching back to Public reveals them.
	const privateRadio = visibility.querySelector(
		"input[name='visibility'][value='private']",
	);
	const publicRadio = visibility.querySelector(
		"input[name='visibility'][value='public']",
	);
	privateRadio.checked = true;
	visibility.dispatchEvent(new Event("change", { bubbles: true }));
	assert.equal(discovery.hidden, true);
	publicRadio.checked = true;
	visibility.dispatchEvent(new Event("change", { bubbles: true }));
	assert.equal(discovery.hidden, false);
	widget.destroy();
});

test("test_file_view_hides_expand_button_while_publishing_settings_are_open", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/files/file-1",
		html: `
			<div lp-view data-kind="file" data-default-tab="preview">
				<button type="button" data-role="preview-expand" data-visible="false">
					<span data-role="preview-expand-label">Expand</span>
				</button>
				<div id="tabs">
					<div id="preview" lp-component data-tab="true" data-visible="true" data-fullscreen="false">
						<form data-widget="DocumentSettings" data-visible="false"></form>
					</div>
				</div>
			</div>
		`,
	});
	stubBrowserGlobals(t);

	const { default: FileView } = await import("../../src/script/views/file.ts");
	const viewRoot = document.querySelector("[lp-view]");
	const view = new FileView(viewRoot);
	const expandButton = viewRoot.querySelector(
		"button[data-role='preview-expand']",
	);
	const settingsForm = viewRoot.querySelector(
		"[data-widget='DocumentSettings']",
	);

	// Attach observer to #preview directly (same as init()) so form replacement is covered.
	const preview = view.previewTab;
	view._settingsObserver = new MutationObserver(() => {
		view._syncPreviewExpand();
	});
	view._settingsObserver.observe(preview, {
		attributes: true,
		attributeFilter: ["data-visible"],
		subtree: true,
		childList: true,
	});
	t.after(() => view._settingsObserver?.disconnect());

	view._syncPreviewExpand("preview");
	assert.equal(expandButton.dataset.visible, "true");

	view._setPreviewExpanded(true);
	assert.equal(view._previewExpanded, true);

	// Simulate FormWidget replacing the DocumentSettings node when opening/updating.
	const replacedForm = settingsForm.cloneNode(true);
	replacedForm.dataset.visible = "true";
	settingsForm.replaceWith(replacedForm);
	await Promise.resolve();
	assert.equal(expandButton.dataset.visible, "false");
	assert.equal(view._previewExpanded, false);

	// Closing the replaced form must restore Expand.
	replacedForm.dataset.visible = "false";
	await Promise.resolve();
	assert.equal(expandButton.dataset.visible, "true");
});

test("test_public_page_lazy_boots_pdf_preview_only_when_present", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/files/public/pdf456",
		html: `<div id="content"></div>`,
	});

	const { initializePublicPdfPreview } = await import(
		"../../src/script/public.ts"
	);

	let calls = 0;
	const loadPreview = async () => ({
		PDFPreview: class {
			init() {
				calls += 1;
			}
			postreconcile() {
				calls += 10;
			}
		},
	});

	assert.equal(initializePublicPdfPreview(document, loadPreview), false);
	assert.equal(calls, 0);

	const pdfHost = document.createElement("div");
	pdfHost.dataset.widget = "PDFPreview";
	document.body.appendChild(pdfHost);

	assert.equal(await initializePublicPdfPreview(document, loadPreview), true);
	assert.equal(calls, 11);
});
