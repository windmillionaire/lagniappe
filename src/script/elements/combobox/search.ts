import { STYLES } from "../../generated/styles.mjs";
import { ENDPOINTS } from "../../shared/endpoints.ts";
import { request } from "../../shared/request.ts";
import type { RecentVisitRecord } from "../../shared/storage.ts";
import type { ComboboxOptionElement } from "./combobox.ts";
import {
	type ComboboxQueryResponse,
	type RemoteInputEvent,
	RemoteQueryCombobox,
} from "./remote.ts";
import { Results } from "./results.ts";

interface QuickJumpItem {
	label: string;
	url: string;
	iconHtml?: string;
	kind?: string;
}

function renderQuickJumpOption(item: QuickJumpItem): string {
	const option = document.createElement("div");
	option.className = STYLES.dropdown.search?.link || "";
	option.setAttribute("role", "option");
	option.dataset.url = item.url;
	option.dataset.name = item.label;
	option.dataset.quickJump = "true";

	const p = document.createElement("p");
	if (item.iconHtml) {
		const iconWrap = document.createElement("span");
		iconWrap.className = "text-kind-default";
		iconWrap.dataset.kind = item.kind || "page";
		iconWrap.innerHTML = item.iconHtml;
		p.append(iconWrap);
	}

	const label = document.createElement("span");
	label.className = "font-semibold text-base-dark";
	label.textContent = item.label;

	p.append(label);
	option.appendChild(p);
	return option.outerHTML;
}

function sectionHeadingMarkup(label: string): string {
	const heading = document.createElement("div");
	heading.setAttribute("role", "presentation");
	heading.dataset.role = "search-section-heading";
	heading.className =
		"px-2.5 pt-2 pb-1 text-[11px] font-semibold uppercase tracking-wide text-base-medium";
	heading.textContent = label;
	return heading.outerHTML;
}

function collectNavQuickJumps(): QuickJumpItem[] {
	if (typeof document === "undefined") return [];
	const panel = document.querySelector<HTMLElement>(
		"#nav-menu-panel, [data-role='nav-menu-panel']",
	);
	if (!panel) return [];
	const seen = new Set<string>();
	const items: QuickJumpItem[] = [];
	for (const anchor of panel.querySelectorAll<HTMLAnchorElement>(
		"a[role='menuitem'][href]",
	)) {
		const url = anchor.getAttribute("href")?.trim() || "";
		if (!url || seen.has(url)) continue;
		const label =
			Array.from(anchor.children)
				.find(
					(child) =>
						child.tagName === "SPAN" &&
						!child.classList.contains("icon") &&
						!child.classList.contains("icon-glyph") &&
						!child.hasAttribute("aria-hidden") &&
						!child.hasAttribute("data-role"),
				)
				?.textContent?.trim() || "";
		if (!label) continue;
		seen.add(url);
		const iconNode = anchor.querySelector<HTMLElement>(".icon");
		let iconHtml = "";
		if (iconNode) {
			const clone = iconNode.cloneNode(true) as HTMLElement;
			clone.className =
				`${clone.className} ${STYLES.dropdown.icon || ""}`.trim();
			iconHtml = clone.outerHTML;
		}
		items.push({
			label,
			url,
			iconHtml,
			kind: anchor.dataset.kind || "page",
		});
	}
	return items;
}

export function querySearchBar(
	combobox: RemoteQueryCombobox & { endpoints: typeof ENDPOINTS.search },
	query: string,
	transformResults?: (html: string | null) => string | null,
) {
	const params = new URLSearchParams();
	params.set("q", query);
	return combobox.runQuery(
		query,
		(token) =>
			request.get<ComboboxQueryResponse>(combobox.endpoints.bar, params, {
				signal: token.signal,
			}),
		(response) => {
			if (response?.ok) {
				const raw = response.results || null;
				const next = transformResults ? transformResults(raw) : raw;
				combobox.updatePanel(next);
			} else {
				const fallback = transformResults ? transformResults(null) : null;
				if (fallback) {
					combobox.updatePanel(fallback);
				} else {
					combobox.clearQueryResults();
				}
			}
			return combobox.showPanel();
		},
	);
}

export class SearchBox extends RemoteQueryCombobox {
	static recordVisit(visit: RecentVisitRecord) {
		Results.recordVisit?.(visit);
	}

	declare results: Results;
	declare endpoints: typeof ENDPOINTS.search;
	declare clearButton: HTMLButtonElement | null;
	declare _clearClick: (event: MouseEvent) => void;

	constructor(element: HTMLElement) {
		super(element);
		this.index = "search";
		this.results = new Results(this.index);
		this.placement = "bottom-end";
		this.endpoints = ENDPOINTS.search;
		this.clearButton =
			element.querySelector?.<HTMLButtonElement>(
				"[data-role='search-clear']",
			) ?? null;
		this._clearClick = (event: MouseEvent) => {
			event.preventDefault();
			event.stopPropagation();
			this.clearSearch();
		};
	}

	init() {
		this.styles.panel = `${STYLES.dropdown.panel} w-64 sm:w-96`;
		super.init();
		this.clearButton?.addEventListener("click", this._clearClick);
		this._syncClearButton();
		this.updatePanel(this._buildZeroQueryMarkup());
	}

