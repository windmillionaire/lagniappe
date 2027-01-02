import { initSelectBoxes, type SelectBox } from "../elements/combobox/index.ts";
import { primitives, wrapDateInput } from "../elements/primitives.ts";
import { STYLES } from "../generated/styles.mjs";
import { Disposables } from "../shared/disposables.ts";
import { ENDPOINTS } from "../shared/endpoints.ts";
import { captureError } from "../shared/errors.ts";
import { createIcon } from "../shared/icons.ts";
import { createModalDialog } from "../shared/modalShell.ts";
import {
	createTriggerToggleGuard,
	hidePopover,
	isPopoverOpen,
	positionFixedPopover,
	showPopover,
} from "../shared/popover.ts";
import { request } from "../shared/request.ts";
import { withTransition } from "../shared/transitions.ts";
import type { RequestResult } from "../types/api";
import type { FormRevisionFields } from "../types/forms";
import type {
	HistoryChartsPanel,
	HistoryChartsState,
} from "../widgets/charts/historyCharts.ts";
import type { TableAggregation } from "../widgets/tables/aggregation.ts";
import {
	type ColumnOrdering,
	extractRawValue,
	formatAggregationDateCompact,
	formatAggregationNumber,
	formatAggregationTime,
	normalizeOrdering,
	parseDateSeconds,
	parseTimeSeconds,
} from "../widgets/tables/aggregationMath.ts";
import {
	attachTableScrollOverflow,
	type TableScrollOverflowController,
} from "../widgets/tables/visibilityState.ts";
import ShellView, { type ViewRoot } from "./base/shell.ts";

export interface HistorySeriesColumn {
	id: string;
	field_id: string;
	title: string;
	ordering: ColumnOrdering;
	kind: "builtin" | "form";
	field_type: string;
	selected: boolean;
	generations: number[];
	form_key: string | null;
}

export interface HistorySeriesGeneration {
	form_key: string | null;
	form_name: string | null;
	generation: number;
	count: number;
}

export interface HistorySeriesRow {
	key: string;
	current: boolean;
	can_inspect: boolean;
	has_form: boolean;
	generation: number;
	completed_on: number | null;
	completed_date: string | null;
	completed_display: string;
	completed_by: string;
	name: string;
	description: string;
	files: number;
	values: Record<string, unknown>;
}

export interface TaskHistorySeriesPayload {
	task: {
		key: string;
		hash: string | null;
		name: string;
		completed: boolean;
	};
	total: number;
	loaded: number;
	truncated: boolean;
	limit: number;
	has_current: boolean;
	timezone: string;
	columns: HistorySeriesColumn[];
	generations: HistorySeriesGeneration[];
	rows: HistorySeriesRow[];
	etag: string;
}

interface CompletionDetailsPayload
	extends Pick<FormRevisionFields, "schema" | "submission"> {
	html_fields?: Record<string, string>;
	schema_error?: string | null;
	content_error?: string | null;
	raw_submission?: unknown;
}

type PeriodPreset = "30d" | "90d" | "1y" | "all" | "custom";
type SortDir = "asc" | "desc";

type ColumnFilterState =
	| { kind: "boolean"; value: "true" | "false" }
	| { kind: "exists"; value: "with" | "without" }
	| { kind: "categorical"; values: Set<string> };

interface RadioSortOption {
	value: string;
	label: string;
}

const BACK_TO_TOP_CONTAINER_THRESHOLD = 160;
const SEARCH_DEBOUNCE_MS = 120;

interface BackToTopState {
	sentinel: HTMLDivElement;
	button: HTMLButtonElement;
	scrollWrapper: HTMLElement;
	observer: IntersectionObserver | null;
	abort: AbortController;
	windowScrolledPast: boolean;
	containerScrolledPast: boolean;
}

const PERIOD_DAYS: Record<Exclude<PeriodPreset, "all" | "custom">, number> = {
	"30d": 30,
	"90d": 90,
	"1y": 365,
};

function isReorderingOrdering(ordering: ColumnOrdering): boolean {
	return (
		ordering === "numeric" ||
		ordering === "date" ||
		ordering === "time" ||
		ordering === "lexical"
	);
}

function radioOptionsForOrdering(ordering: ColumnOrdering): RadioSortOption[] {
	switch (ordering) {
		case "boolean":
			return [
				{ value: "all", label: "All" },
				{ value: "true", label: "True" },
				{ value: "false", label: "False" },
			];
		case "exists":
			return [
				{ value: "all", label: "All" },
				{ value: "with", label: "With" },
				{ value: "without", label: "Without" },
			];
		case "date":
			return [
				{ value: "none", label: "None" },
				{ value: "asc", label: "Oldest → Newest" },
				{ value: "desc", label: "Newest → Oldest" },
			];
		case "time":
			return [
				{ value: "none", label: "None" },
				{ value: "asc", label: "Earliest → Latest" },
				{ value: "desc", label: "Latest → Earliest" },
			];
		case "numeric":
			return [
				{ value: "none", label: "None" },
				{ value: "asc", label: "Low → High" },
				{ value: "desc", label: "High → Low" },
			];
		default:
			return [
				{ value: "none", label: "None" },
				{ value: "asc", label: "A → Z" },
				{ value: "desc", label: "Z → A" },
			];
	}
}

function categoricalLabelsFromRaw(rawValue: unknown): string[] {
	if (rawValue === null || rawValue === undefined || rawValue === "") {
		return [];
	}
	if (Array.isArray(rawValue)) {
		return rawValue
			.map((item) => String(item ?? "").trim())
			.filter((item) => item.length > 0);
	}
	const text = String(rawValue).trim();
	return text ? [text] : [];
}

function valueExistsForOrdering(rawValue: unknown): boolean {
	if (rawValue === null || rawValue === undefined || rawValue === "") {
		return false;
	}
	if (rawValue === false) return false;
	if (Array.isArray(rawValue)) return rawValue.length > 0;
	if (typeof rawValue === "object") {
		return Object.keys(rawValue as Record<string, unknown>).length > 0;
	}
	return true;
}

function isoDateDaysAgo(days: number, anchorIso?: string | null): string {
	let baseMs: number;
	if (anchorIso && /^\d{4}-\d{2}-\d{2}$/.test(anchorIso)) {
		baseMs = Date.parse(`${anchorIso}T00:00:00Z`);
	} else {
		const now = new Date();
		baseMs = Date.UTC(now.getFullYear(), now.getMonth(), now.getDate());
	}
	const cutoff = new Date(baseMs - days * 86_400_000);
	const y = cutoff.getUTCFullYear();
	const m = String(cutoff.getUTCMonth() + 1).padStart(2, "0");
	const d = String(cutoff.getUTCDate()).padStart(2, "0");
	return `${y}-${m}-${d}`;
}

export function rawCellValueForColumn(
	row: HistorySeriesRow,
	column: HistorySeriesColumn,
): unknown {
	if (column.kind === "builtin") {
		if (column.id === "completed_on") return row.completed_on;
		if (column.id === "completed_by") return row.completed_by || null;
		if (column.id === "name") return row.name || null;
		if (column.id === "description") return row.description || null;
		if (column.id === "files") return row.files;
	}
	if (Object.hasOwn(row.values, column.id)) {
		return row.values[column.id];
	}
	return null;
}

export function formatCellDisplay(
	rawValue: unknown,
	row: HistorySeriesRow,
	column: HistorySeriesColumn,
): string {
	if (column.id === "completed_on") {
		return row.completed_display || "—";
	}
	if (rawValue === null || rawValue === undefined || rawValue === "") {
		return "";
	}
	const ordering = normalizeOrdering(column.ordering);
	if (ordering === "boolean") {
		if (rawValue === true) return "True";
		if (rawValue === false) return "False";
		return "";
	}
	if (ordering === "numeric") {
		if (typeof rawValue === "number" && Number.isFinite(rawValue)) {
			return formatAggregationNumber(rawValue);
		}
		return String(rawValue);
	}
	if (ordering === "date") {
		const seconds = parseDateSeconds(rawValue);
		if (seconds !== null) {
			return formatAggregationDateCompact(seconds, "UTC");
		}
		return String(rawValue);
	}
	if (ordering === "time") {
		const seconds = parseTimeSeconds(rawValue);
		if (seconds !== null) return formatAggregationTime(seconds);
		return String(rawValue);
	}
	if (ordering === "categorical") {
		if (Array.isArray(rawValue)) {
			return rawValue.map((item) => String(item)).join(", ");
		}
		return String(rawValue);
	}
	if (ordering === "exists") {
		if (rawValue === true) return "Present";
		if (rawValue === false) return "";
		return String(rawValue);
	}
	return String(rawValue);
}

function compareRowsForColumn(
	a: HistorySeriesRow,
	b: HistorySeriesRow,
	column: HistorySeriesColumn,
	dir: SortDir,
): number {
	const rawA = rawCellValueForColumn(a, column);
	const rawB = rawCellValueForColumn(b, column);
	const emptyA = rawA === null || rawA === undefined || rawA === "";
	const emptyB = rawB === null || rawB === undefined || rawB === "";
	if (emptyA && emptyB) return 0;
	if (emptyA) return 1;
	if (emptyB) return -1;

	const factor = dir === "asc" ? 1 : -1;
	const ordering = normalizeOrdering(column.ordering);

	if (ordering === "numeric") {
		const numA = Number(rawA);
		const numB = Number(rawB);
		if (Number.isFinite(numA) && Number.isFinite(numB)) {
			return (numA - numB) * factor;
		}
	} else if (ordering === "date") {
		const secA = parseDateSeconds(rawA);
		const secB = parseDateSeconds(rawB);
		if (secA !== null && secB !== null) return (secA - secB) * factor;
	} else if (ordering === "time") {
		const secA = parseTimeSeconds(rawA);
		const secB = parseTimeSeconds(rawB);
		if (secA !== null && secB !== null) return (secA - secB) * factor;
	} else if (ordering === "boolean") {
		const boolA = rawA === true ? 1 : 0;
		const boolB = rawB === true ? 1 : 0;
		return (boolA - boolB) * factor;
	}

	const textA = formatCellDisplay(rawA, a, column);
	const textB = formatCellDisplay(rawB, b, column);
	return (
		textA.localeCompare(textB, undefined, {
			numeric: true,
			sensitivity: "base",
		}) * factor
	);
}

