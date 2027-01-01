import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser, installIndexedDB } from "../utility/js/environment.mjs";

async function setup(t, options = {}) {
	const dom = createBrowser(t, { formData: "native", ...options });
	installIndexedDB(t, dom.window);
	const owner = document.createElement("meta");
	owner.name = "offline-owner";
	owner.content = "first";
	document.head.append(owner);
	const storage = await import("../../src/script/shared/offline.ts");
	let respond = () => ({ ok: true });
	let handle = () => {};
	const sent = [];
	const phases = [];
	const send = t.mock.fn(async (route, data, options) => {
		const headers = options?.headers ?? options?.requestHeaders;
		assert.equal(headers["X-Lagniappe-Offline-Owner"], owner.content);
		sent.push({
			id: route.slice(1),
			fingerprint: data.get("offline-fingerprint"),
			data,
		});
		return respond(route, data);
	});
	const { OfflineQueue } = await esmock.strict(
		"../../src/script/shared/offlineQueue.ts",
		{
			"../../src/script/shared/request.ts": {
				request: { post: send, put: send, delete: send },
			},
		},
	);
	const widget = {
		handleOfflineQueue: async (context) => {
			if (context.phase !== "queued")
				phases.push(`${context.phase}:${context.record.id}`);
			return handle(context);
		},
	};
	const view = {
		online: true,
		components: { main: { widgets: { test: widget } } },
	};
	return {
		dom,
		storage,
		sent,
		phases,
		OfflineQueue,
		view,
		respond(fn) {
			respond = fn;
		},
		handle(fn) {
			handle = fn;
		},
		async seed(records) {
			await storage.deleteOfflineMutations(
				(await storage.getOfflineMutations()).map(({ id }) => id),
			);
			for (const record of records) await storage.setOfflineMutation(record);
			const queue = new OfflineQueue(view);
			await queue.init();
			return queue;
		},
	};
}

function record(id, created_at, overrides = {}) {
	return {
		id,
		created_at,
		action: "update",
		kind: "test",
		method: "POST",
		route: `/${id}`,
		target_key: id,
		fingerprint: `fingerprint-${id}`,
		fields: [],
		files: [],
		...overrides,
	};
}

async function remaining(env, queue, ids) {
	assert.deepEqual(queue.records.map(({ id }) => id).sort(), [...ids].sort());
	assert.deepEqual(
		(await env.storage.getOfflineMutations()).map(({ id }) => id).sort(),
		[...ids].sort(),
	);
	assert.equal(queue._replaying, false);
}

test("test_completion_replay_keeps_its_occurrence_across_restarts", async (t) => {
	const env = await setup(t);
	const queue = await env.seed([]);
	const data = new FormData();
	data.set("completed", "true");
	data.set("operation_id", "original-id");
	data.set("expected_occurrence", "original-version");
	await queue.queue({
		id: "completion",
		kind: "task",
		action: "complete",
		method: "PUT",
		route: "/task/complete",
		target_key: "task",
		data,
	});
	env.respond(() => null);
	assert.equal(await queue.replay(), 0);
	await remaining(env, queue, ["completion"]);
	queue.destroy();

	const restarted = new env.OfflineQueue(env.view);
	await restarted.init();
	env.respond(() => ({ ok: true }));
	assert.equal(await restarted.replay(), 1);
	assert.equal(env.sent.length, 2);
	for (const attempt of env.sent) {
		assert.equal(attempt.data.get("operation_id"), "original-id");
		assert.equal(attempt.data.get("expected_occurrence"), "original-version");
	}
	await remaining(env, restarted, []);
});

test("test_stale_task_completion_does_not_block_the_next_offline_command", async (t) => {
	const env = await setup(t);
	const queue = await env.seed([
		record("old", 1, { kind: "task", action: "complete", method: "PUT" }),
		record("next", 2),
	]);
	env.respond((route) =>
		route === "/old"
			? { ok: false, status: 409, code: "stale_occurrence" }
			: { ok: true },
	);
	assert.equal(await queue.replay(), 2);
	assert.deepEqual(env.phases, ["cancelled:old", "replayed:next"]);
	await remaining(env, queue, []);
});

