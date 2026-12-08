import type { ChainedCommands } from "@tiptap/core";
import type { STYLES } from "../../generated/styles.mjs";
import type { PollingCoordinator } from "../../shared/polling.ts";
import type { SyncManager } from "../../shared/sync.ts";
import type { FORM_REGISTRY, OPTION_REGISTRY } from "./options/registry.ts";

type EditorSyncManager = Pick<SyncManager, "state" | "sendUpdates"> &
	Partial<Pick<SyncManager, "pull">>;

type EditorPollingCoordinator = Pick<
	PollingCoordinator,
	"subscribe" | "trigger"
> &
	Partial<Pick<PollingCoordinator, "enqueue">>;

export interface EditorView {
	_destroyed?: boolean;
	dataset?: DOMStringMap;
	online?: boolean;
	isDragging?: boolean;
	ensureSyncManager?():
		| Promise<EditorSyncManager | null>
		| EditorSyncManager
		| null;
	syncReady?: Promise<EditorSyncManager | null> | null;
	SyncManager?: EditorSyncManager | null;
	PollingCoordinator?: EditorPollingCoordinator | null;
	ensurePollingCoordinator?():
		| Promise<EditorPollingCoordinator | null>
		| EditorPollingCoordinator
		| null;
	ensureNotifications?(): Promise<{
		upsertNotification?: (notification: unknown) => void;
	} | null>;
	reportStartupError?(
		error: unknown,
		target: HTMLElement,
		context: string,
	): void;
}

export interface EditorEndpoints {
	addImage?: string;
	generateText?: string;
	history?: string;
}

export interface EditorDocumentAttributes {
	target: HTMLElement;
	key?: string | null;
	kind?: keyof typeof STYLES.editor.toolbar.container;
	component?: { key?: string | null } | null;
	endpoints?: EditorEndpoints;
	readonly?: boolean;
	view?: EditorView | null;
}

export type ToolbarOptionCommand = keyof typeof OPTION_REGISTRY;
export type ToolbarFormCommand = keyof typeof FORM_REGISTRY;
type ImageCommand = "setImageAlignment" | "setImageFloat" | "setImageWidth";
type ToolCommand = ToolbarOptionCommand | ImageCommand;
type CommandWithArgument =
	| "toggleHeading"
	| "setTextAlign"
	| "insertTable"
	| ImageCommand;
export type ToolArgument = Parameters<ChainedCommands[CommandWithArgument]>[0];

interface ToolLabel {
	title: string;
	icon: string;
	name?: string;
	form?: boolean;
	shortcut?: string;
}

const isApplePlatform = () => {
	const platform =
		globalThis.navigator?.platform || globalThis.navigator?.userAgent || "";
	return /Mac|iPhone|iPad|iPod/i.test(platform);
};

export const formatShortcut = (shortcut: string): string => {
	const apple = isApplePlatform();
	const parts = shortcut.split("+");
	const formatted = parts.map((part) => {
		if (part === "Mod") return apple ? "⌘" : "Ctrl";
		if (part === "Alt") return apple ? "⌥" : "Alt";
		if (part === "Shift") return apple ? "⇧" : "Shift";
		return part;
	});
	return apple ? formatted.join("") : formatted.join("+");
};

export type ToolSettings = ToolLabel &
	(
		| {
				[Key in CommandWithArgument]: {
					command: Key;
					args: NonNullable<Parameters<ChainedCommands[Key]>[0]>;
				};
		  }[CommandWithArgument]
		| { command: Exclude<ToolCommand, CommandWithArgument>; args?: undefined }
	);

export type ToolbarTool = ToolSettings & { command: ToolbarOptionCommand };
export type ToolbarMenu = ToolbarTool | (ToolLabel & { items: ToolbarTool[] });

const TOOLBAR_TOOLS: ToolbarTool[] = [
	{
		command: "toggleBold",
		icon: "bold",
		title: "Bold",
		name: "bold",
		shortcut: "Mod+B",
	},
	{
		command: "toggleItalic",
		icon: "italic",
		title: "Italic",
		name: "italic",
		shortcut: "Mod+I",
	},
	{ command: "undo", icon: "undo", title: "Undo", shortcut: "Mod+Z" },
	{ command: "redo", icon: "redo", title: "Redo", shortcut: "Mod+Shift+Z" },
];

const TOOLBAR_UTILITY_TOOLS: ToolbarTool[] = [
	{ command: "toggleFocus", icon: "maximize", title: "Toggle Focus" },
];

