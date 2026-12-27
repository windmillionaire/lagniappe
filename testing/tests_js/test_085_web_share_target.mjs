import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import esmock from "esmock";
import {
	clearPendingShares,
	consumePendingShare,
	formatSharedInstructions,
	SHARE_TARGET_CACHE,
	SHARE_TARGET_PATH,
	SHARE_TARGET_PREFIX,
} from "../../src/script/shared/shareTarget.ts";
import { createBrowser } from "../utility/js/environment.mjs";

function createFakeCacheStorage() {
	const stores = new Map();
	const getStore = (name) => {
		if (!stores.has(name)) {
			const entries = new Map();
			stores.set(name, {
				entries,
				async keys() {
					return [...entries.keys()].map((url) => new Request(url));
				},
				async match(req) {
					const key = typeof req === "string" ? req : req.url;
					return entries.get(key);
				},
				async put(req, res) {
					const key = typeof req === "string" ? req : req.url;
					entries.set(key, res.clone());
				},
				async delete(req) {
					const key = typeof req === "string" ? req : req.url;
					return entries.delete(key);
				},
			});
		}
		return stores.get(name);
	};
	return {
		stores,
		caches: {
			async open(name) {
				return getStore(name);
			},
			async has(name) {
				return stores.has(name);
			},
			async delete(name) {
				return stores.delete(name);
			},
		},
	};
}

test("test_format_shared_instructions_deduplicates_common_os_share_shapes", () => {
	assert.equal(
		formatSharedInstructions({
			title: "Article Title",
			text: "",
			url: "https://example.test/post",
		}),
		"Article Title\nhttps://example.test/post",
	);
	assert.equal(
		formatSharedInstructions({
			title: "Article Title",
			text: "https://example.test/post",
			url: "https://example.test/post",
		}),
		"Article Title\n\nhttps://example.test/post",
	);
	assert.equal(
		formatSharedInstructions({
			title: "Meeting Notes",
			text: "Meeting Notes\nAction items attached.",
			url: "",
		}),
		"Meeting Notes\nAction items attached.",
	);
	assert.equal(
		formatSharedInstructions({
			title: "https://example.test/post",
			text: "",
			url: "https://example.test/post",
		}),
		"https://example.test/post",
	);
	assert.equal(
		formatSharedInstructions({
			title: "Summary",
			text: "Check this report",
			url: "https://example.test/report",
		}),
		"Summary\n\nCheck this report\n\nhttps://example.test/report",
	);
	assert.equal(formatSharedInstructions({ title: "", text: "", url: "" }), "");
});

