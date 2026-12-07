import { BaseList, type ListAttributes } from "../elements/base/baseList.ts";
import { request } from "../shared/index.ts";
import { QueryLifecycle, type QueryToken } from "../shared/queryLifecycle.ts";
import { withTransition } from "../shared/transitions.ts";
import type { RequestResult } from "../types/api";
import type ViewComponent from "../views/base/component.ts";
import type Core from "../views/base/core.ts";
import {
	diffRowsToDelta,
	type KeyedCollectionPolicy,
	type KeyedDelta,
	prepareKeyedDelta,
} from "../views/base/keyedCollection.ts";
import type { Task } from "../views/base/task.ts";
import {
	setTaskTrayOpen,
	TaskChipController,
	type TaskChipField,
} from "./taskChips.ts";

const TASK_ROW_SELECTOR =
	"li[lp-entity][data-kind='task'], li[lp-component][data-kind='task']";
const OPEN_TASK_ROW_SELECTOR =
	"li[lp-entity][data-kind='task'][data-open]:not([data-open='false']), li[lp-component][data-kind='task'][data-open]:not([data-open='false'])";

export interface PageTaskDelta {
	remove?: string[];
	upsert?: { key: string; html: string }[];
	order?: string[];
	empty?: string | null;
}

type StagedTaskSwap = {
	current: ViewComponent | null;
	replacement: ViewComponent | null;
} | null;

type PendingCommit = {
	commit: () => void;
	discard: () => void;
};

type TaskListView = Pick<
	Core,
	| "key"
	| "getComponent"
	| "createDetachedComponent"
	| "attachComponent"
	| "addFlash"
	| "update"
	| "load"
>;
type TaskListResponse = { html?: Document | HTMLElement | "" | null };
type TaskListSettings = ListAttributes & {
	component: ViewComponent;
	view: TaskListView;
};

export class PageTaskList extends BaseList {
	declare component: ViewComponent;
	declare view: TaskListView;
	declare route?: string;
	declare _updated: HTMLElement[];
	declare _refreshLifecycle?: QueryLifecycle;
	declare _reconcileLifecycle?: QueryLifecycle;
	declare _pendingRefreshDiscard?: (() => void) | null;
	declare _pendingReconcile?: PendingCommit | null;
	declare chips: TaskChipController;
	declare _detachSubscribed: boolean;
	declare _quickAddForm: HTMLFormElement | null;
	declare _quickAddInput: HTMLInputElement | null;
	declare _quickAddSubmit: HTMLButtonElement | null;
	declare _quickAddError: HTMLElement | null;

	constructor(attributes: TaskListSettings) {
		super(attributes);
		this._change = this._change.bind(this);
		this._click = this._click.bind(this);
		this._dblclick = this._dblclick.bind(this);
		this._keydown = this._keydown.bind(this);
		this._quickAddInputChanged = this._quickAddInputChanged.bind(this);
		this._quickAddSubmitted = this._quickAddSubmitted.bind(this);
		this._setActiveTask = this._setActiveTask.bind(this);
		this._scrollOpenedTask = this._scrollOpenedTask.bind(this);

		this._updated = [];
		this._pendingRefreshDiscard = null;
		this._pendingReconcile = null;
		this.chips = new TaskChipController(this.view);
		this._detachSubscribed = false;
		this._quickAddForm = null;
		this._quickAddInput = null;
		this._quickAddSubmit = null;
		this._quickAddError = null;
	}

	init() {
		this.disposables.listen(this.target, "input", this._change);
		this.disposables.listen(this.target, "change", this._change);
		this.disposables.listen(this.target, "updated", this._change);
		this.disposables.listen(this.target, "click", this._click as EventListener);
		this.disposables.listen(
			this.target,
			"dblclick",
			this._dblclick as EventListener,
		);
		this.disposables.listen(
			this.target,
			"keydown",
			this._keydown as EventListener,
		);
		this.disposables.listen(
			this.target,
			"set-subcomponent",
			this._setActiveTask,
		);
		this.disposables.listen(
			this.target,
			"component-opened",
			this._scrollOpenedTask,
		);
		const unsubscribe = this.component.onBeforeRowsDetach?.((rows) => {
			for (const row of rows) this.chips?.closeChip(row as HTMLLIElement);
		});
		if (unsubscribe) {
			this.disposables.add(unsubscribe);
			this._detachSubscribed = true;
		}
		this._initQuickAdd();
	}

