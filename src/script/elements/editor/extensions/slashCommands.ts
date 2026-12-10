import type { Editor, Range } from "@tiptap/core";
import { STYLES } from "../../../generated/styles.mjs";
import { setIcon } from "../../../shared/icons.ts";
import { generateElementId } from "../../../shared/utilities.ts";
import { CaretSuggestionPopup } from "./caretSuggestionPopup.ts";
import type { EditorUIContext } from "./ui.ts";

export interface SlashCommandItem {
	id: string;
	title: string;
	icon: string;
	keywords: string[];
	isAvailable?: (editor: Editor, toolbar: EditorUIContext) => boolean;
	execute: (editor: Editor, range: Range, toolbar: EditorUIContext) => void;
}

export interface SlashQuery extends Range {
	query: string;
}

export const SLASH_COMMANDS: SlashCommandItem[] = [
	{
		id: "heading1",
		title: "Heading 1",
		icon: "h1",
		keywords: ["h1", "title", "heading", "large"],
		execute: (editor, range) => {
			editor
				.chain()
				.focus()
				.deleteRange(range)
				.toggleHeading({ level: 1 })
				.run();
		},
	},
	{
		id: "heading2",
		title: "Heading 2",
		icon: "h2",
		keywords: ["h2", "subtitle", "section", "heading"],
		execute: (editor, range) => {
			editor
				.chain()
				.focus()
				.deleteRange(range)
				.toggleHeading({ level: 2 })
				.run();
		},
	},
	{
		id: "heading3",
		title: "Heading 3",
		icon: "h3",
		keywords: ["h3", "subheading", "heading"],
		execute: (editor, range) => {
			editor
				.chain()
				.focus()
				.deleteRange(range)
				.toggleHeading({ level: 3 })
				.run();
		},
	},
	{
		id: "bulletList",
		title: "Bullet List",
		icon: "listUl",
		keywords: ["ul", "bullets", "list", "unordered"],
		execute: (editor, range) => {
			editor.chain().focus().deleteRange(range).toggleBulletList().run();
		},
	},
	{
		id: "orderedList",
		title: "Ordered List",
		icon: "listOl",
		keywords: ["ol", "numbered", "numbers", "list"],
		execute: (editor, range) => {
			editor.chain().focus().deleteRange(range).toggleOrderedList().run();
		},
	},
	{
		id: "taskList",
		title: "Task List",
		icon: "checklist",
		keywords: ["todo", "checklist", "checkbox", "tasks", "check"],
		execute: (editor, range) => {
			editor.chain().focus().deleteRange(range).toggleTaskList().run();
		},
	},
	{
		id: "blockquote",
		title: "Blockquote",
		icon: "quoteRight",
		keywords: ["quote", "cite", "blockquote"],
		execute: (editor, range) => {
			editor.chain().focus().deleteRange(range).toggleBlockquote().run();
		},
	},
	{
		id: "calloutNote",
		title: "Callout",
		icon: "calloutNote",
		keywords: ["callout", "note", "info", "admonition", "box", "banner"],
		execute: (editor, range) => {
			editor
				.chain()
				.focus()
				.deleteRange(range)
				.setCallout({ kind: "note" })
				.run();
		},
	},
	{
		id: "calloutTip",
		title: "Tip Callout",
		icon: "calloutTip",
		keywords: ["tip", "hint", "idea", "callout", "admonition"],
		execute: (editor, range) => {
			editor
				.chain()
				.focus()
				.deleteRange(range)
				.setCallout({ kind: "tip" })
				.run();
		},
	},
	{
		id: "calloutWarning",
		title: "Warning Callout",
		icon: "calloutWarning",
		keywords: ["warning", "alert", "caution", "important", "callout"],
		execute: (editor, range) => {
			editor
				.chain()
				.focus()
				.deleteRange(range)
				.setCallout({ kind: "warning" })
				.run();
		},
	},
	{
		id: "details",
		title: "Toggle",
		icon: "toggle",
		keywords: [
			"toggle",
			"details",
			"collapsible",
			"accordion",
			"expand",
			"fold",
			"summary",
		],
		execute: (editor, range) => {
			editor.chain().focus().deleteRange(range).setDetails().run();
		},
	},
	{
		id: "codeBlock",
		title: "Code Block",
		icon: "code",
		keywords: ["code", "pre", "snippet", "fence"],
		execute: (editor, range) => {
			editor.chain().focus().deleteRange(range).toggleCodeBlock().run();
		},
	},
	{
		id: "horizontalRule",
		title: "Horizontal Rule",
		icon: "minus",
		keywords: ["divider", "hr", "line", "rule", "separator"],
		execute: (editor, range) => {
			editor.chain().focus().deleteRange(range).setHorizontalRule().run();
		},
	},
	{
		id: "table",
		title: "Table",
		icon: "table",
		keywords: ["grid", "rows", "columns", "spreadsheet"],
		isAvailable: (editor) => !editor.isActive("table"),
		execute: (editor, range) => {
			editor
				.chain()
				.focus()
				.deleteRange(range)
				.insertTable({ rows: 3, cols: 3, withHeaderRow: true })
				.run();
		},
	},
	{
		id: "link",
		title: "Link",
		icon: "link",
		keywords: ["url", "href", "hyperlink"],
		execute: (editor, range, toolbar) => {
			editor.chain().focus().deleteRange(range).run();
			void toolbar.openForm("addLink");
		},
	},
	{
		id: "image",
		title: "Image",
		icon: "image",
		keywords: ["img", "photo", "picture", "upload"],
		isAvailable: (_editor, toolbar) => !toolbar.publicLimited,
		execute: (editor, range, toolbar) => {
			editor.chain().focus().deleteRange(range).run();
			void toolbar.openForm("addImage");
		},
	},
	{
		id: "youtube",
		title: "YouTube Video",
		icon: "youtube",
		keywords: ["video", "embed", "yt"],
		execute: (editor, range, toolbar) => {
			editor.chain().focus().deleteRange(range).run();
			void toolbar.openForm("addYouTube");
		},
	},
	{
		id: "generateText",
		title: "Generate Text",
		icon: "generate",
		keywords: ["ai", "write", "draft", "assist"],
		isAvailable: (_editor, toolbar) => toolbar.aiCreate,
		execute: (editor, range, toolbar) => {
			editor.chain().focus().deleteRange(range).run();
			void toolbar.openForm("generateText");
		},
	},
];

