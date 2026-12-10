import { withTransition } from "../../shared/transitions.ts";
import { Widget } from "../../widgets/base/widget.ts";
import {
	EmbeddedTableVisibility,
	type ExpandedTableButton,
	ExpandedTableCell,
	type ExpandedTableView,
} from "../embeddedTable.ts";

export interface EmbeddedTableAttributes<
	View extends ExpandedTableView = ExpandedTableView,
	Component = unknown,
> {
	target: HTMLElement;
	view: View;
	component: Component;
	visible?: boolean;
	modified?: boolean;
}

interface TablePanel {
	visible?: boolean;
	initialized?: boolean;
	disable(): void;
	reconcile(): unknown;
	_resolveAnchor?(): HTMLElement | null;
}

export interface TableComponent {
	elt: HTMLElement;
	active?: TablePanel | null;
	deactivateOverlay?(
		widget: TablePanel | null | undefined,
		options?: { reconcile?: boolean },
	): boolean;
	widgets: {
		TableVisibility?: TablePanel | null;
		TableSorting?:
			| (TablePanel & {
					init?(): void | Promise<void>;
			  })
			| null;
	};
}

export type BaseTableAttributes<
	View extends ExpandedTableView = ExpandedTableView,
	Component extends TableComponent = TableComponent,
> = EmbeddedTableAttributes<View, Component>;

export interface ToggleColumnFilterDetail {
	button: HTMLButtonElement | null;
	column: string | undefined;
}

export class EmbeddedTable<
	View extends ExpandedTableView = ExpandedTableView,
	Component = unknown,
> extends Widget<Component, View> {
	declare target: HTMLElement;
	declare click: (event: MouseEvent) => void;
	declare _visibility: EmbeddedTableVisibility | null;

	constructor(attributes: EmbeddedTableAttributes<View, Component>) {
		super(attributes as unknown as Record<string, unknown>);
		this.click = this._click.bind(this);
		this._visibility = null;
	}

	protected _clickEventTarget(): EventTarget {
		return this.target;
	}

	init() {
		this.disposables.listen(
			this._clickEventTarget(),
			"click",
			this.click as EventListener,
		);
		this.modified = true;
		this.visible = true;
	}

	_click(e: MouseEvent) {
		this._clickExpandedTableCell(e);
	}

	_clickExpandedTableCell(e: MouseEvent) {
		const expand =
			e.target instanceof Element
				? e.target.closest<ExpandedTableButton>("button[data-role='expand']")
				: null;
		if (!expand || !this.target.contains(expand)) return false;

		e.preventDefault();
		e.stopPropagation();
		this._expandTableCell(expand);
		return true;
	}

	createVisibility(
		table: HTMLTableElement | null,
		storageKey: string | null = null,
	) {
		if (!table) return null;

		const visibility = new EmbeddedTableVisibility(table, storageKey);
		visibility.init();
		return visibility;
	}

	clearVisibility() {
		this._visibility?.destroy();
		this._visibility = null;
	}

	initVisibility(
		table: HTMLTableElement | null,
		storageKey: string | null = null,
	) {
		this.clearVisibility();
		this._visibility = this.createVisibility(table, storageKey);
		return this._visibility;
	}

	async _expandTableCell(button: ExpandedTableButton) {
		if (!button._embeddedTable) {
			button._embeddedTable = new ExpandedTableCell(this.view, button);
		}
		button._embeddedTable.toggle();
	}

	destroy() {
		this.clearVisibility();
		super.destroy();
	}
}

export class BaseTable<
	View extends ExpandedTableView = ExpandedTableView,
	Component extends TableComponent = TableComponent,
> extends EmbeddedTable<View, Component> {
	declare keydown: (event: KeyboardEvent) => void;

	constructor(attributes: BaseTableAttributes<View, Component>) {
		super(attributes);
		this.keydown = this._keydown.bind(this);
	}

	protected _clickEventTarget(): EventTarget {
		return document;
	}

	init() {
		super.init();
		this.disposables.listen(document, "keydown", this.keydown as EventListener);
	}

	get header() {
		return this.component.elt.querySelector("thead > tr:first-child");
	}

	get visibilityWidget() {
		return this.component?.widgets?.TableVisibility;
	}

	get sortingWidget() {
		return this.component?.widgets?.TableSorting;
	}

	_closeTablePanels(
		visibility: TablePanel | null | undefined,
		sorting: TablePanel | null | undefined,
	) {
		if (typeof this.component.deactivateOverlay === "function") {
			if (visibility) {
				this.component.deactivateOverlay(visibility, { reconcile: true });
			}
			if (sorting) {
				this.component.deactivateOverlay(sorting, { reconcile: true });
			}
			return;
		}
		for (const widget of [visibility, sorting]) {
			if (widget) {
				widget.disable();
				widget.reconcile();
			}
		}
		if (
			this.component.active === visibility ||
			this.component.active === sorting
		) {
			this.component.active = null;
			this.component.elt.dataset.open = "false";
		}
	}

	_click(e: MouseEvent) {
		if (this._clickExpandedTableCell(e)) return;
		const target = e.target;
		if (!(target instanceof Element)) return;

		const visibility = this.visibilityWidget;
		const sorting = this.sortingWidget;
		const open = visibility?.visible || sorting?.visible;

		if (target.closest("button[lp-show$=':TableVisibility']")) {
			return;
		}

		if (
			!target.closest("thead") &&
			!target.closest("[data-role='columns-popover']")
		) {
			open &&
				withTransition(() => {
					this._closeTablePanels(visibility, sorting);
				});
			return;
		}

		if (this.header?.contains(target)) {
			const header = target.closest<HTMLTableCellElement>("th[data-ordering]");
			if (!header) return;

			const event = new CustomEvent<ToggleColumnFilterDetail>(
				"toggle-column-filter",
				{
					detail: {
						button: target.closest("button"),
						column: header.dataset.column,
					},
					bubbles: true,
				},
			);
			this.target.dispatchEvent(event);
		}
	}

	_keydown(e: KeyboardEvent) {
		if (e.key === "Escape") {
			const visibility = this.visibilityWidget;
			const sorting = this.sortingWidget;
			const open = visibility?.visible || sorting?.visible;
			if (!open) return;

			const focusTarget = visibility?.visible
				? (visibility._resolveAnchor?.() ?? null)
				: null;
			e.preventDefault();
			e.stopPropagation();

			withTransition(() => {
				this._closeTablePanels(visibility, sorting);
			});

			if (focusTarget?.isConnected) {
				focusTarget.focus({ preventScroll: true });
			}
		}
	}
}
