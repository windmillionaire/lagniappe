import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

class EntityBoundary {
	async reconcilePollingSubscriptions() {}
}

test("test_base_list_flashes_every_new_row", async (t) => {
	createBrowser(t, { html: "<ul></ul>" });
	const { BaseList } = await import(
		"../../src/script/elements/base/baseList.ts"
	);
	const target = document.querySelector("ul");
	const flashed = [];
	const list = new BaseList({
		target,
		component: {},
		name: "List",
		view: { addFlash: (row) => flashed.push(row.dataset.key) },
	});
	const html = new DOMParser().parseFromString(
		'<ul><li data-key="first"></li><li data-key="second"></li></ul>',
		"text/html",
	);
	list.created({ html });
	list.postreconcile();
	assert.deepEqual(
		[...target.children].map((row) => row.dataset.key),
		["first", "second"],
	);
	assert.deepEqual(flashed, ["first", "second"]);
});

test("test_user_mode_switch_loads_all_pages_and_preserves_current_mode_on_failure", async (t) => {
	createBrowser(t, {
		html: `<main data-user-mode="regular">
		<h1 data-role="title">User Index</h1>
		<button data-role="public-users-toggle" data-route-public="/users/rows?mode=public" data-route-regular="/users/rows"></button>
		<div id="table"><table><tbody data-widget="IndexTable"><tr data-key="original"><td>Original</td></tr></tbody></table></div>
	</main>`,
	});
	const root = document.querySelector("main");
	const button = root.querySelector("button");
	const original = root.querySelector("tbody");
	let failContinuation = true;
	const requests = [];
	const { default: Users } = await esmock.strict(
		"../../src/script/views/user.ts",
		{
			"../../src/script/views/base/index.ts": { default: class {} },
			"../../src/script/shared/transitions.ts": {
				withTransition: async (commit) => commit(),
			},
			"../../src/script/shared/request.ts": {
				request: {
					async get(route) {
						requests.push(route);
						assert.equal(button.disabled, true);
						assert.equal(root.dataset.userMode, "regular");
						assert.equal(root.querySelector("tbody"), original);
						if (route.includes("cursor=") && failContinuation)
							return { ok: false };
						const rows = route.includes("cursor=")
							? '<tr data-key="second"><td>Second</td></tr>'
							: '<tr data-key="first"><td>First</td></tr><tr lp-load data-route="/users/rows?mode=public&cursor=next"></tr>';
						return {
							ok: true,
							html: new DOMParser().parseFromString(
								`<table><tbody data-widget="IndexTable">${rows}</tbody></table>`,
								"text/html",
							),
						};
					},
				},
			},
		},
	);
	const { IndexTable } = await import(
		"../../src/script/widgets/tables/indexTable.ts"
	);
	const users = new Users();
	const table = {
		elt: root.querySelector("#table"),
		widgets: {},
		render() {},
	};
	table.widgets.IndexTable = new IndexTable({
		name: "IndexTable",
		target: original,
		component: table,
		view: { elt: root, addFlash() {} },
		visible: true,
	});
	Object.assign(users, {
		elt: root,
		getComponent: () => table,
		successfulResponse: (response) => response.ok,
	});
	await users._loadUserMode("public", button);
	assert.equal(root.querySelector("tbody"), original);
	assert.equal(root.dataset.userMode, "regular");
	assert.equal(button.disabled, false);

	failContinuation = false;
	await users._loadUserMode("public", button);
	assert.equal(
		root.querySelector("tbody"),
		original,
		"Mode switch replaces rows in place without detaching IndexTable tbody",
	);
	assert.deepEqual(requests, [
		"/users/rows?mode=public",
		"/users/rows?mode=public&cursor=next",
		"/users/rows?mode=public",
		"/users/rows?mode=public&cursor=next",
	]);
	assert.equal(root.dataset.userMode, "public");
	assert.equal(root.querySelector("h1").textContent, "Public User Index");
	assert.equal(button.disabled, false);
	assert.deepEqual(
		[...root.querySelectorAll("tr")].map((row) => row.dataset.key),
		["first", "second"],
	);
	assert.equal(root.querySelector("[lp-load]"), null);
	assert.equal(table.widgets.IndexTable.loaded, true);
	assert.equal(table.widgets.IndexTable.route, "/users/rows?mode=public");
});

async function loadPage() {
	return (
		await esmock.strict("../../src/script/views/page.ts", {
			"../../src/script/shared/icons.ts": { setIcon() {} },
			"../../src/script/shared/transitions.ts": {
				withTransition: async (callback) => callback(),
			},
			"../../src/script/views/base/entity.ts": { default: EntityBoundary },
		})
	).default;
}

test("test_page_task_collection_watches_task_form_changes", async () => {
	const Page = await loadPage();
	const page = new Page();
	const list = { name: "PageTaskList", loaded: false };
	const component = { widgets: { list } };
	let subscription;
	let subscriptions = 0;
	let refreshes = 0;
	let unsubscriptions = 0;
	Object.assign(page, {
		key: "page-key",
		elt: { dataset: { collectionRevision: "known-tasks" } },
		components: { tasks: component },
		PollingCoordinator: {
			subscribe(descriptor, options) {
				subscriptions += 1;
				subscription = { descriptor, options };
				return () => {
					unsubscriptions += 1;
				};
			},
		},
		async _refreshCollectionComponents(components) {
			assert.deepEqual(components, [component]);
			refreshes += 1;
		},
	});
	await page.reconcilePollingSubscriptions();
	assert.equal(subscriptions, 0);
	list.loaded = true;
	await page.reconcilePollingSubscriptions();
	await page.reconcilePollingSubscriptions();
	assert.equal(subscriptions, 1);
	assert.equal(subscription.descriptor.channel, "tasks");
	assert.equal(subscription.descriptor.revision, "known-tasks");
	assert.equal(subscription.options.mode, "periodic");
	await subscription.options.onResult({ status: "unchanged" });
	await subscription.options.onResult({ status: "changed" });
	assert.equal(refreshes, 1);
	list.loaded = false;
	await page.reconcilePollingSubscriptions();
	assert.equal(unsubscriptions, 1);
});