test("test_unowned_legacy_records_are_preserved_without_replay", async (t) => {
	const { storage, OfflineQueue, view, sent } = await setup(t);
	const db = await new Promise((resolve, reject) => {
		const open = indexedDB.open("offline-db", 5);
		open.onupgradeneeded = () => {
			open.result.createObjectStore("mutations", { keyPath: "id" });
			open.result.createObjectStore("sync", { keyPath: "sync_id" });
		};
		open.onsuccess = () => resolve(open.result);
		open.onerror = () => reject(open.error);
	});
	t.after(() => db.close());
	await new Promise((resolve, reject) => {
		const tx = db.transaction(["mutations", "sync"], "readwrite");
		tx.objectStore("mutations").put(record("unknown", 1));
		tx.objectStore("sync").put({ sync_id: "shared", key: "doc", ydoc: "old" });
		tx.oncomplete = resolve;
		tx.onabort = () => reject(tx.error);
	});
	const queue = new OfflineQueue(view);
	await queue.init();
	assert.equal(await queue.replay(), 0);
	assert.deepEqual(sent, []);
	assert.deepEqual(await storage.getAllSyncRecords(), []);
	await storage.deleteSyncRecord("shared");
	await storage.deleteOfflineMutations(["unknown"]);
	for (const name of ["sync", "mutations"]) {
		const count = await new Promise((resolve, reject) => {
			const request = db.transaction(name).objectStore(name).count();
			request.onsuccess = () => resolve(request.result);
			request.onerror = () => reject(request.error);
		});
		assert.equal(count, 1);
	}
	queue.destroy();
});

test("test_offline_account_switch_isolates_mutations_and_documents", async (t) => {
	const { storage, seed, OfflineQueue, view, sent } = await setup(t);
	const owner = document.querySelector('meta[name="offline-owner"]');
	const draft = { sync_id: "shared", key: "document", ydoc: "private" };
	const first = await seed([
		record("same-id", 1, {
			kind: "note",
			fields: [["body", "Private draft"]],
		}),
	]);
	await storage.updateSyncRecord(draft);
	first.destroy();

	// The session hint can be stale after switching accounts.
	sessionStorage.setItem("userHash", "first");
	owner.content = "second";
	const second = new OfflineQueue(view);
	await second.init();
	assert.equal(await second.replay(), 0);
	assert.deepEqual(sent, []);
	assert.deepEqual(await storage.getAllOfflineRecords(), {
		sync: [],
		mutations: [],
	});
	assert.equal(await storage.getSyncRecord("shared"), null);
	await storage.setOfflineMutation(record("same-id", 2));
	await storage.updateSyncRecord({ ...draft, ydoc: "other" });
	await storage.deleteOfflineMutations(["same-id"]);
	await storage.deleteSyncRecords(["shared"]);
	second.destroy();

	owner.content = "";
	assert.deepEqual(await storage.getOfflineMutations(), []);
	await assert.rejects(storage.updateSyncRecord(draft), /signed-in account/);
	owner.content = "first";
	const recovered = new OfflineQueue(view);
	await recovered.init();
	assert.equal((await storage.getSyncRecord("shared")).ydoc, "private");
	assert.equal((await storage.getAllSyncRecords()).length, 1);
	assert.equal(await recovered.replay(), 1);
	assert.equal(sent[0].data.get("body"), "Private draft");
	recovered.destroy();
});

