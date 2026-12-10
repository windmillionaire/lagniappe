/**
 * Lightweight persisted column-state owner. It applies visibility CSS before
 * an index table is shown; the checkbox controller remains in the lazy
 * TableVisibility widget.
 *
 */
type EmbeddedToggleButton = HTMLButtonElement & {
	_embeddedTable?: { destroy: () => void } | null;
};

export function collapseEmbeddedTables(
	root: ParentNode | null | undefined,
	column?: string,
) {
	if (!root) return;
	for (const tr of root.querySelectorAll<HTMLTableRowElement>(
		"tr[data-embedded='true']",
	)) {
		if (tr.closest("table[data-embedded='true']")) continue;
		if (column && tr.dataset.column !== column) continue;
		tr.remove();
	}
	for (const button of root.querySelectorAll<EmbeddedToggleButton>(
		"button[data-open='true'], button[aria-expanded='true']",
	)) {
		if (
			column &&
			button.closest<HTMLElement>("[data-column]")?.dataset.column !== column
		) {
			continue;
		}
		if (button._embeddedTable) {
			button._embeddedTable.destroy();
		} else if (button.closest("[data-column]")) {
			button.dataset.open = "false";
			button.setAttribute("aria-expanded", "false");
		}
	}
}

function isTableColumn(value: unknown): value is TableColumn {
	return Boolean(
		value &&
			typeof value === "object" &&
			"field" in value &&
			typeof value.field === "string" &&
			(!("title" in value) ||
				value.title === undefined ||
				typeof value.title === "string") &&
			(!("selected" in value) ||
				value.selected === undefined ||
				typeof value.selected === "boolean"),
	);
}

export function syncTableScrolledX(wrapper: HTMLElement | null | undefined) {
	if (!wrapper) return;
	const scrolled =
		wrapper.dataset.overflowX === "true" && wrapper.scrollLeft > 0
			? "true"
			: "false";
	if (wrapper.dataset.scrolledX !== scrolled) {
		wrapper.dataset.scrolledX = scrolled;
	}
}

export function syncTableScrollOverflow(
	view: Pick<TableScrollOverflowView, "mobile">,
	tableElt: HTMLElement,
) {
	const wrapper = tableElt.closest<HTMLElement>("[data-role='table-scroll']");
	if (!wrapper) return;
	const next = view.mobile
		? "false"
		: tableElt.scrollWidth > wrapper.clientWidth + 1
			? "true"
			: "false";
	if (wrapper.dataset.overflowX !== next) {
		wrapper.dataset.overflowX = next;
	}
	syncTableScrolledX(wrapper);
}

export function attachTableScrollOverflow(
	view: TableScrollOverflowView,
	tableElt: HTMLElement,
): TableScrollOverflowController {
	const wrapper = tableElt.closest<HTMLElement>("[data-role='table-scroll']");
	let syncFrame: number | null = null;
	let destroyed = false;

	const sync = () => {
		if (destroyed || view._destroyed) return;
		syncTableScrollOverflow(view, tableElt);
	};

	const schedule = () => {
		if (destroyed || view._destroyed || syncFrame != null) return;
		syncFrame = requestAnimationFrame(() => {
			syncFrame = null;
			if (!destroyed && !view._destroyed) {
				syncTableScrollOverflow(view, tableElt);
			}
		});
	};

	const onScroll = () => syncTableScrolledX(wrapper);
	const onColumnsChanged = () => schedule();

	view.elt.addEventListener("toggle-column-visibility", onColumnsChanged);
	view.elt.addEventListener("table-columns-changed", onColumnsChanged);
	wrapper?.addEventListener("scroll", onScroll, { passive: true });

	let observer: ResizeObserver | null = null;
	if (typeof ResizeObserver !== "undefined") {
		observer = new ResizeObserver(() => {
			if (!destroyed && !view._destroyed) schedule();
		});
		if (wrapper) observer.observe(wrapper);
		observer.observe(tableElt);
	}

	return {
		wrapper,
		sync,
		syncScrolledX: (target = wrapper) => syncTableScrolledX(target),
		schedule,
		destroy() {
			if (destroyed) return;
			destroyed = true;
			if (syncFrame != null) {
				cancelAnimationFrame(syncFrame);
				syncFrame = null;
			}
			view.elt.removeEventListener(
				"toggle-column-visibility",
				onColumnsChanged,
			);
			view.elt.removeEventListener("table-columns-changed", onColumnsChanged);
			wrapper?.removeEventListener("scroll", onScroll);
			observer?.disconnect();
			observer = null;
		},
	};
}

