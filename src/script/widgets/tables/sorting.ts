import { primitives } from "../../elements/primitives.ts";
import { STYLES } from "../../generated/styles.mjs";
import { createIcon } from "../../shared/icons.ts";
import { sessionStore } from "../../shared/storage.ts";
import { withTransition } from "../../shared/transitions.ts";
import type ViewComponent from "../../views/base/component.ts";
import { Widget } from "../base/widget.ts";
import type { TableWidgets } from "./types.d.ts";
import {
	collapseEmbeddedTables,
	type TableVisibilityState,
} from "./visibilityState.ts";

type Row = HTMLTableRowElement;
type Sort = RadioSort | CheckboxSort;
type SortContainer = HTMLTableCellElement | HTMLDivElement;
type SortState = { value?: unknown; values?: unknown };

interface SavedSortState {
	lastReorderColumn?: string | null;
	sorts?: Record<string, SortState | null>;
}

// Restore only rows hidden by this sort before discarding its cache. A row
// can survive a refresh in place or return from a detached table snapshot.
function restoreHiddenRows(sort: Sort) {
	for (const row of sort.hiddenRows ?? []) row.dataset.visible = "true";
}

interface TableSortingAttributes {
	view: {
		elt: HTMLElement;
		hash?: string;
		mobile?: boolean;
		TableVisibilityState?: TableVisibilityState | null;
	};
	component: ViewComponent;
	target: HTMLElement;
	kind?: string;
	visible?: boolean;
	modified?: boolean;
}

export class TableSorting extends Widget<
	ViewComponent,
	TableSortingAttributes["view"]
