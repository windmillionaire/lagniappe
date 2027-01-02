import {
	BaseList,
	type ListAttributes,
	type ListHtml,
	listHtml,
} from "../../elements/base/baseList.ts";
import { Dropdown, type DropdownMenu } from "../../elements/combobox/index.ts";
import { STYLES } from "../../generated/styles.mjs";
import type { ENDPOINTS } from "../../shared/endpoints.ts";
import { setIcon } from "../../shared/icons.ts";
import { request } from "../../shared/index.ts";
import type {
	OfflineMutationRecord,
	OfflineQueue,
	QueueContext,
} from "../../shared/offlineQueue.ts";
import { QueryLifecycle } from "../../shared/queryLifecycle.ts";
import { localStore } from "../../shared/storage.ts";
import { withTransition } from "../../shared/transitions.ts";
import { newOperationId } from "../../shared/utilities.ts";
import type { RequestResult } from "../../types/api.d.ts";
import type Core from "../../views/base/core.ts";

type TaskListAttributes = ListAttributes & {
	component: ListAttributes["component"] & { elt: HTMLElement };
	view: Pick<Core, "addFlash" | "offlineQueue" | "ensureOfflineQueue"> & {
		online: boolean;
		showToast?: Core["showToast"];
		syncHomeSectionState?(component: TaskListAttributes["component"]): void;
		_refreshHomeWidget?(
			component: TaskListAttributes["component"],
			widget: HomeTaskList,
		): Promise<boolean>;
	};
	endpoints: ReturnType<typeof ENDPOINTS.HomeTaskList>;
};

const TASK_SCOPES = ["overdue", "due", "unscheduled"] as const;
type TaskScope = (typeof TASK_SCOPES)[number];

const TASK_SCOPE_EMPTY_TEXT: Record<TaskScope, string> = {
	overdue: "No overdue tasks.",
	due: "No tasks due in the next 7 days.",
	unscheduled: "No unscheduled tasks.",
};

function parseTaskScope(value: unknown): TaskScope | null {
	return TASK_SCOPES.find((scope) => scope === value) ?? null;
}

interface HomeTaskResult {
	count?: number;
	removed?: boolean;
	name?: string;
	scheduled?: boolean;
	overdue?: boolean;
	completed?: boolean;
	recurring?: boolean;
}

const WEEKDAY_NAMES = [
	"sunday",
	"monday",
	"tuesday",
	"wednesday",
	"thursday",
	"friday",
	"saturday",
] as const;
type Weekday = (typeof WEEKDAY_NAMES)[number];
type PostponeValue =
	"tomorrow" | `this-week-${Weekday}` | `next-week-${Weekday}` | null;

function _toDateStr(offset = 0) {
	const d = new Date();
	d.setDate(d.getDate() + offset);
	return d.toLocaleDateString("sv-SE");
}
function _dateInfo(dateStr: string) {
	const today = _toDateStr();

	if (dateStr === today) return { label: "Today", due: "today" };
	if (dateStr === _toDateStr(1)) return { label: "Tomorrow", due: "future" };
	if (dateStr === _toDateStr(-1)) return { label: "Yesterday", due: "past" };

	const [year, month, day] = dateStr.split("-").map(Number);
	const currentYear = new Date().getFullYear();
	const label = new Date(year, month - 1, day).toLocaleDateString("en-US", {
		month: "short",
		day: "numeric",
		...(year === currentYear ? {} : { year: "numeric" }),
	});
	return { label, due: dateStr < today ? "past" : "future" };
}

function _isOverdueDate(dueDate: string) {
	return Boolean(dueDate) && dueDate < _toDateStr();
}

function _isWithinHomeTaskWindow(dueDate: string) {
	if (!dueDate) return false;
	return dueDate >= _toDateStr() && dueDate <= _toDateStr(7);
}

function _insertSorted(container: HTMLElement, task: HTMLElement) {
	const dueDate = task.dataset.dueDate || "";

	for (const item of container.querySelectorAll<HTMLElement>("[lp-entity]")) {
		const itemDueDate = item.dataset.dueDate || "";
		if (!dueDate) {
			if (!itemDueDate) {
				item.before(task);
				return;
			}
			continue;
		}
		if (!itemDueDate || itemDueDate > dueDate) {
			item.before(task);
			return;
		}
	}
	container.append(task);
}

