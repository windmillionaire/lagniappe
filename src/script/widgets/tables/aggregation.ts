import { STYLES } from "../../generated/styles.mjs";
import { Disposables } from "../../shared/disposables.ts";
import {
	createTriggerToggleGuard,
	hidePopover,
	isPopoverOpen,
	overlayHostFor,
	showPopover,
} from "../../shared/popover.ts";
import {
	type AggregationOp,
	type AggregationOption,
	type AggregationResult,
	type ColumnOrdering,
	computeAggregation,
	type ExtractedValue,
	extractDomCellValue,
	getAggregationOptions,
	isValidAggregationOp,
	normalizeOrdering,
} from "./aggregationMath.ts";
import { attachPopoverPositioning } from "./columnPopover.ts";

export interface TableAggregationColumn {
	field: string;
	title: string;
	ordering: ColumnOrdering;
}

export interface TableAggregationScope {
	partial?: boolean;
	loadedCount?: number;
	totalCount?: number | null;
	label?: string;
	tooltip?: string;
}

export interface TableAggregationDataSource {
	getValues(
		column: string,
		ordering: ColumnOrdering,
	): readonly ExtractedValue[];
	getRowCount(): number;
}

export interface TableAggregationOptions {
	table: HTMLTableElement;
	storageKey: string | null;
	defaultOpen?: boolean;
	columns?: readonly TableAggregationColumn[];
	dataSource?: TableAggregationDataSource | null;
	getScope?: (() => TableAggregationScope | null) | null;
	toggleButtons?: () => readonly HTMLButtonElement[];
	hasTrailingActionColumn?: boolean;
	onStateChange?:
		| ((state: { open: boolean; activeCount: number }) => void)
		| null;
	timeZone?: string;
}

const STORAGE_PREFIX = "aggregations-";
const NATIVE_FOCUSGROUP_SUPPORTED =
	typeof HTMLElement !== "undefined" && "focusGroup" in HTMLElement.prototype;

export function aggregationStorageKey(scopeId: string | null | undefined) {
	return scopeId ? `${STORAGE_PREFIX}${scopeId}` : null;
}

