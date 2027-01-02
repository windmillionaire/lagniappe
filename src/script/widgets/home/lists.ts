import {
	BaseList,
	type ListAttributes,
	listHtml,
} from "../../elements/base/baseList.ts";
import type { Modal } from "../../shared/modal.ts";
import { QueryLifecycle } from "../../shared/queryLifecycle.ts";
import { localStore } from "../../shared/storage.ts";
import { withTransition } from "../../shared/transitions.ts";
import type Core from "../../views/base/core.ts";

type HomeListAttributes = ListAttributes & {
	component: ListAttributes["component"] & { elt: HTMLElement; name: string };
	view: ListAttributes["view"] & {
		syncHomeSectionState?(component: HomeListAttributes["component"]): void;
	};
};

type ReportListAttributes = HomeListAttributes & {
	view: Pick<Core, "addFlash"> &
		Partial<Pick<Core, "ensureDeferredOperations">> &
		NonNullable<ConstructorParameters<typeof Modal>[0]> & {
			online: boolean;
			_refreshHomeWidget(
				component: HomeListAttributes["component"],
				widget: ToolReportList,
			): Promise<boolean>;
			refreshAutomations?(): Promise<void>;
		};
};

interface DeleteReportsResult {
	deleted: string[];
	skipped: string[];
	failed: string[];
	skipped_in_progress?: number;
}

const REPORT_FILTERS = ["active", "executed", "answers"] as const;
type ReportFilter = (typeof REPORT_FILTERS)[number];

const IN_PROGRESS_REPORT_STATUSES = new Set([
	"pending",
	"running",
	"revising",
	"undoing",
]);

const REPORT_DELETE_COPY: Record<
	ReportFilter,
	{
		button: string;
		title: string;
		singular: string;
		plural: string;
		tabSingular: string;
		tabPlural: string;
		detail: string;
		inProgressSingular: string;
		inProgressPlural: string;
	}
> = {
	active: {
		button: "Delete all active proposals",
		title: "Delete active proposals",
		singular: "proposal",
		plural: "proposals",
		tabSingular: "active proposal",
		tabPlural: "active proposals",
		detail:
			"Unexecuted proposals and report-only uploads will be deleted. Pages, tasks, and other workspace changes will remain.",
		inProgressSingular: "proposal",
		inProgressPlural: "proposals",
	},
	executed: {
		button: "Delete all executed proposals",
		title: "Delete executed proposals",
		singular: "proposal",
		plural: "proposals",
		tabSingular: "executed proposal",
		tabPlural: "executed proposals",
		detail:
			"Their reports and report-only uploads will be deleted. Pages, tasks, and other workspace changes will remain.",
		inProgressSingular: "proposal",
		inProgressPlural: "proposals",
	},
	answers: {
		button: "Delete all answers",
		title: "Delete answers",
		singular: "answer",
		plural: "answers",
		tabSingular: "answer",
		tabPlural: "answers",
		detail: "Their saved answers and report-only uploads will be deleted.",
		inProgressSingular: "answer",
		inProgressPlural: "answers",
	},
};

function isReportItemDeletable(report: DOMStringMap): boolean {
	if (report.status === "unavailable") return true;
	if (report.pending === "true") return false;
	if (report.status && IN_PROGRESS_REPORT_STATUSES.has(report.status)) {
		return false;
	}
	return true;
}

function isReportFilter(value: unknown): value is ReportFilter {
	return REPORT_FILTERS.some((filter) => filter === value);
}

function reportCategory(report: DOMStringMap): ReportFilter {
	if (report.outputKind === "answer") return "answers";
	return report.outputKind === "proposal" && report.status === "complete"
		? "executed"
		: "active";
}

function _listToggle(
	component: HomeListAttributes["component"],
	widgetName: string,
) {
	return component.elt.querySelector<HTMLButtonElement>(
		`[lp-show='${component.name}:${widgetName}'][data-toggle]`,
	);
}