export default class TaskHistoryView extends ShellView {
	declare _disposables: Disposables;
	declare _payload: TaskHistorySeriesPayload | null;
	declare _columns: HistorySeriesColumn[];
	declare _visibleColumnIds: Set<string>;
	declare _categoricalOptions: Map<string, string[]>;
	declare _period: PeriodPreset;
	declare _dateFrom: string;
	declare _dateTo: string;
	declare _searchQuery: string;
	declare _searchIndex: WeakMap<HistorySeriesRow, string>;
	declare _searchDebounceTimer: ReturnType<typeof setTimeout> | null;
	declare _reorderSort: { columnId: string; dir: SortDir } | null;
	declare _columnFilters: Map<string, ColumnFilterState>;
	declare _openSortColumnId: string | null;
	declare _openMobileSortColumns: Set<string>;
	declare _page: number;
	declare _pageSize: number;
	declare _filteredRows: HistorySeriesRow[];
	declare _tableAggregation: TableAggregation | null;
	declare _tableAggregationPromise: Promise<TableAggregation | null> | null;
	declare _chartsOpen: boolean;
	declare _chartsState: Partial<HistoryChartsState>;
	declare _chartsPanel: HistoryChartsPanel | null;
	declare _chartsPromise: Promise<HistoryChartsPanel | null> | null;
	declare _tableScrollOverflow: TableScrollOverflowController | null;
	declare _backToTop: BackToTopState | null;
	declare _cleanupColumnsPopover: (() => void) | null;
	declare _columnsToggleGuard: ReturnType<typeof createTriggerToggleGuard>;
	declare _activeDialog: HTMLDialogElement | null;
	declare _activeDetailForm: { destroy(): void } | null;
	declare _selectBoxes: SelectBox[];

	constructor(node: ViewRoot) {
		super(node);
		this._disposables = new Disposables();
		this._payload = null;
		this._columns = [];
		this._visibleColumnIds = new Set();
		this._categoricalOptions = new Map();
		this._period = "all";
		this._dateFrom = "";
		this._dateTo = "";
		this._searchQuery = "";
		this._searchIndex = new WeakMap();
		this._searchDebounceTimer = null;
		this._reorderSort = null;
		this._columnFilters = new Map();
		this._openSortColumnId = null;
		this._selectBoxes = [];
		this._openMobileSortColumns = new Set();
		this._page = 1;
		this._pageSize = 50;
		this._filteredRows = [];
		this._tableAggregation = null;
		this._tableAggregationPromise = null;
		this._chartsOpen = false;
		this._chartsState = {};
		this._chartsPanel = null;
		this._chartsPromise = null;
		this._tableScrollOverflow = null;
		this._backToTop = null;
		this._cleanupColumnsPopover = null;
		this._columnsToggleGuard = createTriggerToggleGuard(() =>
			this._columnsPopover(),
		);
		this._activeDialog = null;
		this._activeDetailForm = null;
	}

	get taskKey(): string {
		return this.elt.dataset.key || "";
	}

	get taskHash(): string {
		return this.elt.dataset.hash || this.taskKey;
	}

	get dataUrl(): string {
		return (
			this.elt.dataset.dataUrl ||
			(this.taskKey
				? ENDPOINTS.TaskHistoryView({ key: this.taskKey }).data
				: "")
		);
	}

	get columnsStorageKey(): string {
		return `columns-history-${this.taskHash}`;
	}

	get chartsStorageKey(): string {
		return `charts-history-${this.taskHash}`;
	}

	_chartsHost(): HTMLElement | null {
		return this.elt.querySelector<HTMLElement>(
			"[data-role='history-charts-host']",
		);
	}

	_chartsToggle(): HTMLButtonElement | null {
		return this.elt.querySelector<HTMLButtonElement>(
			"button[data-role='history-charts-toggle']",
		);
	}

	_table(): HTMLTableElement | null {
		return this.elt.querySelector<HTMLTableElement>("#task-history-table");
	}

	_tbody(): HTMLTableSectionElement | null {
		return this.elt.querySelector<HTMLTableSectionElement>(
			"[data-role='history-tbody']",
		);
	}

	_sortRow(): HTMLTableRowElement | null {
		return this.elt.querySelector<HTMLTableRowElement>(
			"#task-history-table > thead > tr[data-widget='TableSorting']",
		);
	}

	_mobileControls(): HTMLElement | null {
		return this.elt.querySelector<HTMLElement>(
			"[data-role='history-mobile-controls']",
		);
	}

	_columnsPopover(): HTMLElement | null {
		return this.elt.querySelector<HTMLElement>(
			"[data-role='history-columns-popover']",
		);
	}

	_columnsToggle(): HTMLButtonElement | null {
		return this.elt.querySelector<HTMLButtonElement>(
			"[data-role='history-columns-toggle']",
		);
	}

	async init() {
		await super.init();
		this._initDatePickers();
		this._bindEvents();

		const table = this._table();
		if (table) {
			this._tableScrollOverflow = attachTableScrollOverflow(this, table);
			this._mountBackToTop(table);
		}

		await this.loadData();
		return this;
	}

	_initDatePickers() {
		for (const role of ["history-date-from", "history-date-to"]) {
			const input = this.elt.querySelector<HTMLInputElement>(
				`input[data-role='${role}']`,
			);
			if (!input || input.closest("[data-role='date-input-wrap']")) continue;
			const parent = input.parentElement;
			if (!parent) continue;
			const placeholder = document.createComment("date-picker-slot");
			parent.insertBefore(placeholder, input);
			const wrapped = wrapDateInput(input);
			placeholder.replaceWith(wrapped);
		}
	}

	_bindEvents() {
		// Note: click delegation is owned by ShellView._handleClick -> this._click().
		this._disposables.listen(this.elt, "keydown", ((event: KeyboardEvent) =>
			this._handleKeydown(event)) as EventListener);
		this._disposables.listen(document, "keydown", ((event: KeyboardEvent) => {
			if (
				event.key !== "Escape" ||
				!this._openSortColumnId ||
				this._activeDialog
			) {
				return;
			}
			void withTransition(
				() => {
					this._closeDesktopSortBar();
				},
				{ label: "task-history:sort-close" },
			);
		}) as EventListener);
		this._disposables.listen(this.elt, "mobile-resize", () => {
			this._closeDesktopSortBar();
			this._tableScrollOverflow?.schedule();
		});

		const columnsToggle = this._columnsToggle();
		if (columnsToggle) {
			this._disposables.listen(columnsToggle, "pointerdown", () => {
				this._columnsToggleGuard.onPointerDown();
			});
		}

		const columnsPopover = this._columnsPopover();
		if (columnsPopover) {
			this._disposables.listen(columnsPopover, "toggle", ((event: Event) =>
				this._handleColumnsPopoverToggle(event)) as EventListener);
			this._disposables.listen(columnsPopover, "change", ((event: Event) =>
				this._handleColumnVisibilityChange(event)) as EventListener);
		}

		const dateFrom = this.elt.querySelector<HTMLInputElement>(
			"[data-role='history-date-from']",
		);
		const dateTo = this.elt.querySelector<HTMLInputElement>(
			"[data-role='history-date-to']",
		);
		const onDateInput = () => {
			this._dateFrom = dateFrom?.value || "";
			this._dateTo = dateTo?.value || "";
			this._period = this._dateFrom || this._dateTo ? "custom" : "all";
			this._page = 1;
			this._syncPeriodButtons();
			this._applyFiltersAndRender();
		};
		this._disposables.listen(dateFrom, "change", onDateInput);
		this._disposables.listen(dateTo, "change", onDateInput);

		const searchInput = this.elt.querySelector<HTMLInputElement>(
			"[data-role='history-search']",
		);
		this._disposables.listen(searchInput, "input", () => {
			this._searchQuery = (searchInput?.value || "").trim().toLowerCase();
			this._page = 1;
			if (this._searchDebounceTimer !== null) {
				clearTimeout(this._searchDebounceTimer);
			}
			this._searchDebounceTimer = setTimeout(() => {
				this._searchDebounceTimer = null;
				if (this._destroyed) return;
				this._applyFiltersAndRender();
			}, SEARCH_DEBOUNCE_MS);
		});

		this._selectBoxes.push(
			...initSelectBoxes(
				this.elt,
				"[data-role='history-page-size-select'][lp-select]",
			),
		);
		const pageSizeSelect = this.elt.querySelector<HTMLSelectElement>(
			"[data-role='history-page-size']",
		);
		this._disposables.listen(pageSizeSelect, "change", () => {
			const nextSize = Number.parseInt(pageSizeSelect?.value || "50", 10);
			if (Number.isFinite(nextSize) && nextSize > 0) {
				this._pageSize = nextSize;
				this._page = 1;
				this._renderTableBody();
				this._syncPager();
			}
		});
	}

	async loadData() {
		if (!this.dataUrl) return;
		const summaryEl = this.elt.querySelector<HTMLElement>(
			"[data-role='history-window-summary']",
		);
		try {
			const response = await request.get<TaskHistorySeriesPayload>(
				this.dataUrl,
			);
			if (this._destroyed) return;
			if (
				!response?.task ||
				!Array.isArray(response.columns) ||
				!Array.isArray(response.rows)
			) {
				throw new Error("Unable to load task history data.");
			}
			const payload = response as unknown as TaskHistorySeriesPayload;
			this._payload = payload;
			this._columns = payload.columns.map((col) => ({
				...col,
				ordering: normalizeOrdering(col.ordering),
			}));
			this._indexCategoricalOptions();
			this._indexSearchStrings();
			this._loadColumnVisibility();
			this._renderColumnsChecklist();
			this._renderMobileControls();
			this._renderTableHead();
			this._renderMetadataNotes();
			this._applyFiltersAndRender();
			await this._ensureTableAggregation();
			this._loadChartsPrefs();
			if (this._chartsOpen) {
				await this._setChartsOpen(true, { persist: false });
			}
			this._tableScrollOverflow?.sync();
		} catch (error) {
			if (this._destroyed) return;
			captureError(error, this.elt);
			if (summaryEl) {
				summaryEl.textContent = "Could not load task history.";
			}
			const tbody = this._tbody();
			if (tbody) {
				tbody.replaceChildren();
				const tr = document.createElement("tr");
				tr.dataset.role = "empty";
				tr.dataset.visible = "true";
				const td = document.createElement("td");
				td.colSpan = Math.max(1, this._visibleColumns().length + 1);
				td.className = "py-6 text-center text-sm text-delete-default";
				td.textContent =
					"Failed to load completion history. Reload to try again.";
				tr.appendChild(td);
				tbody.appendChild(tr);
			}
		}
	}

	_indexCategoricalOptions() {
		this._categoricalOptions.clear();
		const rows = this._payload?.rows ?? [];
		for (const col of this._columns) {
			if (col.ordering !== "categorical") continue;
			const labels = new Set<string>();
			for (const row of rows) {
				for (const label of categoricalLabelsFromRaw(
					rawCellValueForColumn(row, col),
				)) {
					labels.add(label);
				}
			}
			const sorted = Array.from(labels).sort((a, b) =>
				a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" }),
			);
			if (sorted.length > 0) {
				this._categoricalOptions.set(col.id, sorted);
			}
		}
	}

