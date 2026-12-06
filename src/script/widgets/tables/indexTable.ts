import {
	BaseTable,
	type BaseTableAttributes,
	type TableComponent,
} from "../../elements/base/baseTable.ts";
import { STYLES } from "../../generated/styles.mjs";
import { captureError } from "../../shared/errors.ts";
import type { RequestResult } from "../../types/api.d.ts";
import type { RowsCommittedDetail } from "../../views/base/component.ts";
import {
	diffRowsToDelta,
	type KeyedCollectionPolicy,
	type KeyedDelta,
	planKeyedDelta,
} from "../../views/base/keyedCollection.ts";
import { collapseEmbeddedTables } from "./visibilityState.ts";

interface IndexTableView {
	elt: HTMLElement;
	key?: string | null;
	mobile?: boolean;
	addFlash(row: HTMLElement): void;
	clearTableLoading?(): void;
}

interface IndexTableComponent extends TableComponent {
	name: string;
	loadWidget(name: "TableSorting"): Promise<{
		initialized?: boolean;
		init?(): void | Promise<void>;
	} | null>;
	load(widget: unknown, route?: string | null): Promise<unknown>;
	emitBeforeRowsDetach?(rows: readonly (HTMLElement | undefined)[]): void;
	emitRowsCommitted?(detail?: RowsCommittedDetail): void;
	emitCellUpdated?(cell: HTMLTableCellElement): void;
}

type IndexTableDelta = KeyedDelta<HTMLTableRowElement>;

interface UnfilteredTableSnapshot {
	rows: HTMLTableRowElement[];
	emptyRow: HTMLTableRowElement | null;
	signature: string;
}

export class IndexTable extends BaseTable<IndexTableView, IndexTableComponent> {
	declare refreshScope: "collection";
	declare route?: string | null;
	declare loading: boolean;
	declare loaded: boolean;
	declare _empty: boolean;
	declare _updated: HTMLTableRowElement[];
	declare _created: HTMLTableRowElement[];
	declare _finishLoading?: boolean;
	declare _filtered: boolean;
	declare _unfilteredSnapshot: UnfilteredTableSnapshot | null;
	declare _completedSaves: Set<HTMLTableCellElement>;
	declare _completedTimers: Map<
		HTMLTableCellElement,
		ReturnType<typeof setTimeout>
	>;
	declare _onDirectCompletedChange: (event: Event) => void;

	constructor(
		attributes: BaseTableAttributes<IndexTableView, IndexTableComponent>,
	) {
		super(attributes);
		this.refreshScope = "collection";
		this.loading = false;
		this.loaded = !this.prefetched || this.target.hasAttribute("loaded");
		this._empty = false;
		this._updated = [];
		this._created = [];
		this._filtered = false;
		this._unfilteredSnapshot = null;
		this._completedSaves = new Set();
		this._completedTimers = new Map();
		this._onDirectCompletedChange = (event) =>
			void this._handleCompletedToggle(event).catch(captureError);
		this.disposables.listen(
			this.target,
			"change",
			this._onDirectCompletedChange,
		);
	}

