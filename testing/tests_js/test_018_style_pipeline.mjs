import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";
import { rollup } from "rollup";
import { stripFrontendTypes } from "../../build/rollup.shared.mjs";
import {
	buildStyles,
	javascriptIconModuleSource,
	javascriptStyleModuleSource,
	normalizeIconRegistry,
	normalizeStyleRegistry,
	pythonStyleModuleSource,
	STYLE_PIPELINE,
} from "../../build/utility.mjs";
import { createBrowser } from "../utility/js/environment.mjs";
import { validateStyleCandidates } from "../utility/style_compile.mjs";

async function bundle(input) {
	const build = await rollup({
		input,
		plugins: [buildStyles(), stripFrontendTypes()],
	});
	try {
		const { output } = await build.generate({ format: "esm" });
		return await import(
			`data:text/javascript,${encodeURIComponent(output[0].code)}`
		);
	} finally {
		await build.close();
	}
}

test("test_virtual_and_python_style_payloads_share_one_runtime_value", async () => {
	const typedRegistry = {
		button: {
			submit: {
				classes: "flex items-center",
				intent: "primary submission control",
				surfaces: ["server", "frontend"],
			},
		},
		label: {
			default: {
				classes: "font-semibold",
				intent: "default field label",
				surfaces: ["server"],
			},
		},
	};
	const registry = normalizeStyleRegistry(typedRegistry);
	const icons = { page: { glyph: "draft", fill: 1 } };
	const virtualStyles = await import(
		`data:text/javascript,${encodeURIComponent(javascriptStyleModuleSource(registry))}`
	);
	const virtualIcons = await import(
		`data:text/javascript,${encodeURIComponent(javascriptIconModuleSource(icons))}`
	);
	const pythonSource = pythonStyleModuleSource("STYLES", registry);
	const pythonPayload = JSON.parse(pythonSource.split("STYLES = ", 2)[1]);

	assert.deepEqual(virtualStyles.STYLES, registry);
	assert.deepEqual(virtualIcons.ICONS, icons);
	assert.deepEqual(Object.keys(virtualStyles), ["STYLES"]);
	assert.deepEqual(Object.keys(virtualIcons), ["ICONS"]);
	assert.deepEqual(pythonPayload, registry);
	assert.deepEqual(virtualStyles.STYLES, pythonPayload);
});

test("test_style_registry_rejects_untyped_and_unknown_leaves", () => {
	assert.throws(
		() => normalizeStyleRegistry({ button: { submit: "flex" } }),
		/typed style record/,
	);
	assert.throws(
		() =>
			normalizeStyleRegistry({
				button: {
					submit: {
						classes: "flex",
						intent: "button",
						surfaces: ["server"],
						typo: true,
					},
				},
			}),
		/unknown style fields: typo/,
	);
	assert.deepEqual(
		normalizeStyleRegistry({
			button: {
				submit: {
					classes: "flex",
					intent: "button",
					surfaces: ["server"],
				},
				alternate: {
					alias: "button.submit",
					intent: "alternate button",
					surfaces: ["frontend"],
				},
			},
		}),
		{ button: { submit: "flex", alternate: "flex" } },
	);
	assert.throws(
		() =>
			normalizeStyleRegistry({
				button: {
					one: {
						alias: "button.two",
						intent: "one",
						surfaces: ["server"],
					},
					two: {
						alias: "button.one",
						intent: "two",
						surfaces: ["server"],
					},
				},
			}),
		/style alias cycle/,
	);
});

