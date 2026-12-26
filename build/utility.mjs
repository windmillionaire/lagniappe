import { createHash, randomBytes } from "node:crypto";
import {
	existsSync,
	mkdirSync,
	readdirSync,
	readFileSync,
	renameSync,
	rmSync,
	unlinkSync,
	writeFileSync,
} from "node:fs";
import { posix as path } from "node:path";
import * as yaml from "js-yaml";
import MagicString from "magic-string";
import postcss from "postcss";
import { renderServiceWorker } from "./serviceWorker.mjs";
import { viewPreloadMap } from "./startupBudget.mjs";

const STYLE_PIPELINE = JSON.parse(
	readFileSync("./src/style/pipeline.json", "utf8"),
);
const STYLE_REGISTRY_SCHEMA = JSON.parse(
	readFileSync(`./${STYLE_PIPELINE.registry.schema}`, "utf8"),
);
const rawIconsYaml = yaml.load(
	readFileSync(`./${STYLE_PIPELINE.registry.icons}`, "utf8"),
);
const ICON_REGISTRY_SCHEMA = JSON.parse(
	readFileSync(`./${STYLE_PIPELINE.registry.icons_schema}`, "utf8"),
);
const rawStylesYaml = yaml.load(
	readFileSync(`./${STYLE_PIPELINE.registry.styles}`, "utf8"),
);
const BOOT_CONNECTIVITY_MODULE = "shared/connectivity.mjs";
const INTERACTION_FOUNDATION_MODULES = new Set([
	"generated/endpoints.mjs",
	"shared/coalescingRunner.mjs",
	"shared/disposables.mjs",
	"shared/storage.mjs",
	"shared/queryLifecycle.mjs",
	"shared/endpoints.mjs",
	"shared/errors.mjs",
	"shared/notificationState.mjs",
	"shared/popover.mjs",
	"shared/request.mjs",
	"shared/transitions.mjs",
	"shared/utilities.mjs",
	"views/base/shell.mjs",
]);
const CORE_FOUNDATION_MODULES = new Set([
	"elements/nav.mjs",
	"views/base/component.mjs",
	"views/base/core.mjs",
	"views/base/keyedCollection.mjs",
	"views/base/reconciliation.mjs",
	"views/base/services.mjs",
	"views/base/task.mjs",
	"widgets/base/widget.mjs",
	"widgets/loader.mjs",
]);
const INDEX_FOUNDATION_MODULES = new Set([
	"views/base/index.mjs",
	"widgets/tables/visibilityState.mjs",
]);
const USER_INDEX_MODULES = new Set([
	"widgets/user.mjs",
	"widgets/userPermissions.mjs",
]);
const COMBOBOX_MODULES = new Set([
	"elements/entityMenu.mjs",
	"elements/combobox/combobox.mjs",
	"elements/combobox/dropdown.mjs",
	"elements/combobox/remote.mjs",
	"elements/combobox/results.mjs",
	"elements/combobox/search.mjs",
]);
// Both collaborative and independent editors use the same engine and toolbar.
// Keep optional toolbar forms in their lazy modules.
const DOCUMENT_MODULES = new Set([
	"elements/editor/collaborative.mjs",
	"elements/editor/drafts.mjs",
	"elements/editor/readCache.mjs",
	"elements/editor/versions.mjs",
	"elements/editor/editor.mjs",
	"elements/editor/toolbar.mjs",
	"elements/editor/aiStatus.mjs",
	"elements/editor/users.mjs",
	"elements/editor/config.mjs",
	"elements/editor/dropdowns.mjs",
	"elements/editor/options/registry.mjs",
	"elements/editor/options/markdownPaste.mjs",
	"elements/editor/options/menuItems.mjs",
	"elements/editor/options/toolbarButtons.mjs",
	"elements/editor/options/documentHistory.mjs",
]);
const DOCUMENT_PACKAGES = new Set([
	"lib0",
	"yjs",
	"orderedmap",
	"w3c-keyname",
	"linkifyjs",
	"rope-sequence",
]);
// Form infrastructure, small fields and picker adapters are used together by
// Builder, Page Info, and Task forms. Complex fields and upload UI remain lazy.
const FORM_MODULES = new Set([
	"elements/select.mjs",
	"elements/link.mjs",
	"elements/bookmark.mjs",
	"elements/facetedSearch.mjs",
	"elements/combobox/submitter.mjs",
	"elements/combobox/facets.mjs",
	"elements/combobox/select.mjs",
	"forms/controller.mjs",
	"forms/renderer.mjs",
	"forms/controls/loader.mjs",
	"elements/loader.mjs",
	"elements/base/baseElement.mjs",
	"elements/input.mjs",
	"elements/textarea.mjs",
	"elements/checkbox.mjs",
	"elements/radio.mjs",
	"elements/html.mjs",
	"elements/status.mjs",
]);
// Explicit feature boundaries keep optional tools lazy without fragmenting each
// tool into a request per source module. Shared libraries remain single-copy.
const FEATURE_CHUNK_MODULES = {
	"ui-resources": [
		"generated/styles.mjs",
		"generated/icons.mjs",
		"shared/icons.mjs",
	],
	"form-widgets": [
		"widgets/base/formWidget.mjs",
		"widgets/form.mjs",
		"forms/migrationNotice.mjs",
		"forms/representation.mjs",
		"forms/reviewBar.mjs",
		"forms/syncState.mjs",
		"forms/stateSnapshot.mjs",
	],
	"form-sections": [
		"elements/sectionToggle.mjs",
		"elements/dueDate.mjs",
		"elements/sections.mjs",
		"elements/autofill.mjs",
	],
	account: ["shared/user.mjs", "shared/logout.mjs"],
	"offline-replay": ["shared/offlineQueue.mjs", "views/base/offlineReplay.mjs"],
	"admin-tools": [
		"widgets/siteSettings.mjs",
		"widgets/siteSettings/administrators.mjs",
		"widgets/siteSettings/aiModels.mjs",
		"widgets/siteSettings/base.mjs",
		"widgets/siteSettings/deployment.mjs",
		"widgets/siteSettings/image.mjs",
		"widgets/siteSettings/installationAccess.mjs",
		"widgets/siteSettings/maintenance.mjs",
		"widgets/siteSettings/providers.mjs",
		"widgets/siteSettings/publicPages.mjs",
	],
	"builder-controls": [
		"views/builder/conditions/base.mjs",
		"views/builder/conditions/columns.mjs",
		"views/builder/conditions/modify.mjs",
		"views/builder/conditions/options.mjs",
		"views/builder/conditions/status.mjs",
		"views/builder/conditions/visibility.mjs",
	],
	"index-tools": [
		"widgets/tables/indexTable.mjs",
		"widgets/tables/mobileControls.mjs",
		"widgets/tables/sorting.mjs",
		"widgets/tables/visibility.mjs",
	],
	"table-aggregation": [
		"widgets/tables/aggregationMath.mjs",
		"widgets/tables/aggregation.mjs",
	],
	"history-charts": [
		"widgets/charts/chartMath.mjs",
		"widgets/charts/historyCharts.mjs",
	],
	"page-tools": [
		"widgets/documentSettings.mjs",
		"widgets/pagePhoto.mjs",
		"widgets/pageInfo.mjs",
		"widgets/pagePermissions.mjs",
		"widgets/note.mjs",
	],
	"project-tools": ["widgets/projectInfo.mjs", "widgets/modelTasks.mjs"],
	"task-tools": [
		"widgets/taskForm.mjs",
		"widgets/taskHistory.mjs",
		"widgets/taskSettings.mjs",
		"widgets/taskChips.mjs",
		"widgets/pageTaskList.mjs",
	],
	"home-tools": [
		"widgets/home/activity.mjs",
		"widgets/home/lists.mjs",
		"widgets/home/tasks.mjs",
	],
	uploads: [
		"widgets/tools.mjs",
		"elements/base/baseUpload.mjs",
		"elements/upload.mjs",
		"elements/taskUpload.mjs",
		"widgets/uploadFile.mjs",
		"widgets/ingressUpload.mjs",
	],
	"editor-dialogs": [
		"elements/editor/options/generateText.mjs",
		"elements/editor/options/pinVersion.mjs",
		"elements/editor/options/setColor.mjs",
		"elements/editor/options/setFontFamily.mjs",
		"elements/editor/options/togglePicker.mjs",
		"elements/editor/options/setImage.mjs",
		"elements/editor/options/addLink.mjs",
		"elements/editor/options/addImage.mjs",
		"elements/editor/options/addYouTube.mjs",
		"elements/editor/options/findReplace.mjs",
		"elements/editor/options/documentOutline.mjs",
	],
	"code-languages": ["elements/editor/extensions/codeLanguages.mjs"],
	"editor-syntax": [
		"elements/editor/extensions/syntaxHighlight.mjs",
		"shared/publicCodeBlocks.mjs",
	],
	"ui-controls": [
		"elements/primitives.mjs",
		"elements/buttons.mjs",
		"elements/formatting.mjs",
	],
	"date-picker": ["elements/datePicker.mjs"],
	permissions: [
		"forms/controls/permissionSections.mjs",
		"forms/controls/accessRestrictions.mjs",
	],
	"form-complex": [
		"elements/table.mjs",
		"elements/todo.mjs",
		"elements/signature.mjs",
	],
};

