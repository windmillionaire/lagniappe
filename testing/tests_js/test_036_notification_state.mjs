import assert from "node:assert/strict";
import { registerHooks } from "node:module";
import { test } from "node:test";
import esmock from "esmock";
import { createBrowser } from "../utility/js/environment.mjs";

registerHooks({
	load(url, context, nextLoad) {
		if (url.endsWith(".css")) {
			return { format: "module", source: "", shortCircuit: true };
		}
		return nextLoad(url, context);
	},
});

test("test_notification_state_updates_badge_and_reports_cache_miss", async (t) => {
	createBrowser(t, {
		html: `
			<button data-role="notifications" data-visible="false" aria-hidden="true">
				<span data-role="notification-count">0</span>
			</button>
		`,
	});
	const captured = [];
	const captureError = t.mock.fn((...args) => captured.push(args));
	const { applyNotificationState, applyNotificationStateHeader } =
		await esmock.strict("../../src/script/shared/notificationState.ts", {
			"../../src/script/shared/errors.ts": { captureError },
		});
	const events = [];
	window.addEventListener("notification-state", (event) => events.push(event));
	const button = document.querySelector("[data-role='notifications']");
	const count = document.querySelector("[data-role='notification-count']");

	const miss = applyNotificationState(
		'{"generation":null,"revision":null,"count":null}',
	);
	assert.equal(miss?.miss, true, "Cache miss was not reported");
	assert.equal(
		button.dataset.visible,
		"false",
		"Cache miss changed the last rendered badge visibility",
	);
	assert.equal(
		count.textContent,
		"0",
		"Cache miss changed the last rendered badge count",
	);

	const applied = applyNotificationStateHeader(
		new Headers({
			"X-Lagniappe-Notification-State":
				'{"generation":"generation-a","revision":4,"count":3}',
		}),
	);
	assert.equal(applied?.miss, false);
	assert.equal(window.__NOTIFICATION_STATE__?.revision, 4);
	assert.equal(count.textContent, "3");
	assert.equal(button.dataset.visible, "true");
	assert.equal(button.getAttribute("aria-hidden"), "false");
	assert.equal(button.tabIndex, 0);
	assert.equal(button.getAttribute("aria-label"), "Notifications: 3");
	assert.equal(
		events.length,
		2,
		"Notification state was not published for miss and warm states",
	);
	assert.equal(
		events.at(-1).detail.count,
		3,
		"Warm notification count was not published to lazy consumers",
	);

	const before = window.__NOTIFICATION_STATE__;
	assert.equal(applyNotificationState('{"revision":"bad"}'), null);
	assert.equal(
		window.__NOTIFICATION_STATE__,
		before,
		"Invalid notification state replaced the accepted cursor",
	);
	applyNotificationState('{"revision":"still-bad"}');
	assert.equal(
		captured.length,
		1,
		"Invalid notification state was not captured exactly once",
	);
	assert.equal(captured[0][2]?.context, "notification-state-contract");
});