> {
	declare target: HTMLElement;
	declare route?: string;
	declare columns: unknown[];
	declare sorts: Map<string, Sort>;
	declare containers: Map<string, SortContainer>;
	declare toggles: Map<string, HTMLButtonElement>;
	declare headers: Map<string, HTMLTableCellElement>;
	declare lastReorderColumn: string | null;
	declare initialized: boolean;
	declare _pendingSortLoadSeq: number;
	declare _onFilterToggle: (event: Event) => void;

	constructor(attributes: TableSortingAttributes) {
		super(attributes as unknown as Record<string, unknown>);
		const columns = this.component.preload("columns");
		this.columns = Array.isArray(columns) ? columns : [];
		this.sorts = new Map();
		this.containers = new Map();
		this.toggles = new Map();
		this.headers = new Map();
		this.lastReorderColumn = null;
		this.initialized = false;
		this._pendingSortLoadSeq = 0;
		this._onFilterToggle = this._filterToggle.bind(this);
	}

	get storageKey() {
		return `sorts-${this.view.hash}`;
	}

	get header() {
		return this.component.elt.querySelector<HTMLTableRowElement>(
			"thead > tr:first-child",
		);
	}

	get body() {
		return this.component.elt.querySelector("tbody");
	}

	// Lazy column indexes must include rows temporarily hidden by other filters.
	get loadedRows() {
		return (
			this.body?.querySelectorAll<Row>(
				':scope > tr:not([data-role="loading"], [data-role="empty"], [lp-load])',
			) ?? []
		);
	}

	get rows() {
		return Array.from(this.loadedRows).filter(
			(row) => row.dataset.visible !== "false",
		);
	}

	_indexTable() {
		return (
			(this.component?.widgets as TableWidgets | undefined)?.IndexTable ?? null
		);
	}

	async _ensureAllRowsLoaded(button?: HTMLElement | null): Promise<boolean> {
		const indexTable = this._indexTable();
		if (!indexTable?.hasMore) return true;

		const seq = ++this._pendingSortLoadSeq;
		button?.setAttribute("aria-busy", "true");
		try {
			const loaded = await indexTable.loadAllRows();
			if (
				this._destroyed ||
				!loaded ||
				seq !== this._pendingSortLoadSeq ||
				indexTable.hasMore
			) {
				return false;
			}
			return true;
		} finally {
			button?.removeAttribute("aria-busy");
		}
	}

	async _restoreSavedAfterLoadAll(saved: SavedSortState) {
		const indexTable = this._indexTable();
		if (!indexTable?.hasMore) return;
		const ok = await indexTable.loadAllRows();
		if (
			this._destroyed ||
			!ok ||
			indexTable.isFiltered ||
			indexTable.hasMore ||
			this._hasActiveSorts()
		) {
			return;
		}
		this.containers.forEach((container) => {
			container.remove();
		});
		this.sorts = new Map();
		this.containers = new Map();
		this.toggles = new Map();
		this.headers = new Map();
		this.lastReorderColumn = null;
		this._setSortingToggles();
		this._registerColumns(saved, { clearIndicators: true });
		this._restoreLastReorderColumn(saved);
		if (this._hasActiveSorts()) this.sort();
		else this._syncActiveSortColumns();
	}

	async init() {
		if (this._destroyed || this.initialized) return;
		this.initialized = true;

		this._setSortingToggles();
		const saved = this._loadState();
		const hasSavedSorts = Boolean(
			saved?.sorts && Object.keys(saved.sorts).length > 0,
		);
		const indexTable = this._indexTable();

		if (hasSavedSorts && saved && indexTable?.hasMore) {
			this._registerColumns(null);
			await this._restoreSavedAfterLoadAll(saved);
			if (this._destroyed) return;
		} else {
			this._registerColumns(saved);
			this._restoreLastReorderColumn(saved);
			if (this._hasActiveSorts()) this.sort();
		}

		this.disposables.listen(
			this.view.elt,
			"toggle-column-filter",
			this._onFilterToggle,
		);
		this.disposables.add(
			this.component.onRowsCommitted?.(() => this.refreshRows()),
		);
		this.disposables.add(
			this.component.onCellUpdated?.((cell) => this.updateCell(cell)),
		);
	}

	_filterToggle(e: Event) {
		if (this._destroyed || !("detail" in e)) return;
		const { detail } = e;
		if (
			!detail ||
			typeof detail !== "object" ||
			!("column" in detail) ||
			typeof detail.column !== "string"
		)
			return;
		const { column } = detail;
		if (this.view.mobile) {
			if (this._indexTable()?.hasMore) {
				void this._toggleMobileColumn(column);
			} else {
				void this._commitMobileToggle(column);
			}
		} else {
			void this._toggleColumn(
				column,
				"button" in detail && detail.button instanceof HTMLElement
					? detail.button
					: null,
			);
		}
	}

	async _toggleMobileColumn(column: string) {
		const ready = await this._ensureAllRowsLoaded(
			this.toggles.get(column) ?? null,
		);
		if (!ready || this._destroyed) return;
		await this._commitMobileToggle(column);
	}

	_commitMobileToggle(column: string) {
		return withTransition(
			() => {
				if (this._destroyed) return;
				const current = this.sorts.get(column);
				if (!current) return;
				const sort = this._enableSort(current);
				const container = this.containers.get(column);
				if (!container) return;
				const nextVisible = container.dataset.visible !== "true";
				container.dataset.visible = nextVisible ? "true" : "false";
				const toggle = this.toggles.get(column);
				if (toggle) {
					toggle.dataset.expanded = nextVisible ? "true" : "false";
					toggle.setAttribute("aria-expanded", nextVisible ? "true" : "false");
					toggle.dataset.active = sort.active ? "true" : "false";
				}
			},
			{ label: "table-sorting:toggle-mobile" },
		);
	}

	reset() {
		if (this._destroyed) return;
		collapseEmbeddedTables(this.body);
		let reorderRows = false;
		const showRows = new Set<Row>();
		this.sorts.forEach((sort) => {
			if (sort.reordering && sort.sorted) reorderRows = true;
			for (const row of sort.hiddenRows ?? []) showRows.add(row);
			sort.clear();
		});
		const initialOrder = this._resetRows(reorderRows, showRows);
		if (initialOrder) {
			const rows = this.rows;
			rows.sort((a, b) => {
				return (initialOrder.get(a) ?? 0) - (initialOrder.get(b) ?? 0);
			});
			this.body?.append(...rows);
		}
		this.containers.forEach((container) => {
			container.remove();
		});
		this._clearState();
		this._syncActiveSortColumns();
		this.containers = new Map();
		this.toggles = new Map();
		this.headers = new Map();
		this.lastReorderColumn = null;
		this._setSortingToggles();
		this._registerColumns(null, { clearIndicators: true });
		this.component.emitRowsFiltered?.();
	}

	/**
	 * Rebuild row-value caches after server row replacement while preserving active sorts.
	 *
	 */
	refreshRows() {
		if (this._destroyed || !this.initialized) return;

		this.sorts.forEach(restoreHiddenRows);
		const saved = {
			lastReorderColumn: this.lastReorderColumn,
			sorts: Object.fromEntries(
				Array.from(this.sorts, ([column, sort]): [string, SortState | null] => [
					column,
					sort.state,
				]),
			),
		};
		this.containers.forEach((container) => {
			container.remove();
		});
		this.sorts = new Map();
		this.containers = new Map();
		this.toggles = new Map();
		this.headers = new Map();
		this.lastReorderColumn = null;
		this._setSortingToggles();

		this._registerColumns(saved, { clearIndicators: true });
		this._restoreLastReorderColumn(saved);
		if (this._hasActiveSorts()) this.sort();
		else this._syncActiveSortColumns();
	}

	/**
	 * Update cached sort metadata for a single edited cell without rebuilding
	 * every column's sort controls or row caches.
	 */
	updateCell(cell: HTMLTableCellElement) {
		if (this._destroyed || !this.initialized) return;
		const column = cell.dataset.column;
		const row = cell.closest<Row>("tr");
		if (!column || !row) return;
		const sort = this.sorts.get(column);
		if (!sort) return;

		if (sort instanceof CheckboxSort) {
			if (!sort.initialized) {
				const nonEmpty = this._categoricalColumnsWithValues(new Set([column]));
				const toggle = this.toggles.get(column);
				if (toggle) {
					toggle.dataset.visible = nonEmpty.has(column) ? "true" : "false";
				}
				return;
			}
			const wasActive = sort.active;
			const savedState = sort.state;
			const wasVisible =
				this.containers.get(column)?.dataset.visible === "true";
			restoreHiddenRows(sort);
			sort.clear();
			this.containers.get(column)?.remove();
			this.containers.delete(column);
			this._enableSort(sort);
			if (savedState) sort.restore(savedState);
			const container = this.containers.get(column);
			if (container && wasVisible) container.dataset.visible = "true";
			if (wasActive || sort.active) this.sort();
			return;
		}

		if (!sort.initialized) return;
		if (cell.dataset.sortValue !== undefined) {
			sort.rowValues?.set(row, sort.parseValue(cell.dataset.sortValue));
		} else {
			sort.rowValues?.delete(row);
		}
		if (sort.active) this.sort();
	}

	_categoricalColumnsWithValues(columns: Set<string>) {
		const nonEmpty = new Set<string>();
		if (!columns.size) return nonEmpty;
		for (const row of this.loadedRows) {
			const cells = row.cells?.length
				? Array.from(row.cells)
				: Array.from(
						row.querySelectorAll<HTMLTableCellElement>(
							"td[data-column][data-sort-value]",
						),
					);
			for (const cell of cells) {
				const column = cell.dataset.column;
				if (!column || !columns.has(column) || nonEmpty.has(column)) continue;
				const raw = cell.dataset.sortValue;
				if (!raw || raw === "{}") continue;
				const parsed: unknown = JSON.parse(raw);
				if (
					parsed &&
					typeof parsed === "object" &&
					!Array.isArray(parsed) &&
					Object.keys(parsed).length > 0
				) {
					nonEmpty.add(column);
					if (nonEmpty.size === columns.size) return nonEmpty;
				}
			}
		}
		return nonEmpty;
	}

	_registerColumns(
		saved: SavedSortState | null = null,
		{ clearIndicators = false } = {},
	) {
		const categorical = new Set<string>();
		const columns: { column: string; ordering: string }[] = [];
		this.header
			?.querySelectorAll<HTMLTableCellElement>("th[data-ordering]")
			.forEach((th) => {
				const column = th.dataset.column;
				const ordering = th.dataset.ordering;
				if (!column || !ordering) return;
				this.headers.set(column, th);
				if (clearIndicators) this._clearSortIndicator(column);
				this._createSort(column, ordering);
				columns.push({ column, ordering });
				if (ordering === "categorical") categorical.add(column);
			});

		const hasMore = Boolean(this._indexTable()?.hasMore);
		const nonEmptyCategorical = hasMore
			? categorical
			: this._categoricalColumnsWithValues(categorical);

		for (const { column, ordering } of columns) {
			const sort = this.sorts.get(column);
			if (!sort) continue;
			const savedColumnState = saved?.sorts?.[column];
			if (savedColumnState) {
				this._enableSort(sort);
				sort.restore(savedColumnState);
				continue;
			}
			const toggle = this.toggles.get(column);
			if (toggle) {
				const visible =
					ordering !== "categorical" ||
					hasMore ||
					nonEmptyCategorical.has(column);
				toggle.dataset.visible = visible ? "true" : "false";
			}
		}
	}

	_loadState(): SavedSortState | null {
		const saved = sessionStore.getJSON(this.storageKey);
		if (saved === null) return null;
		if (typeof saved === "object" && saved !== null && !Array.isArray(saved))
			return saved;
		sessionStore.remove(this.storageKey);
		return null;
	}

	_saveState() {
		const sorts: Record<string, SortState> = {};

		this.sorts.forEach((sort) => {
			const state = sort.state;
			if (state) sorts[sort.column] = state;
		});

		if (Object.keys(sorts).length) {
			sessionStore.setJSON(this.storageKey, {
				lastReorderColumn: this.lastReorderColumn,
				sorts: sorts,
			});
		} else {
			this._clearState();
		}
	}

	_clearState() {
		sessionStore.remove(this.storageKey);
	}

	_restoreLastReorderColumn(saved: SavedSortState | null) {
		const savedSort = saved?.lastReorderColumn
			? this.sorts.get(saved.lastReorderColumn)
			: undefined;
		if (savedSort?.active && savedSort.reordering) {
			this.lastReorderColumn = savedSort.column;
			return;
		}

		const activeSort = Array.from(this.sorts.values()).find((sort) => {
			return sort.active && sort.reordering;
		});
		this.lastReorderColumn = activeSort?.column || null;
	}

	_hasActiveSorts() {
		return Array.from(this.sorts.values()).some((sort) => sort.active);
	}

	_columnTitle(column: string) {
		const header = this.headers.get(column);
		const title = header
			?.querySelector<HTMLElement>("[data-role='title']")
			?.textContent?.trim();
		return title || column;
	}

	_mobileControlsRoot() {
		return document.getElementById("mobile-controls");
	}

	_clearSortIndicator(column: string) {
		const header = this.headers.get(column);
		if (header) header.dataset.sorting = "false";

		const title = this._columnTitle(column);
		const desktopButton = header?.querySelector<HTMLButtonElement>(
			"button[data-toggle='filter']",
		);
		if (desktopButton) {
			const label = `Sort ${title}`;
			desktopButton.title = label;
			desktopButton.setAttribute("aria-label", label);
		}

		if (this.view.mobile) {
			const toggle = this.toggles.get(column);
			if (toggle) {
				toggle.dataset.active = "false";
				toggle.dataset.expanded = "false";
				toggle.setAttribute("aria-expanded", "false");
			}
			const status = this._mobileControlsRoot()?.querySelector<HTMLElement>(
				`[data-column="${column}"] [data-role="sort-status"]`,
			);
			if (status) {
				status.textContent = "";
				status.dataset.visible = "false";
			}
		}
	}

	_markSortActive(sort: Sort) {
		const header = this.headers.get(sort.column);
		if (header) header.dataset.sorting = "true";
		const summary = sort.summary;
		const title = this._columnTitle(sort.column);

		const desktopButton = header?.querySelector<HTMLButtonElement>(
			"button[data-toggle='filter']",
		);
		if (desktopButton && summary) {
			desktopButton.title = `Sorted: ${summary} (click to clear)`;
			desktopButton.setAttribute(
				"aria-label",
				`Clear ${title} sort (${summary})`,
			);
		}

		if (!this.view.mobile) return;

		const toggle = this.toggles.get(sort.column);
		if (toggle) toggle.dataset.active = "true";
		const status = this._mobileControlsRoot()?.querySelector<HTMLElement>(
			`[data-column="${sort.column}"] [data-role="sort-status"]`,
		);
		if (status) {
			status.textContent = summary ?? "";
			status.dataset.visible = summary ? "true" : "false";
		}
	}

	_setSortingToggles() {
		const container = this.view.mobile
			? this._mobileControlsRoot()
			: this.header;

		container
			?.querySelectorAll<HTMLButtonElement>("button[data-toggle='filter']")
			.forEach((button) => {
				const column =
					button.closest<HTMLElement>("[data-column]")?.dataset.column;
				if (column) this.toggles.set(column, button);
			});
	}

	async _toggleColumn(column: string, button: HTMLElement | null) {
		if (this._indexTable()?.hasMore) {
			const ready = await this._ensureAllRowsLoaded(
				button ?? this.toggles.get(column) ?? null,
			);
			if (!ready || this._destroyed) return;
		}
		await withTransition(
			() => {
				if (this._destroyed) return;
				const current = this.sorts.get(column);
				if (!current) return;
				const sort = this._enableSort(current);
				if (sort.disabled) return;

				const visible = this.visible;
				const container = this.containers.get(column);
				if (!container) return;
				this.containers.forEach((candidate) => {
					if (candidate !== container) candidate.dataset.visible = "false";
				});

				if (button && sort.active) {
					this.visible = false;
					sort.sortedBy = null;
					this.sort();
				} else if (this.visible && container.dataset.visible === "true") {
					this.visible = false;
				} else {
					container.dataset.visible = "true";
					this.visible = true;
				}

				this.modified = visible !== this.visible;
				if (this.modified && this.visible) {
					this.component.deactivateOverlays?.(this);
					if (this.component.active && this.component.active !== this) {
						this.component.active.disable();
					}
					this.component.active = this;
					this.component.render(true);
				} else if (this.modified && !this.visible) {
					this.component.active = null;
					this.component.render(false);
				}
			},
			{ label: "table-sorting:toggle" },
		);
	}

	_resetRows(reorderRows: boolean, showRows: Set<Row>) {
		if (!reorderRows && showRows.size === 0) return null;
		const initialOrder = reorderRows ? new WeakMap<Row, number>() : null;

		this.body?.querySelectorAll("tr").forEach((row) => {
			if (showRows.has(row)) {
				row.dataset.visible = "true";
			}
			if (!initialOrder) return;

			const modifiedColumn = Number(
				row.querySelector<HTMLTableCellElement>(`td[data-column="modified"]`)
					?.dataset.sortValue || 0,
			);
			initialOrder.set(row, modifiedColumn * -1);
		});

		return initialOrder;
	}

	_visibilityState(): TableVisibilityState | null {
		return (
			this.view.TableVisibilityState ??
			(this.component.widgets as TableWidgets | undefined)?.TableVisibility
				?.state ??
			null
		);
	}

	_activeFormSortRefs(): string[] {
		const formSort = this.sorts.get("form");
		if (
			formSort instanceof CheckboxSort &&
			formSort.active &&
			formSort.sortValues.length === 1
		) {
			return [formSort.sortValues[0]];
		}
		return [];
	}

	_syncActiveSortColumns() {
		this._visibilityState()?.setActiveSortRefs?.(this._activeFormSortRefs());
	}

	sort() {
		if (this._destroyed) return;
		collapseEmbeddedTables(this.body);
		this._syncActiveSortColumns();
		let reorderRows = false;
		const showRows = new Set<Row>();

		const visibilityState = this._visibilityState();
		if (visibilityState?.columns?.length) {
			const unavailable = new Set(
				visibilityState.columns
					.filter((column) => !visibilityState.isColumnAvailable(column))
					.map((column) => column.field),
			);
			this.sorts.forEach((sort) => {
				if (!unavailable.has(sort.column)) return;
				if (sort.reordering && sort.sorted) reorderRows = true;
				for (const row of sort.hiddenRows ?? []) showRows.add(row);
				if (this.lastReorderColumn === sort.column) {
					this.lastReorderColumn = null;
				}
				if (sort.active || sort.sorted || this.containers.has(sort.column)) {
					this._resetSort(sort);
				}
			});
		}

		// clear inactive sorts, track rows hidden by inactive sorts
		this.sorts.forEach((sort) => {
			if (sort.reordering && this.lastReorderColumn !== sort.column) {
				// deactivate previous reordering sort
				sort.sortedBy = null;
			}

			if (sort.active || !sort.sorted) return;

			for (const row of sort.hiddenRows ?? []) showRows.add(row);

			if (sort.reordering) reorderRows = true;

			this._resetSort(sort);
		});

		// Active filters may change from one value to another. Restore rows hidden
		// by the previous active values before applying the current active filters.
		this.sorts.forEach((sort) => {
			if (!sort.active || !sort.hiddenRows) return;
			sort.hiddenRows.forEach((row) => {
				showRows.add(row);
			});
		});

		// Reset visibility and return initial order (date modified)
		const initialOrder = this._resetRows(reorderRows, showRows);

		// filter by non-reordering sorts
		this.sorts.forEach((sort) => {
			if (!sort.active || sort.reordering) return;
			sort.sort();
			this._markSortActive(sort);
		});

		// most recent reordering sort or initial order
		const reorderingSort =
			this.lastReorderColumn === null
				? undefined
				: this.sorts.get(this.lastReorderColumn);
		if (reorderingSort?.active) {
			reorderingSort.sort();
			this._markSortActive(reorderingSort);
		} else if (initialOrder) {
			const rows = this.rows;
			rows.sort((a, b) => {
				return (initialOrder.get(a) ?? 0) - (initialOrder.get(b) ?? 0);
			});
			this.body?.append(...rows);
			this.lastReorderColumn = null;
		}

		this._saveState();
		this.component.emitRowsFiltered?.();
	}

	_createContainer(column: string) {
		const container = this.view.mobile
			? this._createSection(column)
			: this._createCell(column);
		this.containers.set(column, container);
		return container;
	}

	_createCell(column: string) {
		const cell = document.createElement("td");
		cell.colSpan = this.component.elt.querySelectorAll("th").length;
		cell.className = STYLES.table.filters.bar;
		cell.dataset.sorts = column;
		cell.dataset.visible = "false";
		this.target.appendChild(cell);
		return cell;
	}

	_createSection(column: string) {
		const section = document.createElement("div");
		section.className = STYLES.table.filters.panel;
		section.dataset.sorts = column;
		section.dataset.visible = "false";
		const controls = this._mobileControlsRoot();
		controls?.querySelector(`[data-column="${column}"]`)?.after(section);
		return section;
	}

	_closeBar() {
		if (!this.visible) return;
		void withTransition(
			() => {
				if (this._destroyed || !this.visible) return;
				this.visible = false;
				this.containers.forEach((candidate) => {
					candidate.dataset.visible = "false";
				});
				this.modified = true;
				if (this.component.active === this) {
					this.component.active = null;
				}
				this.component.render(false);
			},
			{ label: "table-sorting:close" },
		);
	}

	_createCloseButton() {
		const wrap = document.createElement("div");
		wrap.className = `${STYLES.form.header.controls} ml-auto shrink-0`;
		const button = wrap.appendChild(document.createElement("button"));
		button.type = "button";
		button.dataset.role = "sort-bar-close";
		button.dataset.kind = "close";
		button.className = STYLES.toggle.container;
		button.setAttribute("aria-label", "Close sort controls");
		button.title = "Close";
		button.appendChild(createIcon("close"));
		button.addEventListener("click", (event) => {
			event.preventDefault();
			event.stopPropagation();
			this._closeBar();
		});
		return wrap;
	}

	_createCheckboxElement(sort: CheckboxSort) {
		const container = this.containers.get(sort.column);
		if (!container) return;
		if (sort.options === null) return;

		if (!this.view.mobile) {
			const header = container.appendChild(document.createElement("div"));
			header.className = "mb-2 flex items-center justify-between gap-3";
			const label = header.appendChild(document.createElement("div"));
			label.className = STYLES.table.filters.barLabel;
			label.textContent = this._columnTitle(sort.column);
			header.appendChild(this._createCloseButton());
		}
		const element = container.appendChild(document.createElement("div"));

		if (Object.keys(sort.options).length > 4 && !this.view.mobile) {
			element.className = `grid grid-cols-[repeat(auto-fit,minmax(120px,1fr))] gap-3`;
		} else if (!this.view.mobile) {
			element.className = `flex flex-row flex-wrap gap-4`;
		} else {
			element.className = `flex flex-col gap-2`;
		}
		sort.createOptions(element);
	}

	_createRadioElement(sort: RadioSort) {
		const container = this.containers.get(sort.column);
		if (!container) return;
		const host = this.view.mobile
			? container
			: container.appendChild(document.createElement("div"));
		if (!this.view.mobile) {
			host.className = "flex items-center justify-between gap-3";
		}
		const element = host.appendChild(document.createElement("fieldset"));
		element.className = this.view.mobile
			? `flex flex-row flex-wrap gap-2`
			: `flex min-w-0 flex-1 flex-row flex-wrap items-center gap-2.5`;
		if (!this.view.mobile) {
			const label = element.appendChild(document.createElement("span"));
			label.className = `${STYLES.table.filters.barLabel} mr-1`;
			label.textContent = this._columnTitle(sort.column);
			host.appendChild(this._createCloseButton());
		}
		sort.createOptions(element);
	}

	_createSortElement(sort: Sort) {
		if (sort instanceof CheckboxSort) {
			this._createCheckboxElement(sort);
		} else {
			this._createRadioElement(sort);
		}
	}

	_enableSort(sort: Sort) {
		sort.init();

		const toggle = this.toggles.get(sort.column);
		if (toggle) toggle.dataset.visible = sort.disabled ? "false" : "true";
		if (sort.disabled) return sort;

		const container =
			this.containers.get(sort.column) ?? this._createContainer(sort.column);

		if (!container.children.length) {
			this._createSortElement(sort);
		}

		return sort;
	}

	_resetSort(sort: Sort) {
		sort.clear();
		const container = this.containers.get(sort.column);
		if (container) {
			container.remove();
			this.containers.delete(sort.column);
		}
		this._clearSortIndicator(sort.column);
	}

	_createSort(column: string, ordering: string) {
		const sort =
			ordering === "categorical"
				? new CheckboxSort(this, column)
				: new RadioSort(this, column, ordering);
		this.sorts.set(column, sort);
		return sort;
	}

	destroy() {
		if (this._destroyed) return;
		this._pendingSortLoadSeq += 1;
		this.initialized = false;
		this.visible = false;
		for (const container of this.containers.values()) container.remove();
		this.containers.clear();
		this.sorts.clear();
		this._visibilityState()?.setActiveSortRefs?.([]);
		this.toggles.clear();
		this.headers.clear();
		this.lastReorderColumn = null;
		super.destroy();
	}
}