const atomicWriteFileSync = (pathValue, content) => {
	if (existsSync(pathValue) && readFileSync(pathValue, "utf8") === content)
		return;
	mkdirSync(path.dirname(pathValue), { recursive: true });
	const temporary = `${pathValue}.tmp-${process.pid}`;
	try {
		writeFileSync(temporary, content);
		renameSync(temporary, pathValue);
	} finally {
		rmSync(temporary, { force: true });
	}
};

/**
 * Keep the interaction-critical view graph in stable chunks so templates can
 * preload it without depending on Rollup's incidental shared-chunk split.
 * Connectivity stays separate because the main boot entry imports it too.
 *
 */
const interactionFoundationChunk = (id) => {
	const normalized = id.replaceAll("\\", "/");
	// Toolbar options also import Tiptap helpers; share the editor implementation
	// with them without extracting a second engine chunk or copying its code.
	const dependency = normalized.split("/node_modules/").at(-1);
	if (dependency !== normalized && dependency.startsWith("@floating-ui/"))
		return "combobox";
	if (dependency !== normalized && dependency.startsWith("highlight.js/"))
		return "editor-syntax";
	if (
		dependency !== normalized &&
		(dependency.startsWith("@tiptap/") ||
			dependency.startsWith("prosemirror-") ||
			DOCUMENT_PACKAGES.has(dependency.split("/")[0]))
	)
		return "document";
	if (normalized.endsWith("/config/browser_protocol.json")) {
		return "connectivity";
	}
	const marker = "/src/script/";
	const sourceIndex = normalized.lastIndexOf(marker);
	if (sourceIndex === -1) return undefined;
	const relative = normalized
		.slice(sourceIndex + marker.length)
		.replace(/\.m?ts$/, ".mjs");
	for (const [chunk, modules] of Object.entries(FEATURE_CHUNK_MODULES)) {
		if (modules.includes(relative)) return chunk;
	}
	if (relative === BOOT_CONNECTIVITY_MODULE) return "connectivity";
	if (relative === "views/base/entity.mjs") return "entity-foundation";
	if (INDEX_FOUNDATION_MODULES.has(relative)) return "index-foundation";
	if (CORE_FOUNDATION_MODULES.has(relative)) return "core-foundation";
	if (FORM_MODULES.has(relative)) return "forms";
	if (USER_INDEX_MODULES.has(relative)) return "user-tools";
	if (COMBOBOX_MODULES.has(relative)) return "combobox";
	if (
		DOCUMENT_MODULES.has(relative) ||
		relative.startsWith("elements/editor/extensions/")
	)
		return "document";
	return INTERACTION_FOUNDATION_MODULES.has(relative)
		? "foundation"
		: undefined;
};

