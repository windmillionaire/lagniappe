import { captureError } from "../shared/errors.ts";
import { request } from "../shared/index.ts";
import { withTransition } from "../shared/transitions.ts";
import type { LoadedWidget } from "../types/widgets";
import type { FilterBar, SavedConditionData } from "../widgets/filterBar.ts";
import type { IndexTable } from "../widgets/tables/indexTable.ts";
import type {
	TableColumn,
	TableVisibilityState,
} from "../widgets/tables/visibilityState.ts";
import type { SubcomponentEvent } from "./base/component.ts";
import Entity, { type PreparedEntityLayout } from "./base/entity.ts";
import type { ViewRoot } from "./base/shell.ts";

interface StatusBarResponse {
	conditions?: SavedConditionData[];
}

function isTableColumn(value: unknown): value is TableColumn {
	return Boolean(
		value &&
			typeof value === "object" &&
			"field" in value &&
			typeof value.field === "string" &&
			(!("title" in value) || typeof value.title === "string") &&
			(!("selected" in value) || typeof value.selected === "boolean"),
	);
}

type LoadedIndexTable = IndexTable & LoadedWidget;

const COMPACT_PROJECT_QUERY = "(max-width: 1023.98px)";

class Project extends Entity {
	declare TableVisibilityState?: TableVisibilityState | null;
	declare _tasksReadyPromise?: Promise<{
		filterBar: FilterBar | null;
		indexTable: LoadedIndexTable | null;
	}> | null;
	declare _suppressNextTasksLoad: boolean;
	declare _tasksExpanded: boolean;
	declare _compactLayout: boolean;
	declare _compactLayoutQuery: MediaQueryList | null;
	declare _onCompactLayoutChange: (event: MediaQueryListEvent) => void;
	declare _onProjectClick: (event: MouseEvent) => void;
	declare _tableScrollObserver: ResizeObserver | null;
	declare _tableScrollSyncFrame: number | null;
	declare _tableScrollWrapper: HTMLElement | null;
	declare _onTableScroll: (() => void) | null;
	declare _onTableVisibilityToggle: (() => void) | null;

	constructor(node: ViewRoot) {
		super(node);
		this._defaultTabId = this._tabElement("document") ? "document" : "tasks";
		this._suppressNextTasksLoad = false;
		this._tasksExpanded = false;
		this._tasksReadyPromise = null;
		this.TableVisibilityState = null;
		this._tableScrollObserver = null;
		this._tableScrollSyncFrame = null;
		this._tableScrollWrapper = null;
		this._onTableScroll = null;
		this._onTableVisibilityToggle = null;
		this._compactLayoutQuery =
			typeof window.matchMedia === "function"
				? window.matchMedia(COMPACT_PROJECT_QUERY)
				: null;
		this._compactLayout = this._compactLayoutQuery?.matches ?? false;
		this._onCompactLayoutChange = (event) => {
			if (this._compactLayout === event.matches) return;
			this._compactLayout = event.matches;
			void this._renderLayout().catch(captureError);
		};
		this._onProjectClick = (event) => {
			if (this._handleTasksExpandClick(event)) return;
			if (this._handleHeaderClick(event)) return;
			if (this._handleModelTaskFilterClick(event)) return;
		};
	}

	get secondaryCard() {
		return this.elt.querySelector<HTMLElement>("#model-tasks");
	}

	get secondaryInTabs(): boolean {
		return this.mobile || this._compactLayout;
	}

	_initialFilterRoute(): string | null {
		const params = new URLSearchParams(window.location.search);
		const model = params.get("model");
		if (model && this.key) {
			const url = new URL(
				`/projects/${this.key}/status/${model}`,
				window.location.origin,
			);
			url.searchParams.set("format", "bar");
			const completed = params.get("completed");
			if (completed === "true" || completed === "false") {
				url.searchParams.set("completed", completed);
			}
			return `${url.pathname}${url.search}`;
		}
		const filter = params.get("filter");
		if (filter) {
			return `/filters/${encodeURIComponent(filter)}?format=bar`;
		}
		return null;
	}

