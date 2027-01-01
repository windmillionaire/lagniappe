import { FacetsBox, SelectBox } from "../elements/combobox/index.ts";
import { wrapDateInput } from "../elements/primitives.ts";
import { STYLES } from "../generated/styles.mjs";
import { ENDPOINTS } from "../shared/endpoints.ts";
import { createIcon } from "../shared/icons.ts";
import { request } from "../shared/index.ts";
import {
	createTriggerToggleGuard,
	hidePopover,
	positionFixedPopover,
	showPopover,
} from "../shared/popover.ts";
import { QueryLifecycle } from "../shared/queryLifecycle.ts";
import type { RequestResult } from "../types/api";
import type ViewComponent from "../views/base/component.ts";
import type Core from "../views/base/core.ts";
import { Widget } from "./base/widget.ts";
import type { IndexTable } from "./tables/indexTable.ts";

interface FilterConditionOption {
	label: string;
	field: string;
	kind?: string;
	icon?: string;
	hash?: string;
	key?: string;
}

interface FilterFieldsResponse {
	form?: string;
	conditions?: FilterConditionOption[];
	options?: string;
	kind?: string;
	parent?: string;
	field?: string;
	feedback?: string;
}

export interface SavedConditionData {
	badge: string;
	definition: Record<string, unknown>;
}

interface SavedFilterItem {
	key: string;
	name?: string;
	fingerprint: string;
	url: string;
	export_url?: string;
	unavailable: boolean;
	can_edit: boolean;
	conditions: SavedConditionData[];
}

interface SavedFiltersBarResponse {
	filters?: SavedFilterItem[];
}

interface SavedFilterBarCreateResponse {
	filter?: SavedFilterItem;
	fingerprint?: string | null;
}

interface SavedFilterBarDeleteResponse {
	fingerprint?: string | null;
}

interface ActiveChip {
	id: string;
	definition: string;
	formKey?: string;
	isFormRoot?: boolean;
	element: HTMLElement;
}

interface ActiveFormContext {
	key: string;
	hash: string;
	label: string;
	conditions: FilterConditionOption[];
}

type FilterBarView = Pick<Core, "successfulResponse" | "components" | "elt">;

interface FilterBarSettings {
	target: HTMLElement;
	component: ViewComponent;
	view: FilterBarView;
	key: string;
	kind?: string;
	conditions?: FilterConditionOption[];
}

let chipSeq = 0;

function parseHtmlElement(markup: string): HTMLElement | null {
	const template = document.createElement("template");
	template.innerHTML = markup.trim();
	return template.content.firstElementChild as HTMLElement | null;
}

function canonicalJsonValue(value: unknown): unknown {
	if (Array.isArray(value)) {
		return value.map(canonicalJsonValue);
	}
	if (value && typeof value === "object") {
		const sorted: Record<string, unknown> = {};
		for (const key of Object.keys(value).sort()) {
			sorted[key] = canonicalJsonValue((value as Record<string, unknown>)[key]);
		}
		return sorted;
	}
	return value;
}

function contractSignature(conditions: unknown[]): string {
	const normalized = conditions
		.map((condition) => JSON.stringify(canonicalJsonValue(condition)))
		.sort();
	return JSON.stringify(normalized);
}

export class FilterBar extends Widget<ViewComponent, FilterBarView> {
	declare target: HTMLElement;
	declare key: string;
	declare refreshScope: "collection";
	declare conditions: FilterConditionOption[];
	declare endpoints: ReturnType<typeof ENDPOINTS.Filters>;

	declare savedAnchor: HTMLElement;
	declare savedTrigger: HTMLButtonElement;
	declare savedPopover: HTMLElement;
	declare addAnchor: HTMLElement;
	declare addTrigger: HTMLButtonElement;
	declare addPopover: HTMLElement;
	declare chipsContainer: HTMLElement;
	declare barActions: HTMLElement;
	declare matchStatus: HTMLElement;
	declare exportLink: HTMLAnchorElement | null;
	declare saveButton: HTMLButtonElement | null;
	declare savePopover: HTMLElement | null;
	declare clearButton: HTMLButtonElement;

	declare _chips: ActiveChip[];
	declare _activeForm: ActiveFormContext | null;
	declare _activeSavedKey: string | null;
	declare _savedFilters: SavedFilterItem[] | null;
	declare _savedLoadError: string | null;
	declare _savedContracts: Set<string>;
	declare _savingContracts: Set<string>;
	declare _saveButtonLabel: string;
	declare _savedLoading: boolean;
	declare _openPopover: "saved" | "add" | "save" | null;
	declare _optionSelect: FacetsBox | SelectBox | null;
	declare _runLifecycle: QueryLifecycle;
	declare _conditionLifecycle: QueryLifecycle;
	declare _refreshContract: string | null;
	declare _cleanupPopover: (() => void) | null;
	declare _savedToggleGuard: ReturnType<typeof createTriggerToggleGuard>;
	declare _addToggleGuard: ReturnType<typeof createTriggerToggleGuard>;
	declare _saveToggleGuard: ReturnType<typeof createTriggerToggleGuard> | null;
	declare _onRangeInput: (event: Event) => void;

	constructor(attributes: FilterBarSettings) {
		super(attributes as unknown as Record<string, unknown>);
		this.refreshScope = "collection";
		this.conditions = this.conditions ?? [];
		this.endpoints = ENDPOINTS.Filters({ key: this.key });

		const requireEl = <T extends HTMLElement>(role: string): T => {
			const el = this.target.querySelector<T>(`[data-role='${role}']`);
			if (!el) throw new Error(`FilterBar is missing [data-role='${role}']`);
			return el;
		};

		this.savedAnchor = requireEl("saved-anchor");
		this.savedTrigger = requireEl("saved-trigger");
		this.savedPopover = requireEl("saved-popover");
		this.addAnchor = requireEl("add-anchor");
		this.addTrigger = requireEl("add-trigger");
		this.addPopover = requireEl("add-popover");
		this.chipsContainer = requireEl("chips");
		this.barActions = requireEl("bar-actions");
		this.matchStatus = requireEl("match-status");
		this.exportLink = this.target.querySelector<HTMLAnchorElement>(
			"[data-role='export-filtered-csv']",
		);
		this.saveButton = this.target.querySelector<HTMLButtonElement>(
			"[data-role='save-filter']",
		);
		this.savePopover = this.target.querySelector<HTMLElement>(
			"[data-role='save-popover']",
		);
		this.clearButton = requireEl("clear-filters");

		this._chips = [];
		this._activeForm = null;
		this._activeSavedKey = null;
		this._savedFilters = null;
		this._savedLoadError = null;
		this._savedContracts = new Set();
		this._savingContracts = new Set();
		this._saveButtonLabel =
			this.saveButton?.textContent?.trim() || "Save filter";
		this._savedLoading = false;
		this._openPopover = null;
		this._optionSelect = null;
		this._runLifecycle = new QueryLifecycle();
		this._conditionLifecycle = new QueryLifecycle();
		this._refreshContract = null;
		this._cleanupPopover = null;
		this.savedPopover.popover = "auto";
		this.addPopover.popover = "auto";
		if (this.savePopover) {
			this.savePopover.popover = "auto";
			this._saveToggleGuard = createTriggerToggleGuard(
				() => this.savePopover as HTMLElement,
			);
		} else {
			this._saveToggleGuard = null;
		}
		this._savedToggleGuard = createTriggerToggleGuard(() => this.savedPopover);
		this._addToggleGuard = createTriggerToggleGuard(() => this.addPopover);
		this._onRangeInput = this._handleRangeInput.bind(this);
	}