const stringify = (yaml) => {
	return JSON.stringify(yaml, null, 2);
};

const STYLE_RECORD_FIELDS = new Set(STYLE_REGISTRY_SCHEMA.record_fields);
const STYLE_REQUIRED_METADATA = new Set(
	STYLE_REGISTRY_SCHEMA.required_metadata,
);
const STYLE_SURFACES = new Set(STYLE_REGISTRY_SCHEMA.surfaces);
const STYLE_EXCEPTION_FIELDS = new Set(STYLE_REGISTRY_SCHEMA.exception_fields);
const STYLE_EXCEPTION_DIAGNOSTICS = new Set(
	STYLE_REGISTRY_SCHEMA.exception_diagnostics,
);
const STYLE_ID_SEGMENT = new RegExp(STYLE_REGISTRY_SCHEMA.id_segment_pattern);
const ICON_ID_SEGMENT = new RegExp(ICON_REGISTRY_SCHEMA.id_segment_pattern);
const ICON_GLYPH = new RegExp(ICON_REGISTRY_SCHEMA.glyph_pattern);
const ICON_RECORD_FIELDS = new Set(ICON_REGISTRY_SCHEMA.record_fields);
const ICON_WEIGHTS = new Set(ICON_REGISTRY_SCHEMA.weights);

