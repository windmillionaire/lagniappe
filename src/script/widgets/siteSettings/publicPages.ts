import { buttons } from "../../elements/buttons.ts";
import { STYLES } from "../../generated/styles.mjs";
import { createIcon } from "../../shared/icons.ts";
import { request } from "../../shared/index.ts";
import { createModalDialog } from "../../shared/modalShell.ts";
import {
	type SiteActiveButton,
	SiteSetting,
	type SiteSettingAttributes,
} from "./base.ts";

const PUBLIC_PAGE_SETTINGS_ENDPOINT = "/l/site-settings/public-pages";
const PUBLIC_INVENTORY_ENDPOINT = "/l/site-public-inventory";
const PUBLIC_UNPUBLISH_ENDPOINT = "/l/site-public-inventory/unpublish";
const MAX_PUBLIC_HOME_LINKS = 4;

type PublicHomeLink = { label: string; url: string };
type PublicPageSettings = {
	PUBLIC_DIRECTORY_ENABLED?: boolean;
	PUBLIC_PAGE_INDEXING: boolean;
	PUBLIC_FEED_ENABLED?: boolean;
	PUBLIC_HOME_INTRO?: string;
	PUBLIC_HOME_LINKS?: PublicHomeLink[];
};
type PublicInventoryItem = {
	key: string;
	kind: "page" | "file";
	name: string;
	slug: string | null;
	public_url: string | null;
	workspace_url: string;
	listed: boolean;
	blocked_by_restriction: boolean;
};
type PublicPagesResponse = { public_pages?: PublicPageSettings };
type PublicInventoryResponse = { items?: PublicInventoryItem[] };

export class SitePublicPages extends SiteSetting {
	declare _settings: PublicPageSettings | null;
	declare _inventoryLoaded: boolean;
	declare _inventoryLoading: boolean;
	declare _visibilityObserver: MutationObserver | null;
	declare form?: HTMLFormElement | null;
	declare button?: SiteActiveButton;

	constructor(attributes: SiteSettingAttributes) {
		super(attributes);
		this._settings = null;
		this._inventoryLoaded = false;
		this._inventoryLoading = false;
		this._visibilityObserver = null;
		this._save = this._save.bind(this);
		this._syncVisibility = this._syncVisibility.bind(this);
		this._addLinkRow = this._addLinkRow.bind(this);
		this._loadInventory = this._loadInventory.bind(this);
	}

	init() {
		this.form = this.target.querySelector<HTMLFormElement>(
			"[data-role='public-page-settings']",
		);
		if (!this.form) return;
		this.button = buttons.active({
			existingButton: this.form.querySelector("button[type='submit']"),
			text: "Save Public Page Settings",
			processingText: "Saving Public Page Settings",
			completedText: "Public Page Settings Saved",
			processingIcon: "spinner",
			completedIcon: "check",
		});
		this.form.addEventListener("submit", this._save);
		this.form
			.querySelector<HTMLInputElement>("[name='PUBLIC_DIRECTORY_ENABLED']")
			?.addEventListener("change", this._syncVisibility);
		this.form
			.querySelector<HTMLInputElement>("[name='PUBLIC_FEED_ENABLED']")
			?.addEventListener("change", this._syncVisibility);
		this.form
			.querySelector<HTMLButtonElement>("[data-role='add-public-link']")
			?.addEventListener("click", this._addLinkRow);
		this.target
			.querySelector<HTMLButtonElement>(
				"[data-role='refresh-public-inventory']",
			)
			?.addEventListener("click", () => void this._loadInventory(true));
		if (typeof MutationObserver === "function" && this.target instanceof Node) {
			this._visibilityObserver = new MutationObserver(() => {
				if (
					this.target?.dataset?.visible === "true" &&
					!this._inventoryLoaded &&
					!this._inventoryLoading
				) {
					void this._loadInventory(false);
				}
			});
			this._visibilityObserver.observe(this.target, {
				attributes: true,
				attributeFilter: ["data-visible"],
			});
		}
		if (this.target?.dataset?.visible === "true") {
			void this._loadInventory(false);
		}
	}