	_initialTabId() {
		const params = new URLSearchParams(window.location.search);
		if (params.get("model") || params.get("filter")) return "tasks";
		const raw = super._initialTabId();
		if (raw === "filters") return "tasks";
		if (raw === "info") return this._defaultTabId;
		return raw;
	}

	async init() {
		this.elt.addEventListener("click", this._onProjectClick);
		this._compactLayoutQuery?.addEventListener(
			"change",
			this._onCompactLayoutChange,
		);
		const initialFilterRoute = this._initialFilterRoute();
		if (initialFilterRoute) this._suppressNextTasksLoad = true;
		try {
			await super.init();
		} finally {
			this._suppressNextTasksLoad = false;
		}

		if (initialFilterRoute) {
			void this._applyModelTaskFilter(initialFilterRoute).catch(captureError);
			return;
		}

		const tasksTab = this._tabElement("tasks");
		if (tasksTab?.dataset.visible === "true") {
			void this._ensureTasksTab({ loadRows: true }).catch(captureError);
		}
	}

	_commitLayoutBody(prepared: PreparedEntityLayout) {
		const tabId = super._commitLayoutBody(prepared);
		this._syncTasksExpand(tabId);
		return tabId;
	}

	_tabChange(event: SubcomponentEvent) {
		super._tabChange(event);
		const name = event.detail.subcomponent.name;
		if (event.detail.subcomponent.elt.dataset.tab === "true") {
			if (name !== "tasks" && this._tasksExpanded) {
				this._tasksExpanded = false;
			}
			this._syncTasksExpand(name);
		}
		if (name === "tasks") {
			const shouldLoad = !this._suppressNextTasksLoad;
			void this._ensureTasksTab({ loadRows: shouldLoad }).catch(captureError);
		}
	}

	_syncTasksExpand(activeTabId?: string | null) {
		const tabId =
			activeTabId ??
			(this._tabElement("tasks")?.dataset.visible === "true"
				? "tasks"
				: this._tabElement("model-tasks")?.dataset.visible === "true"
					? "model-tasks"
					: "document");
		const expanded =
			tabId === "tasks" && this._tasksExpanded && !this.secondaryInTabs;
		this.elt.dataset.tasksExpanded = expanded ? "true" : "false";

		const button = this.elt.querySelector<HTMLButtonElement>(
			"button[data-role='tasks-expand']",
		);
		if (!button) return;
		button.dataset.visible =
			tabId === "tasks" && !this.secondaryInTabs ? "true" : "false";
		button.dataset.active = expanded ? "true" : "false";
		button.setAttribute("aria-pressed", expanded ? "true" : "false");
		const label = expanded ? "Collapse" : "Expand";
		const title = expanded ? "Show Model Tasks" : "Expand tasks";
		button.setAttribute("aria-label", title);
		button.title = title;
		const labelEl = button.querySelector<HTMLElement>(
			"[data-role='tasks-expand-label']",
		);
		if (labelEl) labelEl.textContent = label;
	}

	_handleTasksExpandClick(event: MouseEvent): boolean {
		const target = event.target as Element | null;
		const button = target?.closest<HTMLButtonElement>(
			"button[data-role='tasks-expand']",
		);
		if (!button || !this.elt.contains(button)) return false;
		event.preventDefault();
		event.stopPropagation();
		this._tasksExpanded = !this._tasksExpanded;
		void withTransition(() => this._syncTasksExpand("tasks"), {
			label: "project:tasks-expand",
		});
		return true;
	}

	_handleHeaderClick(event: MouseEvent): boolean {
		const target = event.target as Element | null;
		if (!target?.closest) return false;

		const projectAction = target.closest<HTMLElement>("[data-project-action]");
		if (
			projectAction?.dataset.projectAction &&
			this.elt.contains(projectAction)
		) {
			const action = projectAction.dataset.projectAction;
			event.preventDefault();
			event.stopPropagation();
			void import("../widgets/projectHeader.ts").then((mod) => {
				if (this._destroyed) return;
				if (action === "rename") mod.startProjectRename(this);
				else if (action === "description")
					mod.startProjectDescriptionEdit(this);
			});
			return true;
		}

		const editableDescription = target.closest<HTMLElement>(
			"[data-role='description'][data-editable='true']",
		);
		if (
			editableDescription &&
			this.elt.contains(editableDescription) &&
			!target.closest("a, button, input, textarea, form")
		) {
			event.preventDefault();
			event.stopPropagation();
			void import("../widgets/projectHeader.ts").then((mod) => {
				if (!this._destroyed) mod.startProjectDescriptionEdit(this);
			});
			return true;
		}

		return false;
	}