function _syncEmptyCount(
	toggle: HTMLButtonElement | null,
	widgetName: string,
	empty: boolean,
) {
	const indicator = toggle?.querySelector<HTMLElement>(
		`[data-indicator='${widgetName}']`,
	);
	if (!indicator) return;

	const wasEmpty = indicator.dataset.empty === "true";
	indicator.dataset.empty = empty ? "true" : "false";
	indicator.classList.toggle("hidden", !empty);
	indicator.classList.toggle("font-bold", empty);
	if (empty) {
		indicator.textContent = "0";
	} else if (wasEmpty) {
		indicator.textContent = "";
	}
}

function _syncReportCount(
	toggle: HTMLButtonElement | null,
	widgetName: string,
	count: number,
) {
	const indicator = toggle?.querySelector<HTMLElement>(
		`[data-indicator='${widgetName}']`,
	);
	if (!indicator) return;

	indicator.dataset.empty = count === 0 ? "true" : "false";
	indicator.classList.remove("hidden");
	indicator.classList.add("flex", "font-bold", "tabular-nums");
	indicator.textContent = String(count);
}

/**
 * Shared loading lifecycle for simple home collection lists.
 *
 */
class LoadedHomeList extends BaseList {
	static unlockToggleWhenPopulated = false;
	static disableToggleWhenUnavailable = false;

	declare component: HomeListAttributes["component"];
	declare _listToggle: HTMLButtonElement | null;

	constructor(attributes: HomeListAttributes) {
		super(attributes);
		this._listToggle = _listToggle(this.component, this.name);
	}

	_syncUnavailableToggle() {
		const ListClass = this.constructor as typeof LoadedHomeList;
		if (!ListClass.disableToggleWhenUnavailable || !this._listToggle) {
			return;
		}

		const unavailable = this.itemCount === 0 && !this.target.dataset.ifEmpty;
		this._listToggle.disabled = unavailable;
		this._listToggle.classList.toggle("opacity-50", unavailable);
		_syncEmptyCount(this._listToggle, this.name, unavailable);
	}

	_syncToggleState() {
		this._syncUnavailableToggle();
		const ListClass = this.constructor as typeof LoadedHomeList;
		if (
			ListClass.unlockToggleWhenPopulated &&
			this.itemCount > 0 &&
			this._listToggle
		) {
			this._listToggle.classList.remove("opacity-50", "pointer-events-none");
		}
		this.target.setAttribute("loaded", "");
	}

	onAfterCommitRefresh() {
		this._syncToggleState();
	}

	postreconcile() {
		super.postreconcile();
		this._syncToggleState();
	}
}

export class HomeProjectList extends LoadedHomeList {
	static disableToggleWhenUnavailable = true;
}

export class HomeCategoryList extends LoadedHomeList {
	static disableToggleWhenUnavailable = true;
}

export class HomePageList extends LoadedHomeList {
	static unlockToggleWhenPopulated = true;
	static disableToggleWhenUnavailable = true;

	created(response: unknown) {
		super.created(response);
		const created = this._created[0];
		if (!created) return;
		const link = created.querySelector<HTMLAnchorElement>(
			"a[data-kind='page'][href], a[href^='/pages/']",
		);
		const name = link?.textContent?.trim() || "";
		const href = link?.getAttribute("href") || "";
		this._setPageFeedback(name, href);
	}

	_setPageFeedback(name: string, href: string) {
		const banner = this.component.elt.querySelector<HTMLElement>(
			"[data-role='page-feedback']",
		);
		if (!banner) return;
		const text = banner.querySelector<HTMLElement>(
			"[data-role='page-feedback-text']",
		);
		const link = banner.querySelector<HTMLAnchorElement>(
			"[data-role='page-feedback-link']",
		);
		if (!name || !href) {
			banner.dataset.visible = "false";
			if (text) text.textContent = "";
			return;
		}
		if (text) text.textContent = `Created "${name}".`;
		if (link) link.href = href;
		banner.dataset.visible = "true";
	}
}

export class IngressList extends LoadedHomeList {
	static unlockToggleWhenPopulated = true;
}