test("test_page_task_subscription_survives_list_loading_before_polling_service", async (t) => {
	createBrowser(t);
	const Page = await loadPage();
	for (const listFirst of [true, false]) {
		const descriptors = [];
		const reconciliations = [];
		class PollingCoordinator {
			init() {
				return this;
			}
			subscribe(descriptor) {
				descriptors.push(descriptor);
				return () => {};
			}
		}
		const { ensurePollingCoordinator } = await esmock.p(
			"../../src/script/views/base/services.ts",
			{
				"../../src/script/views/base/shell.ts": {
					markPerformance() {},
					whenIdle: async () => {},
				},
				"../../src/script/shared/polling.ts": { PollingCoordinator },
			},
		);
		const page = new Page();
		const list = { name: "PageTaskList", loaded: listFirst };
		Object.assign(page, {
			key: "page-key",
			elt: { dataset: {} },
			components: { tasks: { widgets: { list } } },
			_initPollingSubscription() {},
			schedulePollingReconciliation() {
				const pending = this.reconcilePollingSubscriptions();
				reconciliations.push(pending);
				return new Promise(() => {});
			},
		});
		if (listFirst) await page.reconcilePollingSubscriptions();
		const first = ensurePollingCoordinator(page);
		const second = ensurePollingCoordinator(page);
		assert.equal(await first, await second);
		if (!listFirst) {
			list.loaded = true;
			page.schedulePollingReconciliation();
		}
		await Promise.all(reconciliations);
		await ensurePollingCoordinator(page);
		assert.deepEqual(
			descriptors.map(({ id }) => id),
			["page:tasks:page-key"],
		);
	}
});

test("test_collection_manifests_include_hash_and_fingerprint", async () => {
	class Base {}
	const [{ IndexTable }, { PageTaskList }] = await Promise.all([
		esmock.strict("../../src/script/widgets/tables/indexTable.ts", {
			"../../src/script/elements/base/baseTable.ts": { BaseTable: Base },
		}),
		esmock.strict("../../src/script/widgets/pageTaskList.ts", {
			"../../src/script/elements/base/baseList.ts": { BaseList: Base },
			"../../src/script/shared/transitions.ts": {
				withTransition: async (callback) => callback(),
			},
		}),
	]);
	for (const [Owner, name] of [
		[IndexTable, "IndexTable"],
		[PageTaskList, "PageTaskList"],
	]) {
		const widget = Object.create(Owner.prototype);
		Object.assign(widget, {
			component: { name: name === "IndexTable" ? "table" : "tasks" },
			view: { key: "page", elt: { dataset: {} } },
			target: {
				hasAttribute: () => true,
				querySelectorAll: () => [
					{
						dataset: {
							key: "entity",
							hash: "hash",
							fingerprint: "revision",
							modified: "timestamp",
						},
					},
				],
			},
		});
		assert.deepEqual(widget.refreshDescriptor().rows, [
			{ key: "entity", hash: "hash", fingerprint: "revision" },
		]);
	}
});

test("test_index_table_row_updates_rebuild_active_sort", async (t) => {
	createBrowser(t);
	class BaseTable {}
	const { IndexTable } = await esmock.strict(
		"../../src/script/widgets/tables/indexTable.ts",
		{ "../../src/script/elements/base/baseTable.ts": { BaseTable } },
	);
	const row = (key, modified) => {
		const element = document.createElement("tr");
		element.dataset.key = key;
		element.dataset.modified = modified;
		element.setAttribute("lp-entity", "");
		return element;
	};
	const makeTable = (rows) => {
		const target = document.createElement("tbody");
		target.setAttribute("loaded", "");
		target.append(...rows);
		const table = Object.create(IndexTable.prototype);
		let refreshCalls = 0;
		const rowCommitted = new Set();
		const component = {
			onRowsCommitted(cb) {
				rowCommitted.add(cb);
				return () => rowCommitted.delete(cb);
			},
			emitRowsCommitted(detail) {
				for (const cb of rowCommitted) cb(detail);
			},
		};
		component.onRowsCommitted(() => {
			refreshCalls += 1;
			[...target.querySelectorAll("tr[lp-entity]")]
				.sort((a, b) => Number(b.dataset.modified) - Number(a.dataset.modified))
				.forEach((item) => {
					target.append(item);
				});
		});
		Object.assign(table, {
			target,
			loaded: true,
			_created: [],
			_updated: [],
			view: { mobile: false, addFlash() {} },
			component,
			setEmptyRowVisibility() {},
		});
		return { table, target, refreshCalls: () => refreshCalls };
	};
	const refreshed = makeTable([row("older", "1")]);
	const html = document.createElement("tbody");
	html.append(row("older", "1"), row("newest", "2"));
	await refreshed.table.refresh({ html });
	assert.equal(refreshed.refreshCalls(), 1);
	assert.deepEqual(
		[...refreshed.target.children].map((item) => item.dataset.key),
		["newest", "older"],
	);
	const reconciled = makeTable([row("older", "1")]);
	reconciled.table._created = [row("newest", "2")];
	await reconciled.table.postreconcile();
	assert.equal(reconciled.refreshCalls(), 1);
	assert.deepEqual(
		[...reconciled.target.children].map((item) => item.dataset.key),
		["newest", "older"],
	);
});