	_initQuickAdd() {
		const container = this.component?.elt;
		if (!container) return;
		const form = container.querySelector<HTMLFormElement>(
			"[data-role='task-quick-add']",
		);
		if (!form) return;
		this._quickAddForm = form;
		this._quickAddInput =
			form.querySelector<HTMLInputElement>("input[name='name']");
		this._quickAddSubmit = form.querySelector<HTMLButtonElement>(
			"button[type='submit']",
		);
		this._quickAddError = container.querySelector<HTMLElement>(
			"[data-role='quick-add-error']",
		);
		this.disposables.listen(
			this._quickAddInput,
			"input",
			this._quickAddInputChanged,
		);
		this.disposables.listen(form, "submit", this._quickAddSubmitted);
		this._quickAddInputChanged();
	}

	_quickAddInputChanged() {
		if (!this._quickAddInput || !this._quickAddSubmit) return;
		const hasText = this._quickAddInput.value.trim().length > 0;
		this._quickAddSubmit.disabled = !hasText;
		if (this._quickAddError && hasText) {
			this._quickAddError.dataset.visible = "false";
			this._quickAddError.textContent = "";
		}
	}

	async _quickAddSubmitted(e: Event) {
		e.preventDefault();
		e.stopPropagation();
		const form = this._quickAddForm;
		const input = this._quickAddInput;
		const submit = this._quickAddSubmit;
		if (!form || !input) return;

		const name = input.value.trim();
		const route = form.dataset.route;
		if (!name || !route) return;

		if (submit) submit.disabled = true;
		form.setAttribute("aria-busy", "true");
		if (this._quickAddError) {
			this._quickAddError.dataset.visible = "false";
			this._quickAddError.textContent = "";
		}

		const data = new FormData();
		data.append("name", name);
		const response = await request.post<RequestResult>(route, data);

		form.removeAttribute("aria-busy");
		if (!response?.ok) {
			if (this._quickAddError) {
				this._quickAddError.textContent =
					response?.error || "Could not create task. Please try again.";
				this._quickAddError.dataset.visible = "true";
			}
			if (submit) submit.disabled = input.value.trim().length === 0;
			input.focus({ preventScroll: true });
			return;
		}

		const html = response.html || null;
		const newRow = html?.querySelector<HTMLLIElement>(
			"li[lp-component][data-kind='task']",
		);
		input.value = "";
		if (submit) submit.disabled = true;

		if (newRow && this.activeTasks) {
			const existing = this._existingTask(newRow);
			if (existing) {
				setTaskTrayOpen(existing, true);
			} else {
				await withTransition(
					() => {
						this.activeTasks?.prepend(newRow);
						this.view.getComponent(newRow);
						setTaskTrayOpen(newRow, true);
						this.view.addFlash(newRow);
						this._isEmpty = false;
						this._setListVisibility();
					},
					{ label: "page-tasks:quick-add" },
				);
			}
		}
		input.focus({ preventScroll: true });
	}

	_change(e: Event) {
		const target = e.target as Element | null;
		if (!target?.closest) return;
		if (
			e.type === "input" &&
			target instanceof HTMLInputElement &&
			target.getAttribute("role") === "combobox"
		) {
			return;
		}
		const widget = target.closest<HTMLElement>("[data-widget]")?.dataset.widget;
		if (widget !== "TaskForm") {
			return;
		}
		const task = target.closest("li");
		const saved = task?.querySelector<HTMLElement>("[data-saved]");
		if (saved) {
			saved.dataset.saved = "false";
			saved.dataset.visible = "true";
			saved.removeAttribute("aria-busy");
			saved.setAttribute("aria-disabled", "false");
			saved.setAttribute("aria-label", "Save task form");
			saved.title = "Save task form";
		}
	}

	_dblclick(e: MouseEvent) {
		const target = e.target as Element | null;
		const title = target?.closest<HTMLElement>("[data-role='title']");
		if (!title || !this.target.contains(title)) return;
		const taskRow = title.closest<HTMLLIElement>(
			"li[lp-component][data-kind='task']",
		);
		if (taskRow?.dataset.canEditChips !== "true") return;
		e.preventDefault();
		e.stopPropagation();
		this.chips.startRename(taskRow);
	}