function parseSavedReportFilter(saved: unknown): ReportFilter {
	if (isReportFilter(saved)) return saved;
	if (Array.isArray(saved)) {
		const valid = saved.filter(isReportFilter);
		if (valid.length === 1) return valid[0];
		if (valid.includes("active")) return "active";
		if (valid.length > 0) return valid[0];
	}
	return "active";
}

export class ToolReportList extends BaseList {
	declare component: ReportListAttributes["component"];
	declare view: ReportListAttributes["view"];
	declare _listToggle: HTMLButtonElement | null;
	declare _baseRoute?: string;
	declare _refreshLifecycle: QueryLifecycle;
	declare storageKey: string;
	declare filter: ReportFilter;
	declare showConnectorRuns: boolean;
	declare _deleteMessage: string;
	declare _deleteModal?: Modal;
	declare _openingDelete?: boolean;
	declare _deleting?: boolean;
	declare _watchedPendingKeys: Set<string>;
	declare _watchedAnswersBaseline: number;

	constructor(attributes: ReportListAttributes) {
		super(attributes);
		this._listToggle = _listToggle(this.component, this.name);
		this._refreshLifecycle = new QueryLifecycle();
		this.storageKey = `home-report-filters:${this.component.elt.dataset.reportUser}`;
		const saved = localStore.getJSON(this.storageKey);
		this.filter = parseSavedReportFilter(saved);
		this.showConnectorRuns = this.target?.dataset?.includeConnectors === "true";
		this._click = this._click.bind(this);
		this._change = this._change.bind(this);
		this._deleteMessage = "";
		this._watchedPendingKeys = new Set();
		this._watchedAnswersBaseline = 0;
	}

	get route(): string | undefined {
		const base = this._baseRoute ?? this.target?.dataset.route;
		if (!base) return base;
		const [pathname, query = ""] = base.split("?", 2);
		const params = new URLSearchParams(query);
		params.set("filters", this.filter || "active");
		if (this.showConnectorRuns) {
			params.set("connectors", "1");
		} else {
			params.delete("connectors");
		}
		return `${pathname}?${params.toString()}`;
	}

	set route(value: string | undefined) {
		this._baseRoute = value;
	}

	get serverFiltered(): boolean {
		return this.target.dataset.serverFiltered === "true";
	}

	get totalReportCount(): number {
		const raw = this.target.dataset.totalReports;
		if (raw !== undefined && /^\d+$/.test(raw)) {
			return Number.parseInt(raw, 10);
		}
		return this.itemCount;
	}

	init() {
		this.component.elt.addEventListener("click", this._click);
		this.component.elt.addEventListener("change", this._change);
		this._renderFilters();
		_syncReportCount(this._listToggle, this.name, this.totalReportCount);
	}

	get reportItems() {
		return Array.from(
			this.target.querySelectorAll<HTMLLIElement>(
				"li[lp-entity][data-kind='report']",
			),
		);
	}

	get itemCount() {
		return this.reportItems.length;
	}

	get isPaginated() {
		return Boolean(
			this.target.querySelector?.(
				"[lp-control='next'], [lp-control='previous']",
			),
		);
	}

	created(response: unknown) {
		super.created(response);
		const items =
			listHtml(response)?.querySelectorAll<HTMLLIElement>(
				"li[lp-entity][data-kind='report']",
			) || [];
		if (items.length) {
			this.filter = reportCategory(items[0].dataset);
			localStore.setJSON(this.storageKey, this.filter);
			for (const item of items) {
				if (item.dataset.status === "pending" && item.dataset.key) {
					this._watchedPendingKeys.add(item.dataset.key);
					this._watchedAnswersBaseline =
						this._serverCategoryCount("answers") ?? 0;
				}
			}
			if (this.serverFiltered && this._created.length) {
				this.target.dataset.totalReports = String(
					this.totalReportCount + this._created.length,
				);
				for (const item of this._created) {
					const category = reportCategory(item.dataset);
					const option = this.target.querySelector<HTMLElement>(
						`[data-role='report-filter'][data-filter='${category}']`,
					);
					if (
						option?.dataset.totalCount &&
						/^\d+$/.test(option.dataset.totalCount)
					) {
						option.dataset.totalCount = String(
							Number.parseInt(option.dataset.totalCount, 10) + 1,
						);
					}
					if (
						isReportItemDeletable(item.dataset) &&
						option?.dataset.deletableCount &&
						/^\d+$/.test(option.dataset.deletableCount)
					) {
						option.dataset.deletableCount = String(
							Number.parseInt(option.dataset.deletableCount, 10) + 1,
						);
					}
				}
			}
		}
	}