	_handleModelTaskFilterClick(event: MouseEvent): boolean {
		if (
			event.defaultPrevented ||
			event.button !== 0 ||
			event.metaKey ||
			event.ctrlKey ||
			event.shiftKey ||
			event.altKey
		) {
			return false;
		}

		const target = event.target as Element | null;
		const trigger = target?.closest<HTMLElement>("[data-project-task-filter]");
		if (!trigger || !this.elt.contains(trigger)) return false;

		const route = trigger.dataset.filterRoute;
		if (!route) return false;

		event.preventDefault();
		event.stopPropagation();
		void this._applyModelTaskFilter(route).catch(captureError);
		return true;
	}

	async _ensureTasksTab({ loadRows = true } = {}) {
		const ready = await this._initTasksTabWidgets();
		if (this._destroyed) return ready;

		const { indexTable } = ready;
		const tableEl = this.elt.querySelector<HTMLElement>("#project-tasks-table");
		const tableComp = this.getComponent(tableEl);
		if (
			loadRows &&
			indexTable &&
			tableComp &&
			!indexTable._filtered &&
			!indexTable.loading &&
			!indexTable.target.hasAttribute("loaded")
		) {
			indexTable.loaded = false;
			indexTable.loading = true;
			await tableComp.load(indexTable);
		}
		return ready;
	}

	_initTasksTabWidgets() {
		if (this._tasksReadyPromise) return this._tasksReadyPromise;
		this._tasksReadyPromise = (async () => {
			const filterBarEl = this.elt.querySelector<HTMLElement>("#filter-bar");
			const tableEl = this.elt.querySelector<HTMLElement>(
				"#project-tasks-table",
			);
			const filterBarComp = this.getComponent(filterBarEl);
			const tableComp = this.getComponent(tableEl);

			if (tableComp && !this.TableVisibilityState) {
				const { TableVisibilityState } = await import(
					"../widgets/tables/visibilityState.ts"
				);
				if (this._destroyed) return { filterBar: null, indexTable: null };
				const selected = tableComp.preload("selected");
				const columns = tableComp.preload("columns");
				this.TableVisibilityState = new TableVisibilityState({
					component: tableComp,
					view: this,
					selected: Array.isArray(selected)
						? selected.filter(
								(field): field is string => typeof field === "string",
							)
						: [],
					columns: Array.isArray(columns) ? columns.filter(isTableColumn) : [],
				}).init();
			}

			const [filterBar, indexTable] = await Promise.all([
				filterBarComp
					? (filterBarComp.loadWidget("FilterBar") as Promise<FilterBar | null>)
					: Promise.resolve(null),
				tableComp
					? (tableComp.loadWidget(
							"IndexTable",
						) as Promise<LoadedIndexTable | null>)
					: Promise.resolve(null),
			]);
			if (this._destroyed) return { filterBar: null, indexTable: null };

			if (tableComp) {
				const sorting = await tableComp.loadWidget("TableSorting");
				await sorting?.init?.();
				this._initTasksTableScroll(tableComp.elt);
			}

			return { filterBar, indexTable };
		})();
		return this._tasksReadyPromise;
	}

	_initTasksTableScroll(tableElt: HTMLElement) {
		const wrapper = tableElt.closest<HTMLElement>("[data-role='table-scroll']");
		if (!wrapper || this._tableScrollWrapper === wrapper) return;
		this._tableScrollWrapper = wrapper;
		this._onTableScroll = () => this._syncTasksTableScrolledX(wrapper);
		wrapper.addEventListener("scroll", this._onTableScroll, { passive: true });
		this._onTableVisibilityToggle = () => {
			this._scheduleTasksTableScrollOverflow(tableElt);
		};
		this.elt.addEventListener(
			"toggle-column-visibility",
			this._onTableVisibilityToggle,
		);
		this.elt.addEventListener(
			"table-columns-changed",
			this._onTableVisibilityToggle,
		);
		if (typeof ResizeObserver !== "undefined") {
			this._tableScrollObserver = new ResizeObserver(() => {
				if (!this._destroyed) this._scheduleTasksTableScrollOverflow(tableElt);
			});
			this._tableScrollObserver.observe(wrapper);
			this._tableScrollObserver.observe(tableElt);
		}
		this._syncTasksTableScrollOverflow(tableElt);
	}

