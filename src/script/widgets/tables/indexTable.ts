import {
	BaseTable,
	type BaseTableAttributes,
	type TableComponent,
} from "../../elements/base/baseTable.ts";
import { STYLES } from "../../generated/styles.mjs";
import { captureError } from "../../shared/errors.ts";
import { setIcon } from "../../shared/icons.ts";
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

function asDocument(value: unknown): Document | null {
	return value &&
		typeof value === "object" &&
		"querySelectorAll" in value &&
		typeof value.querySelectorAll === "function"
		? (value as Document)
		: null;
}

interface UnfilteredTableSnapshot {
	rows: HTMLTableRowElement[];
	emptyRow: HTMLTableRowElement | null;
	continuationRoute: string | null;
	signature: string;
}

interface ContinuationBarElements {
	bar: HTMLDivElement;
	status: HTMLSpanElement;
	loadMore: HTMLButtonElement;
	loadAll: HTMLButtonElement;
	error: HTMLParagraphElement;
	abort: AbortController;
}

interface BackToTopControls {
	sentinel: HTMLDivElement;
	button: HTMLButtonElement;
	scrollWrapper: HTMLElement;
	observer: IntersectionObserver | null;
	abort: AbortController;
	windowScrolledPast: boolean;
	containerScrolledPast: boolean;
}