	_serverCategoryCount(category: ReportFilter): number | null {
		const option = this.target.querySelector<HTMLElement>(
			`[data-role='report-filter'][data-filter='${category}']`,
		);
		const raw = option?.dataset.totalCount;
		if (raw !== undefined && /^\d+$/.test(raw)) {
			return Number.parseInt(raw, 10);
		}
		return null;
	}

	_serverDeletableCount(category: ReportFilter): number | null {
		const option = this.target.querySelector<HTMLElement>(
			`[data-role='report-filter'][data-filter='${category}']`,
		);
		const raw = option?.dataset.deletableCount;
		if (raw !== undefined && /^\d+$/.test(raw)) {
			return Number.parseInt(raw, 10);
		}
		return null;
	}

	get hasMoreReports(): boolean {
		return this.target.dataset.hasMoreReports === "true";
	}

	_followWatchedPending(): boolean {
		if (!this._watchedPendingKeys.size || this.filter !== "active")
			return false;
		const itemsByKey = new Map<string, HTMLLIElement>();
		for (const item of this.reportItems) {
			if (item.dataset.key) itemsByKey.set(item.dataset.key, item);
		}
		let switchedInline = false;
		let missingCount = 0;
		for (const key of [...this._watchedPendingKeys]) {
			const item = itemsByKey.get(key);
			if (!item) {
				missingCount += 1;
				continue;
			}
			if (reportCategory(item.dataset) === "answers") {
				this._watchedPendingKeys.delete(key);
				switchedInline = true;
			} else if (item.dataset.status !== "pending") {
				this._watchedPendingKeys.delete(key);
			}
		}
		if (switchedInline) {
			this.filter = "answers";
			localStore.setJSON(this.storageKey, this.filter);
			return false;
		}
		if (missingCount > 0 && this.serverFiltered) {
			const answersCount = this._serverCategoryCount("answers") ?? 0;
			if (answersCount > this._watchedAnswersBaseline) {
				for (const key of [...this._watchedPendingKeys]) {
					if (!itemsByKey.has(key)) this._watchedPendingKeys.delete(key);
				}
				this.filter = "answers";
				localStore.setJSON(this.storageKey, this.filter);
				return true;
			}
		}
		return false;
	}

	_matchesResponseFilter(response: unknown): boolean {
		const html = listHtml(response);
		const nextTarget = html?.querySelector<HTMLElement>(
			`[data-widget='${this.name}']`,
		);
		if (!nextTarget) return true;
		const responseFilter = nextTarget.dataset.filter;
		if (isReportFilter(responseFilter) && responseFilter !== this.filter) {
			return false;
		}
		if (this.serverFiltered) {
			const responseConnectors = nextTarget.dataset.includeConnectors;
			if (
				(responseConnectors === "true" || responseConnectors === "false") &&
				(responseConnectors === "true") !== this.showConnectorRuns
			) {
				return false;
			}
		}
		return true;
	}

	override _prepareTargetSwap(response: unknown): (() => void) | null {
		if (!this._matchesResponseFilter(response)) return null;
		return super._prepareTargetSwap(response);
	}