test("test_consume_pending_share_reads_files_once_and_handles_expiry", async (t) => {
	const dom = createBrowser(t, { url: "https://example.test/?share=share-1" });
	const { caches, stores } = createFakeCacheStorage();
	const prevCaches = globalThis.caches;
	globalThis.caches = caches;
	dom.window.caches = caches;
	t.after(() => {
		globalThis.caches = prevCaches;
	});

	const now = 1_700_000_000_000;
	const cache = await caches.open(SHARE_TARGET_CACHE);
	await cache.put(
		new Request(`https://example.test${SHARE_TARGET_PREFIX}share-1/file/0`),
		new Response("hello-file", { headers: { "Content-Type": "text/plain" } }),
	);
	await cache.put(
		new Request(`https://example.test${SHARE_TARGET_PREFIX}share-1/meta`),
		new Response(
			JSON.stringify({
				id: "share-1",
				title: "Shared note",
				text: "Please organize this",
				url: "https://example.test/ref",
				createdAt: now - 1000,
				files: [
					{
						index: 0,
						name: "notes.txt",
						type: "text/plain",
						lastModified: now - 2000,
						size: 10,
					},
				],
				truncatedFileCount: 1,
				skippedEmptyCount: 2,
			}),
			{ headers: { "Content-Type": "application/json" } },
		),
	);
	await cache.put(
		new Request(`https://example.test${SHARE_TARGET_PREFIX}stale-2/meta`),
		new Response(
			JSON.stringify({
				id: "stale-2",
				title: "Old",
				text: "",
				url: "",
				createdAt: now - 3_600_000,
				files: [],
			}),
			{ headers: { "Content-Type": "application/json" } },
		),
	);

	const result = await consumePendingShare("share-1", { now });
	assert.equal(result.status, "ok");
	assert.equal(result.payload.title, "Shared note");
	assert.equal(result.payload.text, "Please organize this");
	assert.equal(result.payload.url, "https://example.test/ref");
	assert.equal(result.payload.truncatedFileCount, 1);
	assert.equal(result.payload.skippedEmptyCount, 2);
	assert.equal(result.payload.files.length, 1);
	assert.equal(result.payload.files[0].name, "notes.txt");
	assert.equal(result.payload.files[0].type, "text/plain");
	assert.equal(await result.payload.files[0].text(), "hello-file");

	// Consumed share and expired sibling should both be deleted.
	assert.equal(stores.get(SHARE_TARGET_CACHE).entries.size, 0);

	// Second consumption returns missing.
	const second = await consumePendingShare("share-1", { now });
	assert.equal(second.status, "missing");

	// Invalid IDs return missing without error.
	assert.equal((await consumePendingShare("../bad")).status, "missing");

	// Expired direct read returns expired and deletes the entry.
	await cache.put(
		new Request(`https://example.test${SHARE_TARGET_PREFIX}expired-3/meta`),
		new Response(
			JSON.stringify({
				id: "expired-3",
				title: "Late",
				createdAt: now - 3_600_000,
				files: [],
			}),
		),
	);
	const expired = await consumePendingShare("expired-3", { now });
	assert.equal(expired.status, "expired");
	assert.equal(stores.get(SHARE_TARGET_CACHE).entries.size, 0);

	await clearPendingShares();
	assert.equal(stores.has(SHARE_TARGET_CACHE), false);
});

test("test_share_target_constants_stay_in_sync_across_manifest_worker_and_logout", () => {
	const manifest = JSON.parse(
		readFileSync("lagniappe/web/static/manifest.json", "utf8"),
	);
	assert.equal(manifest.share_target.action, SHARE_TARGET_PATH);
	assert.equal(manifest.share_target.method, "POST");
	assert.equal(manifest.share_target.enctype, "multipart/form-data");

	const swSource = readFileSync("src/script/sw.template.ts", "utf8");
	assert.match(swSource, new RegExp(`"${SHARE_TARGET_CACHE}"`));
	assert.match(swSource, new RegExp(`"${SHARE_TARGET_PATH}"`));
	assert.match(swSource, new RegExp(`"${SHARE_TARGET_PREFIX}"`));

	const logoutSource = readFileSync("src/script/shared/logout.ts", "utf8");
	assert.match(logoutSource, new RegExp(`"${SHARE_TARGET_CACHE}"`));
});

test("test_create_tool_report_prefill_share_populates_prompt_and_files", async () => {
	const processedCalls = [];
	let shownSubmit = 0;
	let focused = false;
	let selection = null;
	const description = {
		value: "",
		scrollIntoView() {},
		focus() {
			focused = true;
		},
		setSelectionRange(start, end) {
			selection = [start, end];
		},
	};
	const { CreateToolReport } = await esmock.strict(
		"../../src/script/widgets/tools.ts",
		{
			"../../src/script/elements/base/baseUpload.ts": {
				BaseUpload: class {
					constructor(attributes) {
						Object.assign(this, attributes);
						this.form = {
							showSubmitButton() {
								shownSubmit += 1;
							},
						};
					}
					async _processNewFiles(files, options) {
						processedCalls.push({ files, options });
					}
				},
			},
			"../../src/script/elements/upload.ts": {
				UploadMenu: class {},
				uploadElement: {
					contextUpload: () => ({
						element: {},
						description,
						dropzone: { show() {} },
						clear() {},
					}),
				},
			},
		},
	);

	const widget = new CreateToolReport({
		target: { querySelector: () => null },
	});
	const sharedFile = new File(["img"], "photo.png", { type: "image/png" });
	await widget.prefillShare({
		instructions: "Add this photo\nhttps://example.test",
		files: [sharedFile],
	});

	assert.equal(description.value, "Add this photo\nhttps://example.test");
	assert.equal(shownSubmit, 1);
	assert.equal(focused, true);
	assert.deepEqual(selection, [
		description.value.length,
		description.value.length,
	]);
	assert.equal(processedCalls.length, 1);
	assert.equal(processedCalls[0].files[0], sharedFile);
	assert.deepEqual(processedCalls[0].options, {
		source: "share-target",
		preserveExisting: false,
	});
});