test("test_offline_replay_blocks_later_records_after_the_oldest_record_fails", async (t) => {
	const env = await setup(t);
	// Same-entity conflict blocks later records for the same target entity.
	env.respond(() => ({ ok: true, conflict: true }));
	const sameEntityQueue = await env.seed([
		record("first", 1, { target_key: "shared-target" }),
		record("second", 2, { target_key: "shared-target" }),
	]);
	assert.equal(await sameEntityQueue.replay(), 0);
	assert.deepEqual(
		env.sent.map(({ id }) => id),
		["first"],
	);
	assert.deepEqual(env.phases, ["conflict:first"]);
	await remaining(env, sameEntityQueue, ["first", "second"]);

	// Different-entity conflict isolates the conflicted entity while unrelated mutations keep replaying.
	env.sent.length = 0;
	env.phases.length = 0;
	env.respond((route) =>
		route === "/first" ? { ok: true, conflict: true } : { ok: true },
	);
	const isolatedQueue = await env.seed([
		record("first", 1, { target_key: "entity-a" }),
		record("second", 2, { target_key: "entity-b" }),
	]);
	assert.equal(await isolatedQueue.replay(), 1);
	assert.deepEqual(
		env.sent.map(({ id }) => id),
		["first", "second"],
	);
	assert.deepEqual(env.phases, ["conflict:first", "replayed:second"]);
	assert.equal(isolatedQueue.records[0].conflict_state, "conflict");
	await remaining(env, isolatedQueue, ["first"]);

	// Transient transport / server errors still halt the entire replay pass.
	for (const [response, expectedPhases] of [
		[{ ok: false }, []],
		[{ ok: true, error: "Replay failed" }, []],
	]) {
		env.sent.length = 0;
		env.phases.length = 0;
		env.respond(() => response);
		const queue = await env.seed([record("first", 1), record("second", 2)]);
		assert.equal(await queue.replay(), 0);
		assert.deepEqual(
			env.sent.map(({ id }) => id),
			["first"],
		);
		assert.deepEqual(env.phases, expectedPhases);
		await remaining(env, queue, ["first", "second"]);
	}
});

test("test_late_form_receives_persisted_conflict_after_replay", async (t) => {
	const env = await setup(t);
	env.view.components = {};
	env.respond(() => ({ ok: true, conflict: true }));
	const queue = await env.seed([record("first", 1)]);
	assert.equal(await queue.replay(), 0);
	await remaining(env, queue, ["first"]);

	const phases = [];
	const lateForm = {
		key: "first",
		handleOfflineQueue({ phase, record: pending }) {
			phases.push({ phase, pending });
		},
	};
	await queue.presentFor(lateForm);
	assert.equal(phases.length, 1);
	assert.equal(phases[0].phase, "conflict");
	assert.equal(phases[0].pending.id, "first");
	assert.equal(phases[0].pending.conflictResponse.conflict, true);
	await remaining(env, queue, ["first"]);
});

test("test_offline_replay_returns_the_completed_prefix_and_retries_the_oldest_record", async (t) => {
	const env = await setup(t);
	let secondFailed = false;
	env.respond((route) => {
		if (route === "/second" && !secondFailed) {
			secondFailed = true;
			return { ok: false, error: "Temporary failure" };
		}
		return { ok: true };
	});
	const queue = await env.seed([
		{
			id: "first",
			route: "/first",
			files: [
				{
					name: "attachment",
					file: new File(["legacy attachment"], "original.txt"),
					filename: "queued.txt",
				},
			],
		},
		record("second", 2),
	]);
	assert.equal(await queue.replay(), 1);
	assert.deepEqual(
		env.sent.map(({ id }) => id),
		["first", "second"],
	);
	assert.equal(env.sent[0].data.get("offline"), "True");
	const attachment = env.sent[0].data.get("attachment");
	assert.equal(attachment.name, "queued.txt");
	assert.equal(await attachment.text(), "legacy attachment");
	assert.deepEqual(env.phases, ["replayed:first"]);
	await remaining(env, queue, ["second"]);
	assert.equal(await queue.replay(), 1);
	assert.deepEqual(
		env.sent.map(({ id }) => id),
		["first", "second", "second"],
	);
	assert.deepEqual(env.phases, ["replayed:first", "replayed:second"]);
	await remaining(env, queue, []);
});

