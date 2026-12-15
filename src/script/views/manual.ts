import type { Dropdown } from "../elements/combobox/dropdown.ts";
import { ENDPOINTS } from "../shared/endpoints.ts";
import { request } from "../shared/request.ts";
import { withTransition } from "../shared/transitions.ts";
import ShellView from "./base/shell.ts";
import { initManualExample } from "./manualExamples.ts";

interface ManualSection {
	key: string;
	name: string;
	icon: string;
	kind: string;
	metadata?: {
		title: string;
		description: string;
		robots: string;
		canonical_url: string;
		path: string;
	};
}

export default class Manual extends ShellView {
	declare endpoints: typeof ENDPOINTS.manual;
	declare sections: Map<string, ManualSection>;
	declare activeSection: string;
	declare mobileDropdown?: Dropdown | null;
	declare _mobileDropdownPromise?: Promise<Dropdown | null> | null;
	declare _manualClick?: (event: MouseEvent) => void;
	declare _onPopState?: (event: PopStateEvent) => void;
	declare _manualMobileResize?: EventListener;
	declare loading?: boolean;

	async init() {
		await super.init();
		this.endpoints = ENDPOINTS.manual;

		if (!this.elt) return;
		initManualExample(this.elt);
		this._scrollToHeading();
		const sectionData =
			this.elt.querySelector<HTMLButtonElement>("#manual-nav-button")?.dataset
				?.sections;
		const sections: ManualSection[] = JSON.parse(sectionData || "[]");
		this.sections = new Map(sections.map((section) => [section.key, section]));
		this.activeSection =
			this.elt.querySelector<HTMLButtonElement>(
				"[data-section][data-active='true']",
			)?.dataset.section ||
			this._sectionFromPath(window.location?.pathname ?? "") ||
			sections[0]?.key ||
			"overview";

		this._manualClick = (e) => {
			const target = e.target as Element | null;
			const mobileNavButton = target?.closest?.("#manual-nav-button");
			if (mobileNavButton && this.mobile && !this.mobileDropdown) {
				e.preventDefault();
				e.stopPropagation();
				void this.runColdAction(
					mobileNavButton,
					() => this._ensureMobileDropdown(),
					(dropdown) => dropdown?.showPanel?.(),
					mobileNavButton,
				);
				return;
			}

			const button = target?.closest?.<HTMLButtonElement>("[data-section]");
			if (button?.dataset.section) {
				e.preventDefault();
				void this.fetchSection(button.dataset.section, true);
			}
		};
		this.elt.addEventListener("click", this._manualClick);

		this._onPopState = (e) => {
			const state: { manualSection?: string } | null = e.state;
			const key =
				state?.manualSection ||
				this._sectionFromPath(window.location?.pathname ?? "");
			if (key && key !== this.activeSection) {
				void this.fetchSection(key, false);
			}
		};
		window.addEventListener("popstate", this._onPopState);

		this._manualMobileResize = () => {
			if (this.mobile) void this._ensureMobileDropdown();
			else this._destroyMobileDropdown();
		};
		this.elt.addEventListener("mobile-resize", this._manualMobileResize);
		if (this.mobile) await this._ensureMobileDropdown();
		return this;
	}

	_sectionFromPath(pathname: string): string | null {
		const trimmed = pathname.replace(/\/+$/, "");
		if (trimmed === "/manual") return "overview";
		if (!trimmed.startsWith("/manual/")) return null;
		const candidate = trimmed.slice("/manual/".length);
		return this.sections.has(candidate) ? candidate : null;
	}

	_scrollToHeading() {
		const hash = window.location?.hash;
		if (!hash) return false;
		const heading = document.getElementById(hash.slice(1));
		if (!heading?.matches("[data-role='manual-content'] h2")) return false;
		heading.scrollIntoView();
		heading.querySelector("a")?.focus({ preventScroll: true });
		return true;
	}

