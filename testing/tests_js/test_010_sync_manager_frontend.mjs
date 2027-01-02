import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import * as Y from "yjs";
import { createBrowser, installIndexedDB } from "../utility/js/environment.mjs";

function replaceGlobal(t, name, value) {
	const descriptor = Object.getOwnPropertyDescriptor(globalThis, name);
	Object.defineProperty(globalThis, name, {
		configurable: true,
		writable: true,
		value,
	});
	t.after(() => {
		if (descriptor) Object.defineProperty(globalThis, name, descriptor);
		else delete globalThis[name];
	});
}

test("test_sync_manager_uses_polling_subscriptions", async (t) => {
	replaceGlobal(t, "document", { querySelector: () => ({ content: "owner" }) });
	const requestCalls = [];
	const offlineWrites = [];
	const deletedSyncIds = [];
	let checkpointAccepted = true;
	let headlessFactory = async () => null;
	let offlineRecords = [];
	let pendingRead = null;
	let pollResult = null;
	let responseOk = true;
	const subscriptions = new Map();
	const coordinator = {
		clientId: "client-1",
		subscribe(descriptor, hooks) {
			subscriptions.set(descriptor.id, {
				descriptor: { ...descriptor },
				...hooks,
			});
			return () => subscriptions.delete(descriptor.id);
		},
		get(id) {
			return subscriptions.get(id)?.descriptor ?? null;
		},
		update(id, patch) {
			const subscription = subscriptions.get(id);
			if (subscription) Object.assign(subscription.descriptor, patch);
		},
		async trigger(id) {
			const result = {
				id,
				...(pollResult ?? {
					status: "changed",
					revision: 0,
					payload: {
						mode: "snapshot",
						generation: "generation-1",
						revision: 0,
						ydoc: "snapshot-1",
					},
				}),
			};
			const subscription = subscriptions.get(id);
			if (subscription) {
				subscription.descriptor.revision = result.revision;
				if (result.payload?.generation) {
					subscription.descriptor.generation = result.payload.generation;
				}
				await subscription.onResult?.(result);
			}
			return [result];
		},
	};
	const offline = {
		deleteSyncRecord: async (syncId) => {
			deletedSyncIds.push(syncId);
			return true;
		},
		deleteSyncRecords: async () => undefined,
		getAllSyncRecords: async () => offlineRecords,
		getSyncRecord: async () => pendingRead,
		updateSyncRecord: async (record) => offlineWrites.push(record),
	};
	const request = {
		async post(url, body, options = {}) {
			requestCalls.push({ url, body, options });
			if (!responseOk) return { ok: false, error: "temporarily unavailable" };
			return {
				ok: true,
				updates: body.updates.map((update) => {
					const accepted = Boolean(checkpointAccepted && update.ydoc);
					const persisted = Boolean(
						accepted && update.save && Object.hasOwn(update, "html"),
					);
					const touchOnly = Boolean(
						update.touch_parent &&
							!update.update &&
							!update.ydoc &&
							!Object.hasOwn(update, "html"),
					);
					return {
						sync_id: update.sync_id,
						generation: "generation-1",
						revision: requestCalls.length,
						checkpoint_accepted: accepted,
						checkpoint_persisted: persisted,
						entity_touched: Boolean(
							update.touch_parent && (persisted || touchOnly),
						),
					};
				}),
			};
		},
	};
	replaceGlobal(t, "window", {
		addEventListener() {},
		removeEventListener() {},
	});
	const { SyncManager } = await esmock.strict(
		"../../src/script/shared/sync.ts",
		{
			"../../src/script/elements/editor/headless.ts": {
				loadHeadlessWidget: (settings) => headlessFactory(settings),
			},
			"../../src/script/shared/endpoints.ts": {
				ENDPOINTS: { sync: "/l/sync" },
			},
			"../../src/script/shared/offline.ts": offline,
			"../../src/script/shared/request.ts": { request },
			"../../src/script/shared/utilities.ts": {
				waitForAttribute: async () => undefined,
			},
		},
	);

	const payloads = [{ update: "delta-1", ydoc: "checkpoint-1" }];
	const savePayloads = [];
	const component = { key: "entity-key", visible: true, widgets: {} };
	const widget = {
		component,
		fingerprint: "fingerprint-1",
		initialized: false,
		syncId: "entity:document",
		visible: true,
		get syncData() {
			return payloads.shift() ?? null;
		},
		checkpoint() {
			const payload = savePayloads.shift();
			return payload ? { status: "ready", payload } : { status: "unchanged" };
		},
		commitSavedBaseline(snapshot) {
			this.snapshot = snapshot;
			this.commitCalls = (this.commitCalls ?? 0) + 1;
		},
		async sync() {},
	};
	component.active = widget;
	component.widgets.document = widget;
	const hiddenAncestor = {
		dataset: { visible: "false" },
		parentElement: { closest: () => null },
	};
	const hiddenComponent = {
		key: "entity-key",
		visible: true,
		widgets: {},
		elt: {
			parentElement: {
				closest(selector) {
					return selector === "[lp-component]" ? hiddenAncestor : null;
				},
			},
		},
	};
	const hiddenWidget = {
		component: hiddenComponent,
		fingerprint: "fingerprint-hidden",
		initialized: true,
		syncId: "hidden:document",
		visible: true,
		get syncData() {
			return null;
		},
		checkpoint() {
			return { status: "unchanged" };
		},
		async sync() {},
	};
	hiddenComponent.active = hiddenWidget;
	hiddenComponent.widgets.document = hiddenWidget;
	const view = {
		components: { document: component, hiddenDocument: hiddenComponent },
		hidden: false,
		online: true,
		PollingCoordinator: coordinator,
	};
	const manager = new SyncManager(view);

	const remote = await manager.state(widget);
	assert.equal(remote?.generation, "generation-1", "state comes from polling");
	let cachedRead = { mode: "snapshot", markup: "Previously read" };
	widget.readCache = {
		read: async () => cachedRead,
		accept: async (payload) => {
			cachedRead = payload;
		},
		clear: async () => {
			cachedRead = null;
		},
	};
	view.online = false;
	assert.equal((await manager.state(widget)).markup, "Previously read");
	assert.equal(
		widget.offlineRecord,
		undefined,
		"cached reads aren't pending edits",
	);
	assert.equal(offlineWrites.length, 0);
	pendingRead = {
		ydoc: "full-pending-state",
		html: "Previously read plus edits",
	};
	assert.equal(
		await manager.state(widget),
		null,
		"pending state must not be re-seeded from cached HTML",
	);
	assert.equal(widget.offlineRecord, pendingRead);
	pendingRead = null;
	widget.offlineRecord = null;
	view.online = true;
	pollResult = { status: "error" };
	assert.equal((await manager.state(widget)).markup, "Previously read");
	pollResult = { status: "unavailable" };
	assert.equal(
		await manager.state(widget),
		null,
		"denial never falls back to cached content",
	);
	assert.equal(cachedRead, null);
	pollResult = null;
	await manager.state(widget);
	assert.equal(
		cachedRead.generation,
		"generation-1",
		"network state replaces old content",
	);
	let subscription = subscriptions.get("document:entity:document");
	assert.equal(
		subscription?.descriptor.type,
		"document",
		"installs document subscription",
	);
	assert.deepEqual(
		{
			generation: subscription.descriptor.generation,
			revision: subscription.descriptor.revision,
		},
		{ generation: "generation-1", revision: 0 },
		"retains initial accepted cursor",
	);
	await manager.reconcileSubscriptions();
	assert.ok(
		subscriptions.has("document:entity:document"),
		"keeps active subscription",
	);
	widget.initialized = true;
	assert.ok(
		!subscriptions.has("document:hidden:document"),
		"skips hidden ancestor",
	);
	await manager.sendUpdates(false);
	assert.deepEqual(
		{
			calls: requestCalls.length,
			clientId: requestCalls[0].body.client_id,
			generation: requestCalls[0].body.updates[0].generation,
			revision: requestCalls[0].body.updates[0].revision,
		},
		{ calls: 1, clientId: "client-1", generation: "generation-1", revision: 0 },
		"sends revisioned sync request",
	);
	assert.equal(
		subscription.descriptor.revision,
		1,
		"acknowledgement advances cursor",
	);

	checkpointAccepted = false;
	await manager.sendUpdates(true, [
		{
			key: "entity-key",
			sync_id: "entity:document",
			generation: "generation-1",
			revision: 1,
			ydoc: "stale-checkpoint",
			html: "<p>Stale</p>",
			save: true,
		},
	]);
	assert.deepEqual(
		{
			revision: subscription.descriptor.revision,
			ydoc: offlineWrites.at(-1)?.ydoc,
		},
		{ revision: 1, ydoc: "stale-checkpoint" },
		"retains rejected checkpoint without advancing cursor",
	);

	checkpointAccepted = true;
	Object.assign(subscription.descriptor, {
		generation: "generation-1",
		revision: 2,
	});
	savePayloads.push({ ydoc: "merged-checkpoint", html: "<p>Merged</p>" });
	await subscription.beforePoll();
	assert.equal(
		requestCalls.length,
		2,
		"polls before retrying rejected checkpoint",
	);
	await subscription.onResult({
		id: subscription.descriptor.id,
		status: "changed",
		payload: {
			mode: "delta",
			generation: "generation-1",
			revision: 2,
			updates: [{ revision: 2, update: "remote-delta" }],
		},
	});
	assert.deepEqual(
		{
			calls: requestCalls.length,
			ydoc: requestCalls[2].body.updates[0].ydoc,
			revision: subscription.descriptor.revision,
			snapshot: widget.snapshot,
			commitCalls: widget.commitCalls,
		},
		{
			calls: 3,
			ydoc: "merged-checkpoint",
			revision: 3,
			snapshot: "merged-checkpoint",
			commitCalls: 1,
		},
		"retries rejected checkpoint after polling",
	);

	responseOk = false;
	savePayloads.push({
		ydoc: "retry-after-transport-error",
		html: "<p>Retry</p>",
	});
	await manager.sendUpdates(true);
	assert.equal(
		offlineWrites.at(-1)?.ydoc,
		"retry-after-transport-error",
		"retains failed checkpoint",
	);
	responseOk = true;
	savePayloads.push({
		ydoc: "retry-after-transport-error",
		html: "<p>Retry</p>",
	});
	await subscription.beforePoll();
	assert.deepEqual(
		{ calls: requestCalls.length, snapshot: widget.snapshot },
		{ calls: 5, snapshot: "retry-after-transport-error" },
		"retries retained checkpoint before poll",
	);

	view.connectivityGeneration = 1;
	manager._offlineReplayAttempts.set(widget.syncId, 1);
	savePayloads.push({
		ydoc: "blocked-same-reconnect",
		html: "<p>Blocked same reconnect</p>",
	});
	const requestsBeforeBlockedReplay = requestCalls.length;
	await manager.sendUpdates(true);
	assert.equal(
		requestCalls.length,
		requestsBeforeBlockedReplay,
		"blocks same-generation retry",
	);
	view.connectivityGeneration = 2;
	await manager.sendUpdates(true);
	assert.equal(
		requestCalls.length,
		requestsBeforeBlockedReplay + 1,
		"retries in new generation",
	);

	widget.visible = false;
	component.active = null;
	await manager.reconcileSubscriptions();
	const deactivationTouch = requestCalls.at(-1)?.body?.updates?.[0];
	assert.deepEqual(
		{
			subscribed: subscriptions.has("document:entity:document"),
			touchParent: deactivationTouch?.touch_parent,
			ydoc: deactivationTouch?.ydoc,
			pending: manager._pendingParentTouches.has("entity:document"),
		},
		{
			subscribed: false,
			touchParent: true,
			ydoc: undefined,
			pending: false,
		},
		"masks deactivated document lifecycle touch",
	);
	component.active = widget;
	widget.visible = true;
	await manager.reconcileSubscriptions();
	subscription = subscriptions.get("document:entity:document");
	assert.ok(subscription, "restores polling for reactivated document");

	view.online = false;
	savePayloads.push({
		ydoc: "offline-checkpoint",
		html: "<p>Offline checkpoint</p>",
	});
	const descriptorBeforeDeregister = { ...subscription.descriptor };
	await manager.deregister();
	assert.equal(subscriptions.has("document:entity:document"), false);
	const offlineCheckpoint = offlineWrites.at(-1);
	assert.deepEqual(
		{
			generation: offlineCheckpoint?.generation,
			revision: offlineCheckpoint?.revision,
			ydoc: offlineCheckpoint?.ydoc,
			touchParent: offlineCheckpoint?.touch_parent,
		},
		{
			generation: descriptorBeforeDeregister.generation,
			revision: descriptorBeforeDeregister.revision,
			ydoc: "offline-checkpoint",
			touchParent: true,
		},
		"saves cursor and checkpoint before deregistration",
	);

	payloads.push({ update: "offline-delta", ydoc: "offline-state" });
	await manager.sendUpdates(false);
	const offlineDelta = offlineWrites.at(-1);
	assert.deepEqual(
		{
			update: offlineDelta?.update,
			generation: offlineDelta?.generation,
			revision: offlineDelta?.revision,
		},
		{
			update: "offline-delta",
			generation: descriptorBeforeDeregister.generation,
			revision: descriptorBeforeDeregister.revision,
		},
		"retains cursor on offline delta",
	);

	const replayRecord = {
		key: "replay-key",
		sync_id: "replay:document",
		fingerprint: "fingerprint-replay",
		generation: "generation-1",
		revision: 2,
		ydoc: "offline-state",
		html: "<p>Offline</p>",
		save: true,
		touch_parent: true,
	};
	offlineRecords = [replayRecord];
	pollResult = {
		status: "changed",
		revision: 4,
		payload: {
			mode: "delta",
			generation: "generation-1",
			revision: 4,
			updates: [{ revision: 4, update: "remote-delta" }],
		},
	};
	let merged = false;
	let renderSettled = false;
	let replayDestroyed = false;
	headlessFactory = async ({ sync_id, offline }) => ({
		syncId: sync_id,
		key: offline.key,
		fingerprint: replayRecord.fingerprint,
		initialized: true,
		readonly: true,
		remote: null,
		offlineRecord: null,
		async init() {},
		async sync() {
			merged =
				this.remote?.updates?.[0]?.update === "remote-delta" &&
				this.offlineRecord?.ydoc === "offline-state";
			renderSettled = false;
			this.remote = null;
			this.offlineRecord = null;
		},
		async waitForRender() {
			renderSettled = true;
		},
		checkpoint(mode) {
			assert.equal(mode, "replay");
			assert.ok(renderSettled, "headless replay waits for rendering");
			if (!merged) return { status: "unavailable" };
			return {
				status: "ready",
				payload: {
					update: "merged-update",
					ydoc: "merged-checkpoint",
					html: "<p>Remote Offline</p>",
				},
			};
		},
		destroy() {
			replayDestroyed = true;
		},
	});

	const replayView = {
		components: {},
		online: true,
		PollingCoordinator: coordinator,
	};
	const replayManager = new SyncManager(replayView).init();
	await replayManager.ready;
	const replayRequest = requestCalls.at(-1)?.body?.updates?.[0];
	assert.equal(
		requestCalls.at(-1).options.headers["X-Lagniappe-Offline-Owner"],
		"owner",
	);
	assert.deepEqual(
		{
			merged,
			renderSettled,
			generation: replayRequest?.generation,
			revision: replayRequest?.revision,
			ydoc: replayRequest?.ydoc,
			touchParent: replayRequest?.touch_parent,
			deleted: deletedSyncIds.includes("replay:document"),
			replayDestroyed,
		},
		{
			merged: true,
			renderSettled: true,
			generation: "generation-1",
			revision: 4,
			ydoc: "merged-checkpoint",
			touchParent: true,
			deleted: true,
			replayDestroyed: true,
		},
		"fetches, merges, checkpoints, and clears headless replay",
	);

	const requestsBeforeFailedReplay = requestCalls.length;
	replayView.connectivityGeneration = 1;
	responseOk = false;
	await replayManager.register();
	assert.equal(
		requestCalls.length,
		requestsBeforeFailedReplay + 1,
		"failed replay makes one request",
	);
	await replayManager.register();
	assert.equal(
		requestCalls.length,
		requestsBeforeFailedReplay + 1,
		"coalesced registration does not retry in same generation",
	);
	replayView.connectivityGeneration = 2;
	responseOk = true;
	await replayManager.register();
	assert.equal(
		requestCalls.length,
		requestsBeforeFailedReplay + 2,
		"new connectivity generation retries retained replay",
	);

	offlineRecords = Array.from({ length: 65 }, (_, i) => ({
		...replayRecord,
		key: `page-${i}`,
		sync_id: `page-${i}:document`,
	}));
	const beforeBacklog = requestCalls.length;
	const beforeDeletes = deletedSyncIds.length;
	await replayManager.register();
	assert.deepEqual(
		requestCalls.slice(beforeBacklog).map(({ body }) => body.updates.length),
		[64, 1],
		"replay respects the server's 64-update limit",
	);
	assert.deepEqual(
		deletedSyncIds.slice(beforeDeletes),
		offlineRecords.map(({ sync_id }) => sync_id),
		"each acknowledged draft clears exactly once across batches",
	);

	offlineRecords[0].ydoc = null;
	const beforePartial = deletedSyncIds.length;
	await replayManager.register();
	assert.deepEqual(
		deletedSyncIds.slice(beforePartial),
		offlineRecords.slice(1).map(({ sync_id }) => sync_id),
		"one unavailable checkpoint stays queued without blocking the last batch",
	);
});