const _postponeMenu = (
	dropdown: Dropdown,
	postpone: (value: PostponeValue) => void,
): DropdownMenu => {
	let showingNextWeek = false;
	let showingThisWeek = false;
	let returnFocusIndex = 0;
	const weekdayFormatter = new Intl.DateTimeFormat(undefined, {
		weekday: "long",
	});
	const dateFormatter = new Intl.DateTimeFormat(undefined, {
		day: "numeric",
		month: "short",
	});
	const hasDaysLeftThisWeek = new Date().getDay() !== 0;

	const primaryItems = [
		{
			name: "Tomorrow",
			icon: "tomorrow",
			kind: "task",
			onClick: () => postpone("tomorrow"),
		},
		...(hasDaysLeftThisWeek
			? [
					{
						name: "This Week…",
						icon: "weekend",
						kind: "task",
						closeOnClick: false,
						onClick: () => {
							returnFocusIndex = 1;
							showThisWeek();
						},
					},
				]
			: []),
		{
			name: "Next Week…",
			icon: "nextWeek",
			kind: "task",
			closeOnClick: false,
			onClick: () => {
				returnFocusIndex = primaryItems.findIndex(
					(item) => item.name === "Next Week…",
				);
				showNextWeek();
			},
		},
		{
			name: "No Due Date",
			icon: "removeDueDate",
			kind: "task",
			onClick: () => postpone(null),
		},
	];

	const showPrimary = () => {
		showingThisWeek = false;
		showingNextWeek = false;
		dropdown.updateOptions(primaryItems);
		dropdown.focusOption(returnFocusIndex);
	};

	const showThisWeek = () => {
		const today = new Date();
		today.setHours(12, 0, 0, 0);
		const daysUntilSunday = 7 - today.getDay();
		const items = [
			{
				name: "Back",
				icon: "back",
				kind: "task",
				closeOnClick: false,
				onClick: showPrimary,
			},
			...Array.from({ length: daysUntilSunday }, (_, index) => {
				const date = new Date(today);
				date.setDate(date.getDate() + index + 1);
				const weekday = WEEKDAY_NAMES[date.getDay()];
				return {
					name: `${weekdayFormatter.format(date)} · ${dateFormatter.format(date)}`,
					icon: "date",
					kind: "task",
					onClick: () => postpone(`this-week-${weekday}`),
				};
			}),
		];

		showingThisWeek = true;
		dropdown.updateOptions(items);
		dropdown.focusOption(0);
	};

	const showNextWeek = () => {
		const monday = new Date();
		monday.setHours(12, 0, 0, 0);
		const daysUntilMonday = (8 - monday.getDay()) % 7 || 7;
		monday.setDate(monday.getDate() + daysUntilMonday);

		const weekdays = WEEKDAY_NAMES.slice(1, 6);
		const items = [
			{
				name: "Back",
				icon: "back",
				kind: "task",
				closeOnClick: false,
				onClick: showPrimary,
			},
			...weekdays.map((weekday, offset) => {
				const date = new Date(monday);
				date.setDate(date.getDate() + offset);
				return {
					name: `${weekdayFormatter.format(date)} · ${dateFormatter.format(date)}`,
					icon: "date",
					kind: "task",
					onClick: () => postpone(`next-week-${weekday}`),
				};
			}),
		];

		showingNextWeek = true;
		dropdown.updateOptions(items);
		dropdown.focusOption(0);
	};

	return {
		placement: "bottom-end",
		items: primaryItems,
		onHide: () => {
			if (!showingThisWeek && !showingNextWeek) return;
			showingThisWeek = false;
			showingNextWeek = false;
			dropdown.updateOptions(primaryItems);
		},
	};
};

export class HomeTaskList extends BaseList {
	declare component: TaskListAttributes["component"];
	declare view: TaskListAttributes["view"];
	declare endpoints: TaskListAttributes["endpoints"];
	declare dropdowns: Dropdown[];
	declare _listToggle: HTMLButtonElement | null;
	declare _pendingUserTaskCount: number | null;
	declare _pendingFeedback: string | null;
	declare _boundTarget: HTMLElement | null;
	declare _baseRoute?: string;
	declare _refreshLifecycle: QueryLifecycle;
	declare storageKey: string;
	declare scope: TaskScope;

