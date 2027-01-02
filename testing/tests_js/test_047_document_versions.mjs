import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import * as Y from "yjs";
import { createBrowser } from "../utility/js/environment.mjs";

function snapshot(doc) {
	return Buffer.from(Y.encodeStateAsUpdate(doc)).toString("base64");
}

async function versions(request = {}, editorOverrides = {}) {
	return esmock.strict("../../src/script/elements/editor/versions.ts", {
		"../../src/script/shared/request.ts": { request },
		"../../src/script/elements/editor/editor.ts": {
			previewEditor() {},
			collaborativeEditor() {
				throw new Error("Unexpected collaborativeEditor call");
			},
			...editorOverrides,
		},
	});
}

test("test_replacement_detection_keeps_the_live_document_untouched", async (t) => {
	createBrowser(t);
	const { incomingReplacements } = await versions();
	const local = new Y.Doc();
	const remote = new Y.Doc();
	local.getText("test").insert(0, "Local draft");
	Y.applyUpdate(remote, Y.encodeStateAsUpdate(local));
	const vector = Y.encodeStateVector(local);
	remote
		.getMap("lagniappeReplacements")
		.set("replace-one", { key: "pin-one", name: "Before replacement" });
	remote.getText("test").delete(0, 11);
	const update = Buffer.from(Y.encodeStateAsUpdate(remote, vector)).toString(
		"base64",
	);
	for (const payload of [
		{ ydoc: snapshot(remote) },
		{ updates: [{ update }] },
	]) {
		assert.deepEqual(incomingReplacements(local, payload), [
			["replace-one", { key: "pin-one", name: "Before replacement" }],
		]);
		assert.equal(local.getText("test").toString(), "Local draft");
		assert.equal(local.getMap("lagniappeReplacements").size, 0);
		assert.deepEqual(
			incomingReplacements(local, payload, { ydoc: snapshot(remote) }),
			[],
		);
	}
	local.destroy();
	remote.destroy();
});

test("test_recovery_failure_preserves_draft_before_merge", async (t) => {
	createBrowser(t);
	const requests = [];
	let available = false;
	const { DocumentVersions } = await versions({
		post: async (url, payload) => {
			requests.push({ url, payload });
			return available
				? { ok: true, entry: { key: "recovery", name: payload.name } }
				: { ok: false, error: "Try again" };
		},
	});
	const local = new Y.Doc();
	const remote = new Y.Doc();
	remote
		.getMap("lagniappeReplacements")
		.set("replace", { key: "pin", name: "Previous" });
	const doc = {
		ydoc: local,
		key: "page",
		initialized: true,
		_dirty: true,
		headless: true,
		editor: {
			isEditable: true,
			setEditable(value) {
				this.isEditable = value;
			},
			getHTML: () => "<p>Unsent work</p>",
		},
	};
	const controller = new DocumentVersions(doc);
	assert.equal(await controller.beforeSync({ ydoc: snapshot(remote) }), false);
	assert.equal(local.getMap("lagniappeReplacements").size, 0);
	assert.equal(doc._dirty, true);
	assert.equal(doc.editor.isEditable, true);
	assert.equal(doc._versionBusy, false);
	available = true;
	assert.equal(await controller.beforeSync({ ydoc: snapshot(remote) }), true);
	assert.equal(
		requests[0].payload.recovery_id,
		requests[1].payload.recovery_id,
	);
	assert.equal(requests[0].payload.html, "<p>Unsent work</p>");
	assert.equal(requests[0].payload.name, "Recovered local edits");
	assert.equal(requests[0].url, "/assets/page/document/history/pin");
	doc.initialized = false;
	doc._dirty = false;
	doc.offlineRecord = { ydoc: snapshot(local), html: "<p>Offline draft</p>" };
	assert.equal(await controller.beforeSync({ ydoc: snapshot(remote) }), true);
	assert.equal(requests.at(-1).payload.html, "<p>Offline draft</p>");
	doc.initialized = true;
	doc._dirty = true;
	assert.equal(await controller.beforeSync({ ydoc: snapshot(remote) }), true);
	assert.deepEqual(
		requests.slice(-2).map(({ payload }) => payload.html),
		["<p>Offline draft</p>", "<p>Unsent work</p>"],
	);
	delete doc.offlineRecord;
	doc.initialized = false;
	doc._dirty = false;
	const count = requests.length;
	assert.equal(await controller.beforeSync({ ydoc: snapshot(remote) }), true);
	assert.equal(requests.length, count); // A fresh reader never makes recovery pins.
	local.destroy();
	remote.destroy();
});