	async _loadInventory(force = false) {
		if (this._inventoryLoading || (this._inventoryLoaded && !force)) return;
		const status = this.target.querySelector<HTMLElement>(
			"[data-role='public-inventory-status']",
		);
		const list = this.target.querySelector<HTMLElement>(
			"[data-role='public-inventory-list']",
		);
		if (!list) return;
		this._inventoryLoading = true;
		if (status) status.textContent = "Loading published items…";
		try {
			const response = await request.get<PublicInventoryResponse>(
				PUBLIC_INVENTORY_ENDPOINT,
				null,
				{ replaceErrorPage: false },
			);
			if (!response?.ok) {
				if (status) {
					status.textContent =
						response?.error || "Unable to load published items.";
				}
				return;
			}
			this._inventoryLoaded = true;
			this._renderInventory(response.items || []);
		} finally {
			this._inventoryLoading = false;
		}
	}

	_renderInventory(items: PublicInventoryItem[]) {
		const status = this.target.querySelector<HTMLElement>(
			"[data-role='public-inventory-status']",
		);
		const list = this.target.querySelector<HTMLElement>(
			"[data-role='public-inventory-list']",
		);
		if (!list) return;
		if (!items.length) {
			if (status)
				status.textContent = "No pages or files are currently published.";
			list.replaceChildren();
			return;
		}
		if (status) {
			status.textContent = `${items.length} published ${items.length === 1 ? "item" : "items"}`;
		}
		list.replaceChildren(
			...items.map((item) => {
				const li = document.createElement("li");
				li.dataset.role = "public-inventory-item";
				li.dataset.kind = item.kind;
				li.className =
					"flex flex-col gap-2 rounded-md border border-base-light/70 bg-surface p-3 sm:flex-row sm:items-center sm:justify-between";

				const info = document.createElement("div");
				info.className = "min-w-0 flex-1 space-y-1";

				const titleRow = document.createElement("div");
				titleRow.className = "flex flex-wrap items-center gap-2";
				const icon = createIcon(
					item.kind,
					"icon-sm shrink-0 text-kind-default",
				);
				const editLink = document.createElement("a");
				editLink.href = item.workspace_url;
				editLink.className =
					"truncate font-semibold text-base-dark underline hover:text-page-default";
				editLink.textContent = item.name;

				const badge = document.createElement("span");
				badge.className = item.blocked_by_restriction
					? "inline-flex items-center rounded-md border border-delete-light bg-delete-bg px-2 py-0.5 text-xs font-semibold leading-4 text-delete-dark"
					: item.listed
						? "inline-flex items-center rounded-md border border-project-light bg-project-bg px-2 py-0.5 text-xs font-semibold leading-4 text-project-dark"
						: "inline-flex items-center rounded-md border border-base-light/70 bg-base-bg px-2 py-0.5 text-xs font-semibold leading-4 text-base-medium";
				badge.textContent = item.blocked_by_restriction
					? "Blocked by restriction"
					: item.listed
						? "Listed"
						: "Unlisted";
				titleRow.append(icon, editLink, badge);
				info.append(titleRow);

				if (item.public_url) {
					const publicLink = document.createElement("a");
					publicLink.href = item.public_url;
					publicLink.target = "_blank";
					publicLink.rel = "noopener noreferrer";
					publicLink.className =
						"block truncate font-mono text-xs text-page-default underline underline-offset-2 hover:text-page-dark";
					publicLink.textContent = item.public_url;
					info.append(publicLink);
				}

				const unpublishBtn = document.createElement("button");
				unpublishBtn.type = "button";
				unpublishBtn.dataset.role = "unpublish-inventory-item";
				unpublishBtn.dataset.kind = "delete";
				unpublishBtn.setAttribute("aria-label", `Unpublish ${item.name}`);
				unpublishBtn.className =
					"inline-flex min-h-8 shrink-0 items-center justify-center rounded-md border border-delete-default/40 bg-surface px-2.5 py-1 text-xs font-semibold text-delete-default hover:bg-delete-bg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-delete-default";
				unpublishBtn.textContent = "Unpublish";
				unpublishBtn.addEventListener("click", () => {
					void this._confirmUnpublish(item, unpublishBtn);
				});

				li.append(info, unpublishBtn);
				return li;
			}),
		);
	}