class RadioSort {
	declare orchestrator: TableSorting;
	declare column: string;
	declare ordering: string;
	declare reordering: boolean;
	declare rowValues: WeakMap<Row, unknown> | null;
	declare hiddenRows: Set<Row> | null;
	declare sortedBy: number | boolean | null;
	declare sortValue: string | null;
	declare initialized: boolean;
	declare sorted: boolean;

	constructor(orchestrator: TableSorting, column: string, ordering: string) {
		this.orchestrator = orchestrator;
		this.column = column;
		this.ordering = ordering;
		this.reordering =
			this.ordering === "numeric" ||
			this.ordering === "date" ||
			this.ordering === "time" ||
			this.ordering === "lexical";
		this.rowValues = null;
		this.hiddenRows = null;
		this.sortedBy = null;
		this.sortValue = null;
		this.initialized = false;
		this.sorted = false;
	}

	get disabled() {
		return false;
	}

	get active() {
		return this.sortedBy != null;
	}

	get defaultValue() {
		return ["boolean", "exists"].includes(this.ordering) ? "all" : "none";
	}

	get state() {
		return this.active ? { value: this.sortValue } : null;
	}

	get summary(): string | null {
		if (!this.active || !this.sortValue) return null;
		return (
			this.options.find((option) => option.value === this.sortValue)?.label ??
			null
		);
	}

