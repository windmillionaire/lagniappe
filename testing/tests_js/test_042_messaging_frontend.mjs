import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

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

test("test_mention_node_collection_insertion_and_keyboard_contract", async () => {
	const searches = [];
	const queryKeys = [];
	class QueryLifecycle {
		invalidate() {}
		destroy() {}
		async run(key, loader, publisher) {
			queryKeys.push(key);
			const response = await loader({ key, signal: null });
			await publisher(response);
			return true;
		}
	}
	const { LagniappeMention, MentionSuggestions, collectMentions } =
		await esmock.strict(
			"../../src/script/elements/editor/extensions/mention.ts",
			{
				"@floating-ui/dom": {
					autoUpdate: () => () => {},
					computePosition: async () => ({ x: 0, y: 0 }),
					flip: () => null,
					offset: () => null,
					shift: () => null,
				},
				"../../src/script/generated/styles.mjs": { STYLES: { dropdown: {} } },
				"../../src/script/shared/errors.ts": {
					captureError(error) {
						throw error;
					},
				},
				"../../src/script/shared/queryLifecycle.ts": { QueryLifecycle },
				"../../src/script/shared/request.ts": {
					request: {
						async get(endpoint, params) {
							searches.push([endpoint, params.get("q")]);
							return { ok: false };
						},
					},
				},
				"../../src/script/shared/utilities.ts": {
					debounce(callback) {
						const debounced = (...args) => callback(...args);
						debounced.cancel = () => {};
						return debounced;
					},
					generateElementId: () => "mention-popup",
				},
			},
		);
	const queryEditor = {
		state: {
			selection: {
				empty: true,
				from: 12,
				$from: {
					parentOffset: 12,
					parent: { textBetween: () => "Hello @Bob" },
				},
			},
		},
		view: { dom: { setAttribute() {}, removeAttribute() {} } },
	};
	const querySuggestions = new MentionSuggestions(queryEditor, {
		documentKey: "document-key",
	});
	querySuggestions.popup = { classList: { add() {} }, dataset: {} };
	await querySuggestions.search();
	assert.equal(queryKeys[0], "8:12:Bob", "detects exact query range and value");

	const rendered = LagniappeMention.config.renderHTML({
		HTMLAttributes: {
			occurrenceId: "mention-1234",
			recipient: "recipient-key",
			displayName: "Bob Example",
		},
	});
	assert.deepEqual(
		[
			rendered[0],
			rendered[1]["data-type"],
			rendered[1]["data-mention-id"],
			rendered[1]["data-recipient"],
			rendered[1].occurrenceId,
			rendered[1].recipient,
			rendered[2],
		],
		[
			"span",
			"lagniappe-mention",
			"mention-1234",
			"recipient-key",
			undefined,
			undefined,
			"@Bob Example",
		],
	);
	const linked = LagniappeMention.config.renderHTML({
		HTMLAttributes: {
			occurrenceId: "mention-linked",
			recipient: "recipient-key",
			displayName: "Bob Example",
			profilePage: "profile-page-key",
		},
	});
	assert.equal(linked[0], "a");
	assert.equal(linked[1]["data-profile-page"], "profile-page-key");
	assert.equal(linked[1].href, "/pages/profile-page-key");
	assert.match(linked[1].class, /bg-user-bg/);
	assert.deepEqual(
		collectMentions({
			type: "doc",
			content: [
				{
					type: "paragraph",
					content: [
						{
							type: "lagniappeMention",
							attrs: {
								occurrenceId: "mention-1234",
								recipient: "recipient-key",
								displayName: "Bob Example",
							},
						},
						{ type: "lagniappeMention", attrs: {} },
					],
				},
			],
		}),
		[
			{
				occurrence_id: "mention-1234",
				recipient: "recipient-key",
				display_name: "Bob Example",
			},
		],
	);
	const inserted = [];
	const pending = [];
	const chain = {
		focus() {
			return this;
		},
		deleteRange(value) {
			inserted.push(["delete", value]);
			return this;
		},
		insertContent(value) {
			inserted.push(["insert", value]);
			return this;
		},
		run() {
			inserted.push(["run"]);
			return true;
		},
	};
	const suggestions = new MentionSuggestions(
		{ chain: () => chain },
		{
			documentKey: "document-key",
			onInsert: (mention) => pending.push(mention),
		},
	);
	suggestions.active = { from: 4, to: 8 };
	suggestions.hide = () => inserted.push(["hide"]);
	suggestions.insert({
		dataset: {
			id: "profile-page-key",
			details: JSON.stringify({ recipient_key: "recipient-key" }),
			name: "Bob Example",
		},
	});
	assert.equal(pending.length, 1);
	assert.equal(pending[0].recipient, "recipient-key");
	assert.equal(pending[0].display_name, "Bob Example");
	assert.ok(pending[0].occurrence_id);
	assert.equal(inserted[1][1][0].type, "lagniappeMention");
	assert.equal(inserted[1][1][0].attrs.profilePage, "profile-page-key");
	const keys = [];
	suggestions.popup = { classList: { contains: () => false } };
	suggestions.options = [{ id: 1 }, { id: 2 }];
	suggestions.focused = 0;
	suggestions.render = () => keys.push("render");
	suggestions.insert = (option) => keys.push(option.id);
	suggestions._keydown({
		key: "ArrowDown",
		preventDefault: () => keys.push("prevent"),
	});
	suggestions._keydown({
		key: "Enter",
		preventDefault: () => keys.push("prevent"),
	});
	suggestions._click({
		target: { closest: () => ({ dataset: { index: "0" } }) },
	});
	assert.deepEqual(keys, ["prevent", "render", "prevent", 2, 1]);

	let editorText = "Hello @Absent";
	const dismissedEditor = {
		state: { selection: null },
		view: { dom: { setAttribute() {}, removeAttribute() {} } },
	};
	const setEditorText = (text) => {
		editorText = text;
		dismissedEditor.state.selection = {
			empty: true,
			from: editorText.length + 1,
			$from: {
				parentOffset: editorText.length,
				parent: { textBetween: () => editorText },
			},
		};
	};
	setEditorText(editorText);
	const popupClasses = new Set();
	const dismissed = new MentionSuggestions(dismissedEditor, {
		documentKey: "document-key",
	});
	dismissed.popup = {
		classList: {
			add: (name) => popupClasses.add(name),
			contains: (name) => popupClasses.has(name),
		},
		dataset: {},
	};
	dismissed.active = { query: "Absent", from: 7, to: 14 };
	let escapePrevented = false;
	dismissed._keydown({
		key: "Escape",
		preventDefault: () => {
			escapePrevented = true;
		},
	});
	assert.equal(escapePrevented, true);
	assert.equal(popupClasses.has("hidden"), true);
	setEditorText("Hello @Absent still typing");
	await dismissed.search();
	assert.deepEqual(searches.slice(1), []);
	setEditorText("Hello ");
	await dismissed.search();
	setEditorText("Hello @New");
	await dismissed.search();
	assert.deepEqual(searches.at(-1), ["/l/search-index/user", "New"]);

	// Normal prose typing (no @ query) performs zero ARIA mutations and schedules no timers.
	let ariaWrites = 0;
	let debounceCalls = 0;
	const proseEditor = {
		state: {
			selection: {
				empty: true,
				from: 12,
				$from: {
					parentOffset: 11,
					parent: { textBetween: () => "Plain prose" },
				},
			},
		},
		view: {
			dom: {
				setAttribute() {
					ariaWrites += 1;
				},
				removeAttribute() {
					ariaWrites += 1;
				},
			},
		},
	};
	const proseSuggestions = new MentionSuggestions(proseEditor, {
		documentKey: "document-key",
	});
	proseSuggestions.popup = {
		classList: { add() {} },
		dataset: { visible: "false" },
	};
	const origDebounce = proseSuggestions._debouncedSearch;
	proseSuggestions._debouncedSearch = Object.assign(
		() => {
			debounceCalls += 1;
		},
		{ cancel: () => origDebounce.cancel() },
	);
	proseSuggestions._refresh();
	assert.equal(ariaWrites, 0);
	assert.equal(debounceCalls, 0);
});