	async _handleCompletedToggle(event: Event) {
		const input =
			event.target instanceof HTMLInputElement &&
			event.target.type === "checkbox"
				? event.target
				: null;
		if (!input) return;
		const toggle = input.closest("[data-role='task-complete-toggle']");
		const cell = input.closest<HTMLTableCellElement>(
			"td[data-column='completed'][data-editable='true']",
		);
		const row = cell?.closest<HTMLTableRowElement>("tr[data-key]");
		if (!toggle || !cell || !row || !this.target.contains(cell)) return;
		if (this._completedSaves.has(cell)) return;

		const key = row.dataset.key;
		if (!key) return;
		const checked = input.checked;

		this._completedSaves.add(cell);
		const prevTimer = this._completedTimers.get(cell);
		if (prevTimer !== undefined) {
			clearTimeout(prevTimer);
			this._completedTimers.delete(cell);
		}
		cell.querySelector("[data-role='quick-edit-error']")?.remove();
		cell.dataset.editState = "saving";
		cell.setAttribute("aria-busy", "true");
		input.disabled = true;

		try {
			const { request } = await import("../../shared/request.ts");
			const response = await request.patch(`/tasks/${key}/patch`, {
				schema_id: "completed",
				form_generation: cell.dataset.formGeneration || "0",
				value: checked,
			});
			if (!cell.isConnected || !this.target.contains(cell)) return;
			if (!response?.ok) {
				input.checked = !checked;
				cell.dataset.editState = "error";
				const error = document.createElement("p");
				error.dataset.role = "quick-edit-error";
				error.setAttribute("role", "alert");
				error.textContent =
					response?.error || "Could not update task completion.";
				cell.appendChild(error);
				return;
			}
			const serialized = JSON.stringify(checked);
			cell.dataset.editValue = serialized;
			cell.dataset.sortValue = serialized;
			this.invalidateUnfilteredSnapshot();
			const nameCell = row.querySelector<HTMLElement>("td[data-column='name']");
			const taskName =
				nameCell?.querySelector("[data-role='title']")?.textContent?.trim() ||
				nameCell
					?.querySelector(":scope > div > span:first-child a:last-of-type")
					?.textContent?.trim() ||
				nameCell
					?.querySelector(":scope > div > span:first-child")
					?.textContent?.trim() ||
				"task";
			input.setAttribute(
				"aria-label",
				`Mark ${taskName} ${checked ? "incomplete" : "complete"}`,
			);
			cell.dataset.editState = "saved";
			const timer = setTimeout(() => {
				if (this._completedTimers.get(cell) !== timer) return;
				this._completedTimers.delete(cell);
				if (cell.isConnected && cell.dataset.editState === "saved") {
					delete cell.dataset.editState;
				}
			}, 1200);
			this._completedTimers.set(cell, timer);
			this.component?.emitCellUpdated?.(cell);
		} catch (error) {
			if (cell.isConnected && this.target.contains(cell)) {
				input.checked = !checked;
				cell.dataset.editState = "error";
				const message = document.createElement("p");
				message.dataset.role = "quick-edit-error";
				message.setAttribute("role", "alert");
				message.textContent = "Could not update task completion.";
				cell.appendChild(message);
			}
			captureError(error);
		} finally {
			this._completedSaves.delete(cell);
			if (cell.isConnected) {
				cell.removeAttribute("aria-busy");
				input.disabled = false;
			}
		}
	}

	async updated(response: RequestResult) {
		this.invalidateUnfilteredSnapshot();
		const html = response.html || null;
		const rows = html?.querySelectorAll<HTMLTableRowElement>("tr[lp-entity]");
		if (rows?.length) this._updated.push(...rows);
		const append = html?.querySelector<HTMLTableRowElement>("tr[lp-load]");
		this.loaded = !append;
		return append;
	}

	async created(response: RequestResult) {
		this.invalidateUnfilteredSnapshot();
		const rows = (response.html || null)?.querySelectorAll("tr");
		if (rows?.length) this._created.push(...rows);
	}

	_revisionSignature(): string {
		const dataset = this.view?.elt?.dataset;
		if (!dataset) return "";
		return [
			dataset.fingerprint || "",
			dataset.collectionRevision || "",
			dataset.pollRevision || "",
			dataset.pollEntityRevision || "",
		].join("|");
	}

	invalidateUnfilteredSnapshot() {
		this._unfilteredSnapshot = null;
	}

	_canCaptureUnfilteredSnapshot(): boolean {
		return (
			!this._filtered &&
			!this.loading &&
			this.loaded &&
			this.target.hasAttribute("loaded") &&
			!this.target.querySelector("tr[lp-load]")
		);
	}

	get selector() {
		return this.component.elt.querySelector(
			"th[data-column='selector'] button",
		);
	}