test("test_offline_replay_retries_rebased_record_before_later_record", async (t) => {
	const env = await setup(t);
	env.respond((route, data) =>
		route === "/first" && data.get("offline-fingerprint") === "originating"
			? { ok: true, conflict: true }
			: { ok: true },
	);
	let rebasedIdentity;
	env.handle(async ({ phase, record, queue }) => {
		if (phase !== "conflict") return;
		await queue.rebaseSubmit(
			record,
			{ formData: new FormData() },
			{ fingerprint: "current" },
		);
		const persisted = (await env.storage.getOfflineMutations()).find(
			({ id }) => id === record.id,
		);
		rebasedIdentity = {
			id: persisted.id,
			created_at: persisted.created_at,
			fingerprint: persisted.fingerprint,
		};
	});
	const queue = await env.seed([
		record("first", 1, { fingerprint: "originating" }),
		record("second", 2),
	]);
	assert.equal(await queue.replay(), 2);
	assert.deepEqual(
		env.sent.map(({ id, fingerprint }) => `${id}:${fingerprint}`),
		["first:originating", "first:current", "second:fingerprint-second"],
	);
	assert.deepEqual(env.phases, [
		"conflict:first",
		"replayed:first",
		"replayed:second",
	]);
	assert.deepEqual(rebasedIdentity, {
		id: "first",
		created_at: 1,
		fingerprint: "current",
	});
	await remaining(env, queue, []);
});

test("test_offline_replay_releases_ownership_after_handler_errors", async (t) => {
	const env = await setup(t);
	env.respond(() => ({ ok: true, conflict: true }));
	env.handle(() => {
		throw new Error("Conflict handler failed");
	});
	const conflictQueue = await env.seed([
		record("conflict-first", 1),
		record("conflict-second", 2),
	]);
	await assert.rejects(conflictQueue.replay(), /Conflict handler failed/);
	assert.deepEqual(
		env.sent.map(({ id }) => id),
		["conflict-first"],
	);
	await remaining(env, conflictQueue, ["conflict-first", "conflict-second"]);
	env.respond(() => ({ ok: true }));
	env.handle(() => {});
	assert.equal(await conflictQueue.replay(), 2);
	assert.deepEqual(
		env.sent.map(({ id }) => id),
		["conflict-first", "conflict-first", "conflict-second"],
	);
	await remaining(env, conflictQueue, []);
	env.sent.length = 0;
	env.handle(({ phase, record }) => {
		if (phase === "replayed" && record.id === "replayed-first")
			throw new Error("Replayed handler failed");
	});
	const replayedQueue = await env.seed([
		record("replayed-first", 1),
		record("replayed-second", 2),
	]);
	await assert.rejects(replayedQueue.replay(), /Replayed handler failed/);
	assert.deepEqual(
		env.sent.map(({ id }) => id),
		["replayed-first"],
	);
	await remaining(env, replayedQueue, ["replayed-second"]);
	env.handle(() => {});
	assert.equal(await replayedQueue.replay(), 1);
	assert.deepEqual(
		env.sent.map(({ id }) => id),
		["replayed-first", "replayed-second"],
	);
	await remaining(env, replayedQueue, []);
});

test("test_offline_queue_recovers_persisted_mutation_and_replaces_optimistic_dom", async (t) => {
	const env = await setup(t, {
		html: '<ul><li data-key="offline:client-1">Pending title</li></ul>',
	});
	const data = new FormData();
	data.set("title", "Saved title");
	const queue = new env.OfflineQueue(env.view);
	await queue.queue({
		id: "client-1",
		action: "create",
		kind: "test",
		method: "POST",
		route: "/create",
		data,
		fingerprint: "original",
	});
	assert.equal((await env.storage.getOfflineMutations()).length, 1);
	const recovered = new env.OfflineQueue(env.view);
	await recovered.init();
	assert.equal(recovered.records.length, 1);
	env.respond(() => ({ ok: false }));
	assert.equal(await recovered.replay(), 0);
	await remaining(env, recovered, ["client-1"]);
	assert.equal(document.querySelector("li").textContent, "Pending title");
	env.respond((_route, payload) => {
		assert.equal(payload.get("title"), "Saved title");
		assert.equal(payload.get("offline"), "True");
		assert.equal(payload.get("offline-fingerprint"), "original");
		return {
			ok: true,
			html: new DOMParser().parseFromString(
				'<li data-key="server-1">Saved title</li>',
				"text/html",
			),
		};
	});
	assert.equal(await recovered.replay(), 1);
	assert.equal(document.querySelector('[data-key="offline:client-1"]'), null);
	assert.equal(
		document.querySelector('[data-key="server-1"]').textContent,
		"Saved title",
	);
	await remaining(env, recovered, []);
});

