import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

function stubPopover(el) {
	if (!el) return;
	el._open = false;
	el.showPopover = () => {
		el._open = true;
	};
	el.hidePopover = () => {
		el._open = false;
	};
	const origMatches = el.matches?.bind(el);
	el.matches = (sel) =>
		sel === ":popover-open" ? el._open : Boolean(origMatches?.(sel));
}

test("test_filterbar_save_popover_inline_rename_and_url_sync", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/categories/cat-1",
		html: `
			<div lp-view data-kind="category" data-key="cat-1">
				<div data-role="filter-bar"
				     data-key="cat-1"
				     data-saved-route="/filters/cat-1/list"
				     data-save-route="/filters/cat-1/save"
				     data-test-route="/filters/cat-1/test"
				     data-fields-route="/filters/cat-1/fields">
					<div data-role="saved-anchor">
						<button type="button" data-role="saved-trigger">Filters</button>
						<div data-role="saved-popover" popover="auto" data-visible="false"></div>
					</div>
					<div data-role="chips"></div>
					<div data-role="add-anchor">
						<button type="button" data-role="add-trigger">+ Filter</button>
						<div data-role="add-popover" popover="auto" data-visible="false"></div>
					</div>
					<div data-role="bar-actions" data-visible="false">
						<span data-role="match-status"></span>
						<a data-role="export-filtered-csv" href="#">Export CSV</a>
						<div data-role="save-anchor">
							<button type="button" data-role="save-filter">Save filter</button>
							<div data-role="save-popover" popover="auto" data-visible="false"></div>
						</div>
						<button type="button" data-role="clear-filters">Clear</button>
					</div>
				</div>
			</div>
		`,
	});

	const calls = [];
	const { FilterBar } = await esmock("../../src/script/widgets/filterBar.ts", {
		"../../src/script/shared/index.ts": {
			captureError: () => {},
			request: {
				get: async (url) => {
					calls.push({ method: "GET", url });
					return { ok: true, filters: [] };
				},
				post: async (url, body) => {
					calls.push({ method: "POST", url, body });
					if (url === "/filters/cat-1/save") {
						const savedName =
							body instanceof FormData
								? String(body.get("name") || "")
								: body.name || "";
						return {
							ok: true,
							fingerprint: "fp-after-save",
							filter: {
								key: "flt-42",
								name: savedName,
								url: "/filters/flt-42",
								export_url: "/filters/flt-42/export.csv",
								can_edit: true,
								conditions: [
									{
										badge: "<span>Name contains Alpha</span>",
										definition: {
											source: "property",
											field: "name",
											operator: "CONTAINS",
											values: ["Alpha"],
										},
									},
								],
							},
						};
					}
					return { ok: true, results: "", total: 1 };
				},
				patch: async (url, body) => {
					calls.push({ method: "PATCH", url, body });
					return {
						ok: true,
						fingerprint: "fp-after-rename",
						filter: {
							key: "flt-42",
							name: body.name,
							url: "/filters/flt-42",
							export_url: "/filters/flt-42/export.csv",
							can_edit: true,
							conditions: [
								{
									badge: "<span>Name contains Alpha</span>",
									definition: {
										source: "property",
										field: "name",
										operator: "CONTAINS",
										values: ["Alpha"],
									},
								},
							],
						},
					};
				},
				delete: async () => ({ ok: true }),
			},
		},
	});

	const root = document.querySelector("[lp-view]");
	const barEl = root.querySelector("[data-role='filter-bar']");
	stubPopover(barEl.querySelector("[data-role='saved-popover']"));
	stubPopover(barEl.querySelector("[data-role='add-popover']"));
	stubPopover(barEl.querySelector("[data-role='save-popover']"));

	const view = {
		elt: root,
		key: "cat-1",
		kind: "category",
		components: {
			table: {
				table: {
					applyFilteredRows: () => {},
					clearFilterView: () => {},
					applyRows: () => {},
					replaceRows: () => {},
					resetRows: () => {},
					restoreRows: () => {},
					setLoading: () => {},
				},
			},
		},
		successfulResponse: () => true,
		applyFilteredRows: () => {},
		clearFilterView: () => {},
	};
	const bar = new FilterBar({
		target: barEl,
		view,
		key: "cat-1",
		kind: "category",
	});
	bar.init();
	bar._savedFilters = [];

	// Apply an ad-hoc condition -> URL syncs ?fc=<contract>
	await bar.applyConditions([
		{
			badge: "<span>Name contains Alpha</span>",
			definition: { field: "name", op: "contains", value: "Alpha" },
		},
	]);
	const afterAdHoc = new URLSearchParams(window.location.search);
	assert.ok(afterAdHoc.get("fc"), "ad-hoc chip should persist ?fc= in URL");
	assert.equal(afterAdHoc.get("filter"), null);

	// Open save popover, enter optional name, and submit -> POST /filters/cat-1/save & URL switches to ?filter=flt-42
	bar.toggleSavePopover();
	const nameInput = bar.savePopover.querySelector("input[name='name']");
	assert.ok(nameInput);
	nameInput.value = "Alpha Items";
	bar.savePopover
		.querySelector("form")
		.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
	await new Promise((r) => setTimeout(r, 15));

	const saveCall = calls.find((c) => c.url === "/filters/cat-1/save");
	assert.ok(
		saveCall,
		`Expected POST /filters/cat-1/save, got: ${JSON.stringify(calls.map((c) => c.url))}`,
	);
	assert.equal(saveCall.body.get("name"), "Alpha Items");
	assert.equal(
		new URLSearchParams(window.location.search).get("filter"),
		"flt-42",
	);
	assert.equal(new URLSearchParams(window.location.search).get("fc"), null);

	// Saved popover displays the name and supports inline Rename
	bar._renderSavedList();
	assert.match(bar.savedPopover.textContent, /Alpha Items/);
	const renameBtn = bar.savedPopover.querySelector(
		"button[data-role='saved-rename']",
	);
	assert.ok(renameBtn);
	renameBtn.click();
	const renameInput = bar.savedPopover.querySelector(
		"form[data-role='saved-rename-form'] input",
	);
	assert.ok(renameInput);
	renameInput.value = "Alpha v2";
	renameInput
		.closest("form")
		.dispatchEvent(new Event("submit", { bubbles: true, cancelable: true }));
	await new Promise((r) => setTimeout(r, 15));

	const renameCall = calls.find((c) => c.url === "/filters/flt-42/rename");
	assert.equal(renameCall.body.name, "Alpha v2");
	assert.match(bar.savedPopover.textContent, /Alpha v2/);

	// Clear removes ?filter= and ?fc= from URL
	bar.clearButton.click();
	assert.equal(window.location.search, "");
	bar.destroy();
});