async function deltaTable(t, html) {
	createBrowser(t, { html: `<table><tbody>${html}</tbody></table>` });
	class BaseTable {}
	const { IndexTable } = await esmock.strict(
		"../../src/script/widgets/tables/indexTable.ts",
		{ "../../src/script/elements/base/baseTable.ts": { BaseTable } },
	);
	const target = document.querySelector("tbody");
	const released = [];
	const flashed = [];
	const beforeDetach = new Set();
	const rowsCommitted = new Set();
	const component = {
		widgets: {},
		onBeforeRowsDetach(cb) {
			beforeDetach.add(cb);
			return () => beforeDetach.delete(cb);
		},
		emitBeforeRowsDetach(rows) {
			const filtered = rows.filter(Boolean);
			for (const cb of beforeDetach) cb(filtered);
		},
		onRowsCommitted(cb) {
			rowsCommitted.add(cb);
			return () => rowsCommitted.delete(cb);
		},
		emitRowsCommitted(detail) {
			for (const cb of rowsCommitted) cb(detail);
		},
	};
	component.onBeforeRowsDetach((rows) => released.push(...rows));
	const table = Object.create(IndexTable.prototype);
	Object.assign(table, {
		target,
		view: { mobile: false, addFlash: (row) => flashed.push(row) },
		component,
	});
	return { table, target, released, flashed, component };
}

test("test_index_delta_preserves_unchanged_rows_and_focus", async (t) => {
	const { table, target, released } = await deltaTable(
		t,
		`
		<tr data-role="empty"><td>Empty</td></tr>
		<tr lp-entity data-key="a"><td>Before</td></tr>
		<tr lp-entity data-key="b"><td><input value="unsaved"></td></tr>
		<tr data-role="sentinel"><td></td></tr>
		<tr lp-entity data-key="c" hidden><td>Filtered</td></tr>
		<tr lp-load><td></td></tr>
	`,
	);
	const before = [...target.children];
	const input = target.querySelector("input");
	input.focus();
	input.setSelectionRange(2, 4);
	const observer = new MutationObserver(() => {});
	observer.observe(target, { childList: true });
	t.after(() => observer.disconnect());
	table.refreshDelta({
		upsert: [
			{ key: "a", html: '<tr lp-entity data-key="a"><td>After</td></tr>' },
		],
		order: ["a", "b", "c"],
	});
	assert.equal(target.querySelector('[data-key="a"]').textContent, "After");
	assert.deepEqual(released, [before[1]]);
	assert.deepEqual([...target.children].slice(2), before.slice(2));
	assert.equal(document.activeElement, input);
	assert.equal(input.value, "unsaved");
	assert.equal(input.selectionStart, 2);
	assert.equal(input.selectionEnd, 4);
	const changes = observer.takeRecords();
	assert.deepEqual(
		changes.flatMap((entry) => [...entry.removedNodes]),
		[before[1]],
	);
	assert.equal(changes.flatMap((entry) => [...entry.addedNodes]).length, 1);
	assert.equal(target.querySelector('[data-key="c"]').hidden, true);
	table.refreshDelta({ order: ["a", "b", "c"] });
	assert.deepEqual(
		observer.takeRecords(),
		[],
		"An unchanged order must not detach rows",
	);
});

test("test_index_delta_flashes_each_new_row", async (t) => {
	const { table, flashed } = await deltaTable(t, "");
	table.refreshDelta({
		upsert: [
			{ key: "a", html: '<tr lp-entity data-key="a"><td>Alpha</td></tr>' },
			{ key: "b", html: '<tr lp-entity data-key="b"><td>Bravo</td></tr>' },
		],
		order: ["a", "b"],
	});
	assert.deepEqual(
		flashed.map((row) => row.dataset.key),
		["a", "b"],
	);
});

test("test_index_delta_reorders_adds_removes_and_restores_sort", async (t) => {
	const { table, target, released, flashed } = await deltaTable(
		t,
		`
		<tr lp-entity data-key="a"><td>Alpha</td></tr>
		<tr lp-entity data-key="b"><td>Bravo</td></tr>
		<tr lp-entity data-key="c"><td>Charlie</td></tr>
	`,
	);
	const [a, b, c] = target.children;
	const keys = () =>
		[...target.querySelectorAll("tr[lp-entity]")].map((row) => row.dataset.key);
	table.refreshDelta({ order: ["c", "a", "b"] });
	assert.deepEqual(keys(), ["c", "a", "b"]);
	assert.deepEqual([...target.children], [c, a, b]);
	table.refreshDelta({
		remove: ["a"],
		upsert: [
			{ key: "d", html: '<tr lp-entity data-key="d"><td>Delta</td></tr>' },
			{
				key: "b",
				html: '<tr lp-entity data-key="b"><td>Bravo updated</td></tr>',
			},
		],
		order: ["c", "d", "b"],
	});
	assert.deepEqual(keys(), ["c", "d", "b"]);
	assert.equal(target.firstElementChild, c);
	assert.deepEqual(released.filter(Boolean), [a, b]);
	assert.deepEqual(
		flashed.map((row) => row.dataset.key),
		["d"],
	);
	let refreshed = 0;
	const unsubscribeSort = table.component.onRowsCommitted(() => {
		refreshed += 1;
		assert.deepEqual(keys(), ["d", "c", "b"]);
		target.prepend(target.querySelector('[data-key="b"]'));
	});
	table.refreshDelta({ order: ["d", "c", "b"] });
	assert.equal(refreshed, 1);
	assert.deepEqual(
		keys(),
		["b", "d", "c"],
		"Active sorting still owns final order",
	);
	unsubscribeSort();
	table.refreshDelta({
		remove: ["b", "c", "d"],
		order: [],
		empty: '<tr data-role="empty"><td>No pages</td></tr>',
	});
	assert.deepEqual(keys(), []);
	const empty = target.querySelector('[data-role="empty"]');
	assert.equal(empty.dataset.visible, "true");
	table.refreshDelta({
		upsert: [
			{ key: "e", html: '<tr lp-entity data-key="e"><td>Echo</td></tr>' },
		],
		order: ["e"],
	});
	assert.deepEqual(keys(), ["e"]);
	assert.equal(empty.dataset.visible, "false");
	assert.equal(
		table.refreshDelta({ order: ["missing"] }),
		false,
		"Unknown delta.order keys trigger graceful fallback without mutating DOM",
	);
	assert.equal(await table.prepareRefreshDelta({ order: ["missing"] }), null);
	assert.deepEqual(keys(), ["e"]);
});