	get options() {
		const setOptions = (options: { value: string; label: string }[]) => {
			if (this.sortValue === null) this.sortValue = this.defaultValue;
			return options;
		};

		switch (this.ordering) {
			case "boolean":
				return setOptions([
					{ value: "all", label: "All" },
					{ value: "true", label: "True" },
					{ value: "false", label: "False" },
				]);
			case "exists":
				return setOptions([
					{ value: "all", label: "All" },
					{ value: "with", label: "With" },
					{ value: "without", label: "Without" },
				]);
			case "date":
				return setOptions([
					{ value: "none", label: "None" },
					{ value: "asc", label: "Oldest → Newest" },
					{ value: "desc", label: "Newest → Oldest" },
				]);
			case "time":
				return setOptions([
					{ value: "none", label: "None" },
					{ value: "asc", label: "Earliest → Latest" },
					{ value: "desc", label: "Latest → Earliest" },
				]);
			case "numeric":
				return setOptions([
					{ value: "none", label: "None" },
					{ value: "asc", label: "Low → High" },
					{ value: "desc", label: "High → Low" },
				]);
			default:
				return setOptions([
					{ value: "none", label: "None" },
					{ value: "asc", label: "A → Z" },
					{ value: "desc", label: "Z → A" },
				]);
		}
	}

