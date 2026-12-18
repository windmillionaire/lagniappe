import { STYLES } from "../generated/styles.mjs";
import { createIcon } from "../shared/icons.ts";
import { ENDPOINTS, request } from "../shared/index.ts";
import { renderNotificationBadge } from "../shared/notificationState.ts";
import { withTransition } from "../shared/transitions.ts";
import type { NotificationState } from "../types/api.d.ts";
import type { ComboboxOptionElement } from "./combobox/combobox.ts";
import { Dropdown, type DropdownItem } from "./combobox/dropdown.ts";
import type { ComposerView } from "./messageComposer.ts";

const CLEAR_ALL_KEY = "__clear_all_notifications__";

interface NotificationOption extends DropdownItem {
	key: string | null;
	action?: string | null;
	cursor?: string | null;
}

interface PanelFocusSnapshot {
	key: string | null;
	action: string | null;
	tagName: string;
}

type NotificationView = ComposerView & { online?: boolean };

function clickTarget(event: MouseEvent | null) {
	const target = event?.target;
	return target && "closest" in target && typeof target.closest === "function"
		? (target as Pick<Element, "closest">)
		: null;
}

const _RELATIVE_TIME =
	typeof Intl !== "undefined" && typeof Intl.RelativeTimeFormat === "function"
		? new Intl.RelativeTimeFormat(undefined, {
				numeric: "auto",
				style: "short",
			})
		: null;

function formatRelativeTime(iso: string): string | null {
	const parsed = Date.parse(iso);
	if (Number.isNaN(parsed)) return null;
	const diffSeconds = Math.round((parsed - Date.now()) / 1000);
	const absSeconds = Math.abs(diffSeconds);
	if (absSeconds < 45) return "Just now";
	const units: Array<[Intl.RelativeTimeFormatUnit, number]> = [
		["year", 31536000],
		["month", 2592000],
		["week", 604800],
		["day", 86400],
		["hour", 3600],
		["minute", 60],
	];
	for (const [unit, seconds] of units) {
		if (absSeconds >= seconds) {
			const value = Math.round(diffSeconds / seconds);
			if (_RELATIVE_TIME) return _RELATIVE_TIME.format(value, unit);
			const absValue = Math.abs(value);
			return value < 0
				? `${absValue} ${unit}${absValue === 1 ? "" : "s"} ago`
				: `in ${absValue} ${unit}${absValue === 1 ? "" : "s"}`;
		}
	}
	return "Just now";
}

function applyRelativeTimes(root: ParentNode | null | undefined) {
	if (!root || typeof root.querySelectorAll !== "function") return;
	for (const timeEl of root.querySelectorAll<HTMLTimeElement>(
		"time[data-role='notification-time'][datetime]",
	)) {
		const iso = timeEl.getAttribute("datetime");
		if (!iso) continue;
		const formatted = formatRelativeTime(iso);
		if (formatted) timeEl.textContent = formatted;
	}
}

export class Notifications {
	declare view: NotificationView;
	declare dropdown: Dropdown | null;
	declare button: HTMLElement | null;
	declare count: HTMLElement | null;
	declare notifications: NotificationOption[];
	declare loaded: boolean;
	declare loading: boolean;
	declare stale: boolean;
	declare menuOpen: boolean;
	declare state: NotificationState | null;
	declare localMutation: boolean;
	declare _clearing: boolean;
	declare _refreshPromise: Promise<boolean> | null;
	declare _stateUpdatedDuringMutation: boolean;

	constructor(view: NotificationView) {
		this.view = view;
		this.dropdown = null;
		this.button = document.querySelector("[data-role='notifications']");
		this.count = document.querySelector("[data-role='notification-count']");
		this.notifications = [];
		this.loaded = false;
		this.loading = false;
		this.stale = false;
		this.menuOpen = false;
		this.state = null;
		this.localMutation = false;
		this._clearing = false;
		this._refreshPromise = null;
		this._stateUpdatedDuringMutation = false;

		this._selectNotification = this._selectNotification.bind(this);
		this._clearNotifications = this._clearNotifications.bind(this);
		this._closeOnNotificationClick = this._closeOnNotificationClick.bind(this);
		this._notificationState = this._notificationState.bind(this);
	}

	get visible() {
		return this.button?.dataset.visible === "true";
	}

	set visible(value: boolean) {
		if (!this.button) return;
		const visible = Boolean(value);
		this.button.dataset.visible = visible ? "true" : "false";
		this.button.setAttribute("aria-hidden", visible ? "false" : "true");
		this.button.tabIndex = visible ? 0 : -1;
	}