test("test_message_composer_prefills_peer_and_reuses_operation_on_submit", async (t) => {
	const posts = [];
	const calls = [];
	const formData = new Map([
		["body", "hello"],
		["recipient", "recipient-key"],
	]);
	class FormDataBoundary {
		constructor() {
			this.values = new Map(formData);
		}
		set(key, value) {
			this.values.set(key, value);
		}
		get(key) {
			return this.values.get(key);
		}
	}
	replaceGlobal(t, "FormData", FormDataBoundary);
	replaceGlobal(t, "document", {
		createElement: () => ({ dataset: {}, setAttribute() {} }),
	});
	const { MessageComposer } = await esmock.strict(
		"../../src/script/elements/messageComposer.ts",
		{
			"../../src/script/generated/styles.mjs": {
				STYLES: {
					modal: { wrapper: "", content: "", header: "", actions: "" },
					button: { close: "", submit: "standard-submit" },
					input: "",
					textarea: "",
				},
			},
			"../../src/script/shared/icons.ts": {
				createIcon: () => ({ outerHTML: "" }),
			},
			"../../src/script/shared/index.ts": {
				ENDPOINTS: {
					messages: {
						send: "/l/messages",
						checkLink: "/l/messages/check-link",
					},
				},
				Modal: class {},
				QueryLifecycle: class {
					begin(key) {
						return { key, signal: null };
					}
					isCurrent() {
						return true;
					}
					invalidate() {}
					destroy() {}
				},
				request: {
					async post(endpoint, data) {
						posts.push([
							endpoint,
							data.get("operation_id"),
							data.get("recipient"),
						]);
						return { ok: true, created: true };
					},
				},
			},
			"../../src/script/elements/combobox/index.ts": { FacetsBox: class {} },
		},
	);
	const textarea = { value: "hello", focus: () => calls.push("focus-body") };
	const composer = Object.create(MessageComposer.prototype);
	composer.view = { operationId: () => "operation-1234" };
	composer.operationId = null;
	composer.error = {
		textContent: "old",
		classList: { add: () => calls.push("hide-error"), remove() {} },
	};
	composer.recipient = {
		clear: (options) => calls.push(["clear", options.notify]),
		addOption: (option, preload) => calls.push(["peer", option, preload]),
		selectedOptions: [
			{ id: "recipient-page-key", recipient_key: "recipient-key" },
		],
	};
	composer.dialog = {
		showModal: () => calls.push("show"),
		close: () => calls.push("close"),
	};
	composer.confirmation = {
		textContent: "",
		classList: {
			add: () => calls.push("hide-confirmation"),
			remove: () => calls.push("show-confirmation"),
		},
	};
	composer.input = { focus: () => calls.push("focus-input") };
	composer.body = textarea;
	composer.submit = {
		disabled: false,
		querySelector: () => ({ dataset: { visible: "false" } }),
	};
	composer.form = { querySelector: () => textarea };
	composer.onSent = (response) => calls.push(["sent", response.created]);
	composer._activate({ id: "recipient-key", name: "Bob", available: true });
	assert.equal(composer.operationId, "operation-1234");
	assert.ok(calls.some((call) => Array.isArray(call) && call[0] === "peer"));
	composer._recipientUpdated({ detail: { options: { recipient: {} } } });
	assert.ok(calls.includes("focus-body"));
	await composer._submit({ preventDefault: () => calls.push("prevent") });
	assert.deepEqual(posts[0], [
		"/l/messages",
		"operation-1234",
		"recipient-key",
	]);
	assert.ok(calls.some((call) => Array.isArray(call) && call[0] === "sent"));
	assert.equal(composer.confirmation.textContent, "Message sent.");
	assert.ok(calls.includes("show-confirmation"));
	assert.equal(composer.submit.disabled, false);
	const modal = composer._buildModal();
	assert.match(modal.innerHTML, /standard-submit/);
	assert.match(modal.innerHTML, /data-role="icon"/);
});

async function loadNotifications({
	request,
	renderNotificationBadge,
	composer,
}) {
	return await esmock.strict.p("../../src/script/elements/notifications.ts", {
		"../../src/script/generated/styles.mjs": {
			STYLES: { dropdown: { panel: "", option: { action: "" }, icon: "" } },
		},
		"../../src/script/shared/icons.ts": {
			createIcon: () => ({ outerHTML: "" }),
		},
		"../../src/script/shared/index.ts": {
			ENDPOINTS: { notifications: "/l/notifications" },
			request,
		},
		"../../src/script/shared/notificationState.ts": {
			renderNotificationBadge,
		},
		"../../src/script/shared/transitions.ts": {
			withTransition: (callback) => callback(),
		},
		"../../src/script/elements/combobox/dropdown.ts": { Dropdown: class {} },
		"../../src/script/elements/messageComposer.ts": {
			ensureMessageComposer: composer,
		},
	});
}

test("test_notification_menu_keeps_authoritative_aggregate_count", async (t) => {
	replaceGlobal(t, "window", {});
	const rendered = [];
	const actions = [];
	const { Notifications } = await loadNotifications({
		request: {},
		renderNotificationBadge: (count) => rendered.push(count),
		composer: (view) => ({ open: () => actions.push(["compose", view]) }),
	});
	const menu = Object.create(Notifications.prototype);
	menu.view = { name: "view" };
	menu.state = { count: 54 };
	menu.loaded = true;
	menu.stale = false;
	menu.notifications = [
		...Array.from({ length: 25 }, (_, index) => ({ key: `n-${index}` })),
		{ key: "__message_user__", action: "message-user" },
		{ key: "__message_aggregate__", action: "open-messages" },
	];
	menu._updateCount();
	assert.equal(rendered.at(-1), 54);
	const dropdownItems = menu._dropdownItems();
	assert.deepEqual(
		[
			dropdownItems[0]?.action,
			dropdownItems[1]?.action,
			dropdownItems[2]?.key,
			dropdownItems[3]?.key,
		],
		["message-user", "open-messages", "__clear_all_notifications__", "n-0"],
	);
	for (const style of ["border-y", "!rounded-none", "bg-base-bg"]) {
		assert.ok(dropdownItems[2].html.includes(style));
	}
	for (const style of ["-mt-1", "mb-1"]) {
		assert.ok(!dropdownItems[2].html.includes(style));
	}
	let prevented = false;
	await menu._selectNotification(
		{ dataset: { action: "message-user" } },
		{
			preventDefault: () => {
				prevented = true;
			},
		},
	);
	assert.equal(prevented, true);
	assert.deepEqual(actions[0], ["compose", menu.view]);
});