test("test_icon_registry_rejects_invalid_ids_and_material_symbol_records", () => {
	assert.deepEqual(
		normalizeIconRegistry({
			dueDate: { glyph: "event", fill: 1 },
			filter: {
				active: { glyph: "filter_alt", fill: 1 },
				inactive: { glyph: "filter_alt", fill: 0 },
			},
		}),
		{
			dueDate: { glyph: "event", fill: 1 },
			filter: {
				active: { glyph: "filter_alt", fill: 1 },
				inactive: { glyph: "filter_alt", fill: 0 },
			},
		},
	);
	assert.throws(
		() =>
			normalizeIconRegistry({
				"due-date": { glyph: "event", fill: 1 },
			}),
		/invalid icon ID segment due-date/,
	);
	assert.throws(
		() =>
			normalizeIconRegistry({
				dueDate: { glyph: "Calendar Event", fill: 1 },
			}),
		/Material Symbol name/,
	);
	assert.throws(
		() => normalizeIconRegistry({ dueDate: { glyph: "event", fill: 2 } }),
		/fill must be 0 or 1/,
	);
	assert.throws(
		() =>
			normalizeIconRegistry({
				spinner: { glyph: "progress_activity", fill: 1, spin: "yes" },
			}),
		/spin must be a boolean/,
	);
	assert.throws(
		() =>
			normalizeIconRegistry({
				plus: { glyph: "add_2", fill: 1, weight: 700 },
			}),
		/weight must be one of 300, 400, 500, 600/,
	);
	assert.throws(
		() => normalizeIconRegistry({ dueDate: [] }),
		/icons.dueDate must be a non-empty mapping/,
	);
});

// @style button.submit
// @style dropdown.option.action
// @style dropdown.option.flow
// @style dropdown.search.result
// @style home.toggleLabel
test("test_style_pipeline_contract_names_authored_inputs_and_outputs", async () => {
	assert.equal(STYLE_PIPELINE.registry.styles, "src/style/styles.yaml");
	assert.equal(
		STYLE_PIPELINE.registry.schema,
		"src/style/registry.schema.json",
	);
	assert.equal(STYLE_PIPELINE.registry.icons, "src/style/icons.yaml");
	assert.equal(
		STYLE_PIPELINE.registry.icons_schema,
		"src/style/icons.schema.json",
	);
	assert.equal(
		STYLE_PIPELINE.registry.javascript_styles,
		"src/script/generated/styles.mjs",
	);
	assert.equal(
		STYLE_PIPELINE.registry.javascript_icons,
		"src/script/generated/icons.mjs",
	);
	assert.equal(
		STYLE_PIPELINE.registry.python_styles,
		"lagniappe/web/start/styles/styles.py",
	);
	assert.equal(STYLE_PIPELINE.css.entry, "src/style/main.css");
	assert.deepEqual(STYLE_PIPELINE.css.tailwind_sources, [
		"src/style/styles.yaml",
	]);
	assert.ok(
		STYLE_PIPELINE.css.authored_stylesheets.some(
			({ path, ownership }) =>
				path === "src/style/navigation.css" && ownership === "semantic",
		),
	);
	assert.deepEqual(STYLE_PIPELINE.builds.production.transforms, [
		"tailwindcss",
		"cssnano",
	]);
	const plugin = buildStyles();
	plugin.buildStart();
	const runtimeStyles = await import(
		`../../${STYLE_PIPELINE.registry.javascript_styles}`
	);
	const runtimeIcons = await import(
		`../../${STYLE_PIPELINE.registry.javascript_icons}`
	);
	assert.equal(typeof runtimeStyles.STYLES.button.submit, "string");
	assert.match(runtimeStyles.STYLES.button.submit, /\bw-full\b/);
	assert.match(runtimeStyles.STYLES.button.submit, /\bgrow\b/);
	assert.match(runtimeStyles.STYLES.button.submit, /\baction-button\b/);
	assert.deepEqual(runtimeIcons.ICONS.page, { glyph: "draft", fill: 1 });
	assert.equal(runtimeStyles.ICONS, undefined);
	assert.equal(runtimeIcons.STYLES, undefined);
	assert.match(
		runtimeStyles.STYLES.dropdown.option.action,
		/\bdropdown-option-action\b/,
	);
	assert.equal(
		runtimeStyles.STYLES.home?.toggleLabel,
		undefined,
		"server-only styles are excluded from generated styles.mjs",
	);
	assert.match(
		runtimeStyles.STYLES.dropdown.option.flow,
		/\bdropdown-option-flow\b/,
	);
	assert.equal(
		runtimeStyles.STYLES.dropdown.search.result,
		runtimeStyles.STYLES.dropdown.option.flow,
	);
});