	init(notifications: NotificationOption[] = []) {
		if (!this.button) return;

		this.notifications = this.notifications.concat(notifications);
		this.loaded = notifications.length > 0;
		this.state = window.__NOTIFICATION_STATE__ || null;
		this.dropdown = new Dropdown(this.button).init({
			items: [],
			triggerRole: null,
			popupRole: "dialog",
			optionRole: "group",
			loadOptions: () => {
				this._ensureLoadedInBackground();
				return this._dropdownItems();
			},
			emptyHtml: () => this._emptyNoticeHtml(),
			onShow: () => {
				this.menuOpen = true;
				if (
					!this.loading &&
					this.dropdown?.panel?.querySelector("[data-role='loading']")
				) {
					this._updateDropdown();
				}
			},
			onHide: () => {
				this.menuOpen = false;
			},
			placement: "bottom-end",
			styles: {
				panel: `${STYLES.dropdown.panel} w-80 max-w-[calc(100vw-1rem)] sm:w-96`,
			},
		});
		this._updateCount();
		window.addEventListener("notification-state", this._notificationState);
	}

	async _notificationState(event: CustomEvent<NotificationState>) {
		const next = event?.detail;
		if (!next || next.miss) return;
		const changed = Boolean(
			this.state &&
				(this.state.generation !== next.generation ||
					this.state.revision !== next.revision),
		);
		this.state = { ...next };
		if (this.localMutation) {
			this._stateUpdatedDuringMutation = true;
		}
		if (changed && this.loaded && !this.localMutation) this.stale = true;
		this._updateCount();
		if (this.stale && this.menuOpen) await this.refresh();
	}

	_ensureLoadedInBackground() {
		if (this.loaded && !this.stale) return;
		if (!this.loaded) this.loading = true;
		void this.refresh();
	}

	upsertNotification(html: string) {
		if (!this.dropdown || !html) return;
		if (!this.loaded) {
			this.stale = true;
			return;
		}

		const option = this._notificationOption(html);
		const index = option.key
			? this.notifications.findIndex((item) => item.key === option.key)
			: -1;

		if (index >= 0) {
			this.notifications.splice(index, 1, option);
		} else {
			this.notifications.splice(0, 0, option);
		}
		this._updateDropdown();
	}

	refresh(): Promise<boolean> {
		if (!this.dropdown) return Promise.resolve(false);
		if (this._refreshPromise) return this._refreshPromise;

		const pending = (async () => {
			// A click during recovery belongs to the pending health cycle, not its
			// previous offline snapshot. Do not require a second click to load.
			if (!this.view.online) await window.__CONNECTIVITY_READY__;
			if (!this.dropdown || !this.view.online) return false;

			const response = await request.get(ENDPOINTS.notifications);
			if (!response?.ok || response.html == null) return false;

			this.notifications =
				typeof response.html === "string"
					? []
					: this._optionsFromHtml(response.html);
			this.loaded = true;
			this.stale = false;
			this.loading = false;
			this._updateDropdown();
			return true;
		})().finally(() => {
			if (this._refreshPromise === pending) {
				this._refreshPromise = null;
			}
			if (this.loading) {
				this.loading = false;
				if (this.dropdown && (this.menuOpen || this.dropdown.panelOpen)) {
					this._updateDropdown();
				}
			}
		});
		this._refreshPromise = pending;
		return pending;
	}

	_hasNotificationContent() {
		return this.notifications.some(
			(item) =>
				(item.key && !item.key.startsWith("__")) ||
				item.action === "open-messages",
		);
	}

	_emptyNoticeHtml() {
		if (this._hasNotificationContent()) return "";
		if (this.loading && !this.loaded) {
			const className = STYLES.dropdown.empty || "";
			return `<div role="status" data-role="loading" class="${className}">Loading notifications…</div>`;
		}
		const hasAction = this.notifications.some(
			(item) => item.action === "message-user",
		);
		const className = hasAction
			? STYLES.dropdown.emptyWithAction || ""
			: STYLES.dropdown.empty || "";
		return `<div role="status" data-role="empty" class="${className}">No unread notifications</div>`;
	}

	_optionsFromHtml(html: ParentNode) {
		return Array.from(
			html.querySelectorAll<HTMLElement>("[role='option'], [role='group']"),
		).map((option) => {
			const normalized = this._normalizeOptionElement(option);
			return this._notificationOption(
				normalized.outerHTML,
				normalized.dataset.key,
			);
		});
	}

	_notificationOption(
		html: string,
		key: string | null = null,
	): NotificationOption {
		const element = this._htmlOption(html);
		if (element) applyRelativeTimes(element);
		return {
			key: key || element?.dataset.key || null,
			action: element?.dataset.action || null,
			cursor: element?.dataset.cursor || null,
			html: element?.outerHTML || html,
			onClick: this._selectNotification,
			closeOnClick: this._closeOnNotificationClick,
		};
	}