	createOptions(element: HTMLElement) {
		for (const option of this.options) {
			element.appendChild(
				primitives.radio({
					name: this.column,
					value: option.value,
					label: option.label,
					kind: this.orchestrator.kind,
					checked: this.sortValue === option.value,
					styles: {
						label: STYLES.table.filters.option,
					},
				}),
			);
		}

		element.addEventListener("change", (e) => {
			if (!(e.target instanceof HTMLInputElement)) return;
			this.sortValue = e.target.value;
			this.sortedBy = this.sortBy(this.sortValue);
			if (!this.rowValues) this.init();
			if (this.reordering) {
				this.orchestrator.lastReorderColumn =
					this.sortedBy !== null ? this.column : null;
			}
			this.orchestrator.sort();
		});
	}

	restore(state?: SortState | null) {
		if (typeof state?.value !== "string" || !state.value) return;
		if (!this.options.some((option) => option.value === state.value)) return;

		this.sortValue = state.value;
		this.sortedBy = this.sortBy(this.sortValue);
		if (!this.active) return;

		this.orchestrator.containers
			.get(this.column)
			?.querySelectorAll<HTMLInputElement>("input[type='radio']")
			.forEach((input) => {
				if (input.name === this.column) {
					input.checked = input.value === this.sortValue;
				}
			});
	}