test("test_online_startup_replays_the_mounted_document_before_initial_hydration", async (t) => {
	createBrowser(t, {
		html: '<meta name="offline-owner" content="owner"><div lp-sync="page:document"></div>',
	});
	installIndexedDB(t);
	const storage = await import("../../src/script/shared/offline.ts");
	const { CollaborativeDocument } = await import(
		"../../src/script/elements/editor/collaborative.ts"
	);
	const { waitForAttribute } = await import(
		"../../src/script/shared/utilities.ts"
	);
	const syncId = "page:document";
	const encode = (text) => {
		const doc = new Y.Doc();
		const paragraph = new Y.XmlElement("paragraph");
		doc.getXmlFragment("default").push([paragraph]);
		paragraph.push([new Y.XmlText(text)]);
		const state = Buffer.from(Y.encodeStateAsUpdate(doc)).toString("base64");
		doc.destroy();
		return state;
	};
	const draft = encode("My offline text");
	await storage.updateSyncRecord({
		sync_id: syncId,
		key: "page",
		ydoc: draft,
		html: "<p>My offline text</p>",
		save: true,
	});

	let persisted = encode("Remote edit");
	const post = t.mock.fn(async (_url, { updates: [update] }) => {
		assert.equal((await storage.getSyncRecord(syncId)).ydoc, draft);
		assert.match(update.html, /My offline text/);
		assert.match(update.html, /Remote edit/);
		persisted = update.ydoc;
		return {
			ok: true,
			updates: [
				{
					sync_id: syncId,
					generation: "g",
					revision: 2,
					checkpoint_accepted: true,
					checkpoint_persisted: true,
					entity_touched: true,
				},
			],
		};
	});
	const { SyncManager } = await esmock.strict(
		"../../src/script/shared/sync.ts",
		{ "../../src/script/shared/request.ts": { request: { post } } },
	);
	const descriptors = new Map();
	const coordinator = {
		clientId: "client",
		subscribe(descriptor) {
			descriptors.set(descriptor.id, descriptor);
			return () => descriptors.delete(descriptor.id);
		},
		get: (id) => descriptors.get(id),
		update(id, patch) {
			Object.assign(descriptors.get(id) ?? {}, patch);
		},
		async trigger(id) {
			const cursor = descriptors.get(id);
			const revision = id.startsWith("replay:") ? 1 : 2;
			if (cursor.generation === "g" && cursor.revision === revision)
				return [{ id, status: "unchanged", revision }];
			Object.assign(cursor, { generation: "g", revision });
			return [
				{
					id,
					status: "changed",
					payload: {
						mode: "snapshot",
						generation: "g",
						revision,
						ydoc: persisted,
					},
				},
			];
		},
	};
	const component = { key: "page", widgets: {}, visible: true };
	const view = {
		components: { page: component },
		online: true,
		PollingCoordinator: coordinator,
	};
	const mounted = new CollaborativeDocument({
		target: document.querySelector("[lp-sync]"),
		kind: "page",
		key: "page",
		view,
		component,
		visible: true,
		readonly: true,
	});
	component.active = component.widgets.document = mounted;
	const manager = new SyncManager(view);
	view.SyncManager = manager;
	try {
		manager.init();
		mounted.init();
		await manager.ready;
		assert.deepEqual(
			{
				saves: post.mock.callCount(),
				remaining: await storage.getSyncRecord(syncId),
			},
			{ saves: 1, remaining: null },
			"replay must persist a checkpoint before deleting the draft",
		);
		await waitForAttribute(mounted.container, "initialized");
		assert.match(mounted.editor.getText(), /Remote edit/);
		assert.match(mounted.editor.getText(), /My offline text/);
		assert.equal(
			mounted.checkpoint("save").status,
			"unchanged",
			"hydration creates no second save",
		);
		assert.equal(
			mounted.checkpoint("replay").payload.ydoc,
			mounted.snapshot,
			"an identical draft still has a checkpoint for replay",
		);
		assert.ok(descriptors.has(`document:${syncId}`));
	} finally {
		mounted.destroy();
		manager.destroy();
	}
});