	_keydown(e: KeyboardEvent) {
		if (e.key !== "Enter" && e.key !== " ") return;
		const target = e.target as Element | null;
		const description = target?.closest<HTMLElement>(
			"[data-role='task-description'][data-editable='true']",
		);
		if (!description || !this.target.contains(description)) return;
		const taskRow = description.closest<HTMLLIElement>(
			"li[lp-component][data-kind='task']",
		);
		if (!taskRow) return;
		e.preventDefault();
		e.stopPropagation();
		void this.chips.openChip(taskRow, "description");
	}

	_click(e: MouseEvent) {
		const target = e.target as Element | null;
		if (!target?.closest) return;

		const submitter = target.closest<HTMLElement>(
			"[data-role='save-toggle'], [data-role='complete-toggle']",
		);
		const role = submitter?.dataset?.role;
		if (
			submitter &&
			(role === "save-toggle" || role === "complete-toggle") &&
			this.target.contains(submitter)
		) {
			if (
				role === "save-toggle" &&
				(submitter.dataset.saved === "true" ||
					submitter.getAttribute("aria-busy") === "true")
			) {
				e.stopPropagation();
				e.preventDefault();
				return;
			}
			const task = this.view.getComponent(submitter);
			if (!task) return;
			if (role === "save-toggle") {
				submitter.setAttribute("aria-busy", "true");
				submitter.setAttribute("aria-label", "Saving task form");
				submitter.title = "Saving task form";
			}
			if (role === "complete-toggle") {
				this.chips?.closeChip(task.elt as HTMLLIElement);
			}
			const route = task.elt.dataset.route;
			task.disable();
			e.stopPropagation();
			e.preventDefault();

			if (
				role === "complete-toggle" &&
				(!task.active || task.elt.dataset.completed === "true")
			) {
				const data = new FormData();
				data.append("role", role);
				if (task.elt.dataset.completed === "true") {
					const choice = task.elt.querySelector<HTMLInputElement>(
						"[data-role='completion-submission-choice']:checked",
					);
					data.append("completion_submission", choice?.value || "modified");
				}
				void this.view.update(task, data, route);
				return;
			}

			submitter.dispatchEvent(
				new CustomEvent("submit", {
					bubbles: true,
					detail: { update: true, role, route },
				}),
			);
			return;
		}

		const widgetClose = target.closest<HTMLElement>(
			"[data-role='controls'] [lp-control='close']",
		);
		if (widgetClose && this.target.contains(widgetClose)) {
			const taskRow = widgetClose.closest<HTMLLIElement>(
				"li[lp-component][data-kind='task']",
			);
			if (taskRow) {
				this.chips?.closeChip(taskRow);
				setTaskTrayOpen(taskRow, false);
			}
			return;
		}

		const chipClose = target.closest<HTMLElement>("[data-role='chip-close']");
		if (
			chipClose?.dataset.role === "chip-close" &&
			this.target.contains(chipClose)
		) {
			const taskRow = chipClose.closest<HTMLLIElement>(
				"li[lp-component][data-kind='task']",
			);
			if (taskRow) {
				e.preventDefault();
				e.stopPropagation();
				this.chips?.closeChip(taskRow);
			}
			return;
		}

		const trayToggle = target.closest<HTMLElement>(
			"[data-role='chip-tray-toggle']",
		);
		if (
			trayToggle?.dataset.role === "chip-tray-toggle" &&
			this.target.contains(trayToggle)
		) {
			const taskRow = trayToggle.closest<HTMLLIElement>(
				"li[lp-component][data-kind='task']",
			);
			if (taskRow) {
				e.preventDefault();
				e.stopPropagation();
				this.chips?.toggleTray(taskRow);
			}
			return;
		}

		const chipButton = target.closest<HTMLElement>("[data-chip]");
		if (chipButton?.dataset.chip && this.target.contains(chipButton)) {
			const taskRow = chipButton.closest<HTMLLIElement>(
				"li[lp-component][data-kind='task']",
			);
			const field = chipButton.dataset.chip as TaskChipField;
			if (taskRow) {
				e.preventDefault();
				e.stopPropagation();
				void this.chips?.openChip(taskRow, field);
			}
			return;
		}

		const taskAction = target.closest<HTMLElement>("[data-task-action]");
		if (taskAction?.dataset.taskAction && this.target.contains(taskAction)) {
			const taskRow = taskAction.closest<HTMLLIElement>(
				"li[lp-component][data-kind='task']",
			);
			const action = taskAction.dataset.taskAction;
			if (taskRow) {
				e.preventDefault();
				e.stopPropagation();
				if (action === "rename") {
					this.chips?.startRename(taskRow);
				} else if (action === "change-form") {
					void this.chips?.openChip(taskRow, "form");
				}
			}
			return;
		}

		const editableDescription = target.closest<HTMLElement>(
			"[data-role='task-description'][data-editable='true']",
		);
		if (
			editableDescription?.dataset.role === "task-description" &&
			this.target.contains(editableDescription)
		) {
			const taskRow = editableDescription.closest<HTMLLIElement>(
				"li[lp-component][data-kind='task']",
			);
			if (taskRow) {
				e.preventDefault();
				e.stopPropagation();
				void this.chips?.openChip(taskRow, "description");
			}
			return;
		}

		const completedHeader = this.completedHeader;
		if (completedHeader?.contains(target)) {
			const expandToggle = this.expandToggle;
			const completedTasks = this.completedTasks;
			if (!expandToggle || !completedTasks) return;

			const open = expandToggle.dataset.open !== "true";
			expandToggle.dataset.open = open ? "true" : "false";
			expandToggle.setAttribute("aria-expanded", open ? "true" : "false");
			expandToggle.setAttribute("aria-label", open ? "Collapse" : "Expand");
			expandToggle.title = open ? "Collapse" : "Expand";
			completedTasks.dataset.visible = open ? "true" : "false";
			return;
		}

		// Clicking a no-form editable task row expands or collapses its faded '+' chip tray.
		if (
			!target.closest(
				"button, a, input, textarea, select, form, [lp-menu], [data-role='chip-drawer']",
			)
		) {
			const nav = target.closest<HTMLElement>("[lp-nav]:not([lp-show])");
			const taskRow = nav?.closest<HTMLLIElement>(
				"li[lp-component][data-kind='task'][data-can-edit-chips='true']",
			);
			if (taskRow && this.target.contains(taskRow)) {
				this.chips?.toggleTray(taskRow);
			}
		}
	}