const TOOLBAR_MENUS: Record<string, ToolbarMenu> = {
	style: {
		icon: "textStyle",
		title: "Style",
		items: [
			{
				command: "setFontFamily",
				title: "Font Family",
				icon: "fontStyle",
				form: true,
			},
			{
				command: "setColor",
				title: "Text Color",
				icon: "textColor",
				form: true,
			},
			{
				command: "toggleUnderline",
				title: "Underline",
				icon: "underline",
				name: "underline",
				shortcut: "Mod+U",
			},
			{
				command: "toggleStrike",
				title: "Strikethrough",
				icon: "strikethrough",
				name: "strike",
				shortcut: "Mod+Shift+S",
			},
			{
				command: "toggleCode",
				title: "Inline Code",
				icon: "code",
				name: "code",
				shortcut: "Mod+E",
			},
			{
				command: "toggleSuperscript",
				title: "Superscript",
				icon: "superscript",
				name: "superscript",
				shortcut: "Mod+.",
			},
			{
				command: "toggleSubscript",
				title: "Subscript",
				icon: "subscript",
				name: "subscript",
				shortcut: "Mod+,",
			},
			{ command: "clearFormat", title: "Clear Format", icon: "clearFormat" },
		],
	},
	headings: {
		icon: "h1",
		title: "Headings",
		items: [
			{
				command: "toggleHeading",
				title: "Heading 1",
				icon: "h1",
				args: { level: 1 },
				name: "level:1",
				shortcut: "Mod+Alt+1",
			},
			{
				command: "toggleHeading",
				title: "Heading 2",
				icon: "h2",
				args: { level: 2 },
				name: "level:2",
				shortcut: "Mod+Alt+2",
			},
			{
				command: "toggleHeading",
				title: "Heading 3",
				icon: "h3",
				args: { level: 3 },
				name: "level:3",
				shortcut: "Mod+Alt+3",
			},
			{
				command: "setParagraph",
				title: "Paragraph",
				icon: "paragraph",
				shortcut: "Mod+Alt+0",
			},
		],
	},
	lists: {
		icon: "lists",
		title: "Lists",
		items: [
			{
				command: "toggleBulletList",
				icon: "listUl",
				title: "Bullet List",
				name: "bulletList",
				shortcut: "Mod+Shift+8",
			},
			{
				command: "toggleOrderedList",
				icon: "listOl",
				title: "Ordered List",
				name: "orderedList",
				shortcut: "Mod+Shift+7",
			},
			{
				command: "toggleTaskList",
				icon: "checklist",
				title: "Task List",
				name: "taskList",
				shortcut: "Mod+Shift+9",
			},
		],
	},
	table: {
		icon: "table",
		title: "Table",
		items: [
			{
				command: "insertTable",
				icon: "table",
				title: "Insert Table",
				args: { rows: 3, cols: 3, withHeaderRow: true },
			},
			{
				command: "toggleHeaderRow",
				icon: "tableHeader",
				title: "Toggle Header Row",
			},
			{
				command: "toggleHeaderColumn",
				icon: "tableHeaderColumn",
				title: "Toggle Header Column",
			},
			{
				command: "addRowBefore",
				icon: "tableRowAbove",
				title: "Add Row Above",
			},
			{ command: "addRowAfter", icon: "tableRowBelow", title: "Add Row Below" },
			{
				command: "addColumnBefore",
				icon: "tableColumnLeft",
				title: "Add Column Left",
			},
			{
				command: "addColumnAfter",
				icon: "tableColumnRight",
				title: "Add Column Right",
			},
			{
				command: "mergeCells",
				icon: "tableEdit",
				title: "Merge Cells",
			},
			{
				command: "splitCell",
				icon: "columns",
				title: "Split Cell",
			},
			{ command: "deleteRow", icon: "minus", title: "Delete Row" },
			{ command: "deleteColumn", icon: "minus", title: "Delete Column" },
			{ command: "deleteTable", icon: "trash.inactive", title: "Delete Table" },
		],
	},
	align: {
		icon: "alignMenu",
		title: "Align",
		items: [
			{
				command: "setTextAlign",
				title: "Align Left",
				icon: "alignLeft",
				args: "left",
				name: "textAlign:left",
				shortcut: "Mod+Shift+L",
			},
			{
				command: "setTextAlign",
				title: "Align Center",
				icon: "alignCenter",
				args: "center",
				name: "textAlign:center",
				shortcut: "Mod+Shift+E",
			},
			{
				command: "setTextAlign",
				title: "Align Right",
				icon: "alignRight",
				args: "right",
				name: "textAlign:right",
				shortcut: "Mod+Shift+R",
			},
			{
				command: "setTextAlign",
				title: "Align Justify",
				icon: "alignJustify",
				args: "justify",
				name: "textAlign:justify",
				shortcut: "Mod+Shift+J",
			},
		],
	},
	insert: {
		icon: "insert",
		title: "Insert",
		items: [
			{
				command: "addLink",
				title: "Link",
				icon: "link",
				form: true,
				shortcut: "Mod+K",
			},
			{ command: "addImage", title: "Image", icon: "image", form: true },
			{
				command: "addYouTube",
				title: "YouTube Video",
				icon: "youtube",
				form: true,
			},
			{
				command: "generateText",
				title: "Generate Text",
				icon: "generate",
				form: true,
			},
			{ command: "setHorizontalRule", title: "Horizontal Rule", icon: "minus" },
			{
				command: "toggleCodeBlock",
				title: "Code Block",
				icon: "code",
				name: "codeBlock",
				shortcut: "Mod+Alt+C",
			},
			{
				command: "toggleBlockquote",
				title: "Blockquote",
				icon: "quoteRight",
				name: "blockquote",
				shortcut: "Mod+Shift+B",
			},
			{
				command: "toggleCallout",
				title: "Callout",
				icon: "calloutNote",
				name: "callout",
			},
			{
				command: "toggleDetails",
				title: "Toggle",
				icon: "toggle",
				name: "details",
			},
		],
	},
	history: { command: "documentHistory", icon: "history", title: "History" },
};