test("test_core_refresh_batches_supported_widgets_and_falls_back_per_target", async (t) => {
	createBrowser(t);
	const events = [];
	let refreshInvalidates = false;
	let refreshUnchanged = false;
	const browserWindow = {
		location: {
			search: "",
			reload() {
				events.push({ type: "reload" });
			},
		},
		matchMedia: () => ({ addEventListener() {}, matches: false }),
	};
	globalThis.window = browserWindow;
	const request = {
		async post(url, payload) {
			events.push({ type: "request", url, payload });
			if (refreshInvalidates) return { ok: true, reload: true };
			if (refreshUnchanged) {
				return { ok: true, fingerprint: "fresh-root", targets: [] };
			}
			return {
				ok: true,
				fingerprint: "fresh-root",
				authorization: "new-auth",
				collection_revision: "tasks-after",
				targets: payload.targets.map((target, index) => ({
					id: target.id,
					fallback: index === 1,
					upsert: [],
					remove: [],
					order: [],
				})),
			};
		},
	};
	const { reconcileChange, refreshCollectionComponents } = await esmock.strict(
		"../../src/script/views/base/reconciliation.ts",
		{
			"../../src/script/shared/errors.ts": {
				captureError(error) {
					throw error;
				},
			},
			"../../src/script/shared/request.ts": { request },
			"../../src/script/shared/storage.ts": {
				clearRecentSearchResults() {},
			},
		},
	);
	const root = document.createElement("main");
	Object.assign(root.dataset, {
		kind: "task",
		index: "tasks",
		fingerprint: "initial-root",
		authorization: "old-auth",
		collectionRevision: "tasks-before",
	});
	document.body.append(root);
	const view = {
		_pendingChanges: [],
		_reconcilePromise: null,
		components: {},
		elt: root,
		hash: "tasks",
		key: null,
		_applyStarState() {},
		async afterReconcileChange() {},
		ensureEditWatcher() {
			return Promise.resolve(this.EditWatcher);
		},
		getComponent() {
			return null;
		},
		resolveTarget(spec) {
			if (!spec) return null;
			const [componentId, widgetName = ""] = spec.split(":");
			const component = this.getComponent(document.getElementById(componentId));
			return component ? { component, componentId, widgetName } : null;
		},
		async refresh() {
			return refreshCollectionComponents(this, Object.values(this.components));
		},
		async refreshCollections() {
			return this.refresh();
		},
		async refreshSupplementalCollections() {},
		reconcileChange(change) {
			return reconcileChange(this, change);
		},
	};
	const deltaWidget = {
		refreshScope: "collection",
		refreshDescriptor: () => ({
			rows: [{ key: "a", hash: "a", fingerprint: "old" }],
		}),
		async refreshDelta() {
			events.push({ type: "delta" });
		},
		async refresh() {
			events.push({ type: "legacy-delta" });
		},
	};
	const fallbackWidget = {
		refreshScope: "collection",
		refreshDescriptor: () => ({ rows: [] }),
		async refreshDelta() {
			events.push({ type: "unexpected-delta" });
		},
		async refresh() {
			events.push({ type: "legacy-fallback" });
		},
	};
	const unsupportedWidget = {
		async refresh() {
			events.push({ type: "legacy-unsupported" });
		},
	};
	const component = (name, widgets) => ({
		name,
		widgets,
		async refreshCollections(skip) {
			for (const widget of Object.values(widgets)) {
				if (widget.refreshScope === "collection" && !skip.has(widget)) {
					await widget.refresh?.();
				}
			}
		},
	});
	view.components = {
		table: component("table", { deltaWidget, unsupportedWidget }),
		tasks: component("tasks", { fallbackWidget }),
	};
	view.Notifications = {
		async refresh() {
			events.push({ type: "notifications" });
		},
	};

	await view.refresh();
	const requests = events.filter(({ type }) => type === "request");
	assert.equal(requests.length, 1);
	assert.equal(requests[0].url, "/l/refresh");
	assert.equal(requests[0].payload.targets.length, 2);
	assert.deepEqual(
		requests[0].payload.targets.map(({ id }) => id),
		["table", "tasks"],
	);
	assert.deepEqual(requests[0].payload.view, {
		key: null,
		hash: "tasks",
		index: "tasks",
		mode: null,
		fingerprint: "initial-root",
		authorization: "old-auth",
		collection_revision: "tasks-before",
	});
	assert.equal(root.dataset.authorization, "new-auth");
	assert.equal(root.dataset.collectionRevision, "tasks-after");
	const types = events.map(({ type }) => type);
	assert.equal(types.includes("delta"), true);
	assert.equal(types.includes("legacy-fallback"), true);
	for (const unexpected of [
		"notifications",
		"legacy-delta",
		"unexpected-delta",
		"legacy-unsupported",
	]) {
		assert.equal(types.includes(unexpected), false);
	}
	assert.equal(root.dataset.fingerprint, "fresh-root");

	refreshUnchanged = true;
	const unchangedStart = events.length;
	await view.refresh();
	const unchangedTypes = events.slice(unchangedStart).map(({ type }) => type);
	for (const unexpected of [
		"delta",
		"legacy-delta",
		"legacy-fallback",
		"legacy-unsupported",
	]) {
		assert.equal(unchangedTypes.includes(unexpected), false);
	}
	refreshUnchanged = false;
	refreshInvalidates = true;
	await view.refresh();
	assert.equal(events.at(-1)?.type, "reload");

	const collectionTarget = document.createElement("div");
	collectionTarget.dataset.widget = "ModelTaskList";
	const mountedEntity = document.createElement("article");
	mountedEntity.setAttribute("lp-entity", "");
	mountedEntity.dataset.key = "model-task-a";
	mountedEntity._lp_component = {
		destroy() {
			events.push({ type: "destroy-mounted" });
		},
	};
	collectionTarget.append(mountedEntity);
	root.append(collectionTarget);
	const originalRemove = mountedEntity.remove.bind(mountedEntity);
	mountedEntity.remove = () => {
		events.push({ type: "remove-mounted" });
		originalRemove();
	};
	const collectionComponent = {
		async loadWidget(name) {
			events.push({ type: "load-mounted", name });
			return { refreshScope: "collection" };
		},
	};
	view.getComponent = (target) =>
		target === collectionTarget ? collectionComponent : null;
	view.EditWatcher = {
		async invalidate(keys) {
			events.push({ type: "invalidate", keys });
		},
		enqueue(keys) {
			events.push({ type: "enqueue-invalidation", keys });
		},
	};
	view.refreshCollections = async (_navigation, options = {}) => {
		options.beforeCommit?.();
		events.push({ type: "refresh-mounted" });
	};
	refreshInvalidates = false;
	const reconcileStart = events.length;
	await view.reconcileChange({ type: "delete", key: "model-task-a" });
	const reconcileEvents = events.slice(reconcileStart);
	assert.deepEqual(
		reconcileEvents.slice(0, 4).map(({ type }) => type),
		["load-mounted", "destroy-mounted", "remove-mounted", "refresh-mounted"],
	);
	assert.equal(
		reconcileEvents.some(({ type }) => type === "invalidate"),
		false,
	);

	const destinationElement = document.createElement("div");
	destinationElement.id = "task-a";
	document.body.append(destinationElement);
	const destinationComponent = {
		async loadWidget(name) {
			events.push({ type: "load-destination", name });
			return { key: "task-key-a" };
		},
	};
	view.getComponent = (target) =>
		target === destinationElement ? destinationComponent : null;
	const destinationStart = events.length;
	await view.reconcileChange({
		type: "deferred-complete",
		key: "page-key-a",
		destination: "task-a:TaskForm",
	});
	const destinationEvents = events.slice(destinationStart);
	assert.equal(destinationEvents[0]?.type, "load-destination");
	assert.equal(destinationEvents[0]?.name, "TaskForm");
	assert.deepEqual(
		destinationEvents.find(({ type }) => type === "invalidate")?.keys,
		["page-key-a", "task-key-a"],
	);

	view.PollingCoordinator = { activePoll: Promise.resolve([]) };
	const reentrantStart = events.length;
	await view.reconcileChange({ type: "entity-poll", key: "page-key-a" });
	const reentrantEvents = events.slice(reentrantStart);
	assert.equal(
		reentrantEvents.some(({ type }) =>
			["enqueue-invalidation", "invalidate"].includes(type),
		),
		false,
	);
	assert.equal(
		reentrantEvents.some(({ type }) => type === "refresh-mounted"),
		true,
	);
});

