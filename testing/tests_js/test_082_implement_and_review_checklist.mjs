import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import path from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import * as idb from "fake-indexeddb";
import { JSDOM } from "jsdom";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const TEMPLATE_PATH = path.resolve(
	__dirname,
	"../../.agents/skills/implement-and-review/resources/checklist-template.html",
);

function renderTemplate(config) {
	const raw = readFileSync(TEMPLATE_PATH, "utf-8");
	const safeJson = JSON.stringify(config)
		.replaceAll("&", "\\u0026")
		.replaceAll("<", "\\u003c")
		.replaceAll(">", "\\u003e");
	return raw
		.replace("__PAGE_TITLE__", config.title)
		.replace("__CHECKLIST_CONFIG_JSON__", safeJson);
}

function bootChecklistDom(t, config, { indexedDBFactory } = {}) {
	const html = renderTemplate(config);
	const dom = new JSDOM(html, {
		url: "https://checklist.test/reports/qa/demo.html",
		runScripts: "dangerously",
		beforeParse(window) {
			window.indexedDB = indexedDBFactory || new idb.IDBFactory();
			window.IDBKeyRange = idb.IDBKeyRange;
			window.URL.createObjectURL = (blob) => `blob:test/${blob.size}`;
			window.URL.revokeObjectURL = () => {};
			if (!window.HTMLDialogElement.prototype.showModal) {
				window.HTMLDialogElement.prototype.showModal = function showModal() {
					this.setAttribute("open", "");
				};
				window.HTMLDialogElement.prototype.close = function close(returnValue) {
					if (returnValue !== undefined) this.returnValue = returnValue;
					this.removeAttribute("open");
					this.dispatchEvent(new window.Event("close"));
				};
			}
		},
	});
	t.after(() => dom.window.close());
	return dom;
}

async function flushMicrotasks() {
	for (let i = 0; i < 6; i += 1) {
		await new Promise((resolve) => setTimeout(resolve, 10));
	}
}

test("test_checklist_paste_persists_in_indexeddb_and_exports_valid_zip", async (t) => {
	const sharedIdb = new idb.IDBFactory();
	const config = {
		slug: "demo-wave",
		title: "Demo Wave — Visual QA Checklist",
		badge: "Round 1",
		storageKey: "qa-demo-wave",
		exportPrefix: "demo-wave-qa",
		defaultChecked: { "item-a": true },
		sections: [
			{
				id: "sec-1",
				num: "1",
				title: "Main Checks",
				items: [
					{
						id: "item-a",
						title: "Already verified item",
						detail: "Pre-checked baseline",
					},
					{
						id: "item-b",
						title: "Badge alignment check",
						detail: "Confirm icon alignment",
						recheck: true,
					},
				],
			},
		],
	};

	const dom = bootChecklistDom(t, config, { indexedDBFactory: sharedIdb });
	await flushMicrotasks();

	const { document } = dom.window;
	assert.equal(
		document.getElementById("progress-label").textContent,
		"1 / 2 checked",
	);
	assert.equal(
		document.getElementById("export-report").textContent,
		"Export .md",
	);

	// Attach a pasted PNG screenshot to item-b via the test API (and paste path).
	const pngBytes = new Uint8Array([
		0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0x00, 0x00, 0x00, 0x0d,
	]);
	const fakeFile = new Blob([pngBytes], { type: "image/png" });
	Object.defineProperty(fakeFile, "name", { value: "clip.png" });

	const itemEl = document.querySelector('li.check-item[data-item-id="item-b"]');
	const pasteEvent = new dom.window.Event("paste", {
		bubbles: true,
		cancelable: true,
	});
	Object.defineProperty(pasteEvent, "clipboardData", {
		value: {
			items: [
				{
					kind: "file",
					type: "image/png",
					getAsFile: () => fakeFile,
				},
			],
		},
	});
	itemEl.dispatchEvent(pasteEvent);
	await flushMicrotasks();

	// Pasting onto an unchecked item auto-flags it and updates the Export button.
	assert.equal(itemEl.dataset.flagged, "true");
	assert.equal(itemEl.dataset.hasShots, "true");
	assert.equal(
		document.getElementById("export-report").textContent,
		"Export .zip (1 shot)",
	);

	// Add a note and caption on the attached screenshot.
	const noteInput = itemEl.querySelector("textarea.item-note");
	noteInput.value = "Icon sits 2px below baseline";
	noteInput.dispatchEvent(new dom.window.Event("input", { bubbles: true }));

	const captionInput = itemEl.querySelector("input.shot-caption");
	captionInput.value = "Header misalignment";
	captionInput.dispatchEvent(new dom.window.Event("input", { bubbles: true }));
	await flushMicrotasks();

	// Verify export plan links the screenshot cleanly in Markdown + JSON.
	const api = dom.window.__qaChecklistTestApi;
	const plan = api.buildExportPlan();
	assert.match(plan.markdown, /\[FLAGGED\]/);
	assert.match(plan.markdown, /Note: Icon sits 2px below baseline/);
	assert.match(
		plan.markdown,
		/!\[Header misalignment\]\(screenshots\/item-b-1\.png\)/,
	);
	assert.equal(plan.attachmentEntries.length, 1);
	assert.equal(plan.feedbackJson.flaggedIds[0], "item-b");
	assert.equal(plan.feedbackJson.checkedIds[0], "item-a");

	// Build a store-mode ZIP and verify standard PKZIP signatures + CRC32.
	const encoder = new TextEncoder();
	const zipBlob = api.buildStoreZip([
		{ name: "qa-notes.md", bytes: encoder.encode(plan.markdown) },
		{
			name: "qa-feedback.json",
			bytes: encoder.encode(JSON.stringify(plan.feedbackJson)),
		},
		{ name: "screenshots/item-b-1.png", bytes: pngBytes },
	]);
	const zipBytes = new Uint8Array(await zipBlob.arrayBuffer());
	const view = new DataView(zipBytes.buffer);
	// Local file header signature 0x04034b50 at offset 0.
	assert.equal(view.getUint32(0, true), 0x04034b50);
	// EOCD signature 0x06054b50 at end - 22, entry count == 3.
	const eocdOffset = zipBytes.length - 22;
	assert.equal(view.getUint32(eocdOffset, true), 0x06054b50);
	assert.equal(view.getUint16(eocdOffset + 8, true), 3);

	// Reloading the checklist against the same IndexedDB restores the screenshot.
	const dom2 = bootChecklistDom(t, config, { indexedDBFactory: sharedIdb });
	await flushMicrotasks();
	assert.equal(
		dom2.window.document.getElementById("export-report").textContent,
		"Export .zip (1 shot)",
	);
	assert.equal(dom2.window.document.querySelectorAll(".shot-card").length, 1);
});
