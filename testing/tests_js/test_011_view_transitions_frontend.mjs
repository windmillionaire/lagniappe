import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

async function setupTransitions(t) {
	createBrowser(t);
	const capturedErrors = [];
	const captureError = t.mock.fn((...args) => capturedErrors.push(args));
	const { withTransition } = await esmock.strict(
		"../../src/script/shared/transitions.ts",
		{
			"../../src/script/shared/errors.ts": {
				captureError,
			},
		},
	);
	return { capturedErrors, withTransition };
}

function installTransitionApi(t, implementation) {
	const transitionDocument = document;
	Object.defineProperty(transitionDocument, "startViewTransition", {
		configurable: true,
		value: implementation,
		writable: true,
	});
	t.after(() => {
		delete transitionDocument.startViewTransition;
	});
}

test("test_nested_transition_joins_active_batch_without_start_view_transition", async (t) => {
	const { capturedErrors, withTransition } = await setupTransitions(t);
	const events = [];
	let transitionStarts = 0;
	installTransitionApi(t, () => {
		transitionStarts += 1;
		throw new Error("startViewTransition should not be called");
	});

	const result = await withTransition(() => {
		events.push("outer-start");
		void withTransition(() => events.push("inner"));
		events.push("outer-end");
	});

	assert.equal(result, true);
	assert.equal(transitionStarts, 0);
	assert.equal(capturedErrors.length, 0);
	assert.deepEqual(events, ["outer-start", "inner", "outer-end"]);
});

test("test_transition_commits_directly_without_invoking_start_view_transition", async (t) => {
	const { withTransition } = await setupTransitions(t);
	const events = [];
	let transitionStarts = 0;
	installTransitionApi(t, () => {
		transitionStarts += 1;
	});

	let resolved = false;
	await withTransition(() => events.push("commit")).then(() => {
		resolved = true;
		events.push("resolved");
	});

	assert.equal(resolved, true);
	assert.equal(transitionStarts, 0);
	assert.deepEqual(events, ["commit", "resolved"]);
});

test("test_same_turn_commits_batch_in_single_microtask_pass", async (t) => {
	const { withTransition } = await setupTransitions(t);
	const events = [];
	let transitionStarts = 0;
	installTransitionApi(t, () => {
		transitionStarts += 1;
	});

	const results = await Promise.all([
		withTransition(() => events.push("first")),
		withTransition(() => events.push("second")),
	]);

	assert.equal(transitionStarts, 0);
	assert.deepEqual(events, ["first", "second"]);
	assert.deepEqual(results, [true, true]);
});

test("test_throwing_commit_is_isolated_within_same_batch", async (t) => {
	const { capturedErrors, withTransition } = await setupTransitions(t);
	const events = [];

	const results = await Promise.all([
		withTransition(() => {
			events.push("failing");
			throw new Error("commit boom");
		}),
		withTransition(() => {
			events.push("healthy");
		}),
	]);

	assert.deepEqual(events, ["failing", "healthy"]);
	assert.deepEqual(results, [false, true]);
	assert.equal(capturedErrors.length, 1);
});

test("test_sequential_batches_serialize_behind_async_commit", async (t) => {
	const { capturedErrors, withTransition } = await setupTransitions(t);
	const events = [];
	let releaseFirst;
	const firstGate = new Promise((resolve) => {
		releaseFirst = resolve;
	});

	const first = withTransition(
		() => {
			events.push("first-start");
			return firstGate.then(() => {
				events.push("first-end");
			});
		},
		{ label: "async-first" },
	);

	// Flush microtask so the first batch starts executing before scheduling the second batch.
	await Promise.resolve();
	const second = withTransition(() => {
		events.push("second");
	});

	await Promise.resolve();
	assert.deepEqual(events, ["first-start"]);

	releaseFirst();
	const results = await Promise.all([first, second]);

	assert.deepEqual(events, ["first-start", "first-end", "second"]);
	assert.deepEqual(results, [true, true]);
	assert.equal(capturedErrors.length, 1);
});