test("test_filter_bar_loads_with_loader_route_attribute_and_exposes_route_getter", async (t) => {
	createBrowser(t, {
		html: `<div id="filter-bar" lp-component data-default="FilterBar">
			<div data-widget="FilterBar" data-key="proj-1" data-kind="task">
				<div data-role="saved-anchor">
					<button type="button" data-role="saved-trigger"></button>
					<div data-role="saved-popover"></div>
				</div>
				<div data-role="add-anchor">
					<button type="button" data-role="add-trigger"></button>
					<div data-role="add-popover"></div>
				</div>
				<div data-role="chips"></div>
				<div data-role="bar-actions">
					<span data-role="match-status"></span>
					<button type="button" data-role="clear-filters"></button>
				</div>
			</div>
		</div>`,
	});
	const { loadWidget } = await import("../../src/script/widgets/loader.ts");
	const elt = document.querySelector("#filter-bar");
	const component = {
		elt,
		key: "proj-1",
		kind: "task",
		readonly: false,
		view: {
			key: "proj-1",
			elt: document.body,
			components: [],
			successfulResponse: (response) => Boolean(response?.ok),
		},
	};
	const widget = await loadWidget(component, "FilterBar");
	assert.equal(widget.refreshScope, "collection");
	assert.equal(widget.route, null);
});

async function setupFilterBar(t, request) {
	createBrowser(t, {
		url: "https://lagniappe.test/projects/proj-1",
		html: `<div id="filter-bar" lp-component data-default="FilterBar">
			<div data-widget="FilterBar" data-key="proj-1" data-kind="task">
				<div data-role="saved-anchor">
					<button type="button" data-role="saved-trigger"></button>
					<div data-role="saved-popover"></div>
				</div>
				<div data-role="add-anchor">
					<button type="button" data-role="add-trigger"></button>
					<div data-role="add-popover"></div>
				</div>
				<div data-role="chips"></div>
				<div data-role="bar-actions">
					<span data-role="match-status"></span>
					<button type="button" data-role="ask-ai-filter"></button>
					<button type="button" data-role="save-filter">Save filter</button>
					<button type="button" data-role="clear-filters"></button>
				</div>
			</div>
		</div>`,
	});
	const { FilterBar } = await esmock.strict(
		"../../src/script/widgets/filterBar.ts",
		{ "../../src/script/shared/index.ts": { request } },
	);
	const target = document.querySelector("[data-widget='FilterBar']");
	const widget = new FilterBar({
		target,
		component: {},
		key: "proj-1",
		kind: "task",
		view: {
			elt: document.body,
			components: {},
			successfulResponse: (response) => Boolean(response?.ok),
		},
	});
	widget.init();
	return widget;
}

const openCondition = {
	badge: '<span class="badge">Status: Open</span>',
	definition: { field: "status", value: "open" },
};
const urgentCondition = {
	badge: '<span class="badge">Priority: Urgent</span>',
	definition: { field: "priority", value: "urgent" },
};

