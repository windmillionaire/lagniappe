import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import {
	mkdirSync,
	mkdtempSync,
	readdirSync,
	readFileSync,
	rmSync,
	writeFileSync,
} from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test } from "node:test";
import postcss from "postcss";
import { rollup } from "rollup";
import {
	buildStyles,
	emitFonts,
	emitThirdPartyLicenses,
	precacheUrls,
	processStyles,
	resolveFonts,
	updateServiceWorker,
	versionChunkImports,
} from "../../build/utility.mjs";

function writeAt(root, relative, content) {
	const path = join(root, relative);
	mkdirSync(dirname(path), { recursive: true });
	writeFileSync(path, content);
}

test("test_rollup_versions_generated_chunk_imports_and_precache_urls", async () => {
	const buildId = "btest123";
	const modules = new Map([
		[
			"entry",
			`
      import { shared } from "shared";
      export { shared };
      export const loadLazy = () => import("lazy");
    `,
		],
		["shared", 'export const shared = "shared";'],
		[
			"lazy",
			`
      import { shared } from "shared";
      export const lazy = shared;
    `,
		],
	]);
	const virtualModules = {
		name: "virtual-modules",
		resolveId(source) {
			return modules.has(source) ? source : null;
		},
		load(id) {
			return modules.get(id) ?? null;
		},
	};

	const build = await rollup({
		input: "entry",
		plugins: [virtualModules, versionChunkImports(buildId)],
	});
	let output;
	try {
		({ output } = await build.generate({
			format: "esm",
			entryFileNames: "script.js",
			chunkFileNames: "chunks/[name].js",
			manualChunks(id) {
				if (id === "shared") return "shared";
			},
		}));
	} finally {
		await build.close();
	}

	const chunks = Object.fromEntries(
		output
			.filter((item) => item.type === "chunk")
			.map((item) => [item.fileName, item]),
	);
	assert.deepEqual(Object.keys(chunks).sort(), [
		"chunks/lazy.js",
		"chunks/shared.js",
		"script.js",
	]);
	assert.match(chunks["script.js"].code, /\.\/chunks\/shared\.js\?v=btest123/);
	assert.match(chunks["script.js"].code, /\.\/chunks\/lazy\.js\?v=btest123/);
	assert.match(chunks["chunks/lazy.js"].code, /\.\/shared\.js\?v=btest123/);
	assert.ok(!Object.keys(chunks).some((fileName) => fileName.includes("?")));

	const precacheBundle = {
		...chunks,
		"chunks/views/home.js": {
			type: "chunk",
			fileName: "chunks/views/home.js",
			imports: ["chunks/lazy.js"],
		},
		"chunks/filePdfPreview.js": {
			type: "chunk",
			fileName: "chunks/filePdfPreview.js",
		},
		"chunks/builder.js": {
			type: "chunk",
			fileName: "chunks/builder.js",
		},
		"chunks/document.js": {
			type: "chunk",
			fileName: "chunks/document.js",
		},
		"chunks/admin-tools.js": {
			type: "chunk",
			fileName: "chunks/admin-tools.js",
		},
		"chunks/views/manual.js": {
			type: "chunk",
			fileName: "chunks/views/manual.js",
		},
		"chunks/views/public.js": {
			type: "chunk",
			fileName: "chunks/views/public.js",
		},
		"chunks/views/analytics.js": {
			type: "chunk",
			fileName: "chunks/views/analytics.js",
		},
	};
	assert.deepEqual(precacheUrls(precacheBundle, buildId), [
		"/chunks/lazy.js?v=btest123",
		"/chunks/shared.js?v=btest123",
		"/chunks/views/home.js?v=btest123",
	]);
});