	init() {
		if (this.initialized) return;

		const rowValues = new WeakMap<Row, unknown>();
		this.rowValues = rowValues;
		this.orchestrator.loadedRows.forEach((row) => {
			const cell = row.querySelector<HTMLTableCellElement>(
				`td[data-column="${this.column}"][data-sort-value]`,
			);
			if (cell?.dataset.sortValue === undefined) return;
			rowValues.set(row, this.parseValue(cell.dataset.sortValue));
		});
		this.initialized = true;
		return this;
	}

	parseValue(raw: string): unknown {
		const value: unknown = JSON.parse(raw);
		if (this.ordering !== "time" || typeof value !== "string") return value;
		// Rendered times use an ISO placeholder date. Compare wall-clock values
		// without interpreting that date in the browser's timezone.
		const time = /^(?:\d{4}-\d{2}-\d{2}T)?(\d{2}):(\d{2})(?::(\d{2}))?$/.exec(
			value,
		);
		if (!time) return null;
		return Number(time[1]) * 3600 + Number(time[2]) * 60 + Number(time[3] ?? 0);
	}

	sortBy(value: string) {
		switch (value) {
			case "none":
				return null;
			case "all":
				return null;
			case "asc":
				return 1;
			case "desc":
				return -1;
			case "true":
				return true;
			case "false":
				return false;
			case "with":
				return true;
			case "without":
				return false;
			default:
				return null;
		}
	}