	_updateMetadata(key: string) {
		const metadata = this.sections.get(key)?.metadata;
		if (!metadata) return null;

		document.title = metadata.title;
		const description = document.querySelector("meta[name='description']");
		const robots = document.querySelector("meta[name='robots']");
		const canonical = document.querySelector("link[rel='canonical']");
		description?.setAttribute("content", metadata.description);
		robots?.setAttribute("content", metadata.robots);
		canonical?.setAttribute("href", metadata.canonical_url);
		return metadata;
	}

	async _ensureMobileDropdown(): Promise<Dropdown | null> {
		if (this.mobileDropdown || this._mobileDropdownPromise) {
			return this.mobileDropdown ?? this._mobileDropdownPromise ?? null;
		}
		const mobileNavButton =
			this.elt.querySelector<HTMLButtonElement>("#manual-nav-button");
		if (!mobileNavButton) return null;

		this._mobileDropdownPromise = Promise.all([
			import("../elements/combobox/dropdown.ts"),
			import("../generated/styles.mjs"),
		])
			.then(([{ Dropdown }, { STYLES }]) => {
				if (this._destroyed || !this.mobile) return null;
				const menu = {
					matchReferenceWidth: true,
					styles: { panel: STYLES.manual.mobilePanel },
					loadOptions: () =>
						Array.from(this.sections.values()).map((section) => ({
							name: section.name,
							icon: section.icon,
							kind: section.kind,
							active: section.key === this.activeSection,
							onClick: () => {
								void this.fetchSection(section.key, true);
							},
						})),
				};
				this.mobileDropdown = new Dropdown(mobileNavButton).init(menu);
				return this.mobileDropdown;
			})
			.catch((error) => {
				this.reportStartupError(error, mobileNavButton, "manual-dropdown");
				return null;
			})
			.finally(() => {
				this._mobileDropdownPromise = null;
			});
		return this._mobileDropdownPromise;
	}

	_destroyMobileDropdown() {
		this.mobileDropdown?.destroy?.();
		this.mobileDropdown = null;
	}

	initManual() {
		return { elt: this.elt };
	}

	async fetchSection(key: string, pushState: boolean) {
		if (this.loading) return;
		this.loading = true;

		try {
			const response = await request.get(this.endpoints.section(key));
			if (response?.html) {
				const target = this.elt.querySelector("[data-role='manual-content']");
				const newTarget = response.html.querySelector("body");
				if (newTarget) initManualExample(newTarget);
				await withTransition(
					() => {
						if (newTarget) target?.replaceChildren(...newTarget.childNodes);
						this.activeSection = key;
						this.elt
							.querySelectorAll<HTMLButtonElement>("[data-section]")
							.forEach((button) => {
								const active = button.dataset.section === key;
								button.dataset.active = active ? "true" : "false";
								if (active) button.setAttribute("aria-current", "page");
								else button.removeAttribute("aria-current");
							});
						const navLabel = this.elt.querySelector<HTMLElement>(
							"[data-role='manual-nav-label']",
						);
						const sectionName = this.sections.get(key)?.name;
						if (navLabel && sectionName) {
							navLabel.textContent = sectionName;
						}
						const metadata = this._updateMetadata(key);
						if (pushState) {
							const url = metadata?.path || `/manual/${key}`;
							history.pushState({ manualSection: key }, "", url);
						}
					},
					{ label: "manual:change-section" },
				);
				if (!this._scrollToHeading()) {
					window.scrollTo({ top: 0, behavior: "auto" });
					const heading = target?.querySelector("h1");
					if (heading) {
						heading.tabIndex = -1;
						heading.focus({ preventScroll: true });
					}
				}
			}
		} finally {
			this.loading = false;
		}
	}

	destroy() {
		if (this._onPopState) {
			window.removeEventListener("popstate", this._onPopState);
		}
		if (this._manualClick)
			this.elt.removeEventListener("click", this._manualClick);
		if (this._manualMobileResize)
			this.elt.removeEventListener("mobile-resize", this._manualMobileResize);
		this._destroyMobileDropdown();
		super.destroy();
	}
}