export function hasSavedTableAggregations(
	scopeId: string | null | undefined,
): boolean {
	const key = aggregationStorageKey(scopeId);
	if (!key) return false;
	try {
		const raw = localStorage.getItem(key);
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

function readColumnsFromTable(
	table: HTMLTableElement,
): TableAggregationColumn[] {
	const headers = table.querySelectorAll<HTMLTableCellElement>(
		"thead > tr[data-role='column-header'] > th[data-column]:not([data-column='selector'])",
	);
	const columns: TableAggregationColumn[] = [];
	headers.forEach((th) => {
		const field = th.dataset.column;
		if (!field) return;
		const title =
			th
				.querySelector<HTMLElement>("[data-role='title']")
				?.textContent?.trim() ||
			th.textContent?.trim() ||
			field;
		columns.push({
			field,
			title,
			ordering: normalizeOrdering(th.dataset.ordering),
		});
	});
	return columns;
}

function defaultHasTrailingActionColumn(table: HTMLTableElement): boolean {
	return Boolean(
		table.querySelector(
			"thead > tr[data-role='column-header'] > th[data-column='selector']",
		),
	);
}

export class TableAggregation {
	declare table: HTMLTableElement;
	declare storageKey: string | null;
	declare columns: TableAggregationColumn[];
	declare selections: Map<string, AggregationOp>;
	declare open: boolean;
	declare tfoot: HTMLTableSectionElement | null;
	declare row: HTMLTableRowElement | null;
	declare cells: Map<string, HTMLTableCellElement>;
	declare triggers: Map<string, HTMLButtonElement>;
	declare scopeBadge: HTMLSpanElement | null;
	declare popover: HTMLDivElement | null;
	declare _activeTrigger: HTMLButtonElement | null;
	declare _activeColumn: TableAggregationColumn | null;
	declare _cleanupPopover: (() => void) | null;
	declare _toggleGuard: ReturnType<typeof createTriggerToggleGuard>;
	declare _enterMenuOnOpen: boolean;
	declare _dataSource: TableAggregationDataSource | null;
	declare _getScope: (() => TableAggregationScope | null) | null;
	declare _toggleButtons: (() => readonly HTMLButtonElement[]) | null;
	declare _hasTrailingActionColumn: boolean;
	declare _onStateChange:
		| ((state: { open: boolean; activeCount: number }) => void)
		| null;
	declare _timeZone: string | undefined;
	declare _disposables: Disposables;
	declare _destroyed: boolean;
	declare _lastResults: Map<string, AggregationResult>;

	constructor(options: TableAggregationOptions) {
		this.table = options.table;
		this.storageKey = aggregationStorageKey(options.storageKey);
		this.columns = options.columns
			? [...options.columns]
			: readColumnsFromTable(this.table);
		this._dataSource = options.dataSource ?? null;
		this._getScope = options.getScope ?? null;
		this._toggleButtons = options.toggleButtons ?? null;
		this._hasTrailingActionColumn =
			options.hasTrailingActionColumn ??
			defaultHasTrailingActionColumn(this.table);
		this._onStateChange = options.onStateChange ?? null;
		this._timeZone = options.timeZone;
		this.selections = new Map();
		this.tfoot = null;
		this.row = null;
		this.cells = new Map();
		this.triggers = new Map();
		this.scopeBadge = null;
		this.popover = null;
		this._activeTrigger = null;
		this._activeColumn = null;
		this._cleanupPopover = null;
		this._enterMenuOnOpen = false;
		this._disposables = new Disposables();
		this._destroyed = false;
		this._lastResults = new Map();
		this._toggleGuard = createTriggerToggleGuard(() => this.popover);

		this._loadSelections();
		this.open = this.selections.size > 0 ? true : Boolean(options.defaultOpen);
	}

	init(): this {
		if (this._destroyed || this.tfoot) return this;
		this._buildFoot();
		this._buildPopover();
		this._syncToggleButtons();
		this.recalculate();
		return this;
	}

	get activeCount(): number {
		return this.selections.size;
	}

	setColumns(columns: readonly TableAggregationColumn[]) {
		if (this._destroyed) return;
		this.columns = [...columns];
		const validByField = new Map(
			this.columns.map((column) => [column.field, column]),
		);
		let pruned = false;
		for (const [field, op] of [...this.selections.entries()]) {
			const column = validByField.get(field);
			if (!column || !isValidAggregationOp(op, column.ordering)) {
				this.selections.delete(field);
				pruned = true;
			}
		}
		if (pruned) this._saveSelections();
		this._closePopover();
		this._rebuildFootCells();
		this.recalculate();
		this._syncToggleButtons();
	}

	setDataSource(dataSource: TableAggregationDataSource | null) {
		this._dataSource = dataSource;
		this.recalculate();
	}

	setOpen(open: boolean) {
		if (this._destroyed || this.open === open) return;
		this.open = open;
		if (!open) this._closePopover();
		this._syncVisibility();
		this._syncToggleButtons();
		if (open) this.recalculate();
		this._onStateChange?.({
			open: this.open,
			activeCount: this.selections.size,
		});
	}

	toggleOpen(): boolean {
		this.setOpen(!this.open);
		return this.open;
	}

	revealIfOffscreen() {
		if (
			this._destroyed ||
			!this.open ||
			!this.tfoot ||
			this.tfoot.dataset.visible !== "true" ||
			typeof this.tfoot.getBoundingClientRect !== "function" ||
			typeof this.tfoot.scrollIntoView !== "function"
		) {
			return;
		}
		// On mobile, the Summary card renders at the top of the card stack (order: -1),
		// so toggling Σ should never auto-scroll the viewport.
		if (window.matchMedia?.("(max-width: 639.98px)")?.matches) {
			return;
		}
		const rect = this.tfoot.getBoundingClientRect();
		if (rect.height === 0 && rect.width === 0) return;
		const viewportHeight =
			window.innerHeight || document.documentElement?.clientHeight || 0;
		if (!viewportHeight) return;
		if (rect.top > viewportHeight - 16 || rect.bottom < 0) {
			const reducedMotion = Boolean(
				window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches,
			);
			this.tfoot.scrollIntoView({
				behavior: reducedMotion ? "auto" : "smooth",
				block: "nearest",
			});
		}
	}

	setOperation(field: string, op: AggregationOp) {
		if (this._destroyed) return;
		const column = this.columns.find((item) => item.field === field);
		if (!column || !isValidAggregationOp(op, column.ordering)) return;
		if (op === "none") {
			this.selections.delete(field);
		} else {
			this.selections.set(field, op);
		}
		this._saveSelections();
		this.recalculate();
		this._syncToggleButtons();
		this._onStateChange?.({
			open: this.open,
			activeCount: this.selections.size,
		});
	}

	clearAll() {
		if (this._destroyed || this.selections.size === 0) return;
		this.selections.clear();
		this._saveSelections();
		this.recalculate();
		this._syncToggleButtons();
		this._onStateChange?.({
			open: this.open,
			activeCount: 0,
		});
	}

	getResult(field: string): AggregationResult | null {
		return this._lastResults.get(field) ?? null;
	}

	recalculate() {
		if (this._destroyed || !this.tfoot) return;

		const rowCount = this._rowCount();
		const isEmpty = rowCount === 0;
		this.tfoot.dataset.empty = isEmpty ? "true" : "false";
		this._syncVisibility();
		if (isEmpty || !this.open) return;

		const scope = this._getScope?.() ?? null;
		this._syncScopeBadge(scope, rowCount);

		const visibleRows = this._dataSource ? null : this._visibleDomRows();

		for (const column of this.columns) {
			const trigger = this.triggers.get(column.field);
			const cell = this.cells.get(column.field);
			if (!trigger || !cell) continue;

			const op = this.selections.get(column.field) ?? "none";
			if (op === "none") {
				this._lastResults.delete(column.field);
				this._renderInactiveTrigger(trigger, cell, column);
				continue;
			}

			const values = this._dataSource
				? this._dataSource.getValues(column.field, column.ordering)
				: this._extractColumnDomValues(visibleRows ?? [], column);
			const result = computeAggregation(values, op, column.ordering, {
				timeZone: this._timeZone,
			});
			this._lastResults.set(column.field, result);
			this._renderActiveTrigger(trigger, cell, column, result, scope);
		}
	}

	_rowCount(): number {
		if (this._dataSource) return this._dataSource.getRowCount();
		return this._visibleDomRows().length;
	}

	_visibleDomRows(): HTMLTableRowElement[] {
		const tbody = this.table.tBodies?.[0] ?? this.table.querySelector("tbody");
		if (!tbody) return [];
		const rows: HTMLTableRowElement[] = [];
		for (let row = tbody.firstElementChild; row; row = row.nextElementSibling) {
			if (
				row.matches("tr[lp-entity]") &&
				(row as HTMLElement).dataset.visible !== "false" &&
				!(row as HTMLElement).hidden
			) {
				rows.push(row as HTMLTableRowElement);
			}
		}
		return rows;
	}

	_extractColumnDomValues(
		rows: readonly HTMLTableRowElement[],
		column: TableAggregationColumn,
	): ExtractedValue[] {
		const values: ExtractedValue[] = [];
		const colIndex = this.columns.findIndex(
			(candidate) => candidate.field === column.field,
		);
		for (const row of rows) {
			let cell: HTMLTableCellElement | null = null;
			if (
				colIndex >= 0 &&
				row.cells &&
				row.cells[colIndex]?.dataset.column === column.field
			) {
				cell = row.cells[colIndex];
			} else {
				cell = row.querySelector<HTMLTableCellElement>(
					`td[data-column="${column.field}"]`,
				);
			}
			values.push(extractDomCellValue(cell, column.ordering));
		}
		return values;
	}

	_renderInactiveTrigger(
		trigger: HTMLButtonElement,
		cell: HTMLTableCellElement,
		column: TableAggregationColumn,
	) {
		cell.dataset.active = "false";
		trigger.dataset.active = "false";
		trigger.dataset.op = "none";
		trigger.title = `Calculate ${column.title}`;
		trigger.setAttribute("aria-label", `Calculate ${column.title}`);
		trigger.replaceChildren();
		const placeholder = document.createElement("span");
		placeholder.dataset.role = "aggregation-placeholder";
		placeholder.textContent = "Calculate";
		trigger.appendChild(placeholder);
	}

	_renderActiveTrigger(
		trigger: HTMLButtonElement,
		cell: HTMLTableCellElement,
		column: TableAggregationColumn,
		result: AggregationResult,
		scope: TableAggregationScope | null,
	) {
		cell.dataset.active = "true";
		trigger.dataset.active = "true";
		trigger.dataset.op = result.op;

		const tooltipParts: string[] = [];
		const metricValue = result.tooltip ?? result.formatted;
		tooltipParts.push(`${result.label}: ${metricValue}`);
		if (scope?.partial && scope.tooltip) {
			tooltipParts.push(scope.tooltip);
		}
		trigger.title = tooltipParts.join(" · ");
		trigger.setAttribute(
			"aria-label",
			`${column.title} ${result.label}: ${result.formatted}. Change calculation`,
		);

		trigger.replaceChildren();
		const labelSpan = document.createElement("span");
		labelSpan.className = STYLES.table.aggregation.label;
		labelSpan.dataset.role = "aggregation-label";
		labelSpan.textContent = result.shortLabel;

		const valueSpan = document.createElement("span");
		valueSpan.className = STYLES.table.aggregation.value;
		valueSpan.dataset.role = "aggregation-value";
		valueSpan.textContent = result.formatted;

		trigger.append(labelSpan, valueSpan);
	}

	_isColumnVisibleInTable(field: string): boolean {
		const header = this.table.querySelector<HTMLElement>(
			`thead > tr[data-role="column-header"] > th[data-column="${field}"]`,
		);
		if (!header) return true;
		if (header.hidden) return false;
		const getStyle =
			this.table.ownerDocument?.defaultView?.getComputedStyle ??
			globalThis.getComputedStyle;
		if (getStyle) {
			try {
				if (getStyle(header).display === "none") return false;
			} catch {
				// Ignore JSDOM edge cases
			}
		}
		return true;
	}

	_syncScopeBadge(scope: TableAggregationScope | null, rowCount: number) {
		if (!this.scopeBadge) return;
		const spacer = this.row?.querySelector<HTMLTableCellElement>(
			"td[data-role='aggregation-spacer']",
		);
		const showPartial = Boolean(scope?.partial);
		if (!showPartial) {
			this.scopeBadge.hidden = true;
			this.scopeBadge.remove();
			spacer?.setAttribute("aria-hidden", "true");
			this.tfoot?.removeAttribute("data-partial");
			return;
		}
		const count = scope?.loadedCount ?? rowCount;
		this.scopeBadge.textContent = scope?.label || `${count} loaded`;
		this.scopeBadge.title =
			scope?.tooltip ||
			`Calculated from ${count} loaded rows. Use Load all below for every row.`;
		this.scopeBadge.hidden = false;
		if (this.tfoot) this.tfoot.dataset.partial = "true";

		if (spacer) {
			spacer.removeAttribute("aria-hidden");
			if (this.scopeBadge.parentElement !== spacer) {
				spacer.appendChild(this.scopeBadge);
			}
			return;
		}

		let targetCell: HTMLTableCellElement | null = null;
		for (let i = this.columns.length - 1; i >= 0; i -= 1) {
			const column = this.columns[i];
			if (!column || !this._isColumnVisibleInTable(column.field)) continue;
			const candidate = this.cells.get(column.field);
			if (candidate) {
				targetCell = candidate;
				break;
			}
		}
		targetCell ??= this.cells.get(this.columns.at(-1)?.field ?? "") ?? null;
		if (targetCell) {
			const inner =
				targetCell.querySelector<HTMLElement>(
					"[data-role='aggregation-cell-inner']",
				) ?? targetCell;
			if (this.scopeBadge.parentElement !== inner) {
				inner.appendChild(this.scopeBadge);
			}
		}
	}

	_syncVisibility() {
		if (!this.tfoot) return;
		const visible = this.open && this.tfoot.dataset.empty !== "true";
		this.tfoot.dataset.visible = visible ? "true" : "false";
		this.tfoot.hidden = !visible;
	}

	_syncToggleButtons() {
		const buttons = this._toggleButtons?.() ?? [];
		const active = this.open;
		const count = this.selections.size;
		for (const button of buttons) {
			button.dataset.active = active ? "true" : "false";
			button.setAttribute("aria-pressed", active ? "true" : "false");
			button.dataset.summaryCount = String(count);
		}
	}

	_loadSelections() {
		this.selections.clear();
		if (!this.storageKey) return;
		try {
			const raw = localStorage.getItem(this.storageKey);
			if (!raw) return;
			const parsed: unknown = JSON.parse(raw);
			if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
				return;
			}
			const byField = new Map(this.columns.map((c) => [c.field, c]));
			for (const [field, value] of Object.entries(
				parsed as Record<string, unknown>,
			)) {
				const column = byField.get(field);
				if (
					column &&
					typeof value === "string" &&
					value !== "none" &&
					isValidAggregationOp(value, column.ordering)
				) {
					this.selections.set(field, value);
				}
			}
		} catch {
			// Ignore malformed storage entries.
		}
	}

	_saveSelections() {
		if (!this.storageKey) return;
		try {
			if (this.selections.size === 0) {
				localStorage.removeItem(this.storageKey);
			} else {
				const payload = Object.fromEntries(this.selections.entries());
				localStorage.setItem(this.storageKey, JSON.stringify(payload));
			}
		} catch {
			// Ignore storage quota errors.
		}
	}

	_buildFoot() {
		const existing = this.table.querySelector<HTMLTableSectionElement>(
			"tfoot[data-role='table-aggregation']",
		);
		existing?.remove();

		const tfoot = document.createElement("tfoot");
		tfoot.dataset.role = "table-aggregation";
		tfoot.dataset.visible = this.open ? "true" : "false";
		tfoot.dataset.empty = "false";
		tfoot.className = STYLES.table.aggregation.tfoot;

		const row = document.createElement("tr");
		row.dataset.role = "aggregation-row";
		tfoot.appendChild(row);

		const scopeBadge = document.createElement("span");
		scopeBadge.dataset.role = "aggregation-scope-badge";
		scopeBadge.className = STYLES.table.aggregation.scopeBadge;
		scopeBadge.hidden = true;

		this.tfoot = tfoot;
		this.row = row;
		this.scopeBadge = scopeBadge;

		this._rebuildFootCells();
		this.table.appendChild(tfoot);

		this._disposables.listen(tfoot, "pointerdown", ((event: Event) => {
			const target = event.target instanceof Element ? event.target : null;
			const trigger = target?.closest<HTMLButtonElement>(
				"button[data-role='aggregation-trigger']",
			);
			if (trigger && trigger === this._activeTrigger) {
				this._toggleGuard.onPointerDown();
			}
		}) as EventListener);
		this._disposables.listen(tfoot, "click", ((event: MouseEvent) =>
			this._handleFootClick(event)) as EventListener);
		this._disposables.listen(tfoot, "keydown", ((event: KeyboardEvent) =>
			this._handleFootKeydown(event)) as EventListener);
	}

	_rebuildFootCells() {
		if (!this.row) return;
		this.row.replaceChildren();
		this.cells.clear();
		this.triggers.clear();

		for (const column of this.columns) {
			const td = document.createElement("td");
			td.dataset.column = column.field;
			td.dataset.label = column.title;
			td.dataset.active = "false";
			if (column.ordering) td.dataset.ordering = column.ordering;
			td.className = STYLES.table.aggregation.cell;

			const inner = document.createElement("div");
			inner.dataset.role = "aggregation-cell-inner";
			inner.className = "flex items-center gap-1.5 min-w-0";

			const trigger = document.createElement("button");
			trigger.type = "button";
			trigger.dataset.role = "aggregation-trigger";
			trigger.dataset.column = column.field;
			trigger.dataset.active = "false";
			trigger.dataset.op = "none";
			trigger.setAttribute("aria-haspopup", "menu");
			trigger.setAttribute("aria-expanded", "false");
			trigger.className = STYLES.table.aggregation.trigger;

			this._renderInactiveTrigger(trigger, td, column);

			inner.appendChild(trigger);
			td.appendChild(inner);
			this.row.appendChild(td);

			this.cells.set(column.field, td);
			this.triggers.set(column.field, trigger);
		}

		if (this._hasTrailingActionColumn) {
			const spacer = document.createElement("td");
			spacer.dataset.column = "delete";
			spacer.dataset.role = "aggregation-spacer";
			spacer.setAttribute("aria-hidden", "true");
			spacer.className = STYLES.table.aggregation.cell;
			this.row.appendChild(spacer);
		}
	}

	_buildPopover() {
		const popover = document.createElement("div");
		popover.dataset.role = "aggregation-popover";
		popover.dataset.kind = this.table.dataset.kind || "default";
		popover.dataset.visible = "false";
		popover.className = STYLES.table.aggregation.popover;
		popover.setAttribute("popover", "auto");

		const host = overlayHostFor(this.table);
		host.appendChild(popover);
		this.popover = popover;

		this._disposables.listen(popover, "toggle", ((event: Event) =>
			this._handlePopoverToggle(event)) as EventListener);
		this._disposables.listen(popover, "click", ((event: MouseEvent) =>
			this._handlePopoverClick(event)) as EventListener);
		this._disposables.listen(popover, "keydown", ((event: KeyboardEvent) =>
			this._handlePopoverKeydown(event)) as EventListener);
	}

	_handleFootClick(event: MouseEvent) {
		const target = event.target instanceof Element ? event.target : null;
		const trigger = target?.closest<HTMLButtonElement>(
			"button[data-role='aggregation-trigger']",
		);
		if (!trigger || !this.tfoot?.contains(trigger)) return;

		event.preventDefault();
		event.stopPropagation();

		const columnField = trigger.dataset.column;
		const column = this.columns.find((item) => item.field === columnField);
		if (!column) return;

		if (
			this._activeTrigger === trigger &&
			this._toggleGuard.shouldSuppressOpen()
		) {
			return;
		}
		if (this._activeTrigger === trigger && isPopoverOpen(this.popover)) {
			this._closePopover();
			return;
		}

		// Keyboard activation via Enter/Space synthesizes click with detail === 0.
		const fromKeyboard = event.detail === 0;
		this._openMenuForColumn(column, trigger, { focusMenu: fromKeyboard });
	}

	_handleFootKeydown(event: KeyboardEvent) {
		if (event.key !== "ArrowDown") return;
		const target = event.target instanceof Element ? event.target : null;
		const trigger = target?.closest<HTMLButtonElement>(
			"button[data-role='aggregation-trigger']",
		);
		if (!trigger || !this.tfoot?.contains(trigger)) return;

		const column = this.columns.find(
			(item) => item.field === trigger.dataset.column,
		);
		if (!column) return;
		event.preventDefault();
		event.stopPropagation();
		this._openMenuForColumn(column, trigger, { focusMenu: true });
	}

	_openMenuForColumn(
		column: TableAggregationColumn,
		trigger: HTMLButtonElement,
		{ focusMenu = false } = {},
	) {
		if (!this.popover) return;
		if (this._activeTrigger && this._activeTrigger !== trigger) {
			this._activeTrigger.setAttribute("aria-expanded", "false");
		}
		this._cleanupPopover?.();
		this._cleanupPopover = null;

		this._activeColumn = column;
		this._activeTrigger = trigger;
		this._enterMenuOnOpen = focusMenu;

		this._populatePopover(column);

		const host = overlayHostFor(this.table);
		if (this.popover.parentElement !== host) {
			host.appendChild(this.popover);
		}

		this.popover.dataset.visible = "true";
		trigger.setAttribute("aria-expanded", "true");
		showPopover(this.popover, trigger);
		this._cleanupPopover = attachPopoverPositioning(trigger, this.popover, {
			placement: "bottom-start",
		});

		if (focusMenu) {
			this._focusInitialMenuItem();
		}
	}

	_populatePopover(column: TableAggregationColumn) {
		if (!this.popover) return;
		this.popover.replaceChildren();

		const headingId = `${this.table.id || "table"}-agg-heading`;
		const heading = document.createElement("div");
		heading.id = headingId;
		heading.className = STYLES.table.aggregation.menuHeading;
		heading.textContent = column.title;
		this.popover.appendChild(heading);

		const menu = document.createElement("div");
		menu.dataset.role = "aggregation-menu";
		menu.setAttribute("focusgroup", "menu nomemory");
		menu.setAttribute("aria-labelledby", headingId);
		if (!NATIVE_FOCUSGROUP_SUPPORTED) {
			menu.setAttribute("role", "menu");
		}
		menu.className = STYLES.table.aggregation.menuList;

		const currentOp = this.selections.get(column.field) ?? "none";
		const options = getAggregationOptions(column.ordering);
		let prevGroup: AggregationOption["group"] | null = null;

		for (const option of options) {
			if (prevGroup !== null && prevGroup !== option.group) {
				const hr = document.createElement("hr");
				hr.setAttribute("aria-hidden", "true");
				hr.className = STYLES.table.aggregation.menuSeparator;
				menu.appendChild(hr);
			}
			prevGroup = option.group;

			const button = document.createElement("button");
			button.type = "button";
			button.dataset.role = "aggregation-option";
			button.dataset.op = option.op;
			button.setAttribute("role", "menuitemradio");
			button.setAttribute(
				"aria-checked",
				option.op === currentOp ? "true" : "false",
			);
			button.className = STYLES.table.aggregation.menuItem;
			button.textContent = option.label;
			menu.appendChild(button);
		}

		this.popover.appendChild(menu);

		if (this.selections.size > 1) {
			const clearBtn = document.createElement("button");
			clearBtn.type = "button";
			clearBtn.dataset.role = "aggregation-clear-all";
			clearBtn.className = STYLES.table.aggregation.clearAction;
			clearBtn.textContent = "Clear all summaries";
			this.popover.appendChild(clearBtn);
		}
	}

	_focusInitialMenuItem() {
		if (!this.popover) return;
		const checked = this.popover.querySelector<HTMLButtonElement>(
			"button[data-role='aggregation-option'][aria-checked='true']",
		);
		const first = this.popover.querySelector<HTMLButtonElement>(
			"button[data-role='aggregation-option']",
		);
		(checked ?? first)?.focus({ preventScroll: true });
	}

	_handlePopoverClick(event: MouseEvent) {
		const target = event.target instanceof Element ? event.target : null;
		if (!target) return;

		const clearAll = target.closest<HTMLButtonElement>(
			"button[data-role='aggregation-clear-all']",
		);
		if (clearAll) {
			event.preventDefault();
			event.stopPropagation();
			const returnTrigger = this._activeTrigger;
			this.clearAll();
			this._closePopover({ restoreFocusTo: returnTrigger });
			return;
		}

		const optionBtn = target.closest<HTMLButtonElement>(
			"button[data-role='aggregation-option']",
		);
		if (!optionBtn || !this._activeColumn) return;

		event.preventDefault();
		event.stopPropagation();

		const op = optionBtn.dataset.op as AggregationOp | undefined;
		const returnTrigger = this._activeTrigger;
		if (op) {
			this.setOperation(this._activeColumn.field, op);
		}
		this._closePopover({ restoreFocusTo: returnTrigger });
	}

	_handlePopoverKeydown(event: KeyboardEvent) {
		if (!this.popover) return;

		if (event.key === "Escape") {
			event.preventDefault();
			event.stopPropagation();
			this._closePopover({ restoreFocusTo: this._activeTrigger });
			return;
		}

		if (event.key === "Tab") {
			this._closePopover();
			return;
		}

		if (
			NATIVE_FOCUSGROUP_SUPPORTED ||
			!["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key)
		) {
			return;
		}

		const items = Array.from(
			this.popover.querySelectorAll<HTMLButtonElement>(
				"button[data-role='aggregation-option'], button[data-role='aggregation-clear-all']",
			),
		).filter((button) => !button.disabled);
		if (!items.length) return;

		const active = document.activeElement as HTMLButtonElement | null;
		const current = active ? items.indexOf(active) : -1;
		let nextIndex: number;
		if (event.key === "Home") {
			nextIndex = 0;
		} else if (event.key === "End") {
			nextIndex = items.length - 1;
		} else if (current < 0) {
			nextIndex = event.key === "ArrowUp" ? items.length - 1 : 0;
		} else {
			nextIndex =
				(current + (event.key === "ArrowUp" ? -1 : 1) + items.length) %
				items.length;
		}
		event.preventDefault();
		event.stopPropagation();
		items[nextIndex]?.focus({ preventScroll: true });
	}

	_handlePopoverToggle(event: Event) {
		const toggleEvent = event as ToggleEvent;
		if (toggleEvent.newState === "open") {
			if (this._enterMenuOnOpen) {
				this._enterMenuOnOpen = false;
				this._focusInitialMenuItem();
			}
			return;
		}
		if (toggleEvent.newState === "closed") {
			this._cleanupPopover?.();
			this._cleanupPopover = null;
			if (this.popover) this.popover.dataset.visible = "false";
			this._activeTrigger?.setAttribute("aria-expanded", "false");
			this._activeTrigger = null;
			this._activeColumn = null;
			this._enterMenuOnOpen = false;
		}
	}

	_closePopover({
		restoreFocusTo = null,
	}: {
		restoreFocusTo?: HTMLButtonElement | null;
	} = {}) {
		this._cleanupPopover?.();
		this._cleanupPopover = null;
		if (this.popover) {
			this.popover.dataset.visible = "false";
			hidePopover(this.popover);
		}
		this._activeTrigger?.setAttribute("aria-expanded", "false");
		this._activeTrigger = null;
		this._activeColumn = null;
		this._enterMenuOnOpen = false;
		if (restoreFocusTo?.isConnected) {
			restoreFocusTo.focus({ preventScroll: true });
		}
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		this._toggleGuard.reset();
		this._closePopover();
		this._disposables.dispose();
		this.tfoot?.remove();
		this.tfoot = null;
		this.row = null;
		this.scopeBadge?.remove();
		this.scopeBadge = null;
		this.popover?.remove();
		this.popover = null;
		this.cells.clear();
		this.triggers.clear();
		this._lastResults.clear();
	}
}