	showLoading(label = "Loading…") {
		this.target.setAttribute("aria-busy", "true");
		const hasRows = Boolean(this.target.querySelector("tr[lp-entity]"));
		if (hasRows) return;

		const emptyRow = this.target.querySelector<HTMLTableRowElement>(
			"tr[data-role='empty']",
		);
		if (emptyRow) {
			emptyRow.dataset.visible = "false";
			if (this.view.mobile) emptyRow.style.display = "none";
		}

		let loadingRow = this.target.querySelector<HTMLTableRowElement>(
			"tr[data-role='loading']",
		);
		if (!loadingRow) {
			const colCount = Math.max(
				1,
				this.component.elt.querySelectorAll("thead > tr:first-child > th")
					.length,
			);
			loadingRow = document.createElement("tr");
			loadingRow.dataset.role = "loading";
			loadingRow.dataset.visible = "true";
			loadingRow.setAttribute("aria-live", "polite");

			const cell = document.createElement("td");
			cell.colSpan = colCount;
			cell.setAttribute("role", "status");
			cell.className = STYLES.table.loading.cell;
			loadingRow.append(cell);
			this.target.prepend(loadingRow);
		}
		const statusCell = loadingRow.querySelector("td");
		if (statusCell) statusCell.textContent = label;
	}

	_clearLoadingState() {
		this.target.removeAttribute("aria-busy");
		for (const row of this.target.querySelectorAll("tr[data-role='loading']")) {
			row.remove();
		}
		this.view.clearTableLoading?.();
	}

	_syncRowCount() {
		const tableElt = this.component?.elt;
		const id = tableElt?.id;
		if (!id) return;
		const countEl = this.view?.elt?.querySelector<HTMLElement>(
			`[data-role='table-row-count'][data-for='${id}']`,
		);
		if (!countEl) return;
		if (
			this.target.getAttribute("aria-busy") === "true" ||
			this.target.querySelector("tr[data-role='loading']")
		) {
			countEl.textContent = "";
			return;
		}
		const count = this.target.querySelectorAll("tr[lp-entity]").length;
		const hasMore = Boolean(this.target.querySelector("tr[lp-load]"));
		const kind = tableElt.dataset.kind || "item";
		const noun = count === 1 ? kind : `${kind}s`;
		if (this._filtered) {
			countEl.textContent = `${count} matching ${noun}`;
		} else if (hasMore) {
			countEl.textContent = `${count}+ ${noun}`;
		} else {
			countEl.textContent = `${count} ${noun}`;
		}
	}

	setEmptyRowVisibility() {
		this._clearLoadingState();
		const emptyRow = this.target.querySelector<HTMLTableRowElement>(
			"tr[data-role='empty']",
		);
		const notEmpty = this.target.querySelector("tr[lp-entity]");
		if (emptyRow) {
			if (!this.view.mobile) {
				emptyRow.dataset.visible = notEmpty ? "false" : "true";
			} else {
				emptyRow.style.display = notEmpty ? "none" : "block";
			}
		}
		if (!notEmpty) {
			this.loaded = true;
			this.target.setAttribute("loaded", "");
		}
		this._syncRowCount();
	}

	get prefetched() {
		return this.target.hasAttribute("lp-prefetch");
	}

	refreshDescriptor() {
		if (this._filtered) {
			this.invalidateUnfilteredSnapshot();
			return null;
		}
		if (
			this.component.name !== "table" ||
			!this.target.hasAttribute("loaded")
		) {
			return null;
		}
		const supported =
			Boolean(this.view.key) ||
			["forms", "tasks", "users"].includes(this.view.elt.dataset.index ?? "");
		if (!supported) return null;

		return {
			rows: Array.from(
				this.target.querySelectorAll<HTMLTableRowElement>("tr[lp-entity]"),
				(row) => ({
					key: row.dataset.key,
					hash: row.dataset.hash || "",
					fingerprint: row.dataset.fingerprint || "",
				}),
			),
		};
	}