	constructor(attributes: TaskListAttributes) {
		super(attributes);
		this.dropdowns = [];
		this._change = this._change.bind(this);
		this._listToggle = this.component.elt.querySelector<HTMLButtonElement>(
			"[lp-show='tasks:HomeTaskList'][data-toggle]",
		);
		this._pendingUserTaskCount = null;
		this._pendingFeedback = null;
		this._boundTarget = null;
		this._refreshLifecycle = new QueryLifecycle();
		const user =
			this.component.elt.dataset.taskUser ||
			this.component.elt.closest<HTMLElement>("[lp-view]")?.dataset.user ||
			"";
		this.storageKey = user ? `home-task-scope:${user}` : "home-task-scope";
		this.scope =
			parseTaskScope(localStore.getJSON(this.storageKey)) ??
			parseTaskScope(this.target?.dataset.scope) ??
			"due";
	}

	get route(): string | undefined {
		const base = this._baseRoute ?? this.target?.dataset.route;
		if (!base) return base;
		const [pathname, query = ""] = base.split("?", 2);
		const params = new URLSearchParams(query);
		params.set("scope", this.scope || "due");
		return `${pathname}?${params.toString()}`;
	}

	set route(value: string | undefined) {
		this._baseRoute = value;
	}

	get itemsContainer(): HTMLElement {
		return (
			this.target.querySelector<HTMLElement>("[data-role='task-items']") ??
			this.target
		);
	}

	override get itemCount() {
		return (
			this._itemCount || this.target.querySelectorAll("[lp-entity]").length
		);
	}

	init() {
		this._bindTarget();
		this._syncScopeControls();
	}

	_bindTarget() {
		this._unbindTarget();
		this._boundTarget = this.target;
		this.target.addEventListener("change", this._change);
	}

	_unbindTarget() {
		if (this._boundTarget) {
			this._boundTarget.removeEventListener("change", this._change);
			this._boundTarget = null;
		}
	}

	_destroyAllDropdowns() {
		for (const d of this.dropdowns) {
			d.destroy();
		}
		this.dropdowns = [];
	}

	onAfterSwap(nextTarget: HTMLElement, _prevTarget: HTMLElement) {
		this._unbindTarget();
		this._destroyAllDropdowns();
		this._bindTarget();
		this._syncScopeControls();
		this._initPostponeMenus(nextTarget);
	}

	_syncScopeControls() {
		const scopeInput = this.component.elt.querySelector<HTMLInputElement>(
			"[data-role='task-scope-input']",
		);
		if (scopeInput) {
			scopeInput.value = this.scope;
			scopeInput.defaultValue = this.scope;
		}

		this.target.dataset.scope = this.scope;
		for (const option of this.target.querySelectorAll<HTMLElement>(
			"[data-role='task-scope']",
		)) {
			const value = parseTaskScope(option.dataset.scope);
			if (!value) continue;
			const active = value === this.scope;
			option.dataset.active = String(active);
			const radio = option.querySelector<HTMLInputElement>(
				"input[type='radio']",
			);
			if (radio) radio.checked = active;
		}
	}

	_matchesResponseScope(response: unknown, expectedScope: TaskScope): boolean {
		const html = listHtml(response);
		const nextTarget = html?.querySelector<HTMLElement>(
			`[data-widget='${this.name}']`,
		);
		const responseScope = parseTaskScope(nextTarget?.dataset.scope);
		return !responseScope || responseScope === expectedScope;
	}

	override _prepareTargetSwap(response: unknown): (() => void) | null {
		if (!this._matchesResponseScope(response, this.scope)) return null;
		return super._prepareTargetSwap(response);
	}

