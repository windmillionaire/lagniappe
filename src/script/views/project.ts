import { Disposables } from "../shared/disposables.ts";
import { captureError } from "../shared/errors.ts";
import { request } from "../shared/index.ts";
import { withTransition } from "../shared/transitions.ts";
import type { LoadedWidget } from "../types/widgets";
import type { FilterBar, SavedConditionData } from "../widgets/filterBar.ts";
import {
	startProjectDescriptionEdit,
	startProjectRename,
} from "../widgets/projectHeader.ts";
import type { TableAggregation } from "../widgets/tables/aggregation.ts";
import type { IndexTable } from "../widgets/tables/indexTable.ts";
import type {
	TableScrollOverflowController,
	TableVisibilityState,
} from "../widgets/tables/visibilityState.ts";
import type ViewComponent from "./base/component.ts";
import type { SubcomponentEvent } from "./base/component.ts";
import Entity, { type PreparedEntityLayout } from "./base/entity.ts";
import type { ViewRoot } from "./base/shell.ts";

function hasSavedTableAggregations(
	scopeId: string | null | undefined,
): boolean {
	if (!scopeId) return false;
	try {
		const raw = localStorage.getItem(`aggregations-${scopeId}`);
		if (!raw) return false;
		const parsed: unknown = JSON.parse(raw);
		if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
			return false;
		}
		return Object.values(parsed as Record<string, unknown>).some(
			(value) => typeof value === "string" && value !== "none",
		);
	} catch {
		return false;
	}
}

interface StatusBarResponse {
	key?: string;
	conditions?: SavedConditionData[];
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
	declare _tableScrollOverflow: TableScrollOverflowController | null;
	declare _tableAggregation: TableAggregation | null;
	declare _tableAggregationPromise: Promise<TableAggregation | null> | null;
	declare _aggregationDisposables: Disposables;

	constructor(node: ViewRoot) {
		super(node);
		this._defaultTabId = this._tabElement("document") ? "document" : "tasks";
		this._suppressNextTasksLoad = false;
		this._tasksExpanded = false;
		this._tasksReadyPromise = null;
		this.TableVisibilityState = null;
		this._tableScrollOverflow = null;
		this._tableAggregation = null;
		this._tableAggregationPromise = null;
		this._aggregationDisposables = new Disposables();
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
			if (this._handleSummaryToggleClick(event)) return;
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
		const fc = params.get("fc");
		if (fc && this.key) {
			return `/filters/${encodeURIComponent(this.key)}/test?mode=bar&contract=${encodeURIComponent(fc)}`;
		}
		return null;
	}