test("test_nav_menu_lazy_unread_messages_dot_and_throttle", async (t) => {
	const dom = createBrowser(t, {
		html: `
			<div data-role="nav-menu">
				<button type="button" data-role="nav-menu-trigger" aria-expanded="false">Menu</button>
				<div id="nav-menu-panel" data-role="nav-menu-panel" popover="auto" role="menu">
					<a href="/messages" role="menuitem" data-role="nav-messages-link" data-unread-route="/l/messages/unread">
						<span>Messages</span>
						<span data-role="messages-unread-dot" data-visible="false"></span>
					</a>
				</div>
			</div>
		`,
	});

	let fetchCount = 0;
	let serverUnread = true;
	dom.window.fetch = async (url) => {
		if (url === "/l/messages/unread") {
			fetchCount += 1;
			return {
				ok: true,
				json: async () => ({
					has_unread: serverUnread,
					unread: serverUnread ? 2 : 0,
				}),
			};
		}
		return { ok: false };
	};
	globalThis.fetch = dom.window.fetch;

	window.__INITIALIZED__ = true;
	const { installNavMenu } = await esmock.strict("../../src/script/main.ts", {
		"../../src/script/shared/analytics.ts": {
			analytics: { view() {} },
		},
		"../../src/script/shared/connectivity.ts": {
			connectivity: {
				hidden: false,
				online: true,
				snapshot: () => ({
					browser: "online",
					server: "unknown",
					visibility: "visible",
					controller: "uncontrolled",
				}),
				transition() {
					return false;
				},
				update() {
					return false;
				},
			},
		},
		"../../src/script/shared/upstreamUnavailable.ts": {
			installUpstreamUnavailableBanner() {},
		},
		"../../src/script/shared/user.ts": {
			updateUserData() {},
		},
		"../../src/script/viewRegistry.ts": {
			loadView: async () => null,
		},
	});
	installNavMenu();

	const panel = document.querySelector("#nav-menu-panel");
	const link = panel.querySelector("[data-role='nav-messages-link']");
	const dot = panel.querySelector("[data-role='messages-unread-dot']");

	// Opening menu lazily checks unread and shows dot.
	const openEvent = new dom.window.Event("toggle", { bubbles: false });
	openEvent.newState = "open";
	panel.dispatchEvent(openEvent);
	await new Promise((r) => setTimeout(r, 10));
	assert.equal(fetchCount, 1);
	assert.equal(dot.dataset.visible, "true");
	assert.equal(link.getAttribute("aria-label"), "Messages (unread)");

	// Immediate second open is throttled (no duplicate fetch).
	panel.dispatchEvent(openEvent);
	await new Promise((r) => setTimeout(r, 10));
	assert.equal(fetchCount, 1);

	// Notification-state update invalidates throttle; next open refreshes to false.
	serverUnread = false;
	dom.window.dispatchEvent(new dom.window.CustomEvent("notification-state"));
	panel.dispatchEvent(openEvent);
	await new Promise((r) => setTimeout(r, 10));
	assert.equal(fetchCount, 2);
	assert.equal(dot.dataset.visible, "false");
	assert.equal(link.getAttribute("aria-label"), null);
});

test("test_notifications_dismisses_on_navigate_and_formats_relative_time", async (t) => {
	createBrowser(t, {
		html: `
			<div>
				<button id="notif-btn" type="button" data-readonly="false"></button>
			</div>
		`,
	});

	const deletedCalls = [];
	const { Notifications } = await esmock(
		"../../src/script/elements/notifications.ts",
		{
			"../../src/script/shared/index.ts": {
				ENDPOINTS: {
					notifications: "/l/notifications",
					activity: (key) => `/l/activity/${key}`,
				},
				request: {
					delete: async (url, body, options) => {
						deletedCalls.push({ url, body, options });
						return { ok: true };
					},
					get: async () => ({ ok: true, html: "" }),
				},
			},
		},
	);

	const recentIso = new Date(Date.now() - 5 * 60 * 1000).toISOString();
	const instance = new Notifications({ online: true });
	instance.button = document.querySelector("#notif-btn");
	instance.state = { count: 1, unread_messages: 0, epoch: 1 };
	const optionObj = instance._notificationOption(
		`<div role="option" data-key="act-1">
			<a href="/pages/p1" data-role="target">Pump Room</a>
			<time data-role="notification-time" datetime="${recentIso}">old text</time>
		</div>`,
		"act-1",
	);
	assert.ok(!optionObj.html.includes("old text"));

	instance.notifications = [optionObj];
	const optionEl = document.createElement("div");
	optionEl.dataset.key = "act-1";
	optionEl.innerHTML = `<a href="/pages/p1" data-role="target">Pump Room</a>`;
	const anchor = optionEl.querySelector("a");

	await instance._selectNotification(optionEl, { target: anchor });

	assert.equal(deletedCalls.length, 1);
	assert.equal(deletedCalls[0].url, "/l/activity/act-1");
	assert.equal(deletedCalls[0].options.keepalive, true);
	assert.equal(instance.notifications.length, 0);
	assert.equal(instance.state.count, 0);
});