	_loadColumnVisibility() {
		const validIds = new Set(this._columns.map((col) => col.id));
		let restored: string[] | null = null;
		try {
			const raw = localStorage.getItem(this.columnsStorageKey);
			if (raw) {
				const parsed: unknown = JSON.parse(raw);
				if (Array.isArray(parsed)) {
					const filtered = parsed.filter(
						(item): item is string =>
							typeof item === "string" && validIds.has(item),
					);
					if (filtered.length > 0) restored = filtered;
				}
			}
		} catch {
			// Ignore localStorage parse/quota errors
		}

		if (restored) {
			this._visibleColumnIds = new Set(restored);
		} else {
			this._visibleColumnIds = new Set(
				this._columns.filter((col) => col.selected).map((col) => col.id),
			);
			if (this._visibleColumnIds.size === 0 && this._columns[0]) {
				this._visibleColumnIds.add(this._columns[0].id);
			}
		}
	}

	_saveColumnVisibility() {
		try {
			localStorage.setItem(
				this.columnsStorageKey,
				JSON.stringify(Array.from(this._visibleColumnIds)),
			);
		} catch {
			// Ignore quota errors
		}
	}

	_visibleColumns(): HistorySeriesColumn[] {
		return this._columns.filter((col) => this._visibleColumnIds.has(col.id));
	}

	_columnById(columnId: string): HistorySeriesColumn | undefined {
		return this._columns.find((col) => col.id === columnId);
	}

	_isColumnSortable(column: HistorySeriesColumn): boolean {
		if (!column.ordering) return false;
		if (column.ordering === "categorical") {
			return (this._categoricalOptions.get(column.id)?.length ?? 0) > 0;
		}
		return true;
	}

	_isColumnSortActive(columnId: string): boolean {
		if (this._reorderSort?.columnId === columnId) return true;
		return this._columnFilters.has(columnId);
	}

	_columnSortSummary(column: HistorySeriesColumn): string | null {
		if (this._reorderSort?.columnId === column.id) {
			const dir = this._reorderSort.dir;
			return (
				radioOptionsForOrdering(column.ordering).find((o) => o.value === dir)
					?.label ?? null
			);
		}
		const filter = this._columnFilters.get(column.id);
		if (!filter) return null;
		if (filter.kind === "boolean" || filter.kind === "exists") {
			return (
				radioOptionsForOrdering(column.ordering).find(
					(o) => o.value === filter.value,
				)?.label ?? null
			);
		}
		if (filter.values.size === 0) return null;
		if (filter.values.size === 1) {
			return Array.from(filter.values)[0] ?? "1 selected";
		}
		return `${filter.values.size} selected`;
	}

	_clearColumnSort(columnId: string) {
		let changed = false;
		if (this._reorderSort?.columnId === columnId) {
			this._reorderSort = null;
			changed = true;
		}
		if (this._columnFilters.delete(columnId)) {
			changed = true;
		}
		if (this._openSortColumnId === columnId) {
			this._closeDesktopSortBar();
		}
		if (changed) {
			this._page = 1;
			this._syncSortIndicators();
			this._applyFiltersAndRender();
		}
	}

	_closeDesktopSortBar() {
		this._openSortColumnId = null;
		const sortRow = this._sortRow();
		if (sortRow) {
			sortRow.dataset.visible = "false";
			sortRow.replaceChildren();
		}
	}

	_toggleDesktopSortBar(columnId: string, clearIfActive = false) {
		const column = this._columnById(columnId);
		if (!column || !this._isColumnSortable(column)) return;

		if (clearIfActive && this._isColumnSortActive(columnId)) {
			this._clearColumnSort(columnId);
			return;
		}

		if (this._openSortColumnId === columnId) {
			void withTransition(
				() => {
					this._closeDesktopSortBar();
				},
				{ label: "task-history:sort-close" },
			);
			return;
		}

		void withTransition(
			() => {
				this._openDesktopSortBar(column);
			},
			{ label: "task-history:sort-toggle" },
		);
	}

	_createSortBarCloseButton() {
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
		return wrap;
	}

	_openDesktopSortBar(column: HistorySeriesColumn) {
		const sortRow = this._sortRow();
		if (!sortRow) return;
		sortRow.replaceChildren();
		const cell = document.createElement("td");
		cell.colSpan = Math.max(1, this._visibleColumns().length + 1);
		cell.className = STYLES.table.filters.bar;
		cell.dataset.sorts = column.id;
		cell.dataset.visible = "true";
		this._populateSortControlContainer(cell, column, false);
		sortRow.appendChild(cell);
		sortRow.dataset.visible = "true";
		this._openSortColumnId = column.id;
	}

	_populateSortControlContainer(
		container: HTMLElement,
		column: HistorySeriesColumn,
		mobile: boolean,
	) {
		container.replaceChildren();

		if (column.ordering === "categorical") {
			const options = this._categoricalOptions.get(column.id) ?? [];
			if (!options.length) return;
			if (!mobile) {
				const header = document.createElement("div");
				header.className = "mb-2 flex items-center justify-between gap-3";
				const label = document.createElement("div");
				label.className = STYLES.table.filters.barLabel;
				label.textContent = column.title;
				header.append(label, this._createSortBarCloseButton());
				container.appendChild(header);
			}
			const list = document.createElement("div");
			list.className = mobile
				? "flex flex-col gap-2"
				: options.length > 4
					? "grid grid-cols-[repeat(auto-fit,minmax(120px,1fr))] gap-3"
					: "flex flex-row flex-wrap gap-4";
			const activeFilter = this._columnFilters.get(column.id);
			const selected =
				activeFilter?.kind === "categorical"
					? activeFilter.values
					: new Set<string>();
			for (const optionLabel of options) {
				list.appendChild(
					primitives.checkbox({
						name: optionLabel,
						kind: "task",
						label: optionLabel,
						checked: selected.has(optionLabel),
					}),
				);
			}
			list.addEventListener("change", (event) => {
				if (!(event.target instanceof HTMLInputElement)) return;
				const { checked, name } = event.target;
				const current = this._columnFilters.get(column.id);
				const nextSet = new Set<string>(
					current?.kind === "categorical" ? current.values : [],
				);
				if (checked) nextSet.add(name);
				else nextSet.delete(name);
				if (nextSet.size > 0) {
					this._columnFilters.set(column.id, {
						kind: "categorical",
						values: nextSet,
					});
				} else {
					this._columnFilters.delete(column.id);
				}
				this._page = 1;
				this._syncSortIndicators();
				this._applyFiltersAndRender();
			});
			container.appendChild(list);
			return;
		}

		const options = radioOptionsForOrdering(column.ordering);
		const host = mobile ? container : document.createElement("div");
		if (!mobile) {
			host.className = "flex items-center justify-between gap-3";
			container.appendChild(host);
		}
		const fieldset = document.createElement("fieldset");
		fieldset.className = mobile
			? "flex flex-row flex-wrap gap-2"
			: "flex min-w-0 flex-1 flex-row flex-wrap items-center gap-2.5";
		if (!mobile) {
			const label = document.createElement("span");
			label.className = `${STYLES.table.filters.barLabel} mr-1`;
			label.textContent = column.title;
			fieldset.appendChild(label);
		}

		const currentValue = this._currentRadioValue(column);
		const radioName = mobile
			? `history-sort-mobile-${column.id}`
			: `history-sort-${column.id}`;
		for (const opt of options) {
			fieldset.appendChild(
				primitives.radio({
					name: radioName,
					value: opt.value,
					label: opt.label,
					kind: "task",
					checked: currentValue === opt.value,
					styles: { label: STYLES.table.filters.option },
				}),
			);
		}

		fieldset.addEventListener("change", (event) => {
			if (!(event.target instanceof HTMLInputElement)) return;
			const val = event.target.value;
			if (isReorderingOrdering(column.ordering)) {
				if (val === "asc" || val === "desc") {
					this._reorderSort = { columnId: column.id, dir: val };
				} else if (this._reorderSort?.columnId === column.id) {
					this._reorderSort = null;
				}
			} else if (column.ordering === "boolean") {
				if (val === "true" || val === "false") {
					this._columnFilters.set(column.id, { kind: "boolean", value: val });
				} else {
					this._columnFilters.delete(column.id);
				}
			} else if (column.ordering === "exists") {
				if (val === "with" || val === "without") {
					this._columnFilters.set(column.id, { kind: "exists", value: val });
				} else {
					this._columnFilters.delete(column.id);
				}
			}
			this._page = 1;
			this._syncSortIndicators();
			this._applyFiltersAndRender();
		});
		host.appendChild(fieldset);
		if (!mobile) {
			host.appendChild(this._createSortBarCloseButton());
		}
	}

	_currentRadioValue(column: HistorySeriesColumn): string {
		if (isReorderingOrdering(column.ordering)) {
			if (this._reorderSort?.columnId === column.id) {
				return this._reorderSort.dir;
			}
			return "none";
		}
		const filter = this._columnFilters.get(column.id);
		if (filter?.kind === "boolean" || filter?.kind === "exists") {
			return filter.value;
		}
		return "all";
	}