// @style button.submit
test("test_active_action_buttons_preserve_full_width_icon_slots", async (t) => {
	createBrowser(t);
	const module = await bundle("./src/script/elements/buttons.ts");
	const button = document.createElement("button");
	button.textContent = "Refresh Cache";
	const action = module.buttons.active({
		existingButton: button,
		icon: "database",
		text: "Refresh Cache",
		processingText: "Refreshing Cache",
		completedText: "Cache Refreshed",
		completedIcon: "check",
	});

	const iconSlot = button.querySelector("[data-role='icon']");
	const textSlot = button.querySelector("[data-role='text']");
	assert.ok(iconSlot);
	assert.ok(textSlot);
	assert.equal(iconSlot.children[0]?.dataset.icon, "database");
	assert.equal(textSlot.textContent, "Refresh Cache");

	action.activate();
	assert.equal(button.disabled, true);
	assert.equal(button.querySelector("[data-role='icon']"), iconSlot);
	assert.equal(button.querySelector("[data-role='text']"), textSlot);
	assert.equal(iconSlot.children[0]?.dataset.icon, "spinner");
	assert.equal(textSlot.textContent, "Refreshing Cache");

	action.deactivate();
	assert.equal(button.disabled, false);
	assert.equal(button.querySelector("[data-role='icon']"), iconSlot);
	assert.equal(button.querySelector("[data-role='text']"), textSlot);
	assert.equal(iconSlot.children[0]?.dataset.icon, "check");
	assert.equal(textSlot.textContent, "Cache Refreshed");
});

test("test_frontend_icon_helpers_render_structured_material_symbols", async (t) => {
	createBrowser(t);
	const module = await bundle("./src/script/shared/icons.ts");

	const project = module.createIcon("project", "text-project-default");
	assert.equal(project.textContent, "flowsheet");
	assert.equal(project.dataset.icon, "project");
	assert.equal(project.dataset.fill, "0");
	assert.equal(project.getAttribute("aria-hidden"), "true");
	assert.match(project.className, /icon/);
	assert.match(project.className, /text-project-default/);
	assert.equal(project.children.length, 1);
	assert.equal(project.children[0].className, "icon-glyph");
	assert.equal(project.children[0].textContent, "flowsheet");

	const plus = module.createIcon("plus");
	assert.equal(plus.textContent, "add_2");
	assert.equal(plus.dataset.weight, "600");

	const edit = module.createIcon("edit");
	assert.equal(edit.textContent, "amend");
	assert.equal(edit.dataset.fill, "0");

	const clear = module.createIcon("clear");
	assert.equal(clear.textContent, "do_not_disturb_on");

	const historyFill = module.createIcon("historyFill");
	assert.equal(historyFill.textContent, "settings_backup_restore");

	const attributeRemove = module.createIcon("attribute.remove");
	assert.equal(attributeRemove.textContent, "do_not_disturb_on");

	const close = module.createIcon("x");
	assert.equal(close.dataset.weight, "600");

	const spinner = module.createIcon("spinner");
	assert.match(spinner.className, /icon-spin/);

	const trash = module.createIcon("trash.active");
	assert.equal(trash.textContent, "delete_forever");
	assert.equal(trash.dataset.fill, "1");

	module.setIcon(plus, "star.inactive");
	assert.equal(plus.textContent, "star");
	assert.equal(plus.dataset.fill, "0");
	assert.equal(plus.dataset.weight, "300");
	assert.equal(plus.children[0].className, "icon-glyph");
});

