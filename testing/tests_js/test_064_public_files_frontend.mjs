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
	const [status, visibility, discovery] = widget.buildHtml();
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

test("test_document_settings_shows_targeted_hints_when_site_homepage_or_indexing_off", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/pages/page-1",
		html: `
			<form data-widget="DocumentSettings"
			      data-entity-label="page"
			      data-directory-default-label="Public Pages"
			      data-url="/pages/public/abc123"
			      data-public-settings='{"allow_indexing":true,"show_in_directory":true}'
			      data-preview-images='[]'
			      data-directory-categories='[]'
			      data-site-directory="false"
			      data-site-indexing="true"
			      data-site-image="/images/logo-512x512.png">
				<button type="submit"></button>
			</form>
		`,
	});
	stubBrowserGlobals(t);

	const { DocumentSettings } = await import(
		"../../src/script/widgets/documentSettings.ts"
	);
	const form = document.querySelector("form[data-widget='DocumentSettings']");
	const widget = new DocumentSettings({ target: form, kind: "page" });
	const [_status, _visibility, discovery] = widget.buildHtml();

	assert.match(
		discovery.textContent,
		/if the public homepage is enabled in Site Settings/,
	);
	assert.doesNotMatch(
		discovery.textContent,
		/if search indexing is enabled in Site Settings/,
	);
	widget.destroy();
});

test("test_public_page_lazy_boots_toc_and_tracks_active_heading", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/pages/public/tocdoc1",
		html: `<div id="content"></div>`,
	});

	const { initializePublicToc: lazyBootToc } = await import(
		"../../src/script/public.ts"
	);
	let loaded = 0;
	const loadToc = async () => {
		loaded += 1;
		return await import("../../src/script/shared/publicToc.ts");
	};

	// Without [data-role="public-toc"], nothing is loaded.
	assert.equal(lazyBootToc(document, loadToc), false);
	assert.equal(loaded, 0);

	// Mount a real ToC nav + matching headings and stub IntersectionObserver.
	let observerCallback = null;
	let disconnected = false;
	const observed = [];
	class TrackingIntersectionObserver {
		constructor(callback) {
			observerCallback = callback;
		}
		observe(element) {
			observed.push(element.id);
		}
		disconnect() {
			disconnected = true;
		}
	}
	const prevIO = globalThis.IntersectionObserver;
	globalThis.IntersectionObserver = TrackingIntersectionObserver;
	window.IntersectionObserver = TrackingIntersectionObserver;
	t.after(() => {
		globalThis.IntersectionObserver = prevIO;
	});

	document.body.innerHTML = `
		<div id="content">
			<h2 id="intro">Intro</h2>
			<h3 id="details">Details</h3>
			<h2 id="summary">Summary</h2>
		</div>
		<nav data-role="public-toc">
			<ol>
				<li><a href="#intro" data-toc-target="intro">Intro</a></li>
				<li><a href="#details" data-toc-target="details">Details</a></li>
				<li><a href="#summary" data-toc-target="summary">Summary</a></li>
			</ol>
		</nav>
	`;

	assert.equal(await lazyBootToc(document, loadToc), true);
	assert.equal(loaded, 1);
	assert.deepEqual(observed, ["intro", "details", "summary"]);

	const linkIntro = document.querySelector('a[data-toc-target="intro"]');
	const linkDetails = document.querySelector('a[data-toc-target="details"]');
	const linkSummary = document.querySelector('a[data-toc-target="summary"]');
	assert.equal(linkIntro.getAttribute("aria-current"), "location");
	assert.equal(linkDetails.getAttribute("aria-current"), null);

	// IntersectionObserver updates active link.
	const headingDetails = document.getElementById("details");
	observerCallback([{ target: headingDetails, isIntersecting: true }]);
	assert.equal(linkIntro.getAttribute("aria-current"), null);
	assert.equal(linkDetails.getAttribute("aria-current"), "location");

	// hashchange updates active link directly.
	window.location.hash = "#summary";
	window.dispatchEvent(new Event("hashchange"));
	assert.equal(linkDetails.getAttribute("aria-current"), null);
	assert.equal(linkSummary.getAttribute("aria-current"), "location");

	// Direct initializePublicToc returns a working teardown callback.
	const { initializePublicToc } = await import(
		"../../src/script/shared/publicToc.ts"
	);
	disconnected = false;
	const teardown = initializePublicToc(document);
	assert.equal(typeof teardown, "function");
	teardown();
	assert.equal(disconnected, true);
});

test("test_document_settings_renders_slug_input_and_file_preview_upload", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/files/file-1",
		html: `
			<form data-widget="DocumentSettings"
			      data-entity-label="file"
			      data-directory-default-label="Public Files"
			      data-url="/public/alternatives"
			      data-public-settings='{"allow_indexing":true,"show_in_directory":true,"slug":"alternatives","preview_image_asset":"file:public_preview"}'
			      data-preview-images='[{"name":"file:public_preview","url":"/assets/file-1/public_preview.jpg","alt":"Uploaded preview"}]'
			      data-allow-preview-upload="true"
			      data-has-uploaded-preview="true"
			      data-directory-categories='[]'
			      data-site-directory="true"
			      data-site-indexing="true"
			      data-site-image="/images/logo-512x512.png">
				<button type="submit"></button>
			</form>
		`,
	});
	stubBrowserGlobals(t);

	const { DocumentSettings } = await import(
		"../../src/script/widgets/documentSettings.ts"
	);
	const form = document.querySelector("form[data-widget='DocumentSettings']");
	const widget = new DocumentSettings({ target: form, kind: "file" });
	const [status, visibility, discovery] = widget.buildHtml();
	form.prepend(status, visibility, discovery);

	// Slug input renders with /public/ prefix, current value, and normalizes on blur.
	const slugInput = discovery.querySelector("input[name='public-slug']");
	assert.ok(slugInput);
	assert.equal(slugInput.value, "alternatives");
	slugInput.value = "  My-Tool  ";
	slugInput.dispatchEvent(new Event("blur"));
	assert.equal(slugInput.value, "my-tool");

	// extractRemoteFields includes public-slug and preview-image-asset.
	const remote = widget.extractRemoteFields(form);
	assert.deepEqual(remote["public-slug"], ["alternatives"]);
	assert.deepEqual(remote["preview-image-asset"], ["file:public_preview"]);

	// Upload section and remove checkbox appear for non-image files with uploaded preview.
	const uploadSection = discovery.querySelector(
		"[data-role='preview-image-upload-section']",
	);
	assert.ok(uploadSection);
	const uploadInput = uploadSection.querySelector(
		"input[type='file'][name='preview-image-upload']",
	);
	const removeBox = uploadSection.querySelector(
		"input[type='checkbox'][name='remove-preview-image']",
	);
	assert.ok(uploadInput);
	assert.ok(removeBox);
	widget.destroy();
});