	_selectFilter(value: ReportFilter) {
		if (value === this.filter) return;
		this._watchedPendingKeys.clear();
		this.resetPagination();
		this._refreshLifecycle.invalidate();
		this.filter = value;
		localStore.setJSON(this.storageKey, this.filter);
		if (this.serverFiltered && this.view.online) {
			this._syncFilterButtons();
			void this.view._refreshHomeWidget(this.component, this);
		} else {
			void withTransition(() => this._renderFilters(), {
				label: "reports:filter",
			});
		}
	}

	_change(event: Event) {
		if (!(event.target instanceof HTMLInputElement)) return;
		if (
			event.target.type === "checkbox" &&
			event.target.dataset.role === "show-connector-runs" &&
			this.target.contains(event.target)
		) {
			this._toggleConnectorRuns(event.target.checked);
			return;
		}
		if (event.target.type !== "radio" || event.target.name !== "report-filter")
			return;
		const filter = event.target.closest<HTMLElement>(
			"[data-role='report-filter']",
		);
		const value = filter?.dataset.filter ?? event.target.value;
		if (filter && this.target.contains(filter) && isReportFilter(value)) {
			this._selectFilter(value);
		}
	}

	_toggleConnectorRuns(show: boolean) {
		if (this.showConnectorRuns === show) return;
		this.resetPagination();
		this._refreshLifecycle.invalidate();
		this.showConnectorRuns = show;
		this.target.dataset.includeConnectors = String(show);
		if (this.serverFiltered && this.view.online) {
			void this.view._refreshHomeWidget(this.component, this);
		} else {
			void withTransition(() => this._renderFilters(), {
				label: "reports:connectors",
			});
		}
	}

	_click(event: Event) {
		if (!(event.target instanceof Element)) return;
		const clear = event.target.closest<HTMLButtonElement>(
			"[data-role='delete-reports']",
		);
		if (clear && this.target.contains(clear)) void this._openDelete(clear);
	}

	_syncFilterButtons(counts?: Record<ReportFilter, number>) {
		const useServerCounts = this.serverFiltered;
		for (const option of this.target.querySelectorAll<HTMLElement>(
			"[data-role='report-filter']",
		)) {
			const filter = option.dataset.filter;
			if (!isReportFilter(filter)) continue;
			const isSelected = this.filter === filter;
			option.dataset.active = String(isSelected);
			const radio = option.querySelector<HTMLInputElement>(
				"input[type='radio']",
			);
			if (radio) radio.checked = isSelected;
			const count = option.querySelector("[data-role='report-count']");
			if (count) {
				const serverCount = option.dataset.totalCount;
				if (
					useServerCounts &&
					serverCount !== undefined &&
					/^\d+$/.test(serverCount)
				) {
					count.textContent = serverCount;
				} else if (counts) {
					count.textContent = String(counts[filter]);
				}
			}
		}
	}