	async _selectScope(nextScope: TaskScope) {
		if (nextScope === this.scope) return;
		if (!this.view.online) {
			this._syncScopeControls();
			this._setTaskFeedback("Connect to switch task filters.");
			return;
		}
		this.resetPagination();
		this._refreshLifecycle.invalidate();
		this.scope = nextScope;
		localStore.setJSON(this.storageKey, nextScope);
		this._syncScopeControls();
		const bar = this.target.querySelector<HTMLElement>(
			"[data-role='task-scope-bar']",
		);
		bar?.setAttribute("aria-busy", "true");
		try {
			if (typeof this.view._refreshHomeWidget === "function") {
				await this.view._refreshHomeWidget(this.component, this);
			} else if (this.route) {
				const route = this.route;
				const token = this._refreshLifecycle.begin(route);
				if (!token) return;
				const response = await request.get(
					route,
					null,
					token.signal ? { signal: token.signal } : {},
				);
				if (
					token.signal?.aborted ||
					!this._refreshLifecycle.isCurrent(token, this.route) ||
					this._destroyed
				) {
					return;
				}
				if (response?.ok && this._matchesResponseScope(response, nextScope)) {
					await withTransition(
						() => {
							if (
								this._destroyed ||
								!this._refreshLifecycle.isCurrent(token, this.route)
							) {
								return;
							}
							this.refresh(response);
						},
						{ label: "home:task-scope" },
					);
				}
			}
		} finally {
			if (this.scope === nextScope) {
				const liveBar = this.target?.querySelector<HTMLElement>(
					"[data-role='task-scope-bar']",
				);
				liveBar?.removeAttribute("aria-busy");
			}
		}
	}

	handleOfflineQueue({ phase, queue, record }: QueueContext) {
		if (phase === "queued") return this._offlineQueued(record, queue);
		if (phase === "cancelled") return this._offlineCancelled(record);
		if (phase === "replayed" && record.kind === "task") {
			return withTransition(() => this._syncList(), {
				label: "home:task-replayed",
			});
		}
	}

	_offlineQueued(record: OfflineMutationRecord, queue: OfflineQueue) {
		if (record.kind === "task" && record.action === "create") {
			const key = record.client_key;
			if (!key) return;
			this._updateUserTaskCountOffline(1);
			if (!this._offlineTaskVisible(record, queue)) {
				const dueDate = queue.field(record, "due-date");
				return {
					ok: true,
					removed: true,
					name: queue.field(record, "name") || "Untitled task",
					scheduled: Boolean(dueDate),
					overdue: _isOverdueDate(dueDate),
				};
			}
			return queue.response(this._renderOfflineTask(record, queue, key));
		}

		if (record.kind === "task" && record.action === "complete") {
			return withTransition(
				() => {
					this._removeTaskByKey(record.target_key);
					this._syncList();
					this._updateUserTaskCountOffline(-1);
				},
				{ label: "home:task-complete-offline" },
			);
		}
	}

	_offlineCancelled(record: OfflineMutationRecord) {
		if (record.kind === "task" && record.action === "complete") {
			this._setTaskFeedback(
				"A task changed while offline. Check the current task before completing it.",
			);
			return;
		}
		if (record.kind !== "task" || record.action !== "create") return;

		return withTransition(
			() => {
				this._removeTaskByKey(record.client_key);
				this._syncList();
				this._updateUserTaskCountOffline(-1);
			},
			{ label: "home:task-cancel-offline" },
		);
	}