	_quickJumpItems(query = ""): QuickJumpItem[] {
		const all = collectNavQuickJumps();
		const needle = query.trim().toLowerCase();
		if (!needle) return all;
		return all.filter((item) => item.label.toLowerCase().includes(needle));
	}

	_buildZeroQueryMarkup(): string {
		const recentMarkup = this.results.create();
		const jumps = this._quickJumpItems();
		if (!jumps.length) return recentMarkup;
		const parts: string[] = [];
		if (recentMarkup) {
			parts.push(sectionHeadingMarkup("Recently viewed"), recentMarkup);
		}
		parts.push(
			sectionHeadingMarkup("Go to"),
			jumps.map(renderQuickJumpOption).join(""),
		);
		return parts.join("");
	}

	_buildLocalFilterMarkup(query: string): string {
		const needle = query.trim().toLowerCase();
		if (!needle) return this._buildZeroQueryMarkup();
		const parts: string[] = [];
		const recentOptions = Array.isArray(this.results.options)
			? this.results.options
			: [];
		const matchingRecent = recentOptions.filter((entry) => {
			const details = ("details" in entry ? entry.details : entry) as
				| { name?: string; parent?: { name?: string } }
				| undefined;
			const name = String(details?.name || "").toLowerCase();
			const parentName = String(details?.parent?.name || "").toLowerCase();
			return name.includes(needle) || parentName.includes(needle);
		});
		if (matchingRecent.length) {
			parts.push(
				sectionHeadingMarkup("Recently viewed"),
				this.results.create(matchingRecent),
			);
		}
		const jumps = this._quickJumpItems(needle);
		if (jumps.length) {
			parts.push(
				sectionHeadingMarkup("Go to"),
				jumps.map(renderQuickJumpOption).join(""),
			);
		}
		return parts.join("");
	}

	_mergeQuickJumps(serverHtml: string | null, query: string): string | null {
		const jumps = this._quickJumpItems(query);
		if (!jumps.length) return serverHtml;
		const jumpSection = `${sectionHeadingMarkup("Go to")}${jumps
			.map(renderQuickJumpOption)
			.join("")}`;
		if (!serverHtml) return jumpSection;
		const template = document.createElement("template");
		template.innerHTML = serverHtml;
		const hasRealOption = Array.from(
			template.content.querySelectorAll<HTMLElement>("[role='option']"),
		).some((el) => Boolean(el.dataset.url));
		if (!hasRealOption) return jumpSection;
		return `${serverHtml}${jumpSection}`;
	}

	_syncClearButton() {
		if (!this.clearButton) return;
		this.clearButton.dataset.visible =
			this.element.value.length > 0 ? "true" : "false";
	}

	focusAndOpen() {
		this.element.focus();
		if ("select" in this.element && typeof this.element.select === "function") {
			this.element.select();
		}
		const query = (this.element.value || "").trim();
		if (!query) {
			this.settleQueryInput();
			this.updatePanel(this._buildZeroQueryMarkup());
			return this.showPanel();
		}
		if (query.length === 1) {
			this.settleQueryInput();
			const localMarkup = this._buildLocalFilterMarkup(query);
			if (localMarkup) {
				this.updatePanel(localMarkup);
				return this.showPanel();
			}
			this.clearQueryResults();
			return Promise.resolve(false);
		}
		return this._search(query);
	}

	clearSearch() {
		this.element.value = "";
		this._syncClearButton();
		this.settleQueryInput();
		this.updatePanel(this._buildZeroQueryMarkup());
		this.element.focus();
		return this.showPanel();
	}

	_input(event: RemoteInputEvent) {
		this._syncClearButton();
		const query = event.target.value.trim();
		if (query.length > 1) {
			return this._search(query);
		}
		if (query.length === 0) {
			this.settleQueryInput();
			this.updatePanel(this._buildZeroQueryMarkup());
			return this.showPanel();
		}
		const localMarkup = this._buildLocalFilterMarkup(query);
		this.settleQueryInput({ clear: !localMarkup });
		if (localMarkup) {
			this.updatePanel(localMarkup);
			return this.showPanel();
		}
	}

	destroy() {
		this.clearButton?.removeEventListener("click", this._clearClick);
		super.destroy();
	}

	elementClick(event: MouseEvent) {
		super.elementClick(event);
		if (!(this.element.value || "").trim()) {
			this.updatePanel(this._buildZeroQueryMarkup());
		}
		this.showPanel();
	}

	_search(query: string) {
		return querySearchBar(this, query, (html) =>
			this._mergeQuickJumps(html, query),
		);
	}

	navigate(url: string) {
		window.location.href = url;
	}

	/**
	 * @template nav.html::search_results
	 */
	selectOption(option: ComboboxOptionElement) {
		const { url } = option.dataset;
		if (!url) return;
		if (option.dataset.quickJump !== "true") {
			this.results.save(option);
		}
		this.hidePanel();
		this.navigate(url);
	}

	elementKeydown(event: KeyboardEvent) {
		const wasOpen = this.panelOpen;
		super.elementKeydown(event);
		if (event.defaultPrevented) return;

		if (event.key === "Escape" && !wasOpen) {
			this.element.blur();
			return;
		}

		if (event.key === "Enter") {
			event.preventDefault();
			event.stopPropagation();
			const params = new URLSearchParams();
			params.set("q", this.element.value);
			if (this.element.value) {
				window.location.href = `${this.endpoints.page}?${params.toString()}`;
			}
		}
	}
}
