import assert from "node:assert/strict";
import { test } from "node:test";
import { CoalescingRunner } from "../../src/script/shared/coalescingRunner.ts";

test("test_coalescing_runner_latest_wins_and_deduplicates_active_item", async () => {
	const seen = [];
	let releaseFirst = null;
	const runner = new CoalescingRunner(
		async (item) => {
			seen.push(item);
			if (item === "a") {
				await new Promise((resolve) => {
					releaseFirst = resolve;
				});
			}
			return `done:${item}`;
		},
		{
			equals: (left, right) => left === right,
		},
	);

	const p1 = runner.run("a");
	assert.ok(runner.active);
	assert.equal(runner.currentItem, "a");
	// Duplicate of currently active item is skipped when queue is idle.
	const pDup = runner.run("a");
	assert.equal(pDup, p1);
	// Latest-wins overwrites pending item "b" with "c".
	const p2 = runner.run("b");
	const p3 = runner.run("c");
	assert.equal(p2, p1);
	assert.equal(p3, p1);

	releaseFirst();
	const result = await p1;
	assert.equal(result, "done:c");
	assert.deepEqual(seen, ["a", "c"]);
	assert.equal(runner.active, null);
	assert.equal(runner.currentItem, null);
});

test("test_coalescing_runner_batch_drains_overlapping_items", async () => {
	const batches = [];
	let releaseFirst = null;
	const runner = new CoalescingRunner(
		async (batch) => {
			batches.push(batch);
			if (batches.length === 1) {
				await new Promise((resolve) => {
					releaseFirst = resolve;
				});
			}
		},
		{
			coalesce: (pending, incoming) => [...pending, ...incoming],
		},
	);

	const active = runner.run(["first"]);
	runner.enqueue(["second"]);
	runner.enqueue(["third"]);
	releaseFirst();
	await active;

	assert.deepEqual(batches, [["first"], ["second", "third"]]);
	assert.equal(runner.active, null);
});

test("test_coalescing_runner_error_recovery_continue_on_error_and_destroy", async () => {
	let calls = 0;
	const runner = new CoalescingRunner(async (value) => {
		calls += 1;
		if (value === "boom") throw new Error("boom");
		return value;
	});

	await assert.rejects(() => runner.run("boom"), /boom/);
	assert.equal(runner.active, null);
	// Runner recovers cleanly after an unhandled failure.
	assert.equal(await runner.run("ok"), "ok");
	assert.equal(calls, 2);

	// continueOnError drains pending items and rethrows the first error.
	const drained = [];
	let releaseFail = null;
	const draining = new CoalescingRunner(
		async (value) => {
			drained.push(value);
			if (value === "first") {
				await new Promise((resolve) => {
					releaseFail = resolve;
				});
				throw new Error("first-failed");
			}
		},
		{ continueOnError: true },
	);
	const drainPromise = draining.run("first");
	void draining.run("second");
	releaseFail();
	await assert.rejects(() => drainPromise, /first-failed/);
	assert.deepEqual(drained, ["first", "second"]);

	// destroy() drops queued work and turns future runs into no-ops.
	const executed = [];
	let releaseActive = null;
	const disposable = new CoalescingRunner(async (value) => {
		executed.push(value);
		await new Promise((resolve) => {
			releaseActive = resolve;
		});
	});
	const running = disposable.run("in-flight");
	disposable.enqueue("queued-never-runs");
	disposable.destroy();
	releaseActive();
	await running;
	assert.equal(await disposable.run("after-destroy"), undefined);
	assert.deepEqual(executed, ["in-flight"]);
});