	async _change(e: Event) {
		if (!(e.target instanceof Element)) return;
		if (
			e.target instanceof HTMLInputElement &&
			e.target.type === "radio" &&
			e.target.name === "home-task-scope"
		) {
			const nextScope = parseTaskScope(e.target.value);
			if (nextScope) await this._selectScope(nextScope);
			return;
		}
		const toggle = e.target.closest<HTMLInputElement>("[data-role='complete']");
		if (!toggle) return;

		const elt = toggle.closest<HTMLElement>("[lp-entity]");
		const key = elt?.dataset.key;
		if (!elt || !key) return;
		elt.classList.add("opacity-50", "pointer-events-none");
		toggle.disabled = true;

		const data = new FormData();
		data.append("completed", String(toggle.checked));
		// Keep the same operation on an uncertain retry. The next occurrence
		// renders a new checkbox, even when the task key stays the same.
		toggle.dataset.completionId ||= newOperationId();
		const operationId = toggle.dataset.completionId;
		data.append("operation_id", operationId);
		data.append("expected_occurrence", elt.dataset.fingerprint || "");
		data.append("scope", this.scope);

		const route = this.endpoints.completeTask(key);

		if (!this.view.online) {
			const queue =
				this.view.offlineQueue || (await this.view.ensureOfflineQueue?.());
			if (!queue) {
				elt.classList.remove("opacity-50", "pointer-events-none");
				toggle.disabled = false;
				toggle.checked = !toggle.checked;
				return;
			}
			if (key.startsWith("offline:")) {
				await queue.cancel({
					action: "create",
					client_key: key,
				});
			} else {
				await queue.queue({
					id: `complete:${key}:${operationId}`,
					kind: "task",
					action: "complete",
					method: "PUT",
					route,
					target_key: key,
					data,
				});
			}
			return;
		}

		const response = await request.put<HomeTaskResult>(route, data);
		if (!response?.ok || response.error) {
			elt.classList.remove("opacity-50", "pointer-events-none");
			toggle.disabled = false;
			toggle.checked = !toggle.checked;
			this._showNotification(
				elt,
				response?.error || "Could not update task. Please try again.",
			);
			return;
		}

		const taskName = elt.dataset.name?.trim() || "Task";
		const prevDueDate = elt.dataset.dueDate || "";
		const prevPostponedFrom = elt.dataset.postponedFrom || "";
		await withTransition(() => this._commitTaskResponse(elt, response), {
			label: "home:task-complete",
		});
		if (
			response.removed &&
			response.completed === true &&
			response.recurring !== true
		) {
			void this.view.showToast?.({
				id: `task-complete:${key}`,
				tone: "success",
				message: `Completed “${taskName}”.`,
				action: {
					label: "Undo",
					onClick: () =>
						this._undoComplete(key, prevDueDate, prevPostponedFrom),
				},
			});
		}
	}

	async _undoComplete(key: string, prevDueDate = "", prevPostponedFrom = "") {
		if (!this.view.online) {
			throw new Error("Connect to the server to undo completing this task.");
		}
		const data = new FormData();
		data.append("completed", "false");
		data.append("restore", "true");
		data.append("restoreDueDate", prevDueDate);
		data.append("restorePostponedFrom", prevPostponedFrom);
		data.append("scope", this.scope);
		const response = await request.put<HomeTaskResult>(
			this.endpoints.completeTask(key),
			data,
		);
		if (!response?.ok || response.error) {
			throw new Error(response?.error || "Could not reopen task.");
		}
		await withTransition(() => this._insertRestoredTask(key, response), {
			label: "home:task-undo-complete",
		});
	}

	updated(response: unknown) {
		const html = listHtml(response);
		if (!html) return;
		this._replaceUserTaskCount(html);
		super.updated(response);
		const updatedTarget = !Array.isArray(this._updated) ? this._updated : null;
		if (updatedTarget) {
			this._itemCount = updatedTarget.querySelectorAll("[lp-entity]").length;
			this._isEmpty = this._itemCount === 0;
		}
	}

	created(response: unknown) {
		super.created(response);
		if (!response || typeof response !== "object") return;
		const result = response as HomeTaskResult;
		if (typeof result.count === "number") {
			this._pendingUserTaskCount = result.count;
		}
		if (result.removed) {
			const name = typeof result.name === "string" ? result.name.trim() : "";
			const qualifier =
				this.scope === "unscheduled" && result.scheduled
					? "has a due date"
					: this.scope === "overdue" && result.scheduled
						? "not overdue"
						: result.overdue
							? "overdue"
							: result.scheduled
								? "scheduled beyond this week"
								: "unscheduled";
			this._pendingFeedback = name
				? `“${name}” saved to My Page (${qualifier}).`
				: `Task saved to My Page (${qualifier}).`;
		} else if (this._created.length > 0) {
			this._pendingFeedback = "";
		}
	}

	_insertNewTasks() {
		this._created.forEach((item) => {
			_insertSorted(this.itemsContainer, item);
			this._initPostponeMenus(item);
			this.view.addFlash(item);
		});
		this._created = [];
	}

	_finishCommit() {
		if (this._listToggle) {
			this._listToggle.disabled = false;
			this._listToggle.removeAttribute("aria-busy");
		}
		this._syncScopeControls();
		this._syncList();
		this.loaded = true;
		this.target.setAttribute("loaded", "");
	}

	_commitTargetSwap(nextTarget: HTMLElement, html: ListHtml) {
		if (!this._inPaginationCommit) {
			this.resetPagination();
		}
		this.visible =
			this.visible ||
			this.target.dataset.visible === "true" ||
			this.component.active === this;
		this._itemCount = 0;
		this._isEmpty = nextTarget.querySelectorAll("[lp-entity]").length === 0;
		this._replaceUserTaskCount(html);
		this._swapTarget(nextTarget);
		this._finishCommit();
	}

