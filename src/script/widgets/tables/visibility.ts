import { primitives } from "../../elements/primitives.ts";
import type { LoadedWidget } from "../../types/widgets.d.ts";
import type ViewComponent from "../../views/base/component.ts";
import { attachPopoverPositioning } from "./columnPopover.ts";
import type { TableEditor } from "./editor.ts";
import { type TableColumn, TableVisibilityState } from "./visibilityState.ts";

interface VisibilityAttributes {
	component: ViewComponent;
	view: {
		elt: HTMLElement;
		hash?: string;
		TableVisibilityState?: TableVisibilityState | null;
	};
	target: HTMLElement;
	kind?: string;
	visible?: boolean;
}

export class TableVisibility {
	declare component: ViewComponent;
	declare view: VisibilityAttributes["view"];
	declare target: HTMLElement;
	declare kind: string | undefined;
	declare visible: boolean | undefined;
	declare name: LoadedWidget["name"];
	declare enable: LoadedWidget["enable"];
	declare disable: LoadedWidget["disable"];
	declare prepareReconcile: LoadedWidget["prepareReconcile"];
	declare reconcile: LoadedWidget["reconcile"];
	declare selected: string[];
	declare columns: TableColumn[];
	declare state: TableVisibilityState;
	declare _ownsState: boolean;
	declare _preservedEditor: TableEditor | null;
	declare _popover: HTMLDivElement | null;
	declare _cleanupPopover: (() => void) | null;
	declare _lastTrigger: HTMLElement | null;
	declare _onTriggerClick: (event: MouseEvent) => void;

	constructor(attributes: VisibilityAttributes) {
		Object.assign(this, attributes);
		const selected = this.component.preload("selected");
		const columns = this.component.preload("columns");
		this.selected = Array.isArray(selected)
			? selected.filter((field): field is string => typeof field === "string")
			: [];
		this.columns = Array.isArray(columns)
			? columns.filter(
					(column): column is TableColumn =>
						column !== null &&
						typeof column === "object" &&
						typeof column.field === "string",
				)
			: [];
		this.state =
			this.view.TableVisibilityState ||
			new TableVisibilityState({
				component: this.component,
				view: this.view,
				selected: this.selected,
				columns: this.columns,
			});
		this._ownsState = !this.view.TableVisibilityState;
		this._preservedEditor = null;
		this._popover = null;
		this._cleanupPopover = null;
		this._lastTrigger = null;
		this._onTriggerClick = (event: MouseEvent) => {
			if (!(event.target instanceof Element)) return;
			const trigger = event.target.closest<HTMLElement>(
				`button[lp-show='${this.component.name}:TableVisibility']`,
			);
			if (trigger) this._lastTrigger = trigger;
		};
	}

	init() {
		this.state.init();
		this.view?.elt?.addEventListener("click", this._onTriggerClick, true);
		this._createController();
	}

	get visibleColumns() {
		return this.state.visibleColumns;
	}

	_toggleColumn(column: string, visible: boolean) {
		this.state.toggle(column, visible);
	}

	syncCheckboxes() {
		const visibleColumns = this.visibleColumns;
		this.target
			.querySelectorAll<HTMLInputElement>("input[type='checkbox'][name]")
			.forEach((checkbox) => {
				checkbox.checked = visibleColumns.includes(checkbox.name);
			});
	}

	/**
	 * Keep quick edit active while the column picker is temporarily displayed.
	 *
	 */
	preserveEditor(editor: TableEditor) {
		this._preservedEditor = editor;
	}

	_resolveAnchor(): HTMLElement | null {
		const selector = `button[lp-show='${this.component.name}:TableVisibility']`;
		const isVisible = (el: HTMLElement | null) => {
			if (!el?.isConnected) return false;
			if (el.offsetParent !== null) return true;
			const rect = el.getBoundingClientRect?.();
			return Boolean(rect && (rect.width > 0 || rect.height > 0));
		};
		if (isVisible(this._lastTrigger)) return this._lastTrigger;
		const active =
			document.activeElement instanceof HTMLElement
				? document.activeElement.closest<HTMLElement>(selector)
				: null;
		if (isVisible(active)) return active;
		const candidates = Array.from(
			this.view?.elt?.querySelectorAll<HTMLElement>(selector) ?? [],
		);
		return candidates.find((el) => isVisible(el)) ?? candidates[0] ?? null;
	}

	postreconcile() {
		this._cleanupPopover?.();
		this._cleanupPopover = null;

		if (this.visible && this._popover) {
			const anchor = this._resolveAnchor();
			if (anchor) {
				this._cleanupPopover = attachPopoverPositioning(anchor, this._popover);
			}
			return;
		}

		if (this.visible || !this._preservedEditor) return;

		const editor = this._preservedEditor;
		this._preservedEditor = null;
		if (!editor.visible) return;

		if (!this.component.active || this.component.active === this) {
			this.component.active = editor;
		}
	}

	_createController() {
		const cell = this.target.appendChild(document.createElement("td"));
		cell.colSpan = Math.max(
			1,
			this.component.elt.querySelectorAll("th").length,
		);
		cell.className = "p-0 border-0";

		const popover = cell.appendChild(document.createElement("div"));
		popover.className = "table-visibility-popover";
		popover.dataset.role = "columns-popover";
		this._popover = popover;

		const heading = popover.appendChild(document.createElement("div"));
		heading.className =
			"mb-2 text-xs font-semibold uppercase tracking-wide text-base-medium";
		heading.textContent = "Columns";

		const container = popover.appendChild(document.createElement("div"));
		container.dataset.role = "columns-list";

		const visibleColumns = this.visibleColumns;

		for (const column of this.columns) {
			const checkbox = container.appendChild(
				primitives.checkbox({
					name: column.field,
					checked: visibleColumns.includes(column.field),
					kind: this.kind,
					label: column.title,
				}),
			);

			checkbox.dataset.role = "selector";
		}

		popover.addEventListener("change", (e) => {
			if (
				!(e.target instanceof HTMLInputElement) ||
				e.target.type !== "checkbox"
			)
				return;
			this._toggleColumn(e.target.name, e.target.checked);
		});
	}

	destroy() {
		this._cleanupPopover?.();
		this._cleanupPopover = null;
		this.view?.elt?.removeEventListener("click", this._onTriggerClick, true);
		if (this._ownsState) this.state.destroy();
	}
}