	_renderFilters() {
		const counts = { active: 0, executed: 0, answers: 0 };
		const domDeletable = { active: 0, executed: 0, answers: 0 };
		let domHiddenConnectors = 0;
		let visible = 0;
		for (const item of this.reportItems) {
			const category = reportCategory(item.dataset);
			const isRoutineQuietConnector =
				category === "executed" && item.dataset.quietConnector === "true";
			if (isRoutineQuietConnector) {
				domHiddenConnectors += 1;
				if (!this.showConnectorRuns) {
					item.hidden = true;
					continue;
				}
			}
			counts[category]++;
			if (isReportItemDeletable(item.dataset)) {
				domDeletable[category]++;
			}
			item.hidden = category !== this.filter;
			if (!item.hidden) visible++;
		}
		this._syncFilterButtons(counts);
		const rawServerHidden = this.target.dataset.hiddenConnectorCount;
		const serverHiddenConnectors =
			rawServerHidden !== undefined && /^\d+$/.test(rawServerHidden)
				? Number.parseInt(rawServerHidden, 10)
				: 0;
		const connectorCount = this.serverFiltered
			? serverHiddenConnectors
			: domHiddenConnectors;
		const connectorToggle = this.target.querySelector<HTMLElement>(
			"[data-role='connector-reports-toggle']",
		);
		if (connectorToggle) {
			const showToggle =
				this.filter === "executed" &&
				(connectorCount > 0 || this.showConnectorRuns);
			connectorToggle.hidden = !showToggle;
			const checkbox = connectorToggle.querySelector<HTMLInputElement>(
				"input[data-role='show-connector-runs']",
			);
			if (checkbox) checkbox.checked = this.showConnectorRuns;
			const labelSpan =
				connectorToggle.querySelector<HTMLElement>("label > span");
			if (labelSpan) {
				labelSpan.textContent =
					connectorCount > 0
						? `Show connector runs (${connectorCount})`
						: "Show connector runs";
			}
		}
		const paginated = this.isPaginated;
		const empty = this.target.querySelector<HTMLElement>(
			"[data-role='report-empty']",
		);
		if (empty) {
			empty.hidden = visible > 0;
			const suffix = paginated ? " on this page." : ".";
			empty.textContent =
				this.totalReportCount === 0 && !paginated
					? "No plans or answers yet."
					: `${
							{
								active: "No active proposals",
								executed: "No executed proposals",
								answers: "No answers",
							}[this.filter]
						}${suffix}`;
		}
		const deletableInTab =
			(this.serverFiltered ? this._serverDeletableCount(this.filter) : null) ??
			domDeletable[this.filter];
		const clear = this.target.querySelector<HTMLButtonElement>(
			"[data-role='delete-reports']",
		);
		if (clear) {
			clear.hidden = !(deletableInTab > 0);
			clear.disabled = Boolean(this._deleting);
			const clearLabel = clear.querySelector?.(
				"[data-role='delete-reports-label']",
			);
			if (clearLabel) {
				clearLabel.textContent = REPORT_DELETE_COPY[this.filter].button;
			}
		}
		const result = this.target.querySelector<HTMLElement>(
			"[data-role='report-delete-result']",
		);
		if (result) {
			result.textContent = this._deleteMessage;
			result.hidden = !this._deleteMessage;
		}
	}

	async onDeleteLoadError(status?: number) {
		if (this._destroyed) return;
		this._deleteMessage =
			status === 404
				? "This report is no longer available."
				: "Could not open the delete dialog. Please try again.";
		this._renderFilters();
		if (status === 404) {
			await this.view._refreshHomeWidget(this.component, this);
		}
	}

	_syncReportState() {
		this.target.dataset.visible = Boolean(
			this.visible || this.component.active === this,
		).toString();
		const needsAnswerRefresh = this._followWatchedPending();
		this._renderFilters();
		if (needsAnswerRefresh && this.view.online) {
			void this.view._refreshHomeWidget(this.component, this);
		}
		void this.view.ensureDeferredOperations?.().then((manager) => {
			if (!this._destroyed) manager?.scan(this.target);
		});
		_syncReportCount(this._listToggle, this.name, this.totalReportCount);
		if (this.totalReportCount > 0 && this._listToggle) {
			this._listToggle.classList.remove("opacity-50", "pointer-events-none");
		}
		this.target.setAttribute("loaded", "");
	}

	onAfterCommitRefresh() {
		this._syncReportState();
	}

	postreconcile() {
		const created = this._created;
		this._created = [];
		super.postreconcile();
		if (created.length) {
			this.target
				.querySelector("[data-role='report-items']")
				?.prepend(...created);
			for (const item of created) this.view.addFlash(item);
		}
		this._syncReportState();
	}