	init() {
		this.disposables.listen(this.savedTrigger, "pointerdown", () => {
			this._savedToggleGuard.onPointerDown();
		});
		this.disposables.listen(this.savedTrigger, "click", (e) => {
			e.preventDefault();
			e.stopPropagation();
			if (this._savedToggleGuard.shouldSuppressOpen()) return;
			void this.toggleSavedPopover();
		});
		this.disposables.listen(this.addTrigger, "pointerdown", () => {
			this._addToggleGuard.onPointerDown();
		});
		this.disposables.listen(this.addTrigger, "click", (e) => {
			e.preventDefault();
			e.stopPropagation();
			if (this._addToggleGuard.shouldSuppressOpen()) return;
			this.toggleAddPopover();
		});
		this.disposables.listen(this.clearButton, "click", (e) => {
			e.preventDefault();
			e.stopPropagation();
			void this.clearAll();
		});
		if (this.saveButton && this.savePopover) {
			this.disposables.listen(this.saveButton, "pointerdown", () => {
				this._saveToggleGuard?.onPointerDown();
			});
			this.disposables.listen(this.saveButton, "click", (e) => {
				e.preventDefault();
				e.stopPropagation();
				if (this._saveToggleGuard?.shouldSuppressOpen()) return;
				this.toggleSavePopover();
			});
			this.disposables.listen(this.savePopover, "toggle", (event) => {
				if ((event as ToggleEvent).newState !== "closed") return;
				this._syncPopoverClosed("save");
			});
		} else {
			this.disposables.listen(this.saveButton, "click", (e) => {
				e.preventDefault();
				e.stopPropagation();
				void this.saveCurrentFilter();
			});
		}

		this.disposables.listen(this.savedPopover, "toggle", (event) => {
			if ((event as ToggleEvent).newState !== "closed") return;
			this._syncPopoverClosed("saved");
		});
		this.disposables.listen(this.addPopover, "toggle", (event) => {
			if ((event as ToggleEvent).newState !== "closed") return;
			this._syncPopoverClosed("add");
		});
	}

	_indexTable(): IndexTable | null {
		const tableId = this.target.dataset.tableTarget || "table";
		const tableComp =
			this.view.components[tableId] ?? this.view.components.table;
		const widget = tableComp?.widgets?.IndexTable as IndexTable | undefined;
		return widget || null;
	}

	_clampPopover(popover: HTMLElement) {
		this._cleanupPopover?.();
		this._cleanupPopover = null;
		const isSave = popover === this.savePopover;
		const anchor =
			popover === this.savedPopover
				? this.savedTrigger
				: isSave && this.saveButton
					? this.saveButton
					: this.addTrigger;
		this._cleanupPopover = positionFixedPopover(anchor, popover, {
			placement: isSave ? "bottom-end" : "bottom-start",
			gap: 6,
			viewportPadding: 12,
		});
	}

	_syncPopoverClosed(kind: "saved" | "add" | "save") {
		if (kind === "saved") {
			this.savedPopover.dataset.visible = "false";
			this.savedTrigger.setAttribute("aria-expanded", "false");
		} else if (kind === "save") {
			if (this.savePopover) this.savePopover.dataset.visible = "false";
			this.saveButton?.setAttribute("aria-expanded", "false");
		} else {
			this._conditionLifecycle.invalidate();
			this._cleanupOptionSelect();
			this.addPopover.dataset.visible = "false";
			this.addTrigger.setAttribute("aria-expanded", "false");
		}
		if (this._openPopover === kind) {
			this._cleanupPopover?.();
			this._cleanupPopover = null;
			this._openPopover = null;
		}
	}

	closePopovers() {
		this._conditionLifecycle.invalidate();
		this._cleanupPopover?.();
		this._cleanupPopover = null;
		this._cleanupOptionSelect();
		if (this._openPopover === "saved") {
			hidePopover(this.savedPopover);
			this.savedPopover.dataset.visible = "false";
			this.savedTrigger.setAttribute("aria-expanded", "false");
		}
		if (this._openPopover === "add") {
			hidePopover(this.addPopover);
			this.addPopover.dataset.visible = "false";
			this.addTrigger.setAttribute("aria-expanded", "false");
		}
		if (this._openPopover === "save" && this.savePopover) {
			hidePopover(this.savePopover);
			this.savePopover.dataset.visible = "false";
			this.saveButton?.setAttribute("aria-expanded", "false");
		}
		this._openPopover = null;
	}

	toggleSavePopover() {
		if (!this.savePopover || !this.saveButton || !this._chips.length) return;
		if (this._openPopover === "save") {
			this.closePopovers();
			return;
		}
		this.closePopovers();
		this._openPopover = "save";
		this.savePopover.dataset.visible = "true";
		showPopover(this.savePopover, this.saveButton);
		this.saveButton.setAttribute("aria-expanded", "true");
		this._renderSaveForm();
		this._clampPopover(this.savePopover);
	}

	_renderSaveForm() {
		if (!this.savePopover) return;
		const form = document.createElement("form");
		form.className = "flex flex-col gap-2.5";

		const label = document.createElement("label");
		label.className =
			"flex flex-col gap-1 text-xs font-semibold text-base-dark";
		label.textContent = "Save filter";

		const input = document.createElement("input");
		input.type = "text";
		input.name = "name";
		input.maxLength = 120;
		input.autocomplete = "off";
		input.setAttribute("data-1p-ignore", "");
		input.placeholder = "Filter name (optional)";
		input.setAttribute("aria-label", "Filter name");
		input.className = STYLES.filterBar.searchInput;
		label.appendChild(input);

		const actions = document.createElement("div");
		actions.className = "flex items-center justify-end gap-2";

		const cancelBtn = document.createElement("button");
		cancelBtn.type = "button";
		cancelBtn.className = STYLES.filterBar.clearButton;
		const cancelLabel = document.createElement("span");
		cancelLabel.textContent = "Cancel";
		cancelBtn.appendChild(cancelLabel);
		cancelBtn.addEventListener("click", (e) => {
			e.preventDefault();
			e.stopPropagation();
			this.closePopovers();
			this.saveButton?.focus();
		});

		const submitBtn = document.createElement("button");
		submitBtn.type = "submit";
		submitBtn.dataset.kind = this.kind || "default";
		submitBtn.className = STYLES.filterBar.saveButton;
		const submitLabel = document.createElement("span");
		submitLabel.textContent = "Save";
		submitBtn.appendChild(submitLabel);

		actions.append(cancelBtn, submitBtn);
		form.append(label, actions);

		form.addEventListener("keydown", (e) => {
			if (e.key === "Escape") {
				e.preventDefault();
				e.stopPropagation();
				this.closePopovers();
				this.saveButton?.focus();
			}
		});
		form.addEventListener("submit", (e) => {
			e.preventDefault();
			e.stopPropagation();
			const name = input.value.trim();
			this.closePopovers();
			void this.saveCurrentFilter(name);
		});

		this.savePopover.replaceChildren(form);
		input.focus();
	}