	_syncSortIndicators() {
		const headerRow = this.elt.querySelector<HTMLTableRowElement>(
			"#task-history-table > thead > tr[data-role='column-header']",
		);
		if (headerRow) {
			headerRow
				.querySelectorAll<HTMLTableCellElement>("th[data-column]")
				.forEach((th) => {
					const colId = th.dataset.column;
					if (!colId || colId === "selector") return;
					const column = this._columnById(colId);
					if (!column) return;
					const active = this._isColumnSortActive(colId);
					const summary = active ? this._columnSortSummary(column) : null;
					th.dataset.sorting = active ? "true" : "false";
					if (this._reorderSort?.columnId === colId) {
						th.setAttribute(
							"aria-sort",
							this._reorderSort.dir === "asc" ? "ascending" : "descending",
						);
					} else {
						th.setAttribute("aria-sort", "none");
					}
					const btn = th.querySelector<HTMLButtonElement>(
						"button[data-toggle='filter']",
					);
					if (btn) {
						if (active && summary) {
							btn.title = `Sorted: ${summary} (click to clear)`;
							btn.setAttribute(
								"aria-label",
								`Clear ${column.title} sort (${summary})`,
							);
						} else {
							const label = `Sort ${column.title}`;
							btn.title = label;
							btn.setAttribute("aria-label", label);
						}
					}
				});
		}

		// Keep mobile controls sort badges & panels in sync
		const mobileControls = this._mobileControls();
		if (mobileControls) {
			for (const column of this._columns) {
				const row = mobileControls.querySelector<HTMLElement>(
					`[data-role="history-mobile-column"][data-column="${column.id}"]`,
				);
				if (!row) continue;
				const active = this._isColumnSortActive(column.id);
				const summary = active ? this._columnSortSummary(column) : null;
				const status = row.querySelector<HTMLElement>(
					"[data-role='sort-status']",
				);
				if (status) {
					status.textContent = summary ?? "";
					status.dataset.visible = summary ? "true" : "false";
				}
				const filterBtn = row.querySelector<HTMLButtonElement>(
					"button[data-toggle='filter']",
				);
				if (filterBtn) {
					const expanded = this._openMobileSortColumns.has(column.id);
					filterBtn.dataset.active = active ? "true" : "false";
					filterBtn.dataset.expanded = expanded ? "true" : "false";
					filterBtn.setAttribute("aria-expanded", expanded ? "true" : "false");
				}
				const panel = mobileControls.querySelector<HTMLElement>(
					`[data-sorts="${column.id}"]`,
				);
				if (panel && this._openMobileSortColumns.has(column.id)) {
					this._populateSortControlContainer(panel, column, true);
				}
			}
		}

		// Sync existing radio/checkbox inputs in place inside the open desktop sort bar without losing focus.
		if (this._openSortColumnId) {
			const openCol = this._columnById(this._openSortColumnId);
			const cell = this._sortRow()?.querySelector<HTMLTableCellElement>(
				`td[data-sorts="${this._openSortColumnId}"]`,
			);
			if (openCol && cell) {
				if (openCol.ordering === "categorical") {
					const activeFilter = this._columnFilters.get(openCol.id);
					const selected =
						activeFilter?.kind === "categorical"
							? activeFilter.values
							: new Set<string>();
					cell
						.querySelectorAll<HTMLInputElement>("input[type='checkbox']")
						.forEach((input) => {
							input.checked = selected.has(input.name);
						});
				} else {
					const currentValue = this._currentRadioValue(openCol);
					cell
						.querySelectorAll<HTMLInputElement>("input[type='radio']")
						.forEach((input) => {
							input.checked = input.value === currentValue;
						});
				}
			}
		}
	}

	_renderMetadataNotes() {
		const payload = this._payload;
		if (!payload) return;

		const genEl = this.elt.querySelector<HTMLElement>(
			"[data-role='history-generations-note']",
		);
		if (genEl) {
			if (payload.generations.length > 1) {
				genEl.textContent = `Unified across ${payload.generations.length} form versions`;
				genEl.hidden = false;
			} else {
				genEl.textContent = "";
				genEl.hidden = true;
			}
		}

		const truncEl = this.elt.querySelector<HTMLElement>(
			"[data-role='history-truncation-note']",
		);
		if (truncEl) {
			if (payload.truncated) {
				truncEl.textContent = `Showing latest ${payload.loaded.toLocaleString("en-US")} of ${payload.total.toLocaleString("en-US")} completions`;
				truncEl.hidden = false;
			} else {
				truncEl.textContent = "";
				truncEl.hidden = true;
			}
		}
	}

	_renderColumnsChecklist() {
		const list = this.elt.querySelector<HTMLElement>(
			"[data-role='history-columns-popover'] [data-role='columns-list']",
		);
		if (!list) return;
		list.replaceChildren();

		const builtinCols = this._columns.filter((col) => col.kind === "builtin");
		const formCols = this._columns.filter((col) => col.kind === "form");
		const formName =
			this._payload?.generations.find((gen) => gen.form_name)?.form_name ||
			"Form";

		const appendCheckbox = (
			parent: HTMLElement,
			column: HistorySeriesColumn,
		) => {
			const control = primitives.checkbox({
				name: column.id,
				checked: this._visibleColumnIds.has(column.id),
				kind: "task",
				label: column.title,
				data: { role: "history-column-checkbox" },
			});
			control.dataset.role = "selector";
			parent.appendChild(control);
		};

		for (const column of builtinCols) {
			appendCheckbox(list, column);
		}

		if (formCols.length > 0) {
			const section = document.createElement("div");
			section.dataset.role = "column-group";
			section.className =
				"mt-1.5 flex flex-col gap-2.5 border-t border-base-light/60 pt-2.5 first:mt-0 first:border-t-0 first:pt-0";
			const heading = document.createElement("div");
			heading.className =
				"truncate text-[11px] font-semibold uppercase tracking-wide text-form-default";
			heading.textContent = formName;
			section.appendChild(heading);
			for (const column of formCols) {
				appendCheckbox(section, column);
			}
			list.appendChild(section);
		}
	}

	_renderMobileControls() {
		const container = this._mobileControls();
		if (!container) return;
		container
			.querySelectorAll("[data-role='history-mobile-column'], [data-sorts]")
			.forEach((el) => {
				el.remove();
			});

		for (const column of this._columns) {
			const row = document.createElement("div");
			row.dataset.role = "history-mobile-column";
			row.dataset.column = column.id;
			row.className = STYLES.index.mobile.row;

			const left = document.createElement("div");
			left.className =
				"flex min-w-0 flex-1 flex-wrap items-center gap-x-2 gap-y-1";
			const nameSpan = document.createElement("span");
			nameSpan.className = "text-sm font-semibold text-base-dark";
			nameSpan.textContent = column.title;
			const status = document.createElement("span");
			status.dataset.role = "sort-status";
			const summary = this._isColumnSortActive(column.id)
				? this._columnSortSummary(column)
				: null;
			status.dataset.visible = summary ? "true" : "false";
			status.className = STYLES.index.mobile.status;
			status.textContent = summary ?? "";
			left.append(nameSpan, status);

			const right = document.createElement("div");
			right.className = "flex shrink-0 flex-row items-center gap-3";

			const sortable = this._isColumnSortable(column);
			const filterBtn = document.createElement("button");
			filterBtn.type = "button";
			filterBtn.className = STYLES.toggle.container;
			filterBtn.dataset.active = this._isColumnSortActive(column.id)
				? "true"
				: "false";
			filterBtn.dataset.expanded = this._openMobileSortColumns.has(column.id)
				? "true"
				: "false";
			filterBtn.dataset.visible = sortable ? "true" : "false";
			filterBtn.dataset.toggle = "filter";
			filterBtn.setAttribute(
				"aria-expanded",
				this._openMobileSortColumns.has(column.id) ? "true" : "false",
			);
			filterBtn.setAttribute("aria-label", `Sort or filter ${column.title}`);
			filterBtn.title = `Sort or filter ${column.title}`;
			filterBtn.appendChild(createIcon("filter.active"));

			const visible = this._visibleColumnIds.has(column.id);
			const visBtn = document.createElement("button");
			visBtn.type = "button";
			visBtn.className = STYLES.toggle.container;
			visBtn.dataset.active = visible ? "true" : "false";
			visBtn.dataset.toggle = "visibility";
			visBtn.setAttribute("aria-pressed", visible ? "true" : "false");
			visBtn.setAttribute("aria-label", `Toggle ${column.title} column`);
			visBtn.title = `Toggle ${column.title} column`;
			visBtn.append(
				createIcon("selected", STYLES.toggle.icon.enabled),
				createIcon("unselected", STYLES.index.mobile.unchecked),
			);

			right.append(filterBtn, visBtn);
			row.append(left, right);
			container.appendChild(row);

			if (sortable) {
				const panel = document.createElement("div");
				panel.className = STYLES.table.filters.panel;
				panel.dataset.sorts = column.id;
				const expanded = this._openMobileSortColumns.has(column.id);
				panel.dataset.visible = expanded ? "true" : "false";
				if (expanded) {
					this._populateSortControlContainer(panel, column, true);
				}
				container.appendChild(panel);
			}
		}
	}

	_syncMobileVisibilityButtons() {
		const container = this._mobileControls();
		if (!container) return;
		container
			.querySelectorAll<HTMLButtonElement>("button[data-toggle='visibility']")
			.forEach((button) => {
				const colId =
					button.closest<HTMLElement>("[data-column]")?.dataset.column;
				if (!colId) return;
				const visible = this._visibleColumnIds.has(colId);
				button.dataset.active = visible ? "true" : "false";
				button.setAttribute("aria-pressed", visible ? "true" : "false");
			});
	}

	_renderTableHead() {
		const headerRow = this.elt.querySelector<HTMLTableRowElement>(
			"#task-history-table > thead > tr[data-role='column-header']",
		);
		if (!headerRow) return;
		headerRow.replaceChildren();

		const visibleCols = this._visibleColumns();
		for (const column of visibleCols) {
			const th = document.createElement("th");
			th.scope = "col";
			th.className =
				column.field_type === "checkbox"
					? STYLES.table.cell.compact.th
					: STYLES.table.thead.th;
			th.dataset.column = column.id;
			if (column.ordering) th.dataset.ordering = column.ordering;
			if (column.field_type === "textarea") {
				th.dataset.columnType = "textarea";
			}
			const isActive = this._isColumnSortActive(column.id);
			th.dataset.sorting = isActive ? "true" : "false";
			if (this._reorderSort?.columnId === column.id) {
				th.setAttribute(
					"aria-sort",
					this._reorderSort.dir === "asc" ? "ascending" : "descending",
				);
			} else {
				th.setAttribute("aria-sort", "none");
			}

			const titleSpan = document.createElement("span");
			titleSpan.dataset.role = "title";
			titleSpan.className = STYLES.table.filters.title;
			titleSpan.textContent = column.title;
			th.appendChild(titleSpan);

			if (column.ordering) {
				const sortable = this._isColumnSortable(column);
				const summary = isActive ? this._columnSortSummary(column) : null;
				const button = document.createElement("button");
				button.type = "button";
				button.className = STYLES.table.filters.icon.container;
				button.dataset.visible = sortable ? "true" : "false";
				button.dataset.toggle = "filter";
				if (isActive && summary) {
					button.title = `Sorted: ${summary} (click to clear)`;
					button.setAttribute(
						"aria-label",
						`Clear ${column.title} sort (${summary})`,
					);
				} else {
					const label = `Sort ${column.title}`;
					button.title = label;
					button.setAttribute("aria-label", label);
				}
				button.append(
					createIcon("filter.active", STYLES.table.filters.icon.active),
					createIcon("filter.inactive", STYLES.table.filters.icon.inactive),
				);
				th.appendChild(button);
			}

			headerRow.appendChild(th);
		}

		// Trailing selector header cell holding desktop full-width toggle (matches table.html).
		const actionTh = document.createElement("th");
		actionTh.scope = "col";
		actionTh.className = STYLES.table.cell.action;
		actionTh.dataset.column = "selector";

		const expanded = this.elt.dataset.fullWidth === "true";
		const expandLabel = expanded ? "Exit full width" : "Expand to full width";
		const expandBtn = document.createElement("button");
		expandBtn.type = "button";
		expandBtn.dataset.role = "table-expand";
		expandBtn.dataset.kind = "default";
		expandBtn.dataset.active = expanded ? "true" : "false";
		expandBtn.setAttribute("aria-pressed", expanded ? "true" : "false");
		expandBtn.setAttribute("aria-label", expandLabel);
		expandBtn.title = expandLabel;
		expandBtn.className = STYLES.table.thead.expandButton;
		expandBtn.append(
			createIcon(
				"maximize",
				"[grid-area:1/1] group-data-[active=true]/toggle:invisible",
			),
			createIcon(
				"minimize",
				"[grid-area:1/1] invisible group-data-[active=true]/toggle:visible",
			),
		);
		actionTh.appendChild(expandBtn);
		headerRow.appendChild(actionTh);

		// Keep desktop sort bar colSpan synced if open
		if (this._openSortColumnId) {
			const openCol = this._columnById(this._openSortColumnId);
			if (openCol && this._visibleColumnIds.has(openCol.id)) {
				this._openDesktopSortBar(openCol);
			} else {
				this._closeDesktopSortBar();
			}
		}
	}

