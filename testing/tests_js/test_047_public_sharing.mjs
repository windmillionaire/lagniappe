import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

registerHooks({
	load(url, context, nextLoad) {
		if (url.endsWith(".css")) {
			return { format: "module", source: "", shortCircuit: true };
		}
		return nextLoad(url, context);
	},
});

function replace(t, target, name, value) {
	const descriptor = Object.getOwnPropertyDescriptor(target, name);
	Object.defineProperty(target, name, {
		configurable: true,
		writable: true,
		value,
	});
	t.after(() => {
		if (descriptor) Object.defineProperty(target, name, descriptor);
		else delete target[name];
	});
}

const flushTransitions = () => new Promise((resolve) => setImmediate(resolve));

function setupSharingBrowser(t) {
	createBrowser(t, {
		html: `
			<section data-role="public-share">
				<button
					data-role="share-button"
					data-share-url="https://site.test/pages/public/id"
				>
					<span data-role="share-label">Share</span>
				</button>
				<p data-role="share-status"></p>
				<div data-role="share-fallback" class="hidden">
					<input data-role="share-url">
				</div>
			</section>
		`,
	});
	const native = [];
	const clipboard = [];
	replace(t, navigator, "canShare", () => true);
	replace(t, navigator, "share", async (payload) => native.push(payload));
	replace(t, navigator, "clipboard", {
		async writeText(value) {
			clipboard.push(value);
		},
	});
	return {
		button: document.querySelector("[data-role='share-button']"),
		clipboard,
		fallback: document.querySelector("[data-role='share-fallback']"),
		input: document.querySelector("[data-role='share-url']"),
		label: document.querySelector("[data-role='share-label']"),
		native,
		status: document.querySelector("[data-role='share-status']"),
	};
}

test("test_public_share_entry_initializes_once", async (t) => {
	const initializePublicSharing = t.mock.fn();
	await esmock.strict("../../src/script/public.ts", {
		"../../src/script/shared/publicShare.ts": { initializePublicSharing },
	});
	assert.equal(
		initializePublicSharing.mock.callCount(),
		1,
		"Public sharing entry did not initialize once",
	);
});

test("test_public_share_uses_native_api_and_clipboard_fallbacks", async (t) => {
	const env = setupSharingBrowser(t);
	const { sharePublicPage } = await import(
		"../../src/script/shared/publicShare.ts"
	);
	let legacy = 0;
	replace(t, document, "execCommand", () => {
		legacy += 1;
		return true;
	});
	let selected = 0;
	t.mock.method(env.input, "select", () => {
		selected += 1;
	});

	await sharePublicPage(env.button, document);
	await flushTransitions();
	assert.equal(env.native.length, 1, "Native share was not preferred");
	assert.equal(env.clipboard.length, 0, "Clipboard ran before native share");
	assert.deepEqual(
		env.native[0],
		{ url: env.button.dataset.shareUrl },
		"Native share included content other than the public URL",
	);
	assert.equal(env.label.textContent, "Shared");
	assert.equal(env.status.textContent, "Page shared");

	navigator.share = async () => {
		throw new Error("unavailable");
	};
	await sharePublicPage(env.button, document);
	await flushTransitions();
	assert.deepEqual(env.clipboard, [env.button.dataset.shareUrl]);
	assert.equal(env.status.textContent, "Link copied");
	assert.equal(env.label.textContent, "Copied");

	navigator.share = async () => {
		const error = new Error("cancelled");
		error.name = "AbortError";
		throw error;
	};
	env.status.textContent = "";
	await sharePublicPage(env.button, document);
	await flushTransitions();
	assert.equal(
		env.clipboard.length,
		1,
		"Cancelled native sharing copied unexpectedly",
	);
	assert.equal(
		env.status.textContent,
		"",
		"Cancelled native sharing reported unexpectedly",
	);
	assert.equal(env.label.textContent, "Share");

	navigator.share = undefined;
	navigator.clipboard.writeText = async () => {
		throw new Error("denied");
	};
	await sharePublicPage(env.button, document);
	await flushTransitions();
	assert.equal(legacy, 1, "Legacy copy fallback did not run");
	assert.equal(env.status.textContent, "Link copied");
	assert.equal(env.label.textContent, "Copied");

	document.execCommand = () => false;
	await sharePublicPage(env.button, document);
	await flushTransitions();
	assert.equal(
		env.fallback.classList.contains("hidden"),
		false,
		"Selectable URL fallback was not revealed",
	);
	assert.equal(selected, 1, "Selectable URL fallback was not selected");
	assert.equal(env.label.textContent, "Copy link");
});

test("test_public_share_initialization_binds_one_click_handler", async (t) => {
	const env = setupSharingBrowser(t);
	const { initializePublicSharing } = await import(
		"../../src/script/shared/publicShare.ts"
	);
	initializePublicSharing(document);
	initializePublicSharing(document);
	assert.equal(env.button.dataset.shareInitialized, "true");
	env.button.click();
	await flushTransitions();
	assert.equal(
		env.native.length,
		1,
		"Sharing initialized more than one click handler",
	);
});