test("test_document_replay_keeps_content_until_its_own_checkpoint_is_persisted", async (t) => {
	createBrowser(t, { html: '<meta name="offline-owner" content="owner">' });
	installIndexedDB(t);
	const storage = await import("../../src/script/shared/offline.ts");
	const draft = {
		sync_id: "page:document",
		key: "page",
		ydoc: "original",
		html: "<p>Original</p>",
		touch_parent: true,
		save: true,
	};
	await storage.updateSyncRecord(draft);
	const read = () => storage.getSyncRecord(draft.sync_id);
	const widget = {
		initialized: true,
		key: draft.key,
		syncId: draft.sync_id,
		sync: t.mock.fn(),
		waitForRender: async () => {},
		checkpoint() {
			return this.payload
				? { status: "ready", payload: this.payload }
				: { status: "unavailable" };
		},
	};
	let persisted = false;
	let newer = null;
	const post = t.mock.fn(async (_url, { updates: [update] }) => {
		if (newer) await storage.updateSyncRecord(newer);
		return {
			ok: true,
			updates: [
				{
					sync_id: update.sync_id,
					entity_touched: true,
					checkpoint_persisted: persisted,
					checkpoint_accepted: persisted,
					generation: "g",
					revision: 1,
				},
			],
		};
	});
	const { SyncManager } = await esmock.strict(
		"../../src/script/shared/sync.ts",
		{ "../../src/script/shared/request.ts": { request: { post } } },
	);
	const manager = new SyncManager({
		online: true,
		components: { page: { widgets: { document: widget } } },
	});
	manager._pollOfflineState = async () => ({
		cursor: { generation: "g", revision: 0 },
		payload: null,
	});
	const replay = async () => manager._reconcile([await read()], 0);
	await replay();
	assert.equal(
		widget.sync.mock.callCount(),
		1,
		"a ready mounted editor handles replay",
	);
	assert.equal(
		post.mock.callCount(),
		0,
		"a missing checkpoint cannot become a parent touch",
	);
	assert.equal((await read()).ydoc, draft.ydoc);

	widget.payload = { ydoc: "merged", html: "<p>Merged</p>" };
	await replay();
	assert.equal(
		(await read()).ydoc,
		"merged",
		"a parent touch alone cannot acknowledge content",
	);
	for (persisted of [false, true]) {
		manager._offlineReplayAttempts.set(draft.sync_id, 0);
		newer = { ...draft, ydoc: persisted ? "newest" : "newer" };
		await replay();
		assert.ok(
			manager._replayBlocked(draft.sync_id),
			"the newer draft is still pending",
		);
		assert.equal(
			(await read()).ydoc,
			newer.ydoc,
			"another tab saved during the request",
		);
	}
	newer = null;
	widget.payload = { ydoc: "newest", html: "" };
	manager._offlineReplayAttempts.set(draft.sync_id, 1);
	await replay();
	assert.equal(
		manager._offlineReplayAttempts.get(draft.sync_id),
		1,
		"an old reply cannot release a new attempt",
	);
	assert.equal(
		await read(),
		null,
		"an acknowledged empty document is a valid save",
	);
	const touch = {
		sync_id: draft.sync_id,
		key: draft.key,
		touch_parent: true,
		save: true,
	};
	await storage.updateSyncRecord(touch);
	persisted = false;
	manager.view.connectivityGeneration = 2;
	await manager.register();
	assert.equal(manager._replayBlocked(draft.sync_id), false);
	assert.equal(
		await read(),
		null,
		"a pure lifecycle touch needs no checkpoint",
	);
});

