import { buttons } from "../../elements/buttons.ts";
import { STYLES } from "../../generated/styles.mjs";
import { request } from "../../shared/index.ts";
import {
	type SiteActiveButton,
	SiteSetting,
	type SiteSettingAttributes,
} from "./base.ts";

const PUBLIC_PAGE_SETTINGS_ENDPOINT = "/l/site-settings/public-pages";
const MAX_PUBLIC_HOME_LINKS = 4;

type PublicHomeLink = { label: string; url: string };
type PublicPageSettings = {
	PUBLIC_DIRECTORY_ENABLED?: boolean;
	PUBLIC_PAGE_INDEXING: boolean;
	PUBLIC_FEED_ENABLED?: boolean;
	PUBLIC_HOME_INTRO?: string;
	PUBLIC_HOME_LINKS?: PublicHomeLink[];
};
type PublicPagesResponse = { public_pages?: PublicPageSettings };

export class SitePublicPages extends SiteSetting {
	declare _settings: PublicPageSettings | null;
	declare form?: HTMLFormElement | null;
	declare button?: SiteActiveButton;

	constructor(attributes: SiteSettingAttributes) {
		super(attributes);
		this._settings = null;
		this._save = this._save.bind(this);
		this._syncVisibility = this._syncVisibility.bind(this);
		this._addLinkRow = this._addLinkRow.bind(this);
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
