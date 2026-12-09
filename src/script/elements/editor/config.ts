import type { ChainedCommands, Editor } from "@tiptap/core";
import type { STYLES } from "../../generated/styles.mjs";
import type { PollingCoordinator } from "../../shared/polling.ts";
import type { SyncManager } from "../../shared/sync.ts";
import type { FORM_REGISTRY } from "./options/registry.ts";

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

export type ToolbarFormCommand = keyof typeof FORM_REGISTRY;
type EditorChainCommand = Exclude<keyof ChainedCommands, "run" | "focus">;
export type ToolbarOptionCommand =
	| EditorChainCommand
	| ToolbarFormCommand
	| "toggleFocus"
	| "documentHistory"
	| "clearFormat";
type ImageCommand = "setImageAlignment" | "setImageFloat" | "setImageWidth";
type ToolCommand = ToolbarOptionCommand | ImageCommand;
type CommandWithArgument =
	| "toggleHeading"
	| "setTextAlign"
	| "insertTable"
	| ImageCommand;
export type ToolArgument = Parameters<ChainedCommands[CommandWithArgument]>[0];
export type ToolActiveCheck = (editor: Editor) => boolean;
export type ToolCommandRunner = (chain: ChainedCommands) => ChainedCommands;
export type MenuTriggerState = (editor: Editor) => {
	active: boolean;
	icon?: string;
};

