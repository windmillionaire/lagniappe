import { request } from "../shared/request.ts";
import { withTransition } from "../shared/transitions.ts";
import ShellView from "./base/shell.ts";

interface RunDiagnostic {
	schema_version: number;
	job_id: string;
	telemetry_id: string | null;
	operation: object;
	ai_generations: object[];
	ai_record_query_limit: number;
	ai_records_may_be_truncated: boolean;
}

export default class Analytics extends ShellView {
	declare _analyticsToggle?: EventListener;
	declare _analyticsKeydown?: EventListener;
	declare _analyticsBeforeMatch?: EventListener;

	async init() {
		await super.init();
		if (!this._analyticsToggle) {
			this._analyticsToggle = (event) => {
				const group = event.target as HTMLDetailsElement | null;
				if (
					group?.matches?.("details[data-role='analytics-prefix']") &&
					group.open
				) {
					void this._loadGroup(group);
				}
			};
			this.elt.addEventListener("toggle", this._analyticsToggle, true);
		}
		if (!this._analyticsKeydown) {
			this._analyticsKeydown = (event) => {
				this._onKeydown(event as KeyboardEvent);
			};
			this.elt.addEventListener("keydown", this._analyticsKeydown);
		}
		if (!this._analyticsBeforeMatch) {
			this._analyticsBeforeMatch = (event) => {
				const target = event.target as Element | null;
				const panel = target?.closest?.<HTMLElement>(
					"[data-role='analytics-panel'][data-tab-panel]",
				);
				const tabId = panel?.dataset.tabPanel;
				if (tabId) {
					void this._selectTab(tabId, { focus: false, syncUrl: true });
				}
			};
			this.elt.addEventListener(
				"beforematch",
				this._analyticsBeforeMatch,
				true,
			);
		}
		return this;
	}

	destroy() {
		if (this._analyticsToggle) {
			this.elt.removeEventListener("toggle", this._analyticsToggle, true);
		}
		if (this._analyticsKeydown) {
			this.elt.removeEventListener("keydown", this._analyticsKeydown);
		}
		if (this._analyticsBeforeMatch) {
			this.elt.removeEventListener(
				"beforematch",
				this._analyticsBeforeMatch,
				true,
			);
		}
		super.destroy();
	}

	_tabs(): HTMLButtonElement[] {
		return Array.from(
			this.elt.querySelectorAll<HTMLButtonElement>(
				"[data-role='analytics-tab'][data-tab]",
			),
		);
	}

	_panels(): HTMLElement[] {
		return Array.from(
			this.elt.querySelectorAll<HTMLElement>(
				"[data-role='analytics-panel'][data-tab-panel]",
			),
		);
	}

	_onKeydown(event: KeyboardEvent) {
		const target = event.target as Element | null;
		const tab = target?.closest?.<HTMLButtonElement>(
			"[data-role='analytics-tab'][data-tab]",
		);
		if (!tab || !this.elt.contains(tab)) return;
		const tabs = this._tabs();
		if (tabs.length < 2) return;
		const currentIndex = tabs.indexOf(tab);
		if (currentIndex < 0) return;

		let nextIndex = -1;
		if (event.key === "ArrowRight") {
			nextIndex = (currentIndex + 1) % tabs.length;
		} else if (event.key === "ArrowLeft") {
			nextIndex = (currentIndex - 1 + tabs.length) % tabs.length;
		} else if (event.key === "Home") {
			nextIndex = 0;
		} else if (event.key === "End") {
			nextIndex = tabs.length - 1;
		}
		if (nextIndex < 0) return;

		event.preventDefault();
		const nextTab = tabs[nextIndex];
		const nextId = nextTab?.dataset.tab;
		if (nextId) {
			void this._selectTab(nextId, { focus: true, syncUrl: true });
		}
	}