	_setActiveTask(e: Event) {
		const { subcomponent } = (e as CustomEvent<{ subcomponent: ViewComponent }>)
			.detail;
		this._moveTaskIfNecessary(subcomponent.elt as HTMLLIElement);
		this._setListVisibility();
	}

	_scrollOpenedTask(e: Event) {
		const { component, trigger } =
			(
				e as CustomEvent<{
					component?: ViewComponent;
					trigger?: Element | null;
				}>
			).detail || {};
		const task = component?.elt;
		if (
			e.target === task &&
			task?.matches("li[lp-component][data-kind='task']") &&
			this.target.contains(task)
		) {
			this.chips?.closeChip(task as HTMLLIElement);
		}
		if (
			e.target !== task ||
			!task?.matches("li[lp-component][data-kind='task']") ||
			!this.target.contains(task) ||
			trigger !== task.querySelector(":scope > [lp-nav][lp-show]")
		)
			return;

		if (
			!component?.active ||
			!("target" in component.active) ||
			!component.active.target
		)
			return;
		const { top, bottom } = task.getBoundingClientRect();
		const viewportTop = 80;
		const viewportBottom =
			window.innerHeight || document.documentElement.clientHeight;
		const viewportHeight = viewportBottom - viewportTop;
		const taskHeight = bottom - top;
		const usableHeight = Math.min(taskHeight, viewportHeight);
		const visibleHeight =
			Math.min(bottom, viewportBottom) - Math.max(top, viewportTop);
		// Leave a comfortably visible task under the pointer, even if it is tall.
		if (usableHeight <= 0 || visibleHeight >= usableHeight / 2) return;
		task.classList.add("scroll-mt-20");
		task.scrollIntoView({
			behavior: "auto",
			block: taskHeight <= viewportHeight ? "nearest" : "start",
		});
	}

	_moveTaskIfNecessary(taskElt: HTMLLIElement) {
		if (this._existingTask(taskElt)) return;

		const completed = taskElt.dataset.completed === "true";
		const list = completed ? this.completedTasks : this.activeTasks;
		if (list && !list.contains(taskElt)) {
			const moving =
				this.activeTasks?.contains(taskElt) ||
				this.completedTasks?.contains(taskElt);
			list.prepend(taskElt);
			if (!moving) this.view.addFlash(taskElt);
		}
	}

	_existingTask(taskElt: HTMLLIElement) {
		const key = taskElt?.dataset?.key;
		if (!key) return null;

		return this._queryTaskRows().find(
			(elt) => elt !== taskElt && elt.dataset?.key === key,
		);
	}

