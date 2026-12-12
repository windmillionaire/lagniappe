import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import * as Y from "yjs";
import { createBrowser, installIndexedDB } from "../utility/js/environment.mjs";

const id = "page:document";

function snapshot(doc) {
	return Buffer.from(Y.encodeStateAsUpdate(doc)).toString("base64");
}

// Independent editors and request lifetimes share one account's IndexedDB.
async function setup(t, outcome = "saved") {
	const editors = [];
	t.after(() => {
		for (const { doc, manager } of editors) {
			doc.destroy();
			manager.destroy();
		}
	});
	createBrowser(t, { html: '<meta name="offline-owner" content="owner">' });
	installIndexedDB(t);
	const storage = await import("../../src/script/shared/offline.ts");
	const { CollaborativeDocument } = await import(
		"../../src/script/elements/editor/collaborative.ts"
	);
	const { waitForAttribute } = await import(
		"../../src/script/shared/utilities.ts"
	);
	const calls = [];
	const started = Promise.withResolvers();
	const receipt = Promise.withResolvers();
	const post = async (_url, { updates: [update] }) => {
		calls.push(update);
		started.resolve(update);
		await receipt.promise;
		if (outcome === "failed" || (outcome === "retry" && calls.length === 1))
			return { ok: false, error: "network timeout" };
		const saved = outcome !== "rejected";
		return {
			ok: true,
			updates: [
				{
					sync_id: id,
					generation: "g",
					revision: 1,
					checkpoint_accepted: saved,
					checkpoint_persisted: saved,
					entity_touched: saved && Boolean(update.touch_parent),
				},
			],
		};
	};
	const { SyncManager } = await esmock.strict(
		"../../src/script/shared/sync.ts",
		{ "../../src/script/shared/request.ts": { request: { post } } },
	);
	async function mount(ydoc) {
		const target = document.createElement("div");
		target.setAttribute("lp-sync", id);
		document.body.appendChild(target);
		const component = { key: "page", widgets: {}, visible: true };
		const view = {
			online: true,
			connectivityGeneration: 1,
			components: { page: component },
		};
		const manager = new SyncManager(view);
		view.SyncManager = manager;
		const doc = new CollaborativeDocument({
			target,
			kind: "page",
			key: "page",
			view,
			component,
			visible: true,
			readonly: false,
		});
		editors.push({ doc, manager });
		component.active = component.widgets.document = doc;
		doc.remote = { mode: "snapshot", ydoc };
		doc._initToolbar = () => {};
		doc.init();
		await waitForAttribute(doc.container, "initialized");
		return { manager, doc, view };
	}
	const empty = new Y.Doc();
	const first = await mount(snapshot(empty));
	empty.destroy();
	first.doc.editor.commands.setContent("<p>Local change</p>");
	return {
		...first,
		mount,
		calls,
		started,
		receipt,
		read: () => storage.getSyncRecord(id),
	};
}

async function concurrentSave(t, outcome, deleteOnly = false) {
	const { manager, mount, started, receipt, read } = await setup(t, outcome);
	const sending = manager.sendUpdates(true);
	const submitted = await started.promise;
	const other = await mount(submitted.ydoc);
	assert.equal(other.doc.editor.getText(), "Local change");
	const editor = other.doc.editor;
	if (deleteOnly) editor.commands.deleteRange({ from: 1, to: 7 });
	else
		editor.commands.insertContentAt(
			editor.state.doc.content.size,
			"<p>Further edit</p>",
		);
	other.view.online = false;
	await other.manager.deregister();
	const draft = await read();
	assert.equal(
		draft.html,
		deleteOnly ? "<p>change</p>" : "<p>Local change</p><p>Further edit</p>",
	);
	assert.notEqual(draft.ydoc, submitted.ydoc);
	receipt.resolve();
	await sending;
	assert.deepEqual(
		await read(),
		draft,
		"a late response must leave the newer draft intact",
	);
}