	sort() {
		const { rowValues, sortedBy } = this;
		if (!rowValues || sortedBy === null) return;
		const hiddenRows = new Set<Row>();
		this.hiddenRows = hiddenRows;

		const rows = this.orchestrator.rows;

		if (typeof sortedBy === "boolean") {
			rows.forEach((row) => {
				const data = rowValues.get(row);
				if ((data ?? false) === sortedBy) {
					row.dataset.visible = "true";
				} else {
					row.dataset.visible = "false";
					hiddenRows.add(row);
				}
			});
			this.sorted = true;
			return;
		}

		const visible: Row[] = [];
		const hidden: Row[] = [];
		rows.forEach((row) => {
			const value = rowValues.get(row);
			if (value === undefined || value === null || value === "")
				hidden.push(row);
			else visible.push(row);
		});

		hidden.forEach((row) => {
			row.dataset.visible = "false";
			hiddenRows.add(row);
		});

		if (
			this.ordering === "numeric" ||
			this.ordering === "date" ||
			this.ordering === "time"
		) {
			visible.sort((a, b) => {
				const aVal = rowValues.get(a);
				const bVal = rowValues.get(b);
				return (Number(aVal) - Number(bVal)) * sortedBy;
			});
		} else if (this.ordering === "lexical") {
			visible.sort((a, b) => {
				const aVal = rowValues.get(a);
				const bVal = rowValues.get(b);
				return String(aVal).localeCompare(String(bVal)) * sortedBy;
			});
		}

		this.orchestrator.body?.append(...visible);
		this.sorted = true;
	}