	async _selectTab(
		tabId: string,
		{
			focus = false,
			syncUrl = true,
		}: { focus?: boolean; syncUrl?: boolean } = {},
	) {
		const tabs = this._tabs();
		const panels = this._panels();
		const selectedTab = tabs.find(
			(candidate) => candidate.dataset.tab === tabId,
		);
		const selectedPanel = panels.find(
			(panel) => panel.dataset.tabPanel === tabId,
		);
		if (!selectedTab || !selectedPanel) return;

		await withTransition(
			() => {
				this.elt.dataset.activeTab = tabId;
				for (const tab of tabs) {
					const active = tab === selectedTab;
					tab.setAttribute("aria-selected", active ? "true" : "false");
					tab.tabIndex = active ? 0 : -1;
					tab.toggleAttribute("focusgroupstart", active);
				}
				for (const panel of panels) {
					if (panel === selectedPanel) {
						panel.removeAttribute("hidden");
					} else {
						// Only loaded panels can participate in Find after init.
						panel.setAttribute(
							"hidden",
							panel.dataset.loaded === "true" ? "until-found" : "",
						);
					}
				}
				for (const link of this.elt.querySelectorAll<HTMLAnchorElement>(
					"[data-role='analytics-period-link']",
				)) {
					try {
						const url = new URL(link.href, window.location.origin);
						url.searchParams.set("tab", tabId);
						link.href = `${url.pathname}${url.search}`;
					} catch {
						// Ignore malformed links.
					}
				}
			},
			{ label: "analytics:select-tab" },
		);

		if (this._destroyed || this.elt.dataset.activeTab !== tabId) return;
		if (selectedPanel.dataset.loaded !== "true") {
			void this._loadPanel(selectedPanel);
		}
		selectedTab.scrollIntoView?.({
			block: "nearest",
			inline: "nearest",
		});
		if (focus) selectedTab.focus();

		if (syncUrl && typeof window.history?.replaceState === "function") {
			try {
				const url = new URL(window.location.href);
				url.searchParams.set("tab", tabId);
				window.history.replaceState(
					window.history.state,
					"",
					`${url.pathname}${url.search}${url.hash}`,
				);
			} catch {
				// Ignore history updates in non-standard environments.
			}
		}
	}

	async _loadPanel(panel: HTMLElement) {
		const route = panel.dataset.route;
		if (!route || panel.hasAttribute("aria-busy")) return;

		panel.setAttribute("aria-busy", "true");
		delete panel.dataset.loaded;
		const status = document.createElement("p");
		status.setAttribute("role", "status");
		status.textContent = "Loading analytics…";
		panel.replaceChildren(status);
		try {
			const response = await request.get(route, null, {
				replaceErrorPage: false,
			});
			if (this._destroyed || !this.elt.contains(panel)) return;
			const source =
				response?.ok && response.html
					? response.html.getElementById(panel.id)
					: null;
			if (source?.dataset.loaded !== "true" || source.dataset.route !== route) {
				throw new Error("Missing analytics panel");
			}
			// A late response may fill its own panel, never select it.
			panel.replaceChildren(...source.childNodes);
			panel.dataset.loaded = "true";
			if (panel.hasAttribute("hidden")) {
				panel.setAttribute("hidden", "until-found");
			}
		} catch {
			status.textContent = "Unable to load this tab. ";
			const retry = document.createElement("button");
			retry.type = "button";
			retry.className = "font-semibold underline";
			retry.textContent = "Retry";
			retry.addEventListener("click", () => void this._loadPanel(panel));
			status.append(retry);
		} finally {
			panel.removeAttribute("aria-busy");
		}
	}

	_click(event: MouseEvent) {
		const target = event.target as Element | null;
		const tabButton = target?.closest?.<HTMLButtonElement>(
			"[data-role='analytics-tab'][data-tab]",
		);
		if (tabButton && this.elt.contains(tabButton)) {
			event.preventDefault();
			event.stopPropagation();
			const tabId = tabButton.dataset.tab;
			if (tabId) {
				void this._selectTab(tabId, { focus: true, syncUrl: true });
			}
			return;
		}

		const copyButton = target?.closest?.<HTMLButtonElement>(
			"[data-role='ai-run-copy']",
		);
		if (copyButton && this.elt.contains(copyButton)) {
			event.preventDefault();
			event.stopPropagation();
			void this._copyRun(copyButton);
			return;
		}

		const clearButton = target?.closest?.<HTMLButtonElement>(
			"[data-role='analytics-clear']",
		);
		if (clearButton && this.elt.contains(clearButton)) {
			event.preventDefault();
			event.stopPropagation();
			this._clearRecords(clearButton);
			return;
		}

		super._click(event);
	}