	_indexSearchStrings() {
		this._searchIndex = new WeakMap();
		const rows = this._payload?.rows ?? [];
		for (const row of rows) {
			this._searchIndex.set(row, this._buildRowSearchText(row));
		}
	}

	_buildRowSearchText(row: HistorySeriesRow): string {
		const parts: string[] = [
			row.completed_display,
			row.completed_date ?? "",
			row.completed_by,
			row.name,
			row.description,
		];
		if (row.current) parts.push("current");
		for (const col of this._columns) {
			if (col.kind !== "form") continue;
			const raw = row.values[col.id];
			if (raw === undefined || raw === null) continue;
			const display = formatCellDisplay(raw, row, col);
			if (display) parts.push(display);
		}
		return parts.join("\0").toLowerCase();
	}

	_applyFiltersAndRender() {
		if (this._searchDebounceTimer !== null) {
			clearTimeout(this._searchDebounceTimer);
			this._searchDebounceTimer = null;
		}
		const payload = this._payload;
		if (!payload) return;

		let fromDate = "";
		let toDate = "";
		if (this._period === "custom") {
			fromDate = this._dateFrom;
			toDate = this._dateTo;
		} else if (this._period !== "all") {
			const anchor = payload.rows[0]?.completed_date ?? null;
			fromDate = isoDateDaysAgo(PERIOD_DAYS[this._period], anchor);
		}

		const query = this._searchQuery;
		const filtered: HistorySeriesRow[] = [];

		for (const row of payload.rows) {
			if (fromDate && (!row.completed_date || row.completed_date < fromDate)) {
				continue;
			}
			if (toDate && (!row.completed_date || row.completed_date > toDate)) {
				continue;
			}
			if (query && !this._rowMatchesQuery(row, query)) {
				continue;
			}
			if (!this._rowMatchesColumnFilters(row)) {
				continue;
			}
			filtered.push(row);
		}

		if (this._reorderSort) {
			const sortCol = this._columnById(this._reorderSort.columnId);
			if (sortCol) {
				const dir = this._reorderSort.dir;
				filtered.sort((a, b) => compareRowsForColumn(a, b, sortCol, dir));
			}
		}

		this._filteredRows = filtered;
		const totalPages = Math.max(1, Math.ceil(filtered.length / this._pageSize));
		if (this._page > totalPages) this._page = totalPages;

		this._renderWindowSummary();
		this._renderTableBody();
		this._syncPager();
		this._updateBackToTopVisibility();
		this._tableAggregation?.recalculate();
		this._tableScrollOverflow?.schedule();
		this._emitWindowChanged();
	}

	_rowMatchesColumnFilters(row: HistorySeriesRow): boolean {
		for (const [colId, filter] of this._columnFilters.entries()) {
			const col = this._columnById(colId);
			if (!col) continue;
			const raw = rawCellValueForColumn(row, col);
			if (filter.kind === "boolean") {
				const want = filter.value === "true";
				if ((raw === true) !== want) return false;
			} else if (filter.kind === "exists") {
				const hasVal = valueExistsForOrdering(raw);
				if (filter.value === "with" && !hasVal) return false;
				if (filter.value === "without" && hasVal) return false;
			} else if (filter.kind === "categorical") {
				if (filter.values.size === 0) continue;
				const labels = categoricalLabelsFromRaw(raw);
				if (!labels.some((label) => filter.values.has(label))) return false;
			}
		}
		return true;
	}

	_rowMatchesQuery(row: HistorySeriesRow, query: string): boolean {
		let text = this._searchIndex.get(row);
		if (text === undefined) {
			text = this._buildRowSearchText(row);
			this._searchIndex.set(row, text);
		}
		return text.includes(query);
	}

	_renderWindowSummary() {
		const el = this.elt.querySelector<HTMLElement>(
			"[data-role='history-window-summary']",
		);
		if (!el || !this._payload) return;
		const count = this._filteredRows.length;
		const loaded = this._payload.loaded;
		const noun = count === 1 ? "completion" : "completions";
		const parts: string[] = [];

		if (count === loaded) {
			parts.push(`${count.toLocaleString("en-US")} ${noun}`);
		} else {
			parts.push(
				`${count.toLocaleString("en-US")} of ${loaded.toLocaleString("en-US")} ${noun}`,
			);
		}

		if (count > 0) {
			let earliest: HistorySeriesRow | null = null;
			let latest: HistorySeriesRow | null = null;
			for (const row of this._filteredRows) {
				if (row.completed_on === null) continue;
				if (
					!earliest ||
					row.completed_on < (earliest.completed_on ?? Infinity)
				) {
					earliest = row;
				}
				if (!latest || row.completed_on > (latest.completed_on ?? -Infinity)) {
					latest = row;
				}
			}
			if (earliest && latest) {
				parts.push(
					earliest.completed_display === latest.completed_display
						? earliest.completed_display
						: `${earliest.completed_display} – ${latest.completed_display}`,
				);
			}
		}

		el.textContent = parts.join(" · ");
	}

	_renderTableBody() {
		const tbody = this._tbody();
		if (!tbody) return;
		tbody.replaceChildren();

		const visibleCols = this._visibleColumns();
		const total = this._filteredRows.length;
		if (total === 0) {
			const tr = document.createElement("tr");
			tr.dataset.role = "empty";
			tr.dataset.visible = "true";
			const td = document.createElement("td");
			td.colSpan = Math.max(1, visibleCols.length + 1);
			td.className = "py-8 text-center text-sm italic text-base-medium";
			td.textContent =
				this._payload && this._payload.loaded > 0
					? "No completions match the active date range or filter."
					: "No completed history yet.";
			tr.appendChild(td);
			tbody.appendChild(tr);
			return;
		}

		const start = (this._page - 1) * this._pageSize;
		const slice = this._filteredRows.slice(start, start + this._pageSize);
		const frag = document.createDocumentFragment();

		for (const row of slice) {
			const tr = document.createElement("tr");
			tr.setAttribute("lp-entity", "");
			tr.dataset.key = row.key;
			tr.dataset.entryKey = row.key;
			tr.dataset.current = row.current ? "true" : "false";
			tr.tabIndex = 0;

			for (const col of visibleCols) {
				const td = document.createElement("td");
				td.dataset.column = col.id;
				td.dataset.label = col.title;
				if (col.field_type === "checkbox") {
					td.dataset.compact = "true";
				}
				if (col.field_type === "textarea") {
					td.dataset.columnType = "textarea";
				}
				const raw = rawCellValueForColumn(row, col);
				const display = formatCellDisplay(raw, row, col);
				if (col.id === "completed_on" || display !== "") {
					td.dataset.sortValue = JSON.stringify(raw ?? display);
				}

				if (col.id === "completed_on") {
					td.className = "whitespace-nowrap px-3 py-2.5 text-left font-medium";
					const wrap = document.createElement("div");
					wrap.className = "inline-flex items-center gap-2";
					const dateSpan = document.createElement("span");
					dateSpan.textContent = display;
					wrap.appendChild(dateSpan);
					if (row.current) {
						const badge = document.createElement("span");
						badge.dataset.role = "history-current-badge";
						badge.className = STYLES.table.history.currentBadge;
						badge.textContent = "Current";
						wrap.appendChild(badge);
					}
					td.appendChild(wrap);
				} else if (col.ordering === "numeric") {
					td.className =
						"whitespace-nowrap px-3 py-2.5 text-left font-medium tabular-nums";
					td.textContent = display;
				} else if (col.ordering === "boolean") {
					td.className = "whitespace-nowrap px-3 py-2.5 text-left font-medium";
					if (raw === true || raw === false) {
						const iconWrap = document.createElement("span");
						iconWrap.className = `inline-flex w-fit items-center ${raw ? "text-success" : "text-failure"}`;
						const label = raw ? "True" : "False";
						iconWrap.setAttribute("aria-label", label);
						iconWrap.title = label;
						iconWrap.appendChild(createIcon(raw ? "check" : "x"));
						td.appendChild(iconWrap);
					}
				} else {
					td.className = "max-w-64 truncate px-3 py-2.5 text-left font-medium";
					td.textContent = display;
					if (display.length > 36) td.title = display;
				}

				tr.appendChild(td);
			}

			// Trailing spacer cell matching th[data-column="selector"] on desktop.
			const spacer = document.createElement("td");
			spacer.dataset.column = "selector";
			spacer.className = "w-px p-0";
			tr.appendChild(spacer);

			frag.appendChild(tr);
		}
		tbody.appendChild(frag);
	}

	_syncPager() {
		const bar = this.elt.querySelector<HTMLElement>(
			"[data-role='history-pager-bar']",
		);
		if (!bar) return;
		const total = this._filteredRows.length;
		if (total === 0) {
			bar.hidden = true;
			return;
		}
		bar.hidden = false;

		const totalPages = Math.max(1, Math.ceil(total / this._pageSize));
		const start = (this._page - 1) * this._pageSize + 1;
		const end = Math.min(this._page * this._pageSize, total);

		const rangeEl = bar.querySelector<HTMLElement>(
			"[data-role='history-page-range']",
		);
		if (rangeEl) {
			rangeEl.textContent = `Showing ${start.toLocaleString("en-US")}–${end.toLocaleString("en-US")} of ${total.toLocaleString("en-US")}`;
		}

		const scopeNote = bar.querySelector<HTMLElement>(
			"[data-role='history-summary-scope-note']",
		);
		if (scopeNote) {
			if (total > this._pageSize) {
				scopeNote.textContent = `· Summary covers all ${total.toLocaleString("en-US")} completions in window`;
				scopeNote.hidden = false;
			} else {
				scopeNote.textContent = "";
				scopeNote.hidden = true;
			}
		}

		const indicator = bar.querySelector<HTMLElement>(
			"[data-role='history-page-indicator']",
		);
		if (indicator) indicator.textContent = `${this._page} / ${totalPages}`;

		const prevBtn = bar.querySelector<HTMLButtonElement>(
			"[data-role='history-prev-page']",
		);
		const nextBtn = bar.querySelector<HTMLButtonElement>(
			"[data-role='history-next-page']",
		);
		if (prevBtn) prevBtn.disabled = this._page <= 1;
		if (nextBtn) nextBtn.disabled = this._page >= totalPages;
	}

