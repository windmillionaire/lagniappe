import assert from "node:assert/strict";
import test from "node:test";
import { createBrowser } from "../utility/js/environment.mjs";

test("test_keyed_collection_minimal_move_preserves_focus_and_sentinels", async (t) => {
	createBrowser(t, {
		html: `
			<table>
				<tbody>
					<tr data-role="empty"><td>Empty</td></tr>
					<tr lp-entity data-key="a"><td>Alpha</td></tr>
					<tr lp-entity data-key="b"><td><input value="draft"></td></tr>
					<tr data-role="sentinel"><td>Sentinel</td></tr>
					<tr lp-entity data-key="c"><td>Charlie</td></tr>
					<tr lp-load><td>Load</td></tr>
				</tbody>
			</table>
		`,
	});
	const { planKeyedDelta } = await import(
		"../../src/script/views/base/keyedCollection.ts"
	);

	const tbody = document.querySelector("tbody");
	const input = tbody.querySelector("input");
	const rowB = tbody.querySelector("tr[data-key='b']");
	const rowC = tbody.querySelector("tr[data-key='c']");
	input.focus();
	input.setSelectionRange(1, 4);

	const observer = new MutationObserver(() => {});
	observer.observe(tbody, { childList: true });
	t.after(() => observer.disconnect());

	const detached = [];
	const summaries = [];
	const policy = {
		queryRows: () => Array.from(tbody.querySelectorAll("tr[lp-entity]")),
		keyOf: (row) => row.dataset.key,
		parseRow(html) {
			const template = document.createElement("template");
			template.innerHTML = (html || "").trim();
			return template.content.querySelector("tr[lp-entity]");
		},
		bucketOf: () => tbody,
		matchesRow: (el) => el.matches("tr[lp-entity]"),
		onBeforeDetach: (rows) => detached.push(...rows.map((r) => r.dataset.key)),
		onAfterCommit: (summary) => summaries.push(summary),
	};

	const plan = planKeyedDelta(
		{
			upsert: [
				{ key: "a", html: '<tr lp-entity data-key="a"><td>Alpha 2</td></tr>' },
				{ key: "d", html: '<tr lp-entity data-key="d"><td>Delta</td></tr>' },
			],
			order: ["d", "a", "b", "c"],
		},
		policy,
	);
	assert.equal(plan.fallbackRequired, false);
	plan.commit();
	plan.commit(); // idempotent

	assert.deepEqual(
		Array.from(tbody.querySelectorAll("tr[lp-entity]"), (r) => r.dataset.key),
		["d", "a", "b", "c"],
	);
	assert.equal(tbody.querySelector("tr[data-key='b']"), rowB);
	assert.equal(tbody.querySelector("tr[data-key='c']"), rowC);
	assert.equal(document.activeElement, input);
	assert.equal(input.selectionStart, 1);
	assert.equal(input.selectionEnd, 4);
	assert.deepEqual(detached, ["a"]);
	assert.equal(summaries.length, 1);
	assert.deepEqual(
		summaries[0].added.map((r) => r.dataset.key),
		["d"],
	);
	assert.deepEqual(
		summaries[0].replaced.map((r) => r.dataset.key),
		["a"],
	);

	// Re-applying identical order performs zero DOM mutations.
	observer.takeRecords();
	const noopPlan = planKeyedDelta({ order: ["d", "a", "b", "c"] }, policy);
	noopPlan.commit();
	assert.deepEqual(observer.takeRecords(), []);
});