	async focusTask(taskId: string) {
		const taskElt = this.target.querySelector<HTMLLIElement>(
			`[data-key="${taskId}"]`,
		);
		if (!taskElt) return false;

		const task = this.view.getComponent(taskElt);
		if (!task) return false;

		const revealCompleted = this.completedTasks?.contains(taskElt);
		const hasDefaultWidget = Boolean(task.default);
		if (hasDefaultWidget) {
			await task.activate("default");
			await task.prepareRender(true);
		}
		await withTransition(
			() => {
				if (revealCompleted) this._openCompletedTasks();
				if (hasDefaultWidget) {
					task.render(true);
				} else if (taskElt.dataset.canEditChips === "true") {
					setTaskTrayOpen(taskElt, true);
				}
			},
			{ label: "page-tasks:focus" },
		);
		taskElt.scrollIntoView({ behavior: "auto", block: "start" });
		return true;
	}

	_openCompletedTasks() {
		const completed = this.completedTasks;
		const toggle = this.expandToggle;
		if (!completed || !toggle) return;
		completed.dataset.visible = "true";
		toggle.dataset.open = "true";
		toggle.setAttribute("aria-expanded", "true");
		toggle.setAttribute("aria-label", "Collapse");
		toggle.title = "Collapse";
	}

	_setListVisibility() {
		if (!this.target.hasAttribute("loaded")) return;
		const activeTasks = this.activeTasks;
		const completedTasks = this.completedTasks;
		const completedHeader = this.completedHeader;
		if (!activeTasks || !completedTasks || !completedHeader) return;

		const hasActive = this.activeCount > 0;
		const hasCompleted = this.completedCount > 0;
		const empty = activeTasks.querySelector<HTMLElement>("[data-role='empty']");
		const showEmpty =
			Boolean(empty) &&
			!hasActive &&
			!hasCompleted &&
			this.component.active?.name !== "CreateTask";

		if (empty) {
			empty.dataset.visible = showEmpty ? "true" : "false";
			if ((hasActive || hasCompleted) && typeof empty.remove === "function") {
				empty.remove();
			}
		}
		activeTasks.dataset.visible = hasActive || showEmpty ? "true" : "false";
		completedHeader.dataset.visible = hasCompleted ? "true" : "false";
	}

	get ifEmpty() {
		const createTask = this.component.widgets.CreateTask;
		const createTaskClosing =
			createTask?.visible === false &&
			createTask.target?.dataset.visible === "true";

		return this._isEmpty &&
			(this._created?.length ?? 0) === 0 &&
			!createTaskClosing
			? this.target.dataset.ifEmpty
			: false;
	}

	get activeTasks() {
		return this.target.querySelector<HTMLElement>("[data-role='active-tasks']");
	}

	get expandToggle() {
		return this.target.querySelector<HTMLElement>("[data-role='expand']");
	}

	get completedTasks() {
		return this.target.querySelector<HTMLElement>(
			"[data-role='completed-tasks']",
		);
	}

	get completedHeader() {
		return this.target.querySelector<HTMLElement>(
			"[data-role='completed-header']",
		);
	}

	get activeCount() {
		if (!this.activeTasks) return 0;
		return this.activeTasks.querySelectorAll(TASK_ROW_SELECTOR).length;
	}

	get completedCount() {
		if (!this.completedTasks) return 0;
		return this.completedTasks.querySelectorAll(TASK_ROW_SELECTOR).length;
	}

	refreshDescriptor() {
		if (
			this.component.name !== "tasks" ||
			!this.view.key ||
			!this.target.hasAttribute("loaded")
		) {
			return null;
		}
		return {
			rows: Array.from(
				this.target.querySelectorAll<HTMLLIElement>(
					"li[lp-entity][data-kind='task']",
				),
				(task) => ({
					key: task.dataset.key,
					hash: task.dataset.hash || "",
					fingerprint: task.dataset.fingerprint || "",
				}),
			),
		};
	}

	_getRefreshLifecycle(): QueryLifecycle {
		this._refreshLifecycle ??= new QueryLifecycle();
		return this._refreshLifecycle;
	}

	_getReconcileLifecycle(): QueryLifecycle {
		this._reconcileLifecycle ??= new QueryLifecycle();
		return this._reconcileLifecycle;
	}