async function checkIndependentReplay(t, failure) {
	createBrowser(t, { html: '<meta name="offline-owner" content="owner">' });
	installIndexedDB(t);
	const storage = await import("../../src/script/shared/offline.ts");
	const drafts = ["a", "b"].map((key) => ({
		key,
		sync_id: `${key}:document`,
		ydoc: key,
		html: key,
		save: true,
	}));
	for (const draft of drafts) await storage.updateSyncRecord(draft);
	const [first, second] = drafts;
	const widgets = drafts.map(({ key, sync_id, ydoc, html }) => ({
		key,
		syncId: sync_id,
		initialized: true,
		sync: async () => {},
		waitForRender: async () => {},
		checkpoint(mode) {
			const payload = mode === "replay" ? { ydoc, html } : this.edit;
			return payload ? { status: "ready", payload } : { status: "unchanged" };
		},
	}));
	const sent = [];
	let recovered = false;
	const captureError = t.mock.fn();
	widgets[1].sync = async () => {
		if (!recovered && failure === "merge-error")
			throw new Error("Merge failed");
	};
	widgets[1].commitSavedBaseline = () => {
		if (!recovered && failure === "baseline-error")
			throw new Error("Baseline failed");
	};
	const post = async (_url, { updates }) => {
		sent.push(updates.map(({ ydoc }) => ydoc));
		const receipts = [];
		for (const update of updates) {
			const pending = !recovered && update.sync_id === second.sync_id;
			if (pending && failure === "missing") continue;
			const saved = !pending || failure !== "rejected";
			receipts.push({
				sync_id: update.sync_id,
				generation: "server",
				revision: sent.length,
				checkpoint_accepted: saved,
				checkpoint_persisted: saved,
				entity_touched: saved,
			});
		}
		// Process the failing baseline before the successful document.
		if (failure === "baseline-error") receipts.reverse();
		return { ok: true, updates: receipts };
	};
	const { SyncManager } = await esmock.strict(
		"../../src/script/shared/sync.ts",
		{
			"../../src/script/shared/request.ts": { request: { post } },
			"../../src/script/shared/errors.ts": { captureError },
		},
	);
	const view = {
		online: true,
		connectivityGeneration: 1,
		components: { page: { widgets } },
	};
	const manager = new SyncManager(view);
	manager._pollOfflineState = async ({ sync_id }) => {
		if (!recovered && sync_id === second.sync_id && failure === "unavailable")
			return null;
		return { cursor: { generation: "server", revision: 0 }, payload: null };
	};
	await manager.register();
	assert.equal(
		captureError.mock.callCount(),
		failure.endsWith("-error") ? 1 : 0,
	);
	assert.equal(await storage.getSyncRecord(first.sync_id), null);
	assert.equal((await storage.getSyncRecord(second.sync_id)).ydoc, "b");
	await manager.register();
	assert.equal(
		sent.length,
		1,
		"the same reconnect cannot retry an unresolved draft",
	);
	for (const widget of widgets) {
		widget.edit = { ydoc: `${widget.key}-edited`, html: "edited" };
	}
	await manager.sendUpdates(true);
	assert.deepEqual(
		sent[1],
		["a-edited"],
		"only the acknowledged editor can save again",
	);

	recovered = true;
	view.connectivityGeneration++;
	await manager.register();
	assert.deepEqual(
		sent[2],
		["b"],
		"the next reconnect retries only the remaining draft",
	);
	assert.deepEqual(await storage.getAllSyncRecords(), []);
}

