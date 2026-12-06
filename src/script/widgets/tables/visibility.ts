import { primitives } from "../../elements/primitives.ts";
import {
	createTriggerToggleGuard,
	hidePopover,
	isPopoverOpen,
	showPopover,
} from "../../shared/popover.ts";
import type ViewComponent from "../../views/base/component.ts";
import { Widget } from "../base/widget.ts";
import { attachPopoverPositioning } from "./columnPopover.ts";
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

export class TableVisibility extends Widget<
	ViewComponent,
	VisibilityAttributes["view"]
> {
	declare target: HTMLElement;
	declare selected: string[];
	declare columns: TableColumn[];
	declare state: TableVisibilityState;
	declare _ownsState: boolean;
	declare _popover: HTMLDivElement | null;
	declare _list: HTMLDivElement | null;
	declare _cleanupPopover: (() => void) | null;
	declare _lastTrigger: HTMLElement | null;
	declare _toggleGuard: ReturnType<typeof createTriggerToggleGuard>;
	declare _onTriggerPointerDown: (event: Event) => void;
	declare _onTriggerClick: (event: MouseEvent) => void;

	constructor(attributes: VisibilityAttributes) {
		super(attributes as unknown as Record<string, unknown>);
		this.widgetLayer = "overlay";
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
		this._popover = null;
		this._list = null;
		this._cleanupPopover = null;
		this._lastTrigger = null;
		this._toggleGuard = createTriggerToggleGuard(() => this._popover);
		this._onTriggerPointerDown = (event: Event) => {
			if (!(event.target instanceof Element)) return;
			const trigger = event.target.closest<HTMLElement>(
				`button[lp-show='${this.component.name}:TableVisibility']`,
			);
			if (trigger) this._toggleGuard.onPointerDown();
		};
		this._onTriggerClick = (event: MouseEvent) => {
			if (!(event.target instanceof Element)) return;
			const trigger = event.target.closest<HTMLElement>(
				`button[lp-show='${this.component.name}:TableVisibility']`,
			);
			if (!trigger) return;
			this._lastTrigger = trigger;
			if (this._toggleGuard.shouldSuppressOpen()) {
				event.preventDefault();
				event.stopPropagation();
			}
		};
	}

	init() {
		this.state.init();
		this.disposables.listen(
			this.view?.elt,
			"pointerdown",
			this._onTriggerPointerDown,
			true,
		);
		this.disposables.listen(
			this.view?.elt,
			"click",
			this._onTriggerClick as EventListener,
			true,
		);
		this._createController();
	}

	get availableColumns() {
		return this.state.availableColumns;
	}

	get visibleColumns() {
		return this.state.visibleColumns;
	}

	_toggleColumn(column: string, visible: boolean) {
		this.state.toggle(column, visible);
	}

	syncColumns() {
		if (!this._list) return;
		this._renderColumns(this._list);
	}

	syncCheckboxes() {
		const visibleColumns = this.visibleColumns;
		this.target
			.querySelectorAll<HTMLInputElement>("input[type='checkbox'][name]")
			.forEach((checkbox) => {
				checkbox.checked = visibleColumns.includes(checkbox.name);
			});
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

	_syncTriggerExpanded(expanded: boolean) {
		const selector = `button[lp-show='${this.component.name}:TableVisibility']`;
		this.view?.elt
			?.querySelectorAll<HTMLElement>(selector)
			.forEach((button) => {
				button.setAttribute("aria-expanded", expanded ? "true" : "false");
			});
	}

	postreconcile() {
		this._cleanupPopover?.();
		this._cleanupPopover = null;
		this._syncTriggerExpanded(Boolean(this.visible));

		if (this.visible && this._popover) {
			this.syncColumns();
			const anchor = this._resolveAnchor();
			showPopover(this._popover, anchor);
			if (anchor) {
				this._cleanupPopover = attachPopoverPositioning(anchor, this._popover);
			}
		} else if (this._popover && isPopoverOpen(this._popover)) {
			hidePopover(this._popover);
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
		popover.popover = "auto";
		this._popover = popover;

		const heading = popover.appendChild(document.createElement("div"));
		heading.className =
			"mb-2 text-xs font-semibold uppercase tracking-wide text-base-medium";
		heading.textContent = "Columns";

		const container = popover.appendChild(document.createElement("div"));
		container.dataset.role = "columns-list";
		this._list = container;
		this._renderColumns(container);

		this.disposables.listen(popover, "toggle", (event) => {
			const toggleEvent = event as ToggleEvent;
			if (toggleEvent.newState !== "closed") return;
			this._cleanupPopover?.();
			this._cleanupPopover = null;
			if (this.visible) {
				this.component.deactivateOverlay?.(this, { reconcile: true });
			}
		});

		this.disposables.listen(popover, "change", (e) => {
			if (
				!(e.target instanceof HTMLInputElement) ||
				e.target.type !== "checkbox"
			)
				return;
			this._toggleColumn(e.target.name, e.target.checked);
		});
	}

	_renderColumns(container: HTMLElement) {
		container.replaceChildren();
		const available = this.availableColumns;
		const visibleColumns = this.visibleColumns;
		const defaultColumns = available.filter((column) => !column.form_hash);
		const formGroups = new Map<
			string,
			{ name: string; columns: TableColumn[] }
		>();

		for (const column of available) {
			if (!column.form_hash) continue;
			let group = formGroups.get(column.form_hash);
			if (!group) {
				group = { name: column.form_name || "Form", columns: [] };
				formGroups.set(column.form_hash, group);
			}
			group.columns.push(column);
		}

		const appendCheckbox = (parent: HTMLElement, column: TableColumn) => {
			const checkbox = parent.appendChild(
				primitives.checkbox({
					name: column.field,
					checked: visibleColumns.includes(column.field),
					kind: this.kind,
					label: column.title,
				}),
			);
			checkbox.dataset.role = "selector";
		};

		for (const column of defaultColumns) {
			appendCheckbox(container, column);
		}

		for (const group of formGroups.values()) {
			const section = container.appendChild(document.createElement("div"));
			section.dataset.role = "column-group";
			section.className =
				"mt-1.5 flex flex-col gap-2.5 border-t border-base-light/60 pt-2.5 first:mt-0 first:border-t-0 first:pt-0";

			const title = section.appendChild(document.createElement("div"));
			title.className =
				"truncate text-[11px] font-semibold uppercase tracking-wide text-form-default";
			title.textContent = group.name;

			for (const column of group.columns) {
				appendCheckbox(section, column);
			}
		}
	}

	destroy() {
		if (this._destroyed) return;
		this._toggleGuard.reset();
		this._cleanupPopover?.();
		this._cleanupPopover = null;
		hidePopover(this._popover);
		if (this._ownsState) this.state.destroy();
		super.destroy();
	}
}