	async _confirmUnpublish(
		item: PublicInventoryItem,
		trigger: HTMLButtonElement,
	) {
		const { modal, body, closeButton } = createModalDialog({
			title: "Unpublish item",
			titleId: "unpublish-inventory-title",
			titleClass: "text-lg font-bold text-base-dark",
			widthClass: "w-[min(24rem,calc(100vw-2rem))]",
			bodyClass: "p-6 flex flex-col gap-4",
			kind: "delete",
			role: "unpublish-confirmation",
		});
		body.innerHTML = `
			<p class="text-sm leading-relaxed text-base-dark">Remove public access to <strong data-role="unpublish-name"></strong>? Existing public links will stop working until republished.</p>
			<div class="${STYLES.modal.actions}">
				<button type="button" data-role="confirm-unpublish" data-kind="delete" class="${STYLES.button.submit}">Unpublish</button>
			</div>`;
		const nameEl = modal.querySelector<HTMLElement>(
			"[data-role='unpublish-name']",
		);
		if (nameEl) nameEl.textContent = item.name;
		document.body.append(modal);
		const confirmBtn = modal.querySelector<HTMLButtonElement>(
			"[data-role='confirm-unpublish']",
		);
		const close = () => {
			if (modal.open) modal.close();
			modal.remove();
			trigger.focus();
		};
		closeButton.addEventListener("click", close, { once: true });
		modal.addEventListener("cancel", (e) => {
			e.preventDefault();
			close();
		});
		confirmBtn?.addEventListener(
			"click",
			async () => {
				confirmBtn.disabled = true;
				confirmBtn.textContent = "Unpublishing…";
				const response = await request.post<PublicInventoryResponse>(
					PUBLIC_UNPUBLISH_ENDPOINT,
					{ key: item.key, kind: item.kind },
					{ replaceErrorPage: false },
				);
				close();
				if (response?.ok && Array.isArray(response.items)) {
					this._renderInventory(response.items);
				} else {
					this._showError(response?.error || "Unable to unpublish item.");
				}
			},
			{ once: true },
		);
		modal.showModal();
		confirmBtn?.focus();
	}

	updated(response: PublicPagesResponse) {
		if (response.public_pages) this._settings = response.public_pages;
	}

	postreconcile() {
		if (this._settings) this._render(this._settings);
	}

	_syncVisibility() {
		if (!this.form) return;
		const dirBox = this.form.querySelector<HTMLInputElement>(
			"[name='PUBLIC_DIRECTORY_ENABLED']",
		);
		const feedBox = this.form.querySelector<HTMLInputElement>(
			"[name='PUBLIC_FEED_ENABLED']",
		);
		const options = this.form.querySelector<HTMLElement>(
			"[data-role='public-homepage-options']",
		);
		const feedLink = this.form.querySelector<HTMLElement>(
			"[data-role='public-feed-link']",
		);
		const dirOn = dirBox ? dirBox.checked : false;
		if (options) options.hidden = !dirOn;
		if (feedLink) feedLink.hidden = !(dirOn && Boolean(feedBox?.checked));
	}

	_syncAddLinkButton() {
		const container = this.form?.querySelector<HTMLElement>(
			"[data-role='public-home-links']",
		);
		const addButton = this.form?.querySelector<HTMLButtonElement>(
			"[data-role='add-public-link']",
		);
		if (!container || !addButton) return;
		const count = container.querySelectorAll(
			"[data-role='public-home-link-row']",
		).length;
		addButton.hidden = count >= MAX_PUBLIC_HOME_LINKS;
	}