test("test_unavailable_document_does_not_block_edits_to_a_saved_document", async (t) => {
	await checkIndependentReplay(t, "unavailable");
});

test("test_rejected_checkpoint_stays_queued_after_another_document_saves", async (t) => {
	await checkIndependentReplay(t, "rejected");
});

test("test_missing_checkpoint_receipt_keeps_only_that_document_blocked", async (t) => {
	await checkIndependentReplay(t, "missing");
});

test("test_failed_merge_does_not_prevent_other_documents_from_saving", async (t) => {
	await checkIndependentReplay(t, "merge-error");
});

test("test_failed_baseline_does_not_discard_later_checkpoint_receipts", async (t) => {
	await checkIndependentReplay(t, "baseline-error");
});

test("test_sync_manager_skips_offline_db_open_and_reuses_empty_snapshot", async (t) => {
	let getAllCalls = 0;
	let getOneCalls = 0;
	replaceGlobal(t, "window", {
		addEventListener() {},
		removeEventListener() {},
	});
	replaceGlobal(t, "indexedDB", {
		databases: async () => [],
	});
	const { SyncManager } = await esmock.strict(
		"../../src/script/shared/sync.ts",
		{
			"../../src/script/elements/editor/headless.ts": {
				loadHeadlessWidget: async () => null,
			},
			"../../src/script/shared/endpoints.ts": {
				ENDPOINTS: { sync: "/l/sync" },
			},
			"../../src/script/shared/offline.ts": {
				deleteSyncRecord: async () => {},
				deleteSyncRecords: async () => {},
				getAllSyncRecords: async () => {
					getAllCalls += 1;
					return [];
				},
				getSyncRecord: async () => {
					getOneCalls += 1;
					return null;
				},
				updateSyncRecord: async () => {},
			},
			"../../src/script/shared/request.ts": {
				request: { post: async () => ({ ok: true, updates: [] }) },
			},
			"../../src/script/shared/utilities.ts": {
				waitForAttribute: async () => undefined,
			},
		},
	);
	const view = {
		components: {},
		hidden: false,
		online: true,
		PollingCoordinator: {
			clientId: "client-1",
			subscribe: () => () => {},
			get: () => null,
			update() {},
			trigger: async () => [
				{
					id: "document:p:document",
					status: "changed",
					revision: 1,
					payload: {
						mode: "snapshot",
						generation: "g1",
						revision: 1,
						ydoc: "y",
					},
				},
			],
		},
	};
	const manager = new SyncManager(view).init();
	await manager.ready;
	let acceptPending = false;
	const payload = await manager.state({
		component: { key: "p", visible: true, widgets: {} },
		key: "p",
		syncId: "p:document",
		visible: true,
		initialized: false,
		readCache: {
			accept() {
				acceptPending = true;
				return new Promise(() => {});
			},
		},
	});
	assert.equal(
		payload?.generation,
		"g1",
		"state() does not block on readCache.accept()",
	);
	assert.equal(acceptPending, true);
	assert.equal(
		getAllCalls,
		0,
		"skips IndexedDB open when offline-db does not exist",
	);
	assert.equal(
		getOneCalls,
		0,
		"state() reuses empty offline snapshot without second open",
	);
});

