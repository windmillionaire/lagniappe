import { SelectBox } from "../elements/combobox/index.ts";
import { primitives } from "../elements/primitives.ts";
import { STYLES } from "../generated/styles.mjs";
import { setIcon } from "../shared/icons.ts";
import { request } from "../shared/index.ts";
import { copyPublicUrl } from "../shared/publicShare.ts";
import type { FormRevisionResponse } from "../types/forms";
import {
	FormWidget,
	type FormWidgetSettings,
	type MountedFormState,
	type RevisionDraft,
} from "./base/formWidget.ts";

const PUBLIC_DIRECTORY_ROOT = "__public_pages__";
let nextSettingsInstanceId = 0;

interface PublicDocumentSettings {
	allow_indexing?: boolean;
	show_in_directory?: boolean;
	title?: string;
	description?: string;
	directory_category?: string;
	directory_order?: number | null;
	preview_image_asset?: string;
	slug?: string | null;
}

function resolveShowInDirectory(settings: PublicDocumentSettings): boolean {
	if (typeof settings.show_in_directory === "boolean") {
		return settings.show_in_directory;
	}
	return settings.allow_indexing !== false;
}

interface DocumentPreviewImage {
	name: string;
	url: string;
	alt?: string;
}

interface DirectoryCategory {
	id: string;
	name: string;
}

interface PrivateInternalLink {
	label: string;
	kind: string;
	url?: string;
}