test("test_service_worker_records_the_build_identity", () => {
	const originalDirectory = process.cwd();
	const outputDirectory = mkdtempSync(join(tmpdir(), "lagniappe-build-mode-"));
	try {
		process.chdir(outputDirectory);
		mkdirSync("src/script", { recursive: true });
		mkdirSync("config", { recursive: true });
		mkdirSync("lagniappe/web/static", { recursive: true });
		writeFileSync(
			"src/script/sw.template.ts",
			[
				"declare const __BUILD_ID__: string;",
				"const BUILD_ID: string = __BUILD_ID__;",
				"const PROTOCOL = __BROWSER_PROTOCOL__;",
				"const PRECACHE = __PRECACHE_URLS__;",
			].join("\n"),
		);
		writeFileSync("config/browser_protocol.json", '{"version": 1}\n');

		updateServiceWorker("b1234567").writeBundle({}, {});
		const output = readFileSync("lagniappe/web/static/sw.js", "utf8");
		assert.match(output, /b1234567/);
		assert.doesNotMatch(
			output,
			/__BUILD_ID__|__BROWSER_PROTOCOL__|__PRECACHE_URLS__|: string/,
		);
	} finally {
		process.chdir(originalDirectory);
		rmSync(outputDirectory, { recursive: true });
	}
});

test("test_frontend_publication_records_recursive_artifacts_and_source_identity", async () => {
	const originalDirectory = process.cwd();
	const originalInventory = process.env.LAGNIAPPE_FRONTEND_ARTIFACT_INVENTORY;
	const outputDirectory = mkdtempSync(join(tmpdir(), "lagniappe-publication-"));
	const inventoryPath = join(outputDirectory, "inventory.json");
	process.env.LAGNIAPPE_FRONTEND_ARTIFACT_INVENTORY = inventoryPath;
	const publication = await import(
		`../../build/publication.mjs?test=inventory-${Date.now()}`
	);

	try {
		process.chdir(outputDirectory);
		const contract = {
			schema: 1,
			source_roots: ["build", "src/script"],
			source_files: ["package.json"],
			exclusive_artifact_roots: ["lagniappe/web/static/chunks"],
			required_artifacts: [
				"lagniappe/web/static/login.js",
				"lagniappe/web/static/script.js",
				"lagniappe/web/static/sw.js",
			],
			required_artifact_prefixes: [
				"lagniappe/web/static/chunks/",
				"lagniappe/web/static/chunks/views/",
			],
		};
		writeAt(
			outputDirectory,
			"build/publication.json",
			`${JSON.stringify(contract)}\n`,
		);
		writeAt(
			outputDirectory,
			"src/script/main.ts",
			"export const current = true;\n",
		);
		writeAt(outputDirectory, "package.json", '{"version":"1.2.3"}\n');
		writeAt(outputDirectory, "lagniappe/web/static/login.js", "login\n");
		writeAt(outputDirectory, "lagniappe/web/static/script.js", "script\n");
		writeAt(
			outputDirectory,
			"lagniappe/web/static/chunks/shared.js",
			"shared\n",
		);
		writeAt(
			outputDirectory,
			"lagniappe/web/static/chunks/views/home.js",
			"home\n",
		);
		writeAt(outputDirectory, "lagniappe/web/static/sw.js", "b1234567\n");

		const sourceIdentity = publication.frontendSourceIdentity(outputDirectory);
		publication
			.recordBuildArtifacts()
			.generateBundle(
				{ file: "./lagniappe/web/static/login.js" },
				{ "login.js": { fileName: "login.js" } },
			);
		const final = publication.recordBuildArtifacts({
			final: true,
			buildId: "b1234567",
			mode: "production",
			version: "1.2.3",
			extraArtifacts: ["lagniappe/web/static/sw.js"],
		});
		final.generateBundle(
			{ dir: "./lagniappe/web/static" },
			{
				"script.js": { fileName: "script.js" },
				"chunks/shared.js": { fileName: "chunks/shared.js" },
				"chunks/views/home.js": { fileName: "chunks/views/home.js" },
				"script.js.map": { fileName: "script.js.map" },
			},
		);
		final.writeBundle();

		const inventory = JSON.parse(readFileSync(inventoryPath, "utf8"));
		assert.deepEqual(inventory.artifacts, [
			"lagniappe/web/static/chunks/shared.js",
			"lagniappe/web/static/chunks/views/home.js",
			"lagniappe/web/static/login.js",
			"lagniappe/web/static/script.js",
			"lagniappe/web/static/sw.js",
		]);
		const metadata = publication.publishFrontendBuild({
			root: outputDirectory,
			buildId: inventory.build_id,
			mode: inventory.mode,
			version: inventory.version,
			artifacts: inventory.artifacts,
			sourceIdentity,
			beforePublish: () => writeAt(outputDirectory, "published-last", "yes\n"),
		});
		assert.equal(metadata.schema, 1);
		assert.equal(metadata.source.sha256, sourceIdentity);
		assert.equal(metadata.artifacts.length, 5);
		assert.equal(readFileSync("published-last", "utf8"), "yes\n");
		assert.deepEqual(
			JSON.parse(readFileSync("lagniappe/web/static/build.json", "utf8")),
			metadata,
		);
	} finally {
		process.chdir(originalDirectory);
		if (originalInventory === undefined) {
			delete process.env.LAGNIAPPE_FRONTEND_ARTIFACT_INVENTORY;
		} else {
			process.env.LAGNIAPPE_FRONTEND_ARTIFACT_INVENTORY = originalInventory;
		}
		rmSync(outputDirectory, { recursive: true });
	}
});

