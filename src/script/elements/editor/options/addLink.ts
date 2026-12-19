import { getMarkRange, type Range } from "@tiptap/core";
import { FormController } from "../../../forms/controller.ts";
import { STYLES } from "../../../generated/styles.mjs";
import { ENDPOINTS } from "../../../shared/endpoints.ts";
import { buttons } from "../../buttons.ts";
import {
	type RemoteInputEvent,
	RemoteQueryCombobox,
} from "../../combobox/remote.ts";
import { Results } from "../../combobox/results.ts";
import { querySearchBar } from "../../combobox/search.ts";
import { primitives } from "../../primitives.ts";
import { normalizeLinkAttributes } from "../extensions/linkAttributes.ts";
import type { Toolbar } from "../toolbar.ts";

const ABSOLUTE_URL_PATTERN = /^[a-z][a-z0-9+.-]*:/i;
const BARE_DOMAIN_PATTERN = /^[^\s/]+\.[^\s]+(?:\/.*)?$/;

const fallbackLinkLabel = (href: string) => {
	const trimmed = href.trim();
	if (!trimmed) return "";
	return trimmed.replace(/^https?:\/\//i, "").replace(/\/$/, "") || trimmed;
};

class LinkSearchBox extends RemoteQueryCombobox {
	declare addLink: AddLink;
	declare results: Results;
	declare endpoints: typeof ENDPOINTS.search;
	constructor(element: HTMLInputElement, addLink: AddLink) {
		super(element);
		this.addLink = addLink;
		this.index = "search";
		this.results = new Results(this.index);
		this.endpoints = ENDPOINTS.search;
		this.placement = "bottom-start";
	}

	init() {
		this.styles.panel = `${STYLES.dropdown.panel} ${STYLES.editor.toolbar.portalIconContext} w-64 sm:w-96`;
		super.init();
	}

	_input(event: RemoteInputEvent) {
		const query = event.target.value.trim();
		if (this.addLink.linkHref(query)) {
			this.settleQueryInput({ clear: true });
			return;
		}

		if (query.length >= 2) {
			return this._search(query);
		}
		this.settleQueryInput({ clear: true });
	}

	elementClick(event: MouseEvent) {
		super.elementClick(event);
		if (!this.panelOpen && this.options.length > 0) this.showPanel();
	}

	_search(query: string) {
		return querySearchBar(this, query);
	}

	selectOption(option: HTMLElement) {
		if (!option.dataset.url) return;

		this.results.save(option);
		this.hidePanel();
		let parsedName = "";
		if (option.dataset.result) {
			try {
				const parsed = JSON.parse(option.dataset.result) as { name?: unknown };
				if (typeof parsed?.name === "string") parsedName = parsed.name.trim();
			} catch {
				// Ignore malformed cached result metadata.
			}
		}
		let fallbackText = "";
		if (!option.dataset.name?.trim() && !parsedName) {
			const clone = option.cloneNode(true) as HTMLElement;
			for (const hidden of clone.querySelectorAll(
				'[aria-hidden="true"], .icon, .icon-glyph',
			)) {
				hidden.remove();
			}
			fallbackText = clone.textContent?.trim() || "";
		}
		const title =
			option.dataset.name?.trim() ||
			parsedName ||
			option.querySelector("[data-role='name']")?.textContent?.trim() ||
			fallbackText ||
			"";
		this.addLink.applySearchResult(option.dataset.url, title);
	}
}

interface LinkState {
	attrs: { href?: string | null };
	range: Range;
}

class AddLink {
	declare editor: Toolbar["editor"];
	declare usedWithEditor: boolean;
	declare trackUnsavedState: boolean;
	declare _active: boolean;
	declare toolbar: Toolbar;
	declare name: "addLink";
	declare messages: Record<string, string>;
	declare target: HTMLFormElement;
	declare link: HTMLInputElement;
	declare text: HTMLInputElement;
	declare submitButton: HTMLButtonElement;
	declare removeButton: HTMLButtonElement;
	declare submitGroup: HTMLDivElement;
	declare html: HTMLElement[];
	declare form: FormController;
	declare linkState: LinkState | null;
	declare combobox: LinkSearchBox | null;
	declare _initialText: string;
	declare _caretPos: number | null;
	declare _pendingSearchTitle: string;

	constructor(toolbar: Toolbar) {
		this.toolbar = toolbar;
		this.editor = toolbar.editor;
		this.submit = this.submit.bind(this);
		this.name = "addLink" as const;
		this.messages = {
			link: "Please add a URL",
			submit: "Set Link",
		};
		this.usedWithEditor = false;
		this.trackUnsavedState = false;
		this._onSelectionUpdate = this._onSelectionUpdate.bind(this);
		this._active = false;
		this.linkState = null;
		this.combobox = null;
		this._initialText = "";
		this._caretPos = null;
		this._pendingSearchTitle = "";
	}

	get active() {
		return this._active;
	}

	set active(value: boolean) {
		this._active = value;
		if (value) {
			this.captureSelection();
			this.focus();
			this.editor.on("selectionUpdate", this._onSelectionUpdate);
		} else {
			this.editor.off("selectionUpdate", this._onSelectionUpdate);
			this.editor.commands.clearSelectionHighlight();
		}
	}

	get emailMode() {
		return this.toolbar.kind === "email";
	}

	_onSelectionUpdate() {
		if (this._active) {
			this.captureSelection();
		}
	}

	init() {
		this.target = this.toolbar.element.appendChild(
			document.createElement("form"),
		);
		this.target.className = `mt-4 hidden flex-col gap-4 rounded-md border border-base-light/50 bg-surface p-4 group-data-[open-form="addLink"]/toolbar:flex`;
		this.target.dataset.option = this.name;

		this.link = primitives.input({
			name: "link",
			placeholder: "Paste URL or search...",
			type: "search",
		});
		this.combobox = new LinkSearchBox(this.link, this);

		this.text = primitives.input({
			name: "text",
			placeholder: "Link text (optional)",
			type: "text",
		});

		this.submitButton = buttons.submit({
			kind: "editor",
		});
		this.removeButton = buttons.default({
			type: "button",
			text: "Remove link",
			style:
				"cursor-pointer rounded-md border border-base-light bg-surface px-3 py-1.5 text-sm font-semibold text-delete-default shadow-sm hover:bg-base-bg focus-visible:outline-2 focus-visible:outline-kind-default",
			data: { role: "remove-link" },
		});
		this.removeButton.hidden = true;
		this.removeButton.addEventListener("click", () =>
			this._removeCurrentLink(),
		);

		this.submitGroup = document.createElement("div");
		this.submitGroup.dataset.role = "submit-group";
		this.submitGroup.className = "flex flex-row flex-wrap items-center gap-2";
		this.submitGroup.append(this.submitButton, this.removeButton);

		this.html = [this.link, this.text, this.submitGroup];

		this.form = new FormController(this);
		this.form.init();
		this.form.destroyables.push(this.combobox);
		this.combobox.init();
	}

	focus() {
		this.link?.focus();
		this.link?.select();
	}

	captureSelection() {
		const { from, to } = this.editor.state.selection;
		if (from !== to) {
			this.editor.commands.setSelectionHighlight();
		} else {
			this.editor.commands.clearSelectionHighlight();
		}
		this.linkState = this.findCurrentLink();
		const activeRange = this.activeRange();
		this._caretPos = activeRange ? null : from;
		this._pendingSearchTitle = "";
		this.link.value = this.displayHref(this.linkState?.attrs?.href || "");
		const currentText = activeRange
			? this.editor.state.doc.textBetween(activeRange.from, activeRange.to, " ")
			: "";
		this._initialText = currentText;
		if (this.text) this.text.value = currentText;
		if (this.removeButton) this.removeButton.hidden = !this.linkState;
	}

	findCurrentLink() {
		const linkType = this.editor.state.schema.marks.link;
		if (!linkType) return null;

		const { selection } = this.editor.state;
		if (selection.empty) {
			const range = getMarkRange(selection.$from, linkType);
			return range ? this.singleLinkInRange(range) : null;
		}

		return this.singleLinkInRange({
			from: selection.from,
			to: selection.to,
		});
	}

	singleLinkInRange(range: Range): LinkState | null {
		const linkType = this.editor.state.schema.marks.link;
		const links = new Map<string, Range & { attrs: LinkState["attrs"] }>();

		this.editor.state.doc.nodesBetween(range.from, range.to, (node, pos) => {
			if (!node.isText) return true;

			const mark = node.marks.find((mark) => mark.type === linkType);
			if (!mark) return true;

			const key = JSON.stringify(mark.attrs);
			const from = Math.max(range.from, pos);
			const to = Math.min(range.to, pos + node.nodeSize);
			const link = links.get(key) || { attrs: mark.attrs, from, to };
			link.from = Math.min(link.from, from);
			link.to = Math.max(link.to, to);
			links.set(key, link);

			return true;
		});

		const values = Array.from(links.values());
		if (values.length !== 1) return null;

		const link = values[0];
		return {
			attrs: link.attrs,
			range: { from: link.from, to: link.to },
		};
	}

	highlightRange() {
		return this.editor.commands.getSelectionHighlightRange();
	}

	activeRange() {
		return this.linkState?.range || this.highlightRange();
	}

	displayHref(href: string) {
		if (!href || !this.emailMode) return href;

		return this.fullyQualifiedUrl(href) || href;
	}

	linkHref(value: string) {
		const href = value.trim();
		if (!href) return "";

		if (this.emailMode) {
			return this.fullyQualifiedUrl(href);
		}

		if (
			ABSOLUTE_URL_PATTERN.test(href) ||
			href.startsWith("//") ||
			href.startsWith("/") ||
			href.startsWith("#") ||
			href.startsWith("?")
		) {
			return href;
		}

		if (BARE_DOMAIN_PATTERN.test(href)) {
			return `https://${href}`;
		}

		return null;
	}

	fullyQualifiedUrl(value: string) {
		const href = value.trim();
		if (!href) return "";

		try {
			if (ABSOLUTE_URL_PATTERN.test(href)) {
				return new URL(href).href;
			}

			if (href.startsWith("//")) {
				return new URL(`${window.location.protocol}${href}`).href;
			}

			if (
				href.startsWith("/") ||
				href.startsWith("#") ||
				href.startsWith("?")
			) {
				return new URL(href, window.location.origin).href;
			}

			return new URL(`https://${href}`).href;
		} catch (_error) {
			return null;
		}
	}

	linkAttributes(href: string) {
		if (this.emailMode) return { href };

		return normalizeLinkAttributes({ href });
	}

	applySearchResult(url: string, title = "") {
		const href = this.emailMode ? this.fullyQualifiedUrl(url) : url;
		if (!href) {
			this.form.showError(this.messages.link);
			return;
		}

		this._pendingSearchTitle = title.trim();
		this.link.value = href;
		this.submit();
	}

	_removeCurrentLink() {
		const range = this.activeRange();
		const linkRange =
			this.linkState?.range ||
			(range ? this.singleLinkInRange(range)?.range : null);
		if (!linkRange) return;
		this.editor.chain().focus().setTextSelection(linkRange).unsetLink().run();
		this.form.resetSubmitButton();
		void this.toolbar.closeForm(this.name);
	}

	reset() {
		this.linkState = null;
		this._initialText = "";
		this._caretPos = null;
		this._pendingSearchTitle = "";
		this.link.value = "";
		if (this.text) this.text.value = "";
		if (this.removeButton) this.removeButton.hidden = true;
		this.combobox?.hidePanel();
		this.form?.resetSubmitButton();
	}

	submit() {
		const range = this.activeRange();
		const href = this.linkHref(this.link.value);
		const customText = this.text?.value.trim() || "";

		if (href && range) {
			const attrs = this.linkAttributes(href);
			if (customText && customText !== this._initialText) {
				this.editor
					.chain()
					.focus()
					.insertContentAt(range, {
						type: "text",
						text: customText,
						marks: [{ type: "link", attrs }],
					})
					.run();
			} else {
				this.editor
					.chain()
					.focus()
					.setTextSelection(range)
					.setLink(attrs)
					.run();
			}
			this.form.resetSubmitButton();
			void this.toolbar.closeForm(this.name);
		} else if (href && !range) {
			const attrs = this.linkAttributes(href);
			const label =
				customText || this._pendingSearchTitle || fallbackLinkLabel(href);
			const insertPos = Math.min(
				Math.max(0, this._caretPos ?? this.editor.state.selection.from),
				this.editor.state.doc.content.size,
			);
			this.editor
				.chain()
				.focus()
				.setTextSelection(insertPos)
				.insertContent([
					{
						type: "text",
						text: label,
						marks: [{ type: "link", attrs }],
					},
					{ type: "text", text: " " },
				])
				.run();
			this.form.resetSubmitButton();
			void this.toolbar.closeForm(this.name);
		} else if (!this.link.value.trim() && range) {
			const linkRange =
				this.linkState?.range || this.singleLinkInRange(range)?.range;
			if (!linkRange) {
				this.form.showError(this.messages.link);
				return;
			}
			this.editor.chain().focus().setTextSelection(linkRange).unsetLink().run();
			this.form.resetSubmitButton();
			void this.toolbar.closeForm(this.name);
		} else {
			this.form.showError(this.messages.link);
		}
	}

	destroy() {
		this.form?.destroy();
	}
}

export { AddLink as addLink };