	_initialTabId() {
		const params = new URLSearchParams(window.location.search);
		if (params.get("model") || params.get("filter") || params.get("fc")) {
			return "tasks";
		}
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
			if (this._destroyed) return true;
			if (action === "rename") startProjectRename(this);
			else if (action === "description") startProjectDescriptionEdit(this);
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

			const [visibilityModule, filterBar, indexTable] = await Promise.all([
				tableComp && (!this.TableVisibilityState || !this._tableScrollOverflow)
					? import("../widgets/tables/visibilityState.ts")
					: Promise.resolve(null),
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

			if (tableComp && visibilityModule) {
				if (!this.TableVisibilityState) {
					this.TableVisibilityState =
						visibilityModule.TableVisibilityState.fromComponent(
							tableComp,
							this,
						).init();
				}
				if (!this._tableScrollOverflow) {
					this._tableScrollOverflow =
						visibilityModule.attachTableScrollOverflow(this, tableComp.elt);
					this._tableScrollOverflow.sync();
				}
			}

			if (
				tableComp &&
				tableComp.elt.dataset.aggregatable === "true" &&
				hasSavedTableAggregations(this.hash)
			) {
				void this._ensureTableAggregation(tableComp, { defaultOpen: true });
			}

			return { filterBar, indexTable };
		})();
		return this._tasksReadyPromise;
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
			await filterBar.applyConditions(response.conditions, {
				savedKey: response.key ?? null,
			});
		} else {
			indexTable?.setEmptyRowVisibility();
		}
	}

	_handleSummaryToggleClick(event: MouseEvent): boolean {
		const target = event.target as Element | null;
		const button = target?.closest<HTMLButtonElement>(
			"button[data-role='table-summary-toggle']",
		);
		if (!button || !this.elt.contains(button)) return false;
		event.preventDefault();
		event.stopPropagation();
		void this._toggleTableSummary().catch(captureError);
		return true;
	}

	async _ensureTableAggregation(
		tableComp: ViewComponent,
		{ defaultOpen = false } = {},
	): Promise<TableAggregation | null> {
		if (this._destroyed) return null;
		if (this._tableAggregation) return this._tableAggregation;
		if (this._tableAggregationPromise) return this._tableAggregationPromise;
		if (
			tableComp.elt.tagName !== "TABLE" ||
			tableComp.elt.dataset.aggregatable !== "true"
		) {
			return null;
		}

		this._tableAggregationPromise = import("../widgets/tables/aggregation.ts")
			.then(({ TableAggregation }) => {
				if (this._destroyed || tableComp.elt.tagName !== "TABLE") {
					return null;
				}
				const tableElt = tableComp.elt as HTMLTableElement;
				const aggregation = new TableAggregation({
					table: tableElt,
					storageKey: this.hash || null,
					defaultOpen,
					hasTrailingActionColumn: true,
					toggleButtons: () =>
						Array.from(
							this.elt.querySelectorAll<HTMLButtonElement>(
								`button[data-role="table-summary-toggle"][data-for="${tableElt.id}"]`,
							),
						),
					onStateChange: () => {
						this._tableScrollOverflow?.schedule();
					},
				}).init();

				const recalc = () => aggregation.recalculate();
				this._aggregationDisposables.add(tableComp.onRowsCommitted(recalc));
				this._aggregationDisposables.add(tableComp.onCellUpdated(recalc));
				this._aggregationDisposables.add(tableComp.onRowsFiltered(recalc));
				this._aggregationDisposables.listen(
					this.elt,
					"toggle-column-visibility",
					recalc,
				);
				this._aggregationDisposables.listen(
					this.elt,
					"table-columns-changed",
					recalc,
				);

				this._tableAggregation = aggregation;
				this._tableScrollOverflow?.schedule();
				return aggregation;
			})
			.catch((error) => {
				captureError(error, tableComp.elt);
				return null;
			})
			.finally(() => {
				this._tableAggregationPromise = null;
			});

		return this._tableAggregationPromise;
	}

	async _toggleTableSummary() {
		const tableEl = this.elt.querySelector<HTMLElement>("#project-tasks-table");
		const tableComp = this.getComponent(tableEl);
		if (tableComp?.elt.dataset.aggregatable !== "true") return;
		if (this._tableAggregation) {
			const opened = this._tableAggregation.toggleOpen();
			if (opened) this._tableAggregation.revealIfOffscreen();
			return;
		}
		const aggregation = await this._ensureTableAggregation(tableComp, {
			defaultOpen: true,
		});
		if (aggregation?.open) aggregation.revealIfOffscreen();
	}

	destroy() {
		this._aggregationDisposables.dispose();
		this._tableAggregation?.destroy();
		this._tableAggregation = null;
		this._tableAggregationPromise = null;
		this._compactLayoutQuery?.removeEventListener(
			"change",
			this._onCompactLayoutChange,
		);
		this.elt.removeEventListener("click", this._onProjectClick);
		this._tableScrollOverflow?.destroy();
		this._tableScrollOverflow = null;
		this.TableVisibilityState?.destroy?.();
		this.TableVisibilityState = null;
		super.destroy();
	}
}

export default Project;