test("test_notification_refresh_waits_for_pending_connectivity", async (t) => {
	const windowBoundary = {};
	replaceGlobal(t, "window", windowBoundary);
	const calls = [];
	const html = {};
	const { Notifications } = await loadNotifications({
		request: {
			async get(path) {
				calls.push(path);
				return { ok: true, html };
			},
		},
		renderNotificationBadge() {},
		composer: () => ({}),
	});
	const menu = Object.create(Notifications.prototype);
	menu.view = { online: false };
	menu.dropdown = {};
	menu._optionsFromHtml = (received) => {
		assert.equal(received, html);
		return [{ key: "notification" }];
	};
	const rendered = [];
	menu._updateDropdown = () => rendered.push(menu.notifications);
	let recover;
	windowBoundary.__CONNECTIVITY_READY__ = new Promise((resolve) => {
		recover = resolve;
	});
	const opening = menu.refresh();
	assert.deepEqual(calls, []);
	menu.view.online = true;
	recover();
	assert.equal(await opening, true);
	assert.deepEqual(calls, ["/l/notifications"]);
	assert.equal(menu.loaded, true);
	assert.equal(rendered[0][0].key, "notification");
	menu.view.online = false;
	windowBoundary.__CONNECTIVITY_READY__ = Promise.resolve();
	assert.equal(await menu.refresh(), false);
	assert.equal(calls.length, 1);
	windowBoundary.__CONNECTIVITY_READY__ = new Promise((resolve) => {
		recover = resolve;
	});
	const destroyed = menu.refresh();
	menu.dropdown = null;
	menu.view.online = true;
	recover();
	assert.equal(await destroyed, false);
	assert.equal(calls.length, 1);
});