const normalizeIconRegistry = (value, path = "icons") => {
	if (
		!value ||
		typeof value !== "object" ||
		Array.isArray(value) ||
		Object.keys(value).length === 0
	) {
		throw new TypeError(`${path} must be a non-empty mapping`);
	}

	if (Object.hasOwn(value, "glyph")) {
		const unknown = Object.keys(value).filter(
			(key) => !ICON_RECORD_FIELDS.has(key),
		);
		if (unknown.length) {
			throw new TypeError(
				`${path} has unknown icon fields: ${unknown.join(", ")}`,
			);
		}
		if (typeof value.glyph !== "string" || !ICON_GLYPH.test(value.glyph)) {
			throw new TypeError(`${path}.glyph must be a Material Symbol name`);
		}
		if (value.fill !== 0 && value.fill !== 1) {
			throw new TypeError(`${path}.fill must be 0 or 1`);
		}
		if (Object.hasOwn(value, "weight") && !ICON_WEIGHTS.has(value.weight)) {
			throw new TypeError(
				`${path}.weight must be one of ${[...ICON_WEIGHTS].join(", ")}`,
			);
		}
		if (Object.hasOwn(value, "spin") && typeof value.spin !== "boolean") {
			throw new TypeError(`${path}.spin must be a boolean`);
		}
		return { ...value };
	}
	if (Object.keys(value).some((key) => ICON_RECORD_FIELDS.has(key))) {
		throw new TypeError(`${path} must define glyph and fill together`);
	}

	return Object.fromEntries(
		Object.entries(value).map(([key, child]) => {
			if (!ICON_ID_SEGMENT.test(key)) {
				throw new TypeError(`${path} has invalid icon ID segment ${key}`);
			}
			const childPath = `${path}.${key}`;
			return [key, normalizeIconRegistry(child, childPath)];
		}),
	);
};

const iconsYaml = normalizeIconRegistry(rawIconsYaml);