	async _loadGroup(group: HTMLDetailsElement) {
		if (group.dataset.loaded === "true") return;

		const target = group.querySelector("[data-role='analytics-events']");
		const route = group.dataset.route;
		if (!target || !route) return;

		group.dataset.loaded = "true";
		const response = await request.get(route);
		if (!response?.ok) group.dataset.loaded = "false";
		const html =
			response?.ok && response.html
				? response.html.body.innerHTML
				: '<div class="p-2 text-sm text-base-medium sm:px-6">Unable to load events.</div>';
		await withTransition(
			() => {
				target.innerHTML = html;
			},
			{ label: "analytics:load-group" },
		);
	}

	async _copyRun(button: HTMLButtonElement) {
		const route = button.dataset.route;
		if (button.disabled || !route) return;
		const run = button.closest("[data-role='ai-run']");
		const status = run?.querySelector("[data-role='ai-run-copy-status']");
		const fallback = run?.querySelector<HTMLTextAreaElement>(
			"[data-role='ai-run-json-fallback']",
		);
		if (!status || !fallback) return;
		button.disabled = true;
		button.setAttribute("aria-busy", "true");
		status.textContent = "Loading run JSON…";
		fallback.dataset.visible = "false";

		try {
			const response = await request.get<RunDiagnostic>(route);
			if (!response?.ok || !response.job_id) {
				status.textContent = "Unable to load run JSON. Try again.";
				return;
			}
			const {
				schema_version,
				job_id,
				telemetry_id,
				operation,
				ai_generations,
				ai_record_query_limit,
				ai_records_may_be_truncated,
			} = response;
			const payload = {
				schema_version,
				job_id,
				telemetry_id,
				operation,
				ai_generations,
				ai_record_query_limit,
				ai_records_may_be_truncated,
			};
			const text = JSON.stringify(payload, null, 2);
			try {
				await navigator.clipboard.writeText(text);
				status.textContent = "Run JSON copied.";
			} catch {
				fallback.value = text;
				fallback.dataset.visible = "true";
				fallback.focus();
				fallback.select();
				status.textContent = "Select and copy the JSON below.";
			}
		} catch {
			status.textContent = "Unable to load run JSON. Try again.";
		} finally {
			button.disabled = false;
			button.removeAttribute("aria-busy");
		}
	}

	async _clearRecords(button: HTMLButtonElement) {
		const route = button.dataset.route;
		const tabPanel = button.closest<HTMLElement>(
			"[data-role='analytics-panel']",
		);
		if (button.disabled || !route || !tabPanel) return;

		const panel = button.closest<HTMLElement>(
			"[data-role='analytics-retention-panel']",
		);
		const dataset = panel?.dataset.dataset || "activity";
		const originalContent = button.innerHTML;
		button.disabled = true;
		button.setAttribute("aria-busy", "true");
		this._setRetentionStatus(panel, "Clearing records...");

		const response = await request.delete<{ deleted: number }>(route);
		if (!response?.ok) {
			button.disabled = false;
			button.removeAttribute("aria-busy");
			button.innerHTML = originalContent;
			this._setRetentionStatus(
				panel,
				response?.error || "Unable to clear analytics records.",
				"delete",
			);
			return;
		}

		await this._loadPanel(tabPanel);
		const retention = tabPanel.querySelector<HTMLDetailsElement>(
			"[data-role='analytics-retention']",
		);
		if (!retention) return;
		retention.open = true;
		const refreshedPanel = retention.querySelector<HTMLElement>(
			"[data-role='analytics-retention-panel']",
		);
		const datasetLabel = dataset === "ai" ? "AI generation" : "analytics";
		this._setRetentionStatus(
			refreshedPanel,
			`Deleted ${response.deleted} ${datasetLabel} ${
				response.deleted === 1 ? "record" : "records"
			}.`,
			"success",
		);
	}

	_setRetentionStatus(
		panel: HTMLElement | null,
		message: string,
		kind = "page",
	) {
		const status = panel?.querySelector<HTMLElement>(
			"[data-role='analytics-clear-status']",
		);
		if (!status) return;

		status.dataset.kind = kind;
		status.dataset.visible = "true";
		status.textContent = message;
	}
}