test("test_home_prefetch_consumes_share_opens_ai_composer_and_cleans_url", async (t) => {
	const dom = createBrowser(t, {
		url: "https://example.test/?share=share-42&keep=1#top",
	});
	const { document } = dom.window;
	const { caches, stores } = createFakeCacheStorage();
	const prevCaches = globalThis.caches;
	globalThis.caches = caches;
	dom.window.caches = caches;
	const { getShellToast } = await import("../../src/script/shared/toast.ts");
	t.after(() => {
		globalThis.caches = prevCaches;
	});

	try {
		const cache = await caches.open(SHARE_TARGET_CACHE);
		await cache.put(
			new Request(`https://example.test${SHARE_TARGET_PREFIX}share-42/file/0`),
			new Response("abc", { headers: { "Content-Type": "application/pdf" } }),
		);
		await cache.put(
			new Request(`https://example.test${SHARE_TARGET_PREFIX}share-42/meta`),
			new Response(
				JSON.stringify({
					id: "share-42",
					title: "Invoice",
					text: "File this receipt",
					url: "https://example.test/r/1",
					createdAt: Date.now(),
					files: [
						{
							index: 0,
							name: "invoice.pdf",
							type: "application/pdf",
							lastModified: Date.now(),
							size: 3,
						},
					],
					truncatedFileCount: 2,
					skippedEmptyCount: 1,
				}),
				{ headers: { "Content-Type": "application/json" } },
			),
		);

		document.body.innerHTML = `
		<div lp-view data-kind="home" data-user="owner1">
			<div id="tools" lp-component data-open="false" data-persistent="true">
				<button type="button" lp-show="tools:ToolReportList" data-toggle="true">Plans</button>
				<button type="button" lp-show="tools:CreateToolReport" data-toggle="true">Create Plan</button>
				<form data-widget="CreateToolReport" data-visible="false">
					<textarea name="instructions"></textarea>
				</form>
			</div>
		</div>
	`;

		const renderedTriggers = [];
		const restoredSections = [];
		const prefillCalls = [];

		class FakeCore {
			constructor(elt) {
				this.elt = elt;
				this.components = {};
				this._destroyed = false;
			}
			async prefetch() {}
			getComponent(elt) {
				return elt ? (this.components[elt.id] ?? null) : null;
			}
			async renderComponent(trigger) {
				renderedTriggers.push(trigger?.getAttribute("lp-show"));
				const [id, widgetName] = (trigger?.getAttribute("lp-show") || "").split(
					":",
				);
				const comp = this.components[id];
				if (comp) {
					comp.active = { name: widgetName };
					comp.activeWidget = comp.widgets[widgetName];
				}
			}
			destroy() {
				this._destroyed = true;
			}
		}

		const { default: Home } = await esmock("../../src/script/views/home.ts", {
			"../../src/script/shared/request.ts": { request: {} },
			"../../src/script/shared/storage.ts": {
				localStore: {
					getJSON: (key) =>
						key.startsWith("home-open-sections") ? ["tools"] : null,
					setJSON: () => true,
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (cb) => cb(),
			},
			"../../src/script/views/base/core.ts": { default: FakeCore },
		});

		const root = document.querySelector("[lp-view]");
		const home = new Home(root);
		home.components.tools = {
			name: "tools",
			elt: root.querySelector("#tools"),
			active: null,
			activeWidget: null,
			async loadWidget(name) {
				restoredSections.push(name);
				return null;
			},
			widgets: {
				CreateToolReport: {
					target: root.querySelector("[data-widget='CreateToolReport']"),
					async prefillShare(payload) {
						prefillCalls.push(payload);
					},
				},
			},
		};

		await home.prefetch();

		// ?share= was stripped while preserving other params and hash.
		assert.equal(dom.window.location.search, "?keep=1");
		assert.equal(dom.window.location.hash, "#top");
		// Saved open `tools` list was NOT restored over the share target composer.
		assert.deepEqual(restoredSections, []);
		assert.deepEqual(renderedTriggers, ["tools:CreateToolReport"]);
		assert.equal(prefillCalls.length, 1);
		assert.equal(
			prefillCalls[0].instructions,
			"Invoice\n\nFile this receipt\n\nhttps://example.test/r/1",
		);
		assert.equal(prefillCalls[0].files.length, 1);
		assert.equal(prefillCalls[0].files[0].name, "invoice.pdf");
		assert.equal(await prefillCalls[0].files[0].text(), "abc");
		assert.equal(stores.get(SHARE_TARGET_CACHE).entries.size, 0);

		const toast = document.querySelector("[data-role='toast']");
		assert.ok(toast, "expected truncation warning toast");
		assert.equal(toast.dataset.tone, "warning");
		assert.match(toast.textContent, /2 more skipped/);
		assert.match(toast.textContent, /1 empty shared file/);
	} finally {
		const toast = getShellToast();
		toast.clear();
		toast._region?.remove();
	}
});

test("test_home_share_shows_warning_when_ai_tools_are_unavailable", async (t) => {
	const dom = createBrowser(t, { url: "https://example.test/?share=share-99" });
	const { document } = dom.window;
	const { caches, stores } = createFakeCacheStorage();
	const prevCaches = globalThis.caches;
	globalThis.caches = caches;
	dom.window.caches = caches;
	const { getShellToast } = await import("../../src/script/shared/toast.ts");
	t.after(() => {
		globalThis.caches = prevCaches;
	});

	try {
		const cache = await caches.open(SHARE_TARGET_CACHE);
		await cache.put(
			new Request(`https://example.test${SHARE_TARGET_PREFIX}share-99/meta`),
			new Response(
				JSON.stringify({
					id: "share-99",
					title: "Shared",
					text: "",
					url: "",
					createdAt: Date.now(),
					files: [],
					truncatedFileCount: 0,
					skippedEmptyCount: 0,
				}),
				{ headers: { "Content-Type": "application/json" } },
			),
		);

		document.body.innerHTML = `<div lp-view data-kind="home" data-user="viewer1"></div>`;

		class FakeCore {
			constructor(elt) {
				this.elt = elt;
				this.components = {};
				this._destroyed = false;
			}
			async prefetch() {}
			getComponent() {
				return null;
			}
			destroy() {
				this._destroyed = true;
			}
		}

		const { default: Home } = await esmock("../../src/script/views/home.ts", {
			"../../src/script/shared/request.ts": { request: {} },
			"../../src/script/shared/storage.ts": {
				localStore: { getJSON: () => null, setJSON: () => true },
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (cb) => cb(),
			},
			"../../src/script/views/base/core.ts": { default: FakeCore },
		});

		const home = new Home(document.querySelector("[lp-view]"));
		await home.prefetch();

		assert.equal(stores.get(SHARE_TARGET_CACHE).entries.size, 0);
		assert.equal(dom.window.location.search, "");
		const toast = document.querySelector("[data-role='toast']");
		assert.ok(toast, "expected unavailable warning toast");
		assert.equal(toast.dataset.tone, "warning");
		assert.match(toast.textContent, /AI tools are not available/);
	} finally {
		const toast = getShellToast();
		toast.clear();
		toast._region?.remove();
	}
});