	async toggleSavedPopover() {
		if (this._openPopover === "saved") {
			this.closePopovers();
			return;
		}
		this.closePopovers();
		this._openPopover = "saved";
		this.savedPopover.dataset.visible = "true";
		showPopover(this.savedPopover, this.savedTrigger);
		this.savedTrigger.setAttribute("aria-expanded", "true");

		if (this._savedFilters === null && !this._savedLoading) {
			this._savedLoading = true;
			this._savedLoadError = null;
			this.savedPopover.replaceChildren(this._emptyNode("Loading…"));
			this._clampPopover(this.savedPopover);
			try {
				const response = await request.get<SavedFiltersBarResponse>(
					this.endpoints.get,
					{ format: "bar" },
				);
				if (response?.ok && Array.isArray(response.filters)) {
					this._savedFilters = response.filters;
					this._rebuildSavedContracts();
					this._syncBarActions();
				} else {
					this._savedLoadError =
						response?.error || "Could not load saved filters";
				}
			} catch {
				this._savedLoadError = "Could not load saved filters";
			} finally {
				this._savedLoading = false;
			}
		}

		if (this._openPopover === "saved") {
			this._renderSavedList();
			this._clampPopover(this.savedPopover);
		}
	}

	_renderSavedList() {
		if (this._savedLoading && this._savedFilters === null) {
			this.savedPopover.replaceChildren(this._emptyNode("Loading…"));
			return;
		}
		if (this._savedFilters === null) {
			this.savedPopover.replaceChildren(
				this._emptyNode(this._savedLoadError || "Could not load saved filters"),
			);
			return;
		}
		const items = this._savedFilters;
		if (!items.length) {
			this.savedPopover.replaceChildren(
				this._emptyNode("No saved filters yet"),
			);
			return;
		}

		const fragment = document.createDocumentFragment();
		for (const item of items) {
			const row = document.createElement("div");
			row.className = STYLES.filterBar.savedRow;
			row.dataset.filterKey = item.key;

			const actions = document.createElement("div");
			actions.className = "flex shrink-0 items-center gap-0.5";

			if (!item.unavailable && this.target.dataset.canAskAi === "true") {
				const askBtn = document.createElement("button");
				askBtn.type = "button";
				askBtn.dataset.role = "saved-ask-ai";
				askBtn.dataset.kind = "default";
				askBtn.dataset.askAiScopeKey = item.key;
				askBtn.dataset.askAiScopeKind = "filter";
				askBtn.dataset.askAiScopeName = item.name || "Saved filter";
				askBtn.dataset.askAiRoute =
					this.target.dataset.askAiRoute || "/tools/ai";
				askBtn.dataset.askAiCanCreate =
					this.target.dataset.askAiCanCreate || "false";
				askBtn.dataset.askAiCanAuto =
					this.target.dataset.askAiCanAuto || "false";
				askBtn.dataset.askAiAutoDefault =
					this.target.dataset.askAiAutoDefault || "false";
				askBtn.className = STYLES.filterBar.savedDelete;
				askBtn.setAttribute("aria-label", "Ask AI about this saved filter");
				askBtn.title = "Ask AI";
				askBtn.appendChild(createIcon("generate", "icon-sm"));
				actions.appendChild(askBtn);
			}

			if (!item.unavailable && item.export_url) {
				const exportAnchor = document.createElement("a");
				exportAnchor.href = item.export_url;
				exportAnchor.download = "";
				exportAnchor.dataset.role = "saved-export";
				exportAnchor.dataset.kind = "file";
				exportAnchor.className = STYLES.filterBar.savedDelete;
				exportAnchor.setAttribute("aria-label", "Export saved filter as CSV");
				exportAnchor.title = "Export CSV";
				exportAnchor.appendChild(createIcon("download", "icon-sm"));
				exportAnchor.addEventListener("click", (e) => {
					e.stopPropagation();
				});
				actions.appendChild(exportAnchor);
			}

			if (item.can_edit) {
				const renameBtn = document.createElement("button");
				renameBtn.type = "button";
				renameBtn.dataset.role = "saved-rename";
				renameBtn.dataset.kind = this.kind || "default";
				renameBtn.className = STYLES.filterBar.savedDelete;
				renameBtn.setAttribute("aria-label", "Rename saved filter");
				renameBtn.title = "Rename saved filter";
				renameBtn.appendChild(createIcon("edit", "icon-sm"));
				renameBtn.addEventListener("click", (e) => {
					e.preventDefault();
					e.stopPropagation();
					this._startRenameSavedFilter(item, row);
				});
				actions.appendChild(renameBtn);

				const delBtn = document.createElement("button");
				delBtn.type = "button";
				delBtn.dataset.role = "saved-delete";
				delBtn.dataset.kind = "delete";
				delBtn.dataset.active = "false";
				delBtn.className = STYLES.filterBar.savedDelete;
				delBtn.setAttribute("aria-label", "Delete saved filter");
				delBtn.title = "Delete saved filter";
				delBtn.append(
					createIcon("trash.active", STYLES.toggle.icon.active),
					createIcon("trash.inactive", STYLES.toggle.icon.inactive),
				);
				delBtn.addEventListener("click", (e) => {
					e.preventDefault();
					e.stopPropagation();
					void this._deleteSavedFilter(item, delBtn);
				});
				actions.appendChild(delBtn);
			}

			const hasActions = actions.childElementCount > 0;
			const onApply = (e: MouseEvent) => {
				e.preventDefault();
				e.stopPropagation();
				this._applySavedFilter(item);
			};

			if (item.unavailable) {
				const header = document.createElement("div");
				header.className = "flex items-center justify-between gap-2";
				const span = document.createElement("span");
				span.className = `${STYLES.filterBar.empty} min-w-0 flex-1 px-0 py-0`;
				span.textContent = item.name
					? `${item.name} (Unavailable)`
					: "Unavailable saved filter";
				header.appendChild(span);
				if (hasActions) header.appendChild(actions);
				row.appendChild(header);
			} else {
				const applyBtn = document.createElement("button");
				applyBtn.type = "button";
				applyBtn.className = STYLES.filterBar.savedApply;
				for (const cond of item.conditions) {
					const badgeEl = parseHtmlElement(cond.badge);
					if (badgeEl) applyBtn.appendChild(badgeEl);
				}
				applyBtn.addEventListener("click", onApply);

				if (item.name) {
					const header = document.createElement("div");
					header.className = "flex items-center justify-between gap-2";
					const titleBtn = document.createElement("button");
					titleBtn.type = "button";
					titleBtn.className =
						"min-w-0 flex-1 cursor-pointer truncate text-left text-sm font-semibold text-base-dark";
					const nameEl = document.createElement("span");
					nameEl.dataset.role = "saved-name";
					nameEl.textContent = item.name;
					titleBtn.appendChild(nameEl);
					titleBtn.addEventListener("click", onApply);
					header.appendChild(titleBtn);
					if (hasActions) header.appendChild(actions);
					row.append(header, applyBtn);
				} else {
					const body = document.createElement("div");
					body.className = "flex items-start justify-between gap-2";
					body.appendChild(applyBtn);
					if (hasActions) body.appendChild(actions);
					row.appendChild(body);
				}
			}

			fragment.appendChild(row);
		}
		this.savedPopover.replaceChildren(fragment);
	}

