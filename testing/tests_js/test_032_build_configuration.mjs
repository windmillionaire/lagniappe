import assert from "node:assert/strict";
import {
	mkdirSync,
	mkdtempSync,
	readFileSync,
	rmSync,
	writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { test } from "node:test";
import { pathToFileURL } from "node:url";
import { resolveSentryBuild } from "../../build/sentry.mjs";
import {
	CORE_FORBIDDEN_MODULES,
	STARTUP_BUDGETS,
	validateStartupBudgets,
} from "../../build/startupBudget.mjs";
import { interactionFoundationChunk } from "../../build/utility.mjs";
import {
	VIEW_ENTRIES,
	VIEW_REGISTRY,
	viewEntryUrl,
} from "../../src/script/viewRegistry.ts";

test("test_sentry_build_uses_package_release_and_requires_upload_token", () => {
	for (const settings of [
		{},
		{ SENTRY_AUTH_TOKEN: null },
		{ SENTRY_AUTH_TOKEN: "  " },
	]) {
		const result = resolveSentryBuild(settings, { version: "1.1.0" });
		assert.equal(result.enabled, false);
		assert.equal(result.sourcemap, false);
		assert.equal(result.authToken, null);
		assert.equal(result.release, "1.1.0");
	}

	const enabled = resolveSentryBuild(
		{ SENTRY_AUTH_TOKEN: "  maintainer-token  ", VERSION: "1.0.1" },
		{ version: "  1.1.0  " },
	);
	assert.equal(enabled.enabled, true);
	assert.equal(enabled.sourcemap, "hidden");
	assert.equal(enabled.authToken, "maintainer-token");
	assert.equal(enabled.release, "1.1.0");
	assert.throws(
		() => resolveSentryBuild({ SENTRY_AUTH_TOKEN: "token" }, { version: "  " }),
		/package\.json version/,
	);

	const rollupConfig = readFileSync("./build/rollup.config.mjs", "utf8");
	assert.match(
		rollupConfig,
		/resolveSentryBuild\(readBuildSettings\(\), packageMetadata\)/,
	);
	assert.match(rollupConfig, /name: sentry\.release/);
	assert.doesNotMatch(rollupConfig, /name: settings\.VERSION/);
});

test("test_frontend_entries_and_startup_budget_contract", () => {
	assert.equal(
		viewEntryUrl("manual"),
		"./chunks/views/manual.js?v=development",
	);
	assert.equal(viewEntryUrl("task"), "./chunks/views/index.js?v=development");
	assert.equal(viewEntryUrl("missing"), null);
	assert.deepEqual(Object.keys(VIEW_ENTRIES).sort(), [
		"admin",
		"analytics",
		"automation",
		"builder",
		"file",
		"help",
		"home",
		"index",
		"manual",
		"messages",
		"page",
		"project",
		"report",
		"results",
		"taskHistory",
		"user",
	]);
	assert.equal(VIEW_REGISTRY.category.entry, VIEW_REGISTRY.form.entry);
	const documentedBudgets = Object.fromEntries(
		[
			...readFileSync("documentation/INFRA_BUILD.md", "utf8").matchAll(
				/^\| `([a-z]+)` \| [^|]+ \| ([0-9]+) \|$/gm,
			),
		].map(([, key, kib]) => [key, Number(kib) * 1024]),
	);
	assert.deepEqual(documentedBudgets, STARTUP_BUDGETS);

	const chunk = ({ name, code = "x", imports = [], modules = {} }) => ({
		type: "chunk",
		fileName: name === "main" ? "script.js" : `chunks/views/${name}.js`,
		name,
		code,
		imports,
		modules,
		isEntry: true,
	});
	const bundle = {};
	for (const name of [
		"main",
		"manual",
		"help",
		"results",
		"analytics",
		"project",
		"page",
		"home",
		"user",
		"index",
		"file",
		"report",
		"admin",
		"builder",
	]) {
		const item = chunk({
			name,
			code: "x".repeat(name === "builder" ? 180 * 1024 : 1024),
			modules: { [`/src/script/views/${name}.mjs`]: {} },
		});
		bundle[item.fileName] = item;
	}
	validateStartupBudgets(bundle);

	const oversized = structuredClone(bundle);
	oversized["script.js"].code = "x".repeat(STARTUP_BUDGETS.main + 1);
	assert.throws(() => validateStartupBudgets(oversized), /main boot closure/);

	const pageBudget = structuredClone(bundle);
	const page = pageBudget["chunks/views/page.js"];
	page.code = "x".repeat(
		STARTUP_BUDGETS.page - bundle["script.js"].code.length,
	);
	validateStartupBudgets(pageBudget);
	page.code += "x";
	assert.throws(
		() => validateStartupBudgets(pageBudget),
		/main \+ Core view page/,
	);

	const otherCore = structuredClone(bundle);
	otherCore["chunks/views/home.js"].code = "x".repeat(
		STARTUP_BUDGETS.core - bundle["script.js"].code.length + 1,
	);
	assert.throws(
		() => validateStartupBudgets(otherCore),
		/main \+ Core view home/,
	);

	for (const extension of [".mjs", ".ts", ".mts"]) {
		const forbidden = structuredClone(bundle);
		const module = CORE_FORBIDDEN_MODULES[0].replace(/\.mjs$/, extension);
		forbidden["chunks/views/page.js"].modules = {
			[`/src/script${module}`]: {},
		};
		assert.throws(
			() => validateStartupBudgets(forbidden),
			/statically includes/,
		);
	}

	for (const module of ["watcher", "reconciler", "modals"]) {
		const revisions = structuredClone(bundle);
		const revisionFile = "chunks/form-revisions.js";
		const bridgeFile = "chunks/revision-bridge.js";
		revisions[revisionFile] = {
			type: "chunk",
			fileName: revisionFile,
			name: "form-revisions",
			code: "x",
			isEntry: false,
			imports: [],
			modules: { [`/src/script/forms/revisions/${module}.mjs`]: {} },
		};
		revisions[bridgeFile] = {
			type: "chunk",
			fileName: bridgeFile,
			name: "revision-bridge",
			code: "x",
			isEntry: false,
			imports: [revisionFile],
			modules: {},
		};
		revisions["chunks/views/page.js"].dynamicImports = [bridgeFile];
		assert.doesNotThrow(() => validateStartupBudgets(revisions));
		revisions["chunks/views/page.js"].imports = [bridgeFile];
		assert.throws(
			() => validateStartupBudgets(revisions),
			/Core view page statically includes .*forms\/revisions\//,
			`${module} must remain outside the Core startup closure`,
		);
	}
});

test("test_templates_preload_registered_view_and_interaction_foundations", () => {
	const base = readFileSync(
		"lagniappe/web/templates/layouts/base.html",
		"utf8",
	);
	assert.match(base, /rel="modulepreload"/);
	assert.match(base, /view_preloads\.get\(view_entry,\s*\(\)\)/);
	assert.match(
		base,
		/href="\{\{ preload_href \}\}\?v=\{\{ CONFIG\.BUILD_ID \}\}"/,
	);
	assert.match(
		base,
		/if not public_page\|default\(false\)[\s\S]*?\/chunks\/combobox\.js\?v=\{\{ CONFIG\.BUILD_ID \}\}[\s\S]*?endif/,
	);
	assert.doesNotMatch(base, /\/chunks\/combobox-fields\.js/);
	assert.doesNotMatch(
		base,
		/\/chunks\/(?:core|endpoints|errors|request|shell|utilities)\.js/,
	);

	const generatedPreloads = readFileSync(
		"lagniappe/web/start/styles/view_preloads.py",
		"utf8",
	);
	const preloadsJson = generatedPreloads
		.replace(/^#.*\n/, "")
		.replace(/^VIEW_PRELOADS\s*=\s*/, "")
		.trim();
	const viewPreloads = JSON.parse(preloadsJson);
	for (const entry of Object.keys(VIEW_ENTRIES)) {
		const list = viewPreloads[entry];
		assert.ok(Array.isArray(list), `view_preloads missing ${entry}`);
		assert.equal(list[0], `/chunks/views/${entry}.js`);
		assert.ok(list.includes("/chunks/connectivity.js"));
		assert.ok(list.includes("/chunks/foundation.js"));
		assert.ok(list.includes("/chunks/upstreamUnavailable.js"));
	}
	assert.ok(viewPreloads.page.includes("/chunks/ui-resources.js"));
	assert.ok(viewPreloads.report.includes("/chunks/ui-resources.js"));
	assert.ok(viewPreloads.report.includes("/chunks/entity-foundation.js"));
	assert.ok(viewPreloads.user.includes("/chunks/index-foundation.js"));
	assert.ok(viewPreloads.project.includes("/chunks/protocol.js"));
	assert.ok(viewPreloads.builder.includes("/chunks/forms.js"));
	assert.ok(viewPreloads.builder.includes("/chunks/modal.js"));

	const templates = [
		"analytics/index.html",
		"categories/index.html",
		"files/file.html",
		"forms/builder.html",
		"forms/index.html",
		"home/admin.html",
		"home/home.html",
		"manual/index.html",
		"pages/page.html",
		"projects/project.html",
		"search/search.html",
		"tasks/index.html",
		"tools/report.html",
		"users/index.html",
	];
	for (const template of templates) {
		const source = readFileSync(`lagniappe/web/templates/${template}`, "utf8");
		const match = source.match(/^\{% set view_entry = "([^"]+)" %\}/m);
		assert.ok(match, `${template} does not declare its view entry`);
		assert.ok(
			VIEW_ENTRIES[match[1]],
			`${template} uses unknown entry ${match[1]}`,
		);
		assert.equal(
			(source.match(/view_entry\s*=/g) || []).length,
			1,
			`${template} declares multiple view preloads`,
		);
	}
});

test("test_interaction_preloads_have_stable_manual_chunks", () => {
	const root = "/checkout/src/script/";
	for (const module of [
		"generated/endpoints.ts",
		"shared/endpoints.ts",
		"shared/errors.ts",
		"shared/notificationState.ts",
		"shared/request.ts",
		"shared/transitions.ts",
		"shared/utilities.ts",
		"views/base/shell.ts",
	]) {
		assert.equal(interactionFoundationChunk(`${root}${module}`), "foundation");
	}
	assert.equal(
		interactionFoundationChunk(`${root}shared/connectivity.ts`),
		"connectivity",
	);
	assert.equal(
		interactionFoundationChunk("/checkout/config/browser_protocol.json"),
		"connectivity",
	);
	for (const module of [
		"elements/nav.ts",
		"views/base/component.ts",
		"views/base/core.ts",
		"views/base/reconciliation.ts",
		"views/base/services.ts",
		"views/base/task.ts",
		"widgets/loader.ts",
	]) {
		assert.equal(
			interactionFoundationChunk(`${root}${module}`),
			"core-foundation",
		);
	}
	assert.equal(
		interactionFoundationChunk(`${root}views/base/entity.ts`),
		"entity-foundation",
	);
	for (const module of [
		"views/base/index.ts",
		"widgets/tables/visibilityState.ts",
	]) {
		assert.equal(
			interactionFoundationChunk(`${root}${module}`),
			"index-foundation",
		);
	}
	assert.equal(interactionFoundationChunk(`${root}views/home.ts`), undefined);
	for (const module of [
		"elements/editor/collaborative.ts",
		"elements/editor/drafts.ts",
		"elements/editor/readCache.ts",
		"elements/editor/toolbar.ts",
		"elements/editor/aiStatus.ts",
		"elements/editor/options/documentHistory.ts",
		"elements/editor/extensions/ui.ts",
		"elements/editor/extensions/controllers.ts",
		"elements/editor/extensions/floatingPopover.ts",
		"elements/editor/extensions/caretSuggestionPopup.ts",
		"elements/editor/extensions/containerBlock.ts",
		"elements/editor/editor.ts",
	]) {
		assert.equal(interactionFoundationChunk(`${root}${module}`), "document");
	}
	for (const module of [
		"@tiptap/core/dist/index.js",
		"prosemirror-model/dist/index.js",
		"yjs/dist/yjs.mjs",
	]) {
		assert.equal(
			interactionFoundationChunk(`/checkout/node_modules/${module}`),
			"document",
		);
	}
	assert.equal(
		interactionFoundationChunk(`${root}widgets/user.ts`),
		"user-tools",
	);
	assert.equal(
		interactionFoundationChunk(`${root}widgets/userPermissions.ts`),
		"user-tools",
	);
	assert.equal(
		interactionFoundationChunk(`${root}forms/controller.ts`),
		"forms",
	);
	// Optional editor dialogs and specialized form fields keep their lazy boundary.
	for (const module of [
		"elements/editor/options/addLink.ts",
		"elements/editor/options/findReplace.ts",
		"elements/editor/options/documentOutline.ts",
		"elements/editor/options/togglePicker.ts",
	]) {
		assert.equal(
			interactionFoundationChunk(`${root}${module}`),
			"editor-dialogs",
		);
	}
	assert.equal(
		interactionFoundationChunk(
			`${root}elements/editor/extensions/codeLanguages.ts`,
		),
		"code-languages",
	);
	assert.equal(
		interactionFoundationChunk(
			`${root}elements/editor/extensions/syntaxHighlight.ts`,
		),
		"editor-syntax",
	);
	assert.equal(
		interactionFoundationChunk(`${root}shared/publicCodeBlocks.ts`),
		"editor-syntax",
	);
	assert.equal(
		interactionFoundationChunk(
			"/checkout/node_modules/highlight.js/es/core.js",
		),
		"editor-syntax",
	);
	assert.equal(
		interactionFoundationChunk(
			`${root}elements/editor/options/toolbarButtons.ts`,
		),
		"document",
	);
	assert.equal(
		interactionFoundationChunk(`${root}widgets/uploadFile.ts`),
		"uploads",
	);
	assert.equal(
		interactionFoundationChunk(`${root}shared/directUpload.ts`),
		undefined,
	);
	assert.equal(
		interactionFoundationChunk(`${root}elements/table.ts`),
		"form-complex",
	);
	assert.equal(
		interactionFoundationChunk(`${root}elements/todo.ts`),
		"form-complex",
	);
	assert.equal(
		interactionFoundationChunk(`${root}elements/select.ts`),
		"forms",
	);
	assert.equal(
		interactionFoundationChunk(`${root}elements/facetedSearch.ts`),
		"forms",
	);
	assert.equal(
		interactionFoundationChunk(`${root}elements/primitives.ts`),
		"ui-controls",
	);
	assert.equal(
		interactionFoundationChunk(`${root}forms/controls/accessRestrictions.ts`),
		"permissions",
	);
	assert.equal(
		interactionFoundationChunk(`${root}forms/controls/loader.ts`),
		"forms",
	);
	assert.equal(interactionFoundationChunk("\0virtual:styles"), undefined);
	for (const module of [
		"combobox",
		"dropdown",
		"remote",
		"results",
		"search",
	]) {
		assert.equal(
			interactionFoundationChunk(`${root}elements/combobox/${module}.ts`),
			"combobox",
		);
	}
	for (const module of ["facets", "select", "submitter"]) {
		assert.equal(
			interactionFoundationChunk(`${root}elements/combobox/${module}.ts`),
			"forms",
		);
	}
	for (const module of ["dom", "core", "utils"]) {
		assert.equal(
			interactionFoundationChunk(
				`/checkout/node_modules/@floating-ui/${module}/dist/index.mjs`,
			),
			"combobox",
		);
	}
	for (const module of ["combobox/index", "combobox/location"]) {
		assert.equal(
			interactionFoundationChunk(`${root}elements/${module}.mjs`),
			undefined,
		);
	}
});

test("test_editor_syntax_chunk_does_not_import_document_chunk", () => {
	const staticImportsOf = (filePath) => {
		const source = readFileSync(filePath, "utf8");
		const specifiers = [];
		for (const match of source.matchAll(
			/^\s*import\s+(?!type\b)[\s\S]*?\bfrom\s+["']([^"']+)["']/gm,
		)) {
			specifiers.push(match[1]);
		}
		return specifiers;
	};

	const collectChunks = (entryFiles) => {
		const visited = new Set();
		const pending = entryFiles.map((file) => resolve(file));
		const chunks = new Set();
		while (pending.length) {
			const current = pending.pop();
			if (visited.has(current)) continue;
			visited.add(current);
			const chunk = interactionFoundationChunk(current);
			if (chunk) chunks.add(chunk);
			for (const specifier of staticImportsOf(current)) {
				if (!specifier.startsWith(".")) continue;
				pending.push(resolve(dirname(current), specifier));
			}
		}
		return chunks;
	};

	const editorSyntaxChunks = collectChunks([
		"src/script/shared/publicCodeBlocks.ts",
		"src/script/elements/editor/extensions/syntaxHighlight.ts",
	]);
	assert.ok(editorSyntaxChunks.has("editor-syntax"));
	assert.ok(editorSyntaxChunks.has("code-languages"));
	assert.equal(
		editorSyntaxChunks.has("document"),
		false,
		"editor-syntax must not pull the document chunk into public pages",
	);

	const codeLanguagesChunks = collectChunks([
		"src/script/elements/editor/extensions/codeLanguages.ts",
	]);
	assert.ok(codeLanguagesChunks.has("code-languages"));
	assert.equal(codeLanguagesChunks.has("document"), false);
	assert.equal(
		codeLanguagesChunks.has("editor-syntax"),
		false,
		"code-languages must stay independent of editor-syntax so highlight.js stays lazy",
	);
});

test("test_rollup_modes_preserve_bundle_and_publication_contracts", async () => {
	const repositoryRoot = process.cwd();
	const fixture = mkdtempSync(join(tmpdir(), "lagniappe-build-version-"));
	const inventory = join(fixture, "inventory.json");
	const originalInventory = process.env.LAGNIAPPE_FRONTEND_ARTIFACT_INVENTORY;
	const originalBuildId = process.env.LAGNIAPPE_FRONTEND_BUILD_ID;
	process.env.LAGNIAPPE_FRONTEND_ARTIFACT_INVENTORY = inventory;
	process.env.LAGNIAPPE_FRONTEND_BUILD_ID = "bversiontest";
	try {
		mkdirSync(join(fixture, "config/files"), { recursive: true });
		writeFileSync(
			join(fixture, "config/files/lagniappe_settings.yaml"),
			"VERSION: 9.8.7\n",
		);
		writeFileSync(
			join(fixture, "package.json"),
			JSON.stringify({ version: "1.2.3" }),
		);
		process.chdir(fixture);
		for (const [config, mode] of [
			["rollup.config.mjs", "production"],
			["rollup.dev.config.mjs", "development"],
		]) {
			const { default: bundles } = await import(
				pathToFileURL(join(repositoryRoot, "build", config))
			);
			assert.equal(bundles.length, 3);
			const [login, sentry, main] = bundles;
			assert.equal(login.input, "./src/script/login.ts");
			assert.equal(sentry.input, "./src/script/sentry.ts");
			assert.equal(login.output.file, "./lagniappe/web/static/login.js");
			assert.equal(login.output.inlineDynamicImports, true);
			assert.equal(sentry.output.inlineDynamicImports, true);
			assert.equal(sentry.output.file, "./lagniappe/web/static/sentry.js");
			assert.equal(main.input.main, "./src/script/main.ts");
			assert.equal(main.input.public, "./src/script/public.ts");
			assert.deepEqual(
				Object.keys(main.input).sort(),
				["main", "public", ...Object.keys(VIEW_ENTRIES)].sort(),
			);
			for (const [name, source] of Object.entries(VIEW_ENTRIES)) {
				assert.equal(
					main.input[name],
					`./src/script/${source.replace(/^\.\//, "")}`,
				);
				assert.equal(
					main.output.entryFileNames({ name }),
					"chunks/views/[name].js",
				);
			}
			assert.equal(main.output.entryFileNames({ name: "main" }), "script.js");
			assert.equal(
				main.output.entryFileNames({ name: "public" }),
				"chunks/views/[name].js",
			);
			assert.equal(main.output.chunkFileNames, "chunks/[name].js");
			assert.equal(main.output.dir, "./lagniappe/web/static/");
			assert.equal(main.output.manualChunks, interactionFoundationChunk);
			assert.equal(main.output.onlyExplicitManualChunks, true);

			const dependencyEval = {
				code: "EVAL",
				id: "/node_modules/vendor/index.js",
			};
			const applicationEval = { code: "EVAL", id: "/src/script/app.mjs" };
			const editorCycle = {
				code: "CIRCULAR_DEPENDENCY",
				ids: ["/node_modules/y-prosemirror/index.js"],
			};
			const applicationCycle = {
				code: "CIRCULAR_DEPENDENCY",
				ids: ["/src/script/app.mjs"],
			};
			const otherWarning = {
				code: "OTHER",
				id: "/node_modules/vendor/index.js",
			};
			const pluginInstances = new Set();
			for (const bundle of bundles) {
				assert.equal(bundle.output.format, "esm");
				assert.match(bundle.output.banner, /third-party-licenses\.txt/);
				assert.equal(
					bundle.output.sourcemap,
					mode === "production" ? false : undefined,
				);
				assert.equal(
					bundle.output.minifyInternalExports,
					mode === "production" ? true : undefined,
				);
				assert.equal(
					bundle.plugins.some((plugin) => plugin.name === "esbuild-minify"),
					mode === "production",
				);
				assert.ok(bundle.plugins.some((plugin) => plugin.name === "json"));
				assert.ok(
					bundle.plugins.some((plugin) => plugin.name === "node-resolve"),
				);
				for (const plugin of bundle.plugins) {
					assert.ok(
						!pluginInstances.has(plugin),
						`${plugin.name} shares state across bundles`,
					);
					pluginInstances.add(plugin);
				}
				const forwarded = [];
				for (const warning of [
					dependencyEval,
					applicationEval,
					editorCycle,
					applicationCycle,
					otherWarning,
				]) {
					bundle.onwarn(warning, (value) => forwarded.push(value));
				}
				assert.deepEqual(
					forwarded,
					bundle === main
						? [applicationEval, applicationCycle, otherWarning]
						: [applicationEval, editorCycle, applicationCycle, otherWarning],
				);
			}
			const pluginNames = main.plugins.map((plugin) => plugin.name);
			assert.equal(
				pluginNames.includes("startup-budget"),
				mode === "production",
			);
			assert.ok(
				pluginNames.indexOf("version-chunk-imports") <
					pluginNames.indexOf("replace"),
			);
			assert.equal(
				pluginNames.indexOf("postcss") < pluginNames.indexOf("replace"),
				mode === "production",
			);
			assert.equal(pluginNames.at(-1), "record-final-build-artifacts");
			const recorder = main.plugins.at(-1);
			recorder.writeBundle();
			const metadata = JSON.parse(readFileSync(inventory, "utf8"));
			assert.equal(metadata.version, "1.2.3", config);
			assert.equal(metadata.mode, mode);
			assert.equal(metadata.build_id, "bversiontest");
			assert.deepEqual(metadata.artifacts, [
				"lagniappe/web/start/styles/fonts.py",
				"lagniappe/web/start/styles/icons.py",
				"lagniappe/web/start/styles/styles.py",
				"lagniappe/web/start/styles/view_preloads.py",
				"lagniappe/web/static/sw.js",
			]);
			const versions = [];
			for (const bundle of bundles) {
				const replacement = bundle.plugins.find(
					(plugin) => plugin.name === "replace",
				);
				const versionCode =
					mode === "production" ? '"__VERSION__"' : "__VERSION__";
				const transformed = replacement.transform.call(
					{},
					`export const version = ${versionCode}; export const mode = process.env.NODE_ENV;`,
					"version.js",
				);
				const values = await import(
					`data:text/javascript,${encodeURIComponent(transformed.code)}`
				);
				assert.equal(values.mode, mode);
				versions.push(values.version);
				if (mode === "production") assert.equal(values.version, "1.2.3");
				else
					assert.equal(new Date(values.version).toISOString(), values.version);
				if (bundle === main) {
					const buildId = replacement.transform.call(
						{},
						"export default __BUILD_ID__;",
						"build.js",
					);
					assert.equal(buildId.code, 'export default "bversiontest";');
				}
			}
			assert.equal(new Set(versions).size, 1);
		}
	} finally {
		process.chdir(repositoryRoot);
		if (originalInventory === undefined) {
			delete process.env.LAGNIAPPE_FRONTEND_ARTIFACT_INVENTORY;
		} else {
			process.env.LAGNIAPPE_FRONTEND_ARTIFACT_INVENTORY = originalInventory;
		}
		if (originalBuildId === undefined) {
			delete process.env.LAGNIAPPE_FRONTEND_BUILD_ID;
		} else {
			process.env.LAGNIAPPE_FRONTEND_BUILD_ID = originalBuildId;
		}
		rmSync(fixture, { recursive: true, force: true });
	}
});