test("test_messages_view_refreshes_read_races_and_uses_delete_modal", async (t) => {
	const calls = [];
	const stored = new Map();
	let resolveHistory;
	class FormDataBoundary extends Map {}
	replaceGlobal(t, "FormData", FormDataBoundary);
	replaceGlobal(t, "crypto", { randomUUID: () => "fallback-operation" });
	replaceGlobal(t, "localStorage", {
		getItem: (key) => stored.get(key) || null,
		setItem: (key, value) => stored.set(key, value),
		removeItem: (key) => stored.delete(key),
	});
	const request = {
		async get(endpoint) {
			calls.push(["history-request", endpoint]);
			return new Promise((resolve) => {
				resolveHistory = resolve;
			});
		},
		async post(endpoint, data) {
			if (endpoint === "/messages") {
				calls.push([
					"reply",
					endpoint,
					data.get("recipient"),
					data.get("conversation"),
					data.get("body"),
					data.get("operation_id"),
				]);
				return { ok: true, conversation: { id: "conversation-a" } };
			}
			calls.push(["read", endpoint, data.get("revision")]);
			return { ok: false, conversation: { revision: 8 } };
		},
	};
	class Core {
		reconcileChange() {
			calls.push(["core-reconcile"]);
		}
	}
	const { default: Messages } = await esmock.strict(
		"../../src/script/views/messages.ts",
		{
			"../../src/script/elements/messageComposer.ts": {
				ensureMessageComposer: () => {},
			},
			"../../src/script/generated/styles.mjs": {
				STYLES: {
					list: { itemHeader: "item-header" },
					toggle: { container: "toggle", icon: { active: "a", inactive: "i" } },
				},
			},
			"../../src/script/shared/icons.ts": {
				createIcon: () => ({ outerHTML: "" }),
			},
			"../../src/script/shared/index.ts": {
				ENDPOINTS: {
					messages: {
						clearModal: (key) => `/clear/${key}`,
						read: (key) => `/read/${key}`,
						history: (key) => `/history/${key}`,
						send: "/messages",
					},
				},
				request,
			},
			"../../src/script/views/base/core.ts": { default: Core },
		},
	);
	let pollDescriptor = null;
	let pollHooks = null;
	const pollingView = Object.create(Messages.prototype);
	pollingView.PollingCoordinator = {
		subscribe(descriptor, hooks) {
			pollDescriptor = descriptor;
			pollHooks = hooks;
		},
		boost(id, options) {
			calls.push(["boost", id, options.durationMs, options.pollAfterMs]);
		},
	};
	pollingView.current = { id: "conversation-live" };
	pollingView.preferredConversation = "conversation-live";
	pollingView.conversations = new Map([
		["conversation-live", pollingView.current],
		["conversation-other", { id: "conversation-other", unread: 1 }],
	]);
	pollingView.loadConversations = async () =>
		calls.push(["poll-conversations"]);
	pollingView.openConversation = async (key) =>
		calls.push(["poll-history", key]);
	pollingView._initPollingSubscription();
	assert.deepEqual(
		{
			id: pollDescriptor?.id,
			channel: pollDescriptor?.channel,
			mode: pollHooks?.mode,
			initial: pollHooks?.initial,
		},
		{
			id: "view:channel:messages",
			channel: "messages",
			mode: "periodic",
			initial: "scheduled",
		},
	);
	await pollHooks.onResult({ status: "unchanged" });
	assert.ok(!calls.some((call) => call[0] === "poll-history"));
	await pollHooks.onResult({ status: "changed" });
	assert.ok(calls.some((call) => call[0] === "poll-conversations"));
	assert.ok(
		calls.some(
			(call) => call[0] === "poll-history" && call[1] === "conversation-live",
		),
	);
	assert.ok(
		calls.some(
			(call) => call[0] === "boost" && call[2] === 60_000 && call[3] === 2_000,
		),
	);

	const raceView = Object.create(Messages.prototype);
	raceView.current = { id: "conversation-a", peer: { name: "Peer A" } };
	raceView.preferredConversation = "conversation-a";
	raceView.conversations = new Map([
		["conversation-a", raceView.current],
		["conversation-b", { id: "conversation-b", peer: { name: "Peer B" } }],
	]);
	raceView.PollingCoordinator = pollingView.PollingCoordinator;
	let pendingLoads = [];
	let raceOpens = [];
	raceView.loadConversations = () =>
		new Promise((resolve) => pendingLoads.push(resolve));
	raceView.openConversation = async (key, options) => {
		raceOpens.push([key, options]);
		raceView.current = raceView.conversations.get(key);
		raceView.preferredConversation = key;
		return true;
	};
	const sentToOtherConversation = raceView.handleMessageSent({
		conversation: { id: "conversation-b" },
	});
	const pollWhileSending = raceView._refreshMessages();
	pendingLoads.shift()();
	await sentToOtherConversation;
	pendingLoads.shift()();
	await pollWhileSending;
	assert.equal(raceOpens.length, 1);
	assert.equal(raceOpens[0][0], "conversation-a");
	assert.equal(raceView.preferredConversation, "conversation-a");

	raceView.current = raceView.conversations.get("conversation-a");
	raceView.preferredConversation = "conversation-a";
	raceView._selectionLifecycle = undefined;
	pendingLoads = [];
	raceOpens = [];
	const sentToActiveConversation = raceView.handleMessageSent({
		conversation: { id: "conversation-a" },
	});
	pendingLoads.shift()();
	await sentToActiveConversation;
	assert.deepEqual(
		raceOpens.map(([key]) => key),
		["conversation-a"],
	);

	raceView.current = null;
	raceView.preferredConversation = null;
	raceView._selectionLifecycle = undefined;
	pendingLoads = [];
	raceOpens = [];
	const firstSentConversation = raceView.handleMessageSent({
		conversation: { id: "conversation-b" },
	});
	const firstConversationPoll = raceView._refreshMessages();
	pendingLoads.shift()();
	await firstSentConversation;
	pendingLoads.shift()();
	await firstConversationPoll;
	assert.equal(raceOpens.length, 2);
	assert.ok(
		raceOpens.every(
			([key, options]) =>
				key === "conversation-b" &&
				(typeof options?.selection === "number"
					? options.selection === 1
					: options?.selection?.epoch === 1),
		),
	);

	raceView.current = raceView.conversations.get("conversation-a");
	raceView.preferredConversation = "conversation-a";
	raceView._selectionLifecycle = undefined;
	pendingLoads = [];
	raceOpens = [];
	const stalePoll = raceView._refreshMessages();
	const explicitSelection =
		raceView._beginConversationSelection("conversation-b");
	pendingLoads.shift()();
	await stalePoll;
	await raceView.openConversation("conversation-b", {
		selection: explicitSelection,
	});
	assert.deepEqual(
		raceOpens.map(([key]) => key),
		["conversation-b"],
	);

	const view = Object.create(Messages.prototype);
	view.current = { id: "conversation-a", revision: 7 };
	view.conversations = new Map([["conversation-a", view.current]]);
	view.openConversation = async (key) => calls.push(["refresh", key]);
	view.renderConversations = () => calls.push(["render"]);
	view.renderReply = () => calls.push(["render-reply"]);
	view.history = { replaceChildren: () => calls.push(["empty"]) };
	view.header = { textContent: "" };
	await view.markRead();
	const readIndex = calls.findIndex((call) => call[0] === "read");
	assert.deepEqual(calls.slice(readIndex, readIndex + 2), [
		["read", "/read/conversation-a", "7"],
		["refresh", "conversation-a"],
	]);
	await view.reconcileChange({ type: "delete", key: "conversation-a" });
	assert.equal(view.conversations.has("conversation-a"), false);
	assert.equal(view.current, null);
	assert.ok(calls.some((call) => call[0] === "empty"));

	view.current = {
		id: "conversation-a",
		peer: { id: "peer-a", name: "Peer", replyable: true },
	};
	view.replyOperationId = "reply-operation";
	view.replyTextarea = {
		value: "hello back",
		focus: () => calls.push(["focus-reply"]),
	};
	view.replySubmit = { disabled: false };
	view.replySpinner = { dataset: { visible: "false" } };
	view.replyError = {
		textContent: "",
		classList: { add() {}, remove() {} },
	};
	view.PollingCoordinator = pollingView.PollingCoordinator;
	view.loadConversations = async () => calls.push(["reload-conversations"]);
	view.openConversation = async (key, options) =>
		calls.push(["open", key, options]);
	await view.sendReply({ preventDefault: () => calls.push(["prevent-reply"]) });
	assert.deepEqual(
		calls.find((call) => call[0] === "reply"),
		[
			"reply",
			"/messages",
			"peer-a",
			"conversation-a",
			"hello back",
			"reply-operation",
		],
	);
	assert.ok(calls.some((call) => call[0] === "focus-reply"));
	assert.deepEqual(
		[view.replySubmit.disabled, view.replySpinner.dataset.visible],
		[false, "false"],
	);
	assert.ok(
		calls.filter(
			(call) => call[0] === "boost" && call[1] === "view:channel:messages",
		).length >= 2,
	);

	view.current = { id: "conversation-a", peer: { name: "Peer" } };
	view._selectionLifecycle = undefined;
	view.conversations = new Map([
		["conversation-a", view.current],
		[
			"conversation-b",
			{ id: "conversation-b", peer: { name: "Unread Peer" }, unread: 2 },
		],
	]);
	view.selectorLabel = { textContent: "" };
	view.selector = {
		classList: {
			toggle: (name, force) => calls.push(["selector-class", name, force]),
		},
		setAttribute: (name, value) =>
			calls.push(["selector-attribute", name, value]),
	};
	view.mobileClearConversation = {
		dataset: {},
		disabled: true,
		setAttribute: (name, value) => calls.push(["clear-attribute", name, value]),
		title: "",
	};
	view.mobileClearConversationContainer = { dataset: { visible: "false" } };
	view.conversationDropdown = {
		updateOptions: (items) => calls.push(["dropdown-items", items]),
	};
	view.renderConversationSelector();
	const dropdownItems = calls.find((call) => call[0] === "dropdown-items")?.[1];
	assert.equal(view.selectorLabel.textContent, "Peer");
	assert.equal(dropdownItems?.[0]?.name, "Peer");
	assert.equal(dropdownItems?.[1]?.name, "Unread Peer (2 unread)");
	assert.equal(view.mobileClearConversation.disabled, false);
	assert.equal(
		view.mobileClearConversation.dataset.deleteModalRoute,
		"/clear/conversation-a",
	);
	assert.equal(view.mobileClearConversationContainer.dataset.visible, "true");
	dropdownItems[1].onClick();
	assert.ok(
		calls.some(
			(call) =>
				call[0] === "open" &&
				call[1] === "conversation-b" &&
				call[2]?.selection?.epoch === 1,
		),
	);
	assert.equal(view._selectionLifecycle.epoch, 1);

	const staleView = Object.create(Messages.prototype);
	staleView.current = null;
	const staleSelection =
		staleView._beginConversationSelection("conversation-stale");
	const staleOpen = staleView.openConversation("conversation-stale", {
		selection: staleSelection,
	});
	staleView._beginConversationSelection("conversation-newer");
	resolveHistory({
		ok: true,
		conversation: { id: "conversation-stale", peer: { name: "Stale Peer" } },
		messages: [],
	});
	assert.equal(await staleOpen, false);
	assert.equal(staleView.current, null);

	const listView = Object.create(Messages.prototype);
	listView.conversationCursor = null;
	listView.conversations = new Map();
	const listRenders = [];
	listView.renderConversations = () =>
		listRenders.push([...listView.conversations.keys()]);
	const listResolvers = [];
	request.get = async () =>
		new Promise((resolve) => listResolvers.push(resolve));
	const olderList = listView.loadConversations();
	const newerList = listView.loadConversations();
	listResolvers[1]({
		ok: true,
		conversations: [{ id: "conversation-new" }],
		cursor: null,
	});
	await newerList;
	listResolvers[0]({
		ok: true,
		conversations: [{ id: "conversation-old" }],
		cursor: null,
	});
	await olderList;
	assert.deepEqual([...listView.conversations.keys()], ["conversation-new"]);
	assert.deepEqual(listRenders, [["conversation-new"]]);

	view.conversationStorageKey = "messages-user-a-active";
	view.rememberConversation("conversation-b");
	assert.equal(view.preferredConversation, "conversation-b");
	assert.equal(stored.get("messages-user-a-active"), "conversation-b");
	view.current = null;
	view.preferredConversation = null;
	view.conversations.clear();
	view.renderConversationSelector();
	assert.equal(view.selectorLabel.textContent, "");
	assert.equal(view.mobileClearConversation.disabled, true);
	assert.ok(
		calls.some(
			(call) =>
				call[0] === "selector-class" &&
				call[1] === "hidden" &&
				call[2] === true,
		),
	);
	assert.equal(view.mobileClearConversationContainer.dataset.visible, "false");

	const renderedNodes = [];
	const createElement = (tag) => ({
		tagName: tag.toUpperCase(),
		dataset: {},
		className: "",
		textContent: "",
		children: [],
		append(...nodes) {
			this.children.push(...nodes);
		},
	});
	replaceGlobal(t, "document", { createElement });
	const msgView = Object.create(Messages.prototype);
	msgView.history = {
		scrollTop: 0,
		scrollHeight: 100,
		replaceChildren: (...nodes) => renderedNodes.push(...nodes),
	};
	msgView.loadMessagesButton = { classList: { toggle() {} } };
	msgView.messageCursor = null;
	msgView.renderMessages([{ id: "m1", body: "hi", mine: true, created: "" }]);
	const article = renderedNodes[0];
	const footer = article.children[1];
	const removeBtn = footer.children[1];
	assert.equal(removeBtn.dataset.action, "delete-message");
	assert.ok(removeBtn.className.includes("opacity-100"));
	assert.ok(removeBtn.className.includes("focus-visible:opacity-100"));
	assert.ok(removeBtn.className.includes("min-h-9"));
});