test("test_category_default_form_section_toggle_autosave_and_error_rollback", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/categories/cat-9",
		html: `
			<div lp-view data-kind="category" data-key="cat-9" data-can-edit="true" data-can-view-forms="true">
				<div data-role="default-form" data-preload='{"id":"form-old","name":"Old Form","kind":"form"}'>Default Form: Old Form</div>
			</div>
		`,
	});

	const patchCalls = [];
	const realShared = await import("../../src/script/shared/index.ts");
	const { startCategoryDefaultFormEdit } = await esmock(
		"../../src/script/widgets/categoryHeader.ts",
		{
			"../../src/script/shared/index.ts": {
				...realShared,
				request: {
					...realShared.request,
					patch: async (url, body) => {
						patchCalls.push({ url, body });
						return { ok: false, error: "Restricted form not allowed." };
					},
				},
			},
		},
	);

	const root = document.querySelector("[lp-view]");
	const displayEl = root.querySelector("[data-role='default-form']");
	startCategoryDefaultFormEdit({
		elt: root,
		key: "cat-9",
		successfulResponse: () => false,
	});
	await new Promise((r) => setTimeout(r, 80));

	const container = root.querySelector("[data-role='default-form-editor']");
	assert.ok(container);
	// Real SectionToggle.facet renders both Open link and Clear button in the heading
	const openLink = container.querySelector("[data-role='open-link']");
	assert.ok(openLink, "Expected SectionToggle Open link");
	assert.ok(openLink.getAttribute("href").endsWith("/forms/form-old"));
	const clearBtn = container.querySelector("[data-role='clear']");
	assert.ok(clearBtn, "Expected SectionToggle Clear button");

	// Clicking Clear autosaves PATCH with value: null; on failure, rolls back to Old Form and shows inline error
	clearBtn.click();
	await new Promise((r) => setTimeout(r, 20));

	assert.equal(patchCalls.length, 1);
	assert.equal(patchCalls[0].url, "/categories/cat-9/patch");
	assert.deepEqual(patchCalls[0].body, {
		schema_id: "form",
		value: null,
	});
	const errorEl = container.querySelector("[data-role='default-form-error']");
	assert.equal(errorEl.textContent, "Restricted form not allowed.");
	assert.ok(
		container.querySelector("[data-role='open-link']"),
		"Rollback should restore Open link for Old Form",
	);

	// Clicking Done closes the editor and restores the header display
	container.querySelector("[data-role='default-form-cancel']").click();
	assert.equal(displayEl.hidden, false);
	assert.equal(root.querySelector("[data-role='default-form-editor']"), null);
});