	async _openDelete(trigger: HTMLButtonElement) {
		if (this._openingDelete || this._deleting || this._deleteModal?.modal)
			return;
		const category = this.filter;
		if (!this.view.online) {
			this._deleteMessage = "Connect to the server to delete reports.";
			this._renderFilters();
			return;
		}
		const tabItems = this.reportItems.filter((item) => {
			if (reportCategory(item.dataset) !== category) return false;
			if (
				category === "executed" &&
				!this.showConnectorRuns &&
				item.dataset.quietConnector === "true"
			) {
				return false;
			}
			return true;
		});
		const visibleKeys = tabItems
			.filter((item) => isReportItemDeletable(item.dataset))
			.map((item) => item.dataset.key)
			.filter((key): key is string => Boolean(key));
		const totalInTab =
			(this.serverFiltered ? this._serverCategoryCount(category) : null) ??
			tabItems.length;
		const deletableInTab =
			(this.serverFiltered ? this._serverDeletableCount(category) : null) ??
			visibleKeys.length;
		const route = trigger.dataset.route;
		if (deletableInTab <= 0 || !route) return;
		const element = this.target
			.querySelector<HTMLTemplateElement>(
				"[data-role='report-delete-template']",
			)
			?.content.querySelector("#modal")
			?.cloneNode(true);
		if (!(element instanceof HTMLElement)) return;
		const content = element.querySelector("#modal-content");
		const title = element.querySelector("#report-delete-title");
		const description = element.querySelector(
			"[data-role='report-delete-description']",
		);
		const confirm = element.querySelector<HTMLButtonElement>(
			"[data-role='confirm-delete-reports']",
		);
		const confirmLabel = confirm?.querySelector("[data-role='text']");
		if (!content || !description || !confirm || !confirmLabel) return;
		this._openingDelete = true;
		try {
			const { Modal } = await import("../../shared/modal.ts");
			if (this._destroyed) return;
			this._deleteModal?.destroy();
			const modal = new Modal(this.view, trigger);
			this._deleteModal = modal;
			const copy = REPORT_DELETE_COPY[category];
			const hasMore = this.hasMoreReports;
			const isSingle = deletableInTab === 1 && !hasMore;
			const countText = hasMore ? `${deletableInTab}+` : String(deletableInTab);
			const inProgressCount = Math.max(0, totalInTab - deletableInTab);
			if (title) title.textContent = copy.title;
			const lead = isSingle
				? `Delete 1 ${copy.tabSingular}?`
				: `Delete all ${countText} ${copy.tabPlural}?`;
			const inProgressNote =
				inProgressCount > 0
					? ` ${inProgressCount} in-progress ${inProgressCount === 1 ? copy.inProgressSingular : copy.inProgressPlural} will not be deleted.`
					: "";
			description.textContent = `${lead} ${copy.detail}${inProgressNote}`;
			confirmLabel.textContent = `Delete ${countText} ${isSingle ? copy.singular : copy.plural}`;
			confirm.addEventListener("click", () => {
				void this._deleteReports(category, visibleKeys, route, modal);
			});
			await modal.attach(element);
			const activeModal = modal.modal;
			const closeBtn =
				activeModal?.querySelector<HTMLElement>("[lp-control='close']") ??
				confirm;
			closeBtn.focus();
			requestAnimationFrame(() => {
				if (
					this._destroyed ||
					this._deleteModal !== modal ||
					!activeModal?.isConnected
				)
					return;
				if (!activeModal.contains(document.activeElement)) closeBtn.focus();
			});
		} finally {
			this._openingDelete = false;
		}
	}