test("test_messages_reply_fast_path_and_parallel_boot_prefetch", async (t) => {
	const calls = [];
	const stored = new Map([["messages-user-a-active", "conversation-stored"]]);
	class FormDataBoundary extends Map {}
	replaceGlobal(t, "FormData", FormDataBoundary);
	let uuidSeq = 0;
	replaceGlobal(t, "crypto", {
		randomUUID: () => `op-${++uuidSeq}`,
	});
	replaceGlobal(t, "localStorage", {
		getItem: (key) => stored.get(key) || null,
		setItem: (key, value) => stored.set(key, value),
		removeItem: (key) => stored.delete(key),
	});
	const createElement = (tag) => ({
		tagName: tag.toUpperCase(),
		dataset: {},
		className: "",
		textContent: "",
		children: [],
		append(...nodes) {
			this.children.push(...nodes);
		},
		appendChild(node) {
			this.children.push(node);
			return node;
		},
		setAttribute() {},
	});
	replaceGlobal(t, "document", { createElement });

	const getResolvers = new Map();
	let postResult = null;
	const request = {
		get(endpoint) {
			calls.push(["get", endpoint]);
			return new Promise((resolve) => {
				getResolvers.set(endpoint, resolve);
			});
		},
		async post(endpoint, data) {
			calls.push(["post", endpoint, data.get("operation_id")]);
			return postResult;
		},
	};
	class Core {
		async init() {}
	}
	const { default: Messages } = await esmock.strict(
		"../../src/script/views/messages.ts",
		{
			"../../src/script/elements/messageComposer.ts": {
				ensureMessageComposer: () => {},
			},
			"../../src/script/generated/styles.mjs": {
				STYLES: {
					list: { itemHeader: "item-header" },
					toggle: { container: "toggle", icon: { active: "a", inactive: "i" } },
				},
			},
			"../../src/script/shared/icons.ts": {
				createIcon: () => createElement("span"),
			},
			"../../src/script/shared/index.ts": {
				ENDPOINTS: {
					messages: {
						conversations: "/conversations",
						history: (key) => `/history/${key}`,
						send: "/messages",
						clearModal: (key) => `/clear/${key}`,
						read: (key) => `/read/${key}`,
					},
				},
				request,
			},
			"../../src/script/views/base/core.ts": { default: Core },
		},
	);

	// 1. Reply fast path applies message + promotes conversation in 1 RTT.
	const replyView = Object.create(Messages.prototype);
	replyView.current = {
		id: "conversation-b",
		sequence: 4,
		revision: 4,
		unread: 0,
		peer: {
			id: "peer-b",
			name: "Peer B",
			available: true,
			replyable: true,
			deleted: false,
		},
	};
	replyView.conversations = new Map([
		[
			"conversation-a",
			{
				id: "conversation-a",
				sequence: 9,
				revision: 9,
				unread: 0,
				peer: { id: "peer-a", name: "Peer A" },
			},
		],
		["conversation-b", replyView.current],
	]);
	replyView.replyOperationId = "initial-op";
	const appended = [];
	replyView.history = {
		scrollTop: 0,
		scrollHeight: 250,
		querySelector: () => null,
		append: (...nodes) => appended.push(...nodes),
		replaceChildren: () => calls.push(["unexpected-replace"]),
	};
	replyView.loadMessagesButton = { classList: { toggle() {} } };
	replyView.messageCursor = null;
	replyView.replyTextarea = {
		value: "fast reply",
		focus: () => calls.push(["focus-fast"]),
	};
	replyView.replySubmit = { disabled: false };
	replyView.replySpinner = { dataset: { visible: "false" } };
	replyView.replyError = {
		textContent: "",
		classList: { add() {}, remove() {} },
	};
	replyView.renderConversations = () =>
		calls.push(["render-conversations", [...replyView.conversations.keys()]]);
	replyView.loadConversations = async () =>
		calls.push(["unexpected-load-conversations"]);
	replyView.openConversation = async () =>
		calls.push(["unexpected-open-conversation"]);
	postResult = {
		ok: true,
		created: true,
		conversation: {
			...replyView.current,
			sequence: 5,
			revision: 5,
		},
		message: {
			id: "msg-5",
			sequence: 5,
			body: "fast reply",
			mine: true,
			created: "2026-01-01T00:00:00Z",
		},
	};
	await replyView.sendReply({ preventDefault() {} });
	assert.equal(appended.length, 1);
	assert.equal(appended[0].dataset.message, "msg-5");
	assert.equal(replyView.current.sequence, 5);
	assert.equal(replyView.replyOperationId, "op-1");
	assert.deepEqual(
		[...replyView.conversations.keys()],
		["conversation-b", "conversation-a"],
	);
	assert.ok(!calls.some((call) => call[0].startsWith("unexpected-")));
	assert.ok(calls.some((call) => call[0] === "focus-fast"));

	// Sequence jump (concurrent peer message) falls back to load + open in parallel.
	let fallbackLoads = 0;
	let fallbackOpens = 0;
	replyView.loadConversations = async () => {
		fallbackLoads += 1;
	};
	replyView.openConversation = async () => {
		fallbackOpens += 1;
		return true;
	};
	postResult = {
		ok: true,
		created: true,
		conversation: {
			...replyView.current,
			sequence: 7,
			revision: 7,
		},
		message: {
			id: "msg-7",
			sequence: 7,
			body: "after peer reply",
			mine: true,
			created: "2026-01-01T00:00:01Z",
		},
	};
	await replyView.sendReply({ preventDefault() {} });
	assert.equal(fallbackLoads, 1);
	assert.equal(fallbackOpens, 1);

	// 2. init() prefetches preferred conversation history in parallel with conversations list.
	const control = () => ({
		dataset: {},
		disabled: false,
		value: "",
		textContent: "",
		scrollTop: 0,
		scrollHeight: 0,
		classList: { add() {}, remove() {}, toggle() {} },
		addEventListener() {},
		setAttribute() {},
		querySelector(selector) {
			if (selector === "[data-role='conversation-selector-label']")
				return control();
			if (selector === "textarea[name='body']") return control();
			if (selector === "[data-role='message-reply-error']") return control();
			if (selector === "button[type='submit']") return control();
			if (selector === "[data-role='icon']") return control();
			return null;
		},
		replaceChildren() {},
	});
	const controls = new Map([
		["[data-role='conversation-list']", control()],
		["[data-role='conversation-selector']", control()],
		["[data-role='mobile-clear-conversation']", control()],
		["[data-role='mobile-clear-conversation-container']", control()],
		["[data-role='message-history']", control()],
		["[data-role='message-header']", control()],
		["[data-action='load-conversations']", control()],
		["[data-action='load-messages']", control()],
		["[data-role='message-reply']", control()],
	]);
	const bootView = Object.create(Messages.prototype);
	bootView.mobile = false;
	bootView.elt = {
		dataset: { currentUser: "user-a" },
		addEventListener() {},
		querySelector: (selector) => controls.get(selector) ?? null,
	};
	const bootPromise = bootView.init();
	await new Promise((resolve) => setTimeout(resolve, 0));
	// Both GET requests must be in flight simultaneously before either resolves!
	assert.ok(getResolvers.has("/conversations"));
	assert.ok(getResolvers.has("/history/conversation-stored"));
	const storedConversation = {
		id: "conversation-stored",
		sequence: 1,
		revision: 1,
		unread: 0,
		peer: {
			id: "peer-s",
			name: "Stored Peer",
			available: true,
			replyable: true,
			deleted: false,
		},
	};
	getResolvers.get("/conversations")({
		ok: true,
		conversations: [storedConversation],
		cursor: null,
	});
	getResolvers.get("/history/conversation-stored")({
		ok: true,
		conversation: storedConversation,
		messages: [],
		cursor: null,
	});
	await bootPromise;
	assert.equal(bootView.current?.id, "conversation-stored");
	// History was only requested once (reused prefetched response).
	assert.equal(
		calls.filter(
			(call) => call[0] === "get" && call[1] === "/history/conversation-stored",
		).length,
		1,
	);
});