const BACK_TO_TOP_CONTAINER_THRESHOLD = 160;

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
	declare _continuationRoute: string | null;
	declare _continuationBar: ContinuationBarElements | null;
	declare _backToTop: BackToTopControls | null;
	declare _continuationError: string | null;
	declare _continuationEpoch: number;
	declare _loadingMore: boolean;
	declare _drainingAll: boolean;
	declare _chunkPromise: Promise<boolean> | null;
	declare _drainPromise: Promise<boolean> | null;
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
		this._continuationRoute = null;
		this._continuationBar = null;
		this._backToTop = null;
		this._continuationError = null;
		this._continuationEpoch = 0;
		this._loadingMore = false;
		this._drainingAll = false;
		this._chunkPromise = null;
		this._drainPromise = null;
		this._completedSaves = new Set();
		this._completedTimers = new Map();
		this._onDirectCompletedChange = (event) =>
			void this._handleCompletedToggle(event).catch(captureError);
		this.disposables.listen(
			this.target,
			"change",
			this._onDirectCompletedChange,
		);
		this._adoptLazyContinuation();
		if (this.target.hasAttribute("loaded")) {
			this._syncContinuationBar();
			this._syncBackToTop();
		}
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

	get hasMore(): boolean {
		return Boolean(
			this._continuationRoute || this.target.querySelector?.("tr[lp-load]"),
		);
	}

	get isFiltered(): boolean {
		return this._filtered;
	}

	_setContinuationRoute(route: string | null) {
		this._continuationRoute = route || null;
		this._continuationError = null;
		if (!this.target.dataset) return;
		if (this._continuationRoute) {
			this.target.dataset.hasMore = "true";
		} else {
			delete this.target.dataset.hasMore;
		}
	}

	_adoptLazyContinuation() {
		const lazyMarker = this.target.querySelector?.<HTMLTableRowElement>(
			"tr[lp-load][data-lazy='true']",
		);
		if (lazyMarker) {
			const route = lazyMarker.dataset.route || null;
			lazyMarker.remove();
			this._setContinuationRoute(route);
		} else {
			this._setContinuationRoute(null);
		}
	}

	_kindNoun(count: number): string {
		const kind = this.component?.elt?.dataset?.kind || "item";
		return count === 1 ? kind : `${kind}s`;
	}

	_continuationAnchor(): HTMLElement | null {
		const tableElt = this.component?.elt;
		if (!tableElt) return null;
		return (
			tableElt.closest<HTMLElement>("[data-role='table-scroll']") ?? tableElt
		);
	}

	_ensureContinuationBar(): ContinuationBarElements | null {
		if (this._continuationBar) return this._continuationBar;
		const anchor = this._continuationAnchor();
		if (!anchor?.parentElement) return null;

		const bar = document.createElement("div");
		bar.dataset.role = "table-continuation";
		if (this.component.elt.id) bar.dataset.for = this.component.elt.id;
		bar.dataset.kind = this.component.elt.dataset.kind || "item";
		bar.className = STYLES.table.continuation.bar;

		const status = document.createElement("span");
		status.dataset.role = "continuation-status";
		status.setAttribute("role", "status");
		status.setAttribute("aria-live", "polite");
		status.className = STYLES.table.continuation.status;

		const loadMore = document.createElement("button");
		loadMore.type = "button";
		loadMore.dataset.role = "load-more";
		loadMore.className = STYLES.table.continuation.button;
		loadMore.textContent = "Load more";

		const loadAll = document.createElement("button");
		loadAll.type = "button";
		loadAll.dataset.role = "load-all";
		loadAll.className = STYLES.table.continuation.link;
		loadAll.textContent = "Load all";

		const actions = document.createElement("div");
		actions.dataset.role = "continuation-actions";
		actions.className = STYLES.table.continuation.actions;
		actions.append(loadAll, loadMore);

		const error = document.createElement("p");
		error.dataset.role = "continuation-error";
		error.setAttribute("role", "alert");
		error.className = STYLES.table.continuation.error;
		error.hidden = true;

		bar.append(status, actions, error);
		anchor.insertAdjacentElement("afterend", bar);

		const abort = new AbortController();
		loadMore.addEventListener(
			"click",
			() => {
				void this.loadNextChunk({ trigger: loadMore }).catch(captureError);
			},
			{ signal: abort.signal },
		);
		loadAll.addEventListener(
			"click",
			() => {
				void this.loadAllRows({ trigger: loadAll }).catch(captureError);
			},
			{ signal: abort.signal },
		);

		this._continuationBar = { bar, status, loadMore, loadAll, error, abort };
		return this._continuationBar;
	}

	_removeContinuationBar() {
		if (!this._continuationBar) return;
		this._continuationBar.abort.abort();
		this._continuationBar.bar.remove();
		this._continuationBar = null;
	}

	_ensureBackToTop(): BackToTopControls | null {
		if (this._backToTop) return this._backToTop;
		const tableElt = this.component?.elt;
		if (!tableElt) return null;
		const scrollWrapper = tableElt.closest<HTMLElement>(
			"[data-role='table-scroll']",
		);
		if (!scrollWrapper?.parentElement) return null;

		const sentinel = document.createElement("div");
		sentinel.dataset.role = "table-top-sentinel";
		sentinel.setAttribute("aria-hidden", "true");
		sentinel.tabIndex = -1;
		sentinel.className = "h-0 w-0 overflow-hidden focus:outline-none";

		const button = document.createElement("button");
		button.type = "button";
		button.dataset.role = "back-to-top";
		if (tableElt.id) button.dataset.for = tableElt.id;
		button.dataset.kind = tableElt.dataset.kind || "default";
		button.dataset.visible = "false";
		button.setAttribute("aria-label", "Back to top");
		button.title = "Back to top";
		button.setAttribute("aria-hidden", "true");
		button.tabIndex = -1;
		button.className = STYLES.table.backToTop;
		setIcon(button.appendChild(document.createElement("span")), "up");

		scrollWrapper.insertAdjacentElement("beforebegin", sentinel);
		scrollWrapper.parentElement.append(button);

		const abort = new AbortController();
		const controls: BackToTopControls = {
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
				controls.windowScrolledPast =
					!entry.isIntersecting && entry.boundingClientRect.top < 0;
				this._updateBackToTopVisibility();
			});
			observer.observe(sentinel);
			controls.observer = observer;
		}

		scrollWrapper.addEventListener(
			"scroll",
			() => {
				controls.containerScrolledPast =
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

		this._backToTop = controls;
		return controls;
	}

	_hasMultipleEntityRows() {
		// Only count direct rows. Expanded tables have their own entities.
		let count = 0;
		for (
			let row = this.target.firstElementChild;
			row;
			row = row.nextElementSibling
		) {
			if (!row.matches("tr[lp-entity]")) continue;
			count += 1;
			if (count === 2) return true;
		}
		return false;
	}

	_updateBackToTopVisibility() {
		const controls = this._backToTop;
		if (!controls) return;
		const tableElt = this.component?.elt;
		const tableHidden =
			!tableElt ||
			!this.target.isConnected ||
			tableElt.dataset.visible === "false" ||
			Boolean(tableElt.closest("[data-visible='false']"));
		const visible =
			!this._destroyed &&
			!tableHidden &&
			(controls.windowScrolledPast || controls.containerScrolledPast) &&
			this._hasMultipleEntityRows();
		const wasVisible = controls.button.dataset.visible === "true";
		if (visible === wasVisible) return;
		controls.button.dataset.visible = visible ? "true" : "false";
		controls.button.setAttribute("aria-hidden", visible ? "false" : "true");
		controls.button.tabIndex = visible ? 0 : -1;
		if (!visible && document.activeElement === controls.button) {
			controls.sentinel.focus({ preventScroll: true });
		}
	}

	_syncBackToTop() {
		if (
			this._destroyed ||
			!this.target.hasAttribute("loaded") ||
			!this.target.isConnected
		) {
			this._removeBackToTop();
			return;
		}
		if (!this._ensureBackToTop()) return;
		this._updateBackToTopVisibility();
	}

	_removeBackToTop() {
		if (!this._backToTop) return;
		this._backToTop.observer?.disconnect();
		this._backToTop.abort.abort();
		this._backToTop.sentinel.remove();
		this._backToTop.button.remove();
		this._backToTop = null;
	}

	_syncContinuationBar(loadedCount?: number) {
		if (
			this._destroyed ||
			this._filtered ||
			!this._continuationRoute ||
			(!this.target.hasAttribute("loaded") && !this._continuationError) ||
			!this.target.isConnected
		) {
			this._removeContinuationBar();
			return;
		}
		const els = this._ensureContinuationBar();
		if (!els) return;

		const plural = this._kindNoun(2);
		const busy = this._loadingMore || this._drainingAll;
		const initialLoadFailed =
			!this.target.hasAttribute("loaded") && Boolean(this._continuationError);
		const count =
			loadedCount ?? this.target.querySelectorAll("tr[lp-entity]").length;

		if (this._loadingMore && !this._drainingAll) {
			els.status.textContent = `Loading more ${plural}…`;
		} else if (initialLoadFailed && count === 0) {
			els.status.textContent = `Could not load ${plural}`;
		} else {
			els.status.textContent = this._drainingAll
				? `Loading remaining ${plural}… (${count} loaded)`
				: `Showing ${count}+ ${this._kindNoun(count)}`;
		}

		els.loadMore.disabled = busy;
		els.loadAll.disabled = busy;
		els.loadAll.hidden = initialLoadFailed && count === 0;
		els.loadMore.setAttribute("aria-disabled", busy ? "true" : "false");
		els.loadAll.setAttribute("aria-disabled", busy ? "true" : "false");
		els.loadMore.setAttribute(
			"aria-busy",
			this._loadingMore && !this._drainingAll ? "true" : "false",
		);
		els.loadAll.setAttribute("aria-busy", this._drainingAll ? "true" : "false");
		els.loadMore.textContent =
			this._loadingMore && !this._drainingAll
				? "Loading…"
				: initialLoadFailed && count === 0
					? "Retry"
					: "Load more";
		els.loadAll.textContent = this._drainingAll ? "Loading all…" : "Load all";

		if (this._continuationError) {
			els.error.textContent = this._continuationError;
			els.error.hidden = false;
		} else {
			els.error.textContent = "";
			els.error.hidden = true;
		}
	}

	_appendDeduplicatedRows(html: Document) {
		// Rows can change while the request is in flight. Take one fresh snapshot
		// for both duplicate detection and this batch's progress count.
		const loaded =
			this.target.querySelectorAll<HTMLTableRowElement>("tr[lp-entity]");
		const existingKeys = new Set<string>();
		for (const row of loaded) {
			if (row.dataset.key) existingKeys.add(row.dataset.key);
		}
		const added: HTMLTableRowElement[] = [];
		for (const row of html.querySelectorAll<HTMLTableRowElement>(
			"tr[lp-entity]",
		)) {
			const key = row.dataset.key;
			if (key && existingKeys.has(key)) continue;
			if (key) existingKeys.add(key);
			added.push(row);
		}
		if (added.length) {
			this.target.append(...added);
		}
		return { addedCount: added.length, rowCount: loaded.length + added.length };
	}

	async _fetchNextChunk({
		onDrainProgress,
		trigger = null,
	}: {
		onDrainProgress?: (count: number) => void;
		trigger?: HTMLButtonElement | null;
	} = {}): Promise<boolean> {
		if (this._destroyed || this._filtered || !this.target.isConnected) {
			return false;
		}
		if (!this._continuationRoute) return true;
		if (this._chunkPromise) return this._chunkPromise;

		const hadFocus = Boolean(trigger && document.activeElement === trigger);
		const epoch = this._continuationEpoch;
		const plural = this._kindNoun(2);

		this._chunkPromise = (async () => {
			this._loadingMore = true;
			this._continuationError = null;
			if (!onDrainProgress) this._syncContinuationBar();

			try {
				const { request } = await import("../../shared/request.ts");
				let route: string | null = this._continuationRoute;

				while (route) {
					const response: RequestResult | undefined = await request.get(route);
					if (
						this._destroyed ||
						this._filtered ||
						!this.target.isConnected ||
						epoch !== this._continuationEpoch
					) {
						return false;
					}
					const html = response?.ok ? asDocument(response.html) : null;
					if (!html) {
						this._continuationError =
							response?.error || `Could not load more ${plural}. Try again.`;
						return false;
					}

					const { addedCount, rowCount } = this._appendDeduplicatedRows(html);

					const appendRow =
						html.querySelector<HTMLTableRowElement>("tr[lp-load]");
					route = appendRow?.dataset.route || null;
					this._setContinuationRoute(route);

					if (!addedCount && route) continue;
					if (addedCount) this.invalidateUnfilteredSnapshot();
					if (onDrainProgress) {
						onDrainProgress(rowCount);
					} else {
						this.loaded = true;
						this.target.setAttribute("loaded", "");
						this.setEmptyRowVisibility(rowCount);
						this._notifyRowsCommitted({ rowsChanged: addedCount > 0 });
					}
					break;
				}
				return true;
			} catch (error) {
				if (
					!this._destroyed &&
					!this._filtered &&
					epoch === this._continuationEpoch
				) {
					this._continuationError = `Could not load more ${plural}. Try again.`;
				}
				captureError(error);
				return false;
			} finally {
				this._loadingMore = false;
				this._chunkPromise = null;
				if (!this._destroyed && !onDrainProgress) {
					this._syncContinuationBar();
					if (
						hadFocus &&
						trigger?.isConnected &&
						!trigger.disabled &&
						(document.activeElement === document.body ||
							document.activeElement === null)
					) {
						trigger.focus({ preventScroll: true });
					}
				}
			}
		})();

		return this._chunkPromise;
	}

	async loadNextChunk({
		trigger = null,
	}: {
		trigger?: HTMLButtonElement | null;
	} = {}): Promise<boolean> {
		if (this._drainPromise) return this._drainPromise;
		return this._fetchNextChunk({ trigger });
	}

	async loadAllRows({
		trigger = null,
	}: {
		trigger?: HTMLButtonElement | null;
	} = {}): Promise<boolean> {
		if (this._destroyed || this._filtered || !this.target.isConnected) {
			return false;
		}
		if (!this._continuationRoute) return true;
		if (this._drainPromise) return this._drainPromise;

		const hadFocus = Boolean(trigger && document.activeElement === trigger);
		const epoch = this._continuationEpoch;
		const startCount = this.target.querySelectorAll("tr[lp-entity]").length;
		// Load all owns the busy state and commits once. Only progress changes
		// between batches, and most tables have no separate count label.
		const countEl = this._rowCountElement();
		const onDrainProgress = (count: number) => {
			this._syncRowCount(count, countEl);
			this._syncContinuationBar(count);
		};

		this._drainPromise = (async () => {
			this._drainingAll = true;
			this._continuationError = null;
			this._syncContinuationBar(startCount);

			let ok = true;
			try {
				if (this._chunkPromise) {
					ok = await this._chunkPromise;
				}
				while (
					ok &&
					this._continuationRoute &&
					!this._destroyed &&
					!this._filtered &&
					this.target.isConnected &&
					epoch === this._continuationEpoch
				) {
					ok = await this._fetchNextChunk({ onDrainProgress });
				}

				if (
					!this._destroyed &&
					!this._filtered &&
					this.target.isConnected &&
					epoch === this._continuationEpoch
				) {
					const endCount = this.target.querySelectorAll("tr[lp-entity]").length;
					if (ok || endCount > 0) {
						this.loaded = true;
						this.target.setAttribute("loaded", "");
						this.setEmptyRowVisibility(endCount);
					}
					if (endCount !== startCount) {
						this._notifyRowsCommitted({ rowsChanged: true });
					}
				}
				return ok && !this._continuationRoute;
			} finally {
				this._drainingAll = false;
				this._drainPromise = null;
				if (!this._destroyed) {
					this._syncContinuationBar();
					if (
						hadFocus &&
						trigger?.isConnected &&
						!trigger.disabled &&
						(document.activeElement === document.body ||
							document.activeElement === null)
					) {
						trigger.focus({ preventScroll: true });
					}
				}
			}
		})();

		return this._drainPromise;
	}

	async updated(response: RequestResult) {
		this.invalidateUnfilteredSnapshot();
		const html = response.html || null;
		const rows = html?.querySelectorAll<HTMLTableRowElement>("tr[lp-entity]");
		if (rows?.length) this._updated.push(...rows);
		const append = html?.querySelector<HTMLTableRowElement>("tr[lp-load]");
		if (append?.dataset.lazy === "true") {
			this._setContinuationRoute(append.dataset.route || null);
			this.loaded = true;
			return null;
		}
		this._setContinuationRoute(null);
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
			!this._loadingMore &&
			!this._drainingAll &&
			this.loaded &&
			this.target.hasAttribute("loaded") &&
			!this.target.querySelector?.("tr[lp-load]:not([data-lazy='true'])")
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

	_rowCountElement() {
		const id = this.component?.elt?.id;
		if (!id) return null;
		return this.view?.elt?.querySelector<HTMLElement>(
			`[data-role='table-row-count'][data-for='${id}']`,
		);
	}

	_syncRowCount(loadedCount?: number, countEl = this._rowCountElement()) {
		if (!countEl) return;
		if (
			this.target.getAttribute("aria-busy") === "true" ||
			this.target.querySelector("tr[data-role='loading']")
		) {
			countEl.textContent = "";
			return;
		}
		const count =
			loadedCount ?? this.target.querySelectorAll("tr[lp-entity]").length;
		const hasMore = this.hasMore;
		const noun = this._kindNoun(count);
		if (this._filtered) {
			countEl.textContent = `${count} matching ${noun}`;
		} else if (hasMore) {
			countEl.textContent = `${count}+ ${noun}`;
		} else {
			countEl.textContent = `${count} ${noun}`;
		}
	}

	setEmptyRowVisibility(loadedCount?: number) {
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
		this._syncRowCount(loadedCount);
		this._syncContinuationBar(loadedCount);
		this._syncBackToTop();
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
			!this.target.hasAttribute("loaded") ||
			this.hasMore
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
		const lazyAppend = response.html.querySelector<HTMLTableRowElement>(
			"tr[lp-load][data-lazy='true']",
		);
		const nextLazyRoute = lazyAppend?.dataset.route || null;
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
			if (nextLazyRoute || this._continuationRoute) {
				this._continuationEpoch += 1;
				this._setContinuationRoute(nextLazyRoute);
			}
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
		this._continuationEpoch += 1;
		this._adoptLazyContinuation();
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
					continuationRoute: this._continuationRoute,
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
		this._continuationEpoch += 1;
		this._setContinuationRoute(null);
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

	async clearFilteredRows(): Promise<boolean> {
		if (!this._filtered) return !this._destroyed;
		if (this._destroyed) return false;
		this._filtered = false;
		this._continuationEpoch += 1;
		const epoch = this._continuationEpoch;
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
			this._setContinuationRoute(snapshot.continuationRoute);
			this._updated = [];
			this.loading = false;
			this.loaded = true;
			this.target.setAttribute("loaded", "");
			this.setEmptyRowVisibility();
			this._notifyRowsCommitted({ rowsChanged: true });
			return true;
		}

		this._setContinuationRoute(null);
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
			this._notifyRowsCommitted({ rowsChanged: true });
			return true;
		}

		const plural = this._kindNoun(2);
		const isStale = () =>
			this._destroyed ||
			this._filtered ||
			!this.target.isConnected ||
			epoch !== this._continuationEpoch;
		let nextLazyRoute: string | null = null;
		let failedRoute: string | null = null;
		let failedError: string | null = null;
		try {
			const { request } = await import("../../shared/request.ts");
			if (isStale()) return false;
			while (route) {
				const response: RequestResult | undefined = await request.get(route);
				if (isStale()) return false;
				const html: Document | null = response?.ok
					? asDocument(response.html)
					: null;
				if (!html) {
					failedRoute = route;
					failedError =
						response?.error || `Could not load ${plural}. Try again.`;
					break;
				}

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
				if (continuation?.dataset.lazy === "true") {
					nextLazyRoute = continuation.dataset.route || null;
					break;
				}
				route = continuation?.dataset.route || null;
			}
		} catch (error) {
			if (isStale()) return false;
			failedRoute = route;
			failedError = `Could not load ${plural}. Try again.`;
			captureError(error);
		}

		if (isStale()) return false;
		this.loading = false;
		if (failedRoute) {
			this._setContinuationRoute(failedRoute);
			this._continuationError = failedError;
			const hasRows = Boolean(this.target.querySelector("tr[lp-entity]"));
			if (hasRows) {
				this.loaded = true;
				this.target.setAttribute("loaded", "");
			} else {
				this.loaded = false;
				this.target.removeAttribute("loaded");
			}
			this._clearLoadingState();
			this._syncRowCount();
			this._syncContinuationBar();
			this._syncBackToTop();
			this._notifyRowsCommitted({ rowsChanged: true });
			return false;
		}
		this._setContinuationRoute(nextLazyRoute);
		this.loaded = true;
		this.target.setAttribute("loaded", "");
		this.setEmptyRowVisibility();
		this._notifyRowsCommitted({ rowsChanged: true });
		return true;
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
		this._continuationEpoch += 1;
		this._continuationRoute = null;
		this._continuationError = null;
		this._chunkPromise = null;
		this._drainPromise = null;
		this._removeContinuationBar();
		this._removeBackToTop();
		this._unfilteredSnapshot = null;
		for (const timer of this._completedTimers.values()) clearTimeout(timer);
		this._completedTimers.clear();
		this._completedSaves.clear();
		this._clearLoadingState();
		super.destroy();
	}
}