test("test_keyed_collection_multi_bucket_routing_and_deferred_order", async (t) => {
	createBrowser(t, {
		html: `
			<div>
				<ul id="active">
					<li data-kind="task" data-key="t1" data-completed="false" data-open="TaskForm">One</li>
					<li data-kind="task" data-key="t2" data-completed="false" data-open="false">Two</li>
				</ul>
				<ul id="completed">
					<li data-kind="task" data-key="t3" data-completed="true" data-open="false">Three</li>
				</ul>
			</div>
		`,
	});
	const { planKeyedDelta } = await import(
		"../../src/script/views/base/keyedCollection.ts"
	);

	const active = document.querySelector("#active");
	const completed = document.querySelector("#completed");
	const t1 = active.querySelector("[data-key='t1']");

	const policy = {
		queryRows: () =>
			Array.from(document.querySelectorAll("li[data-kind='task']")),
		keyOf: (row) => row.dataset.key,
		parseRow(html) {
			const template = document.createElement("template");
			template.innerHTML = (html || "").trim();
			return template.content.querySelector("li[data-kind='task']");
		},
		bucketOf: (row) => (row.dataset.completed === "true" ? completed : active),
		matchesRow: (el) => el.matches("li[data-kind='task']"),
		shouldDeferOrder: (bucket) =>
			Boolean(bucket.querySelector("[data-open]:not([data-open='false'])")),
	};

	// t2 moves to completed bucket; t4 added to active bucket; active bucket has an open task so t1 stays first.
	const plan = planKeyedDelta(
		{
			upsert: [
				{
					key: "t2",
					html: '<li data-kind="task" data-key="t2" data-completed="true" data-open="false">Two Done</li>',
				},
				{
					key: "t4",
					html: '<li data-kind="task" data-key="t4" data-completed="false" data-open="false">Four</li>',
				},
			],
			order: ["t4", "t1", "t2", "t3"],
		},
		policy,
	);
	assert.equal(plan.fallbackRequired, false);
	plan.commit();

	// Active bucket preserved t1 first because order is deferred while t1 is open.
	assert.deepEqual(
		Array.from(active.querySelectorAll("li"), (r) => r.dataset.key),
		["t1", "t4"],
	);
	assert.equal(active.firstElementChild, t1);
	// Completed bucket is not deferred, so t2 moves ahead of t3 per delta.order.
	assert.deepEqual(
		Array.from(completed.querySelectorAll("li"), (r) => r.dataset.key),
		["t2", "t3"],
	);
});

test("test_keyed_collection_protected_rows_and_unknown_key_preflight_fallback", async (t) => {
	createBrowser(t, {
		html: `
			<ul id="list">
				<li data-key="dirty">Local draft</li>
				<li data-key="clean">Clean row</li>
			</ul>
		`,
	});
	const { planKeyedDelta } = await import(
		"../../src/script/views/base/keyedCollection.ts"
	);

	const list = document.querySelector("#list");
	const dirty = list.querySelector("[data-key='dirty']");
	let emptyReported = null;
	let detachCalls = 0;

	const policy = {
		queryRows: () => Array.from(list.querySelectorAll("li[data-key]")),
		keyOf: (row) => row.dataset.key,
		parseRow(html) {
			const template = document.createElement("template");
			template.innerHTML = (html || "").trim();
			return template.content.querySelector("li[data-key]");
		},
		bucketOf: () => list,
		matchesRow: (el) => el.matches("li[data-key]"),
		canRemove: (row) => row !== dirty,
		canReplace: (row) => row !== dirty,
		onBeforeDetach: () => {
			detachCalls += 1;
		},
		onEmpty: (isEmpty) => {
			emptyReported = isEmpty;
		},
	};

	// 1. Unknown key triggers pre-flight fallback with zero DOM writes or hooks.
	const fallback = planKeyedDelta(
		{
			remove: ["clean"],
			order: ["dirty", "unknown-from-other-client"],
		},
		policy,
	);
	assert.equal(fallback.fallbackRequired, true);
	assert.equal(fallback.commit, null);
	assert.equal(detachCalls, 0);
	assert.equal(list.querySelectorAll("li").length, 2);

	// 2. Protected row is retained on remove/replace and prevents false empty state.
	const kept = planKeyedDelta(
		{
			remove: ["dirty", "clean"],
			order: [],
		},
		policy,
	);
	assert.equal(kept.fallbackRequired, false);
	kept.commit();
	assert.equal(list.querySelector("[data-key='dirty']"), dirty);
	assert.equal(list.querySelector("[data-key='clean']"), null);
	assert.equal(emptyReported, false);
});

