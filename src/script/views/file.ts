import type { SubcomponentEvent } from "./base/component.ts";
import type { ReconcileChange } from "./base/core.ts";
import Entity from "./base/entity.ts";
import type { ViewRoot } from "./base/shell.ts";

export default class File extends Entity {
	declare _previewExpanded: boolean;
	declare _settingsObserver: MutationObserver | null;

	constructor(node: ViewRoot) {
		super(node);
		this._defaultTabId = node.dataset.defaultTab || "info";
		this._previewExpanded = false;
		this._settingsObserver = null;
		this._handleFileClick = this._handleFileClick.bind(this);
		this._handleKeydown = this._handleKeydown.bind(this);
		this._syncPreviewExpand = this._syncPreviewExpand.bind(this);
	}

	async init() {
		await super.init();
		this.elt.addEventListener("click", this._handleFileClick);
		this.elt.addEventListener("mobile-resize", this._syncPreviewExpand);
		document.addEventListener("keydown", this._handleKeydown);
		const preview = this.previewTab;
		if (preview && typeof MutationObserver !== "undefined") {
			this._settingsObserver = new MutationObserver(() => {
				this._syncPreviewExpand();
			});
			this._settingsObserver.observe(preview, {
				attributes: true,
				attributeFilter: ["data-visible"],
				subtree: true,
				childList: true,
			});
		}
		this._syncPreviewExpand();
	}

	get previewTab() {
		return this._tabElement("preview");
	}

	_tabChange(event: SubcomponentEvent) {
		super._tabChange(event);
		const { subcomponent } = event.detail;
		if (subcomponent.elt.dataset.tab === "true") {
			this._syncPreviewExpand(subcomponent.name);
		}
	}

	_headerExpandButtons() {
		return Array.from(
			this.elt.querySelectorAll<HTMLButtonElement>(
				"button[data-role='preview-expand']",
			),
		).filter(
			(button) => !button.closest("[data-role='preview-fullscreen-bar']"),
		);
	}

	_syncPreviewExpand(activeTabId?: string | Event | null) {
		const tabName = typeof activeTabId === "string" ? activeTabId : null;
		const preview = this.previewTab;
		const settingsOpen =
			preview?.querySelector<HTMLElement>("[data-widget='DocumentSettings']")
				?.dataset.visible === "true";
		const isPreview = Boolean(
			preview &&
				!settingsOpen &&
				(tabName ? tabName === "preview" : preview.dataset.visible === "true"),
		);

		if (!isPreview && this._previewExpanded) {
			this._setPreviewExpanded(false);
		}

		const expanded = isPreview && this._previewExpanded;
		const label = expanded ? "Collapse" : "Expand";
		const title = expanded ? "Exit fullscreen preview" : "Expand preview";
		for (const button of this._headerExpandButtons()) {
			button.dataset.visible = isPreview ? "true" : "false";
			button.dataset.active = expanded ? "true" : "false";
			button.setAttribute("aria-pressed", expanded ? "true" : "false");
			button.setAttribute("aria-label", title);
			button.title = title;
			const labelEl = button.querySelector<HTMLElement>(
				"[data-role='preview-expand-label']",
			);
			if (labelEl) labelEl.textContent = label;
		}
	}

	_setPreviewExpanded(expanded: boolean, { restoreFocus = false } = {}) {
		const preview = this.previewTab;
		if (!preview) return;

		this._previewExpanded = expanded;
		preview.dataset.fullscreen = String(expanded);
		document.body.classList.toggle("editor-focus-mode", expanded);

		const label = expanded ? "Collapse" : "Expand";
		const title = expanded ? "Exit fullscreen preview" : "Expand preview";
		for (const button of this._headerExpandButtons()) {
			button.dataset.active = expanded ? "true" : "false";
			button.setAttribute("aria-pressed", expanded ? "true" : "false");
			button.setAttribute("aria-label", title);
			button.title = title;
			const labelEl = button.querySelector<HTMLElement>(
				"[data-role='preview-expand-label']",
			);
			if (labelEl) labelEl.textContent = label;
		}

		preview.dispatchEvent(
			new CustomEvent("preview-fullscreen-change", {
				detail: { fullscreen: expanded },
			}),
		);

		if (!expanded && restoreFocus) {
			this._headerExpandButtons()
				.find((button) => button.offsetParent !== null)
				?.focus({ preventScroll: true });
		}
	}

	afterReconcileChange(change: ReconcileChange) {
		if (change.type !== "extract-complete") return;
		if (change.key !== this.key) return;
		if (this.elt.querySelector("#text")) return;

		this.showExtractReloadNotice();
	}

	showExtractReloadNotice() {
		const notice = this.elt.querySelector<HTMLElement>(
			"[data-role='extract-reload']",
		);
		if (!notice) return;

		notice.dataset.visible = "true";
		this.addFlash(notice);
	}

	_handleFileClick(event: MouseEvent) {
		const target = event.target as Element | null;
		const expandButton = target?.closest?.(
			"button[data-role='preview-expand']",
		);
		if (expandButton && this.elt.contains(expandButton)) {
			event.preventDefault();
			event.stopPropagation();
			const collapsing = this._previewExpanded;
			this._setPreviewExpanded(!collapsing, { restoreFocus: collapsing });
			return;
		}

		this._reloadAfterExtract(event);
	}

	_reloadAfterExtract(event: MouseEvent) {
		const button = (event.target as Element | null)?.closest?.(
			"[data-role='extract-reload-button']",
		);
		if (!button) return;

		window.location.reload();
	}

	_handleKeydown(event: KeyboardEvent) {
		if (
			event.defaultPrevented ||
			event.key !== "Escape" ||
			!this._previewExpanded
		) {
			return;
		}
		if (
			event.target instanceof Element &&
			event.target.matches("[data-role='pdf-page-input']")
		) {
			return;
		}
		event.preventDefault();
		this._setPreviewExpanded(false, { restoreFocus: true });
	}

	destroy() {
		this._settingsObserver?.disconnect();
		this._settingsObserver = null;
		document.body.classList.remove("editor-focus-mode");
		this.elt.removeEventListener("click", this._handleFileClick);
		this.elt.removeEventListener("mobile-resize", this._syncPreviewExpand);
		document.removeEventListener("keydown", this._handleKeydown);
		super.destroy();
	}
}