test("test_late_save_keeps_another_editors_draft", async (t) =>
	concurrentSave(t, "saved"));
test("test_late_save_keeps_deletion_only_edits", async (t) =>
	concurrentSave(t, "saved", true));
test("test_late_transport_failure_keeps_another_editors_draft", async (t) =>
	concurrentSave(t, "failed"));
test("test_late_rejection_keeps_another_editors_draft", async (t) =>
	concurrentSave(t, "rejected"));

test("test_live_retry_clears_the_older_draft_it_includes", async (t) => {
	const { manager, doc, receipt, calls, read } = await setup(t, "retry");
	receipt.resolve();
	await manager.sendUpdates(true);
	const draft = await read();
	assert.equal(draft.html, "<p>Local change</p>");
	doc.editor.commands.insertContentAt(1, "Updated ");
	await manager.sendUpdates(true);
	assert.notEqual(calls[1].ydoc, draft.ydoc);
	assert.equal(calls[1].html, "<p>Updated Local change</p>");
	assert.equal(await read(), null);
});

test("test_failed_save_preserves_divergent_edits_for_replay", async (t) => {
	const { manager, doc, mount, started, receipt, read } = await setup(
		t,
		"failed",
	);
	const other = await mount(snapshot(doc.ydoc));
	doc.editor.commands.insertContentAt(1, "First ");
	const sending = manager.sendUpdates(true);
	await started.promise;
	other.doc.editor.commands.insertContentAt(1, "Second ");
	other.view.online = false;
	await other.manager.deregister();
	receipt.resolve();
	await sending;
	const draft = await read();
	assert.equal(
		draft.html,
		undefined,
		"neither editor rendered the merged document",
	);
	const recovered = await mount(draft.ydoc);
	const text = recovered.doc.editor.getText();
	assert.match(text, /First/);
	assert.match(text, /Second/);
	assert.equal(text.match(/Local change/g).length, 1);
});

async function restoreDuringReplay(t, duringRender) {
	const { manager, doc, view, calls, receipt, started, read } = await setup(t);
	view.online = false;
	await manager.sendUpdates(true);
	const stored = await read();
	assert.match(stored.html, /Local change/);

	const paused = Promise.withResolvers();
	const resume = Promise.withResolvers();
	manager._pollOfflineState = async () => {
		if (!duringRender) {
			paused.resolve();
			await resume.promise;
		}
		return { cursor: { generation: "g", revision: 0 }, payload: null };
	};
	if (duringRender) {
		const render = doc.waitForRender.bind(doc);
		doc.waitForRender = async () => {
			paused.resolve();
			await resume.promise;
			await render();
		};
	}
	view.online = true;
	view.connectivityGeneration++;
	const registering = manager.register();
	await paused.promise;
	const pinned = Promise.withResolvers();
	doc.versions.pin = () => pinned.promise;
	doc.versions.previewPanel = document.createElement("div");
	doc.versions.notice = () => {};
	const restoring = doc.versions.restore("<p>Restored text</p>");
	assert.equal(doc.checkpoint("replay").status, "busy");
	resume.resolve();
	await registering;
	assert.equal(calls.length, 0);
	assert.deepEqual(await read(), stored);

	pinned.resolve({ key: "recovery", name: "Before restore" });
	const submitted = await Promise.race([started.promise, restoring]);
	assert.equal(submitted?.html, "<p>Restored text</p>");
	assert.deepEqual(
		await read(),
		stored,
		"submission alone must not clear the draft",
	);
	receipt.resolve();
	await restoring;
	assert.equal(await read(), null);
	assert.equal(doc.checkpoint("save").status, "unchanged");
	await manager.register();
	await manager.sendUpdates(true);
	assert.equal(calls.length, 1);
}

test("test_restore_during_poll_resumes_replay_without_reconnecting", async (t) =>
	restoreDuringReplay(t, false));
test("test_restore_during_render_resumes_replay_without_reconnecting", async (t) =>
	restoreDuringReplay(t, true));