	_syncPeriodButtons() {
		for (const button of this.elt.querySelectorAll<HTMLButtonElement>(
			"button[data-role='history-period']",
		)) {
			const active = button.dataset.period === this._period;
			button.dataset.active = active ? "true" : "false";
			button.setAttribute("aria-pressed", active ? "true" : "false");
		}
		const clearBtn = this.elt.querySelector<HTMLButtonElement>(
			"[data-role='history-dates-clear']",
		);
		if (clearBtn) {
			clearBtn.hidden = !(this._dateFrom || this._dateTo);
		}
	}

	async _ensureTableAggregation(): Promise<TableAggregation | null> {
		if (this._destroyed) return null;
		if (this._tableAggregation) return this._tableAggregation;
		if (this._tableAggregationPromise) return this._tableAggregationPromise;
		const table = this._table();
		if (!table) return null;

		this._tableAggregationPromise = import("../widgets/tables/aggregation.ts")
			.then(({ TableAggregation }) => {
				if (this._destroyed) return null;
				const aggregation = new TableAggregation({
					table,
					storageKey: `history-${this.taskHash}`,
					defaultOpen: true,
					hasTrailingActionColumn: true,
					timeZone: this._payload?.timezone,
					columns: this._visibleColumns().map((col) => ({
						field: col.id,
						title: col.title,
						ordering: col.ordering,
					})),
					toggleButtons: () =>
						Array.from(
							this.elt.querySelectorAll<HTMLButtonElement>(
								'button[data-role="table-summary-toggle"][data-for="task-history-table"]',
							),
						),
					dataSource: {
						getRowCount: () => this._filteredRows.length,
						getValues: (field, ordering) => {
							const column = this._columns.find((col) => col.id === field);
							if (!column) return [];
							return this._filteredRows.map((row) => {
								const raw = rawCellValueForColumn(row, column);
								const displayText =
									ordering === "lexical"
										? formatCellDisplay(raw, row, column)
										: null;
								return extractRawValue(raw, ordering, { displayText });
							});
						},
					},
					getScope: () => {
						const payload = this._payload;
						if (!payload?.truncated) return null;
						return {
							partial: true,
							loadedCount: payload.loaded,
							label: `Latest ${payload.loaded.toLocaleString("en-US")} of ${payload.total.toLocaleString("en-US")}`,
							tooltip: `Task has ${payload.total.toLocaleString("en-US")} completions; expanded view caps at the latest ${payload.limit.toLocaleString("en-US")}.`,
						};
					},
					onStateChange: () => {
						this._tableScrollOverflow?.schedule();
					},
				}).init();

				this._tableAggregation = aggregation;
				this._tableScrollOverflow?.schedule();
				return aggregation;
			})
			.catch((error) => {
				captureError(error, table);
				return null;
			})
			.finally(() => {
				this._tableAggregationPromise = null;
			});

		return this._tableAggregationPromise;
	}

	_loadChartsPrefs() {
		try {
			const raw = localStorage.getItem(this.chartsStorageKey);
			if (!raw) return;
			const parsed = JSON.parse(raw) as Record<string, unknown>;
			if (typeof parsed !== "object" || parsed === null) return;
			if (typeof parsed.open === "boolean") {
				this._chartsOpen = parsed.open;
			}
			const nextState: Partial<HistoryChartsState> = {};
			if (typeof parsed.metricId === "string" || parsed.metricId === null) {
				nextState.metricId = parsed.metricId as string | null;
			}
			if (
				typeof parsed.compareMetricId === "string" ||
				parsed.compareMetricId === null
			) {
				nextState.compareMetricId = parsed.compareMetricId as string | null;
			}
			if (
				parsed.compareView === "stacked" ||
				parsed.compareView === "scatter"
			) {
				nextState.compareView = parsed.compareView;
			}
			if (
				parsed.compareLag === -1 ||
				parsed.compareLag === 0 ||
				parsed.compareLag === 1
			) {
				nextState.compareLag = parsed.compareLag;
			}
			if (typeof parsed.groupById === "string" || parsed.groupById === null) {
				nextState.groupById = parsed.groupById as string | null;
			}
			if (
				parsed.groupStyle === "bands" ||
				parsed.groupStyle === "points" ||
				parsed.groupStyle === "lines"
			) {
				nextState.groupStyle = parsed.groupStyle;
			}
			if (
				parsed.categoricalView === "total" ||
				parsed.categoricalView === "weekly" ||
				parsed.categoricalView === "monthly"
			) {
				nextState.categoricalView = parsed.categoricalView;
			}
			if (
				typeof parsed.goals === "object" &&
				parsed.goals !== null &&
				!Array.isArray(parsed.goals)
			) {
				const goals: Record<string, number> = {};
				for (const [k, v] of Object.entries(
					parsed.goals as Record<string, unknown>,
				)) {
					if (typeof v === "number" && Number.isFinite(v)) {
						goals[k] = v;
					}
				}
				nextState.goals = goals;
			}
			if (
				parsed.rollup === "raw" ||
				parsed.rollup === "weekly" ||
				parsed.rollup === "monthly"
			) {
				nextState.rollup = parsed.rollup;
			}
			if (parsed.reducer === "average" || parsed.reducer === "sum") {
				nextState.reducer = parsed.reducer;
			}
			if (typeof parsed.trendline === "boolean") {
				nextState.trendline = parsed.trendline;
			}
			if (typeof parsed.ma7 === "boolean") {
				nextState.ma7 = parsed.ma7;
			}
			if (typeof parsed.ma30 === "boolean") {
				nextState.ma30 = parsed.ma30;
			}
			if (
				parsed.bucket === "auto" ||
				parsed.bucket === "weekly" ||
				parsed.bucket === "monthly"
			) {
				nextState.bucket = parsed.bucket;
			}
			this._chartsState = nextState;
		} catch {
			// Ignore localStorage parse/quota errors
		}
	}

	_saveChartsPrefs() {
		try {
			const payload = {
				open: this._chartsOpen,
				...this._chartsState,
			};
			localStorage.setItem(this.chartsStorageKey, JSON.stringify(payload));
		} catch {
			// Ignore quota errors
		}
	}

	_syncChartsToggle(open: boolean) {
		const toggle = this._chartsToggle();
		if (toggle) {
			toggle.dataset.active = open ? "true" : "false";
			toggle.setAttribute("aria-pressed", open ? "true" : "false");
		}
		const host = this._chartsHost();
		if (host) {
			host.dataset.visible = open ? "true" : "false";
			host.hidden = !open;
		}
	}

	async _ensureChartsPanel(): Promise<HistoryChartsPanel | null> {
		if (this._destroyed) return null;
		if (this._chartsPanel) return this._chartsPanel;
		if (this._chartsPromise) return this._chartsPromise;
		const host = this._chartsHost();
		if (!host) return null;

		this._chartsPromise = import("../widgets/charts/historyCharts.ts")
			.then(({ HistoryChartsPanel }) => {
				if (this._destroyed) return null;
				const panel = new HistoryChartsPanel({
					host,
					initialState: this._chartsState,
					onStateChange: (nextState) => {
						this._chartsState = nextState;
						this._saveChartsPrefs();
					},
					onSelectRow: (row) => {
						const fullRow = this._filteredRows.find(
							(item) => item.key === row.key,
						);
						if (fullRow) {
							void this._openCompletionModal(fullRow, null);
						}
					},
				});
				this._chartsPanel = panel;
				return panel;
			})
			.catch((error) => {
				captureError(error, host);
				return null;
			})
			.finally(() => {
				this._chartsPromise = null;
			});

		return this._chartsPromise;
	}

	_activeChartFilters(): string[] {
		const filters: string[] = [];
		for (const [colId, filter] of this._columnFilters.entries()) {
			const col = this._columnById(colId);
			if (!col) continue;
			if (filter.kind === "boolean" || filter.kind === "exists") {
				const summary = this._columnSortSummary(col);
				if (summary) filters.push(`${col.title}: ${summary}`);
			} else if (filter.kind === "categorical" && filter.values.size > 0) {
				const values = Array.from(filter.values);
				const summary =
					values.length <= 2 ? values.join(", ") : `${values.length} selected`;
				filters.push(`${col.title}: ${summary}`);
			}
		}
		if (this._searchQuery) {
			const rawSearch =
				this.elt
					.querySelector<HTMLInputElement>("[data-role='history-search']")
					?.value?.trim() || this._searchQuery;
			filters.push(`Search: “${rawSearch}”`);
		}
		return filters;
	}

	_chartsWindowPayload() {
		return {
			columns: this._columns,
			rows: this._filteredRows,
			period: this._period,
			activeFilters: this._activeChartFilters(),
			totalLoaded: this._payload?.loaded ?? this._filteredRows.length,
		};
	}

	async _setChartsOpen(
		open: boolean,
		options: { persist?: boolean } = {},
	): Promise<void> {
		this._chartsOpen = open;
		if (options.persist !== false) {
			this._saveChartsPrefs();
		}
		if (!open) {
			this._syncChartsToggle(false);
			return;
		}
		this._syncChartsToggle(true);
		const panel = await this._ensureChartsPanel();
		if (this._destroyed || !this._chartsOpen || !panel) return;
		panel.update(this._chartsWindowPayload());
	}

	_emitWindowChanged() {
		if (this._chartsPanel && this._chartsOpen) {
			this._chartsPanel.update(this._chartsWindowPayload());
		}
		this.elt.dispatchEvent(
			new CustomEvent("history-window-changed", {
				detail: {
					columns: this._columns,
					rows: this._filteredRows,
					payload: this._payload,
					period: this._period,
				},
			}),
		);
	}

	getActiveWindowState() {
		return {
			columns: this._columns,
			visibleColumns: this._visibleColumns(),
			rows: this._filteredRows,
			payload: this._payload,
			period: this._period,
		};
	}