test("test_frontend_publication_rejects_missing_outputs_and_source_drift", async () => {
	const publication = await import(
		`../../build/publication.mjs?test=failure-${Date.now()}`
	);
	const outputDirectory = mkdtempSync(
		join(tmpdir(), "lagniappe-publication-failure-"),
	);
	try {
		writeAt(
			outputDirectory,
			"build/publication.json",
			`${JSON.stringify({
				schema: 1,
				source_roots: ["build", "src/script"],
				source_files: ["package.json"],
				exclusive_artifact_roots: ["lagniappe/web/static/chunks"],
				required_artifacts: ["lagniappe/web/static/script.js"],
				required_artifact_prefixes: ["lagniappe/web/static/chunks/"],
			})}\n`,
		);
		writeAt(
			outputDirectory,
			"src/script/main.ts",
			"export const current = true;\n",
		);
		writeAt(outputDirectory, "package.json", '{"version":"1.2.3"}\n');
		writeAt(outputDirectory, "lagniappe/web/static/script.js", "script\n");
		const sourceIdentity = publication.frontendSourceIdentity(outputDirectory);
		let published = false;

		assert.throws(
			() =>
				publication.publishFrontendBuild({
					root: outputDirectory,
					buildId: "b1234567",
					mode: "production",
					version: "1.2.3",
					artifacts: [],
					sourceIdentity,
					beforePublish: () => {
						published = true;
					},
				}),
			/required artifact/,
		);
		assert.equal(published, false);

		writeAt(
			outputDirectory,
			"lagniappe/web/static/chunks/shared.js",
			"shared\n",
		);
		writeAt(outputDirectory, "lagniappe/web/static/chunks/stale.js", "stale\n");
		assert.throws(
			() =>
				publication.publishFrontendBuild({
					root: outputDirectory,
					buildId: "b1234567",
					mode: "production",
					version: "1.2.3",
					artifacts: [
						"lagniappe/web/static/chunks/shared.js",
						"lagniappe/web/static/script.js",
					],
					sourceIdentity,
					beforePublish: () => {
						published = true;
					},
				}),
			/not in the artifact inventory/,
		);
		assert.equal(published, false);

		writeAt(
			outputDirectory,
			"src/script/main.ts",
			"export const current = false;\n",
		);
		assert.throws(
			() =>
				publication.publishFrontendBuild({
					root: outputDirectory,
					buildId: "b1234567",
					mode: "production",
					version: "1.2.3",
					artifacts: ["lagniappe/web/static/script.js"],
					sourceIdentity,
					beforePublish: () => {
						published = true;
					},
				}),
			/sources changed/,
		);
		assert.equal(published, false);
	} finally {
		rmSync(outputDirectory, { recursive: true });
	}
});