	clear() {
		this.initialized = false;
		this.sortedBy = null;
		this.hiddenRows = null;
		this.rowValues = null;
		this.sorted = false;
		this.sortValue = this.defaultValue;
	}
}

const OPTIONS = Symbol("options");

class CheckboxSort {
	declare orchestrator: TableSorting;
	declare column: string;
	declare ordering: "categorical";
	declare reordering: false;
	declare rowValues: WeakMap<Row, string[]> | null;
	declare hiddenRows: Set<Row> | null;
	declare options: Record<string, string> | typeof OPTIONS | null;
	declare sortedBy: string[] | null;
	declare sortValues: string[];
	declare initialized: boolean;
	declare sorted: boolean;

	constructor(orchestrator: TableSorting, column: string) {
		this.orchestrator = orchestrator;
		this.column = column;
		this.ordering = "categorical";
		this.reordering = false;
		this.rowValues = null;
		this.hiddenRows = null;
		this.options = OPTIONS;
		this.sortedBy = null;
		this.sortValues = [];
		this.initialized = false;
		this.sorted = false;
	}

	get active() {
		return this.sortedBy != null;
	}

	get state() {
		return this.active ? { values: this.sortValues } : null;
	}

	get summary(): string | null {
		if (!this.active || !this.sortValues.length) return null;
		if (
			this.sortValues.length === 1 &&
			this.options !== null &&
			this.options !== OPTIONS
		) {
			return this.options[this.sortValues[0]] ?? "1 selected";
		}
		return `${this.sortValues.length} selected`;
	}

	get disabled() {
		if (this.options === OPTIONS) this.init();
		return this.options === null;
	}

	init() {
		if (this.initialized) return;

		this.rowValues = new WeakMap<Row, string[]>();
		const options: Record<string, string> = {};

		for (const row of this.orchestrator.loadedRows) {
			const cell = row.querySelector<HTMLTableCellElement>(
				`td[data-column="${this.column}"][data-sort-value]`,
			);
			if (cell?.dataset.sortValue === undefined) continue;

			const parsed: unknown = JSON.parse(cell.dataset.sortValue);
			if (!parsed || typeof parsed !== "object" || Array.isArray(parsed))
				continue;
			for (const [key, label] of Object.entries(parsed))
				options[key] = String(label);
			this.rowValues.set(row, Object.keys(parsed));
		}

		this.options = Object.keys(options).length ? options : null;

		this.initialized = true;
		return this;
	}

	createOptions(element: HTMLElement) {
		if (this.options === null || this.options === OPTIONS) return;

		Object.entries(this.options).forEach(([key, value]) => {
			element.appendChild(
				primitives.checkbox({
					name: key,
					kind: this.orchestrator.kind,
					label: value,
					checked: this.sortValues.includes(key),
				}),
			);
		});

		element.addEventListener("change", (e) => {
			if (!(e.target instanceof HTMLInputElement)) return;
			const { checked, name } = e.target;
			this.sortValues = checked
				? [...this.sortValues, name]
				: this.sortValues.filter((value) => value !== name);
			this.sortedBy = this.sortValues.length ? this.sortValues : null;
			this.orchestrator.sort();
		});
	}

	restore(state?: SortState | null) {
		const { options } = this;
		if (
			options === null ||
			options === OPTIONS ||
			!Array.isArray(state?.values)
		)
			return;

		this.sortValues = state.values.filter((value) => {
			return typeof value === "string" && Object.hasOwn(options, value);
		});
		this.sortedBy = this.sortValues.length ? this.sortValues : null;
		if (!this.active) return;

		this.orchestrator.containers
			.get(this.column)
			?.querySelectorAll<HTMLInputElement>("input[type='checkbox']")
			.forEach((input) => {
				input.checked = this.sortValues.includes(input.name);
			});
	}

	sort() {
		const hiddenRows = new Set<Row>();

		this.orchestrator.rows.forEach((row) => {
			const values = this.rowValues?.get(row) || [];
			if (values.some((value) => this.sortValues.includes(value))) {
				row.dataset.visible = "true";
			} else {
				row.dataset.visible = "false";
				hiddenRows.add(row);
			}
		});

		this.hiddenRows = hiddenRows;
		this.sorted = true;
	}

	clear() {
		this.sortedBy = null;
		this.sortValues = [];
		this.rowValues = null;
		this.hiddenRows = null;
		this.sorted = false;
		this.options = OPTIONS;
		this.initialized = false;
	}
}