	async _deleteReports(
		category: ReportFilter,
		visibleKeys: string[],
		route: string,
		modal: Pick<Modal, "modal" | "remove" | "setBusy">,
	) {
		if (this._deleting) return;
		const confirm = modal.modal?.querySelector<HTMLButtonElement>(
			"[data-role='confirm-delete-reports']",
		);
		const error = modal.modal?.querySelector<HTMLElement>(
			"[data-role='report-delete-error']",
		);
		const status = modal.modal?.querySelector<HTMLElement>(
			"[data-role='delete-status']",
		);
		const spinner = confirm?.querySelector<HTMLElement>("#spinner");
		if (!confirm || !error || !spinner) return;
		this._deleting = true;
		confirm.disabled = true;
		spinner.dataset.visible = "true";
		error.hidden = true;
		if (status) {
			status.textContent = "";
			status.hidden = true;
		}
		modal.setBusy?.(true);
		const slowTimer = setTimeout(() => {
			if (this._deleting && status) {
				status.textContent = "Deleting… this may take a moment.";
				status.hidden = false;
			}
		}, 2000);
		this._renderFilters();
		try {
			const { request } = await import("../../shared/request.ts");
			const snapshotAt = this.target.dataset.snapshotAt || null;
			const response = await request.delete<DeleteReportsResult>(
				route,
				{
					category,
					before: snapshotAt,
					visible_keys: visibleKeys,
					...(category === "executed"
						? { include_connectors: this.showConnectorRuns }
						: {}),
				},
				{ replaceErrorPage: false },
			);
			clearTimeout(slowTimer);
			if (status) {
				status.textContent = "";
				status.hidden = true;
			}
			if (!response?.ok)
				throw new Error(
					response?.error || "Reports could not be deleted. Please try again.",
				);
			const deleted = new Set(response.deleted || []);
			const skipped = response.skipped?.length || 0;
			const skippedInProgress = Number(response.skipped_in_progress || 0);
			const failed = response.failed?.length || 0;
			this._deleteMessage = [
				skippedInProgress
					? `${skippedInProgress} in-progress ${skippedInProgress === 1 ? "item was" : "items were"} kept.`
					: "",
				skipped ? `${skipped} no longer eligible or already deleted.` : "",
				failed ? `${failed} could not be deleted. Please try again.` : "",
			]
				.filter(Boolean)
				.join(" ");
			modal.setBusy?.(false);
			await modal.remove();
			if (this._destroyed) return;
			this.resetPagination();
			await withTransition(
				() => {
					for (const item of this.reportItems) {
						const key = item.dataset.key;
						if (key && deleted.has(key)) item.remove();
					}
					this.postreconcile();
				},
				{ label: "reports:delete-bulk" },
			);
			await this.view._refreshHomeWidget(this.component, this);
			if (category === "active") {
				await this.view.refreshAutomations?.();
			}
		} catch (caught) {
			clearTimeout(slowTimer);
			if (status) {
				status.textContent = "";
				status.hidden = true;
			}
			modal.setBusy?.(false);
			this._deleteMessage =
				caught instanceof Error && caught.message
					? caught.message
					: "Reports could not be deleted. Please try again.";
			if (modal.modal) {
				error.textContent = this._deleteMessage;
				error.hidden = false;
				confirm.disabled = false;
			}
		} finally {
			clearTimeout(slowTimer);
			spinner.dataset.visible = "false";
			this._deleting = false;
			if (!this._destroyed) this._renderFilters();
		}
	}

	destroy() {
		if (this._destroyed) return;
		this._refreshLifecycle.destroy();
		this.component.elt.removeEventListener("click", this._click);
		this.component.elt.removeEventListener("change", this._change);
		this._deleteModal?.destroy();
		super.destroy();
	}
}

export class StarredList extends BaseList {
	declare component: HomeListAttributes["component"];
	declare view: HomeListAttributes["view"];
	declare _listToggle: HTMLButtonElement | null;

	constructor(attributes: HomeListAttributes) {
		super(attributes);
		this._listToggle = _listToggle(this.component, this.name);
	}

	get countElt() {
		return this.component.elt.querySelector("[data-role='starred-count']");
	}

	_syncStarredState() {
		const count = this.countElt;
		if (count) count.textContent = String(this.itemCount);
		this._listToggle?.classList.toggle("opacity-50", this.itemCount === 0);
		this._listToggle?.classList.toggle(
			"pointer-events-none",
			this.itemCount === 0,
		);
		if (this.itemCount === 0) {
			this.target.dataset.visible = "false";
			if (this.component.active === this) {
				this.component.active = null;
			}
			this._listToggle?.setAttribute("aria-expanded", "false");
			this.view.syncHomeSectionState?.(this.component);
		}
		this.target.setAttribute("loaded", "");
	}

	onAfterCommitRefresh() {
		this._syncStarredState();
	}

	postreconcile() {
		super.postreconcile();
		this._syncStarredState();
	}
}
