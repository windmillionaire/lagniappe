import { request } from "../shared/request.ts";
import { withTransition } from "../shared/transitions.ts";
import ShellView from "./base/shell.ts";

export default class Results extends ShellView {
	declare selected: Set<string>;
	declare facetsContainer: HTMLElement | null;
	declare reset: HTMLElement | null;
	declare facets: NodeListOf<HTMLElement>;
	declare _requestId: number;
	declare _onPopState: () => void;

	/**
	 * @template search/search.html::facet_button
	 */
	async init() {
		await super.init();

		const url = new URL(window.location.href);
		this.selected = new Set(url.searchParams.getAll("kind"));
		this._requestId = 0;
		this.facetsContainer = document.querySelector<HTMLElement>(
			"[data-role='facets']",
		);
		this.reset = document.querySelector<HTMLElement>("[data-role='reset']");
		this.facets = document.querySelectorAll<HTMLElement>(
			"[data-role='attribute']",
		);

		this._syncFacetControls();

		this.reset?.addEventListener("click", (e) => this.handleResetClick(e));

		this.facets.forEach((facet) => {
			facet.addEventListener("click", (e) => this.handleFacetClick(e, facet));

			facet.addEventListener("mouseleave", () => {
				facet.blur();
				delete facet.dataset.justSelected;
			});
		});

		this._onPopState = () => {
			void this._handlePopState();
		};
		window.addEventListener("popstate", this._onPopState);

		this.addPagination();
	}

	destroy() {
		if (this._onPopState) {
			window.removeEventListener("popstate", this._onPopState);
		}
		this._requestId += 1;
		super.destroy?.();
	}

	_syncFacetControls(justSelectedFacet?: HTMLElement) {
		this.facets.forEach((facet) => {
			const isSelected = Boolean(
				facet.dataset.kind && this.selected.has(facet.dataset.kind),
			);
			facet.dataset.selected = isSelected ? "true" : "false";
			facet.setAttribute("aria-pressed", isSelected ? "true" : "false");
			if (facet === justSelectedFacet && isSelected) {
				facet.dataset.justSelected = "true";
			} else if (!isSelected) {
				delete facet.dataset.justSelected;
			}
		});
		this.updateSelectionState();
	}

	async _handlePopState() {
		const url = new URL(window.location.href);
		const nextSelected = new Set(url.searchParams.getAll("kind"));
		const requestId = ++this._requestId;
		const response = await request.get(url.toString());
		if (requestId !== this._requestId) return;
		const html = response?.ok ? response.html : null;
		if (!html) return;
		await withTransition(
			() => {
				if (requestId !== this._requestId) return;
				this.selected = nextSelected;
				this._syncFacetControls();
				this.updateResults(html);
			},
			{ label: "search:popstate" },
		);
	}

	/**
	 * @template search/results.html::footer
	 */
	addPagination() {
		document
			.querySelectorAll("[data-role='pagination']")
			.forEach((pagination) => {
				pagination.addEventListener("click", (e) =>
					this.handlePaginationClick(e),
				);
			});
	}

	updateSelectionState() {
		const hasSelection = this.selected.size > 0;
		if (this.facetsContainer) {
			this.facetsContainer.dataset.hasSelection = hasSelection.toString();
		}
		if (this.reset) {
			const allSelected = !hasSelection;
			this.reset.dataset.selected = allSelected.toString();
			this.reset.setAttribute("aria-pressed", allSelected.toString());
		}
	}

	updateResults(html: Document) {
		const summary = html.querySelector("[data-role='search-summary']");
		if (summary) {
			document
				.querySelector("[data-role='search-summary']")
				?.replaceWith(summary);
		}
		const replacement = html.querySelector("[data-role='results']");
		if (!replacement) return;
		document.querySelector("[data-role='results']")?.replaceWith(replacement);
		this.addPagination();
	}

	/**
	 * @template search/results.html::footer
	 */
	async handlePaginationClick(e: Event) {
		e.preventDefault();
		e.stopPropagation();

		const page = (e.currentTarget as HTMLElement | null)?.dataset.page;
		if (page === undefined) return;

		const url = new URL(window.location.href);
		url.searchParams.set("page", page);
		const requestId = ++this._requestId;
		const response = await request.get(url.toString());
		if (requestId !== this._requestId) return;
		const html = response?.ok ? response.html : null;
		if (!html) return;
		await withTransition(
			() => {
				if (requestId !== this._requestId) return;
				this.updateResults(html);
				window.history.pushState({}, "", url.toString());
			},
			{ label: "search:paginate" },
		);
	}

	/**
	 * @template search/search.html::main
	 */
	async handleResetClick(e: Event) {
		e.preventDefault();
		e.stopPropagation();
		if (this.selected.size === 0) return;

		const url = new URL(window.location.href);
		url.searchParams.delete("kind");
		url.searchParams.delete("page");
		const newUrl = url.toString();
		const requestId = ++this._requestId;
		const response = await request.get(newUrl);
		if (requestId !== this._requestId) return;
		const html = response?.ok ? response.html : null;
		if (!html) return;
		await withTransition(
			() => {
				if (requestId !== this._requestId) return;
				this.selected.clear();
				this._syncFacetControls();
				this.updateResults(html);
				window.history.pushState({}, "", newUrl);
			},
			{ label: "search:reset-facets" },
		);
	}

	/**
	 * @template search/search.html::facet_button
	 */
	async handleFacetClick(e: Event, facet: HTMLElement) {
		e.preventDefault();
		e.stopPropagation();

		const url = new URL(window.location.href);
		url.searchParams.delete("page");
		const kind = facet.dataset.kind;
		if (kind === undefined) return;
		const wasSelected = facet.dataset.selected === "true";

		const nextSelected = new Set(this.selected);
		if (nextSelected.has(kind)) {
			nextSelected.delete(kind);
			url.searchParams.delete("kind", kind);
		} else {
			nextSelected.add(kind);
			url.searchParams.append("kind", kind);
		}

		const newUrl = url.toString();
		const requestId = ++this._requestId;
		const response = await request.get(newUrl);
		if (requestId !== this._requestId) return;
		const html = response?.ok ? response.html : null;
		if (!html) return;
		await withTransition(
			() => {
				if (requestId !== this._requestId) return;
				this.selected = nextSelected;
				this._syncFacetControls(!wasSelected ? facet : undefined);
				this.updateResults(html);
				window.history.pushState({}, "", newUrl);
			},
			{ label: "search:change-facet" },
		);
	}
}
