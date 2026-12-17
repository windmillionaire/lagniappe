import type { Editor } from "@tiptap/core";
import { DocumentAIStatus } from "../aiStatus.ts";
import type { DocumentOutline } from "../options/documentOutline.ts";
import { MarkdownPastePrompt } from "../options/markdownPaste.ts";
import { SelectionBubbleMenu } from "./bubbleMenu.ts";
import { ImagePopover } from "./imagePopover.ts";
import { ImageUploadController } from "./imageUpload.ts";
import { SlashCommandMenu } from "./slashCommands.ts";
import { TablePopover } from "./tablePopover.ts";
import {
	type EditorUIContext,
	type EditorUIController,
	registerEditorUIController,
} from "./ui.ts";

/**
 * Coordinates the lifecycle of contextual editor UI controllers (selection
 * bubble menu, slash commands, image upload, image/table popovers, markdown
 * paste prompt, AI status banner, and lazy document outline) and registers them
 * with the EditorUI TipTap extension so teardown also follows editor.destroy().
 */
export class EditorUIControllers {
	declare context: EditorUIContext;
	declare editor: Editor;
	declare _destroyed: boolean;
	declare _controllers: Map<string, EditorUIController>;
	declare _unregisters: (() => void)[];
	declare _outlinePromise: Promise<DocumentOutline | null> | null;

	constructor(context: EditorUIContext) {
		this.context = context;
		this.editor = context.editor;
		this._destroyed = false;
		this._controllers = new Map();
		this._unregisters = [];
		this._outlinePromise = null;
	}

	init() {
		if (this._destroyed) return this;
		if (this.context.document?.readonly) return this;
		this._mount("aiStatus", new DocumentAIStatus(this.context));
		this._mount("markdownPastePrompt", new MarkdownPastePrompt(this.context));
		this._mount("bubbleMenu", new SelectionBubbleMenu(this.context));
		this._mount("slashCommands", new SlashCommandMenu(this.context));
		this._mount("imageUpload", new ImageUploadController(this.context));
		this._mount("imagePopover", new ImagePopover(this.context));
		this._mount("tablePopover", new TablePopover(this.context));
		return this;
	}

	_mount<T extends EditorUIController & { init(): unknown }>(
		name: string,
		controller: T,
	): T {
		controller.init();
		this._register(name, controller);
		return controller;
	}

	_register(name: string, controller: EditorUIController) {
		this._controllers.set(name, controller);
		this._unregisters.push(
			registerEditorUIController(this.editor, name, controller),
		);
	}

	get<T extends EditorUIController = EditorUIController>(
		name: string,
	): T | null {
		return (this._controllers.get(name) as T | undefined) ?? null;
	}

	get aiStatus(): DocumentAIStatus | null {
		return this.get<DocumentAIStatus>("aiStatus");
	}

	get markdownPastePrompt(): MarkdownPastePrompt | null {
		return this.get<MarkdownPastePrompt>("markdownPastePrompt");
	}

	get bubbleMenu(): SelectionBubbleMenu | null {
		return this.get<SelectionBubbleMenu>("bubbleMenu");
	}

	get slashCommands(): SlashCommandMenu | null {
		return this.get<SlashCommandMenu>("slashCommands");
	}

	get imageUpload(): ImageUploadController | null {
		return this.get<ImageUploadController>("imageUpload");
	}

	get imagePopover(): ImagePopover | null {
		return this.get<ImagePopover>("imagePopover");
	}

	get tablePopover(): TablePopover | null {
		return this.get<TablePopover>("tablePopover");
	}

	get outline(): DocumentOutline | null {
		return this.get<DocumentOutline>("outline");
	}

	hideContextual() {
		for (const [name, controller] of this._controllers) {
			if (name === "outline" && controller.docked) continue;
			controller.hide?.();
		}
	}

	async toggleOutline(trigger: HTMLButtonElement | null) {
		if (this._destroyed || !trigger) return;
		const existing = this.outline;
		if (existing) {
			existing.toggle();
			return;
		}
		if (!this._outlinePromise) {
			this._outlinePromise = import("../options/documentOutline.ts")
				.then(({ DocumentOutline }) => {
					if (this._destroyed) return null;
					const outline = new DocumentOutline(this.context, trigger).init();
					this._register("outline", outline);
					return outline;
				})
				.finally(() => {
					this._outlinePromise = null;
				});
		}
		const outline = await this._outlinePromise;
		if (!this._destroyed && outline) {
			outline.show();
		}
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		this._outlinePromise = null;
		const unregisters = this._unregisters.splice(0);
		for (const unregister of unregisters) unregister();
		const controllers = Array.from(this._controllers.values());
		this._controllers.clear();
		for (const controller of controllers) {
			controller.destroy();
		}
	}
}