	postreconcile() {
		this.visible = this.target.dataset.visible === "true";

		if (this._updated) {
			this.resetPagination();
			this.updateTarget();
		} else if (this._created.length > 0) {
			this._insertNewTasks();
		}

		if (typeof this._pendingUserTaskCount === "number") {
			this._updateUserTaskCount(this._pendingUserTaskCount);
			this._pendingUserTaskCount = null;
		}
		if (this._pendingFeedback !== null) {
			this._setTaskFeedback(this._pendingFeedback);
			this._pendingFeedback = null;
		}

		this._finishCommit();
	}

	async _postpone(
		elt: HTMLElement,
		button: HTMLButtonElement,
		value: PostponeValue,
	) {
		if (!this.view.online) {
			this._showNotification(elt, "Connect to postpone this task.");
			return;
		}

		const key = elt.dataset.key;
		if (!key) return;
		const taskName = elt.dataset.name?.trim() || "Task";
		const prevDueDate = elt.dataset.dueDate || "";
		const prevPostponedFrom = elt.dataset.postponedFrom || "";
		elt.classList.add("opacity-50", "pointer-events-none");
		button.disabled = true;

		const data = new FormData();
		data.append("newDueDate", String(value));
		data.append("scope", this.scope);

		const route = this.endpoints.changeDueDate(key);
		const response = await request.put<HomeTaskResult>(route, data);
		if (!response?.ok || response.error) {
			elt.classList.remove("opacity-50", "pointer-events-none");
			button.disabled = false;
			this._showNotification(
				elt,
				response?.error || "Could not postpone task. Please try again.",
			);
			return;
		}

		await withTransition(() => this._commitTaskResponse(elt, response), {
			label: "home:task-postpone",
		});
		const toastMsg =
			value === null
				? `Removed due date on “${taskName}”.`
				: `Postponed “${taskName}”.`;
		void this.view.showToast?.({
			id: `task-postpone:${key}`,
			tone: "info",
			message: toastMsg,
			action: {
				label: "Undo",
				onClick: () => this._undoPostpone(key, prevDueDate, prevPostponedFrom),
			},
		});
	}

	async _undoPostpone(
		key: string,
		prevDueDate: string,
		prevPostponedFrom: string,
	) {
		if (!this.view.online) {
			throw new Error("Connect to the server to undo rescheduling this task.");
		}
		const data = new FormData();
		data.append("restore", "true");
		data.append("restoreDueDate", prevDueDate);
		data.append("restorePostponedFrom", prevPostponedFrom);
		data.append("scope", this.scope);
		const response = await request.put<HomeTaskResult>(
			this.endpoints.changeDueDate(key),
			data,
		);
		if (!response?.ok || response.error) {
			throw new Error(response?.error || "Could not restore task due date.");
		}
		await withTransition(() => this._insertRestoredTask(key, response), {
			label: "home:task-undo-postpone",
		});
	}

	_insertRestoredTask(key: string, response: RequestResult<HomeTaskResult>) {
		const existing = this._taskByKey(this.target, key);
		if (existing) {
			this._destroyDropdownsIn(existing);
			existing.remove();
		}
		if (!response.removed && response.html) {
			const restored = response.html.querySelector<HTMLElement>("[lp-entity]");
			if (restored) {
				_insertSorted(this.itemsContainer, restored);
				this._initPostponeMenus(restored);
				this.view.addFlash(restored);
			}
		}
		this._syncList();
		this._updateUserTaskCount(response.count);
	}

	_destroyDropdownsIn(root: HTMLElement) {
		this.dropdowns = this.dropdowns.filter((dropdown) => {
			if (root.contains(dropdown.element)) {
				dropdown.destroy();
				return false;
			}
			return true;
		});
	}

	_commitTaskResponse(
		elt: HTMLElement,
		response: RequestResult<HomeTaskResult>,
	) {
		if (response.removed) {
			this._destroyDropdownsIn(elt);
			elt.remove();
		} else if (response.html) {
			const newTask = response.html.querySelector<HTMLElement>("[lp-entity]");
			if (newTask) {
				this._destroyDropdownsIn(elt);
				elt.remove();
				_insertSorted(this.itemsContainer, newTask);
				this._initPostponeMenus(newTask);
			}
		}

		this._syncList();
		this._updateUserTaskCount(response.count);
	}