	_dropdownItems() {
		if (!this.notifications.length) return [];
		const messageUser = this.notifications.find(
			(item) => item.action === "message-user",
		);
		const messageAggregate = this.notifications.find(
			(item) => item.action === "open-messages",
		);
		const settingsItem = this.notifications.find(
			(item) => item.action === "notification-settings",
		);
		const leading = [messageUser, messageAggregate].filter(
			(item) => item !== undefined,
		);
		const trailing = settingsItem ? [settingsItem] : [];
		const remaining = this.notifications.filter(
			(item) => !leading.includes(item) && !trailing.includes(item),
		);
		const hasOrdinary = this.notifications.some(
			(item) => item.key && !item.key.startsWith("__"),
		);
		if (!hasOrdinary || this.button?.dataset?.readonly === "true")
			return [...leading, ...remaining, ...trailing];
		return [...leading, this._clearAllOption(), ...remaining, ...trailing];
	}

	_clearAllOption(): NotificationOption {
		return {
			key: CLEAR_ALL_KEY,
			html: `
				<div role="group"
					data-key="${CLEAR_ALL_KEY}"
					data-action="clear-notifications">
					<button type="button"
						class="${STYLES.dropdown.option.action} border-y border-base-light !rounded-none bg-base-bg text-delete-default">
						${createIcon("trash.inactive", STYLES.dropdown.icon).outerHTML}
						<span data-role="label">Clear all notifications</span>
					</button>
				</div>
			`,
			onClick: this._clearNotifications,
			closeOnClick: false,
		};
	}

	_normalizeOptionElement(element: HTMLElement): HTMLElement {
		if (element.tagName === "BUTTON") {
			const wrapper = document.createElement("div");
			wrapper.setAttribute("role", "group");
			for (const attr of ["data-key", "data-action", "data-cursor"]) {
				const value = element.getAttribute(attr);
				if (value !== null) {
					wrapper.setAttribute(attr, value);
					element.removeAttribute(attr);
				}
			}
			element.removeAttribute("role");
			wrapper.appendChild(element.cloneNode(true));
			return wrapper;
		}
		element.setAttribute("role", "group");
		return element;
	}

	_htmlOption(html: string) {
		const template = document.createElement("template");
		template.innerHTML = String(html || "").trim();
		const element = template.content.querySelector<HTMLElement>(
			"[role='option'], [role='group']",
		);
		return element ? this._normalizeOptionElement(element) : null;
	}

	async _selectNotification(
		option: ComboboxOptionElement,
		event: MouseEvent | null,
	) {
		const target = clickTarget(event);
		const action = option?.dataset?.action;
		if (action === "message-user") {
			event?.preventDefault();
			const { ensureMessageComposer } = await import("./messageComposer.ts");
			void ensureMessageComposer(this.view).open(null, option, {
				includePageLinkOption: true,
			});
			return;
		}
		if (action === "load-notifications") {
			event?.preventDefault();
			await this._loadOlder(option.dataset.cursor);
			return;
		}
		const deleteButton = target?.closest<HTMLElement>(
			"[data-action='delete-notification']",
		);
		if (deleteButton) {
			event?.preventDefault();
			event?.stopPropagation();
			await this._deleteNotification(deleteButton.dataset.key);
			return;
		}

		const key = option?.dataset?.key;
		const isOrdinary = Boolean(key && !key.startsWith("__"));
		const link =
			target?.closest<HTMLAnchorElement>("a[href]") ??
			option.querySelector<HTMLAnchorElement>("a[href]");
		if (isOrdinary && link && this.button?.dataset?.readonly !== "true") {
			this._dismissOnNavigate(key);
		}
		if (target?.closest<HTMLAnchorElement>("a[href]")) return;

		if (link) window.location.href = link.href;
	}

	_dismissOnNavigate(key?: string) {
		if (!key) return;
		this.notifications = this.notifications.filter((item) => item.key !== key);
		if (
			this.state &&
			typeof this.state.count === "number" &&
			this.state.count > 0
		) {
			this.state = { ...this.state, count: this.state.count - 1 };
		}
		this._updateCount();
		void request.delete(ENDPOINTS.activity(key), null, {
			keepalive: true,
			replaceErrorPage: false,
		});
	}

	_closeOnNotificationClick(
		_option: ComboboxOptionElement,
		event: MouseEvent | null,
	) {
		return !clickTarget(event)?.closest("[data-action='delete-notification']");
	}

	_setClearButtonPending(pending: boolean) {
		const button = this.dropdown?.panel?.querySelector<HTMLButtonElement>(
			"[data-action='clear-notifications'] button",
		);
		if (!button) return;
		button.disabled = pending;
		if (pending) button.setAttribute("aria-busy", "true");
		else button.removeAttribute("aria-busy");
		const label =
			button.querySelector<HTMLElement>("[data-role='label']") ??
			button.querySelector<HTMLElement>(":scope > span:not(.icon)");
		if (label) {
			label.textContent = pending ? "Clearing…" : "Clear all notifications";
		}
	}