	_createLinkRow(link: PublicHomeLink = { label: "", url: "" }) {
		const row = document.createElement("div");
		row.dataset.role = "public-home-link-row";
		row.className =
			"grid grid-cols-1 gap-2 sm:grid-cols-[minmax(0,1fr)_minmax(0,2fr)_auto] sm:items-center";

		const labelInput = document.createElement("input");
		labelInput.type = "text";
		labelInput.dataset.field = "label";
		labelInput.maxLength = 40;
		labelInput.placeholder = "Label (e.g. GitHub)";
		labelInput.setAttribute("aria-label", "Link label");
		labelInput.value = link.label || "";
		labelInput.className = `${STYLES.input} text-sm`;

		const urlInput = document.createElement("input");
		urlInput.type = "text";
		urlInput.dataset.field = "url";
		urlInput.maxLength = 300;
		urlInput.placeholder = "https://... or /path";
		urlInput.setAttribute("aria-label", "Link URL");
		urlInput.autocapitalize = "none";
		urlInput.spellcheck = false;
		urlInput.value = link.url || "";
		urlInput.className = `${STYLES.input} text-sm`;

		const removeButton = document.createElement("button");
		removeButton.type = "button";
		removeButton.dataset.role = "remove-public-link";
		removeButton.className =
			"inline-flex min-h-9 items-center justify-center rounded-md border border-base-light/70 bg-surface px-2.5 py-1 text-xs font-semibold text-base-medium hover:bg-base-bg hover:text-delete-default focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-delete-default";
		removeButton.textContent = "Remove";
		removeButton.addEventListener("click", () => {
			row.remove();
			this._syncAddLinkButton();
		});

		row.append(labelInput, urlInput, removeButton);
		return row;
	}

	_addLinkRow() {
		const container = this.form?.querySelector<HTMLElement>(
			"[data-role='public-home-links']",
		);
		if (!container) return;
		const existing = container.querySelectorAll(
			"[data-role='public-home-link-row']",
		).length;
		if (existing >= MAX_PUBLIC_HOME_LINKS) return;
		const row = this._createLinkRow();
		container.append(row);
		this._syncAddLinkButton();
		row.querySelector<HTMLInputElement>("input[data-field='label']")?.focus();
	}

	_renderLinks(links: PublicHomeLink[]) {
		const container = this.form?.querySelector<HTMLElement>(
			"[data-role='public-home-links']",
		);
		if (!container) return;
		container.replaceChildren(
			...links.slice(0, MAX_PUBLIC_HOME_LINKS).map((link) => {
				return this._createLinkRow(link);
			}),
		);
		this._syncAddLinkButton();
	}

	_collectLinks(): PublicHomeLink[] {
		const container = this.form?.querySelector<HTMLElement>(
			"[data-role='public-home-links']",
		);
		if (!container) return [];
		return Array.from(
			container.querySelectorAll<HTMLElement>(
				"[data-role='public-home-link-row']",
			),
		)
			.map((row) => ({
				label: (
					row.querySelector<HTMLInputElement>("input[data-field='label']")
						?.value || ""
				).trim(),
				url: (
					row.querySelector<HTMLInputElement>("input[data-field='url']")
						?.value || ""
				).trim(),
			}))
			.filter((entry) => entry.label !== "" || entry.url !== "");
	}