test("test_sync_manager_posts_with_replace_error_page_disabled_and_keeps_draft_on_failure", async (t) => {
	const postCalls = [];
	const savedDrafts = [];
	const saveStates = [];
	replaceGlobal(t, "window", {
		addEventListener() {},
		removeEventListener() {},
	});
	replaceGlobal(t, "indexedDB", {
		databases: async () => [],
	});
	const { SyncManager } = await esmock.strict(
		"../../src/script/shared/sync.ts",
		{
			"../../src/script/elements/editor/headless.ts": {
				loadHeadlessWidget: async () => null,
			},
			"../../src/script/shared/endpoints.ts": {
				ENDPOINTS: { sync: "/l/sync" },
			},
			"../../src/script/shared/offline.ts": {
				deleteSyncRecord: async () => {},
				deleteSyncRecords: async () => {},
				getAllSyncRecords: async () => [],
				getSyncRecord: async () => null,
				updateSyncRecord: async (record) => {
					savedDrafts.push(record);
				},
			},
			"../../src/script/shared/request.ts": {
				request: {
					post: async (url, body, options) => {
						postCalls.push({ url, body, options });
						return {
							ok: false,
							error: "Saved state changed while saving; reload and retry.",
						};
					},
				},
			},
			"../../src/script/shared/utilities.ts": {
				waitForAttribute: async () => undefined,
			},
		},
	);
	const view = {
		components: {
			p: {
				key: "p",
				visible: true,
				widgets: {
					CollaborativeDocument: {
						syncId: "p:document",
						key: "p",
						setSaveState: (state) => saveStates.push(state),
					},
				},
			},
		},
		hidden: false,
		online: true,
		PollingCoordinator: {
			clientId: "client-1",
			subscribe: () => () => {},
			get: () => null,
			update() {},
		},
	};
	const manager = new SyncManager(view).init();
	await manager.ready;

	const response = await manager.sendUpdates(true, [
		{
			key: "p",
			sync_id: "p:document",
			generation: "g1",
			revision: 1,
			save: true,
			ydoc: "ydoc-1",
			html: "<p><img src='/assets/p/image_1'></p>",
		},
	]);

	assert.equal(response?.ok, false);
	assert.equal(postCalls.length, 1);
	assert.equal(
		postCalls[0].options?.replaceErrorPage,
		false,
		"Background /l/sync posts must never replace the active page DOM on error",
	);
	assert.equal(savedDrafts.length, 1);
	assert.deepEqual(saveStates, ["saving", "error"]);
});