	_queryTaskRows(): HTMLLIElement[] {
		return Array.from(
			this.target.querySelectorAll<HTMLLIElement>(TASK_ROW_SELECTOR),
		);
	}

	_createDetachedTask(taskElt: HTMLLIElement): ViewComponent | null {
		if (this.view?.createDetachedComponent) {
			return this.view.createDetachedComponent(taskElt);
		}
		return this.view?.getComponent?.(taskElt) ?? null;
	}

	_attachTaskComponent(component: ViewComponent | null) {
		if (!component) return;
		this.view?.attachComponent?.(component);
	}

	_parseTemplate<T extends Element>(
		html: string | null | undefined,
		selector: string,
	): T | null {
		if (!html) return null;
		const template = document.createElement("template");
		template.innerHTML = html.trim();
		return template.content.querySelector<T>(selector);
	}

	_parseRefreshTask(html: string) {
		return this._parseTemplate<HTMLLIElement>(html, TASK_ROW_SELECTOR);
	}

	_taskPolicy(): KeyedCollectionPolicy<HTMLLIElement, StagedTaskSwap> {
		return {
			queryRows: () => this._queryTaskRows(),
			keyOf: (row) => row.dataset.key,
			parseRow: (html) => this._parseRefreshTask(html ?? ""),
			parseEmpty: (html) =>
				this._parseTemplate<HTMLElement>(html, "li[data-role='empty']"),
			bucketOf: (row) =>
				row.dataset.completed === "true"
					? this.completedTasks
					: this.activeTasks,
			matchesRow: (el) => el.matches(TASK_ROW_SELECTOR),
			invalidRowMessage: "Invalid page-task refresh row",
			canRemove: (row) =>
				!this._hasPendingLocalFormState(
					this.view?.getComponent?.(row) ?? null,
					null,
					row,
				),
			canReplace: (current, incoming) =>
				!this._hasPendingLocalFormState(
					this.view?.getComponent?.(current) ?? null,
					incoming,
					current,
				),
			shouldDeferOrder: (bucket) =>
				Boolean(bucket.querySelector(OPEN_TASK_ROW_SELECTOR)),
			prepareSwap: async (current, incoming) => {
				const currentComp = this.view?.getComponent?.(current) ?? null;
				const open = this._restorableWidgetName(incoming, currentComp?.open);
				const replacement = this._createDetachedTask(incoming);
				if (replacement && open) {
					try {
						await replacement.activate(open);
						await replacement.prepareRender(true);
					} catch (error) {
						replacement.destroy?.();
						throw error;
					}
				}
				return { current: currentComp, replacement };
			},
			discardPrepared: (prepared) => {
				prepared?.replacement?.destroy?.();
			},
			onBeforeDetach: (rows) => {
				if (!rows.length) return;
				this.component?.emitBeforeRowsDetach?.(rows);
				if (!this._detachSubscribed) {
					for (const row of rows) this.chips?.closeChip(row);
				}
			},
			onRemove: (row) => {
				this.view?.getComponent?.(row)?.destroy?.();
			},
			onSwap: (_current, _incoming, prepared) => {
				prepared?.current?.destroy?.();
				if (prepared?.replacement) {
					this._attachTaskComponent(prepared.replacement);
					if (prepared.replacement.active) {
						prepared.replacement.render(true);
					}
				}
			},
			onInsert: (incoming) => {
				this.view?.addFlash?.(incoming);
			},
			onEmpty: (isEmpty, emptyNode) => {
				this.target
					.querySelectorAll("li[data-role='empty']")
					.forEach((empty) => {
						empty.remove();
					});
				this._isEmpty = isEmpty;
				if (isEmpty && emptyNode) {
					this.activeTasks?.append(emptyNode);
				}
			},
			onAfterCommit: () => {
				this.target.setAttribute("loaded", "");
				this._setListVisibility();
			},
		};
	}

	_discardPendingRefresh() {
		const discard = this._pendingRefreshDiscard;
		this._pendingRefreshDiscard = null;
		discard?.();
	}

	_discardPendingReconcile() {
		const pending = this._pendingReconcile;
		this._pendingReconcile = null;
		pending?.discard();
	}

	_startRefresh(token?: QueryToken<string>) {
		const lifecycle = this._getRefreshLifecycle();
		if (!token) this._discardPendingRefresh();
		const activeToken =
			token ?? lifecycle.begin("refresh", { cancelTransport: false });
		if (!activeToken) return null;
		return {
			lifecycle,
			token: activeToken,
			isStale: () => !lifecycle.isCurrent(activeToken) || this._destroyed,
		};
	}