	_scheduleTasksTableScrollOverflow(tableElt: HTMLElement) {
		if (this._tableScrollSyncFrame != null) return;
		this._tableScrollSyncFrame = requestAnimationFrame(() => {
			this._tableScrollSyncFrame = null;
			if (!this._destroyed) this._syncTasksTableScrollOverflow(tableElt);
		});
	}

	_syncTasksTableScrolledX(wrapper: HTMLElement) {
		const scrolled =
			wrapper.dataset.overflowX === "true" && wrapper.scrollLeft > 0
				? "true"
				: "false";
		if (wrapper.dataset.scrolledX !== scrolled) {
			wrapper.dataset.scrolledX = scrolled;
		}
	}

	_syncTasksTableScrollOverflow(tableElt: HTMLElement) {
		const wrapper = tableElt.closest<HTMLElement>("[data-role='table-scroll']");
		if (!wrapper) return;
		const next = this.mobile
			? "false"
			: tableElt.scrollWidth > wrapper.clientWidth + 1
				? "true"
				: "false";
		if (wrapper.dataset.overflowX !== next) {
			wrapper.dataset.overflowX = next;
		}
		this._syncTasksTableScrolledX(wrapper);
	}

	async _applyModelTaskFilter(route: string) {
		const tasksTab = this._tabElement("tasks");
		const tasksVisible = tasksTab?.dataset.visible === "true";

		if (!tasksVisible) {
			const tabButton = this.elt.querySelector<HTMLElement>(
				this.mobile
					? "[data-nav='mobile'] button[lp-show='tasks:active']"
					: "[data-nav='tabs'] button[lp-show='tasks:active']",
			);
			this._suppressNextTasksLoad = true;
			try {
				if (tabButton) {
					await this.renderComponent(tabButton);
				} else {
					await this.updateLayout({ activeTabId: "tasks" });
				}
			} finally {
				this._suppressNextTasksLoad = false;
			}
		}

		const [{ filterBar, indexTable }, response] = await Promise.all([
			this._ensureTasksTab({ loadRows: false }).then((ready) => {
				ready.indexTable?.showLoading("Loading tasks…");
				return ready;
			}),
			request.get<StatusBarResponse>(route),
		]);
		if (this._destroyed || !filterBar) return;
		if (response?.ok && Array.isArray(response.conditions)) {
			await filterBar.applyConditions(response.conditions);
		} else {
			indexTable?.setEmptyRowVisibility();
		}
	}

	destroy() {
		this._compactLayoutQuery?.removeEventListener(
			"change",
			this._onCompactLayoutChange,
		);
		this.elt.removeEventListener("click", this._onProjectClick);
		if (this._onTableVisibilityToggle) {
			this.elt.removeEventListener(
				"toggle-column-visibility",
				this._onTableVisibilityToggle,
			);
			this.elt.removeEventListener(
				"table-columns-changed",
				this._onTableVisibilityToggle,
			);
			this._onTableVisibilityToggle = null;
		}
		if (this._tableScrollWrapper && this._onTableScroll) {
			this._tableScrollWrapper.removeEventListener(
				"scroll",
				this._onTableScroll,
			);
		}
		this._tableScrollWrapper = null;
		this._onTableScroll = null;
		this._tableScrollObserver?.disconnect();
		this._tableScrollObserver = null;
		if (this._tableScrollSyncFrame != null) {
			cancelAnimationFrame(this._tableScrollSyncFrame);
			this._tableScrollSyncFrame = null;
		}
		this.TableVisibilityState?.destroy?.();
		this.TableVisibilityState = null;
		super.destroy();
	}
}

export default Project;