	_startRenameSavedFilter(item: SavedFilterItem, row: HTMLElement) {
		const form = document.createElement("form");
		form.className = "flex w-full flex-col gap-1.5";
		form.dataset.role = "saved-rename-form";

		const controls = document.createElement("div");
		controls.className = "flex items-center gap-1";

		const input = document.createElement("input");
		input.type = "text";
		input.name = "name";
		input.value = item.name || "";
		input.maxLength = 120;
		input.autocomplete = "off";
		input.setAttribute("data-1p-ignore", "");
		input.placeholder = "Filter name (optional)";
		input.setAttribute("aria-label", "Rename saved filter");
		input.className = `${STYLES.filterBar.searchInput} min-w-0 flex-1`;

		const saveBtn = document.createElement("button");
		saveBtn.type = "submit";
		saveBtn.dataset.kind = this.kind || "default";
		saveBtn.className = STYLES.filterBar.savedDelete;
		saveBtn.setAttribute("aria-label", "Save filter name");
		saveBtn.title = "Save";
		saveBtn.appendChild(createIcon("check", "icon-sm"));

		const cancelBtn = document.createElement("button");
		cancelBtn.type = "button";
		cancelBtn.className = STYLES.filterBar.savedDelete;
		cancelBtn.setAttribute("aria-label", "Cancel rename");
		cancelBtn.title = "Cancel";
		cancelBtn.appendChild(createIcon("x", "icon-sm"));

		controls.append(input, saveBtn, cancelBtn);
		form.appendChild(controls);

		let busy = false;
		const cancel = () => {
			this._renderSavedList();
			this._clampPopover(this.savedPopover);
		};
		cancelBtn.addEventListener("click", (e) => {
			e.preventDefault();
			e.stopPropagation();
			cancel();
		});
		input.addEventListener("keydown", (e) => {
			if (e.key === "Escape") {
				e.preventDefault();
				e.stopPropagation();
				cancel();
			}
		});
		form.addEventListener("submit", async (e) => {
			e.preventDefault();
			e.stopPropagation();
			if (busy) return;
			busy = true;
			input.disabled = true;
			saveBtn.disabled = true;
			cancelBtn.disabled = true;
			form.querySelector("[data-role='popover-error']")?.remove();
			const response = await request.patch<SavedFilterBarCreateResponse>(
				`/filters/${item.key}/rename`,
				{ name: input.value.trim() },
				{ replaceErrorPage: false },
			);
			if (this._destroyed) return;
			if (response?.ok && response.filter) {
				if (response.fingerprint) {
					this.view.elt.dataset.fingerprint = response.fingerprint;
				}
				this._savedFilters = (this._savedFilters ?? []).map((entry) =>
					entry.key === item.key ? (response.filter as SavedFilterItem) : entry,
				);
				this._rebuildSavedContracts();
				this._renderSavedList();
				this._clampPopover(this.savedPopover);
				return;
			}
			busy = false;
			input.disabled = false;
			saveBtn.disabled = false;
			cancelBtn.disabled = false;
			this._showPopoverError(
				response?.error || "Could not rename saved filter",
				form,
			);
			input.focus();
		});

		row.replaceChildren(form);
		input.focus();
		input.select();
	}

	_applySavedFilter(item: SavedFilterItem) {
		this._savedContracts.add(
			contractSignature(item.conditions.map((cond) => cond.definition)),
		);
		void this.applyConditions(item.conditions, { savedKey: item.key });
	}

	async applyConditions(
		conditions: SavedConditionData[],
		options: { savedKey?: string | null } = {},
	) {
		this._resetChipsState();
		this._activeSavedKey = options.savedKey ?? null;
		let activeFormMeta: {
			key: string;
			hash: string;
			label: string;
		} | null = null;
		for (const cond of conditions) {
			const def = cond.definition as {
				field?: string;
				source_id?: string;
				values?: unknown[];
			};
			if (def?.field === "form" && typeof def.values?.[0] === "string") {
				const formHash = def.values[0];
				const match = this.conditions.find(
					(c) => c.hash === formHash && c.key && c.field !== "model",
				);
				if (match?.key) {
					activeFormMeta = {
						key: match.key,
						hash: formHash,
						label: match.label,
					};
				}
			}
		}
		if (activeFormMeta) {
			this._activeForm = {
				...activeFormMeta,
				conditions: [],
			};
		}
		for (const cond of conditions) {
			const badgeEl = parseHtmlElement(cond.badge);
			if (!badgeEl) continue;
			const def = cond.definition as {
				field?: string;
				source_id?: string;
				values?: unknown[];
			};
			const isFormRoot =
				Boolean(activeFormMeta) &&
				def?.field === "form" &&
				def.values?.[0] === activeFormMeta?.hash;
			const isFormChild =
				Boolean(activeFormMeta) && def?.source_id === activeFormMeta?.hash;
			this._appendChip(
				badgeEl,
				JSON.stringify(cond.definition),
				activeFormMeta && (isFormRoot || isFormChild)
					? { formKey: activeFormMeta.key, isFormRoot, preserveSavedKey: true }
					: { preserveSavedKey: true },
			);
		}
		this.closePopovers();
		await this._runFilter();
	}

	async _deleteSavedFilter(item: SavedFilterItem, button: HTMLButtonElement) {
		button.disabled = true;
		const response = await request.delete<SavedFilterBarDeleteResponse>(
			`/filters/${item.key}/delete?format=bar`,
		);
		if (response?.ok) {
			if (response.fingerprint) {
				this.view.elt.dataset.fingerprint = response.fingerprint;
			}
			this._savedFilters = (this._savedFilters ?? []).filter(
				(entry) => entry.key !== item.key,
			);
			if (this._activeSavedKey === item.key) {
				this._activeSavedKey = null;
				this._syncUrl();
			}
			this._rebuildSavedContracts();
			this._syncBarActions();
			this._renderSavedList();
		} else {
			button.disabled = false;
		}
	}