test("test_message_composer_reopen_passes_trigger_and_notifications_avoids_duplicate_link_nav", async (t) => {
	createBrowser(t);
	const { Modal } = await import("../../src/script/shared/modal.ts");
	const { MessageComposer } = await esmock.strict(
		"../../src/script/elements/messageComposer.ts",
		{
			"../../src/script/generated/styles.mjs": {
				STYLES: {
					modal: { wrapper: "", content: "", header: "", actions: "" },
					button: { close: "", submit: "" },
					input: "",
					textarea: "",
				},
			},
			"../../src/script/shared/icons.ts": {
				createIcon: () => ({ outerHTML: "" }),
			},
			"../../src/script/shared/index.ts": {
				ENDPOINTS: {
					messages: {
						send: "/l/messages",
						checkLink: "/l/messages/check-link",
					},
				},
				Modal,
				QueryLifecycle: class {
					begin(key) {
						return { key, signal: null };
					}
					isCurrent() {
						return true;
					}
					invalidate() {}
					destroy() {}
				},
				request: { post: async () => ({ ok: true }) },
			},
			"../../src/script/elements/combobox/index.ts": {
				FacetsBox: class {
					init() {}
					clear() {}
					destroy() {}
				},
			},
		},
	);
	const trigger = document.body.appendChild(document.createElement("button"));
	trigger.type = "button";
	const composer = new MessageComposer({
		operationId: () => "op-reopen",
	}).init();
	await composer.open(null, trigger);
	assert.equal(composer.modalController?.trigger, trigger);
	// Simulate the opening trigger click bubbling to document right after attach.
	trigger.dispatchEvent(new MouseEvent("click", { bubbles: true }));
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.ok(
		document.querySelector("[data-role='message-composer']"),
		"composer modal must not dismiss when opening trigger click bubbles to document",
	);
	await composer.close();
	composer.destroy();

	// Clicking directly on an <a> inside a notification option must not also assign window.location.href.
	let assignedHref = null;
	replaceGlobal(t, "window", {
		location: {
			set href(value) {
				assignedHref = value;
			},
		},
	});
	const { Notifications } = await loadNotifications({
		request: { get: async () => ({ ok: true }) },
		renderNotificationBadge() {},
		composer: () => ({ open() {} }),
	});
	const menu = Object.create(Notifications.prototype);
	menu.view = {};
	const anchor = { href: "https://example.test/messages/" };
	const option = { dataset: {}, querySelector: () => anchor };
	await menu._selectNotification(option, {
		target: { closest: (sel) => (sel === "a[href]" ? anchor : null) },
	});
	assert.equal(assignedHref, null);
	await menu._selectNotification(option, {
		target: { closest: () => null },
	});
	assert.equal(assignedHref, "https://example.test/messages/");
});

test("test_open_unread_conversation_boosts_message_polling", async (t) => {
	createBrowser(t);
	const { default: Messages } = await esmock.strict(
		"../../src/script/views/messages.ts",
		{
			"../../src/script/shared/index.ts": {
				ENDPOINTS: {
					messages: {
						history: (key) => `/history/${key}`,
						markRead: (key) => `/read/${key}`,
					},
				},
				request: {
					get: async () => ({
						ok: true,
						conversation: {
							id: "conv-unread",
							unread: 1,
							peer: { id: "peer-1", name: "Alex", deleted: false },
						},
						messages: [],
						cursor: null,
					}),
					post: async () => ({ ok: true }),
				},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: (cb) => cb(),
			},
		},
	);

	const boosts = [];
	const view = Object.create(Messages.prototype);
	view.mobile = false;
	view.conversations = new Map();
	view.PollingCoordinator = {
		boost: (id, options) => boosts.push({ id, options }),
	};
	view.rememberConversation = () => {};
	view.renderHeader = () => {};
	view.renderMessages = () => {};
	view.renderConversations = () => {};
	view.markRead = async () => {};

	const opened = await view.openConversation("conv-unread");
	assert.equal(opened, true);
	assert.equal(boosts.length, 1);
	assert.equal(boosts[0].id, "view:channel:messages");
	assert.equal(boosts[0].options.pollAfterMs, 2000);
});