	_initPostponeMenus(root: HTMLElement) {
		for (const button of root.querySelectorAll<HTMLButtonElement>(
			"[data-role='change-due-date']",
		)) {
			const dropdown = new Dropdown(button);
			dropdown.init(
				_postponeMenu(dropdown, (value) => {
					const elt = button.closest<HTMLElement>("[lp-entity]");
					if (elt) void this._postpone(elt, button, value);
				}),
			);
			this.dropdowns.push(dropdown);
		}
	}

	_syncList() {
		this._renderDateHeaders();
		this._updateTaskCount();
		this._updateVisibility();
	}

	_renderDateHeaders() {
		const container = this.itemsContainer;
		for (const h of container.querySelectorAll("[data-role='date-header']")) {
			h.remove();
		}

		let lastGroup: string | null = null;
		for (const item of container.querySelectorAll<HTMLElement>("[lp-entity]")) {
			const dueDate = item.dataset.dueDate || "";
			if (dueDate) {
				if (dueDate !== lastGroup) {
					const { label, due } = _dateInfo(dueDate);
					const header = document.createElement("div");
					header.className = STYLES.task.home.group;
					header.dataset.role = "date-header";
					header.dataset.date = dueDate;
					header.dataset.due = due;
					header.textContent = label;
					item.before(header);
					lastGroup = dueDate;
				}
			} else if (this.scope !== "unscheduled" && lastGroup !== "__none__") {
				const header = document.createElement("div");
				header.className = STYLES.task.home.group;
				header.dataset.role = "date-header";
				header.dataset.due = "none";
				header.textContent = "No due date";
				item.before(header);
				lastGroup = "__none__";
			}
		}
	}

	_hasMorePages() {
		return (
			this.target.dataset.hasMore === "true" ||
			Boolean(this.target.querySelector("[lp-control='next']"))
		);
	}

	_hasPreviousPages() {
		return (
			this.target.dataset.hasBack === "true" ||
			Boolean(this.target.querySelector("[lp-control='previous']"))
		);
	}

	_updateTaskCount() {
		const taskCount = this.component.elt.querySelector<HTMLElement>(
			"[data-role='task-count']",
		);
		const count = this.target.querySelectorAll("[lp-entity]").length;
		if (!taskCount) return;
		const hasMore = this._hasMorePages();
		const hasBack = this._hasPreviousPages();
		const hasAny = count > 0 || hasBack || hasMore;
		taskCount.textContent = hasBack
			? "10+"
			: hasMore
				? `${count}+`
				: String(count);
		taskCount.dataset.kind = hasAny ? "task" : "success";
		taskCount.dataset.visible = "true";
	}

	_updateUserTaskCount(count?: number) {
		if (count === undefined) return;
		const elt = document.querySelector<HTMLElement>(
			"[data-role='user-task-count']",
		);
		if (!elt) return;
		const safeCount = Math.max(0, count);
		elt.textContent = String(safeCount);
		elt.dataset.visible = "true";
		elt.classList.add("font-bold", "ml-auto");
		elt.classList.toggle("text-task-default", safeCount > 0);
		elt.classList.toggle("text-project-default", safeCount === 0);
	}

	_updateUserTaskCountOffline(delta: number) {
		const elt = document.querySelector("[data-role='user-task-count']");
		if (!elt) return;

		const count = Number.parseInt(elt.textContent || "0", 10);
		if (Number.isNaN(count)) return;

		this._updateUserTaskCount(count + delta);
	}

	_setTaskFeedback(message: string) {
		const banner = this.component.elt.querySelector<HTMLElement>(
			"[data-role='task-feedback']",
		);
		if (!banner) return;
		const text = banner.querySelector<HTMLElement>(
			"[data-role='task-feedback-text']",
		);
		if (!message) {
			banner.dataset.visible = "false";
			if (text) text.textContent = "";
			return;
		}
		if (text) text.textContent = message;
		banner.dataset.visible = "true";
	}