test("test_material_symbols_subset_font_is_emitted_with_content_hash", () => {
	const source = readFileSync("./src/fonts/material-symbols-rounded.woff2");
	const hash = createHash("sha256").update(source).digest("hex").slice(0, 12);
	const emitted = [];
	emitFonts().generateBundle.call({
		emitFile(asset) {
			emitted.push(asset);
		},
	});

	const icon = emitted.find((asset) =>
		asset.fileName.startsWith("fonts/material-symbols-rounded."),
	);
	assert.equal(icon.type, "asset");
	assert.equal(icon.fileName, `fonts/material-symbols-rounded.${hash}.woff2`);
	assert.deepEqual(icon.source, source);

	const outputDirectory = mkdtempSync(join(tmpdir(), "lagniappe-icons-"));
	try {
		const fontsDirectory = join(outputDirectory, "fonts");
		mkdirSync(fontsDirectory);
		const currentFont = `material-symbols-rounded.${hash}.woff2`;
		writeFileSync(join(fontsDirectory, currentFont), source);
		writeFileSync(
			join(fontsDirectory, "material-symbols-rounded.0123456789ab.woff2"),
			"stale",
		);
		writeFileSync(
			join(fontsDirectory, "material-symbols-rounded-home.abcdef012345.woff2"),
			"legacy",
		);
		writeFileSync(
			join(fontsDirectory, "material-symbols-rounded.woff2"),
			"unhashed",
		);
		writeFileSync(join(fontsDirectory, "source-sans-latin.woff2"), "other");

		emitFonts().writeBundle({ dir: outputDirectory });
		assert.deepEqual(readdirSync(fontsDirectory).sort(), [currentFont]);
	} finally {
		rmSync(outputDirectory, { recursive: true });
	}
});

test("test_material_symbols_css_points_to_the_content_hashed_font", async () => {
	const result = await postcss([resolveFonts()]).process(
		`
    @font-face {
      font-family: "Material Symbols Rounded";
      src: url("/fonts/material-symbols-rounded.woff2") format("woff2");
    }
  `,
		{ from: undefined },
	);

	assert.match(
		result.css,
		/url\("\/fonts\/material-symbols-rounded\.[a-f0-9]{12}\.woff2"\) format\("woff2"\)/,
	);
	assert.doesNotMatch(
		result.css,
		/url\("\/fonts\/material-symbols-rounded\.woff2"\)/,
	);
});

test("test_text_fonts_share_css_preload_and_asset_identity", async () => {
	const assets = [];
	emitFonts().generateBundle.call({
		emitFile: (asset) => assets.push(asset),
	});
	const sources = readdirSync("src/fonts").filter((name) =>
		name.endsWith(".woff2"),
	);
	assert.equal(assets.length, sources.length);
	for (const fileName of sources) {
		const bytes = readFileSync(`src/fonts/${fileName}`);
		const hash = createHash("sha256").update(bytes).digest("hex").slice(0, 12);
		const asset = assets.find(
			(item) =>
				item.fileName === `fonts/${fileName.slice(0, -6)}.${hash}.woff2`,
		);
		assert.ok(
			asset,
			`Font is missing from the publication inventory: ${fileName}`,
		);
		assert.equal(bytes.subarray(0, 4).toString(), "wOF2");
		assert.deepEqual(asset.source, bytes);
	}
	buildStyles().buildStart();
	const python = readFileSync("lagniappe/web/start/styles/fonts.py", "utf8");
	const preloads = JSON.parse(python.slice(python.indexOf("{")));
	const css = await postcss([resolveFonts()]).process(
		readFileSync("src/style/fonts.css", "utf8"),
		{ from: undefined },
	);
	const urls = [...css.css.matchAll(/url\("([^")]+)"\)/g)].map(
		(match) => match[1],
	);
	assert.deepEqual(
		new Set(urls),
		new Set(assets.map((asset) => `/${asset.fileName}`)),
	);
	assert.deepEqual(new Set(Object.values(preloads)), new Set(urls));
	assert.match(
		preloads["source-sans-latin"],
		/^\/fonts\/source-sans-latin\.[a-f0-9]{12}\.woff2$/,
	);
	assert.ok(!assets.some((asset) => asset.fileName.includes("upstream")));
	await assert.rejects(
		postcss([resolveFonts()]).process(
			'a { src: url("/fonts/unvendored.woff2"); }',
			{ from: undefined },
		),
		/Missing vendored font/,
	);
});