interface ToolLabel {
	title: string;
	icon: string;
	name?: string;
	form?: boolean;
	shortcut?: string;
	kind?: "table";
	collapseEmpty?: boolean;
	isActive?: ToolActiveCheck;
	run?: ToolCommandRunner;
	deactivate?: ToolCommandRunner;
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
export type ToolbarMenu =
	| ToolbarTool
	| (Pick<ToolLabel, "title" | "icon"> & {
			items: ToolbarTool[];
			triggerState?: MenuTriggerState;
	  });

export const isToolActive = (
	editor: Editor | null | undefined,
	settings: Pick<ToolSettings, "name" | "isActive">,
): boolean => {
	if (!editor || editor.isDestroyed) return false;
	if (settings.isActive) return settings.isActive(editor);
	if (
		settings.name &&
		!settings.name.includes(":") &&
		typeof editor.isActive === "function"
	) {
		return editor.isActive(settings.name);
	}
	return false;
};

const TOOLBAR_TOOLS: ToolbarTool[] = [
	{
		command: "toggleBold",
		icon: "bold",
		title: "Bold",
		name: "bold",
		shortcut: "Mod+B",
		collapseEmpty: true,
	},
	{
		command: "toggleItalic",
		icon: "italic",
		title: "Italic",
		name: "italic",
		shortcut: "Mod+I",
		collapseEmpty: true,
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
		triggerState: (editor) => {
			const style = editor.getAttributes("textStyle");
			return {
				active:
					editor.isActive("underline") ||
					editor.isActive("strike") ||
					editor.isActive("code") ||
					editor.isActive("superscript") ||
					editor.isActive("subscript") ||
					Boolean(style.color) ||
					Boolean(style.fontFamily),
			};
		},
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
				deactivate: (chain) => chain.unsetUnderline(),
			},
			{
				command: "toggleStrike",
				title: "Strikethrough",
				icon: "strikethrough",
				name: "strike",
				shortcut: "Mod+Shift+S",
				deactivate: (chain) => chain.unsetStrike(),
			},
			{
				command: "toggleCode",
				title: "Inline Code",
				icon: "code",
				name: "code",
				shortcut: "Mod+E",
				deactivate: (chain) => chain.unsetCode(),
			},
			{
				command: "toggleSuperscript",
				title: "Superscript",
				icon: "superscript",
				name: "superscript",
				shortcut: "Mod+.",
				deactivate: (chain) => chain.unsetSuperscript(),
			},
			{
				command: "toggleSubscript",
				title: "Subscript",
				icon: "subscript",
				name: "subscript",
				shortcut: "Mod+,",
				deactivate: (chain) => chain.unsetSubscript(),
			},
			{
				command: "clearFormat",
				title: "Clear Format",
				icon: "clearFormat",
				run: (chain) => chain.clearNodes().unsetAllMarks(),
			},
		],
	},
	headings: {
		icon: "h1",
		title: "Headings",
		triggerState: (editor) => {
			const icon = editor.isActive("heading", { level: 1 })
				? "h1"
				: editor.isActive("heading", { level: 2 })
					? "h2"
					: editor.isActive("heading", { level: 3 })
						? "h3"
						: null;
			return { active: icon !== null, icon: icon ?? "h1" };
		},
		items: [
			{
				command: "toggleHeading",
				title: "Heading 1",
				icon: "h1",
				args: { level: 1 },
				name: "level:1",
				shortcut: "Mod+Alt+1",
				isActive: (editor) => editor.isActive("heading", { level: 1 }),
				deactivate: (chain) => chain.setParagraph(),
			},
			{
				command: "toggleHeading",
				title: "Heading 2",
				icon: "h2",
				args: { level: 2 },
				name: "level:2",
				shortcut: "Mod+Alt+2",
				isActive: (editor) => editor.isActive("heading", { level: 2 }),
				deactivate: (chain) => chain.setParagraph(),
			},
			{
				command: "toggleHeading",
				title: "Heading 3",
				icon: "h3",
				args: { level: 3 },
				name: "level:3",
				shortcut: "Mod+Alt+3",
				isActive: (editor) => editor.isActive("heading", { level: 3 }),
				deactivate: (chain) => chain.setParagraph(),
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
		triggerState: (editor) => {
			const icon = editor.isActive("bulletList")
				? "listUl"
				: editor.isActive("orderedList")
					? "listOl"
					: editor.isActive("taskList")
						? "checklist"
						: null;
			return { active: icon !== null, icon: icon ?? "lists" };
		},
		items: [
			{
				command: "toggleBulletList",
				icon: "listUl",
				title: "Bullet List",
				name: "bulletList",
				shortcut: "Mod+Shift+8",
				collapseEmpty: true,
			},
			{
				command: "toggleOrderedList",
				icon: "listOl",
				title: "Ordered List",
				name: "orderedList",
				shortcut: "Mod+Shift+7",
				collapseEmpty: true,
			},
			{
				command: "toggleTaskList",
				icon: "checklist",
				title: "Task List",
				name: "taskList",
				shortcut: "Mod+Shift+9",
				collapseEmpty: true,
			},
		],
	},
	table: {
		icon: "table",
		title: "Table",
		triggerState: (editor) => ({ active: editor.isActive("table") }),
		items: [
			{
				command: "insertTable",
				icon: "table",
				title: "Insert Table",
				args: { rows: 3, cols: 3, withHeaderRow: true },
				kind: "table",
			},
			{
				command: "toggleHeaderRow",
				icon: "tableHeader",
				title: "Toggle Header Row",
				kind: "table",
			},
			{
				command: "toggleHeaderColumn",
				icon: "tableHeaderColumn",
				title: "Toggle Header Column",
				kind: "table",
			},
			{
				command: "addRowBefore",
				icon: "tableRowAbove",
				title: "Add Row Above",
				kind: "table",
			},
			{
				command: "addRowAfter",
				icon: "tableRowBelow",
				title: "Add Row Below",
				kind: "table",
			},
			{
				command: "addColumnBefore",
				icon: "tableColumnLeft",
				title: "Add Column Left",
				kind: "table",
			},
			{
				command: "addColumnAfter",
				icon: "tableColumnRight",
				title: "Add Column Right",
				kind: "table",
			},
			{
				command: "mergeCells",
				icon: "tableEdit",
				title: "Merge Cells",
				kind: "table",
			},
			{
				command: "splitCell",
				icon: "columns",
				title: "Split Cell",
				kind: "table",
			},
			{
				command: "deleteRow",
				icon: "minus",
				title: "Delete Row",
				kind: "table",
			},
			{
				command: "deleteColumn",
				icon: "minus",
				title: "Delete Column",
				kind: "table",
			},
			{
				command: "deleteTable",
				icon: "trash.inactive",
				title: "Delete Table",
				kind: "table",
			},
		],
	},
	align: {
		icon: "alignMenu",
		title: "Align",
		triggerState: (editor) => {
			const icon = editor.isActive({ textAlign: "center" })
				? "alignCenter"
				: editor.isActive({ textAlign: "right" })
					? "alignRight"
					: editor.isActive({ textAlign: "justify" })
						? "alignJustify"
						: null;
			return { active: icon !== null, icon: icon ?? "alignMenu" };
		},
		items: [
			{
				command: "setTextAlign",
				title: "Align Left",
				icon: "alignLeft",
				args: "left",
				name: "textAlign:left",
				shortcut: "Mod+Shift+L",
				isActive: (editor) => editor.isActive({ textAlign: "left" }),
			},
			{
				command: "setTextAlign",
				title: "Align Center",
				icon: "alignCenter",
				args: "center",
				name: "textAlign:center",
				shortcut: "Mod+Shift+E",
				isActive: (editor) => editor.isActive({ textAlign: "center" }),
			},
			{
				command: "setTextAlign",
				title: "Align Right",
				icon: "alignRight",
				args: "right",
				name: "textAlign:right",
				shortcut: "Mod+Shift+R",
				isActive: (editor) => editor.isActive({ textAlign: "right" }),
			},
			{
				command: "setTextAlign",
				title: "Align Justify",
				icon: "alignJustify",
				args: "justify",
				name: "textAlign:justify",
				shortcut: "Mod+Shift+J",
				isActive: (editor) => editor.isActive({ textAlign: "justify" }),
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
				deactivate: (chain) => chain.lift("blockquote"),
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
			isActive: (editor) =>
				editor.isActive("image", { alignment: "left", float: "none" }),
		},
		{
			icon: "imageAlign.center",
			command: "setImageAlignment",
			args: "center",
			title: "Align center",
			name: "alignment:center",
			isActive: (editor) =>
				editor.isActive("image", { alignment: "center", float: "none" }),
		},
		{
			icon: "imageAlign.right",
			command: "setImageAlignment",
			args: "right",
			title: "Align right",
			name: "alignment:right",
			isActive: (editor) =>
				editor.isActive("image", { alignment: "right", float: "none" }),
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
			isActive: (editor) => editor.isActive("image", { float: "left" }),
		},
		{
			icon: "floatRight",
			command: "setImageFloat",
			args: "right",
			title: "Float right",
			name: "float:right",
			isActive: (editor) => editor.isActive("image", { float: "right" }),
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