test("test_readonly_details_expand_and_sync_manager_emit_no_updates", async (t) => {
	createBrowser(t, { html: '<meta name="offline-owner" content="owner">' });
	const { CollaborativeDocument } = await import(
		"../../src/script/elements/editor/collaborative.ts"
	);
	const { expandEnclosingDetails } = await import(
		"../../src/script/elements/editor/extensions/details.ts"
	);
	const { waitForAttribute } = await import(
		"../../src/script/shared/utilities.ts"
	);
	const postCalls = [];
	const { SyncManager } = await esmock.strict(
		"../../src/script/shared/sync.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					post: async (url, body, options) => {
						postCalls.push({ url, body, options });
						return { ok: true, updates: [] };
					},
				},
			},
		},
	);

	const target = document.createElement("div");
	target.setAttribute("lp-sync", "page:document");
	document.body.appendChild(target);
	const syncSaveEvents = [];
	window.addEventListener("sync-save", () => syncSaveEvents.push("sync-save"));

	let capturedBeforePoll = null;
	const component = { key: "page", widgets: {}, visible: true };
	const view = {
		online: true,
		hidden: false,
		components: { page: component },
		PollingCoordinator: {
			clientId: "client-1",
			subscribe: (_descriptor, hooks) => {
				capturedBeforePoll = hooks?.beforePoll ?? null;
				return () => {};
			},
			get: () => null,
			update() {},
		},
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
		readonly: true,
	});
	component.active = component.widgets.document = doc;
	doc.remote = {
		mode: "snapshot",
		markup:
			"<details><summary>Toggle</summary><h2>Hidden Heading</h2><p>Secret body</p></details>",
	};
	doc._initToolbar = () => {};
	doc.init();

	try {
		await waitForAttribute(doc.container, "initialized");
		let detailsPos = -1;
		let headingPos = -1;
		doc.editor.state.doc.descendants((node, pos) => {
			if (node.type.name === "details") detailsPos = pos;
			if (node.type.name === "heading") headingPos = pos;
		});
		assert.ok(detailsPos >= 0);
		assert.ok(headingPos >= 0);
		assert.equal(doc.editor.state.doc.nodeAt(detailsPos).attrs.open, false);
		assert.equal(doc.updateQueue.length, 0);

		// 1. Outline jump expands only the rendered DOM <details> without mutating Yjs/ProseMirror.
		const detailsEl = doc.container.querySelector("details");
		assert.ok(detailsEl);
		assert.equal(detailsEl.open, false);
		assert.equal(expandEnclosingDetails(doc.editor, headingPos + 1), true);
		assert.equal(detailsEl.open, true);
		assert.equal(doc.editor.state.doc.nodeAt(detailsPos).attrs.open, false);
		assert.equal(doc.updateQueue.length, 0);
		assert.equal(doc._dirty, false);

		// 2. Selecting inside the collapsed details body does not trigger detailsAutoOpenKey Yjs write.
		detailsEl.open = false;
		doc.editor.commands.setTextSelection(headingPos + 2);
		assert.equal(doc.editor.state.doc.nodeAt(detailsPos).attrs.open, false);
		assert.equal(doc.updateQueue.length, 0);
		assert.equal(doc._dirty, false);

		// 3. Direct Yjs local update on a readonly document is ignored by updateQueue and syncData.
		doc.ydoc.getText("extra").insert(0, "ignored");
		assert.equal(doc.updateQueue.length, 0);
		assert.equal(doc.syncData, null);

		// 4. Blur on a readonly editor does not dispatch sync-save.
		doc.editor.emit("blur", { event: { relatedTarget: null } });
		await doc.waitForRender();
		assert.deepEqual(syncSaveEvents, []);

		// 5. SyncManager._collect() and beforePoll skip readonly widgets (including pending parent touches).
		doc.updateQueue.push(new Uint8Array([1, 2, 3]));
		doc._dirty = true;
		manager._pendingParentTouches.add("page:document");
		assert.deepEqual(
			manager._collect(false, { touchSyncIds: ["page:document"] }),
			[],
		);
		assert.deepEqual(
			manager._collect(true, { touchSyncIds: ["page:document"] }),
			[],
		);
		manager._subscribe(doc, { force: true });
		assert.equal(typeof capturedBeforePoll, "function");
		await capturedBeforePoll();
		assert.deepEqual(postCalls, []);
	} finally {
		doc.destroy();
		manager.destroy();
	}
});