test("test_offline_home_note_replay_sends_stable_offline_id_across_retries", async (t) => {
	const env = await setup(t, {
		html: '<ul><li data-key="offline:note-local-1">Queued note</li></ul>',
	});
	const data = new FormData();
	data.set("body", "Remember milk");
	data.set("visibility", "private");
	const queue = new env.OfflineQueue(env.view);
	await queue.queue({
		id: "note-local-1",
		action: "create",
		kind: "note",
		method: "POST",
		route: "/l/activity/notes",
		data,
	});

	let attempts = 0;
	env.respond((_route, payload) => {
		attempts += 1;
		assert.equal(payload.get("offline"), "True");
		assert.equal(payload.get("offline-id"), "note-local-1");
		assert.equal(payload.get("body"), "Remember milk");
		if (attempts === 1) {
			// Server persisted the note, then the acknowledgment was lost.
			return { ok: false };
		}
		return {
			ok: true,
			html: new DOMParser().parseFromString(
				'<li data-key="server-note-1">Remember milk</li>',
				"text/html",
			),
		};
	});

	assert.equal(await queue.replay(), 0);
	await remaining(env, queue, ["note-local-1"]);
	assert.equal(await queue.replay(), 1);
	assert.equal(attempts, 2);
	assert.equal(env.sent[0].data.get("offline-id"), "note-local-1");
	assert.equal(env.sent[1].data.get("offline-id"), "note-local-1");
	assert.equal(
		document.querySelector('[data-key="offline:note-local-1"]'),
		null,
	);
	assert.equal(
		document.querySelector('[data-key="server-note-1"]').textContent,
		"Remember milk",
	);
	await remaining(env, queue, []);
});

test("test_offline_replay_shares_single_flight_promise_across_concurrent_callers", async (t) => {
	const env = await setup(t);
	const queue = new env.OfflineQueue(env.view);
	await queue.queue({
		id: "single-flight-1",
		action: "create",
		kind: "note",
		method: "POST",
		route: "/l/activity/notes",
		data: new FormData(),
	});

	let release = null;
	env.respond(
		() =>
			new Promise((resolve) => {
				release = () => resolve({ ok: true });
			}),
	);

	const first = queue.replay();
	const second = queue.replay();
	assert.equal(second, first);
	release();
	assert.equal(await first, 1);
	assert.equal(await second, 1);
	assert.equal(env.sent.length, 1);
	assert.equal(queue._replaying, false);
});