	_offlineTaskVisible(record: OfflineMutationRecord, queue: OfflineQueue) {
		const dueDate = queue.field(record, "due-date");
		if (this.scope === "overdue") return _isOverdueDate(dueDate);
		if (this.scope === "unscheduled") return !dueDate;
		return _isWithinHomeTaskWindow(dueDate);
	}

	_renderOfflineTask(
		record: OfflineMutationRecord,
		queue: OfflineQueue,
		key: string,
	) {
		const name = queue.field(record, "name") || "Untitled task";
		const dueDate = queue.field(record, "due-date");

		const item = document.createElement("li");
		item.setAttribute("lp-entity", "");
		item.setAttribute("lp-link", "");
		item.dataset.key = key;
		item.dataset.fingerprint = `offline:${record.id}`;
		item.dataset.name = name;
		item.dataset.dueDate = dueDate;
		item.dataset.offline = "true";
		item.className = [STYLES.task.home.item, "opacity-80"].join(" ");

		const header = document.createElement("div");
		header.className = STYLES.task.home.header;
		header.dataset.role = "header";
		item.append(header);

		const details = document.createElement("div");
		details.className = STYLES.task.home.details;
		details.dataset.role = "details";
		header.append(details);

		const title = document.createElement("div");
		title.className = STYLES.task.home.title;
		details.append(title);

		const complete = document.createElement("div");
		complete.className = STYLES.task.home.complete;
		title.append(complete);

		const checkbox = document.createElement("input");
		checkbox.type = "checkbox";
		checkbox.dataset.role = "complete";
		checkbox.className = STYLES.checkbox.default;
		complete.append(checkbox);

		const checkIcon = document.createElement("span");
		setIcon(checkIcon, "check", STYLES.checkbox.icon);
		complete.append(checkIcon);

		const nameSpan = document.createElement("span");
		nameSpan.className = "min-w-0 flex-1";
		nameSpan.textContent = name;
		title.append(nameSpan);

		const snooze = document.createElement("button");
		snooze.type = "button";
		snooze.disabled = true;
		snooze.dataset.role = "change-due-date";
		snooze.className = STYLES.task.home.snooze;
		details.append(snooze);

		const snoozeIcon = document.createElement("span");
		setIcon(snoozeIcon, "snooze");
		snooze.append(snoozeIcon);

		const notification = document.createElement("p");
		notification.className = STYLES.task.home.notification;
		notification.dataset.role = "notification";
		notification.textContent = "Pending sync";
		item.append(notification);

		return item;
	}

	_taskByKey(root: HTMLElement | null, key?: string | null) {
		if (!root || !key) return null;
		return Array.from(
			root.querySelectorAll<HTMLElement>("[lp-entity][data-key]"),
		).find((item) => item.dataset.key === key);
	}

	_removeTaskByKey(key?: string | null) {
		const task = this._taskByKey(this.target, key);
		if (!task) return;
		this._destroyDropdownsIn(task);
		task.remove();
	}

	_replaceUserTaskCount(html: Pick<ParentNode, "querySelector">) {
		const fresh = html.querySelector("[data-role='user-task-count']");
		const current = document.querySelector("[data-role='user-task-count']");
		if (current && fresh) current.replaceWith(fresh);
	}

	_updateVisibility() {
		const count = this.target.querySelectorAll("[lp-entity]").length;
		const empty = this.target.querySelector<HTMLElement>(
			"[data-role='task-empty']",
		);
		if (empty) {
			empty.hidden = count > 0;
			empty.textContent = this._hasPreviousPages()
				? "No more tasks on this page."
				: TASK_SCOPE_EMPTY_TEXT[this.scope];
		}
		const hasScopeUi = Boolean(
			this.target.querySelector("[data-role='task-scope-bar']"),
		);
		this.target.dataset.visible = hasScopeUi
			? Boolean(this.visible || this.component.active === this).toString()
			: count > 0 && this.visible
				? "true"
				: "false";
		this.view.syncHomeSectionState?.(this.component);
	}

	_showNotification(elt: HTMLElement, message: string) {
		const notification = elt.querySelector("[data-role='notification']");
		if (notification) notification.textContent = message;
	}

	destroy() {
		if (this._destroyed) return;
		this._refreshLifecycle.destroy();
		this._unbindTarget();
		this._destroyAllDropdowns();
		super.destroy();
	}
}