	openAddPopover() {
		if (this._openPopover === "add") return;
		this.closePopovers();
		this._openPopover = "add";
		this.addPopover.dataset.visible = "true";
		showPopover(this.addPopover, this.addTrigger);
		this.addTrigger.setAttribute("aria-expanded", "true");
		this._renderFieldPicker();
		this._clampPopover(this.addPopover);
		if (this._activeForm && !this._activeForm.conditions.length) {
			void this._hydrateActiveFormConditions(this._activeForm);
		}
	}

	async _hydrateActiveFormConditions(activeForm: {
		key: string;
		hash: string;
		label: string;
		conditions: FilterConditionOption[];
	}) {
		const params = new URLSearchParams();
		params.append("parent", this.key);
		params.append("field", "form");
		params.append("form_value", activeForm.hash);
		params.append("form_key", activeForm.key);
		const response = await request.get<FilterFieldsResponse>(
			this.endpoints.condition,
			params,
		);
		if (
			this._activeForm?.key !== activeForm.key ||
			!response?.conditions?.length
		) {
			return;
		}
		activeForm.conditions = response.conditions;
		if (this._openPopover === "add") {
			this._renderFieldPicker();
			this._clampPopover(this.addPopover);
		}
	}

	toggleAddPopover() {
		if (this._openPopover === "add") {
			this.closePopovers();
			return;
		}
		this.openAddPopover();
	}

	_renderFieldPicker(focusFormOnly = false) {
		this._cleanupOptionSelect();
		this.addPopover.replaceChildren();

		if (focusFormOnly && this._activeForm) {
			const header = document.createElement("div");
			header.className = STYLES.filterBar.stepHeader;
			const backBtn = document.createElement("button");
			backBtn.type = "button";
			backBtn.className = STYLES.filterBar.backButton;
			backBtn.appendChild(createIcon("back", "icon-xs"));
			backBtn.append("All fields");
			backBtn.addEventListener("click", (e) => {
				e.preventDefault();
				e.stopPropagation();
				this._conditionLifecycle.invalidate();
				this._renderFieldPicker(false);
				this._clampPopover(this.addPopover);
			});
			const title = document.createElement("span");
			title.className = "truncate text-xs font-semibold text-form-default";
			title.textContent = `${this._activeForm.label} fields`;
			header.append(backBtn, title);
			this.addPopover.appendChild(header);
		}

		const search = document.createElement("input");
		search.type = "text";
		search.placeholder = focusFormOnly
			? `Filter ${this._activeForm?.label || "form"} fields…`
			: "Search fields…";
		search.autocomplete = "off";
		search.setAttribute("data-1p-ignore", "");
		search.setAttribute("aria-label", "Search filter fields");
		search.className = STYLES.filterBar.searchInput;
		this.addPopover.appendChild(search);

		const list = document.createElement("div");
		list.className = STYLES.filterBar.fieldList;
		this.addPopover.appendChild(list);

		const coreFields = this.conditions.filter((c) => !c.hash);
		const modelTaskOptions = this.conditions.filter((c) =>
			Boolean(c.hash && c.key && c.field === "model"),
		);
		const formOptions = this.conditions.filter((c) =>
			Boolean(c.hash && c.key && c.field !== "model"),
		);

		const renderList = (query: string): HTMLButtonElement | null => {
			const needle = query.trim().toLowerCase();
			list.replaceChildren();
			let firstButton: HTMLButtonElement | null = null;

			const appendGroup = (
				heading: string | null,
				items: FilterConditionOption[],
				parentKey: string,
			) => {
				const filtered = needle
					? items.filter((item) => item.label.toLowerCase().includes(needle))
					: items;
				if (!filtered.length) return;
				if (heading) {
					const label = document.createElement("div");
					label.className = STYLES.filterBar.sectionHeading;
					label.textContent = heading;
					list.appendChild(label);
				}
				for (const item of filtered) {
					const btn = document.createElement("button");
					btn.type = "button";
					btn.className = STYLES.filterBar.fieldOption;
					if (item.kind) btn.dataset.kind = item.kind;
					const iconName = item.icon || item.kind || "filter.active";
					btn.appendChild(createIcon(iconName, STYLES.filterBar.icon));
					const text = document.createElement("span");
					text.className = "truncate";
					text.textContent = item.label;
					btn.appendChild(text);
					btn.addEventListener("click", (e) => {
						e.preventDefault();
						e.stopPropagation();
						void this._selectField(item, parentKey);
					});
					if (!firstButton) firstButton = btn;
					list.appendChild(btn);
				}
			};

			if (focusFormOnly && this._activeForm) {
				appendGroup(null, this._activeForm.conditions, this._activeForm.key);
			} else {
				if (this._activeForm?.conditions.length) {
					appendGroup(
						`${this._activeForm.label} fields`,
						this._activeForm.conditions,
						this._activeForm.key,
					);
				}
				appendGroup(
					modelTaskOptions.length || formOptions.length || this._activeForm
						? "Fields"
						: null,
					coreFields,
					this.key,
				);
				if (modelTaskOptions.length) {
					appendGroup("Model Tasks", modelTaskOptions, this.key);
				}
				if (formOptions.length) {
					appendGroup("Forms", formOptions, this.key);
				}
			}

			if (!list.childElementCount) {
				list.appendChild(this._emptyNode("No matching fields"));
			}
			return firstButton;
		};

		let firstVisible = renderList("");
		search.addEventListener("input", () => {
			firstVisible = renderList(search.value);
		});
		search.addEventListener("keydown", (e) => {
			if (e.key === "Enter" && firstVisible) {
				if (e.isComposing || e.keyCode === 229) return;
				e.preventDefault();
				firstVisible.click();
			}
		});
		search.focus({ preventScroll: true });
	}