export const currentSlashQuery = (editor: Editor): SlashQuery | null => {
	const { selection } = editor.state;
	if (!selection.empty) return null;
	const { $from } = selection;
	if ($from.parent?.type?.spec?.code) return null;
	if ($from.parent?.type?.name === "detailsSummary") return null;
	const before = $from.parent.textBetween(0, $from.parentOffset, "\n", "\n");
	const match = before.match(/(?:^|\s)\/([a-z0-9 -]{0,24})$/i);
	if (!match) return null;
	const raw = match[1];
	if (/^\s/.test(raw)) return null;
	return {
		query: raw.trim().toLowerCase(),
		from: selection.from - (raw.length + 1),
		to: selection.from,
	};
};

export const filterSlashCommands = (
	query: string,
	editor: Editor,
	toolbar: EditorUIContext,
): SlashCommandItem[] => {
	const needle = query.trim().toLowerCase();
	return SLASH_COMMANDS.filter((item) => {
		if (item.isAvailable && !item.isAvailable(editor, toolbar)) return false;
		if (!needle) return true;
		return (
			item.title.toLowerCase().includes(needle) ||
			item.keywords.some((keyword) => keyword.includes(needle))
		);
	});
};

export class SlashCommandMenu {
	declare toolbar: EditorUIContext;
	declare editor: Editor;
	declare active: SlashQuery | null;
	declare items: SlashCommandItem[];
	declare focused: number;
	declare dismissedFrom: number | null;
	declare _destroyed: boolean;
	declare _popup: CaretSuggestionPopup;
	declare _refresh: () => void;