const normalizeStyleRegistry = (
	value,
	path = "styles",
	{ surface = null } = {},
) => {
	const records = new Map();
	const collect = (node, nodePath) => {
		if (!node || typeof node !== "object" || Array.isArray(node)) {
			throw new TypeError(
				`${nodePath} must be a mapping or typed style record`,
			);
		}
		const isRecord =
			Object.hasOwn(node, "classes") || Object.hasOwn(node, "alias");
		if (!isRecord) {
			for (const [key, child] of Object.entries(node)) {
				if (!STYLE_ID_SEGMENT.test(key)) {
					throw new TypeError(
						`${nodePath} has invalid style ID segment ${key}`,
					);
				}
				collect(child, `${nodePath}.${key}`);
			}
			return;
		}
		const unknown = Object.keys(node).filter(
			(key) => !STYLE_RECORD_FIELDS.has(key),
		);
		if (unknown.length) {
			throw new TypeError(
				`${nodePath} has unknown style fields: ${unknown.join(", ")}`,
			);
		}
		if (Object.hasOwn(node, "classes") === Object.hasOwn(node, "alias")) {
			throw new TypeError(
				`${nodePath} must define exactly one of classes or alias`,
			);
		}
		if (Object.hasOwn(node, "classes") && typeof node.classes !== "string") {
			throw new TypeError(`${nodePath}.classes must be a string`);
		}
		if (Object.hasOwn(node, "alias") && typeof node.alias !== "string") {
			throw new TypeError(`${nodePath}.alias must be a semantic style ID`);
		}
		if (Object.hasOwn(node, "alias") && !node.alias.trim()) {
			throw new TypeError(`${nodePath}.alias must be a semantic style ID`);
		}
		if (Object.hasOwn(node, "intent") && typeof node.intent !== "string") {
			throw new TypeError(`${nodePath}.intent must be a string`);
		}
		for (const field of STYLE_REQUIRED_METADATA) {
			if (!Object.hasOwn(node, field)) {
				throw new TypeError(`${nodePath} must define ${field}`);
			}
		}
		if (STYLE_REQUIRED_METADATA.has("intent") && !node.intent.trim()) {
			throw new TypeError(`${nodePath}.intent must not be blank`);
		}
		if (
			Object.hasOwn(node, "surfaces") &&
			(!Array.isArray(node.surfaces) ||
				node.surfaces.some((surface) => !STYLE_SURFACES.has(surface)) ||
				new Set(node.surfaces).size !== node.surfaces.length)
		) {
			throw new TypeError(
				`${nodePath}.surfaces must contain only server/frontend`,
			);
		}
		if (STYLE_REQUIRED_METADATA.has("surfaces") && node.surfaces.length === 0) {
			throw new TypeError(`${nodePath}.surfaces must not be empty`);
		}
		for (const field of ["markers", "hooks", "css"]) {
			if (
				Object.hasOwn(node, field) &&
				(!Array.isArray(node[field]) ||
					node[field].some((item) => typeof item !== "string"))
			) {
				throw new TypeError(`${nodePath}.${field} must be a list of strings`);
			}
			if (
				Array.isArray(node[field]) &&
				new Set(node[field]).size !== node[field].length
			) {
				throw new TypeError(`${nodePath}.${field} must not contain duplicates`);
			}
		}
		if (node.css?.some((path) => path.includes("::"))) {
			throw new TypeError(
				`${nodePath}.css must contain stylesheet paths, not path::hook`,
			);
		}
		if (
			Object.hasOwn(node, "exceptions") &&
			(!Array.isArray(node.exceptions) ||
				node.exceptions.some(
					(item) =>
						!item ||
						typeof item !== "object" ||
						Object.keys(item).length !== STYLE_EXCEPTION_FIELDS.size ||
						Object.keys(item).some(
							(field) => !STYLE_EXCEPTION_FIELDS.has(field),
						) ||
						[...STYLE_EXCEPTION_FIELDS].some(
							(field) => typeof item[field] !== "string",
						) ||
						!item.target.trim() ||
						!item.reason.trim() ||
						!STYLE_EXCEPTION_DIAGNOSTICS.has(item.diagnostic),
				))
		) {
			throw new TypeError(
				`${nodePath}.exceptions must contain valid diagnostic/target/reason records`,
			);
		}
		records.set(nodePath, node);
	};
	collect(value, path);

	const resolved = new Map();
	const resolve = (name, stack = []) => {
		if (resolved.has(name)) return resolved.get(name);
		if (stack.includes(name)) {
			throw new TypeError(
				`style alias cycle: ${[...stack, name].join(" -> ")}`,
			);
		}
		const record = records.get(name);
		if (!record) throw new TypeError(`unknown style alias target: ${name}`);
		const classes = Object.hasOwn(record, "classes")
			? record.classes
			: resolve(`${path}.${record.alias}`, [...stack, name]);
		resolved.set(name, classes);
		return classes;
	};
	for (const [name, record] of records) {
		const classes = resolve(name);
		for (const exception of record.exceptions ?? []) {
			const targetName = `${path}.${exception.target}`;
			if (!records.has(targetName)) {
				throw new TypeError(
					`${name}.exceptions has unknown target ${exception.target}`,
				);
			}
			if (targetName === name) {
				throw new TypeError(`${name}.exceptions cannot target the same style`);
			}
			if (
				exception.diagnostic === "duplicate-style-value" &&
				resolve(targetName) !== classes
			) {
				throw new TypeError(
					`${name}.exceptions targets ${exception.target} with different classes`,
				);
			}
		}
	}
	const build = (node, nodePath) => {
		if (records.has(nodePath)) {
			const record = records.get(nodePath);
			if (
				surface &&
				Array.isArray(record.surfaces) &&
				record.surfaces.length > 0 &&
				!record.surfaces.includes(surface)
			) {
				return undefined;
			}
			return resolve(nodePath);
		}
		const entries = Object.entries(node)
			.map(([key, child]) => [key, build(child, `${nodePath}.${key}`)])
			.filter(([, child]) => child !== undefined);
		if (entries.length === 0) return undefined;
		return Object.fromEntries(entries);
	};
	return build(value, path) ?? {};
};

const stylesYaml = normalizeStyleRegistry(rawStylesYaml);
const frontendStylesYaml = normalizeStyleRegistry(rawStylesYaml, "styles", {
	surface: "frontend",
});

const javascriptStyleModuleSource = (styles) => {
	return `// This file is auto-generated. Do not edit manually.\nconst STYLES = ${stringify(styles)};\nexport { STYLES };`;
};

const javascriptIconModuleSource = (icons) => {
	return `// This file is auto-generated. Do not edit manually.\nconst ICONS = ${stringify(icons)};\nexport { ICONS };`;
};

const pythonStringify = (value, depth = 0) => {
	if (value === null) return "None";
	if (value === true) return "True";
	if (value === false) return "False";
	if (typeof value === "string") return JSON.stringify(value);
	if (typeof value === "number") return String(value);
	if (Array.isArray(value)) {
		if (value.length === 0) return "[]";
		const indent = "\t".repeat(depth + 1);
		const closingIndent = "\t".repeat(depth);
		return `[\n${value.map((item) => `${indent}${pythonStringify(item, depth + 1)}`).join(",\n")}\n${closingIndent}]`;
	}
	const entries = Object.entries(value);
	if (entries.length === 0) return "{}";
	const indent = "\t".repeat(depth + 1);
	const closingIndent = "\t".repeat(depth);
	return `{\n${entries
		.map(
			([key, child]) =>
				`${indent}${JSON.stringify(key)}: ${pythonStringify(child, depth + 1)}`,
		)
		.join(",\n")}\n${closingIndent}}`;
};