	async _selectField(option: FilterConditionOption, parentKey: string) {
		const token = this._conditionLifecycle.begin(
			`${parentKey}:${option.field}:${option.key ?? ""}`,
		);
		if (!token) return;
		const params = new URLSearchParams();
		params.append("parent", parentKey);
		params.append("field", option.field);
		if (option.hash && option.key) {
			params.append(`${option.field}_value`, option.hash);
			params.append(`${option.field}_key`, option.key);
		}

		this.addPopover.replaceChildren(this._emptyNode("Loading…"));
		const response = await request.get<FilterFieldsResponse>(
			this.endpoints.condition,
			params,
			token.signal ? { signal: token.signal } : {},
		);
		if (
			!this._conditionLifecycle.isCurrent(token) ||
			this._openPopover !== "add" ||
			!response
		) {
			return;
		}

		if (response.error) {
			this._renderFieldPicker();
			this._showPopoverError(response.error);
			return;
		}

		if (response.form && response.html) {
			const definitionInput = response.html.querySelector<HTMLInputElement>(
				'input[name="definition"]',
			);
			const badgeEl = response.html.querySelector<HTMLElement>(".lp-badge");
			this._activeForm = {
				key: response.form,
				hash: option.hash || "",
				label: option.label,
				conditions: response.conditions || [],
			};
			if (badgeEl && definitionInput) {
				this._appendChip(badgeEl, definitionInput.value, {
					formKey: response.form,
					isFormRoot: true,
				});
				void this._runFilter();
			}
			if (this._activeForm.conditions.length) {
				this._renderFieldPicker(true);
				this._clampPopover(this.addPopover);
			} else {
				this.closePopovers();
			}
			return;
		}

		if (response.html) {
			const definitionInput = response.html.querySelector<HTMLInputElement>(
				'input[name="definition"]',
			);
			const badgeEl = response.html.querySelector<HTMLElement>(".lp-badge");
			if (badgeEl && definitionInput) {
				this._appendChip(badgeEl, definitionInput.value);
				this.closePopovers();
				void this._runFilter();
			} else {
				this.closePopovers();
			}
			return;
		}

		if (response.options) {
			this._renderConditionStep(response, option.label);
			this._clampPopover(this.addPopover);
		}
	}

	_renderConditionStep(
		response: RequestResult<FilterFieldsResponse>,
		fallbackLabel: string,
	) {
		this._cleanupOptionSelect();
		this.addPopover.replaceChildren();

		const header = document.createElement("div");
		header.className = STYLES.filterBar.stepHeader;

		const backBtn = document.createElement("button");
		backBtn.type = "button";
		backBtn.className = STYLES.filterBar.backButton;
		backBtn.appendChild(createIcon("back", "icon-xs"));
		backBtn.append("Fields");
		backBtn.addEventListener("click", (e) => {
			e.preventDefault();
			e.stopPropagation();
			this._conditionLifecycle.invalidate();
			this._renderFieldPicker();
			this._clampPopover(this.addPopover);
		});

		const title = document.createElement("span");
		title.className = "truncate text-sm font-semibold text-base-dark";
		title.textContent = fallbackLabel;
		header.append(backBtn, title);

		const form = document.createElement("form");
		form.className = STYLES.filterBar.stepBody;
		form.dataset.kind = response.kind || this.kind || "default";
		form.dataset.parent = response.parent || this.key;
		form.dataset.field = response.field || "";
		form.innerHTML = response.options || "";

		// Use the server-rendered field label in the compact step header, avoiding a duplicate h3.
		const heading = form.querySelector("h3");
		if (heading) {
			const label = heading.textContent?.trim();
			if (label) title.textContent = label;
			const fieldType = heading.dataset.fieldType;
			if (fieldType) form.dataset.fieldType = fieldType;
			heading.remove();
		}
		form.dataset.fieldLabel = title.textContent?.trim() || fallbackLabel;

		if (
			form.dataset.fieldType === "timestamp" ||
			form.dataset.fieldType === "number"
		) {
			form.addEventListener("input", this._onRangeInput);
		}

		// Upgrade date inputs inside filter popovers with Lagniappe's custom DatePicker.
		form
			.querySelectorAll<HTMLInputElement>('input[type="date"]')
			.forEach((dateInput) => {
				if (dateInput.closest("[data-role='date-input-wrap']")) return;
				const parent = dateInput.parentNode;
				const next = dateInput.nextSibling;
				const wrapped = wrapDateInput(dateInput);
				parent?.insertBefore(wrapped, next);
			});

		const select = form.querySelector<HTMLElement>("[lp-select]");
		if (select) {
			const isFacet = Boolean(select.querySelector("[data-index]"));
			this._optionSelect = isFacet
				? new FacetsBox(select)
				: new SelectBox(select);
			this._optionSelect.init();
		}

		const submitBtn = form.querySelector<HTMLButtonElement>(
			"button[data-role='add-filter']",
		);
		if (submitBtn) {
			submitBtn.type = "submit";
			submitBtn.textContent = "Apply";
		}

		form.addEventListener("submit", (e) => {
			e.preventDefault();
			e.stopPropagation();
			void this._submitCondition(form, submitBtn);
		});

		this.addPopover.append(header, form);

		const firstInput = form.querySelector<HTMLElement>(
			"input:not([type='hidden']):not([type='radio']), select",
		);
		firstInput?.focus({ preventScroll: true });
	}

	_handleRangeInput(event: Event) {
		const target = event.target;
		if (!(target instanceof HTMLInputElement) || !target.closest("fieldset")) {
			return;
		}
		const form = target.closest("form");
		if (!form) return;
		const single = form.querySelector<HTMLElement>("[data-role='single']");
		const range = form.querySelector<HTMLElement>("[data-role='range']");
		if (!single || !range) return;
		if (target.value === "BETWEEN") {
			single.dataset.visible = "false";
			range.dataset.visible = "true";
		} else {
			single.dataset.visible = "true";
			range.dataset.visible = "false";
		}
	}

	_validateConditionForm(form: HTMLFormElement, raw: FormData): string | null {
		const label = form.dataset.fieldLabel || form.dataset.field || "this field";
		const range = form.querySelector<HTMLElement>("[data-role='range']");
		const isRange = range?.dataset.visible === "true";

		if (isRange && range) {
			const fromInput = range.querySelector<HTMLInputElement>(
				"input[name$='_value_from']",
			);
			const toInput = range.querySelector<HTMLInputElement>(
				"input[name$='_value_to']",
			);
			const fromVal = fromInput?.value.trim() ?? "";
			const toVal = toInput?.value.trim() ?? "";
			if (!fromVal || !toVal) {
				return `Please provide a value for ${label}.`;
			}
			if (fromInput?.type === "number" && Number(fromVal) > Number(toVal)) {
				return `Please provide a valid range for ${label}.`;
			}
			if (fromInput?.type === "date" && fromVal > toVal) {
				return `Please provide a valid range for ${label}.`;
			}
			return null;
		}

		const valueEntries = Array.from(raw.entries()).filter(([key]) =>
			key.endsWith("_value"),
		);
		if (
			valueEntries.length === 0 ||
			valueEntries.every(([, val]) => String(val).trim() === "")
		) {
			return `Please provide a value for ${label}.`;
		}
		return null;
	}