test("test_third_party_notices_are_emitted_with_browser_assets", () => {
	const emitted = [];
	emitThirdPartyLicenses().generateBundle.call({
		emitFile(asset) {
			emitted.push(asset);
		},
	});

	assert.equal(emitted.length, 1);
	assert.equal(emitted[0].type, "asset");
	assert.equal(emitted[0].fileName, "third-party-licenses.txt");
	for (const fileName of readdirSync("./THIRD_PARTY_LICENSES")) {
		const expected = readFileSync(
			join("./THIRD_PARTY_LICENSES", fileName),
			"utf8",
		).trimEnd();
		assert.ok(emitted[0].source.includes(`===== ${fileName} =====`));
		assert.ok(emitted[0].source.includes(expected));
	}
});

test("test_process_styles_transforms_extracts_and_forwards_postcss_hooks", async () => {
	const watched = [];
	const warnings = [];
	const emitted = [];
	const plugin = processStyles({
		extract: "style.css",
		plugins: [
			{
				postcssPlugin: "test-transform",
				Once(root, { result }) {
					result.messages.push({
						type: "dependency",
						file: "/virtual/imported.css",
					});
					result.warn("sample warning");
					root.walkDecls("color", (decl) => {
						if (decl.value === "brand") decl.value = "rebeccapurple";
					});
				},
			},
		],
	});
	assert.equal(plugin.name, "postcss");
	plugin.buildStart();

	const context = {
		addWatchFile: (file) => watched.push(file),
		warn: (message) => warnings.push(message),
		emitFile: (asset) => emitted.push(asset),
		getModuleInfo: (id) =>
			({
				"/virtual/entry.ts": {
					importedIds: ["/virtual/first.css", "/virtual/second.css"],
				},
			})[id],
	};

	assert.equal(
		await plugin.transform.call(
			context,
			"export const x = 1;",
			"/virtual/a.ts",
		),
		null,
	);
	const second = await plugin.transform.call(
		context,
		".second { color: brand; }",
		"/virtual/second.css?v=1",
	);
	const first = await plugin.transform.call(
		context,
		".first { color: black; }",
		"/virtual/first.css",
	);
	assert.equal(first.code, "export default undefined;");
	assert.equal(second.code, "export default undefined;");
	assert.deepEqual(watched, ["/virtual/imported.css", "/virtual/imported.css"]);
	assert.equal(warnings.length, 2);
	assert.match(warnings[0], /sample warning/);

	plugin.generateBundle.call(
		context,
		{},
		{
			"script.js": {
				type: "chunk",
				isEntry: true,
				facadeModuleId: "/virtual/entry.ts",
			},
		},
	);
	assert.deepEqual(emitted, [
		{
			type: "asset",
			fileName: "style.css",
			source: ".first { color: black; }\n.second { color: rebeccapurple; }",
		},
	]);

	emitted.length = 0;
	plugin.buildStart();
	plugin.generateBundle.call(context, {}, {});
	assert.deepEqual(emitted, []);
});