test("test_capture_current_page_link_captures_open_task_active_tab_and_hides_unshareable_routes", async (t) => {
	const { window } = createBrowser(t, {
		url: "https://example.test/pages/page-1",
	});
	const { Modal } = await import("../../src/script/shared/modal.ts");
	const { QueryLifecycle } = await import(
		"../../src/script/shared/queryLifecycle.ts"
	);
	const { captureCurrentPageLink } = await esmock.strict(
		"../../src/script/elements/messageComposer.ts",
		{
			"../../src/script/generated/styles.mjs": {
				STYLES: {
					modal: { wrapper: "", content: "", header: "", actions: "" },
					button: { close: "", submit: "" },
					checkbox: { container: "", default: "", icon: "", label: "" },
					input: "",
					textarea: "",
				},
			},
			"../../src/script/shared/icons.ts": {
				createIcon: () => ({ outerHTML: "" }),
			},
			"../../src/script/shared/index.ts": {
				ENDPOINTS: {
					messages: {
						send: "/l/messages",
						checkLink: "/l/messages/check-link",
					},
				},
				Modal,
				QueryLifecycle,
				request: {
					get: async () => ({ ok: true }),
					post: async () => ({ ok: true }),
				},
			},
			"../../src/script/elements/combobox/index.ts": { FacetsBox: class {} },
		},
	);

	// 1. Page view with Document tab visible -> /pages/page-1?tab=document.
	document.body.innerHTML = `
		<main lp-view data-kind="page" data-key="page-1">
			<div id="tabs">
				<div id="info" lp-component data-tab="true" data-visible="false"></div>
				<div id="document" lp-component data-tab="true" data-visible="true"></div>
				<div id="tasks" lp-component data-tab="true" data-visible="false">
					<ul>
						<li lp-component data-kind="task" data-key="task-9" data-open="true"></li>
					</ul>
				</div>
			</div>
		</main>
	`;
	const view = { elt: document.querySelector("[lp-view]") };
	assert.equal(captureCurrentPageLink(view), "/pages/page-1?tab=document");

	// 2. Tasks tab visible with open task -> /tasks/task-9.
	document.getElementById("document").dataset.visible = "false";
	document.getElementById("tasks").dataset.visible = "true";
	assert.equal(captureCurrentPageLink(view), "/tasks/task-9");

	// 3. Tasks tab visible with no open task -> /pages/page-1?tab=tasks.
	document.querySelector("li[data-kind='task']").dataset.open = "false";
	assert.equal(captureCurrentPageLink(view), "/pages/page-1?tab=tasks");

	// 4. Navigated via /tasks/task-9 then switched to Document tab -> /pages/page-1?tab=document.
	window.history.replaceState({}, "", "/tasks/task-9");
	document.getElementById("tasks").dataset.visible = "false";
	document.getElementById("document").dataset.visible = "true";
	assert.equal(captureCurrentPageLink(view), "/pages/page-1?tab=document");

	// 5. Project view on desktop: #tabs active tab wins over sidebar #model-tasks.
	window.history.replaceState(
		{},
		"",
		"/projects/proj-1?model=m-1&completed=false",
	);
	document.body.innerHTML = `
		<main lp-view data-kind="project" data-key="proj-1">
			<div id="model-tasks" lp-component data-tab="true" data-visible="true"></div>
			<div id="tabs">
				<div id="tasks" lp-component data-tab="true" data-visible="true"></div>
			</div>
		</main>
	`;
	assert.equal(
		captureCurrentPageLink({ elt: document.querySelector("[lp-view]") }),
		"/projects/proj-1?model=m-1&completed=false&tab=tasks",
	);

	// 6. Unshareable & creator-only routes return null so the checkbox stays hidden.
	for (const hiddenPath of [
		"/messages",
		"/messages/",
		"/tools/reports/report-1",
		"/automations/auto-1",
		"/tools/api-plan/plan-1",
		"/users/login",
		"/offline",
		"/l/search-page",
	]) {
		window.history.replaceState({}, "", hiddenPath);
		assert.equal(
			captureCurrentPageLink({ elt: document.body }),
			null,
			`expected ${hiddenPath} to hide page-link checkbox`,
		);
	}
});

test("test_message_composer_page_link_checkbox_preflight_blocks_denied_and_sends_allowed_link", async (t) => {
	const { window } = createBrowser(t, {
		url: "https://example.test/pages/page-1",
	});
	document.body.innerHTML = `
		<main lp-view data-kind="page" data-key="page-1">
			<div id="tabs">
				<div id="document" lp-component data-tab="true" data-visible="true"></div>
			</div>
		</main>
	`;
	const { Modal } = await import("../../src/script/shared/modal.ts");
	const { QueryLifecycle } = await import(
		"../../src/script/shared/queryLifecycle.ts"
	);
	const checkCalls = [];
	const postPayloads = [];
	class StubFacetsBox {
		constructor(input) {
			this.input = input;
			this.selectedOptions = [];
		}
		init() {}
		clear() {
			this.selectedOptions = [];
		}
		addOption(option) {
			this.selectedOptions = [option];
		}
		select(option) {
			this.selectedOptions = option ? [option] : [];
			this.input.dispatchEvent(
				new CustomEvent("updated", {
					detail: { options: option ? { [option.id]: option } : {} },
				}),
			);
		}
		destroy() {}
	}
	const { MessageComposer } = await esmock.strict(
		"../../src/script/elements/messageComposer.ts",
		{
			"../../src/script/generated/styles.mjs": {
				STYLES: {
					modal: { wrapper: "", content: "", header: "", actions: "" },
					button: { close: "", submit: "" },
					checkbox: { container: "", default: "", icon: "", label: "" },
					input: "",
					textarea: "",
				},
			},
			"../../src/script/shared/icons.ts": {
				createIcon: () => {
					const span = document.createElement("span");
					return span;
				},
			},
			"../../src/script/shared/index.ts": {
				ENDPOINTS: {
					messages: {
						send: "/l/messages",
						checkLink: "/l/messages/check-link",
					},
				},
				Modal,
				QueryLifecycle,
				request: {
					async get(endpoint, params) {
						checkCalls.push([endpoint, params]);
						if (params.recipient === "user-denied") {
							return {
								ok: true,
								allowed: false,
								error: "Bob does not have permission to view this page.",
							};
						}
						return {
							ok: true,
							allowed: true,
							link: {
								path: params.url,
								label: "Field Notes · Document",
								kind: "page",
							},
						};
					},
					async post(endpoint, data) {
						postPayloads.push({
							endpoint,
							recipient: data.get("recipient"),
							body: data.get("body"),
							link_url: data.get("link_url"),
						});
						return { ok: true, created: true };
					},
				},
			},
			"../../src/script/elements/combobox/index.ts": {
				FacetsBox: StubFacetsBox,
			},
		},
	);

	const view = {
		elt: document.querySelector("[lp-view]"),
		operationId: () => "op-link-flow",
	};
	const composer = new MessageComposer(view).init();

	// Default open (e.g. from /messages) hides checkbox.
	await composer.open(null, null);
	assert.equal(
		composer.form.querySelector("[data-role='include-page-link']"),
		null,
	);
	await composer.close();

	// Creator-only route hides checkbox even when includePageLinkOption is true.
	window.history.replaceState({}, "", "/tools/reports/report-1");
	await composer.open(null, null, { includePageLinkOption: true });
	assert.equal(
		composer.form.querySelector("[data-role='include-page-link']"),
		null,
	);
	await composer.close();

	// Shareable route with includePageLinkOption shows checkbox.
	window.history.replaceState({}, "", "/pages/page-1");
	await composer.open(null, null, { includePageLinkOption: true });
	const checkbox = composer.form.querySelector(
		"[data-role='include-page-link']",
	);
	const preview = composer.form.querySelector(
		"[data-role='message-link-preview']",
	);
	const linkError = composer.form.querySelector(
		"[data-role='message-link-error']",
	);
	assert.ok(checkbox);

	// Checking before choosing a recipient stays checked with no error and no premature request.
	checkbox.checked = true;
	checkbox.dispatchEvent(new Event("change"));
	assert.equal(checkCalls.length, 0);
	assert.equal(linkError.classList.contains("hidden"), true);
	assert.equal(composer.submit.disabled, false);

	// Picking a denied recipient triggers checkLink, shows inline error, and blocks send.
	composer.recipient.select({
		id: "bob-page",
		recipient_key: "user-denied",
		name: "Bob",
	});
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(checkCalls.length, 1);
	assert.deepEqual(checkCalls[0], [
		"/l/messages/check-link",
		{ recipient: "user-denied", url: "/pages/page-1?tab=document" },
	]);
	assert.equal(linkError.classList.contains("hidden"), false);
	assert.equal(
		linkError.textContent,
		"Bob does not have permission to view this page.",
	);
	assert.equal(composer.submit.disabled, true);

	composer.body.value = "Take a look";
	await composer._submit({ preventDefault() {} });
	assert.equal(postPayloads.length, 0);

	// Unchecking clears the error and re-enables Send.
	checkbox.checked = false;
	checkbox.dispatchEvent(new Event("change"));
	assert.equal(linkError.classList.contains("hidden"), true);
	assert.equal(composer.submit.disabled, false);

	// Re-checking and switching to an allowed recipient shows preview and submits link_url.
	checkbox.checked = true;
	checkbox.dispatchEvent(new Event("change"));
	composer.recipient.select({
		id: "alice-page",
		recipient_key: "user-allowed",
		name: "Alice",
	});
	await new Promise((resolve) => setTimeout(resolve, 0));
	assert.equal(linkError.classList.contains("hidden"), true);
	assert.equal(preview.classList.contains("hidden"), false);
	assert.equal(preview.textContent, "Links to: Field Notes · Document");
	assert.equal(composer.submit.disabled, false);

	await composer._submit({ preventDefault() {} });
	assert.equal(postPayloads.length, 1);
	assert.deepEqual(postPayloads[0], {
		endpoint: "/l/messages",
		recipient: "user-allowed",
		body: "Take a look",
		link_url: "/pages/page-1?tab=document",
	});
	composer.destroy();
});