	async _clearNotifications() {
		if (this._clearing) return;
		if (
			!this.notifications.some((item) => item.key && !item.key.startsWith("__"))
		)
			return;

		this._clearing = true;
		this.localMutation = true;
		this._stateUpdatedDuringMutation = false;
		this._setClearButtonPending(true);
		try {
			const response = await request.delete(ENDPOINTS.notifications);
			if (!response?.ok) return;

			this.notifications = this.notifications.filter(
				(item) =>
					item.action === "message-user" ||
					item.action === "open-messages" ||
					(Boolean(item.key?.startsWith("__")) &&
						item.action !== "load-notifications"),
			);
			if (
				!this._stateUpdatedDuringMutation &&
				!this.notifications.some((item) => item.action === "open-messages")
			) {
				this.state = null;
			}
			this.loaded = true;
			this.stale = false;
			this._updateDropdown();
		} finally {
			this._clearing = false;
			this.localMutation = false;
			this._setClearButtonPending(false);
		}
	}

	async _loadOlder(cursor?: string) {
		if (!cursor || !this.view.online) return;
		const response = await request.get(ENDPOINTS.notifications, { cursor });
		if (!response?.ok || !response.html) return;
		const loaded = this._optionsFromHtml(response.html);
		const older = loaded.filter(
			(item) => item.key && !item.key.startsWith("__"),
		);
		const next = loaded.find((item) => item.action === "load-notifications");
		const existing = this.notifications.filter(
			(item) => item.action !== "load-notifications",
		);
		const keys = new Set(existing.map((item) => item.key));
		for (const item of older) {
			if (!keys.has(item.key)) existing.push(item);
		}
		if (next) existing.push(next);
		this.notifications = existing;
		this._updateDropdown();
	}

	async _deleteNotification(key?: string) {
		if (!key) return;

		this.localMutation = true;
		const response = await request
			.delete(ENDPOINTS.activity(key))
			.finally(() => {
				this.localMutation = false;
			});
		if (!response?.ok) return;

		this.notifications = this.notifications.filter((item) => item.key !== key);
		this.stale = false;
		this._updateDropdown();
	}

	_capturePanelFocus(panel: HTMLElement | null): PanelFocusSnapshot | null {
		if (!panel) return null;
		const active = document.activeElement;
		if (!(active instanceof HTMLElement) || !panel.contains(active)) {
			return null;
		}
		const group = active.closest<HTMLElement>("[data-key]");
		return {
			key: group?.dataset.key ?? null,
			action: active.dataset.action ?? null,
			tagName: active.tagName,
		};
	}

	_restorePanelFocus(panel: HTMLElement, snapshot: PanelFocusSnapshot | null) {
		if (!snapshot?.key) return;
		const group = Array.from(
			panel.querySelectorAll<HTMLElement>("[data-key]"),
		).find((el) => el.dataset.key === snapshot.key);
		if (!group) return;
		const candidate =
			(snapshot.action
				? Array.from(group.querySelectorAll<HTMLElement>("[data-action]")).find(
						(el) => el.dataset.action === snapshot.action,
					)
				: null) ??
			group.querySelector<HTMLElement>(
				`${snapshot.tagName.toLowerCase()}, button, a[href]`,
			);
		candidate?.focus?.({ preventScroll: true });
	}

	_updateDropdown() {
		const { dropdown } = this;
		if (!dropdown) return;

		const items = this._dropdownItems();
		this._updateCount();
		if (!this.menuOpen && !dropdown.panelOpen) {
			dropdown.items = items;
			return;
		}
		void withTransition(
			() => {
				const panel = dropdown.panel ?? null;
				const scrollTop = panel?.scrollTop ?? 0;
				const focusState = this._capturePanelFocus(panel);
				dropdown.updateOptions(items);
				if (panel && dropdown.panelOpen) {
					applyRelativeTimes(panel);
					panel.scrollTop = scrollTop;
					this._restorePanelFocus(panel, focusState);
				}
			},
			{
				label: "notifications:update-open-menu",
			},
		);
	}

	_updateCount() {
		const projected = Number(this.state?.count);
		const count = Number.isInteger(projected)
			? projected
			: this.loaded
				? this.notifications.filter(
						(item) => item.key && !item.key.startsWith("__"),
					).length
				: 0;
		renderNotificationBadge(count);
	}

	destroy() {
		this._refreshPromise = null;
		this.loading = false;
		this._clearing = false;
		window.removeEventListener("notification-state", this._notificationState);
		this.dropdown?.destroy?.();
		this.dropdown = null;
	}
}