test("test_offline_replay_routes_409_conflict_and_lock_conflict_distinctly", async (t) => {
	const env = await setup(t);

	// HTTP 409 offline_fingerprint conflict dispatches "conflict" and blocks subsequent
	// mutations on the SAME entity while staying queued.
	const conflictEnvelope = {
		ok: false,
		status: 409,
		conflict: true,
		conflict_kind: "offline_fingerprint",
		entities: [{ key: "shared", fingerprint: "server-fp" }],
	};
	env.respond(() => conflictEnvelope);
	const conflictQueue = await env.seed([
		record("first", 1, { target_key: "shared" }),
		record("second", 2, { target_key: "shared" }),
	]);
	assert.equal(await conflictQueue.replay(), 0);
	assert.deepEqual(env.phases, ["conflict:first"]);
	assert.deepEqual(conflictQueue.records[0].conflictResponse, conflictEnvelope);
	assert.equal(conflictQueue.records[0].conflict_state, "conflict");
	await remaining(env, conflictQueue, ["first", "second"]);

	// HTTP 409 lock conflict blocks replay for the same entity WITHOUT dispatching "conflict".
	for (const lockEnvelope of [
		{ ok: false, status: 409, already_running: true, conflict_kind: "lock" },
		{
			ok: false,
			status: 409,
			conflict: true,
			already_running: true,
			conflict_kind: "lock",
		},
	]) {
		env.sent.length = 0;
		env.phases.length = 0;
		env.respond(() => lockEnvelope);
		const lockQueue = await env.seed([
			record("first", 1, { target_key: "shared" }),
			record("second", 2, { target_key: "shared" }),
		]);
		assert.equal(await lockQueue.replay(), 0);
		assert.deepEqual(
			env.sent.map(({ id }) => id),
			["first"],
		);
		assert.deepEqual(env.phases, []);
		assert.equal(lockQueue.records[0].conflictResponse, undefined);
		assert.equal(lockQueue.records[0].conflict_state, "locked");
		await remaining(env, lockQueue, ["first", "second"]);
	}
});

test("test_offline_queue_isolates_conflicts_and_permanent_4xx_while_preserving_retry_and_metadata", async (t) => {
	const dom = createBrowser(t, {
		formData: "native",
		url: "https://lagniappe.test/pages/page-a",
		html: `<nav data-nav="view"><span data-role="title">Pump Station A</span></nav>`,
	});
	installIndexedDB(t, dom.window);
	const owner = document.createElement("meta");
	owner.name = "offline-owner";
	owner.content = "b2-owner";
	document.head.append(owner);

	const storage = await import("../../src/script/shared/offline.ts");
	const sent = [];
	let mode = "initial";
	const send = async (route) => {
		sent.push(route);
		if (route === "/pages/page-a/form" && mode === "initial") {
			return { ok: true, conflict: true, message: "Edited by another user." };
		}
		if (route === "/pages/page-gone/form") {
			return { ok: false, status: 404, error: "Page was deleted." };
		}
		return { ok: true };
	};

	const { OfflineQueue } = await esmock.strict(
		"../../src/script/shared/offlineQueue.ts",
		{
			"../../src/script/shared/request.ts": {
				request: { post: send, put: send, delete: send },
			},
		},
	);

	const workEvents = [];
	window.addEventListener("offline-work-changed", () => {
		workEvents.push("changed");
	});

	const queue = new OfflineQueue({ online: true, components: {} });
	await queue.init();

	const formData = new FormData();
	formData.set("body", "Check pressure gauge");
	await queue.queue({
		id: "mut-conflict",
		kind: "page",
		action: "update",
		method: "PUT",
		route: "/pages/page-a/form",
		target_key: "page-a",
		created_at: 1,
		data: formData,
	});
	await queue.queue({
		id: "mut-same-entity-blocked",
		kind: "page",
		action: "update",
		method: "PUT",
		route: "/pages/page-a/form-2",
		target_key: "page-a",
		created_at: 2,
		fields: [],
	});
	await queue.queue({
		id: "mut-404",
		kind: "page",
		action: "update",
		method: "PUT",
		route: "/pages/page-gone/form",
		target_key: "page-gone",
		created_at: 3,
		fields: [],
	});
	await queue.queue({
		id: "mut-note",
		kind: "note",
		action: "create",
		method: "POST",
		route: "/l/notes",
		client_key: "offline:mut-note",
		created_at: 4,
		fields: [["body", "Independent Home note"]],
	});

	assert.equal(queue.records[0].source_url, "/pages/page-a");
	assert.equal(queue.records[0].label, "Pump Station A (update)");
	assert.equal(queue.records[3].label, "Note: Independent Home note");

	// Conflict on page-a blocks page-a's 2nd edit, flags 404 on page-gone,
	// and STILL replays the independent Home note cleanly.
	assert.equal(await queue.replay(), 1);
	assert.deepEqual(sent, [
		"/pages/page-a/form",
		"/pages/page-gone/form",
		"/l/notes",
	]);
	assert.equal(queue.conflicts.length, 2);

	const persisted = await storage.getOfflineMutations();
	const persistedConflict = persisted.find((r) => r.id === "mut-conflict");
	assert.equal(persistedConflict.conflict_state, "conflict");
	assert.equal(persistedConflict.conflict_message, "Edited by another user.");
	assert.equal(persistedConflict.conflictResponse, undefined);
	assert.ok(workEvents.length > 0);

	// retryOne clears conflict_state and replays page-a + its queued follow-up.
	mode = "resolved";
	const retried = await queue.retryOne("mut-conflict");
	assert.equal(retried, 2);
	assert.deepEqual(
		queue.records.map((r) => r.id),
		["mut-404"],
	);
	queue.destroy();
});