const pythonStyleModuleSource = (name, registry) => {
	const warning = "# This file is auto-generated. Do not edit manually.\n";
	return `${warning}${name} = ${pythonStringify(registry)}\n`;
};

const buildStyles = () => ({
	name: "build-styles",
	buildStart: generateStyleModules,
});

const generateStyleModules = () => {
	for (const [output, content] of [
		[
			STYLE_PIPELINE.registry.javascript_styles,
			javascriptStyleModuleSource(frontendStylesYaml),
		],
		[
			STYLE_PIPELINE.registry.javascript_icons,
			javascriptIconModuleSource(iconsYaml),
		],
		[
			STYLE_PIPELINE.registry.python_styles,
			pythonStyleModuleSource("STYLES", stylesYaml),
		],
		[
			STYLE_PIPELINE.registry.python_icons,
			pythonStyleModuleSource("ICONS", iconsYaml),
		],
		[
			STYLE_PIPELINE.registry.python_fonts,
			pythonStyleModuleSource("FONTS", fontUrls),
		],
	])
		atomicWriteFileSync(output, content);
};

const withBuildVersion = (url, buildId) => {
	const hashIndex = url.indexOf("#");
	const base = hashIndex === -1 ? url : url.slice(0, hashIndex);
	const hash = hashIndex === -1 ? "" : url.slice(hashIndex);
	const separator = base.includes("?") ? "&" : "?";
	return `${base}${separator}v=${encodeURIComponent(buildId)}${hash}`;
};

const moduleSourceNodes = (node, sources = []) => {
	if (!node || typeof node !== "object") return sources;
	if (Array.isArray(node)) {
		for (const child of node) moduleSourceNodes(child, sources);
		return sources;
	}

	if (
		(node.type === "ImportDeclaration" ||
			node.type === "ExportNamedDeclaration" ||
			node.type === "ExportAllDeclaration" ||
			node.type === "ImportExpression") &&
		node.source?.type === "Literal" &&
		typeof node.source.value === "string"
	) {
		sources.push(node.source);
	}

	for (const child of Object.values(node)) {
		moduleSourceNodes(child, sources);
	}
	return sources;
};