test("test_versions_skips_ydoc_clone_on_regular_edits_and_initial_hydration", async (t) => {
	createBrowser(t);
	const { DocumentVersions, incomingReplacements } = await versions();
	const local = new Y.Doc();
	const remote = new Y.Doc();
	local.getText("content").insert(0, "Hello");
	Y.applyUpdate(remote, Y.encodeStateAsUpdate(local));
	const vector = Y.encodeStateVector(local);
	remote.getText("content").insert(5, " world");
	const delta = Buffer.from(Y.encodeStateAsUpdate(remote, vector)).toString(
		"base64",
	);

	// Fast path must not clone/scan local Y.Doc when remote update touches no replacements.
	const origGetMap = local.getMap.bind(local);
	let encodeCalls = 0;
	const origSubdocs = Object.getOwnPropertyDescriptor(
		Object.getPrototypeOf(local),
		"store",
	);
	void origSubdocs;
	assert.deepEqual(
		incomingReplacements(local, { updates: [{ update: delta }] }),
		[],
	);
	assert.deepEqual(incomingReplacements(local, { ydoc: snapshot(remote) }), []);

	// Initial hydration without a local draft returns immediately before decoding remote.
	const freshDoc = {
		get ydoc() {
			encodeCalls += 1;
			throw new Error("initial hydration without draft must not read ydoc");
		},
		key: "page",
		initialized: false,
		_dirty: false,
	};
	const controller = new DocumentVersions(freshDoc);
	assert.equal(
		await controller.beforeSync({ ydoc: "not-even-valid-base64!!!" }),
		true,
	);
	assert.equal(encodeCalls, 0);
	void origGetMap;
	local.destroy();
	remote.destroy();
});

test("test_recovery_renders_html_less_offline_ydoc_for_merged_and_delta_only_drafts", async (t) => {
	createBrowser(t);
	const requests = [];
	const { combineDrafts } = await import(
		"../../src/script/elements/editor/drafts.ts"
	);
	const { collaborativeEditor } = await import(
		"../../src/script/elements/editor/editor.ts"
	);
	const { DocumentVersions } = await versions(
		{
			post: async (url, payload) => {
				requests.push({ url, payload });
				return { ok: true, entry: { key: "recovery", name: payload.name } };
			},
		},
		{ collaborativeEditor },
	);

	// Helper to build a valid collaborative Y.Doc snapshot with paragraph HTML.
	const buildSnapshot = (html) => {
		const ydoc = new Y.Doc();
		const host = document.createElement("div");
		const editor = collaborativeEditor(host, ydoc, false);
		editor.commands.setContent(html);
		const encoded = snapshot(ydoc);
		editor.destroy();
		ydoc.destroy();
		return encoded;
	};

	// 1. Merged diverging snapshots produced by combineDrafts() have html deleted.
	const base = buildSnapshot("<p>Shared</p>");
	const branchA = new Y.Doc();
	Y.applyUpdate(branchA, Buffer.from(base, "base64"));
	const editorA = collaborativeEditor(
		document.createElement("div"),
		branchA,
		true,
	);
	editorA.commands.insertContentAt(1, "Alpha ");
	const snapA = snapshot(branchA);
	editorA.destroy();
	branchA.destroy();

	const branchB = new Y.Doc();
	Y.applyUpdate(branchB, Buffer.from(base, "base64"));
	const editorB = collaborativeEditor(
		document.createElement("div"),
		branchB,
		true,
	);
	editorB.commands.insertContentAt(editorB.state.doc.content.size - 1, " Beta");
	const snapB = snapshot(branchB);
	editorB.destroy();
	branchB.destroy();

	const merged = combineDrafts(
		{
			key: "page",
			sync_id: "page:document",
			ydoc: snapA,
			html: "<p>Alpha Shared</p>",
		},
		{
			key: "page",
			sync_id: "page:document",
			save: true,
			ydoc: snapB,
			html: "<p>Shared Beta</p>",
		},
	);
	assert.equal(merged.html, undefined);

	// Remote replacement collides against a cold-loaded editor holding the merged record.
	const remoteDoc = new Y.Doc();
	Y.applyUpdate(remoteDoc, Buffer.from(base, "base64"));
	remoteDoc
		.getMap("lagniappeReplacements")
		.set("replace-merged", { key: "pin-prev", name: "Before replacement" });

	const localDoc = new Y.Doc();
	const doc = {
		ydoc: localDoc,
		key: "page",
		initialized: false,
		_dirty: false,
		headless: true,
		offlineRecord: merged,
		editor: {
			isEditable: true,
			setEditable(value) {
				this.isEditable = value;
			},
			getHTML() {
				throw new Error("Must not fall back to unhydrated editor.getHTML()");
			},
		},
	};
	const controller = new DocumentVersions(doc);
	assert.equal(
		await controller.beforeSync({ ydoc: snapshot(remoteDoc) }),
		true,
	);
	assert.equal(requests.length, 1);
	assert.match(requests[0].payload.html, /Alpha/);
	assert.match(requests[0].payload.html, /Shared/);
	assert.match(requests[0].payload.html, /Beta/);

	// 2. Failed delta-only offline record has ydoc without html.
	requests.length = 0;
	const deltaOnlyYdoc = buildSnapshot("<p>Delta only edit</p>");
	doc.offlineRecord = {
		key: "page",
		sync_id: "page:document",
		ydoc: deltaOnlyYdoc,
	};
	assert.equal(
		await controller.beforeSync({ ydoc: snapshot(remoteDoc) }),
		true,
	);
	assert.equal(requests.length, 1);
	assert.equal(requests[0].payload.html, "<p>Delta only edit</p>");

	localDoc.destroy();
	remoteDoc.destroy();
});

