import { SelectBox } from "../elements/combobox/index.ts";
import { primitives } from "../elements/primitives.ts";
import { STYLES } from "../generated/styles.mjs";
import type { FormRevisionResponse } from "../types/forms";
import {
	FormWidget,
	type FormWidgetSettings,
	type RevisionDraft,
} from "./base/formWidget.ts";

const PUBLIC_DIRECTORY_ROOT = "__public_pages__";

interface PublicDocumentSettings {
	allow_indexing?: boolean;
	title?: string;
	description?: string;
	directory_category?: string;
	directory_order?: number | null;
	preview_image_asset?: string;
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
		const status = document.createElement("p");
		status.className = "font-base font-semibold text-base-dark";
		const label = this.entityLabel;
		if (this.url) {
			const a = document.createElement("a");
			a.dataset.kind = this.kind;
			a.className = STYLES.link.default;
			a.href = this.url;
			a.textContent = this.url;
			status.append(
				`This ${label} is public. It can be viewed at this URL: `,
				a,
				".",
			);
		} else {
			status.textContent = `This ${label} is private.`;
		}
		return status;
	}

	get visibilityGroupElement() {
		const visibilityGroup = document.createElement("fieldset");
		visibilityGroup.className = "flex flex-row gap-4";

		const options = [
			{ label: "Public", value: "public", checked: !!this.url },
			{ label: "Private", value: "private", checked: !this.url },
		];

		options.forEach((option) => {
			visibilityGroup.appendChild(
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
		return visibilityGroup;
	}

	get discoveryElement() {
		const settings = this.publicSettings;
		const wrapper = document.createElement("div");
		wrapper.className =
			"flex flex-col gap-3 border-t border-base-light/60 pt-4";

		const heading = document.createElement("h3");
		heading.className = "font-semibold text-base-dark";
		heading.textContent = "Public discovery and sharing preview";

		const label = this.entityLabel;
		const isFile = label === "file";

		const siteState = document.createElement("p");
		siteState.className = "text-sm text-base-medium";
		siteState.textContent =
			this.target?.dataset.siteIndexing === "true"
				? `Site discovery is on. This ${label} can opt out or choose how it is grouped in the public directory.`
				: "Site discovery is off. These settings will be ready if it is enabled later.";

		const marker = document.createElement("input");
		marker.type = "hidden";
		marker.name = "public-settings-present";
		marker.value = "true";

		const indexing = primitives.checkbox({
			label: `Allow this ${label} to appear in search results`,
			name: "allow-indexing",
			value: "true",
			checked: settings.allow_indexing !== false,
			kind: this.kind,
		});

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
		const categoryGuidance = document.createElement("p");
		categoryGuidance.className = "text-sm text-base-medium";
		categoryGuidance.textContent = isFile
			? "Choosing a category publishes that category name in the directory. Only categories already attached to this file's page are available."
			: "Choosing a category publishes that category name in the directory. Only categories already attached to this page are available.";

		const directoryOrder = primitives.input({
			label: "Public directory order (optional)",
			name: "directory-order",
			type: "number",
			value:
				settings.directory_order != null
					? String(settings.directory_order)
					: "",
			placeholder: "Leave blank to sort alphabetically (1 shows first)",
			kind: this.kind,
		});
		const orderInput = directoryOrder.querySelector("input");
		if (orderInput) {
			orderInput.min = "1";
			orderInput.max = "9999";
			orderInput.step = "1";
		}

		wrapper.append(
			heading,
			siteState,
			marker,
			indexing,
			title,
			description,
			directoryCategory,
			categoryGuidance,
			directoryOrder,
		);
		const previews = this.previewPickerElement;
		if (previews) wrapper.append(previews);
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
		return [
			this.statusElement,
			this.visibilityGroupElement,
			this.discoveryElement,
		];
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