	async _submitCondition(
		form: HTMLFormElement,
		submitBtn: HTMLButtonElement | null,
	) {
		form.querySelector("[data-role='popover-error']")?.remove();

		const raw = new FormData(form);
		const validationError = this._validateConditionForm(form, raw);
		if (validationError) {
			this._showPopoverError(validationError, form);
			const focusTarget = form.querySelector<HTMLElement>(
				"[data-role='range'][data-visible='true'] input, input:not([type='hidden']):not([type='radio']), select",
			);
			focusTarget?.focus({ preventScroll: true });
			return;
		}

		const token = this._conditionLifecycle.begin(
			`submit:${form.dataset.parent || this.key}:${form.dataset.field || ""}`,
		);
		if (!token) return;
		if (submitBtn) submitBtn.disabled = true;

		const params = new URLSearchParams();
		for (const [key, value] of raw.entries()) {
			params.append(key, String(value));
		}
		params.append("field", form.dataset.field || "");
		params.append("parent", form.dataset.parent || this.key);

		try {
			const response = await request.get<FilterFieldsResponse>(
				this.endpoints.options,
				params,
				token.signal ? { signal: token.signal } : {},
			);
			if (
				!this._conditionLifecycle.isCurrent(token) ||
				this._openPopover !== "add" ||
				!form.isConnected ||
				!response
			) {
				return;
			}
			if (response.error || !response.ok) {
				this._showPopoverError(
					response.error || "Please provide a valid filter value.",
					form,
				);
				return;
			}
			if (response.html) {
				const definitionInput = response.html.querySelector<HTMLInputElement>(
					'input[name="definition"]',
				);
				const badgeEl = response.html.querySelector<HTMLElement>(".lp-badge");
				if (badgeEl && definitionInput) {
					const parentKey = form.dataset.parent;
					const formKey =
						this._activeForm && parentKey === this._activeForm.key
							? this._activeForm.key
							: undefined;
					this._appendChip(badgeEl, definitionInput.value, { formKey });
					this.closePopovers();
					void this._runFilter();
				}
			}
		} finally {
			if (submitBtn?.isConnected && this._conditionLifecycle.isCurrent(token)) {
				submitBtn.disabled = false;
			}
		}
	}

	_showPopoverError(message: string, container: HTMLElement = this.addPopover) {
		container.querySelector("[data-role='popover-error']")?.remove();
		const el = document.createElement("div");
		el.dataset.role = "popover-error";
		el.setAttribute("role", "alert");
		el.className = STYLES.filterBar.error;
		el.textContent = message;
		container.prepend(el);
	}

	_appendChip(
		badgeEl: HTMLElement,
		definition: string,
		meta: {
			formKey?: string;
			isFormRoot?: boolean;
			preserveSavedKey?: boolean;
		} = {},
	) {
		if (this._chips.some((chip) => chip.definition === definition)) {
			return;
		}
		if (!meta.preserveSavedKey) {
			this._activeSavedKey = null;
		}

		const id = `chip-${++chipSeq}`;
		badgeEl.classList.add(STYLES.filterBar.chip);
		const removeBtn = document.createElement("button");
		removeBtn.type = "button";
		removeBtn.className = STYLES.filterBar.chipRemove;
		removeBtn.setAttribute("aria-label", "Remove filter");
		removeBtn.title = "Remove filter";
		removeBtn.appendChild(createIcon("x", "icon-xs"));
		removeBtn.addEventListener("click", (e) => {
			e.preventDefault();
			e.stopPropagation();
			this._removeChip(id);
		});
		badgeEl.appendChild(removeBtn);

		const chip: ActiveChip = {
			id,
			definition,
			formKey: meta.formKey,
			isFormRoot: meta.isFormRoot,
			element: badgeEl,
		};
		this._chips.push(chip);
		this.chipsContainer.appendChild(badgeEl);
		this._syncBarActions();
	}

	_removeChip(id: string) {
		const target = this._chips.find((c) => c.id === id);
		if (!target) return;

		const toRemove = new Set<string>([id]);
		if (target.isFormRoot && target.formKey) {
			for (const chip of this._chips) {
				if (chip.formKey === target.formKey) {
					toRemove.add(chip.id);
				}
			}
			if (this._activeForm?.key === target.formKey) {
				this._activeForm = null;
			}
		}

		this._chips = this._chips.filter((chip) => {
			if (toRemove.has(chip.id)) {
				chip.element.remove();
				return false;
			}
			return true;
		});
		this._activeSavedKey = null;
		this._syncBarActions();
		void this._runFilter();
	}

	_resetChipsState() {
		for (const chip of this._chips) chip.element.remove();
		this._chips = [];
		this._activeForm = null;
		this._activeSavedKey = null;
		this._syncBarActions();
	}

	async clearAll() {
		this.closePopovers();
		this._resetChipsState();
		await this._runFilter();
	}

	_currentContract() {
		return {
			version: 1,
			conditions: this._chips.map(
				(chip) => JSON.parse(chip.definition) as unknown,
			),
		};
	}

	_rebuildSavedContracts() {
		this._savedContracts = new Set(
			(this._savedFilters ?? []).map((item) =>
				contractSignature(item.conditions.map((cond) => cond.definition)),
			),
		);
	}

	_syncActiveFilterColumns() {
		const refs = new Set<string>();
		for (const chip of this._chips) {
			try {
				const def = JSON.parse(chip.definition) as {
					source_id?: unknown;
					field?: unknown;
					values?: unknown;
				};
				if (
					(def.field === "form" || def.field === "model") &&
					Array.isArray(def.values)
				) {
					for (const val of def.values) {
						if (typeof val === "string" && val) refs.add(val);
					}
				}
				if (typeof def.source_id === "string" && def.source_id) {
					refs.add(def.source_id);
				}
			} catch {
				// Ignore malformed chip definitions.
			}
		}
		(
			this.view as FilterBarView & {
				TableVisibilityState?: {
					setActiveFilterRefs?: (refs: Iterable<string>) => void;
				} | null;
			}
		).TableVisibilityState?.setActiveFilterRefs?.(refs);
	}

	_syncBarActions() {
		this._syncActiveFilterColumns();
		const hasChips = this._chips.length > 0;
		this.barActions.dataset.visible = hasChips ? "true" : "false";
		if (this.exportLink) {
			if (hasChips) {
				const params = new URLSearchParams({ contract: this.contract });
				this.exportLink.href = `${this.endpoints.testExportCsv}?${params.toString()}`;
			} else {
				this.exportLink.href = "#";
			}
		}
		if (!hasChips) {
			this._setMatchStatus("");
		}
		this._syncAskAiButton();
		this._syncSaveButton();
	}

	_syncAskAiButton(activeFilter?: SavedFilterItem) {
		const btn = this.barActions.querySelector<HTMLButtonElement>(
			"[data-role='ask-ai-filter']",
		);
		if (!btn) return;
		const savedItems = this._savedFilters || [];
		const byActiveKey = this._activeSavedKey
			? (savedItems.find(
					(item) => !item.unavailable && item.key === this._activeSavedKey,
				) ??
				(activeFilter &&
				!activeFilter.unavailable &&
				activeFilter.key === this._activeSavedKey
					? activeFilter
					: undefined))
			: undefined;
		const signature = contractSignature(this._currentContract().conditions);
		const matched =
			byActiveKey ||
			savedItems.find(
				(item) =>
					!item.unavailable &&
					Array.isArray(item.conditions) &&
					contractSignature(item.conditions.map((cond) => cond.definition)) ===
						signature,
			);
		if (matched) {
			btn.dataset.askAiScopeKey = matched.key;
			btn.dataset.askAiScopeKind = "filter";
			btn.dataset.askAiScopeName = matched.name || "Saved filter";
		} else {
			btn.dataset.askAiScopeKey = this.target.dataset.key || "";
			btn.dataset.askAiScopeKind =
				this.target.dataset.entityKind || this.kind || "";
			btn.dataset.askAiScopeName = this.target.dataset.entityName || "";
		}
	}