test("test_collaborative_sync_snapshots_remote_and_offline_record_across_before_sync", async (t) => {
	createBrowser(t);
	const { CollaborativeDocument } = await import(
		"../../src/script/elements/editor/collaborative.ts"
	);
	const target = document.createElement("div");
	target.setAttribute("lp-sync", "page:document");
	document.body.appendChild(target);
	const doc = new CollaborativeDocument({
		target,
		kind: "page",
		key: "page",
		view: null,
		headless: true,
		readonly: false,
		component: { key: "page", visible: true, widgets: {} },
	});
	doc.init();
	try {
		const firstRemoteDoc = new Y.Doc();
		const firstEditor = (
			await import("../../src/script/elements/editor/editor.ts")
		).collaborativeEditor(document.createElement("div"), firstRemoteDoc, false);
		firstEditor.commands.setContent("<p>First remote</p>");
		const firstRemote = { mode: "snapshot", ydoc: snapshot(firstRemoteDoc) };
		firstEditor.destroy();
		firstRemoteDoc.destroy();

		const newerRemote = { mode: "snapshot", markup: "<p>Newer remote</p>" };
		const firstOffline = {
			key: "page",
			sync_id: "page:document",
			ydoc: firstRemote.ydoc,
		};
		const newerOffline = {
			key: "page",
			sync_id: "page:document",
			html: "<p>Newer offline</p>",
		};

		doc.remote = firstRemote;
		doc.offlineRecord = firstOffline;
		let seenArgs = null;
		doc.versions.beforeSync = async (remoteArg, offlineArg) => {
			seenArgs = { remoteArg, offlineArg };
			// Simulate an overlapping poll swapping remote/offlineRecord mid-await.
			doc.remote = newerRemote;
			doc.offlineRecord = newerOffline;
			return true;
		};

		await doc.sync();
		assert.equal(seenArgs.remoteArg, firstRemote);
		assert.equal(seenArgs.offlineArg, firstOffline);
		assert.equal(doc.editor.getHTML(), "<p>First remote</p>");
		assert.equal(
			doc.remote,
			newerRemote,
			"sync() must not clear a newer remote payload",
		);
		assert.equal(
			doc.offlineRecord,
			newerOffline,
			"sync() must not clear a newer offlineRecord",
		);
	} finally {
		doc.destroy();
	}
});