test("test_filter_bar_only_marks_the_submitted_conditions_saved", async (t) => {
	const pending = Promise.withResolvers();
	const submitted = [];
	const widget = await setupFilterBar(t, {
		post: (_url, data) => {
			submitted.push(JSON.parse(data.get("contract")).conditions);
			return pending.promise;
		},
	});
	const askAiBtn = widget.barActions.querySelector(
		"[data-role='ask-ai-filter']",
	);
	const original = [openCondition, urgentCondition];
	await widget.applyConditions(original);
	const saving = widget.saveCurrentFilter();
	assert.deepEqual(submitted, [original.map((c) => c.definition)]);
	widget.chipsContainer.querySelector('[aria-label="Remove filter"]').click();
	pending.resolve({
		ok: true,
		filter: {
			key: "flt-open-urgent",
			name: "Open Urgent",
			conditions: original,
		},
	});
	await saving;

	assert.equal(widget._activeSavedKey, null);
	assert.equal(new URLSearchParams(window.location.search).get("filter"), null);
	assert.notEqual(askAiBtn.dataset.askAiScopeKey, "flt-open-urgent");
	assert.equal(widget.saveButton.textContent, "Save filter");
	assert.equal(widget.saveButton.disabled, false);
	await widget.applyConditions(original);
	assert.match(widget.saveButton.textContent, /Saved/);
	assert.equal(widget.saveButton.disabled, true);

	// When chips still match on save completion, URL, _activeSavedKey, and Ask AI scope sync together.
	const matchingPending = Promise.withResolvers();
	const matchingWidget = await setupFilterBar(t, {
		post: () => matchingPending.promise,
	});
	const matchingAskBtn = matchingWidget.barActions.querySelector(
		"[data-role='ask-ai-filter']",
	);
	await matchingWidget.applyConditions([openCondition]);
	const matchingSave = matchingWidget.saveCurrentFilter("Open Only");
	matchingPending.resolve({
		ok: true,
		filter: {
			key: "flt-open",
			name: "Open Only",
			conditions: [openCondition],
		},
	});
	await matchingSave;
	assert.equal(matchingWidget._activeSavedKey, "flt-open");
	assert.equal(
		new URLSearchParams(window.location.search).get("filter"),
		"flt-open",
	);
	assert.equal(matchingAskBtn.dataset.askAiScopeKey, "flt-open");
	assert.equal(matchingAskBtn.dataset.askAiScopeKind, "filter");
	assert.equal(matchingAskBtn.dataset.askAiScopeName, "Open Only");
});

test("test_filter_bar_tracks_overlapping_saves_by_condition", async (t) => {
	const first = Promise.withResolvers();
	const second = Promise.withResolvers();
	const requests = [first, second];
	const widget = await setupFilterBar(t, {
		get: async () => ({ ok: true, filters: [] }),
		post: () => requests.shift().promise,
	});
	await widget.toggleSavedPopover();
	await widget.applyConditions([openCondition]);
	const savingOpen = widget.saveCurrentFilter();
	await widget.applyConditions([urgentCondition]);
	const savingUrgent = widget.saveCurrentFilter();
	first.resolve({ ok: true, filter: { conditions: [openCondition] } });
	await savingOpen;
	assert.equal(widget.saveButton.textContent, "Saving…");
	assert.equal(widget.saveButton.disabled, true);

	await widget.applyConditions([openCondition]);
	second.reject(new Error("Offline"));
	await savingUrgent;
	assert.match(widget.saveButton.textContent, /Saved/);
	assert.equal(widget.saveButton.disabled, true);
	await widget.applyConditions([urgentCondition]);
	assert.equal(widget.saveButton.disabled, false);
});

test("test_filter_bar_retries_saved_filters_after_transient_load_failure", async (t) => {
	const responses = [
		{ ok: false, error: "Temporary outage" },
		{
			ok: true,
			filters: [
				{
					key: "flt-1",
					fingerprint: "fp-1",
					url: "/filters/flt-1",
					unavailable: false,
					can_edit: false,
					conditions: [openCondition],
				},
			],
		},
	];
	let calls = 0;
	const widget = await setupFilterBar(t, {
		get: async () => responses[calls++],
	});

	// First open fails: show error and do not cache empty list.
	await widget.toggleSavedPopover();
	assert.equal(calls, 1);
	assert.equal(widget._savedFilters, null);
	assert.equal(widget.savedPopover.textContent, "Temporary outage");
	assert.notEqual(widget.savedPopover.textContent, "No saved filters yet");

	// Closing and reopening retries the fetch and renders recovered filters.
	await widget.toggleSavedPopover();
	await widget.toggleSavedPopover();
	assert.equal(calls, 2);
	assert.equal(widget._savedFilters.length, 1);
	assert.match(widget.savedPopover.textContent, /Status: Open/);

	// Subsequent reopen uses the cached successful result.
	await widget.toggleSavedPopover();
	await widget.toggleSavedPopover();
	assert.equal(calls, 2);
});

test("test_baselist_handles_offline_page_note_queue_and_cancel", async (t) => {
	createBrowser(t, {
		html: `<ul data-widget="BaseList" data-offline-surface="page" data-route="/pages/p1/notes" data-persistent="true"></ul>`,
	});
	const { BaseList } = await import(
		"../../src/script/elements/base/baseList.ts"
	);
	const ul = document.querySelector("ul");
	const list = new BaseList({
		target: ul,
		name: "BaseList",
		component: { active: null },
		view: { addFlash() {} },
	});
	list.init();

	const record = {
		id: "rec-1",
		kind: "note",
		action: "create",
		route: "/pages/p1/notes",
		client_key: "offline:rec-1",
		fields: [
			["body", "Offline page note"],
			["visibility", "everyone"],
		],
	};
	const queue = {
		field: (rec, name) => rec.fields.find(([k]) => k === name)?.[1] || "",
		response: (element) => {
			const doc = document.implementation.createHTMLDocument("");
			doc.body.appendChild(element);
			return { ok: true, html: doc };
		},
	};

	const queuedResponse = list.handleOfflineQueue({
		phase: "queued",
		queue,
		record,
	});
	assert.ok(queuedResponse?.html);
	list.created(queuedResponse);
	list.postreconcile();
	assert.equal(ul.querySelectorAll("li[data-key='offline:rec-1']").length, 1);
	assert.match(ul.textContent, /Offline page note/);
	assert.match(ul.textContent, /Pending sync/);

	await list.handleOfflineQueue({ phase: "cancelled", queue, record });
	assert.equal(ul.querySelectorAll("li[data-key='offline:rec-1']").length, 0);
	list.destroy();
});

