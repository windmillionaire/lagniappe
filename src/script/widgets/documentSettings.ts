import { SelectBox } from "../elements/combobox/index.ts";
import { primitives } from "../elements/primitives.ts";
import { STYLES } from "../generated/styles.mjs";
import { setIcon } from "../shared/icons.ts";
import { copyPublicUrl } from "../shared/publicShare.ts";
import type { FormRevisionResponse } from "../types/forms";
import {
	FormWidget,
	type FormWidgetSettings,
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

export class DocumentSettings extends FormWidget {
	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		const labelTitle = this.entityLabel === "file" ? "File" : "Page";
		this.messages = {
			submit: `Update Public ${labelTitle}`,
			submitting: "Updating",
			submitted: "Updated",
		};
	}

	get entityLabel(): "page" | "file" {
		return this.target?.dataset.entityLabel === "file" ? "file" : "page";
	}

	get defaultDirectoryLabel(): string {
		return (
			this.target?.dataset.directoryDefaultLabel ||
			(this.entityLabel === "file" ? "Public Files" : "Public Pages")
		);
	}

	get publicSettings(): PublicDocumentSettings {
		try {
			return JSON.parse(this.target?.dataset.publicSettings || "{}");
		} catch {
			return {};
		}
	}

	get previewImages(): DocumentPreviewImage[] {
		try {
			return JSON.parse(this.target?.dataset.previewImages || "[]");
		} catch {
			return [];
		}
	}

	get directoryCategories(): DirectoryCategory[] {
		try {
			return JSON.parse(this.target?.dataset.directoryCategories || "[]");
		} catch {
			return [];
		}
	}

	get url() {
		return this.target?.dataset.url || null;
	}

	get formData() {
		const data = super.formData;
		if (data.get("directory-category") === PUBLIC_DIRECTORY_ROOT) {
			data.set("directory-category", "");
		}
		return data;
	}

	extractRemoteFields(target: HTMLElement): Record<string, string[]> {
		let settings: PublicDocumentSettings = {};
		try {
			settings = JSON.parse(
				target.dataset.publicSettings || "{}",
			) as PublicDocumentSettings;
		} catch {
			settings = {};
		}
		let images: DocumentPreviewImage[] = [];
		try {
			const parsed = JSON.parse(target.dataset.previewImages || "[]");
			if (Array.isArray(parsed)) images = parsed as DocumentPreviewImage[];
		} catch {
			images = [];
		}
		const fields: Record<string, string[]> = {
			visibility: [target.dataset.url ? "public" : "private"],
			"public-settings-present": ["true"],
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
		if (images.length > 0) {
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

	get statusElement() {
		const label = this.entityLabel;
		if (!this.url) {
			const status = document.createElement("p");
			status.className = "font-base font-semibold text-base-dark";
			status.textContent = `This ${label} is private.`;
			return status;
		}

		const publicUrl = this.url;
		const card = document.createElement("div");
		card.dataset.role = "public-status";
		card.className =
			"flex flex-col gap-3 rounded-md border border-base-light/60 bg-base-bg/60 p-3.5 sm:flex-row sm:items-center sm:justify-between";

		const summary = document.createElement("p");
		summary.className = "min-w-0 text-sm text-base-dark";
		const lead = document.createElement("span");
		lead.className = "font-semibold";
		lead.textContent = `This ${label} is public.`;
		const a = document.createElement("a");
		a.dataset.kind = this.kind;
		a.className = `${STYLES.link.default} mt-0.5 block break-all font-normal`;
		a.href = publicUrl;
		a.target = "_blank";
		a.rel = "noopener noreferrer";
		a.textContent = publicUrl;
		summary.append(lead, " ", a);

		const actions = document.createElement("div");
		actions.className = "flex shrink-0 items-center gap-2";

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
		copyButton.addEventListener("click", onCopy);
		this.destroyables.push({
			destroy() {
				copyButton.removeEventListener("click", onCopy);
				if (resetTimer !== null) {
					clearTimeout(resetTimer);
					resetTimer = null;
				}
			},
		});

		actions.append(copyButton, copyStatus);
		card.append(summary, actions);
		return card;
	}

	get visibilityGroupElement() {
		const visibilityGroup = document.createElement("fieldset");
		visibilityGroup.className = "flex flex-col gap-2";

		const legend = document.createElement("legend");
		legend.className = "mb-1 text-sm font-semibold text-base-dark";
		legend.textContent = "Visibility";
		visibilityGroup.appendChild(legend);

		const row = document.createElement("div");
		row.className = "flex flex-row gap-4";

		const options = [
			{ label: "Public", value: "public", checked: !!this.url },
			{ label: "Private", value: "private", checked: !this.url },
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

	get discoveryElement() {
		const settings = this.publicSettings;
		const showInDirectory = resolveShowInDirectory(settings);
		const instanceId = `doc-settings-${++nextSettingsInstanceId}`;
		const wrapper = document.createElement("div");
		wrapper.dataset.role = "public-options";
		wrapper.className =
			"flex flex-col gap-4 border-t border-base-light/60 pt-4";

		const label = this.entityLabel;
		const isFile = label === "file";
		const siteIndexingOn = this.target?.dataset.siteIndexing === "true";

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

		if (!siteIndexingOn) {
			const siteState = document.createElement("p");
			siteState.dataset.role = "site-discovery-state";
			siteState.className =
				"rounded-md bg-base-bg/70 px-3 py-2 text-xs leading-5 text-base-medium";
			siteState.textContent =
				"Site discovery is currently off in Site Settings. These preferences will take effect if it is enabled later.";
			discoveryBody.append(siteState);
		}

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
		showOnHomeHint.textContent = `Include this ${label} in the public directory. Uncheck to keep it reachable only by direct link.`;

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
					label: this.defaultDirectoryLabel,
					value: PUBLIC_DIRECTORY_ROOT,
					selected: !settings.directory_category,
				},
				...this.directoryCategories.map((category) => ({
					label: category.name,
					value: category.id,
					selected: category.id === settings.directory_category,
				})),
			],
		});
		directoryCategory.dataset.role = "directory-category";
		const directoryCategorySelect = new SelectBox(directoryCategory);
		directoryCategorySelect.init();
		this.destroyables.push(directoryCategorySelect);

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
			showOnHomeInput.addEventListener("change", syncPlacement);
			this.destroyables.push({
				destroy() {
					showOnHomeInput.removeEventListener("change", syncPlacement);
				},
			});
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
		indexingHint.textContent = `Include this ${label} in sitemap.xml and allow search engines to index it.`;
		searchOption.append(indexing, indexingHint);

		discoveryBody.append(homepageOption, searchOption);
		discoveryCard.append(discoveryFieldset);

		// Section 2: Title, description & social sharing preview
		const previewCard = document.createElement("div");
		previewCard.dataset.role = "preview-section";
		previewCard.className =
			"rounded-md border border-base-light/60 bg-surface p-4";

		const previewFieldset = document.createElement("fieldset");
		const previewLegend = document.createElement("legend");
		previewLegend.className = "mb-3 text-sm font-semibold text-base-dark";
		previewLegend.textContent = "Sharing and listing preview";
		const previewBody = document.createElement("div");
		previewBody.className = "flex flex-col gap-3";
		previewFieldset.append(previewLegend, previewBody);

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

		previewBody.append(title, description);
		const previews = this.previewPickerElement;
		if (previews) previewBody.append(previews);
		previewCard.append(previewFieldset);

		wrapper.append(marker, discoveryCard, previewCard);
		return wrapper;
	}

	get previewPickerElement() {
		const images = this.previewImages;
		if (!images.length) return null;
		const selected = this.publicSettings.preview_image_asset || "";
		const fieldset = document.createElement("fieldset");
		fieldset.className = "flex flex-col gap-2";
		const legend = document.createElement("legend");
		legend.className = "mb-2 font-semibold text-base-dark";
		legend.textContent = "Sharing preview image";
		fieldset.append(legend);

		const options = [
			{
				name: "",
				url: this.target.dataset.siteImage,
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
		return fieldset;
	}

	get html() {
		const status = this.statusElement;
		const visibility = this.visibilityGroupElement;
		const discovery = this.discoveryElement;
		const syncVisibility = () => {
			const checked = visibility.querySelector<HTMLInputElement>(
				"input[name='visibility']:checked",
			);
			discovery.hidden = checked?.value !== "public";
		};
		syncVisibility();
		visibility.addEventListener("change", syncVisibility);
		this.destroyables.push({
			destroy() {
				visibility.removeEventListener("change", syncVisibility);
			},
		});
		return [status, visibility, discovery];
	}

	updated(response: FormRevisionResponse) {
		super.updated(response);
		const updatedTarget = (response.html || null)?.querySelector<HTMLElement>(
			`[data-widget='${this.name}']`,
		);
		if (updatedTarget) {
			this.url = updatedTarget.dataset.url || null;
			for (const name of [
				"publicSettings",
				"previewImages",
				"directoryCategories",
				"siteIndexing",
				"siteImage",
			]) {
				if (updatedTarget.dataset[name] !== undefined) {
					this.target.dataset[name] = updatedTarget.dataset[name];
				}
			}
		}
	}
}