	constructor(toolbar: EditorUIContext) {
		this.toolbar = toolbar;
		this.editor = toolbar.editor;
		this.active = null;
		this.items = [];
		this.focused = 0;
		this.dismissedFrom = null;
		this._destroyed = false;

		this._refresh = this._handleRefresh.bind(this);
		this._popup = new CaretSuggestionPopup({
			editor: this.editor,
			padding: 8,
			fallbackCoords: true,
			roundCoordinates: true,
			keydownMode: "editorUI",
			getItemCount: () => this.items.length,
			onMove: (direction) => {
				this.focused =
					(this.focused + direction + this.items.length) % this.items.length;
				this.render();
			},
			onSelect: () => {
				this._execute(this.items[this.focused]);
			},
			onDismiss: () => {
				this.dismissedFrom = this.active?.from ?? null;
				this.hide();
			},
			onOptionClick: (index) => {
				this._execute(this.items[index]);
			},
		});
	}

	get popup() {
		return this._popup.element;
	}

	set popup(value: HTMLDivElement | null) {
		this._popup.element = value;
	}

	init() {
		if (this._destroyed || !this.editor.view?.dom) return this;
		this._popup.mount({
			id: generateElementId("slash-commands"),
			role: "slash-commands",
			ariaLabel: "Insert block",
			className: `${STYLES.dropdown.panel} ${STYLES.editor.toolbar.portalIconContext} hidden max-h-72 w-56 overflow-y-auto`,
		});

		this.editor.on("update", this._refresh);
		this.editor.on("selectionUpdate", this._refresh);
		return this;
	}

	_isOpen() {
		return this._popup.isOpen();
	}

	_handleRefresh() {
		if (this._destroyed || this.editor.isDestroyed || !this.editor.isEditable) {
			return;
		}
		if (this.toolbar.element?.dataset.openForm !== "false") {
			if (this._isOpen()) this.hide();
			return;
		}
		const active = currentSlashQuery(this.editor);
		if (!active) {
			this.dismissedFrom = null;
			if (this._isOpen()) this.hide();
			return;
		}
		if (active.from === this.dismissedFrom) {
			if (this._isOpen()) this.hide();
			return;
		}
		const matches = filterSlashCommands(
			active.query,
			this.editor,
			this.toolbar,
		);
		if (!matches.length) {
			if (this._isOpen()) this.hide();
			return;
		}
		const prevFocusedId = this.items[this.focused]?.id;
		this.active = active;
		this.items = matches;
		const preservedIndex = prevFocusedId
			? matches.findIndex((item) => item.id === prevFocusedId)
			: -1;
		this.focused = Math.max(preservedIndex, 0);
		this.render();
	}

	render() {
		const popup = this.popup;
		if (this._destroyed || !popup || !this.active) return;
		const options = this.items.map((item, index) => {
			const option = document.createElement("button");
			option.type = "button";
			option.role = "option";
			option.id = `${popup.id}-option-${index}`;
			option.dataset.index = String(index);
			option.dataset.command = item.id;
			option.setAttribute(
				"aria-selected",
				index === this.focused ? "true" : "false",
			);
			option.className = `${STYLES.dropdown.option.action} w-full text-left hover:bg-page-bg ${index === this.focused ? "bg-page-bg text-page-dark" : ""}`;

			const icon = option.appendChild(document.createElement("span"));
			setIcon(icon, item.icon, STYLES.dropdown.icon);

			const label = option.appendChild(document.createElement("span"));
			label.textContent = item.title;
			return option;
		});
		this._popup.show(options, this.focused, this.active.to);
	}

	_execute(item: SlashCommandItem | undefined) {
		const active = this.active;
		if (!item || !active) return;
		this.hide();
		item.execute(
			this.editor,
			{ from: active.from, to: active.to },
			this.toolbar,
		);
	}

	hide() {
		this._popup.hide();
		this.items = [];
		this.active = null;
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		this.hide();
		this.editor.off("update", this._refresh);
		this.editor.off("selectionUpdate", this._refresh);
		this._popup.destroy();
	}
}