test("test_prepare_keyed_delta_discards_prepared_payloads_when_stale_or_discarded", async (t) => {
	createBrowser(t, {
		html: `
			<ul id="list">
				<li data-key="a">Old A</li>
			</ul>
		`,
	});
	const { prepareKeyedDelta } = await import(
		"../../src/script/views/base/keyedCollection.ts"
	);

	const list = document.querySelector("#list");
	const discarded = [];
	let stale = false;
	let resolvePrep;

	const policy = {
		queryRows: () => Array.from(list.querySelectorAll("li[data-key]")),
		keyOf: (row) => row.dataset.key,
		parseRow(html) {
			const template = document.createElement("template");
			template.innerHTML = (html || "").trim();
			return template.content.querySelector("li[data-key]");
		},
		bucketOf: () => list,
		matchesRow: (el) => el.matches("li[data-key]"),
		async prepareSwap(_current, incoming) {
			await new Promise((resolve) => {
				resolvePrep = resolve;
			});
			return { id: `swap:${incoming.dataset.key}` };
		},
		discardPrepared: (payload) => discarded.push(payload.id),
	};

	// Case 1: becomes stale while awaiting prepareSwap.
	const pending = prepareKeyedDelta(
		{ upsert: [{ key: "a", html: '<li data-key="a">New A</li>' }] },
		policy,
		{ isStale: () => stale },
	);
	stale = true;
	resolvePrep();
	const result1 = await pending;
	assert.equal(result1.cancelled, true);
	assert.deepEqual(discarded, ["swap:a"]);
	result1.commit();
	assert.equal(list.querySelector("[data-key='a']").textContent, "Old A");

	// Case 2: explicitly discarded before commit.
	stale = false;
	const pending2 = prepareKeyedDelta(
		{ upsert: [{ key: "a", html: '<li data-key="a">New A 2</li>' }] },
		policy,
		{ isStale: () => stale },
	);
	resolvePrep();
	const result2 = await pending2;
	assert.equal(result2.fallbackRequired, false);
	result2.discard();
	assert.deepEqual(discarded, ["swap:a", "swap:a"]);
	result2.commit(); // no-op after discard
	assert.equal(list.querySelector("[data-key='a']").textContent, "Old A");
});

test("test_diff_rows_to_delta_skips_matching_fingerprints_and_supports_prefetch_order", async (t) => {
	createBrowser(t);
	const { diffRowsToDelta } = await import(
		"../../src/script/views/base/keyedCollection.ts"
	);

	const makeRow = (key, fp) => {
		const el = document.createElement("tr");
		el.dataset.key = key;
		if (fp) el.dataset.fingerprint = fp;
		return el;
	};

	const existing = [
		makeRow("a", "fp1"),
		makeRow("b", "fp2"),
		makeRow("c", "fp3"),
	];
	const incoming = [
		makeRow("b", "fp2"),
		makeRow("a", "fp1-changed"),
		makeRow("d", "fp4"),
	];

	const fullDelta = diffRowsToDelta(existing, incoming, {
		keyOf: (r) => r.dataset.key,
		fingerprintOf: (r) => r.dataset.fingerprint,
		pruneMissing: true,
	});
	assert.deepEqual(
		fullDelta.upsert.map((u) => u.key),
		["a", "d"],
	);
	assert.deepEqual(fullDelta.remove, ["c"]);
	assert.deepEqual(fullDelta.order, ["b", "a", "d"]);

	const prefetchedDelta = diffRowsToDelta(existing, incoming, {
		keyOf: (r) => r.dataset.key,
		fingerprintOf: (r) => r.dataset.fingerprint,
		pruneMissing: false,
		preserveExistingOrder: true,
	});
	assert.deepEqual(prefetchedDelta.remove, []);
	assert.deepEqual(prefetchedDelta.order, ["d", "a", "b", "c"]);
});