export class DocumentSettings extends FormWidget {
	declare _freshFromLoad: boolean;
	declare _openRefreshSeq: number;

	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this._freshFromLoad = false;
		this._openRefreshSeq = 0;
		const labelTitle = this.entityLabel === "file" ? "File" : "Page";
		this.messages = {
			submit: `Update Public ${labelTitle}`,
			submitting: "Updating",
			submitted: "Updated",
		};
		if (this.entityLabel === "page" && this.component?.elt) {
			this.disposables.listen(this.component.elt, "document-saved", () => {
				if (this._destroyed) return;
				if (this.visible && this.initialized) {
					void this._refreshOnActivate();
				} else {
					this._freshFromLoad = false;
				}
			});
		}
	}

	_entityLabel(target: HTMLElement | undefined = this.target): "page" | "file" {
		return target?.dataset.entityLabel === "file" ? "file" : "page";
	}

	get entityLabel(): "page" | "file" {
		return this._entityLabel(this.target);
	}

	_defaultDirectoryLabel(
		target: HTMLElement | undefined = this.target,
	): string {
		return (
			target?.dataset.directoryDefaultLabel ||
			(this._entityLabel(target) === "file" ? "Public Files" : "Public Pages")
		);
	}

	_publicSettings(
		target: HTMLElement | undefined = this.target,
	): PublicDocumentSettings {
		try {
			return JSON.parse(target?.dataset.publicSettings || "{}");
		} catch {
			return {};
		}
	}

	_previewImages(
		target: HTMLElement | undefined = this.target,
	): DocumentPreviewImage[] {
		try {
			const parsed = JSON.parse(target?.dataset.previewImages || "[]");
			return Array.isArray(parsed) ? (parsed as DocumentPreviewImage[]) : [];
		} catch {
			return [];
		}
	}

	_directoryCategories(
		target: HTMLElement | undefined = this.target,
	): DirectoryCategory[] {
		try {
			return JSON.parse(target?.dataset.directoryCategories || "[]");
		} catch {
			return [];
		}
	}

	_allowPreviewUpload(target: HTMLElement | undefined = this.target): boolean {
		return target?.dataset.allowPreviewUpload === "true";
	}

	_hasUploadedPreview(target: HTMLElement | undefined = this.target): boolean {
		return target?.dataset.hasUploadedPreview === "true";
	}

	_privateLinks(
		target: HTMLElement | undefined = this.target,
	): PrivateInternalLink[] {
		try {
			const parsed = JSON.parse(target?.dataset.privateLinks || "[]");
			return Array.isArray(parsed) ? (parsed as PrivateInternalLink[]) : [];
		} catch {
			return [];
		}
	}

	_analyticsUrl(target: HTMLElement | undefined = this.target): string {
		return target?.dataset.analyticsUrl || "";
	}

	_url(target: HTMLElement | undefined = this.target) {
		return target?.dataset.url || null;
	}

	get url() {
		return this._url(this.target);
	}

	get formData() {
		const data = super.formData;
		if (data.get("directory-category") === PUBLIC_DIRECTORY_ROOT) {
			data.set("directory-category", "");
		}
		return data;
	}

	extractRemoteFields(target: HTMLElement): Record<string, string[]> {
		const settings = this._publicSettings(target);
		const images = this._previewImages(target);
		const fields: Record<string, string[]> = {
			visibility: [target.dataset.url ? "public" : "private"],
			"public-settings-present": ["true"],
			"public-slug": [settings.slug || ""],
			"public-title": [settings.title || ""],
			"public-description": [settings.description || ""],
			"directory-category": [settings.directory_category || ""],
			"directory-order": [
				settings.directory_order != null
					? String(settings.directory_order)
					: "",
			],
		};
		if (settings.allow_indexing !== false) {
			fields["allow-indexing"] = ["true"];
		}
		if (resolveShowInDirectory(settings)) {
			fields["show-in-directory"] = ["true"];
		}
		if (images.length > 0 || this._allowPreviewUpload(target)) {
			const selected = settings.preview_image_asset || "";
			if (selected === "" || images.some((img) => img.name === selected)) {
				fields["preview-image-asset"] = [selected];
			}
		}
		return fields;
	}

	projectLocalFields(
		remoteFields: Record<string, string[]>,
		draft: RevisionDraft,
		remoteTarget: HTMLElement,
		localTarget?: HTMLElement | null,
	): Record<string, string[]> {
		const projected = super.projectLocalFields(
			remoteFields,
			draft,
			remoteTarget,
			localTarget,
		);
		if (
			projected["directory-category"]?.length === 1 &&
			projected["directory-category"][0] === PUBLIC_DIRECTORY_ROOT
		) {
			projected["directory-category"] = [""];
		}
		return projected;
	}

	set url(value) {
		if (!this.target) return;
		if (value) {
			this.target.dataset.url = value;
		} else {
			delete this.target.dataset.url;
		}
	}

	_buildStatusElement(mount: MountedFormState) {
		const target = mount.target;
		const label = this._entityLabel(target);
		const publicUrl = this._url(target);
		if (!publicUrl) {
			const status = document.createElement("p");
			status.className = "font-base font-semibold text-base-dark";
			status.textContent = `This ${label} is private.`;
			return status;
		}

		const card = document.createElement("div");
		card.dataset.role = "public-status";
		card.className =
			"flex flex-col gap-3 rounded-md border border-base-light/60 bg-base-bg/60 p-3.5 sm:flex-row sm:items-center sm:justify-between";

		const summary = document.createElement("div");
		summary.className = "min-w-0 text-sm text-base-dark";
		const headingRow = document.createElement("div");
		headingRow.className = "flex flex-wrap items-center gap-2";
		const statusBadge = document.createElement("span");
		statusBadge.dataset.role = "public-status-badge";
		statusBadge.dataset.kind = this.kind;
		statusBadge.className =
			"inline-flex items-center gap-1 rounded-full border border-kind-light bg-kind-bg px-2 py-0.5 text-xs font-semibold text-kind-default";
		const badgeIcon = document.createElement("span");
		setIcon(badgeIcon, "public", "icon-sm");
		const badgeText = document.createElement("span");
		badgeText.textContent = "Public";
		statusBadge.append(badgeIcon, badgeText);
		const lead = document.createElement("span");
		lead.className = "font-semibold";
		lead.textContent = `This ${label} is public.`;
		headingRow.append(statusBadge, lead);
		const a = document.createElement("a");
		a.dataset.kind = this.kind;
		a.className = `${STYLES.link.default} mt-1 block break-all font-normal`;
		a.href = publicUrl;
		a.target = "_blank";
		a.rel = "noopener noreferrer";
		a.textContent = publicUrl;
		summary.append(headingRow, a);

		const actions = document.createElement("div");
		actions.className = "flex shrink-0 flex-wrap items-center gap-2";

		const analyticsUrl = this._analyticsUrl(target);
		if (analyticsUrl) {
			const analyticsLink = document.createElement("a");
			analyticsLink.dataset.role = "view-in-analytics";
			analyticsLink.dataset.kind = this.kind;
			analyticsLink.href = analyticsUrl;
			analyticsLink.title = "View in Analytics";
			analyticsLink.className =
				"action-button inline-flex min-h-9 items-center gap-1.5 rounded-md border border-base-light/70 bg-surface px-3 py-1.5 text-sm font-semibold text-base-dark hover:bg-base-bg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default";
			const analyticsIcon = document.createElement("span");
			setIcon(analyticsIcon, "analytics", "icon-sm");
			const analyticsLabel = document.createElement("span");
			analyticsLabel.textContent = "Analytics";
			analyticsLink.append(analyticsIcon, analyticsLabel);
			actions.append(analyticsLink);
		}

		const copyButton = document.createElement("button");
		copyButton.type = "button";
		copyButton.dataset.role = "copy-public-link";
		copyButton.dataset.kind = this.kind;
		copyButton.className =
			"action-button inline-flex min-h-9 items-center gap-1.5 rounded-md border border-base-light/70 bg-surface px-3 py-1.5 text-sm font-semibold text-base-dark hover:bg-base-bg focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default";
		const copyIcon = document.createElement("span");
		setIcon(copyIcon, "copy", "icon-sm");
		const copyLabel = document.createElement("span");
		copyLabel.dataset.role = "copy-label";
		copyLabel.textContent = "Copy link";
		copyButton.append(copyIcon, copyLabel);

		const copyStatus = document.createElement("span");
		copyStatus.className = "sr-only";
		copyStatus.setAttribute("aria-live", "polite");
		copyStatus.dataset.role = "copy-status";

		let resetTimer: ReturnType<typeof setTimeout> | null = null;
		const onCopy = () => {
			const absoluteHref = new URL(publicUrl, window.location.origin).href;
			void copyPublicUrl(absoluteHref, document).then((copied) => {
				if (!copied) {
					copyStatus.textContent = "Could not copy link";
					return;
				}
				setIcon(copyIcon, "check", "icon-sm");
				copyLabel.textContent = "Copied";
				copyStatus.textContent = "Public link copied";
				if (resetTimer !== null) clearTimeout(resetTimer);
				resetTimer = setTimeout(() => {
					resetTimer = null;
					setIcon(copyIcon, "copy", "icon-sm");
					copyLabel.textContent = "Copy link";
				}, 2000);
			});
		};
		mount.disposables.listen(copyButton, "click", onCopy);
		mount.disposables.add(() => {
			if (resetTimer !== null) {
				clearTimeout(resetTimer);
				resetTimer = null;
			}
		});

		actions.append(copyButton, copyStatus);
		card.append(summary, actions);
		return card;
	}

	_buildVisibilityGroupElement(mount: MountedFormState) {
		const publicUrl = this._url(mount.target);
		const visibilityGroup = document.createElement("fieldset");
		visibilityGroup.className = "flex flex-col gap-2";

		const legend = document.createElement("legend");
		legend.className = "mb-1 text-sm font-semibold text-base-dark";
		legend.textContent = "Visibility";
		visibilityGroup.appendChild(legend);

		const row = document.createElement("div");
		row.className = "flex flex-row gap-4";

		const options = [
			{ label: "Public", value: "public", checked: !!publicUrl },
			{ label: "Private", value: "private", checked: !publicUrl },
		];

		options.forEach((option) => {
			row.appendChild(
				primitives.radio({
					label: option.label,
					name: "visibility",
					value: option.value,
					checked: option.checked,
					required: true,
					kind: this.kind,
				}),
			);
		});
		visibilityGroup.appendChild(row);
		return visibilityGroup;
	}

	_buildDiscoveryElement(mount: MountedFormState) {
		const target = mount.target;
		const settings = this._publicSettings(target);
		const showInDirectory = resolveShowInDirectory(settings);
		const instanceId = `doc-settings-${++nextSettingsInstanceId}`;
		const wrapper = document.createElement("div");
		wrapper.dataset.role = "public-options";
		wrapper.className =
			"flex flex-col gap-4 border-t border-base-light/60 pt-4";

		const label = this._entityLabel(target);
		const isFile = label === "file";
		const siteIndexingOn = target?.dataset.siteIndexing === "true";
		const siteDirectoryOn =
			target?.dataset.siteDirectory !== undefined
				? target.dataset.siteDirectory === "true"
				: siteIndexingOn;

		const marker = document.createElement("input");
		marker.type = "hidden";
		marker.name = "public-settings-present";
		marker.value = "true";

		// Section 1: Homepage listing & search indexing
		const discoveryCard = document.createElement("div");
		discoveryCard.dataset.role = "discovery-section";
		discoveryCard.className =
			"rounded-md border border-base-light/60 bg-surface p-4";

		const discoveryFieldset = document.createElement("fieldset");
		const discoveryLegend = document.createElement("legend");
		discoveryLegend.className = "mb-3 text-sm font-semibold text-base-dark";
		discoveryLegend.textContent = "Homepage and search discovery";
		const discoveryBody = document.createElement("div");
		discoveryBody.className = "flex flex-col gap-3";
		discoveryFieldset.append(discoveryLegend, discoveryBody);

		const homepageOption = document.createElement("div");
		homepageOption.className = "flex flex-col gap-2";

		const showOnHome = primitives.checkbox({
			label: `Show this ${label} on the public homepage`,
			name: "show-in-directory",
			value: "true",
			checked: showInDirectory,
			kind: this.kind,
		});
		const showOnHomeHintId = `${instanceId}-home-hint`;
		const showOnHomeInput = showOnHome.querySelector<HTMLInputElement>("input");
		if (showOnHomeInput) {
			showOnHomeInput.setAttribute("aria-describedby", showOnHomeHintId);
		}
		const showOnHomeHint = document.createElement("p");
		showOnHomeHint.id = showOnHomeHintId;
		showOnHomeHint.className = "pl-7 text-xs leading-5 text-base-medium";
		showOnHomeHint.textContent = siteDirectoryOn
			? `Include this ${label} in the public directory. Uncheck to keep it reachable only by direct link.`
			: `Include this ${label} in the public directory if the public homepage is enabled in Site Settings.`;

		const placement = document.createElement("div");
		placement.dataset.role = "directory-placement";
		placement.className =
			"ml-3 flex flex-col gap-2.5 border-l-2 border-base-light/60 pl-4 pt-1";
		placement.hidden = !showInDirectory;

		const placementRow = document.createElement("div");
		placementRow.className =
			"grid grid-cols-1 gap-3 sm:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]";

		const directoryCategory = primitives.select({
			label: "Public directory category",
			name: "directory-category",
			kind: this.kind,
			data: {
				preload: JSON.stringify([
					{
						id: settings.directory_category || PUBLIC_DIRECTORY_ROOT,
					},
				]),
			},
			options: [
				{
					label: this._defaultDirectoryLabel(target),
					value: PUBLIC_DIRECTORY_ROOT,
					selected: !settings.directory_category,
				},
				...this._directoryCategories(target).map((category) => ({
					label: category.name,
					value: category.id,
					selected: category.id === settings.directory_category,
				})),
			],
		});
		directoryCategory.dataset.role = "directory-category";
		const directoryCategorySelect = new SelectBox(directoryCategory);
		directoryCategorySelect.init();
		mount.destroyables.push(directoryCategorySelect);

		const directoryOrder = primitives.input({
			label: "Order (optional)",
			name: "directory-order",
			type: "number",
			value:
				settings.directory_order != null
					? String(settings.directory_order)
					: "",
			placeholder: "1 shows first",
			kind: this.kind,
		});
		const orderInput = directoryOrder.querySelector("input");
		if (orderInput) {
			orderInput.min = "1";
			orderInput.max = "9999";
			orderInput.step = "1";
		}

		placementRow.append(directoryCategory, directoryOrder);

		const categoryGuidance = document.createElement("p");
		categoryGuidance.className = "text-xs leading-5 text-base-medium";
		categoryGuidance.textContent = isFile
			? "Choosing a category publishes that category name in the directory. Only categories already attached to this file's page are available. Leave order blank to sort alphabetically."
			: "Choosing a category publishes that category name in the directory. Only categories already attached to this page are available. Leave order blank to sort alphabetically.";

		placement.append(placementRow, categoryGuidance);

		if (showOnHomeInput) {
			const syncPlacement = () => {
				placement.hidden = !showOnHomeInput.checked;
			};
			mount.disposables.listen(showOnHomeInput, "change", syncPlacement);
		}

		homepageOption.append(showOnHome, showOnHomeHint, placement);

		const searchOption = document.createElement("div");
		searchOption.className =
			"flex flex-col gap-1 border-t border-base-light/50 pt-3";

		const indexing = primitives.checkbox({
			label: `Allow this ${label} to appear in search results`,
			name: "allow-indexing",
			value: "true",
			checked: settings.allow_indexing !== false,
			kind: this.kind,
		});
		const indexingHintId = `${instanceId}-index-hint`;
		const indexingInput = indexing.querySelector<HTMLInputElement>("input");
		if (indexingInput) {
			indexingInput.setAttribute("aria-describedby", indexingHintId);
		}
		const indexingHint = document.createElement("p");
		indexingHint.id = indexingHintId;
		indexingHint.className = "pl-7 text-xs leading-5 text-base-medium";
		indexingHint.textContent = siteIndexingOn
			? `Include this ${label} in sitemap.xml and allow search engines to index it.`
			: `Include this ${label} in sitemap.xml if search indexing is enabled in Site Settings.`;
		searchOption.append(indexing, indexingHint);

		discoveryBody.append(homepageOption, searchOption);
		discoveryCard.append(discoveryFieldset);

		// Section 2: Custom URL, title, description & social sharing preview
		const previewCard = document.createElement("div");
		previewCard.dataset.role = "preview-section";
		previewCard.className =
			"rounded-md border border-base-light/60 bg-surface p-4";

		const previewFieldset = document.createElement("fieldset");
		const previewLegend = document.createElement("legend");
		previewLegend.className = "mb-3 text-sm font-semibold text-base-dark";
		previewLegend.textContent = "Link and sharing preview";
		const previewBody = document.createElement("div");
		previewBody.className = "flex flex-col gap-3";
		previewFieldset.append(previewLegend, previewBody);

		const slugField = document.createElement("div");
		slugField.dataset.role = "public-slug-field";
		slugField.className = "flex flex-col gap-1.5";
		const slugInputId = `${instanceId}-public-slug`;
		const slugHintId = `${instanceId}-public-slug-hint`;
		const slugLabel = document.createElement("label");
		slugLabel.htmlFor = slugInputId;
		slugLabel.className = "text-sm font-semibold text-base-dark";
		slugLabel.textContent = "Custom public URL (optional)";
		const slugGroup = document.createElement("div");
		slugGroup.className =
			"flex items-stretch overflow-hidden rounded-md border border-base-light/70 bg-surface focus-within:border-kind-default focus-within:ring-1 focus-within:ring-kind-default";
		slugGroup.dataset.kind = this.kind;
		const slugPrefix = document.createElement("span");
		slugPrefix.className =
			"inline-flex shrink-0 select-none items-center border-r border-base-light/70 bg-base-bg px-3 text-sm text-base-medium";
		slugPrefix.textContent = "/public/";
		const slugInput = document.createElement("input");
		slugInput.id = slugInputId;
		slugInput.name = "public-slug";
		slugInput.type = "text";
		slugInput.maxLength = 64;
		slugInput.autocapitalize = "none";
		slugInput.autocomplete = "off";
		slugInput.spellcheck = false;
		slugInput.placeholder = isFile
			? "e.g. alternatives"
			: "e.g. why-app-engine";
		slugInput.value = settings.slug || "";
		slugInput.setAttribute("aria-describedby", slugHintId);
		slugInput.className =
			"min-w-0 flex-1 bg-transparent px-3 py-1.5 text-sm text-base-dark placeholder:text-base-medium/70 focus:outline-none";
		const onSlugBlur = () => {
			slugInput.value = slugInput.value.trim().toLowerCase();
		};
		mount.disposables.listen(slugInput, "blur", onSlugBlur);
		slugGroup.append(slugPrefix, slugInput);
		const slugHint = document.createElement("p");
		slugHint.id = slugHintId;
		slugHint.className = "text-xs leading-5 text-base-medium";
		slugHint.textContent =
			"Optional readable link under /public/. Use lowercase letters, numbers, and hyphens (3–64 characters). Leave blank to use the default link.";
		slugField.append(slugLabel, slugGroup, slugHint);

		const title = primitives.input({
			label: "Public title (optional)",
			name: "public-title",
			value: settings.title || "",
			placeholder: `Uses the ${label} name when blank`,
			kind: this.kind,
		});
		const titleInput = title.querySelector("input");
		if (titleInput) titleInput.maxLength = 120;

		const description = primitives.textarea({
			label: "Public description (optional)",
			name: "public-description",
			value: settings.description || "",
			placeholder: isFile
				? "Uses the file summary when blank"
				: "Uses an excerpt from the document when blank",
			rows: 3,
			kind: this.kind,
		});
		const descriptionInput = description.querySelector("textarea");
		if (descriptionInput) descriptionInput.maxLength = 300;

		previewBody.append(slugField, title, description);
		const previews = this._buildPreviewPickerElement(mount);
		if (previews) previewBody.append(previews);
		previewCard.append(previewFieldset);

		const privateLinksWarning = this._buildPrivateLinksWarning(target);
		if (privateLinksWarning) {
			wrapper.append(marker, privateLinksWarning, discoveryCard, previewCard);
		} else {
			wrapper.append(marker, discoveryCard, previewCard);
		}
		return wrapper;
	}

	_buildPrivateLinksWarning(target: HTMLElement): HTMLElement | null {
		const links = this._privateLinks(target);
		if (!links.length) return null;

		const box = document.createElement("div");
		box.dataset.role = "private-links-warning";
		box.className =
			"flex flex-col gap-2 rounded-md border border-task-light bg-task-bg p-3.5 text-sm text-base-dark";

		const header = document.createElement("div");
		header.className = "flex items-center gap-1.5 font-semibold text-task-dark";
		const icon = document.createElement("span");
		setIcon(icon, "calloutWarning", "icon-sm text-task-default");
		const heading = document.createElement("span");
		heading.textContent =
			links.length === 1
				? "1 link in this document points to a private item"
				: `${links.length} links in this document point to private items`;
		header.append(icon, heading);

		const body = document.createElement("p");
		body.className = "text-xs leading-5 text-base-medium";
		body.textContent =
			"Public visitors will see these links as plain text until the linked pages or files are published.";

		const list = document.createElement("ul");
		list.className = "flex flex-col gap-1 pl-4 text-xs list-disc";
		for (const item of links) {
			const li = document.createElement("li");
			li.className = "text-base-dark";
			if (item.url) {
				const link = document.createElement("a");
				link.href = item.url;
				link.target = "_blank";
				link.rel = "noopener noreferrer";
				link.dataset.kind = item.kind === "file" ? "file" : "page";
				link.className = `${STYLES.link.default} font-medium`;
				link.textContent = item.label || "Private link";
				li.append(link);
			} else {
				const text = document.createElement("span");
				text.className = "font-medium";
				text.textContent = item.label || "Private link";
				li.append(text);
			}
			const kindTag = document.createElement("span");
			kindTag.className = "ml-1.5 text-base-medium";
			kindTag.textContent = `(${item.kind === "file" ? "file" : "page"})`;
			li.append(kindTag);
			list.append(li);
		}

		box.append(header, body, list);
		return box;
	}

	_buildPreviewPickerElement(mount: MountedFormState) {
		const target = mount.target;
		const images = this._previewImages(target);
		const allowUpload = this._allowPreviewUpload(target);
		if (!images.length && !allowUpload) return null;
		const selected = this._publicSettings(target).preview_image_asset || "";
		const fieldset = document.createElement("fieldset");
		fieldset.className = "flex flex-col gap-3";
		const legend = document.createElement("legend");
		legend.className = "mb-2 text-sm font-semibold text-base-dark";
		legend.textContent = "Sharing preview image";
		fieldset.append(legend);

		const options = [
			{
				name: "",
				url: target.dataset.siteImage,
				alt: "Site image",
			},
			...images,
		];
		const grid = document.createElement("div");
		grid.className = "grid grid-cols-2 gap-3 sm:grid-cols-3";
		for (const option of options) {
			const choice = primitives.radio({
				label: option.name ? option.alt || "Document image" : "Site image",
				name: "preview-image-asset",
				value: option.name,
				checked: option.name === selected,
				kind: this.kind,
			});
			choice.classList.add(
				"flex-col",
				"items-start",
				"rounded-md",
				"border",
				"border-base-light/70",
				"p-2",
			);
			const image = document.createElement("img");
			image.src = option.url as string;
			image.alt = option.alt || "";
			image.className = "aspect-video w-full rounded object-cover";
			choice.prepend(image);
			grid.append(choice);
		}
		fieldset.append(grid);

		if (allowUpload) {
			const uploadId = `doc-settings-upload-${++nextSettingsInstanceId}`;
			const uploadHintId = `${uploadId}-hint`;
			const uploadSection = document.createElement("div");
			uploadSection.dataset.role = "preview-image-upload-section";
			uploadSection.className =
				"flex flex-col gap-2 rounded-md border border-dashed border-base-light/80 bg-base-bg/40 p-3";

			const uploadLabel = document.createElement("label");
			uploadLabel.htmlFor = uploadId;
			uploadLabel.className = "text-xs font-semibold text-base-dark";
			uploadLabel.textContent = "Upload custom preview image (optional)";

			const uploadInput = document.createElement("input");
			uploadInput.id = uploadId;
			uploadInput.name = "preview-image-upload";
			uploadInput.type = "file";
			uploadInput.accept = "image/png,image/jpeg,image/gif,image/webp";
			uploadInput.setAttribute("aria-describedby", uploadHintId);
			uploadInput.className =
				"block w-full text-xs text-base-medium file:mr-3 file:rounded-md file:border file:border-base-light/70 file:bg-surface file:px-3 file:py-1.5 file:text-xs file:font-semibold file:text-base-dark hover:file:bg-base-bg";

			const uploadHint = document.createElement("p");
			uploadHint.id = uploadHintId;
			uploadHint.className = "text-xs leading-5 text-base-medium";
			uploadHint.textContent =
				"PNG, JPEG, GIF, or WebP up to 10 MB. Uploading selects it automatically when you save.";

			const staging = document.createElement("div");
			staging.dataset.role = "preview-upload-staging";
			staging.hidden = true;
			staging.className = "flex items-center gap-3 pt-1";

			const stagingThumb = document.createElement("img");
			stagingThumb.alt = "Selected preview image";
			stagingThumb.className =
				"h-12 w-20 shrink-0 rounded border border-base-light/60 object-cover";
			const stagingName = document.createElement("span");
			stagingName.dataset.role = "preview-upload-name";
			stagingName.className = "min-w-0 flex-1 truncate text-xs text-base-dark";
			const clearUpload = document.createElement("button");
			clearUpload.type = "button";
			clearUpload.dataset.role = "clear-preview-upload";
			clearUpload.className =
				"inline-flex min-h-8 shrink-0 items-center rounded-md border border-base-light/70 bg-surface px-2.5 py-1 text-xs font-semibold text-base-medium hover:bg-base-bg hover:text-base-dark focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-kind-default";
			clearUpload.dataset.kind = this.kind;
			clearUpload.textContent = "Clear";
			staging.append(stagingThumb, stagingName, clearUpload);

			let removeWrapper: HTMLElement | null = null;
			if (this._hasUploadedPreview(target)) {
				removeWrapper = primitives.checkbox({
					label: "Remove uploaded preview image on save",
					name: "remove-preview-image",
					value: "true",
					checked: false,
					kind: this.kind,
				});
			}

			let objectUrl: string | null = null;
			const revokeUrl = () => {
				if (objectUrl) {
					URL.revokeObjectURL(objectUrl);
					objectUrl = null;
				}
			};
			const syncUploadPreview = () => {
				revokeUrl();
				const file = uploadInput.files?.[0] ?? null;
				if (!file) {
					staging.hidden = true;
					stagingName.textContent = "";
					stagingThumb.removeAttribute("src");
					if (removeWrapper) removeWrapper.hidden = false;
					return;
				}
				staging.hidden = false;
				stagingName.textContent = file.name;
				if (typeof URL.createObjectURL === "function") {
					objectUrl = URL.createObjectURL(file);
					stagingThumb.src = objectUrl;
				}
				if (removeWrapper) {
					removeWrapper.hidden = true;
					const cb = removeWrapper.querySelector<HTMLInputElement>("input");
					if (cb) cb.checked = false;
				}
			};
			const onClearUpload = () => {
				uploadInput.value = "";
				syncUploadPreview();
				uploadInput.dispatchEvent(new Event("change", { bubbles: true }));
			};
			mount.disposables.listen(uploadInput, "change", syncUploadPreview);
			mount.disposables.listen(clearUpload, "click", onClearUpload);
			mount.disposables.add(revokeUrl);

			uploadSection.append(uploadLabel, uploadInput, staging, uploadHint);
			if (removeWrapper) uploadSection.append(removeWrapper);
			fieldset.append(uploadSection);
		}

		return fieldset;
	}

	buildHtml(mount: MountedFormState = this._ensureMount()) {
		const status = this._buildStatusElement(mount);
		const visibility = this._buildVisibilityGroupElement(mount);
		const discovery = this._buildDiscoveryElement(mount);
		const syncVisibility = () => {
			const checked = visibility.querySelector<HTMLInputElement>(
				"input[name='visibility']:checked",
			);
			discovery.hidden = checked?.value !== "public";
		};
		syncVisibility();
		mount.disposables.listen(visibility, "change", syncVisibility);
		return [status, visibility, discovery];
	}

	_syncDatasetFrom(updatedTarget: HTMLElement) {
		this.url = updatedTarget.dataset.url || null;
		for (const name of [
			"publicSettings",
			"previewImages",
			"allowPreviewUpload",
			"hasUploadedPreview",
			"privateLinks",
			"analyticsUrl",
			"directoryCategories",
			"siteIndexing",
			"siteDirectory",
			"siteImage",
		]) {
			if (updatedTarget.dataset[name] !== undefined) {
				this.target.dataset[name] = updatedTarget.dataset[name];
			} else if (name === "analyticsUrl" || name === "privateLinks") {
				delete this.target.dataset[name];
			}
		}
	}

	_syncPrivateLinksWarningDom() {
		const wrapper = this.target.querySelector<HTMLElement>(
			"[data-role='public-options']",
		);
		if (!wrapper) return;
		const existing = wrapper.querySelector<HTMLElement>(
			"[data-role='private-links-warning']",
		);
		const nextWarning = this._buildPrivateLinksWarning(this.target);
		if (existing && nextWarning) {
			existing.replaceWith(nextWarning);
		} else if (existing) {
			existing.remove();
		} else if (nextWarning) {
			const discovery = wrapper.querySelector<HTMLElement>(
				"[data-role='discovery-section']",
			);
			if (discovery) {
				wrapper.insertBefore(nextWarning, discovery);
			} else {
				wrapper.prepend(nextWarning);
			}
		}
	}

	onActivated() {
		if (
			!this.initialized ||
			this.entityLabel !== "page" ||
			!this.target?.dataset.route
		) {
			return;
		}
		if (this._freshFromLoad) {
			this._freshFromLoad = false;
			return;
		}
		void this._refreshOnActivate();
	}

	onDeactivated() {
		this._freshFromLoad = false;
		this._openRefreshSeq += 1;
	}

	async _refreshOnActivate() {
		const route = this.target?.dataset.route;
		if (!route) return;
		const seq = ++this._openRefreshSeq;
		const response = await request.get(route, null, {
			replaceErrorPage: false,
		});
		if (this._destroyed || seq !== this._openRefreshSeq || !response?.ok) {
			return;
		}
		const htmlDoc =
			response.html && typeof response.html !== "string" ? response.html : null;
		const updatedTarget = htmlDoc?.querySelector<HTMLElement>(
			`[data-widget='${this.name}']`,
		);
		if (!updatedTarget) return;

		const prevPrivateLinks = this.target.dataset.privateLinks || "";
		const nextPrivateLinks = updatedTarget.dataset.privateLinks || "";
		const structuralChanged =
			(updatedTarget.dataset.url || "") !== (this.target.dataset.url || "") ||
			(updatedTarget.dataset.previewImages || "") !==
				(this.target.dataset.previewImages || "") ||
			(updatedTarget.dataset.hasUploadedPreview || "") !==
				(this.target.dataset.hasUploadedPreview || "") ||
			(updatedTarget.dataset.publicSettings || "") !==
				(this.target.dataset.publicSettings || "");

		if (structuralChanged && !this.unsavedState) {
			this._syncDatasetFrom(updatedTarget);
			await this.applyLocalRevision(response as FormRevisionResponse);
			return;
		}

		if (prevPrivateLinks !== nextPrivateLinks) {
			if (updatedTarget.dataset.privateLinks !== undefined) {
				this.target.dataset.privateLinks = updatedTarget.dataset.privateLinks;
			} else {
				delete this.target.dataset.privateLinks;
			}
			this._syncPrivateLinksWarningDom();
		}
	}

	updated(response: FormRevisionResponse) {
		super.updated(response);
		const updatedTarget = (response.html || null)?.querySelector<HTMLElement>(
			`[data-widget='${this.name}']`,
		);
		if (updatedTarget) {
			this._syncDatasetFrom(updatedTarget);
			this._freshFromLoad = true;
		}
	}
}