const resolvedChunkFileName = (importerFileName, specifier) => {
	const bareSpecifier = specifier.split(/[?#]/, 1)[0];
	if (bareSpecifier.startsWith("/")) return bareSpecifier.slice(1);
	if (!bareSpecifier.startsWith(".")) return null;
	return path.normalize(
		path.join(path.dirname(importerFileName), bareSpecifier),
	);
};

/**
 * Adds the build ID to generated inter-chunk imports while leaving emitted
 * filenames stable on disk. Running before minification lets Rollup compose
 * the mutation into production source maps.
 *
 */
const versionChunkImports = (buildId) => ({
	name: "version-chunk-imports",
	renderChunk(code, chunk) {
		const chunkFileNames = new Set([
			...(chunk.imports || []),
			...(chunk.dynamicImports || []),
		]);
		if (chunkFileNames.size === 0) return null;

		const source = new MagicString(code);
		let changed = false;
		for (const node of moduleSourceNodes(this.parse(code))) {
			const importedFileName = resolvedChunkFileName(
				chunk.fileName,
				node.value,
			);
			if (!chunkFileNames.has(importedFileName)) continue;

			const raw = code.slice(node.start, node.end);
			if (!['"', "'"].includes(raw[0]) || raw.at(-1) !== raw[0]) continue;
			source.overwrite(
				node.start + 1,
				node.end - 1,
				withBuildVersion(node.value, buildId),
			);
			changed = true;
		}

		if (!changed) return null;
		return {
			code: source.toString(),
			map: source.generateMap({ hires: true }),
		};
	},
});

const PRECACHE_CORE_CHUNKS = new Set([
	"chunks/connectivity.js",
	"chunks/protocol.js",
	"chunks/foundation.js",
	"chunks/core-foundation.js",
	"chunks/entity-foundation.js",
	"chunks/index-foundation.js",
	"chunks/shared.js",
	"chunks/ui-resources.js",
	"chunks/ui-controls.js",
	"chunks/modal.js",
	"chunks/toast.js",
	"chunks/noteEditor.js",
	"chunks/upstreamUnavailable.js",
	"chunks/offline.js",
	"chunks/offline-replay.js",
	"chunks/offlineWork.js",
	"chunks/sync.js",
	"chunks/polling.js",
	"chunks/watcher.js",
	"chunks/notifications.js",
	"chunks/forms.js",
	"chunks/form-widgets.js",
	"chunks/form-sections.js",
	"chunks/form-complex.js",
	"chunks/submission.js",
	"chunks/combobox.js",
	"chunks/date-picker.js",
	"chunks/location.js",
	"chunks/baseList.js",
	"chunks/baseTable.js",
	"chunks/filterBar.js",
	"chunks/home-tools.js",
	"chunks/page-tools.js",
	"chunks/project-tools.js",
	"chunks/task-tools.js",
	"chunks/index-tools.js",
	"chunks/views/home.js",
	"chunks/views/page.js",
	"chunks/views/project.js",
	"chunks/views/index.js",
	"chunks/views/user.js",
]);

const precacheUrls = (bundle, buildId) => {
	const chunks = new Map(
		Object.values(bundle)
			.filter(
				(item) =>
					item.type === "chunk" &&
					item.fileName.startsWith("chunks/") &&
					item.fileName.endsWith(".js"),
			)
			.map((item) => [item.fileName, item]),
	);
	const selected = new Set();
	const pending = [...chunks.keys()].filter((fileName) =>
		PRECACHE_CORE_CHUNKS.has(fileName),
	);
	while (pending.length) {
		const fileName = pending.pop();
		if (selected.has(fileName)) continue;
		const chunk = chunks.get(fileName);
		if (!chunk) continue;
		selected.add(fileName);
		for (const imported of chunk.imports || []) {
			if (chunks.has(imported) && !selected.has(imported)) {
				pending.push(imported);
			}
		}
	}
	return [...selected]
		.map((fileName) => withBuildVersion(`/${fileName}`, buildId))
		.sort();
};

const generateBuildId = () => `b${randomBytes(4).toString("hex").slice(1)}`;

const updateServiceWorker = (buildId, { minify = false } = {}) => {
	return {
		name: "update-service-worker",
		writeBundle(_options, bundle) {
			atomicWriteFileSync(
				"./lagniappe/web/static/sw.js",
				renderServiceWorker(buildId, precacheUrls(bundle, buildId), {
					minify,
				}),
			);
		},
	};
};

const emitPdfWorker = () => {
	return {
		name: "emit-pdf-worker",
		generateBundle() {
			this.emitFile({
				type: "asset",
				fileName: "pdf.worker.min.mjs",
				source: readFileSync(
					"./node_modules/pdfjs-dist/build/pdf.worker.min.mjs",
				),
			});
			for (const fileName of readdirSync("./node_modules/pdfjs-dist/wasm")) {
				if (!fileName.endsWith(".js") && !fileName.endsWith(".wasm")) continue;
				this.emitFile({
					type: "asset",
					fileName: `pdfjs/wasm/${fileName}`,
					source: readFileSync(`./node_modules/pdfjs-dist/wasm/${fileName}`),
				});
			}
		},
	};
};

/**
 * Emits the repository's third-party notices beside the browser bundles so
 * downloaded minified code and copied assets have an accompanying license
 * document.
 *
 */
const emitThirdPartyLicenses = () => {
	return {
		name: "emit-third-party-licenses",
		generateBundle() {
			const directory = "./THIRD_PARTY_LICENSES";
			const source = readdirSync(directory)
				.sort()
				.map((fileName) => {
					const content = readFileSync(path.join(directory, fileName), "utf8");
					return `===== ${fileName} =====\n\n${content.trimEnd()}`;
				})
				.join("\n\n");
			this.emitFile({
				type: "asset",
				fileName: "third-party-licenses.txt",
				source: `${source}\n`,
			});
		},
	};
};

const fontAssets = readdirSync("./src/fonts")
	.filter((fileName) => fileName.endsWith(".woff2"))
	.sort()
	.map((fileName) => {
		const name = fileName.slice(0, -6);
		const source = readFileSync(`./src/fonts/${fileName}`);
		const hash = createHash("sha256").update(source).digest("hex").slice(0, 12);
		return { name, source, fileName: `fonts/${name}.${hash}.woff2` };
	});
const fontUrls = Object.fromEntries(
	fontAssets.map((asset) => [asset.name, `/${asset.fileName}`]),
);

/**
 * Process imported CSS files directly with PostCSS and emit one extracted
 * stylesheet asset without legacy rollup-plugin-postcss wrapper dependencies.
 *
 */
const processStyles = ({ extract, plugins = [] }) => {
	const extracted = new Map();
	return {
		name: "postcss",
		buildStart() {
			extracted.clear();
		},
		async transform(code, id) {
			const cleanId = id.split("?", 1)[0];
			if (!cleanId.endsWith(".css")) return null;
			const result = await postcss(plugins).process(code, {
				from: cleanId,
				to: cleanId,
				map: false,
			});
			for (const message of result.messages) {
				if (message.type === "dependency" && message.file) {
					this.addWatchFile(message.file);
				}
			}
			for (const warning of result.warnings()) {
				this.warn(warning.toString());
			}
			extracted.set(cleanId, result.css);
			return {
				code: "export default undefined;",
				map: { mappings: "" },
			};
		},
		generateBundle(_outputOptions, bundle) {
			if (extracted.size === 0) return;
			const entries = [...extracted.entries()];
			if (entries.length > 1 && typeof this.getModuleInfo === "function") {
				const order = new Map();
				const visit = (moduleId) => {
					if (!moduleId || order.has(moduleId)) return;
					order.set(moduleId, order.size);
					const info = this.getModuleInfo(moduleId);
					if (!info) return;
					for (const imported of info.importedIds ?? []) visit(imported);
				};
				for (const item of Object.values(bundle ?? {})) {
					if (item.type === "chunk" && item.isEntry) visit(item.facadeModuleId);
				}
				entries.sort(([left], [right]) => {
					const leftRank = order.get(left) ?? Number.MAX_SAFE_INTEGER;
					const rightRank = order.get(right) ?? Number.MAX_SAFE_INTEGER;
					return leftRank - rightRank;
				});
			}
			this.emitFile({
				type: "asset",
				fileName: extract,
				source: entries.map(([, css]) => css).join("\n"),
			});
		},
	};
};

/**
 * Resolve every authored font URL through the same content-addressed inventory
 * used by font emission and server-side preload links.
 *
 */
const resolveFonts = () => ({
	postcssPlugin: "resolve-fonts",
	Declaration(declaration) {
		declaration.value = declaration.value.replace(
			/\/fonts\/([a-z0-9-]+)\.woff2/g,
			(url, name) => {
				if (!fontUrls[name])
					throw declaration.error(`Missing vendored font: ${url}`);
				return fontUrls[name];
			},
		);
	},
});

/**
 * Emit all vendored text and icon webfonts with digest-derived filenames, then
 * remove obsolete fonts. Upstream maintenance inputs are never browser assets.
 *
 */
const emitFonts = () => ({
	name: "emit-fonts",
	generateBundle() {
		for (const { source, fileName } of fontAssets) {
			this.emitFile({ type: "asset", fileName, source });
		}
	},
	writeBundle(outputOptions) {
		if (!outputOptions.dir) return;
		const fontsDirectory = path.join(outputOptions.dir, "fonts");
		if (!existsSync(fontsDirectory)) return;
		const current = new Set(
			fontAssets.map((asset) => path.basename(asset.fileName)),
		);
		for (const fileName of readdirSync(fontsDirectory)) {
			if (fileName.endsWith(".woff2") && !current.has(fileName)) {
				unlinkSync(path.join(fontsDirectory, fileName));
			}
		}
	},
});

const VIEW_PRELOADS_OUTPUT = "lagniappe/web/start/styles/view_preloads.py";

const emitViewPreloads = (viewEntries) => ({
	name: "emit-view-preloads",
	generateBundle(_options, bundle) {
		atomicWriteFileSync(
			VIEW_PRELOADS_OUTPUT,
			pythonStyleModuleSource(
				"VIEW_PRELOADS",
				viewPreloadMap(bundle, viewEntries),
			),
		);
	},
});

export {
	buildStyles,
	emitFonts,
	emitPdfWorker,
	emitThirdPartyLicenses,
	emitViewPreloads,
	generateBuildId,
	generateStyleModules,
	interactionFoundationChunk,
	javascriptIconModuleSource,
	javascriptStyleModuleSource,
	normalizeIconRegistry,
	normalizeStyleRegistry,
	PRECACHE_CORE_CHUNKS,
	precacheUrls,
	processStyles,
	pythonStyleModuleSource,
	resolveFonts,
	STYLE_PIPELINE,
	updateServiceWorker,
	versionChunkImports,
};