// @style dropdown.icon
// @style entity.tabIcon
// @style index.header.iconContext
test("test_material_symbol_size_exceptions_use_semantic_css", () => {
	const css = readFileSync("./src/style/icons.css", "utf8");
	const buttonsCss = readFileSync("./src/style/buttons.css", "utf8");
	const contentCss = readFileSync("./src/style/content.css", "utf8");
	const navigationCss = readFileSync("./src/style/navigation.css", "utf8");
	for (const pattern of [
		/\.icon\s*\{[\s\S]*?--icon-xs-box-size: 1\.125rem;[\s\S]*?--icon-xs-glyph-size: 1rem;[\s\S]*?--icon-sm-box-size: 1\.25rem;[\s\S]*?--icon-sm-glyph-size: 1\.125rem;[\s\S]*?--icon-base-box-size: 1\.5rem;[\s\S]*?--icon-base-glyph-size: 1\.25rem;[\s\S]*?--icon-lg-box-size: 1\.625rem;[\s\S]*?--icon-lg-glyph-size: 1\.5rem;[\s\S]*?--icon-xl-box-size: 1\.875rem;[\s\S]*?--icon-xl-glyph-size: 1\.625rem;[\s\S]*?--icon-2xl-box-size: 2\.25rem;[\s\S]*?--icon-2xl-glyph-size: 2rem;[\s\S]*?--icon-box-size: var\(--icon-base-box-size\);[\s\S]*?--icon-default-size: var\(--icon-base-glyph-size\);[\s\S]*?font-size: 1rem;[\s\S]*?inline-size: var\(--icon-box-size\);[\s\S]*?block-size: var\(--icon-box-size\);/,
		/\.icon-glyph\s*\{[\s\S]*?font-size: var\(--icon-size, var\(--icon-default-size\)\);[\s\S]*?inset-block-start: var\(--icon-offset-y, 0\);[\s\S]*?inset-inline-start: var\(--icon-offset-x, 0\);[\s\S]*?position: relative;/,
		/\.icon\[data-icon="document"\],\s*\.icon\[data-icon="info"\]\s*\{\s*--icon-size: var\(--icon-lg-glyph-size\);/,
		/button\.tab-icon \.icon\s*\{[\s\S]*?--icon-box-size: var\(--icon-xl-box-size\);[\s\S]*?--icon-size: var\(--icon-xl-glyph-size\);/,
		/\.editor-toolbar-icon-context \.icon\s*\{[\s\S]*?--icon-box-size: var\(--icon-base-box-size\);[\s\S]*?--icon-default-size: var\(--icon-lg-glyph-size\);[\s\S]*?--icon-size: var\(--icon-lg-glyph-size\);/,
		/\.editor-toolbar-icon-context \.editor-toolbar-menu-icon\s*\{\s*--icon-offset-y: 1px;/,
		/\.editor-toolbar-portal-icon-context \.icon\s*\{[\s\S]*?--icon-box-size: var\(--icon-base-box-size\);[\s\S]*?--icon-default-size: var\(--icon-base-glyph-size\);[\s\S]*?--icon-size: var\(--icon-base-glyph-size\);/,
		/\.editor-toolbar-icon-context \.editor-toolbar-caret\s*\{[\s\S]*?--icon-box-size: var\(--icon-sm-box-size\);[\s\S]*?--icon-size: var\(--icon-sm-glyph-size\);[\s\S]*?--icon-offset-y: 1px;/,
		/\.icon\[data-icon="menu"\]\s*\{[\s\S]*?--icon-box-size: var\(--icon-sm-box-size\);[\s\S]*?--icon-size: var\(--icon-base-glyph-size\);/,
		/\[lp-menu="title"\] \.icon\[data-icon="menu"\]\s*\{[\s\S]*?--icon-box-size: var\(--icon-base-box-size\);[\s\S]*?--icon-offset-y: 0;/,
		/\.icon\[data-icon="spinner"\](?:,\s*\[role="menuitem"\]\[data-navigating="true"\] \.icon)?\s*\{\s*--icon-size: var\(--icon-sm-glyph-size\);/,
		/\.icon\[data-icon="spinner"\] \.icon-glyph(?:,\s*\[role="menuitem"\]\[data-navigating="true"\] \.icon \.icon-glyph)?\s*\{\s*display: none;/,
		/\.icon\[data-icon="spinner"\]::before(?:,\s*\[role="menuitem"\]\[data-navigating="true"\] \.icon::before)?\s*\{[\s\S]*?box-shadow:[\s\S]*?color-mix\([\s\S]*?content: "";/,
		/\.icon-spin(?:,\s*\[role="menuitem"\]\[data-navigating="true"\] \.icon)?\s*\{\s*animation: icon-spin 1\.25s linear infinite;/,
		/\.icon\[data-icon="star\.active"\],\s*\.icon\[data-icon="star\.inactive"\]\s*\{\s*--icon-size: var\(--icon-lg-glyph-size\);/,
		/\.icon\[data-icon="star\.home"\]\s*\{[\s\S]*?--icon-size: var\(--icon-lg-glyph-size\);[\s\S]*?--icon-offset-y: -1px;/,
		/\.icon\[data-icon="addRow"\],\s*\.icon\[data-icon="reset"\]\s*\{\s*--icon-offset-y: -1px;/,
		/button\[data-role="history-fill"\] \.icon\[data-icon="historyFill"\]\s*\{\s*--icon-offset-y: -1px;/,
		/\.layout-nav-title \.icon\s*\{[\s\S]*?--icon-box-size: var\(--icon-lg-box-size\);[\s\S]*?--icon-default-size: var\(--icon-lg-glyph-size\);/,
		/\.index-header-icon-context \.icon\s*\{[\s\S]*?--icon-box-size: var\(--icon-base-box-size\);[\s\S]*?--icon-default-size: var\(--icon-base-glyph-size\);/,
		/\.checkbox-icon\s*\{[\s\S]*?--icon-box-size: 1rem;[\s\S]*?--icon-size: 1rem;[\s\S]*?font-size: 1rem;/,
		/\.nav-search-icon\s*\{[\s\S]*?--icon-offset-y: 1px;[\s\S]*?font-size: 1rem;/,
		/\.task-control-group \.icon\s*\{[\s\S]*?--icon-box-size: var\(--icon-base-box-size\);[\s\S]*?--icon-default-size: var\(--icon-base-glyph-size\);/,
		/\.select-icon\s*\{[\s\S]*?--icon-box-size: 1\.25rem;[\s\S]*?font-size: 1rem;/,
	]) {
		assert.match(css, pattern);
	}
	for (const name of ["plus", "page", "help", "close"]) {
		assert.match(
			css,
			new RegExp(
				`\\.icon\\[data-icon="${name}"\\]\\s*\\{\\s*--icon-size: var\\(--icon-base-glyph-size\\);`,
			),
		);
	}
	for (const pattern of [
		/--icon-(?:box-size|default-size|size):[^;]*\d(?:\.\d+)?em;/,
		/\.icon-glyph\s*\{[^}]*transform:/,
		/\.task-control-icon/,
		/\.dropdown-icon/,
		/\.dropdown-option-action \.icon\[data-icon=/,
		/\.home-toggle-label > \.icon/,
	]) {
		assert.doesNotMatch(css, pattern);
	}
	for (const pattern of [
		/\.dropdown-option\s*\{[\s\S]*?border-radius: var\(--radius-sm\);[\s\S]*?line-height: 1\.5;[\s\S]*?padding: 0\.375rem 0\.5rem;[\s\S]*?text-align: left;[\s\S]*?width: 100%;/,
		/\.dropdown-option-flow\s*\{\s*display: block;/,
		/\.dropdown-option-action\s*\{[\s\S]*?align-items: center;[\s\S]*?display: flex;[\s\S]*?gap: 0\.25rem;/,
		/\.dropdown-option-flow \.dropdown-option-icon\s*\{\s*margin-inline-end: 0\.25rem;/,
	]) {
		assert.match(contentCss, pattern);
	}
	assert.doesNotMatch(
		contentCss,
		/\.dropdown-option-action > span:not\(\.icon\)/,
	);
	for (const name of ["xs", "sm", "base", "lg", "xl", "2xl"]) {
		assert.match(
			css,
			new RegExp(
				`\\.icon\\.icon-${name}\\s*\\{[\\s\\S]*?--icon-box-size: var\\(--icon-${name}-box-size\\);[\\s\\S]*?--icon-size: var\\(--icon-${name}-glyph-size\\);`,
			),
		);
	}
	for (const path of [
		"categories/index.html",
		"forms/index.html",
		"tasks/index.html",
		"users/index.html",
	]) {
		const template = readFileSync(`./lagniappe/web/templates/${path}`, "utf8");
		assert.match(
			template,
			/<nav class="\{\{ styles\.layout\.view\.title \}\} \{\{ styles\.index\.header\.iconContext \}\}"/,
			`${path} must use the shared large index-header icon context`,
		);
	}
	for (const pattern of [
		/\.action-icon-button \.icon\s*\{\s*grid-area: 1 \/ 1;\s*\}/,
		/\.action-icon-button\s*\{[\s\S]*?translate: var\(--action-offset-x, 0\) var\(--action-offset-y, 0\);/,
		/\.action-icon-button\s*\{[\s\S]*?vertical-align: middle;/,
		/\.action-icon-button\[data-role="menu-trigger"\]\s*\{\s*--action-offset-y: 0;/,
	]) {
		assert.match(buttonsCss, pattern);
	}
	assert.doesNotMatch(buttonsCss, /--action-icon(?:-button)?-size/);
	assert.doesNotMatch(navigationCss, /--action-icon(?:-button)?-size/);
	for (const filename of readdirSync("./src/style")) {
		if (!filename.endsWith(".css") || filename === "icons.css") continue;
		assert.doesNotMatch(
			readFileSync(`./src/style/${filename}`, "utf8"),
			/--icon-(?:box-size|default-size|size|offset-[xy])/,
			`${filename} must not override icon-owned geometry`,
		);
	}
	assert.doesNotMatch(navigationCss, /button\.tab-icon > \.icon/);
});

test("test_style_candidate_validator_uses_the_authored_tailwind_design_system", async () => {
	const result = await validateStyleCandidates({
		cssEntry: "src/style/main.css",
		candidates: [
			"flex",
			"text-kind-default",
			"group/example",
			"not-a-real-utility",
		],
		ignored: ["group/example"],
	});

	assert.equal(result.checked, 4);
	assert.deepEqual(result.ignored, ["group/example"]);
	assert.deepEqual(result.invalid, ["not-a-real-utility"]);
});

test("test_reduced_motion_does_not_start_transitions_on_static_elements", () => {
	const media = readFileSync("./src/style/media.css", "utf8");
	const reduced = media.match(
		/@media\s*\(prefers-reduced-motion:\s*reduce\)\s*\{\s*\*[^{}]*\{([^}]*)\}/,
	);
	assert.ok(reduced, "Expected a global reduced-motion rule");
	assert.match(reduced[1], /transition-duration:\s*0(?:ms|s)\s*!important;/);
});

test("test_autofill_panel_does_not_clip_focus_outlines", () => {
	const formsCss = readFileSync("./src/style/forms.css", "utf8");
	const block = formsCss.match(
		/\.form-footer-inner > \[data-role="autofill"\]\s*\{([\s\S]*?)@media \(max-width: 639px\)/,
	);
	assert.ok(block, "Expected .form-footer-inner > [data-role='autofill'] rule");
	assert.doesNotMatch(
		block[1],
		/\boverflow\s*:\s*hidden\b/,
		"Autofill container must not clip focus outlines with overflow: hidden",
	);
	assert.match(
		block[1],
		/& > \[data-role="autofill-context"\]\s*\{[\s\S]*?margin:\s*-0\.25rem;[\s\S]*?min-height:\s*0;[\s\S]*?overflow-y:\s*auto;[\s\S]*?padding:\s*0\.25rem;/,
		"Autofill scroll container must keep 0.25rem focus-outline bleed while clamping height",
	);
});

test("test_help_content_and_manual_code_constrain_mobile_width", () => {
	const contentCss = readFileSync("./src/style/content.css", "utf8");

	assert.match(
		contentCss,
		/\.html-content\.help-content\s*\{[\s\S]*?grid-template-columns:\s*minmax\(0,\s*1fr\);[\s\S]*?min-inline-size:\s*0;/,
		"Help grid must clamp its column track to minmax(0, 1fr) so long code tokens cannot clip cards",
	);
	assert.match(
		contentCss,
		/\.help-content \.help-summary\s*\{[\s\S]*?min-inline-size:\s*0;/,
	);
	assert.match(
		contentCss,
		/\.help-content \.help-section\s*\{[\s\S]*?min-inline-size:\s*0;/,
	);
	assert.match(
		contentCss,
		/\.help-content :not\(pre\) > code\s*\{[\s\S]*?overflow-wrap:\s*anywhere;/,
	);
	assert.match(
		contentCss,
		/\[data-role="manual-content"\] :not\(pre\) > code\s*\{[\s\S]*?overflow-wrap:\s*anywhere;/,
	);
});

test("test_page_photo_stays_hidden_until_view_initialization_on_all_viewports", () => {
	const stateCss = readFileSync("./src/style/state.css", "utf8");
	const photoRule =
		/\[lp-view\]\[data-kind="page"\]:not\(\[initialized\]\)\s*#photo\s*\{\s*display:\s*none;\s*\}/;
	const headerWidthRule =
		/\[lp-view\]\[data-kind="page"\]\[data-has-image="true"\]:not\(\[initialized\]\)\s*\{\s*visibility:\s*hidden;\s*\}/;
	const mobileMediaStart = stateCss.indexOf("@media (width < 640px)");

	assert.ok(mobileMediaStart > 0, "Expected mobile first-paint media query");
	assert.match(
		stateCss.slice(0, mobileMediaStart),
		photoRule,
		"Page #photo must stay hidden before initialization on desktop as well as mobile",
	);
	assert.match(
		stateCss.slice(0, mobileMediaStart),
		headerWidthRule,
		"Pages with an image must stay hidden until startup resolves max-w-7xl vs max-w-5xl",
	);
});

test("test_filter_bar_chips_center_remove_icon_and_trim_control_labels", async () => {
	const { STYLES } = await import("../../src/script/generated/styles.mjs");
	const contentCss = readFileSync("./src/style/content.css", "utf8");
	const stylesYaml = readFileSync("./src/style/styles.yaml", "utf8");
	const filtersHtml = readFileSync(
		"./lagniappe/web/templates/filters.html",
		"utf8",
	);

	assert.match(
		STYLES.filterBar.chipRemove,
		/\bborder-l\b/,
		"Filter chip remove segment needs its left divider border",
	);
	assert.match(
		STYLES.filterBar.chipRemove,
		/\bpr-px\b/,
		"Filter chip remove segment must reserve 1px on the right to mirror its inset right ring and keep the X centered",
	);
	assert.match(STYLES.filterBar.saveButton, /\blp-filter-control\b/);
	assert.match(STYLES.filterBar.saveButton, /\bmin-h-7\b/);
	assert.match(STYLES.filterBar.clearButton, /\blp-filter-control\b/);
	assert.match(STYLES.filterBar.clearButton, /\bmin-h-7\b/);
	for (const key of ["savedButton", "addButton", "status", "toolbarButton"]) {
		assert.match(
			stylesYaml,
			new RegExp(`${key}:\\n\\s+classes:[^\\n]*\\blp-filter-control\\b`),
			`${key} must carry lp-filter-control for optical cap-alphabetic text centering`,
		);
	}
	assert.match(
		contentCss,
		/@supports \(text-box: trim-both cap alphabetic\)\s*\{[\s\S]*?\.lp-filter-control\) > :is\(a, span\):not\(\.icon\),[\s\S]*?span\.lp-filter-control\s*\{[\s\S]*?text-box: trim-both cap alphabetic;/,
		"Filter bar control labels must opt into text-box: trim-both cap alphabetic",
	);
	assert.match(filtersHtml, /<span>Save filter<\/span>/);
	assert.match(filtersHtml, /<span>Clear<\/span>/);
	const projectFiltersHtml = readFileSync(
		"./lagniappe/web/templates/projects/filters.html",
		"utf8",
	);
	const historyHtml = readFileSync(
		"./lagniappe/web/templates/tasks/history.html",
		"utf8",
	);
	assert.match(projectFiltersHtml, /styles\.table\.toolbarButton/);
	assert.match(historyHtml, /styles\.table\.toolbarButton/);
});