	_setMatchStatus(text: string, isError = false) {
		this.matchStatus.textContent = text;
		this.matchStatus.classList.toggle("text-delete-default", isError);
		this.matchStatus.classList.toggle("text-base-medium", !isError);
		if (isError) {
			this.matchStatus.setAttribute("role", "alert");
		} else {
			this.matchStatus.removeAttribute("role");
		}
	}

	_syncSaveButton(signature?: string) {
		if (!this.saveButton) return;
		const current =
			signature ?? contractSignature(this._currentContract().conditions);
		const saved = this._chips.length > 0 && this._savedContracts.has(current);
		const saving = this._savingContracts.has(current);
		this.saveButton.disabled = saved || saving;
		if (saved) {
			const label = document.createElement("span");
			label.textContent = "Saved";
			this.saveButton.replaceChildren(createIcon("check", "icon-xs"), label);
		} else {
			const label = document.createElement("span");
			label.textContent = saving ? "Saving…" : this._saveButtonLabel;
			this.saveButton.replaceChildren(label);
		}
	}

	get contract() {
		return JSON.stringify(this._currentContract());
	}

	get route(): string | null {
		if (!this._chips.length) return null;
		const contract = this.contract;
		this._refreshContract = contract;
		const params = new URLSearchParams({
			mode: "rows",
			contract,
		});
		return `${this.endpoints.test}?${params.toString()}`;
	}

	refresh(response?: RequestResult) {
		if (
			!this._chips.length ||
			this.contract !== this._refreshContract ||
			!response?.ok ||
			!response.html
		) {
			return;
		}
		const indexTable = this._indexTable();
		if (!indexTable) return;
		indexTable.invalidateUnfilteredSnapshot();
		const count = indexTable.applyFilteredRows(response.html);
		this._setMatchStatus(count === 1 ? "1 match" : `${count} matches`);
	}

	_syncUrl() {
		if (
			typeof window === "undefined" ||
			typeof window.history?.replaceState !== "function"
		) {
			return;
		}
		try {
			const url = new URL(window.location.href);
			if (url.protocol !== "http:" && url.protocol !== "https:") return;
			if (!this._chips.length) {
				url.searchParams.delete("filter");
				url.searchParams.delete("fc");
				url.searchParams.delete("model");
				url.searchParams.delete("completed");
			} else if (this._activeSavedKey) {
				url.searchParams.set("filter", this._activeSavedKey);
				url.searchParams.delete("fc");
				url.searchParams.delete("model");
				url.searchParams.delete("completed");
			} else {
				const contract = this.contract;
				if (contract.length <= 1800) {
					url.searchParams.set("fc", contract);
				} else {
					url.searchParams.delete("fc");
				}
				url.searchParams.delete("filter");
				url.searchParams.delete("model");
				url.searchParams.delete("completed");
			}
			const next = `${url.pathname}${url.search}${url.hash}`;
			const current = `${window.location.pathname}${window.location.search}${window.location.hash}`;
			if (next !== current) {
				window.history.replaceState(window.history.state, "", next);
			}
		} catch {
			// Ignore non-HTTP origins or restricted history states.
		}
	}

	async _runFilter() {
		const contract = this._chips.length ? this.contract : "";
		const token = this._runLifecycle.begin(contract);
		if (!token) return;
		this._syncUrl();
		const indexTable = this._indexTable();
		if (!indexTable) return;

		if (!this._chips.length) {
			this._setMatchStatus("");
			const cleared = await indexTable.clearFilteredRows();
			if (!this._runLifecycle.isCurrent(token) || indexTable._destroyed) return;
			if (cleared === false) {
				this._setMatchStatus(
					indexTable._continuationError || "Could not reload rows",
					true,
				);
			}
			return;
		}

		this._setMatchStatus("Filtering…");
		indexTable.showLoading("Filtering…");
		const response = await request.get(
			this.endpoints.test,
			{
				mode: "rows",
				contract,
			},
			{ signal: token.signal },
		);
		if (!this._runLifecycle.isCurrent(token)) return;
		if (!response?.ok || !response.html) {
			indexTable.setEmptyRowVisibility();
			this._setMatchStatus(response?.error || "Filter failed", true);
			return;
		}

		const count = indexTable.applyFilteredRows(response.html);
		this._setMatchStatus(count === 1 ? "1 match" : `${count} matches`);
	}

	async saveCurrentFilter(name = "") {
		if (!this._chips.length || !this.saveButton) return;
		const contract = this._currentContract();
		const signature = contractSignature(contract.conditions);
		if (
			this._savedContracts.has(signature) ||
			this._savingContracts.has(signature)
		) {
			return;
		}
		this._savingContracts.add(signature);
		this._syncSaveButton(signature);

		try {
			const data = new FormData();
			data.append("contract", JSON.stringify(contract));
			data.append("format", "bar");
			const trimmedName = name.trim();
			if (trimmedName) {
				data.append("name", trimmedName);
			}
			const response = await request.post<SavedFilterBarCreateResponse>(
				this.endpoints.save,
				data,
			);
			if (!response?.ok || this._destroyed) {
				if (!this._destroyed) {
					this._setMatchStatus(
						response?.error || "Could not save filter",
						true,
					);
				}
				return;
			}
			if (response.fingerprint) {
				this.view.elt.dataset.fingerprint = response.fingerprint;
			}
			if (response.filter) {
				if (this._savedFilters !== null) {
					this._savedFilters = [response.filter, ...this._savedFilters];
					this._rebuildSavedContracts();
				}
				const currentSignature = contractSignature(
					this._currentContract().conditions,
				);
				if (currentSignature === signature && this._chips.length > 0) {
					this._activeSavedKey = response.filter.key;
					this._syncUrl();
					this._syncAskAiButton(response.filter);
				}
			}
			this._savedContracts.add(signature);
		} catch {
			if (!this._destroyed) {
				this._setMatchStatus("Could not save filter", true);
			}
		} finally {
			this._savingContracts.delete(signature);
			if (!this._destroyed) this._syncSaveButton();
		}
	}

	_emptyNode(text: string) {
		const div = document.createElement("div");
		div.className = STYLES.filterBar.empty;
		div.textContent = text;
		return div;
	}

	_cleanupOptionSelect() {
		this._optionSelect?.destroy();
		this._optionSelect = null;
	}

	destroy() {
		this._savedToggleGuard.reset();
		this._addToggleGuard.reset();
		this._saveToggleGuard?.reset();
		this._runLifecycle.destroy();
		this._conditionLifecycle.destroy();
		this.closePopovers();
		super.destroy();
	}
}