	_parseRefreshRow(html: string | null | undefined) {
		if (!html) return null;
		const template = document.createElement("template");
		template.innerHTML = html.trim();
		return template.content.querySelector<HTMLTableRowElement>("tr[lp-entity]");
	}

	_parseEmptyRow(html: string | null | undefined) {
		if (!html) return null;
		const template = document.createElement("template");
		template.innerHTML = html.trim();
		return template.content.querySelector<HTMLTableRowElement>(
			"tr[data-role='empty']",
		);
	}

	_rowPolicy(): KeyedCollectionPolicy<HTMLTableRowElement, void> {
		return {
			queryRows: () =>
				Array.from(
					this.target.querySelectorAll<HTMLTableRowElement>("tr[lp-entity]"),
				),
			keyOf: (row) => row.dataset.key,
			parseRow: (html) => this._parseRefreshRow(html),
			parseEmpty: (html) => this._parseEmptyRow(html),
			bucketOf: () => this.target,
			matchesRow: (el) => el.matches("tr[lp-entity]"),
			invalidRowMessage: "Invalid table refresh row",
			onBeforeDetach: (rows) => this.component?.emitBeforeRowsDetach?.(rows),
			onEmpty: (isEmpty, emptyNode) => {
				if (
					isEmpty &&
					emptyNode &&
					!this.target.querySelector("tr[data-role='empty']")
				) {
					this.target.append(emptyNode);
				}
			},
			onAfterCommit: ({ added }) => {
				for (const row of added) this.view.addFlash(row);
				this.setEmptyRowVisibility();
				this.component?.emitRowsCommitted?.({ rowsChanged: true });
			},
		};
	}

	_planRefreshDelta(delta: IndexTableDelta): (() => void) | null {
		if (this._filtered) {
			this.invalidateUnfilteredSnapshot();
			return null;
		}
		const plan = planKeyedDelta(delta, this._rowPolicy());
		if (plan.fallbackRequired) return null;
		return () => {
			if (this._filtered) {
				this.invalidateUnfilteredSnapshot();
				return;
			}
			this.invalidateUnfilteredSnapshot();
			plan.commit();
		};
	}

	async prepareRefreshDelta(
		delta: IndexTableDelta,
	): Promise<(() => void) | null> {
		return this._planRefreshDelta(delta);
	}

	refreshDelta(delta: IndexTableDelta): boolean {
		const commit = this._planRefreshDelta(delta);
		if (!commit) return false;
		commit();
		return true;
	}

	_planRefresh(response: RequestResult | undefined): (() => void) | null {
		if (this._filtered) {
			this.invalidateUnfilteredSnapshot();
			return null;
		}
		if (!response?.html) return null;
		const existingRows = Array.from(
			this.target.querySelectorAll<HTMLTableRowElement>("tr[lp-entity]"),
		);
		const incomingRows = Array.from(
			response.html.querySelectorAll<HTMLTableRowElement>("tr[lp-entity]"),
		);
		const emptyHtml =
			response.html.querySelector<HTMLTableRowElement>("tr[data-role='empty']")
				?.outerHTML ?? null;
		const delta = diffRowsToDelta(existingRows, incomingRows, {
			keyOf: (row) => row.dataset.key,
			pruneMissing: !this.prefetched,
			preserveExistingOrder: true,
			empty: emptyHtml,
		});
		const plan = planKeyedDelta(delta, this._rowPolicy());
		if (plan.fallbackRequired) return null;
		return () => {
			if (this._filtered) {
				this.invalidateUnfilteredSnapshot();
				return;
			}
			this.invalidateUnfilteredSnapshot();
			plan.commit();
		};
	}

	async prepareRefresh(
		response: RequestResult | undefined,
	): Promise<(() => void) | null> {
		return this._planRefresh(response);
	}