export class TableVisibilityState {
	static fromComponent(
		component: PreloadableVisibilityComponent,
		view: VisibilityView,
	): TableVisibilityState {
		const selected = component.preload("selected");
		const columns = component.preload("columns");
		return new TableVisibilityState({
			component,
			view,
			selected: Array.isArray(selected)
				? selected.filter((field): field is string => typeof field === "string")
				: [],
			columns: Array.isArray(columns) ? columns.filter(isTableColumn) : [],
		});
	}
	declare component: VisibilityComponent;
	declare view: VisibilityView;
	declare selected: string[];
	declare columns: TableColumn[];
	declare columnIndexes: Map<string, number>;
	declare hiddenColumns: number[];
	declare temporaryVisible: Set<number>;
	declare activeFilterRefs: Set<string>;
	declare activeSortRefs: Set<string>;
	declare stylesheet: CSSStyleSheet | null;
	declare initialized: boolean;

	constructor({
		component,
		view,
		selected = [],
		columns = [],
	}: TableVisibilityStateOptions) {
		this.component = component;
		this.view = view;
		this.selected = selected;
		this.columns = columns;
		this.columnIndexes = new Map();
		this.hiddenColumns = [];
		this.temporaryVisible = new Set();
		this.activeFilterRefs = new Set();
		this.activeSortRefs = new Set();
		this.stylesheet = null;
		this.initialized = false;
		this._toggle = this._toggle.bind(this);
	}

	init() {
		if (this.initialized) return this;
		this.initialized = true;
		this.component.elt
			.querySelectorAll<HTMLTableCellElement>("th[data-column]")
			.forEach((th, i) => {
				if (th.dataset.column !== undefined)
					this.columnIndexes.set(th.dataset.column, i + 1);
			});

		const saved = localStorage.getItem(`columns-${this.view.hash}`);
		const availableFields = new Set(
			this.availableColumns.map((column) => column.field),
		);
		try {
			const parsed: unknown = saved ? JSON.parse(saved) : null;
			if (
				Array.isArray(parsed) &&
				parsed.length > 0 &&
				parsed.every((field): field is string => typeof field === "string") &&
				parsed.some(
					(field) =>
						this.columnIndexes.has(field) && availableFields.has(field),
				)
			) {
				const visible = new Set(parsed);
				this.hiddenColumns = this.columns
					.filter((column) => !visible.has(column.field))
					.map((column) => this.columnIndexes.get(column.field))
					.filter((index): index is number => index !== undefined);
			} else {
				this.hiddenColumns = this.defaultHiddenColumns();
			}
		} catch {
			this.hiddenColumns = this.defaultHiddenColumns();
		}
		this.apply();
		this.view.elt.addEventListener("toggle-column-visibility", this._toggle);
		return this;
	}

	_persistedVisibleColumns(): string[] {
		return this.columns
			.map((column) => column.field)
			.filter((field) => {
				const index = this.columnIndexes.get(field);
				return index !== undefined && !this.hiddenColumns.includes(index);
			});
	}

	isColumnAvailable(column: TableColumn): boolean {
		if (!column.form_hash) return true;
		if (column.default_form === true) return true;
		if (
			this.activeFilterRefs.has(column.form_hash) ||
			this.activeSortRefs.has(column.form_hash)
		) {
			return true;
		}
		return Boolean(
			column.model_hashes?.some(
				(hash) =>
					this.activeFilterRefs.has(hash) || this.activeSortRefs.has(hash),
			),
		);
	}

	get availableColumns(): TableColumn[] {
		return this.columns.filter((column) => this.isColumnAvailable(column));
	}

	get visibleColumns() {
		return this.availableColumns
			.map((column) => column.field)
			.filter((field) => {
				const index = this.columnIndexes.get(field);
				return (
					index !== undefined &&
					(!this.hiddenColumns.includes(index) ||
						this.temporaryVisible.has(index))
				);
			});
	}

	_updateActiveRefs(
		current: Set<string>,
		refs: Iterable<string>,
		assign: (next: Set<string>) => void,
	) {
		const next = new Set(refs);
		if (
			next.size === current.size &&
			[...next].every((ref) => current.has(ref))
		) {
			return;
		}
		const previouslyAvailable = new Set(
			this.availableColumns.map((column) => column.field),
		);
		assign(next);
		let becameAvailable = false;
		for (const column of this.columns) {
			const wasAvailable = previouslyAvailable.has(column.field);
			const isAvailable = this.isColumnAvailable(column);
			if (wasAvailable && !isAvailable) {
				collapseEmbeddedTables(this.component.elt, column.field);
			} else if (!wasAvailable && isAvailable) {
				becameAvailable = true;
			}
		}
		this.apply({ persist: false });
		this.component.widgets.TableVisibility?.syncColumns?.();
		this.component.widgets.MobileTableControls?.sync?.();
		if (becameAvailable) {
			void this.component.widgets.TableEditor?.refreshCheckboxes?.();
		}
		this.view.elt.dispatchEvent?.(new CustomEvent("table-columns-changed"));
	}

	setActiveFilterRefs(refs: Iterable<string>) {
		this._updateActiveRefs(this.activeFilterRefs, refs, (next) => {
			this.activeFilterRefs = next;
		});
	}

	setActiveSortRefs(refs: Iterable<string>) {
		this._updateActiveRefs(this.activeSortRefs, refs, (next) => {
			this.activeSortRefs = next;
		});
	}