test("test_offline_queue_with_real_request_isolates_html_403_without_wiping_main", async (t) => {
	const dom = createBrowser(t, {
		formData: "native",
		url: "https://lagniappe.test/home",
		html: `<input id="token" value="tok"><main>Active Workspace</main>`,
	});
	installIndexedDB(t, dom.window);
	const owner = document.createElement("meta");
	owner.name = "offline-owner";
	owner.content = "real-req-owner";
	document.head.append(owner);
	const main = document.querySelector("main");

	const origFetch = globalThis.fetch;
	t.after(() => {
		globalThis.fetch = origFetch;
	});
	const seen = [];
	globalThis.fetch = async (url, init) => {
		seen.push({ url, method: init?.method });
		if (url === "/pages/forbidden") {
			return new Response("<main>Access denied HTML</main>", {
				status: 403,
				headers: {
					"Content-Type": "text/html",
					"X-Lagniappe-Error": "Error 403",
				},
			});
		}
		if (url === "/pages/payload-status") {
			return new Response(
				JSON.stringify({ status: "failed", error: "Invalid state" }),
				{
					status: 400,
					headers: { "Content-Type": "application/json" },
				},
			);
		}
		if (url === "/pages/plain-404") {
			return new Response("Not found", {
				status: 404,
				headers: { "Content-Type": "text/plain" },
			});
		}
		return new Response(JSON.stringify({ ok: true }), {
			status: 200,
			headers: { "Content-Type": "application/json" },
		});
	};

	const { OfflineQueue } = await import(
		"../../src/script/shared/offlineQueue.ts"
	);
	const queue = new OfflineQueue({ online: true, components: {} });
	await queue.init();
	await queue.queue({
		id: "m-403",
		kind: "page",
		action: "delete",
		method: "DELETE",
		route: "/pages/forbidden",
		target_key: "p-403",
		created_at: 1,
		fields: [],
	});
	await queue.queue({
		id: "m-400",
		kind: "page",
		action: "update",
		method: "PUT",
		route: "/pages/payload-status",
		target_key: "p-400",
		created_at: 2,
		fields: [],
	});
	await queue.queue({
		id: "m-404",
		kind: "note",
		action: "create",
		method: "POST",
		route: "/pages/plain-404",
		client_key: "offline:m-404",
		created_at: 3,
		fields: [],
	});
	await queue.queue({
		id: "m-ok",
		kind: "note",
		action: "create",
		method: "POST",
		route: "/pages/ok",
		client_key: "offline:m-ok",
		created_at: 4,
		fields: [],
	});

	assert.equal(await queue.replay(), 1);
	assert.equal(main.innerHTML, "Active Workspace");
	assert.deepEqual(
		queue.records.map((r) => [r.id, r.conflict_state]),
		[
			["m-403", "error"],
			["m-400", "error"],
			["m-404", "error"],
		],
	);
	assert.equal(seen.length, 4);
	queue.destroy();
});