	refresh(response: RequestResult | undefined): boolean {
		const commit = this._planRefresh(response);
		if (!commit) return false;
		commit();
		return true;
	}

	replaceRows(
		incoming: HTMLElement | Document,
		{ route = null }: { route?: string | null } = {},
	) {
		collapseEmbeddedTables(this.target);
		const currentRows = Array.from(
			this.target.querySelectorAll<HTMLTableRowElement>("tr[lp-entity]"),
		);
		this.component?.emitBeforeRowsDetach?.(currentRows);

		const source =
			!("tagName" in incoming) || incoming.tagName === "TABLE"
				? incoming.querySelector<HTMLElement>("tbody")
				: incoming;
		const nextChildren = source
			? Array.from(source.children)
			: Array.from(
					incoming.querySelectorAll<HTMLTableRowElement>(
						"tr[lp-entity], tr[data-role='empty'], tr[lp-load]",
					),
				);
		this.target.replaceChildren(...nextChildren);

		const nextRoute = route || source?.dataset.route;
		if (nextRoute) {
			this.route = nextRoute;
			this.target.dataset.route = nextRoute;
		}

		this._filtered = false;
		this._created = [];
		this._updated = [];
		this._finishLoading = false;
		this.invalidateUnfilteredSnapshot();
		this.loading = false;
		this.loaded = true;
		this.target.setAttribute("loaded", "");
		this.setEmptyRowVisibility();
		this.component?.emitRowsCommitted?.({ rowsChanged: true });
	}

	applyFilteredRows(html: Document): number {
		collapseEmbeddedTables(this.target);
		const currentRows = Array.from(
			this.target.querySelectorAll<HTMLTableRowElement>("tr[lp-entity]"),
		);
		this.component?.emitBeforeRowsDetach?.(currentRows);

		if (!this._filtered) {
			if (this._canCaptureUnfilteredSnapshot()) {
				const emptyRow = this.target.querySelector<HTMLTableRowElement>(
					"tr[data-role='empty']",
				);
				this._unfilteredSnapshot = {
					rows: currentRows,
					emptyRow,
					signature: this._revisionSignature(),
				};
			} else {
				this._unfilteredSnapshot = null;
			}
		}

		for (const row of this.target.querySelectorAll(
			"tr[lp-entity], tr[data-role='empty'], tr[lp-load]",
		)) {
			row.remove();
		}

		const incomingRows = Array.from(
			html.querySelectorAll<HTMLTableRowElement>("tr[lp-entity]"),
		);
		if (incomingRows.length) {
			this.target.append(...incomingRows);
		} else {
			const emptyRow = html.querySelector<HTMLTableRowElement>(
				"tr[data-role='empty']",
			);
			if (emptyRow) this.target.append(emptyRow);
		}

		this._filtered = true;
		this._updated = [];
		this.loading = false;
		this.loaded = true;
		this.target.setAttribute("loaded", "");
		this.setEmptyRowVisibility();
		this._notifyRowsCommitted({ rowsChanged: true });
		return incomingRows.length;
	}

	_notifyRowsCommitted(detail: RowsCommittedDetail) {
		const sortingInitialized = Boolean(this.sortingWidget?.initialized);
		this.component?.emitRowsCommitted?.(detail);
		if (!sortingInitialized) {
			void this._ensureSortingInitialized();
		}
	}

	async _ensureSortingInitialized() {
		try {
			const sorting =
				this.sortingWidget ||
				(await this.component?.loadWidget?.("TableSorting"));
			if (!this.target.isConnected || !sorting) return;
			if (!sorting.initialized) await sorting.init?.();
		} catch (error) {
			captureError(error);
		}
	}