	_render(settings: PublicPageSettings) {
		const indexingEnabled = settings.PUBLIC_PAGE_INDEXING === true;
		const directoryEnabled =
			typeof settings.PUBLIC_DIRECTORY_ENABLED === "boolean"
				? settings.PUBLIC_DIRECTORY_ENABLED
				: indexingEnabled;
		const feedEnabled = settings.PUBLIC_FEED_ENABLED === true;

		const indexingField = this.form?.querySelector<HTMLInputElement>(
			"[name='PUBLIC_PAGE_INDEXING']",
		);
		if (indexingField) indexingField.checked = indexingEnabled;

		const directoryField = this.form?.querySelector<HTMLInputElement>(
			"[name='PUBLIC_DIRECTORY_ENABLED']",
		);
		if (directoryField) directoryField.checked = directoryEnabled;

		const feedField = this.form?.querySelector<HTMLInputElement>(
			"[name='PUBLIC_FEED_ENABLED']",
		);
		if (feedField) feedField.checked = feedEnabled;

		const introField = this.form?.querySelector<HTMLTextAreaElement>(
			"[name='PUBLIC_HOME_INTRO']",
		);
		if (introField) introField.value = settings.PUBLIC_HOME_INTRO || "";

		this._renderLinks(
			Array.isArray(settings.PUBLIC_HOME_LINKS)
				? settings.PUBLIC_HOME_LINKS
				: [],
		);
		this._syncVisibility();

		const parts = [
			`Public homepage ${directoryEnabled ? "on" : "off"}`,
			`Search indexing ${indexingEnabled ? "on" : "off"}`,
		];
		if (directoryEnabled && feedEnabled) parts.push("Feed on");
		this.updateSummary(parts.join(" · "));
	}

	_showError(message: string) {
		const error = this.form?.querySelector<HTMLElement>(
			"[data-role='public-pages-error']",
		);
		if (!error) return;
		error.textContent = message || "";
		error.dataset.visible = message ? "true" : "false";
	}

	async _save(event: SubmitEvent) {
		event.preventDefault();
		event.stopPropagation();
		const { form, button } = this;
		if (!form || !button) return;
		this._showError("");
		button.activate();
		const data = new FormData();
		const directoryChecked =
			form.querySelector<HTMLInputElement>("[name='PUBLIC_DIRECTORY_ENABLED']")
				?.checked ?? false;
		const indexingChecked =
			form.querySelector<HTMLInputElement>("[name='PUBLIC_PAGE_INDEXING']")
				?.checked ?? false;
		const feedChecked =
			form.querySelector<HTMLInputElement>("[name='PUBLIC_FEED_ENABLED']")
				?.checked ?? false;
		const introValue =
			form.querySelector<HTMLTextAreaElement>("[name='PUBLIC_HOME_INTRO']")
				?.value ?? "";
		data.set("PUBLIC_DIRECTORY_ENABLED", directoryChecked ? "true" : "false");
		data.set("PUBLIC_PAGE_INDEXING", indexingChecked ? "true" : "false");
		data.set("PUBLIC_FEED_ENABLED", feedChecked ? "true" : "false");
		data.set("PUBLIC_HOME_INTRO", introValue);
		data.set("PUBLIC_HOME_LINKS", JSON.stringify(this._collectLinks()));
		const response = await request.post<PublicPagesResponse>(
			PUBLIC_PAGE_SETTINGS_ENDPOINT,
			data,
		);
		if (!response?.ok || !response.public_pages) {
			this._showError(
				response?.error || "Unable to save public page settings.",
			);
			button.deactivate("Save Public Page Settings");
			return;
		}
		this._settings = response.public_pages;
		this._render(response.public_pages);
		button.deactivate();
	}

	destroy() {
		this._visibilityObserver?.disconnect();
		this._visibilityObserver = null;
		this.form?.removeEventListener("submit", this._save);
		this.form
			?.querySelector<HTMLInputElement>("[name='PUBLIC_DIRECTORY_ENABLED']")
			?.removeEventListener("change", this._syncVisibility);
		this.form
			?.querySelector<HTMLInputElement>("[name='PUBLIC_FEED_ENABLED']")
			?.removeEventListener("change", this._syncVisibility);
		this.form
			?.querySelector<HTMLButtonElement>("[data-role='add-public-link']")
			?.removeEventListener("click", this._addLinkRow);
		super.destroy();
	}
}