test("test_base_list_paginate_steps_back_one_page_at_a_time", async (t) => {
	createBrowser(t, {
		html: `
			<div id="pages">
				<ul data-widget="HomePageList" data-route="/l/get/pages" data-visible="true">
					<li data-key="p1">Page 1</li>
					<button type="button" lp-control="next" data-route="/l/get/pages?cursor=c1">Next</button>
				</ul>
			</div>
		`,
	});
	const { BaseList } = await esmock(
		"../../src/script/elements/base/baseList.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: async (cb) => cb(),
			},
		},
	);

	const pages = {
		"/l/get/pages": `<ul data-widget="HomePageList" data-route="/l/get/pages" data-visible="true"><li data-key="p1">Page 1</li><button type="button" lp-control="next" data-route="/l/get/pages?cursor=c1">Next</button></ul>`,
		"/l/get/pages?cursor=c1": `<ul data-widget="HomePageList" data-route="/l/get/pages" data-visible="true"><li data-key="p2">Page 2</li><button type="button" lp-control="previous" data-route="/l/get/pages">Prev</button><button type="button" lp-control="next" data-route="/l/get/pages?cursor=c2">Next</button></ul>`,
		"/l/get/pages?cursor=c2": `<ul data-widget="HomePageList" data-route="/l/get/pages" data-visible="true"><li data-key="p3">Page 3</li><button type="button" lp-control="previous" data-route="/l/get/pages">Prev</button></ul>`,
	};
	const loadedUrls = [];
	const loader = async (url) => {
		loadedUrls.push(url);
		const frag = document.createElement("div");
		frag.innerHTML = pages[url];
		return { ok: true, html: frag };
	};

	const target = document.querySelector("[data-widget='HomePageList']");
	const list = new BaseList({
		target,
		name: "HomePageList",
		component: { active: null },
		view: { addFlash() {} },
		visible: true,
	});

	// Page 1 -> Page 2 -> Page 3.
	await list.paginate("next", "/l/get/pages?cursor=c1", loader);
	assert.equal(list.target.querySelector("li").dataset.key, "p2");
	assert.equal(
		list.target.querySelector("[lp-control='previous']").dataset.route,
		"/l/get/pages",
	);

	await list.paginate("next", "/l/get/pages?cursor=c2", loader);
	assert.equal(list.target.querySelector("li").dataset.key, "p3");
	assert.equal(
		list.target.querySelector("[lp-control='previous']").dataset.route,
		"/l/get/pages?cursor=c1",
	);

	// Previous steps back to Page 2 (not Page 1!), then Page 1.
	await list.paginate("previous", "/l/get/pages", loader);
	assert.equal(list.target.querySelector("li").dataset.key, "p2");
	assert.equal(
		list.target.querySelector("[lp-control='previous']").dataset.route,
		"/l/get/pages",
	);

	await list.paginate("previous", "/l/get/pages", loader);
	assert.equal(list.target.querySelector("li").dataset.key, "p1");
	assert.equal(list.target.querySelector("[lp-control='previous']"), null);
	assert.deepEqual(loadedUrls, [
		"/l/get/pages?cursor=c1",
		"/l/get/pages?cursor=c2",
		"/l/get/pages?cursor=c1",
		"/l/get/pages",
	]);
});

test("test_filter_bar_serializes_select_field_and_submit_condition_with_abort", async (t) => {
	const signals = [];
	const resolvers = [];
	const widget = await setupFilterBar(t, {
		get: (_url, _params, options) => {
			signals.push(options?.signal);
			const gate = Promise.withResolvers();
			resolvers.push(gate);
			return gate.promise;
		},
	});
	widget._openPopover = "add";
	widget.addPopover.dataset.visible = "true";

	const first = widget._selectField({ label: "Status", field: "status" }, "p1");
	const second = widget._selectField(
		{ label: "Priority", field: "priority" },
		"p1",
	);
	assert.equal(signals[0].aborted, true);
	assert.equal(signals[1].aborted, false);

	const staleDoc = new DOMParser().parseFromString(
		'<input name="definition" value=\'{"field":"status","value":"stale"}\'><span class="lp-badge">Stale</span>',
		"text/html",
	);
	resolvers[0].resolve({ ok: true, html: staleDoc });
	await first;
	assert.equal(widget._chips.length, 0);

	// Closing the popover aborts the in-flight second request too.
	widget.closePopovers();
	assert.equal(signals[1].aborted, true);
	resolvers[1].resolve({ ok: true, html: staleDoc });
	await second;
	assert.equal(widget._chips.length, 0);

	// _submitCondition also aborts on popover close without appending chips.
	widget._openPopover = "add";
	const form = document.createElement("form");
	form.dataset.field = "status";
	form.dataset.parent = "p1";
	const input = document.createElement("input");
	input.name = "status_value";
	input.value = "open";
	const submitBtn = document.createElement("button");
	form.append(input, submitBtn);
	widget.addPopover.append(form);

	const submitting = widget._submitCondition(form, submitBtn);
	assert.equal(signals[2].aborted, false);
	widget.closePopovers();
	assert.equal(signals[2].aborted, true);
	resolvers[2].resolve({ ok: true, html: staleDoc });
	await submitting;
	assert.equal(widget._chips.length, 0);
	widget.destroy();
});

test("test_base_list_paginate_drops_stale_response_after_reset", async (t) => {
	createBrowser(t, {
		html: `<div id="pages">
			<ul data-widget="HomePageList" data-route="/l/get/pages?filter=a" data-visible="true">
				<li data-key="a1">A1</li>
			</ul>
		</div>`,
	});
	const { BaseList } = await esmock(
		"../../src/script/elements/base/baseList.ts",
		{
			"../../src/script/shared/transitions.ts": {
				withTransition: async (cb) => cb(),
			},
		},
	);
	const list = new BaseList({
		target: document.querySelector("[data-widget='HomePageList']"),
		name: "HomePageList",
		component: { active: null },
		view: { addFlash() {} },
		visible: true,
	});
	const gate = Promise.withResolvers();
	let seenSignal = null;
	const pending = list.paginate(
		"next",
		"/l/get/pages?filter=a&cursor=c1",
		(_url, options) => {
			seenSignal = options?.signal;
			return gate.promise;
		},
	);
	assert.equal(seenSignal.aborted, false);
	list.resetPagination();
	assert.equal(seenSignal.aborted, true);
	const staleHtml = document.createElement("div");
	staleHtml.innerHTML = `<ul data-widget="HomePageList" data-route="/l/get/pages?filter=a"><li data-key="stale">Stale</li></ul>`;
	gate.resolve({ ok: true, html: staleHtml });
	assert.equal(await pending, false);
	assert.equal(list.target.querySelector("li").dataset.key, "a1");
	assert.deepEqual(list._paginationStack, []);
	list.destroy();
});