	async clearFilteredRows() {
		if (!this._filtered) return;
		this._filtered = false;
		collapseEmbeddedTables(this.target);

		const currentRows = Array.from(
			this.target.querySelectorAll<HTMLTableRowElement>("tr[lp-entity]"),
		);
		this.component?.emitBeforeRowsDetach?.(currentRows);

		for (const row of this.target.querySelectorAll(
			"tr[lp-entity], tr[data-role='empty'], tr[lp-load]",
		)) {
			row.remove();
		}

		const snapshot = this._unfilteredSnapshot;
		this._unfilteredSnapshot = null;
		if (snapshot && snapshot.signature === this._revisionSignature()) {
			if (snapshot.rows.length) {
				this.target.append(...snapshot.rows);
			}
			if (snapshot.emptyRow) {
				this.target.append(snapshot.emptyRow);
			}
			this._updated = [];
			this.loading = false;
			this.loaded = true;
			this.target.setAttribute("loaded", "");
			this.setEmptyRowVisibility();
			this._notifyRowsCommitted({ rowsChanged: true });
			return;
		}

		this._updated = [];
		this.target.removeAttribute("loaded");
		this.loaded = false;
		this.loading = true;
		this.showLoading("Loading…");

		let route: string | null | undefined =
			this.route || this.target.dataset.route;
		if (!route) {
			this.loading = false;
			this.loaded = true;
			this.target.setAttribute("loaded", "");
			this.setEmptyRowVisibility();
			return;
		}

		const { request } = await import("../../shared/request.ts");
		while (route) {
			const response: RequestResult | undefined = await request.get(route);
			if (this._filtered || !this.target.isConnected) return;
			const html: Document | null =
				response?.html instanceof Document ? response.html : null;
			if (!html) break;

			const incomingRows = Array.from(
				html.querySelectorAll<HTMLTableRowElement>("tr[lp-entity]"),
			);
			if (incomingRows.length) {
				this.target.append(...incomingRows);
			} else if (!this.target.querySelector("tr[lp-entity]")) {
				const emptyRow = html.querySelector<HTMLTableRowElement>(
					"tr[data-role='empty']",
				);
				if (emptyRow) this.target.append(emptyRow);
			}

			const continuation: HTMLTableRowElement | null =
				html.querySelector<HTMLTableRowElement>("tr[lp-load]");
			route = continuation?.dataset.route || null;
		}

		if (this._filtered || !this.target.isConnected) return;
		this.loading = false;
		this.loaded = true;
		this.target.setAttribute("loaded", "");
		this.setEmptyRowVisibility();
		this._notifyRowsCommitted({ rowsChanged: true });
	}

	async prereconcile() {
		const loaded = this.target.hasAttribute("loaded");
		if (!this.loaded || loaded) return;

		const sorting = await this.component.loadWidget("TableSorting");
		await sorting?.init?.();
		this._finishLoading = true;
	}

	postreconcile() {
		const target = this.target;
		let rowsChanged = false;

		if (this._created.length > 0) {
			target.prepend(...this._created);
			for (const row of this._created) this.view.addFlash(row);
			this._created = [];
			rowsChanged = true;

			if (this.view.mobile) {
				target.scrollIntoView({ behavior: "auto", block: "start" });
			}
		}

		if (this._updated.length > 0) {
			target.append(...this._updated);
			this._updated = [];
			rowsChanged = true;
		}

		let finishedLoading = false;
		if (this._finishLoading) {
			this._finishLoading = false;
			finishedLoading = true;
			this.target.setAttribute("loaded", "");
			this.setEmptyRowVisibility();
			target.dataset.visible = "true";
			this.loading = false;
		}

		if (rowsChanged || finishedLoading) {
			this.setEmptyRowVisibility();
			this.component?.emitRowsCommitted?.({ rowsChanged, finishedLoading });
		} else if (this.target.hasAttribute("loaded")) {
			this._clearLoadingState();
		}
	}

	destroy() {
		this._unfilteredSnapshot = null;
		for (const timer of this._completedTimers.values()) clearTimeout(timer);
		this._completedTimers.clear();
		this._completedSaves.clear();
		this._clearLoadingState();
		super.destroy();
	}
}