test("test_document_settings_renders_public_badge_analytics_link_and_private_link_warning", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/pages/pg-pub",
		html: `
			<form data-widget="DocumentSettings"
			      data-entity-label="page"
			      data-directory-default-label="Public Pages"
			      data-url="/public/launch-notes"
			      data-analytics-url="/analytics/?tab=activity"
			      data-public-settings='{"allow_indexing":true,"show_in_directory":true}'
			      data-preview-images='[]'
			      data-allow-preview-upload="true"
			      data-has-uploaded-preview="false"
			      data-private-links='[{"label":"Internal Spec","kind":"page","url":"/pages/p-spec"},{"label":"Secret Brief","kind":"page","url":""}]'
			      data-directory-categories='[]'
			      data-site-directory="true"
			      data-site-indexing="true"
			      data-site-image="/images/logo-512x512.png">
				<button type="submit"></button>
			</form>
		`,
	});

	const { DocumentSettings } = await import(
		"../../src/script/widgets/documentSettings.ts"
	);
	const form = document.querySelector("form[data-widget='DocumentSettings']");
	const widget = new DocumentSettings({ target: form, kind: "page" });
	const [status, _visibility, discovery] = widget.buildHtml();

	// Public status pill & Analytics link
	const badge = status.querySelector("[data-role='public-status-badge']");
	assert.ok(badge);
	assert.match(badge.textContent, /Public/);

	const analyticsLink = status.querySelector("[data-role='view-in-analytics']");
	assert.ok(analyticsLink);
	assert.equal(analyticsLink.getAttribute("href"), "/analytics/?tab=activity");

	// Private links warning callout: viewable link is clickable, restricted link is plain text
	const warning = discovery.querySelector(
		"[data-role='private-links-warning']",
	);
	assert.ok(warning);
	assert.match(
		warning.textContent,
		/2 links in this document point to private items/,
	);
	const anchor = warning.querySelector("a[href='/pages/p-spec']");
	assert.ok(anchor);
	assert.equal(anchor.textContent, "Internal Spec");
	assert.equal(warning.querySelectorAll("a").length, 1);
	assert.match(warning.textContent, /Secret Brief/);

	widget.destroy();
});

test("test_document_settings_refreshes_private_links_on_reactivate_and_document_saved", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/pages/pg-pub",
		html: `
			<div id="document-comp">
				<form data-widget="DocumentSettings"
				      data-entity-label="page"
				      data-directory-default-label="Public Pages"
				      data-url="/public/launch-notes"
				      data-route="/pages/pg-pub/visibility"
				      data-public-settings='{"allow_indexing":true,"show_in_directory":true}'
				      data-preview-images='[]'
				      data-allow-preview-upload="true"
				      data-has-uploaded-preview="false"
				      data-private-links='[]'
				      data-directory-categories='[]'
				      data-site-directory="true"
				      data-site-indexing="true"
				      data-site-image="/images/logo-512x512.png"
				      data-visible="true">
					<button type="submit"></button>
				</form>
			</div>
		`,
	});

	let calls = 0;
	const { DocumentSettings } = await esmock(
		"../../src/script/widgets/documentSettings.ts",
		{
			"../../src/script/shared/index.ts": {
				request: {
					get: async () => {
						calls += 1;
						const doc = new DOMParser().parseFromString(
							`<form data-widget="DocumentSettings"
							       data-url="/public/launch-notes"
							       data-public-settings='{"allow_indexing":true,"show_in_directory":true}'
							       data-preview-images='[]'
							       data-has-uploaded-preview="false"
							       data-private-links='[{"label":"Private Yard","kind":"page","url":"/pages/p-yard"}]'></form>`,
							"text/html",
						);
						return { ok: true, html: doc };
					},
				},
			},
		},
	);

	const compEl = document.getElementById("document-comp");
	const form = compEl.querySelector("form[data-widget='DocumentSettings']");
	const widget = new DocumentSettings({
		name: "DocumentSettings",
		target: form,
		kind: "page",
		component: { elt: compEl },
	});
	const [status, visibility, discovery] = widget.buildHtml();
	form.append(status, visibility, discovery);
	widget.initialized = true;
	widget.enable();
	assert.equal(form.querySelector("[data-role='private-links-warning']"), null);

	// Emitting document-saved while visible fetches fresh private links and inserts warning in place
	compEl.dispatchEvent(new CustomEvent("document-saved", { bubbles: true }));
	await new Promise((r) => setTimeout(r, 20));

	assert.equal(calls, 1);
	const refreshedWarning = form.querySelector(
		"[data-role='private-links-warning']",
	);
	assert.ok(refreshedWarning);
	assert.match(refreshedWarning.textContent, /Private Yard/);

	// Closing and reopening triggers onActivated refresh
	widget.onDeactivated();
	widget.onActivated();
	await new Promise((r) => setTimeout(r, 20));
	assert.equal(calls, 2);

	widget.destroy();
});

test("test_public_pages_unpublish_modal_close_button_dismisses_dialog", async (t) => {
	createBrowser(t, {
		html: `<div id="host"><button id="trigger" type="button">Unpublish</button></div>`,
	});
	const { SitePublicPages } = await import(
		"../../src/script/widgets/siteSettings/publicPages.ts"
	);
	const widget = Object.create(SitePublicPages.prototype);
	const trigger = document.getElementById("trigger");
	await widget._confirmUnpublish(
		{
			key: "p1",
			kind: "page",
			name: "Levee Gate 7",
			slug: "levee-gate-7",
			public_url: "/public/levee-gate-7",
			workspace_url: "/pages/p1",
			listed: true,
			blocked_by_restriction: false,
		},
		trigger,
	);
	const dialog = document.querySelector(
		"dialog[data-role='unpublish-confirmation']",
	);
	assert.ok(dialog);
	const closeButton = dialog.querySelector("button[lp-control='close']");
	assert.ok(closeButton);
	closeButton.click();
	assert.equal(
		document.querySelector("dialog[data-role='unpublish-confirmation']"),
		null,
	);
});