	_trackRefreshCommit(
		prepared: PendingCommit,
		lifecycle: QueryLifecycle,
		token: QueryToken<string>,
	): PendingCommit {
		const discard = () => {
			if (this._pendingRefreshDiscard === discard) {
				this._pendingRefreshDiscard = null;
			}
			prepared.discard();
		};
		this._pendingRefreshDiscard = discard;
		return {
			commit: () => {
				if (this._pendingRefreshDiscard === discard) {
					this._pendingRefreshDiscard = null;
				}
				if (this._destroyed || !lifecycle.isCurrent(token)) {
					prepared.discard();
					return;
				}
				prepared.commit();
			},
			discard,
		};
	}

	async _prepareRefreshCommit(
		response: TaskListResponse | undefined,
		options: { token?: QueryToken<string> } = {},
	): Promise<PendingCommit | null> {
		if (!response?.html) return null;
		const run = this._startRefresh(options.token);
		if (!run) return null;

		const delta: KeyedDelta<HTMLLIElement> = diffRowsToDelta(
			this._queryTaskRows(),
			Array.from(
				response.html.querySelectorAll<HTMLLIElement>(TASK_ROW_SELECTOR),
			),
			{
				keyOf: (row) => row.dataset.key,
				fingerprintOf: (row) => row.dataset.fingerprint,
				pruneMissing: true,
				empty:
					response.html.querySelector("li[data-role='empty']")?.outerHTML ??
					null,
			},
		);

		const prepared = await prepareKeyedDelta(delta, this._taskPolicy(), {
			isStale: run.isStale,
		});
		if (prepared.fallbackRequired || prepared.cancelled) return null;
		return this._trackRefreshCommit(prepared, run.lifecycle, run.token);
	}

	async prepareRefreshDelta(
		delta: PageTaskDelta,
	): Promise<(() => void) | null> {
		const run = this._startRefresh();
		if (!run) return null;

		const prepared = await prepareKeyedDelta(delta, this._taskPolicy(), {
			isStale: run.isStale,
		});
		if (prepared.fallbackRequired) {
			const response = await this.view.load(this.component, this.route);
			if (run.isStale() || !response) return null;
			return await this.prepareRefresh(response, { token: run.token });
		}
		if (prepared.cancelled) return null;
		return this._trackRefreshCommit(prepared, run.lifecycle, run.token).commit;
	}

	async refreshDelta(delta: PageTaskDelta) {
		const commit = await this.prepareRefreshDelta(delta);
		commit?.();
	}

	updated(response: RequestResult) {
		if (!response.html) return;

		const updated = [
			response.html.querySelector<HTMLElement>("[data-role='active-tasks']"),
			response.html.querySelector<HTMLElement>(
				"[data-role='completed-header']",
			),
			response.html.querySelector<HTMLElement>("[data-role='completed-tasks']"),
		];
		if (updated.some((element) => !element)) {
			this._updated = [];
			return;
		}

		this._isEmpty = !response.html.querySelector("[data-key]");
		this._updated = updated.filter((element) => element !== null);
	}

	async prepareRefresh(
		response: TaskListResponse | undefined,
		options: { token?: QueryToken<string> } = {},
	): Promise<(() => void) | null> {
		return (
			(await this._prepareRefreshCommit(response, options))?.commit ?? null
		);
	}

	async refresh(response: RequestResult | undefined) {
		const commit = await this.prepareRefresh(response);
		commit?.();
	}

	_restorableWidgetName(taskElt: HTMLLIElement, open?: string) {
		if (!open || open === "false") return null;

		const widget = open === "true" ? taskElt.dataset.default : open;
		if (!widget) return null;

		return taskElt.querySelector(`[data-widget='${widget}']`) ? widget : null;
	}

	_hasPendingLocalFormState(
		component: ViewComponent | null,
		replacement: HTMLLIElement | null = null,
		row: HTMLLIElement | null = null,
	) {
		return Boolean(
			this.chips?.hasOpenEditor(
				(component?.elt as HTMLLIElement | null) ?? row,
			) || component?.hasProtectedState?.({ includeActive: true, replacement }),
		);
	}

