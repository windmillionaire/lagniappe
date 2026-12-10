import {
	EmbeddedTable,
	type EmbeddedTableAttributes,
} from "../elements/base/baseTable.ts";

import type {
	EmbeddedTableVisibility,
	ExpandedTableView,
} from "../elements/embeddedTable.ts";
import { captureError } from "../shared/errors.ts";
import { request } from "../shared/request.ts";
import type { RequestResult } from "../types/api";

type TaskHistoryComponent = { name: string };
type TaskHistoryAttributes = EmbeddedTableAttributes<
	ExpandedTableView,
	TaskHistoryComponent
>;

export class TaskHistory extends EmbeddedTable<
	ExpandedTableView,
	TaskHistoryComponent
> {
	declare _updated: HTMLElement | null;
	declare _visibilities: EmbeddedTableVisibility[];
	declare _loadingPage: boolean;
	declare _onHistoryClick: (event: MouseEvent) => void;

	constructor(attributes: TaskHistoryAttributes) {
		super(attributes);
		this._updated = null;
		this._visibilities = [];
		this._loadingPage = false;
		this._onHistoryClick = this._handleHistoryClick.bind(this);
	}

	init() {
		super.init();
		this.target.addEventListener("click", this._onHistoryClick);
	}

	get table() {
		return this.target.querySelector("[data-role='table']");
	}

	async updated(response: RequestResult) {
		this._updated =
			(response.html || null)?.querySelector<HTMLElement>(
				"[data-role='completion-history']",
			) ?? null;
	}

	_clearVisibilities() {
		for (const visibility of this._visibilities) {
			visibility.destroy();
		}
		this._visibilities = [];
		this._visibility = null;
	}

	postreconcile() {
		if (!this._updated) return;

		this._clearVisibilities();
		this.visible = true;
		this.target.dataset.visible = "true";
		this.table?.replaceChildren(this._updated);
		this._updated.dataset.visible = "true";
		for (const table of this._updated.querySelectorAll("table")) {
			table.dataset.visible = "true";
			const visibility = this.createVisibility(
				table,
				`columns-${this.component.name}-history`,
			);
			if (visibility) this._visibilities.push(visibility);
		}
		this._updated = null;
	}

	_handleHistoryClick(event: MouseEvent) {
		const button =
			event.target instanceof Element
				? event.target.closest<HTMLButtonElement>(
						"button[data-role='history-page'][data-route]",
					)
				: null;
		if (!button || button.disabled || this._loadingPage) return;
		const route = button.dataset.route;
		if (!route) return;

		event.preventDefault();
		event.stopPropagation();
		void this._loadPage(route);
	}

	async _loadPage(route: string) {
		this._loadingPage = true;
		const historyEl = this.target.querySelector<HTMLElement>(
			"[data-role='completion-history']",
		);
		historyEl?.setAttribute("aria-busy", "true");
		try {
			const response = await request.get(route);
			if (!response?.html) return;
			await this.updated(response);
			this.postreconcile();
		} catch (error) {
			captureError(error, this.target);
		} finally {
			this._loadingPage = false;
			this.target
				.querySelector<HTMLElement>("[data-role='completion-history']")
				?.removeAttribute("aria-busy");
		}
	}

	destroy() {
		this._clearVisibilities();
		this.target.removeEventListener("click", this._onHistoryClick);
		super.destroy();
	}
}