test("test_core_load_and_home_lists_drop_aborted_and_mismatched_responses", async (t) => {
	createBrowser(t, { html: `<div id="home"></div>` });
	const errorCalls = [];
	const reqGate = Promise.withResolvers();
	const { default: Core } = await esmock.strict(
		"../../src/script/views/base/core.ts",
		{
			"../../src/script/shared/request.ts": {
				request: {
					get: (_route, _params, options) => {
						options?.signal?.addEventListener("abort", () => {
							reqGate.resolve({ ok: false, error: "Aborted" });
						});
						return reqGate.promise;
					},
				},
			},
		},
	);
	const controller = new AbortController();
	const core = Object.create(Core.prototype);
	core.successfulResponse = () => {
		errorCalls.push("called");
		return true;
	};
	const loading = core.load({}, "/l/get/tasks", { signal: controller.signal });
	controller.abort();
	assert.equal(await loading, null);
	assert.deepEqual(errorCalls, []);

	// Home._prepareHomeWidgetRefresh shares widget._refreshLifecycle and cancels superseded fetches.
	const { QueryLifecycle } = await import(
		"../../src/script/shared/queryLifecycle.ts"
	);
	const { default: Home } = await esmock.strict(
		"../../src/script/views/home.ts",
		{
			"../../src/script/shared/request.ts": { request: {} },
			"../../src/script/shared/storage.ts": {
				localStore: { getJSON: () => null, setJSON: () => true },
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (cb) => cb(),
			},
			"../../src/script/views/base/core.ts": {
				default: class {
					destroy() {}
				},
			},
		},
	);
	const home = new Home(document.getElementById("home"));
	const homeSignals = [];
	const homeGates = [];
	const committed = [];
	home.load = (_comp, route, options) => {
		homeSignals.push(options?.signal);
		const gate = Promise.withResolvers();
		homeGates.push({ route, gate });
		return gate.promise;
	};
	const widget = {
		name: "HomeTaskList",
		loaded: true,
		route: "/l/get/tasks?scope=overdue",
		target: document.createElement("div"),
		_refreshLifecycle: new QueryLifecycle(),
		refresh(res) {
			committed.push(res.tag);
		},
	};
	const firstRefresh = home._prepareHomeWidgetRefresh({}, widget);
	widget.route = "/l/get/tasks?scope=unscheduled";
	const secondRefresh = home._prepareHomeWidgetRefresh({}, widget);
	assert.equal(homeSignals[0].aborted, true);
	homeGates[0].gate.resolve({ ok: true, updated: true, tag: "overdue" });
	homeGates[1].gate.resolve({ ok: true, updated: true, tag: "unscheduled" });
	assert.equal(await firstRefresh, null);
	const commit = await secondRefresh;
	assert.ok(commit);
	commit();
	assert.deepEqual(committed, ["unscheduled"]);
	home.destroy();

	// HomeTaskList and ToolReportList reject mismatched response datasets as defense-in-depth.
	const { HomeTaskList } = await esmock.strict(
		"../../src/script/widgets/home/tasks.ts",
		{
			"../../src/script/shared/storage.ts": {
				localStore: { getJSON: () => null, setJSON: () => true },
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (cb) => cb(),
			},
		},
	);
	const taskWrap = document.createElement("div");
	taskWrap.innerHTML = `<div data-widget="HomeTaskList" data-scope="unscheduled" data-route="/l/get/tasks"></div>`;
	const taskWidget = new HomeTaskList({
		target: taskWrap.firstElementChild,
		name: "HomeTaskList",
		component: { elt: taskWrap, active: null },
		view: { online: true, addFlash() {}, syncHomeSectionState() {} },
		endpoints: {
			completeTask: (k) => `/tasks/${k}/complete`,
			changeDueDate: (k) => `/tasks/${k}/due`,
		},
	});
	const wrongScopeDoc = new DOMParser().parseFromString(
		`<div data-widget="HomeTaskList" data-scope="overdue"><li lp-entity data-key="ov-1"></li></div>`,
		"text/html",
	);
	assert.equal(taskWidget._prepareTargetSwap({ html: wrongScopeDoc }), null);
	taskWidget.destroy();

	const { ToolReportList } = await esmock.strict(
		"../../src/script/widgets/home/lists.ts",
		{
			"../../src/script/shared/storage.ts": {
				localStore: { getJSON: () => null, setJSON: () => true },
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: async (cb) => cb(),
			},
		},
	);
	const reportWrap = document.createElement("div");
	reportWrap.innerHTML = `<div data-widget="ToolReportList" data-server-filtered="true" data-include-connectors="false"></div>`;
	const reportWidget = new ToolReportList({
		target: reportWrap.firstElementChild,
		name: "ToolReportList",
		component: { elt: reportWrap, name: "tools", active: null },
		view: {
			online: true,
			addFlash() {},
			async _refreshHomeWidget() {
				return true;
			},
		},
	});
	reportWidget.filter = "executed";
	reportWidget.showConnectorRuns = false;
	const wrongConnDoc = new DOMParser().parseFromString(
		`<div data-widget="ToolReportList" data-include-connectors="true"></div>`,
		"text/html",
	);
	assert.equal(reportWidget._prepareTargetSwap({ html: wrongConnDoc }), null);
	reportWidget.destroy();
});
