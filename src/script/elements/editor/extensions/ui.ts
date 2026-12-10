import { type Editor, Extension } from "@tiptap/core";
import { Plugin, PluginKey } from "@tiptap/pm/state";
import type { EditorView } from "@tiptap/pm/view";
import type {
	EditorDocumentAttributes,
	ToolbarFormCommand,
} from "../config.ts";
import type { DocumentVersions } from "../versions.ts";

export const EDITOR_UI_PLUGIN_KEY = new PluginKey("editorUI");

export type EditorUIDocument = EditorDocumentAttributes & {
	editor: Editor | null;
	container: HTMLElement;
	draftOnly?: boolean;
	syncId?: string | null;
	_dirty?: boolean;
	updateQueue?: Uint8Array[];
	flush?: () => Promise<boolean>;
	builder?: {
		changeStatus?: {
			polling?:
				| (Pick<
						import("../../../shared/polling.ts").PollingCoordinator,
						"subscribe" | "trigger"
				  > &
						Partial<
							Pick<
								import("../../../shared/polling.ts").PollingCoordinator,
								"enqueue"
							>
						>)
				| null;
		} | null;
	} | null;
	addDraftImage?: (file: File) => string;
	versions?: DocumentVersions;
};

export interface EditorUIController {
	readonly visible?: boolean;
	readonly docked?: boolean;
	hide?(): void;
	destroy(): void;
}

export interface EditorUIContext {
	editor: Editor;
	element: HTMLDivElement;
	document: EditorUIDocument;
	endpoints?: EditorDocumentAttributes["endpoints"];
	aiCreate: boolean;
	publicLimited: boolean;
	openForm(command: ToolbarFormCommand): Promise<void>;
	toggles?: Partial<Record<string, { refresh?(): Promise<void> }>>;
	_syncOutlineVisibility?(): void;
	// Optional fallback refs for standalone unit tests passing mock toolbar objects.
	bubbleMenu?: { visible?: boolean } | null;
	imagePopover?: { visible?: boolean } | null;
	tablePopover?: { hide(): void; _schedule?: () => void } | null;
}

export type EditorUIKeydownHandler = (
	view: EditorView,
	event: KeyboardEvent,
) => boolean;
export type EditorUIClickHandler = (
	view: EditorView,
	event: MouseEvent,
) => boolean;
export type EditorUIPointerDownHandler = (
	view: EditorView,
	event: PointerEvent,
) => boolean;

export interface EditorUIEventHandlers {
	keydown?: EditorUIKeydownHandler;
	click?: EditorUIClickHandler;
	pointerdown?: EditorUIPointerDownHandler;
}

export interface EditorUIStorage {
	controllers: Map<string, EditorUIController>;
	keydownHandlers: Set<EditorUIKeydownHandler>;
	clickHandlers: Set<EditorUIClickHandler>;
	pointerdownHandlers: Set<EditorUIPointerDownHandler>;
	register<T extends EditorUIController>(
		name: string,
		controller: T,
	): () => void;
	get<T extends EditorUIController = EditorUIController>(
		name: string,
	): T | null;
	hideAll(options?: {
		except?: (name: string, controller: EditorUIController) => boolean;
	}): void;
	destroyAll(): void;
}

declare module "@tiptap/core" {
	interface Storage {
		editorUI: EditorUIStorage;
	}
}

/**
 * TipTap extension that anchors contextual editor UI controllers and their
 * editor-surface DOM event interception inside ProseMirror's plugin pipeline.
 * High priority ensures contextual menus (e.g. slash commands) handle keys
 * before StarterKit/block keymaps, and onDestroy guarantees clean teardown
 * whenever the Editor is destroyed.
 */