const IMAGE_GROUPS: ToolSettings[][] = [
	[
		// Alignment
		{
			icon: "imageAlign.left",
			command: "setImageAlignment",
			args: "left",
			title: "Align left",
			name: "alignment:left",
		},
		{
			icon: "imageAlign.center",
			command: "setImageAlignment",
			args: "center",
			title: "Align center",
			name: "alignment:center",
		},
		{
			icon: "imageAlign.right",
			command: "setImageAlignment",
			args: "right",
			title: "Align right",
			name: "alignment:right",
		},
	],
	[
		// Float
		{
			icon: "floatLeft",
			command: "setImageFloat",
			args: "left",
			title: "Float left",
			name: "float:left",
		},
		{
			icon: "floatRight",
			command: "setImageFloat",
			args: "right",
			title: "Float right",
			name: "float:right",
		},
	],
	[
		// Size
		{
			icon: "minus",
			command: "setImageWidth",
			args: -10,
			title: "Decrease size",
		},
		{
			icon: "increase",
			command: "setImageWidth",
			args: 10,
			title: "Increase size",
		},
	],
];

const COLOR_MENU = [
	{ color: "rgb(0, 0, 0)", title: "Black" },
	{ color: "rgb(71, 85, 105)", title: "Slate" },
	{ color: "rgb(220, 38, 38)", title: "Red" },
	{ color: "rgb(234, 88, 12)", title: "Orange" },
	{ color: "rgb(202, 138, 4)", title: "Yellow" },
	{ color: "rgb(22, 163, 74)", title: "Green" },
	{ color: "rgb(8, 145, 178)", title: "Cyan" },
	{ color: "rgb(37, 99, 235)", title: "Blue" },
	{ color: "rgb(147, 51, 234)", title: "Purple" },
	{ color: "rgb(219, 39, 119)", title: "Pink" },
];

const USER_COLORS = [
	"rgba(220, 38, 38, 1)", // Red
	"rgba(234, 88, 12, 1)", // Orange
	"rgba(202, 138, 4, 1)", // Yellow
	"rgba(22, 163, 74, 1)", // Green
	"rgba(8, 145, 178, 1)", // Cyan
	"rgba(37, 99, 235, 1)", // Blue
	"rgba(147, 51, 234, 1)", // Purple
	"rgba(219, 39, 119, 1)", // Pink
];

const FONT_MENU = [
	{ style: "var(--font-serif)", name: "Serif" },
	{ style: "var(--font-sans)", name: "Sans" },
	{ style: "var(--font-mono)", name: "Mono" },
];

export {
	COLOR_MENU,
	FONT_MENU,
	IMAGE_GROUPS,
	TOOLBAR_MENUS,
	TOOLBAR_TOOLS,
	TOOLBAR_UTILITY_TOOLS,
	USER_COLORS,
};