test("test_notifications_opens_composer_with_page_link_option_and_messages_renders_safe_links", async (t) => {
	createBrowser(t);
	const openedArgs = [];
	const { Notifications } = await loadNotifications({
		request: { get: async () => ({ ok: true }) },
		renderNotificationBadge() {},
		composer: () => ({
			open(...args) {
				openedArgs.push(args);
			},
		}),
	});
	const menu = Object.create(Notifications.prototype);
	menu.view = {};
	const option = { dataset: { action: "message-user" } };
	await menu._selectNotification(option, { preventDefault() {} });
	assert.deepEqual(openedArgs, [
		[null, option, { includePageLinkOption: true }],
	]);

	// Messages.renderMessages renders safe relative links with icon and ignores unsafe URLs.
	const iconsUsed = [];
	const { default: Messages } = await esmock.strict(
		"../../src/script/views/messages.ts",
		{
			"../../src/script/generated/styles.mjs": {
				STYLES: { link: { default: "link-default" } },
			},
			"../../src/script/shared/icons.ts": {
				createIcon: (name) => {
					iconsUsed.push(name);
					const span = document.createElement("span");
					span.dataset.icon = name;
					return span;
				},
			},
			"../../src/script/shared/index.ts": {
				ENDPOINTS: { messages: {} },
				request: {},
			},
			"../../src/script/shared/transitions.ts": {
				withTransition: (cb) => cb(),
			},
		},
	);
	const view = Object.create(Messages.prototype);
	view.history = document.createElement("div");
	view.loadMessagesButton = document.createElement("button");
	view.messageCursor = null;

	view.renderMessages([
		{
			id: "m-1",
			body: "See the document",
			mine: true,
			created: "2026-12-07T10:00:00Z",
			link: {
				path: "/pages/p-1?tab=document",
				label: "Field Notes · Document",
				kind: "page",
			},
		},
		{
			id: "m-2",
			body: "Filter link",
			mine: false,
			created: "2026-12-07T10:01:00Z",
			link: {
				path: "/filters/f-1",
				label: "Active Clients",
				kind: "filter",
			},
		},
		{
			id: "m-3",
			body: "Unsafe link ignored",
			mine: false,
			created: "2026-12-07T10:02:00Z",
			link: {
				path: "https://evil.example/phish",
				label: "Phish",
				kind: "page",
			},
		},
		{
			id: "m-4",
			body: "Protocol-relative ignored",
			mine: false,
			created: "2026-12-07T10:03:00Z",
			link: {
				path: "//evil.example/phish",
				label: "Phish 2",
				kind: "page",
			},
		},
	]);

	const linkRows = view.history.querySelectorAll("[data-role='message-link']");
	assert.equal(linkRows.length, 2);
	const firstAnchor = linkRows[0].querySelector("a");
	assert.equal(firstAnchor.getAttribute("href"), "/pages/p-1?tab=document");
	assert.equal(firstAnchor.textContent, "Field Notes · Document");
	const secondAnchor = linkRows[1].querySelector("a");
	assert.equal(secondAnchor.getAttribute("href"), "/filters/f-1");
	assert.equal(secondAnchor.textContent, "Active Clients");
	assert.deepEqual(iconsUsed, ["page", "filter.list"]);
});

test("test_messages_header_peer_link_and_cmd_enter_submit", async (t) => {
	const dom = createBrowser(t, {
		html: `
			<div lp-view data-kind="messages">
				<div data-role="message-header"></div>
				<form data-role="message-reply">
					<textarea name="body">Hello!</textarea>
					<p data-role="message-reply-error" class="hidden"></p>
					<button type="submit"><span data-role="icon"></span></button>
				</form>
			</div>
		`,
	});
	const { default: Messages } = await import(
		"../../src/script/views/messages.ts"
	);
	const view = Object.create(Messages.prototype);
	view.header = document.querySelector("[data-role='message-header']");
	view.replyForm = document.querySelector("[data-role='message-reply']");
	view.replyTextarea = view.replyForm.querySelector("textarea");
	view.replyError = view.replyForm.querySelector(
		"[data-role='message-reply-error']",
	);
	view.replySubmit = view.replyForm.querySelector("button[type='submit']");
	view.replySpinner = view.replySubmit.querySelector("[data-role='icon']");

	// 1. Viewable peer renders clickable link.
	view.current = {
		id: "conv-1",
		peer: {
			id: "u-2",
			name: "Casey",
			available: true,
			replyable: true,
			deleted: false,
			page_url: "/pages/casey-key",
		},
		unread: 0,
		revision: 1,
	};
	view.renderHeader();
	const link = view.header.querySelector("a[data-role='message-peer-link']");
	assert.ok(link);
	assert.equal(link.getAttribute("href"), "/pages/casey-key");
	assert.equal(link.textContent, "Casey");

	// 2. Non-viewable peer renders plain text span (no anchor).
	view.current.peer.page_url = null;
	view.renderHeader();
	assert.equal(view.header.querySelector("a"), null);
	assert.equal(view.header.textContent, "Casey");

	// 3. Deleted peer renders plain text "(deleted)" even if page_url were set.
	view.current.peer.deleted = true;
	view.current.peer.page_url = "/pages/casey-key";
	view.renderHeader();
	assert.equal(view.header.querySelector("a"), null);
	assert.equal(view.header.textContent, "Casey (deleted)");

	// 4. CreateNote Cmd/Ctrl+Enter triggers form.requestSubmit().
	const noteForm = document.createElement("form");
	noteForm.innerHTML = `<textarea name="body">Quick note</textarea>`;
	document.body.append(noteForm);
	let submitted = 0;
	noteForm.requestSubmit = () => {
		submitted += 1;
	};
	const { CreateNote } = await import("../../src/script/widgets/note.ts");
	const noteWidget = Object.create(CreateNote.prototype);
	noteWidget.target = noteForm;
	noteWidget._keydown = CreateNote.prototype._keydown.bind(noteWidget);
	noteForm.addEventListener("keydown", noteWidget._keydown);
	noteForm.querySelector("textarea").dispatchEvent(
		new dom.window.KeyboardEvent("keydown", {
			key: "Enter",
			metaKey: true,
			bubbles: true,
		}),
	);
	assert.equal(submitted, 1);
});