export const EditorUI = Extension.create<Record<never, never>, EditorUIStorage>(
	{
		name: "editorUI",
		priority: 1000,

		addStorage() {
			const controllers = new Map<string, EditorUIController>();
			const keydownHandlers = new Set<EditorUIKeydownHandler>();
			const clickHandlers = new Set<EditorUIClickHandler>();
			const pointerdownHandlers = new Set<EditorUIPointerDownHandler>();

			return {
				controllers,
				keydownHandlers,
				clickHandlers,
				pointerdownHandlers,
				register<T extends EditorUIController>(name: string, controller: T) {
					controllers.set(name, controller);
					return () => {
						if (controllers.get(name) === controller) {
							controllers.delete(name);
						}
					};
				},
				get<T extends EditorUIController = EditorUIController>(name: string) {
					return (controllers.get(name) as T | undefined) ?? null;
				},
				hideAll(options) {
					for (const [name, controller] of controllers) {
						if (options?.except?.(name, controller)) continue;
						controller.hide?.();
					}
				},
				destroyAll() {
					const snapshot = Array.from(controllers.values());
					controllers.clear();
					keydownHandlers.clear();
					clickHandlers.clear();
					pointerdownHandlers.clear();
					for (const controller of snapshot) {
						controller.destroy();
					}
				},
			};
		},

		addProseMirrorPlugins() {
			const storage = this.storage;
			return [
				new Plugin({
					key: EDITOR_UI_PLUGIN_KEY,
					props: {
						handleKeyDown(view, event) {
							for (const handler of storage.keydownHandlers) {
								if (handler(view, event)) return true;
							}
							return false;
						},
						handleDOMEvents: {
							click(view, event) {
								for (const handler of storage.clickHandlers) {
									if (handler(view, event)) return true;
								}
								return false;
							},
							pointerdown(view, event) {
								for (const handler of storage.pointerdownHandlers) {
									if (handler(view, event)) return true;
								}
								return false;
							},
						},
					},
				}),
			];
		},

		onDestroy() {
			this.storage.destroyAll();
		},
	},
);

export const registerEditorUIController = <T extends EditorUIController>(
	editor: Editor | null | undefined,
	name: string,
	controller: T,
): (() => void) => {
	const storage = editor?.storage?.editorUI;
	if (!storage) return () => {};
	return storage.register(name, controller);
};

export const getEditorUIController = <
	T extends EditorUIController = EditorUIController,
>(
	editor: Editor | null | undefined,
	name: string,
): T | null => editor?.storage?.editorUI?.get<T>(name) ?? null;

/**
 * Attach editor-surface DOM event handlers through the EditorUI ProseMirror
 * plugin when installed, falling back to direct editor.view.dom listeners for
 * minimal test stubs without EditorUI. Always returns an idempotent disposer
 * that never dereferences a destroyed editor.view.
 */
export const attachEditorUIEvents = (
	editor: Editor,
	handlers: EditorUIEventHandlers,
): (() => void) => {
	const storage = editor.storage?.editorUI;
	if (storage) {
		if (handlers.keydown) storage.keydownHandlers.add(handlers.keydown);
		if (handlers.click) storage.clickHandlers.add(handlers.click);
		if (handlers.pointerdown) {
			storage.pointerdownHandlers.add(handlers.pointerdown);
		}
		return () => {
			if (handlers.keydown) storage.keydownHandlers.delete(handlers.keydown);
			if (handlers.click) storage.clickHandlers.delete(handlers.click);
			if (handlers.pointerdown) {
				storage.pointerdownHandlers.delete(handlers.pointerdown);
			}
		};
	}

	const dom = editor.view?.dom;
	if (!dom) return () => {};
	const view = editor.view;
	const onKeydown = handlers.keydown
		? (event: KeyboardEvent) => {
				handlers.keydown?.(view, event);
			}
		: null;
	const onClick = handlers.click
		? (event: MouseEvent) => {
				handlers.click?.(view, event);
			}
		: null;
	const onPointerDown = handlers.pointerdown
		? (event: PointerEvent) => {
				handlers.pointerdown?.(view, event);
			}
		: null;

	if (onKeydown) dom.addEventListener("keydown", onKeydown, true);
	if (onClick) dom.addEventListener("click", onClick);
	if (onPointerDown) dom.addEventListener("pointerdown", onPointerDown);

	return () => {
		if (onKeydown) dom.removeEventListener("keydown", onKeydown, true);
		if (onClick) dom.removeEventListener("click", onClick);
		if (onPointerDown) dom.removeEventListener("pointerdown", onPointerDown);
	};
};

export const isCoarsePointer = (): boolean => {
	try {
		return Boolean(
			globalThis.window?.matchMedia?.("(pointer: coarse)")?.matches,
		);
	} catch {
		return false;
	}
};

export const prefersReducedMotion = (): boolean => {
	try {
		return Boolean(
			globalThis.window?.matchMedia?.("(prefers-reduced-motion: reduce)")
				?.matches,
		);
	} catch {
		return false;
	}
};

export type FrameCoalesced = (() => void) & { cancel: () => void };

export const createFrameCoalesced = (fn: () => void): FrameCoalesced => {
	let frameId: number | null = null;
	const scheduled = () => {
		if (frameId !== null) return;
		if (typeof requestAnimationFrame !== "function") {
			fn();
			return;
		}
		frameId = requestAnimationFrame(() => {
			frameId = null;
			fn();
		});
	};
	scheduled.cancel = () => {
		if (frameId === null) return;
		if (typeof cancelAnimationFrame === "function") {
			cancelAnimationFrame(frameId);
		}
		frameId = null;
	};
	return scheduled;
};