	override _click(event: MouseEvent) {
		const target = event.target instanceof Element ? event.target : null;
		if (!target) return;

		const chartsToggle = target.closest<HTMLButtonElement>(
			"button[data-role='history-charts-toggle']",
		);
		if (chartsToggle && this.elt.contains(chartsToggle)) {
			event.preventDefault();
			void this._setChartsOpen(!this._chartsOpen);
			return;
		}

		const summaryToggle = target.closest<HTMLButtonElement>(
			"button[data-role='table-summary-toggle']",
		);
		if (summaryToggle && this.elt.contains(summaryToggle)) {
			event.preventDefault();
			if (this._tableAggregation) {
				const opened = this._tableAggregation.toggleOpen();
				if (opened) this._tableAggregation.revealIfOffscreen();
			} else {
				void this._ensureTableAggregation().then((agg) => {
					if (agg?.open) agg.revealIfOffscreen();
				});
			}
			return;
		}

		const mobileControlsToggle = target.closest<HTMLButtonElement>(
			"button[data-role='history-mobile-controls-toggle']",
		);
		if (mobileControlsToggle && this.elt.contains(mobileControlsToggle)) {
			event.preventDefault();
			const drawer = this._mobileControls();
			if (drawer) {
				const nextVisible = drawer.dataset.visible !== "true";
				drawer.dataset.visible = nextVisible ? "true" : "false";
				mobileControlsToggle.dataset.active = nextVisible ? "true" : "false";
				mobileControlsToggle.setAttribute(
					"aria-expanded",
					nextVisible ? "true" : "false",
				);
			}
			return;
		}

		const expandButton = target.closest<HTMLButtonElement>(
			"button[data-role='table-expand']",
		);
		if (expandButton && this.elt.contains(expandButton)) {
			event.preventDefault();
			this._toggleFullWidth(expandButton);
			return;
		}

		const columnsToggle = target.closest<HTMLButtonElement>(
			"button[data-role='history-columns-toggle']",
		);
		if (columnsToggle && this.elt.contains(columnsToggle)) {
			event.preventDefault();
			event.stopPropagation();
			this._toggleColumnsPopover(columnsToggle);
			return;
		}

		const columnsReset = target.closest<HTMLButtonElement>(
			"button[data-role='history-columns-reset']",
		);
		if (columnsReset && this.elt.contains(columnsReset)) {
			event.preventDefault();
			this._visibleColumnIds = new Set(
				this._columns.filter((col) => col.selected).map((col) => col.id),
			);
			if (this._visibleColumnIds.size === 0 && this._columns[0]) {
				this._visibleColumnIds.add(this._columns[0].id);
			}
			try {
				localStorage.removeItem(this.columnsStorageKey);
			} catch {
				// Ignore storage errors
			}
			this._renderColumnsChecklist();
			this._syncMobileVisibilityButtons();
			this._syncColumnsChange();
			return;
		}

		// Mobile controls drawer: column visibility & sort panels
		const mobileVisibilityBtn = target.closest<HTMLButtonElement>(
			"[data-role='history-mobile-controls'] button[data-toggle='visibility']",
		);
		if (mobileVisibilityBtn && this.elt.contains(mobileVisibilityBtn)) {
			event.preventDefault();
			const colId =
				mobileVisibilityBtn.closest<HTMLElement>("[data-column]")?.dataset
					.column;
			if (!colId) return;
			const nextVisible = !this._visibleColumnIds.has(colId);
			if (nextVisible) {
				this._visibleColumnIds.add(colId);
			} else if (this._visibleColumnIds.size > 1) {
				this._visibleColumnIds.delete(colId);
			} else {
				return;
			}
			this._saveColumnVisibility();
			this._renderColumnsChecklist();
			this._syncMobileVisibilityButtons();
			this._syncColumnsChange();
			return;
		}

		const mobileFilterBtn = target.closest<HTMLButtonElement>(
			"[data-role='history-mobile-controls'] button[data-toggle='filter']",
		);
		if (mobileFilterBtn && this.elt.contains(mobileFilterBtn)) {
			event.preventDefault();
			const colId =
				mobileFilterBtn.closest<HTMLElement>("[data-column]")?.dataset.column;
			if (!colId) return;
			const column = this._columnById(colId);
			if (!column || !this._isColumnSortable(column)) return;
			const panel = this._mobileControls()?.querySelector<HTMLElement>(
				`[data-sorts="${colId}"]`,
			);
			if (!panel) return;
			const nextOpen = !this._openMobileSortColumns.has(colId);
			if (nextOpen) {
				this._openMobileSortColumns.add(colId);
				this._populateSortControlContainer(panel, column, true);
				panel.dataset.visible = "true";
			} else {
				this._openMobileSortColumns.delete(colId);
				panel.dataset.visible = "false";
			}
			mobileFilterBtn.dataset.expanded = nextOpen ? "true" : "false";
			mobileFilterBtn.setAttribute(
				"aria-expanded",
				nextOpen ? "true" : "false",
			);
			return;
		}

		// Desktop sort bar close button
		const sortBarClose = target.closest<HTMLButtonElement>(
			"#task-history-table > thead button[data-role='sort-bar-close']",
		);
		if (sortBarClose && this.elt.contains(sortBarClose)) {
			event.preventDefault();
			void withTransition(
				() => {
					this._closeDesktopSortBar();
				},
				{ label: "task-history:sort-close" },
			);
			return;
		}

		// Desktop table column header sort/filter toggle (matches BaseTable)
		const headerCell = target.closest<HTMLTableCellElement>(
			"#task-history-table > thead > tr[data-role='column-header'] > th[data-ordering]",
		);
		if (headerCell && this.elt.contains(headerCell)) {
			event.preventDefault();
			const colId = headerCell.dataset.column;
			const clickedFilterBtn = Boolean(
				target.closest("button[data-toggle='filter']"),
			);
			if (colId) {
				this._toggleDesktopSortBar(colId, clickedFilterBtn);
			}
			return;
		}

		const periodBtn = target.closest<HTMLButtonElement>(
			"button[data-role='history-period']",
		);
		if (periodBtn && this.elt.contains(periodBtn)) {
			event.preventDefault();
			const period = (periodBtn.dataset.period || "all") as PeriodPreset;
			this._period = period;
			this._dateFrom = "";
			this._dateTo = "";
			const fromEl = this.elt.querySelector<HTMLInputElement>(
				"[data-role='history-date-from']",
			);
			const toEl = this.elt.querySelector<HTMLInputElement>(
				"[data-role='history-date-to']",
			);
			if (fromEl) fromEl.value = "";
			if (toEl) toEl.value = "";
			this._page = 1;
			this._syncPeriodButtons();
			this._applyFiltersAndRender();
			return;
		}

		const clearDatesBtn = target.closest<HTMLButtonElement>(
			"button[data-role='history-dates-clear']",
		);
		if (clearDatesBtn && this.elt.contains(clearDatesBtn)) {
			event.preventDefault();
			this._dateFrom = "";
			this._dateTo = "";
			this._period = "all";
			const fromEl = this.elt.querySelector<HTMLInputElement>(
				"[data-role='history-date-from']",
			);
			const toEl = this.elt.querySelector<HTMLInputElement>(
				"[data-role='history-date-to']",
			);
			if (fromEl) fromEl.value = "";
			if (toEl) toEl.value = "";
			this._page = 1;
			this._syncPeriodButtons();
			this._applyFiltersAndRender();
			return;
		}

		const prevBtn = target.closest<HTMLButtonElement>(
			"button[data-role='history-prev-page']",
		);
		if (prevBtn && !prevBtn.disabled && this.elt.contains(prevBtn)) {
			event.preventDefault();
			this._page = Math.max(1, this._page - 1);
			this._renderTableBody();
			this._syncPager();
			return;
		}

		const nextBtn = target.closest<HTMLButtonElement>(
			"button[data-role='history-next-page']",
		);
		if (nextBtn && !nextBtn.disabled && this.elt.contains(nextBtn)) {
			event.preventDefault();
			const totalPages = Math.max(
				1,
				Math.ceil(this._filteredRows.length / this._pageSize),
			);
			this._page = Math.min(totalPages, this._page + 1);
			this._renderTableBody();
			this._syncPager();
			return;
		}

		const entryRow = target.closest<HTMLTableRowElement>(
			"#task-history-table > tbody > tr[data-entry-key]",
		);
		if (
			entryRow &&
			this.elt.contains(entryRow) &&
			!target.closest("a, button, input, select, textarea, label")
		) {
			const entryKey = entryRow.dataset.entryKey;
			const row = this._filteredRows.find((item) => item.key === entryKey);
			if (row) {
				void this._openCompletionModal(row, entryRow);
			}
		}
	}

	_handleKeydown(event: KeyboardEvent) {
		if (event.key !== "Enter" && event.key !== " ") return;
		const target = event.target instanceof Element ? event.target : null;
		const entryRow = target?.closest<HTMLTableRowElement>(
			"#task-history-table > tbody > tr[data-entry-key]",
		);
		if (!entryRow || target !== entryRow || !this.elt.contains(entryRow))
			return;
		event.preventDefault();
		const entryKey = entryRow.dataset.entryKey;
		const row = this._filteredRows.find((item) => item.key === entryKey);
		if (row) {
			void this._openCompletionModal(row, entryRow);
		}
	}

	_toggleFullWidth(button: HTMLButtonElement) {
		const expanded = this.elt.dataset.fullWidth !== "true";
		const label = expanded ? "Exit full width" : "Expand to full width";
		void withTransition(
			() => {
				this.elt.dataset.fullWidth = expanded ? "true" : "false";
				button.dataset.active = expanded ? "true" : "false";
				button.setAttribute("aria-pressed", expanded ? "true" : "false");
				button.setAttribute("aria-label", label);
				button.title = label;
				this._tableScrollOverflow?.sync();
			},
			{ label: "task-history:expand" },
		);
	}

	_toggleColumnsPopover(trigger: HTMLButtonElement) {
		const popover = this._columnsPopover();
		if (!popover) return;
		if (this._columnsToggleGuard.shouldSuppressOpen()) return;
		if (isPopoverOpen(popover)) {
			hidePopover(popover);
			return;
		}
		popover.dataset.visible = "true";
		showPopover(popover, trigger);
		trigger.setAttribute("aria-expanded", "true");
		this._cleanupColumnsPopover?.();
		this._cleanupColumnsPopover = positionFixedPopover(trigger, popover, {
			placement: "bottom-end",
		});
	}

	_handleColumnsPopoverToggle(event: Event) {
		const toggleEvent = event as ToggleEvent;
		const popover = this._columnsPopover();
		const trigger = this._columnsToggle();
		if (toggleEvent.newState === "closed") {
			this._cleanupColumnsPopover?.();
			this._cleanupColumnsPopover = null;
			if (popover) popover.dataset.visible = "false";
			trigger?.setAttribute("aria-expanded", "false");
		}
	}

	_handleColumnVisibilityChange(event: Event) {
		const input =
			event.target instanceof HTMLInputElement &&
			inputMatchesColumnCheckbox(event.target)
				? event.target
				: null;
		if (!input) return;

		const colId = input.name || input.value;
		if (!colId) return;

		if (input.checked) {
			this._visibleColumnIds.add(colId);
		} else if (this._visibleColumnIds.size > 1) {
			this._visibleColumnIds.delete(colId);
		} else {
			// Always keep at least one visible column.
			input.checked = true;
			return;
		}

		this._saveColumnVisibility();
		this._syncMobileVisibilityButtons();
		this._syncColumnsChange();
	}