test("test_sync_manager_persists_drained_edits_before_redirect_on_expired_session", async (t) => {
	createBrowser(t, {
		url: "https://example.test/pages/p",
		html: `<input id="token" value="tok"><meta name="offline-owner" content="owner">`,
	});
	const events = [];
	const origWindow = globalThis.window;
	const fakeLocation = {
		pathname: "/pages/p",
		get href() {
			return "https://example.test/pages/p";
		},
		set href(value) {
			events.push(`redirect:${value}`);
		},
	};
	replaceGlobal(
		t,
		"window",
		new Proxy(origWindow, {
			get(target, prop) {
				if (prop === "location") return fakeLocation;
				const value = Reflect.get(target, prop, target);
				return typeof value === "function" ? value.bind(target) : value;
			},
		}),
	);
	replaceGlobal(t, "indexedDB", { databases: async () => [] });
	const origFetch = globalThis.fetch;
	t.after(() => {
		globalThis.fetch = origFetch;
	});
	globalThis.fetch = async () => {
		const res = new Response("<html>login</html>", {
			status: 200,
			headers: { "Content-Type": "text/html" },
		});
		Object.defineProperty(res, "redirected", { value: true });
		Object.defineProperty(res, "url", {
			value: "https://example.test/users/login",
		});
		return res;
	};

	const persisted = [];
	const { request } = await import("../../src/script/shared/request.ts");
	const { SyncManager } = await esmock.strict(
		"../../src/script/shared/sync.ts",
		{
			"../../src/script/shared/request.ts": { request },
			"../../src/script/shared/offline.ts": {
				deleteSyncRecord: async () => {},
				deleteSyncRecords: async () => {},
				getAllSyncRecords: async () => [],
				getSyncRecord: async () => null,
				updateSyncRecord: async (record) => {
					await new Promise((resolve) => setTimeout(resolve, 10));
					persisted.push(record);
					events.push(`persisted:${record.sync_id}`);
				},
			},
			"../../src/script/shared/utilities.ts": {
				waitForAttribute: async () => undefined,
			},
		},
	);

	const saveStates = [];
	const manager = new SyncManager({
		online: true,
		hidden: false,
		components: {
			p: {
				key: "p",
				visible: true,
				widgets: {
					doc: {
						syncId: "p:document",
						key: "p",
						setSaveState: (state) => saveStates.push(state),
					},
				},
			},
		},
		PollingCoordinator: {
			clientId: "client-1",
			subscribe: () => () => {},
			get: () => null,
			update() {},
		},
	}).init();
	await manager.ready;

	const response = await manager.sendUpdates(true, [
		{
			key: "p",
			sync_id: "p:document",
			generation: "g1",
			revision: 1,
			save: true,
			ydoc: "ydoc-unsaved",
			html: "<p>Important edit</p>",
		},
	]);

	assert.equal(response?.ok, false);
	assert.equal(response?.status, 401);
	assert.equal(response?.redirect, "https://example.test/users/login");
	assert.equal(persisted.length, 1);
	assert.equal(persisted[0].ydoc, "ydoc-unsaved");
	assert.deepEqual(events, [
		"persisted:p:document",
		"redirect:https://example.test/users/login",
	]);
	assert.deepEqual(saveStates, ["saving", "error"]);
	manager.destroy();
});