	defaultHiddenColumns() {
		const defaultVisible = this.selected.length
			? this.columns.filter((column) => this.selected.includes(column.field))
			: this.columns.filter((column) => column.selected === true);
		const visibleFields = new Set(
			defaultVisible.length
				? defaultVisible.map((column) => column.field)
				: this.columns.some((column) => column.field === "name")
					? ["name"]
					: this.columns.slice(0, 1).map((column) => column.field),
		);
		return this.columns
			.filter((column) => !visibleFields.has(column.field))
			.map((column) => this.columnIndexes.get(column.field))
			.filter((index): index is number => index !== undefined);
	}

	_toggle(event: Event) {
		if (!("detail" in event)) return;
		const { detail } = event;
		if (
			detail &&
			typeof detail === "object" &&
			"active" in detail &&
			typeof detail.active === "boolean" &&
			"column" in detail &&
			typeof detail.column === "string"
		) {
			this.toggle(detail.column, detail.active);
		}
	}

	toggle(column: string | undefined, visible: boolean) {
		if (column === undefined) return;
		const index = this.columnIndexes.get(column);
		if (!index) return;
		this.temporaryVisible.delete(index);
		this.hiddenColumns = visible
			? this.hiddenColumns.filter((value) => value !== index)
			: [...new Set([...this.hiddenColumns, index])];
		if (!visible) collapseEmbeddedTables(this.component.elt, column);
		this.apply();
		void this.component.widgets.TableEditor?.refreshCheckboxes?.();
	}

	setTemporaryVisible(column: string | undefined, visible: boolean) {
		if (column === undefined) return false;
		const index = this.columnIndexes.get(column);
		if (!index) return false;
		if (visible) {
			if (
				!this.hiddenColumns.includes(index) ||
				this.temporaryVisible.has(index)
			) {
				return false;
			}
			this.temporaryVisible.add(index);
		} else {
			if (!this.temporaryVisible.has(index)) return false;
			this.temporaryVisible.delete(index);
		}
		this.apply({ persist: false });
		this.component.widgets.TableVisibility?.syncCheckboxes?.();
		return true;
	}

	apply({ persist = true } = {}) {
		if (persist) {
			localStorage.setItem(
				`columns-${this.view.hash}`,
				JSON.stringify(this._persistedVisibleColumns()),
			);
		}
		if (!this.stylesheet) {
			// CSSOM keeps dynamic rules compatible with a CSP that blocks <style>.
			this.stylesheet = new CSSStyleSheet();
			document.adoptedStyleSheets.push(this.stylesheet);
		}

		const id = this.component.elt.id;
		const rowSelector = `#${id} tr:not([data-widget], [data-embedded], [data-role="empty"], [data-role="loading"]) > td:not([data-column="delete"])`;
		const thSelector = `#${id} th:not([data-column="selector"], [data-embedded])`;
		const unavailableIndexes = this.columns
			.filter((column) => !this.isColumnAvailable(column))
			.map((column) => this.columnIndexes.get(column.field))
			.filter((index): index is number => index !== undefined);
		const effectiveHidden = [
			...new Set([
				...unavailableIndexes,
				...this.hiddenColumns.filter(
					(index) => !this.temporaryVisible.has(index),
				),
			]),
		];
		this.stylesheet.replaceSync(
			effectiveHidden
				.map(
					(index) =>
						`${rowSelector}:nth-child(${index}), ${thSelector}:nth-child(${index}) { display: none; }`,
				)
				.join("\n"),
		);
	}

	destroy() {
		this.view?.elt?.removeEventListener(
			"toggle-column-visibility",
			this._toggle,
		);
		document.adoptedStyleSheets = document.adoptedStyleSheets.filter(
			(sheet) => sheet !== this.stylesheet,
		);
		this.stylesheet = null;
		this.initialized = false;
	}
}

import type { LoadedWidget } from "../../types/widgets.d.ts";
import type { TableWidgets } from "./types.d.ts";

export interface TableColumn {
	field: string;
	title?: string;
	selected?: boolean;
	form_hash?: string;
	form_name?: string;
	default_form?: boolean;
	model_hashes?: string[];
}

export interface TableVisibilityToggle {
	column?: string;
	active: boolean;
}

interface VisibilityView {
	elt: HTMLElement;
	hash?: string;
}

interface VisibilityComponent {
	elt: HTMLElement;
	widgets: Record<string, LoadedWidget> & TableWidgets;
}

interface PreloadableVisibilityComponent extends VisibilityComponent {
	preload: (name: string) => unknown;
}

export interface TableScrollOverflowView {
	elt: HTMLElement;
	mobile?: boolean;
	_destroyed?: boolean;
}

export interface TableScrollOverflowController {
	readonly wrapper: HTMLElement | null;
	sync: () => void;
	syncScrolledX: (wrapper?: HTMLElement | null) => void;
	schedule: () => void;
	destroy: () => void;
}

interface TableVisibilityStateOptions {
	component: VisibilityComponent;
	view: VisibilityView;
	selected?: string[];
	columns?: TableColumn[];
}