test("test_builder_header_warns_about_saved_filter_impact_on_migration", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/forms/form-1/edit",
		html: `
			<div id="builder-root">
				<span id="form-name-display">Tracker</span>
				<input id="form-name-input" value="Tracker" />
				<input id="form-name-hidden" value="Tracker" />
				<button type="button" data-saved="false">Save</button>
				<div id="notification"></div>
				<button type="button" id="preview-toggle"></button>
				<div id="preview-panel"></div>
			</div>
		`,
	});

	// Stub native showModal/close on HTMLDialogElement in HappyDOM
	if (typeof HTMLDialogElement !== "undefined") {
		HTMLDialogElement.prototype.showModal = function () {
			this.setAttribute("open", "");
		};
		HTMLDialogElement.prototype.close = function (val) {
			this.returnValue = val || "";
			this.removeAttribute("open");
			this.dispatchEvent(new Event("close"));
		};
	}

	const requests = [];
	const { Header } = await esmock(
		"../../src/script/views/builder/panels/header.ts",
		{
			"../../src/script/shared/index.ts": {
				captureError: () => {},
				request: {
					post: async (url, body) => {
						requests.push({ method: "POST", url, body });
						if (url.endsWith("/filter-impact")) {
							return {
								ok: true,
								affected_total: 2,
								restricted_count: 1,
								visible: [
									{
										key: "flt-1",
										name: "Open Issues",
										parent_name: "Support",
										parent_kind: "category",
										action: "delete",
										dropped_fields: ["Legacy Field"],
										pruned_options: [],
									},
								],
							};
						}
						return { ok: true };
					},
					put: async (url, body) => {
						requests.push({ method: "PUT", url, body });
						return { ok: true };
					},
				},
			},
		},
	);

	const root = document.getElementById("builder-root");
	const builder = {
		elt: root,
		key: "form-1",
		kind: "form",
		creating: false,
		name: "Tracker",
		formType: "page",
		dirty: true,
		schema: [],
		saving: false,
		migrationMode: true,
		saveEndpoint: "/forms/form-1/save",
		buildSavePayload: () => {
			const fd = new FormData();
			fd.set("schema", "[]");
			fd.set("migration", JSON.stringify({ version: 1 }));
			return fd;
		},
		showError: () => {},
		clearError: () => {},
		successfulResponse: () => true,
		applySaveResult: () => {},
	};

	const header = new Header(builder);
	const confirmPromise = header._checkSavedFilterImpact(
		"/forms/form-1/filter-impact",
		[],
	);
	await new Promise((r) => setTimeout(r, 20));

	const dialog = document.querySelector("dialog");
	assert.ok(dialog, "Impact confirmation modal should open");
	assert.match(dialog.textContent, /Open Issues/);
	assert.match(
		dialog.textContent,
		/\+ 1 saved filter in a restricted category or project/,
	);

	// Click confirm -> resolves true
	const confirmBtn = dialog.querySelector(
		"[data-role='confirm-filter-impact-submit']",
	);
	assert.ok(confirmBtn);
	confirmBtn.click();
	assert.equal(await confirmPromise, true);
	assert.equal(requests[0].url, "/forms/form-1/filter-impact");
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

test("test_add_link_search_result_extracts_clean_name_without_icon_glyph", async (t) => {
	createBrowser(t, {
		url: "https://lagniappe.test/pages/pg-1",
		html: `<div id="toolbar"><div data-option="addLink"></div></div>`,
	});

	const { addLink: AddLink } = await import(
		"../../src/script/elements/editor/options/addLink.ts"
	);
	const applied = [];
	const toolbar = {
		element: document.getElementById("toolbar"),
		editor: {
			state: {
				selection: { from: 0, to: 0, empty: true },
				schema: { marks: {} },
				doc: { content: { size: 0 } },
			},
			commands: {},
			on: () => {},
			off: () => {},
		},
		closeForm: async () => {},
	};
	const addLink = new AddLink(toolbar);
	addLink.init();
	addLink.applySearchResult = (url, title) => {
		applied.push({ url, title });
	};

	// Simulates a cached nav.html search option (no data-name, contains icon glyph + parent category)
	const option = document.createElement("div");
	option.dataset.url = "/pages/old-dock";
	option.dataset.result = JSON.stringify({ name: "Old Dock Meter House" });
	option.innerHTML = `<p><span class="text-kind-default"><span class="icon" aria-hidden="true"><span class="icon-glyph">draft</span></span></span><span><span>Wave 1 testing/</span><span>Old Dock Meter House</span></span></p>`;

	addLink.combobox.selectOption(option);
	assert.deepEqual(applied, [
		{ url: "/pages/old-dock", title: "Old Dock Meter House" },
	]);

	addLink.destroy();
});