	_syncColumnsChange() {
		this._renderTableHead();
		this._renderTableBody();
		this._tableAggregation?.setColumns(
			this._visibleColumns().map((col) => ({
				field: col.id,
				title: col.title,
				ordering: col.ordering,
			})),
		);
		this._tableScrollOverflow?.schedule();
	}

	_closeActiveDialog(restoreFocusTo?: HTMLElement | null) {
		this._activeDetailForm?.destroy();
		this._activeDetailForm = null;
		const dialog = this._activeDialog;
		this._activeDialog = null;
		if (dialog) {
			if (dialog.open) dialog.close();
			dialog.remove();
		}
		if (restoreFocusTo?.isConnected) {
			restoreFocusTo.focus({ preventScroll: true });
		}
	}

	async _openCompletionModal(
		row: HistorySeriesRow,
		triggerRow: HTMLElement | null,
	) {
		this._closeActiveDialog();
		const title = row.current
			? `${row.completed_display} · Current Completion`
			: `${row.completed_display} · Completion`;

		const { modal, closeButton, body } = createModalDialog({
			title,
			kind: "task",
			role: "history-completion-modal",
			widthClass: "max-w-2xl",
			bodyClass: "flex flex-col gap-4 p-4 sm:p-6 overflow-y-auto max-h-[75dvh]",
		});
		this._activeDialog = modal;

		// Metadata summary header
		const meta = document.createElement("dl");
		meta.className =
			"grid grid-cols-1 gap-2 rounded-md border border-base-light/60 bg-base-bg/60 p-3 text-xs sm:grid-cols-2";
		const addMeta = (label: string, value: string) => {
			if (!value) return;
			const wrap = document.createElement("div");
			wrap.className = "flex flex-col gap-0.5";
			const dt = document.createElement("dt");
			dt.className = "font-semibold uppercase tracking-wide text-base-medium";
			dt.textContent = label;
			const dd = document.createElement("dd");
			dd.className = "text-sm font-medium text-base-dark";
			dd.textContent = value;
			wrap.append(dt, dd);
			meta.appendChild(wrap);
		};
		addMeta("Completed", row.completed_display);
		if (row.completed_by) addMeta("Completed By", row.completed_by);
		if (row.name && row.name !== this.elt.dataset.taskName) {
			addMeta("Task Name", row.name);
		}
		if (row.description) addMeta("Description", row.description);
		if (row.files > 0) {
			addMeta("Attachments", `${row.files} file${row.files === 1 ? "" : "s"}`);
		}
		if (row.has_form && row.generation > 0) {
			addMeta("Form Version", `v${row.generation}`);
		}
		body.appendChild(meta);

		const detailHost = document.createElement("div");
		detailHost.dataset.role = "history-completion-detail";
		detailHost.className = "flex flex-col gap-3";
		body.appendChild(detailHost);

		const onClose = () => {
			if (this._activeDialog !== modal) return;
			this._closeActiveDialog(triggerRow);
		};
		closeButton.addEventListener("click", onClose);
		modal.addEventListener("close", onClose);
		modal.addEventListener("click", (ev) => {
			if (ev.target === modal) onClose();
		});

		document.body.appendChild(modal);
		if (typeof modal.showModal === "function") {
			modal.showModal();
		} else {
			modal.setAttribute("open", "");
		}

		if (row.has_form && row.can_inspect) {
			const loading = document.createElement("p");
			loading.className = "text-sm italic text-base-medium";
			loading.textContent = "Loading full submission…";
			detailHost.appendChild(loading);

			try {
				const route = ENDPOINTS.TaskHistoryView({
					key: this.taskKey,
				}).completionDetails(row.key);
				const response = (await request.get<CompletionDetailsPayload>(route)) as
					| RequestResult<CompletionDetailsPayload>
					| undefined;
				if (this._destroyed || this._activeDialog !== modal) return;
				if (!response) throw new Error("Completion details unavailable.");
				const { FormController } = await import("../forms/controller.ts");
				if (this._destroyed || this._activeDialog !== modal) return;

				const formHost = document.createElement("div");
				formHost.dataset.kind = "task";
				formHost.className = "flex flex-col gap-5";
				const form = new FormController({
					target: formHost,
					key: row.key,
					readonly: true,
					schema: response.schema || [],
					submission: response.submission || {},
					htmlFields: response.html_fields || {},
					showEmptyFields: false,
				});
				await form.init();
				if (this._destroyed || this._activeDialog !== modal) {
					form.destroy();
					return;
				}
				this._activeDetailForm = form;
				detailHost.replaceChildren(formHost);

				const errMsg = response.schema_error || response.content_error;
				if (errMsg) {
					const note = document.createElement("p");
					note.setAttribute("role", "status");
					note.className = "text-xs text-note-dark";
					note.textContent = errMsg;
					detailHost.prepend(note);
				}
				return;
			} catch (error) {
				if (this._destroyed || this._activeDialog !== modal) return;
				captureError(error, modal);
			}
		}

		// Inline read-only fallback (no form, read-only viewer on current, or fallback on error).
		const formCols = this._columns.filter((col) => col.kind === "form");
		const entries: Array<[string, string]> = [];
		for (const col of formCols) {
			const display = formatCellDisplay(
				rawCellValueForColumn(row, col),
				row,
				col,
			);
			if (display) entries.push([col.title, display]);
		}
		detailHost.replaceChildren();
		if (entries.length === 0) {
			const empty = document.createElement("p");
			empty.className = "text-sm text-base-medium";
			empty.textContent = row.has_form
				? "No saved form answers for this completion."
				: "No form attached to this completion.";
			detailHost.appendChild(empty);
			return;
		}
		const dl = document.createElement("dl");
		dl.className = "flex flex-col divide-y divide-base-light/50";
		for (const [label, value] of entries) {
			const item = document.createElement("div");
			item.className = "flex flex-col gap-0.5 py-2";
			const dt = document.createElement("dt");
			dt.className = "text-xs font-semibold text-base-medium";
			dt.textContent = label;
			const dd = document.createElement("dd");
			dd.className = "text-sm text-base-dark break-words";
			dd.textContent = value;
			item.append(dt, dd);
			dl.appendChild(item);
		}
		detailHost.appendChild(dl);
	}

	_mountBackToTop(table: HTMLTableElement) {
		if (this._backToTop) return;
		const scrollWrapper = table.closest<HTMLElement>(
			"[data-role='table-scroll']",
		);
		if (!scrollWrapper?.parentElement) return;

		const sentinel = document.createElement("div");
		sentinel.dataset.role = "table-top-sentinel";
		sentinel.setAttribute("aria-hidden", "true");
		sentinel.tabIndex = -1;
		sentinel.className = "h-0 w-0 overflow-hidden focus:outline-none";

		const button = document.createElement("button");
		button.type = "button";
		button.dataset.role = "back-to-top";
		button.dataset.for = table.id || "task-history-table";
		button.dataset.kind = "task";
		button.dataset.visible = "false";
		button.setAttribute("aria-label", "Back to top");
		button.title = "Back to top";
		button.setAttribute("aria-hidden", "true");
		button.tabIndex = -1;
		button.className = STYLES.table.backToTop;
		button.appendChild(createIcon("up"));

		scrollWrapper.insertAdjacentElement("beforebegin", sentinel);
		this.elt.appendChild(button);

		const abort = new AbortController();
		const state: BackToTopState = {
			sentinel,
			button,
			scrollWrapper,
			observer: null,
			abort,
			windowScrolledPast: false,
			containerScrolledPast:
				scrollWrapper.scrollTop > BACK_TO_TOP_CONTAINER_THRESHOLD,
		};

		if (typeof IntersectionObserver === "function") {
			const observer = new IntersectionObserver((entries) => {
				const entry = entries.at(-1);
				if (!entry) return;
				state.windowScrolledPast =
					!entry.isIntersecting && entry.boundingClientRect.top < 0;
				this._updateBackToTopVisibility();
			});
			observer.observe(sentinel);
			state.observer = observer;
		}

		scrollWrapper.addEventListener(
			"scroll",
			() => {
				state.containerScrolledPast =
					scrollWrapper.scrollTop > BACK_TO_TOP_CONTAINER_THRESHOLD;
				this._updateBackToTopVisibility();
			},
			{ passive: true, signal: abort.signal },
		);

		button.addEventListener(
			"click",
			() => {
				const reducedMotion = Boolean(
					window.matchMedia?.("(prefers-reduced-motion: reduce)")?.matches,
				);
				const behavior: ScrollBehavior = reducedMotion ? "auto" : "smooth";
				if (scrollWrapper.scrollTop > 0) {
					scrollWrapper.scrollTo?.({ top: 0, behavior });
				}
				window.scrollTo?.({ top: 0, behavior });
				if (document.activeElement === button) {
					sentinel.focus({ preventScroll: true });
				}
			},
			{ signal: abort.signal },
		);

		this._backToTop = state;
	}

	_updateBackToTopVisibility() {
		const state = this._backToTop;
		if (!state) return;
		const visible =
			!this._destroyed &&
			(state.windowScrolledPast || state.containerScrolledPast) &&
			this._filteredRows.length >= 2;
		const wasVisible = state.button.dataset.visible === "true";
		if (visible === wasVisible) return;
		state.button.dataset.visible = visible ? "true" : "false";
		state.button.setAttribute("aria-hidden", visible ? "false" : "true");
		state.button.tabIndex = visible ? 0 : -1;
		if (!visible && document.activeElement === state.button) {
			state.sentinel.focus({ preventScroll: true });
		}
	}

	_removeBackToTop() {
		const state = this._backToTop;
		if (!state) return;
		this._backToTop = null;
		state.observer?.disconnect();
		state.abort.abort();
		state.sentinel.remove();
		state.button.remove();
	}

	destroy() {
		if (this._searchDebounceTimer !== null) {
			clearTimeout(this._searchDebounceTimer);
			this._searchDebounceTimer = null;
		}
		this._closeActiveDialog();
		this._removeBackToTop();
		this._cleanupColumnsPopover?.();
		this._cleanupColumnsPopover = null;
		this._columnsToggleGuard.reset();
		this._chartsPanel?.destroy();
		this._chartsPanel = null;
		this._chartsPromise = null;
		this._tableAggregation?.destroy();
		this._tableAggregation = null;
		this._tableAggregationPromise = null;
		this._tableScrollOverflow?.destroy();
		this._tableScrollOverflow = null;
		for (const selectBox of this._selectBoxes) {
			selectBox.destroy();
		}
		this._selectBoxes = [];
		this._disposables.dispose();
		super.destroy();
	}
}

function inputMatchesColumnCheckbox(input: HTMLInputElement): boolean {
	return (
		input.type === "checkbox" &&
		input.dataset.role === "history-column-checkbox"
	);
}