	async _prepareCreated(
		createdRows: HTMLLIElement[],
		pendingKeys: Set<string>,
		isStale: () => boolean,
	): Promise<PendingCommit | null> {
		if (!createdRows.length) return null;
		const staged: {
			hasForm: boolean;
			newTask: ViewComponent;
			elt: HTMLLIElement;
		}[] = [];
		const discardStaged = () => {
			for (const { newTask } of staged) newTask.destroy?.();
			staged.length = 0;
		};

		try {
			for (const elt of createdRows) {
				if (isStale()) {
					discardStaged();
					return null;
				}
				const key = elt.dataset?.key;
				if ((key && pendingKeys.has(key)) || this._existingTask(elt)) continue;

				const newTask = this._createDetachedTask(elt);
				if (!newTask) continue;
				const hasForm = newTask.elt.dataset.default === "TaskForm";
				staged.push({ hasForm, newTask, elt });
				if (hasForm) {
					await newTask.activate("TaskForm");
					await newTask.prepareRender(true);
				}
				if (isStale()) {
					discardStaged();
					return null;
				}
			}
		} catch (error) {
			discardStaged();
			throw error;
		}

		if (!staged.length) return null;
		let settled = false;
		return {
			commit: () => {
				if (settled) return;
				settled = true;
				for (const { hasForm, newTask, elt } of staged) {
					this.activeTasks?.prepend(elt);
					this._attachTaskComponent(newTask);
					this.view?.addFlash?.(elt);
					if (hasForm) newTask.render(true);
				}
				staged.length = 0;
			},
			discard: () => {
				if (settled) return;
				settled = true;
				discardStaged();
			},
		};
	}

	async prereconcile() {
		this._discardPendingReconcile();
		const lifecycle = this._getReconcileLifecycle();
		const token = lifecycle.begin("reconcile", { cancelTransport: false });
		if (!token) return;
		const isStale = () => !lifecycle.isCurrent(token) || this._destroyed;

		const updated = this._updated || [];
		this._updated = [];
		const createdRows = this._created || [];
		this._created = [];

		const pendingKeys = new Set<string>();
		for (const section of updated) {
			if (typeof section.querySelectorAll !== "function") continue;
			for (const row of section.querySelectorAll<HTMLLIElement>(
				TASK_ROW_SELECTOR,
			)) {
				if (row.dataset?.key) pendingKeys.add(row.dataset.key);
			}
		}

		let refreshCommit: PendingCommit | null = null;
		if (updated.length > 0) {
			if (this.activeCount > 0 || this.completedCount > 0) {
				const html = document.createElement("div");
				html.append(...updated);
				refreshCommit = await this._prepareRefreshCommit({ html });
			} else {
				refreshCommit = {
					commit: () => {
						this.target.replaceChildren(...updated);
					},
					discard: () => {},
				};
			}
		}

		if (isStale()) {
			refreshCommit?.discard();
			return;
		}

		let createdCommit: PendingCommit | null = null;
		try {
			createdCommit = await this._prepareCreated(
				createdRows,
				pendingKeys,
				isStale,
			);
		} catch (error) {
			refreshCommit?.discard();
			throw error;
		}

		if (isStale()) {
			refreshCommit?.discard();
			createdCommit?.discard();
			return;
		}

		if (refreshCommit || createdCommit) {
			this._pendingReconcile = {
				commit: () => {
					refreshCommit?.commit();
					createdCommit?.commit();
				},
				discard: () => {
					refreshCommit?.discard();
					createdCommit?.discard();
				},
			};
		}
	}

	postreconcile() {
		if (this.component?.active?.name === "CreateTask") {
			this._closeOpenTasks();
		}

		const pending = this._pendingReconcile;
		this._pendingReconcile = null;
		pending?.commit();

		this.target.setAttribute("loaded", "");
		this._setListVisibility();
	}

	_closeOpenTasks() {
		const openTasks = this.target.querySelectorAll(OPEN_TASK_ROW_SELECTOR);
		openTasks.forEach((elt) => {
			const task = this.view.getComponent(elt) as Task | null;
			task?.closeOpenWidget?.();
		});
	}

	destroy() {
		if (this._destroyed) return;
		this._refreshLifecycle?.destroy();
		this._reconcileLifecycle?.destroy();
		this._discardPendingRefresh();
		this._discardPendingReconcile();
		this.chips?.closeAll();
		this._detachSubscribed = false;
		this._quickAddForm = null;
		this._quickAddInput = null;
		this._quickAddSubmit = null;
		this._quickAddError = null;
		super.destroy();
	}
}
