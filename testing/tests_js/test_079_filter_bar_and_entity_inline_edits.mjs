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

test("test_filterbar_styles_error_status_and_resets_on_counts", async (t) => {
	createBrowser(t, { html: "<div></div>" });
	const { FilterBar } = await import("../../src/script/widgets/filterBar.ts");

	const bar = Object.create(FilterBar.prototype);
	bar.matchStatus = document.createElement("span");
	bar.matchStatus.className = "text-xs font-medium text-base-medium";
	bar._setMatchStatus("You are offline", true);
	assert.equal(bar.matchStatus.textContent, "You are offline");
	assert.equal(bar.matchStatus.getAttribute("role"), "alert");
	assert.ok(bar.matchStatus.classList.contains("text-delete-default"));
	assert.ok(!bar.matchStatus.classList.contains("text-base-medium"));

	bar._setMatchStatus("2 matches");
	assert.equal(bar.matchStatus.getAttribute("role"), null);
	assert.ok(!bar.matchStatus.classList.contains("text-delete-default"));
	assert.ok(bar.matchStatus.classList.contains("text-base-medium"));
});

test("test_inline_rename_and_description_edit_surface_errors_on_patch_failure", async (t) => {
	createBrowser(t, {
		html: `
			<div id="view" data-can-edit="true">
				<div data-nav="view">
					<div data-menu-anchor><span data-role="title">Project Alpha</span></div>
				</div>
				<div data-role="description" data-description="Old desc" hidden></div>
			</div>
		`,
	});
	const { startProjectDescriptionEdit, startProjectRename } =
		await esmock.strict(
			"../../src/script/widgets/projectHeader.ts",
			{},
			{
				"../../src/script/shared/index.ts": {
					request: {
						async patch() {
							return { ok: false, error: "Permission denied" };
						},
					},
				},
			},
		);

	const elt = document.getElementById("view");
	const view = {
		elt,
		key: "proj-1",
		successfulResponse: (response) => Boolean(response?.ok),
	};

	startProjectRename(view);
	const renameForm = elt.querySelector("[data-role='rename-form']");
	renameForm.querySelector("input[name='name']").value = "Renamed";
	renameForm.dispatchEvent(
		new window.Event("submit", { bubbles: true, cancelable: true }),
	);
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.ok(elt.querySelector("[data-role='rename-form']"));
	assert.equal(
		elt.querySelector("[data-role='rename-error']")?.textContent,
		"Permission denied",
	);

	startProjectDescriptionEdit(view);
	const descForm = elt.querySelector("[data-role='description-editor']");
	descForm.querySelector("textarea[name='description']").value = "New desc";
	descForm.dispatchEvent(
		new window.Event("submit", { bubbles: true, cancelable: true }),
	);
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.ok(elt.querySelector("[data-role='description-editor']"));
	assert.equal(
		elt.querySelector("[data-role='description-error']")?.textContent,
		"Permission denied",
	);
});

test("test_category_default_form_offline_import_failure_surfaces_inline_error", async (t) => {
	createBrowser(t, {
		html: `
			<div id="view" data-can-edit="true" data-can-view-forms="true">
				<div data-role="default-form" hidden></div>
			</div>
		`,
	});
	const { startCategoryDefaultFormEdit } = await esmock.strict(
		"../../src/script/widgets/categoryHeader.ts",
		{
			"../../src/script/elements/sectionToggle.ts": {
				SectionToggle: {
					facet() {
						throw new TypeError("Failed to fetch dynamically imported module");
					},
				},
			},
		},
	);
	const elt = document.getElementById("view");
	startCategoryDefaultFormEdit({
		elt,
		key: "cat-1",
		successfulResponse: () => true,
	});
	await new Promise((resolve) => setTimeout(resolve, 10));
	const errorEl = elt.querySelector("[data-role='default-form-error']");
	assert.ok(errorEl);
	assert.ok(!errorEl.classList.contains("hidden"));
	assert.match(errorEl.textContent, /offline/i);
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
