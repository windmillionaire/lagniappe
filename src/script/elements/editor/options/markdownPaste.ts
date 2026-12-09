import type { JSONContent } from "@tiptap/core";
import { STYLES } from "../../../generated/styles.mjs";
import { ENDPOINTS } from "../../../shared/endpoints.ts";
import { QueryLifecycle } from "../../../shared/queryLifecycle.ts";
import { request } from "../../../shared/request.ts";
import { generateElementId } from "../../../shared/utilities.ts";
import { buttons } from "../../buttons.ts";
import type { MarkdownPasteContext } from "../extensions/paste.ts";
import {
	attachEditorUIEvents,
	type EditorUIContext,
} from "../extensions/ui.ts";

const plainTextBlocks = (sourceText: string): JSONContent[] => {
	const normalized = sourceText.replaceAll("\r\n", "\n").replaceAll("\r", "\n");
	const paragraphs = normalized.split(/\n{2,}/);
	return paragraphs.map((block) => {
		const lines = block.split("\n");
		const content: JSONContent[] = [];
		lines.forEach((line, index) => {
			if (index > 0) content.push({ type: "hardBreak" });
			if (line.length > 0) content.push({ type: "text", text: line });
		});
		return content.length > 0
			? { type: "paragraph", content }
			: { type: "paragraph" };
	});
};
export class MarkdownPastePrompt {
	declare toolbar: EditorUIContext;
	declare editor: EditorUIContext["editor"];
	declare _destroyed: boolean;
	declare applying: boolean;
	declare converting: boolean;
	declare requestLifecycle: QueryLifecycle;
	declare confirm: MarkdownPastePrompt["open"];
	declare submit: MarkdownPastePrompt["_submit"];
	declare keydown: MarkdownPastePrompt["_keydown"];
	declare transaction: MarkdownPastePrompt["_transaction"];
	declare current: { rangeKey: string; submittedText: string | null } | null;
	declare target: HTMLFormElement;
	declare status: HTMLParagraphElement;
	declare convertAction: ReturnType<typeof buttons.active>;
	declare keepButton: HTMLButtonElement;
	declare _detachEditorEvents: (() => void) | null;

	constructor(toolbar: EditorUIContext) {
		this.toolbar = toolbar;
		this.editor = toolbar.editor;
		this._destroyed = false;
		this.current = null;
		this.requestLifecycle = new QueryLifecycle();
		this.converting = false;
		this.applying = false;
		this._detachEditorEvents = null;
		this.confirm = this.open.bind(this);
		this.submit = this._submit.bind(this);
		this.keydown = this._keydown.bind(this);
		this.transaction = this._transaction.bind(this);
	}

	init() {
		const headingId = generateElementId("markdown-paste-heading");
		this.target = document.createElement("form");
		this.target.className = STYLES.editor.toolbar.markdownPrompt;
		this.target.dataset.role = "markdown-paste-prompt";
		this.target.dataset.active = "false";
		this.target.setAttribute("aria-labelledby", headingId);

		const heading = document.createElement("h3");
		heading.id = headingId;
		heading.className = STYLES.editor.toolbar.optionHeader;
		heading.textContent = "Convert pasted text?";

		const message = document.createElement("p");
		message.className = STYLES.editor.toolbar.markdownPromptMessage;
		message.textContent =
			"This looks like Markdown or wrapped text. Convert it to formatted document content?";

		this.status = document.createElement("p");
		this.status.className = STYLES.editor.toolbar.markdownPromptStatus;
		this.status.dataset.role = "markdown-paste-status";
		this.status.setAttribute("role", "status");
		this.status.setAttribute("aria-live", "polite");

		const actions = document.createElement("div");
		actions.className = STYLES.editor.toolbar.markdownPromptActions;
		this.convertAction = buttons.active({
			type: "submit",
			text: "Convert",
			processingText: "Converting…",
			kind: "editor",
			data: { action: "convert" },
		});
		this.keepButton = buttons.default({
			type: "submit",
			text: "Keep as text",
			style: STYLES.editor.toolbar.markdownPromptKeep,
			data: { action: "keep" },
		});
		actions.append(this.convertAction.element, this.keepButton);
		this.target.append(heading, message, this.status, actions);
		this.toolbar.element.appendChild(this.target);

		this.target.addEventListener("submit", this.submit);
		this.target.addEventListener("keydown", this.keydown);
		this._detachEditorEvents = attachEditorUIEvents(this.editor, {
			keydown: (_view, event) => this._keydown(event),
		});
		this.editor.on("transaction", this.transaction);
		if (this.editor.storage?.editorPaste) {
			this.editor.storage.editorPaste.confirm = this.confirm;
		}
	}

	_source() {
		if (!this.current || this.editor.isDestroyed) return null;
		const storedRange = this.editor.storage.trackedRanges.ranges.get(
			this.current.rangeKey,
		);
		if (!storedRange) return null;
		const range = { ...storedRange };
		const node = this.editor.state.doc.nodeAt(range.from);
		if (
			node?.type.name !== "markdownSource" ||
			range.to !== range.from + node.nodeSize
		) {
			return null;
		}
		return { range, node, text: node.textContent };
	}

	open({ rangeKey }: Pick<MarkdownPasteContext, "rangeKey">) {
		if (typeof rangeKey !== "string" || !rangeKey) return;
		if (this.current) this._close({ clearRange: true });
		this.current = { rangeKey, submittedText: null };
		if (!this._source()) {
			this._close({ clearRange: false });
			return;
		}
		this._setStatus("");
		this.convertAction.deactivate("Convert");
		this.target.dataset.active = "true";
	}

	_submit(event: SubmitEvent) {
		event.preventDefault();
		event.stopPropagation();
		if ((event.submitter as HTMLElement | null)?.dataset.action === "keep") {
			this._keepAsPlainText();
			return;
		}
		void this._convert();
	}

	_keydown(event: KeyboardEvent): boolean {
		if (event.key !== "Escape" || !this.current) return false;
		event.preventDefault();
		event.stopPropagation();
		this._keepAsPlainText();
		return true;
	}

	_keepAsPlainText() {
		const source = this._source();
		if (!source) {
			this._close({ clearRange: true });
			return;
		}
		const blocks = plainTextBlocks(source.text);
		const doc = this.editor.state.doc;
		const afterNode = doc.nodeAt(source.range.to);
		const replaceTo =
			afterNode &&
			afterNode.type.name === "paragraph" &&
			afterNode.content.size === 0 &&
			source.range.to + afterNode.nodeSize === doc.content.size
				? source.range.to + afterNode.nodeSize
				: source.range.to;
		this.applying = true;
		this.editor
			.chain()
			.focus()
			.insertContentAt({ from: source.range.from, to: replaceTo }, blocks)
			.run();
		this.applying = false;
		this._close({ clearRange: true });
	}

	_transaction() {
		if (!this.current || this.applying) return;
		const source = this._source();
		if (!source) {
			this._close({ clearRange: false });
			return;
		}
		if (this.converting && this.current.submittedText !== source.text) {
			this._abortRequest();
			this._setStatus("The source changed. Convert again when it is ready.");
		}
	}

	async _convert() {
		const source = this._source();
		if (!source || !this.current || this.converting) return;
		if (!source.text) {
			this._setStatus("There is no source text to convert.");
			return;
		}

		const rangeKey = this.current.rangeKey;
		const token = this.requestLifecycle.begin(rangeKey);
		if (!token) return;
		this.converting = true;
		this.current.submittedText = source.text;
		this._setStatus("");
		this.convertAction.activate();

		const response = await request.post<{ markup: string }>(
			ENDPOINTS.markdown,
			{ markdown: source.text },
			{ signal: token.signal },
		);
		if (!this.requestLifecycle.isCurrent(token, this.current?.rangeKey)) {
			return;
		}

		this.converting = false;
		this.convertAction.deactivate("Convert");
		const currentSource = this._source();
		if (!currentSource) {
			this._close({ clearRange: false });
			return;
		}
		if (currentSource.text !== source.text) {
			this.current.submittedText = null;
			this._setStatus("The source changed. Convert again when it is ready.");
			return;
		}
		if (!response?.ok || typeof response.markup !== "string") {
			this.current.submittedText = null;
			this._setStatus(response?.error || "Unable to convert the pasted text.");
			return;
		}

		this.applying = true;
		const chain = this.editor.chain().focus();
		const converted = response.markup
			? chain.insertContentAt(currentSource.range, response.markup).run()
			: chain.deleteRange(currentSource.range).run();
		this.applying = false;
		if (converted) {
			this._close({ clearRange: false });
		} else {
			this._setStatus("Unable to replace the pasted source.");
		}
	}

	_abortRequest() {
		this.converting = false;
		this.requestLifecycle.invalidate();
		if (this.current) this.current.submittedText = null;
		this.convertAction.deactivate("Convert");
	}

	_setStatus(message: string) {
		this.status.textContent = message;
	}

	_close({ clearRange }: { clearRange: boolean }) {
		const rangeKey = this.current?.rangeKey;
		this.current = null;
		this._abortRequest();
		this.requestLifecycle.destroy();
		this._setStatus("");
		this.target.dataset.active = "false";
		if (clearRange && rangeKey && !this.editor.isDestroyed) {
			this.editor.commands.clearTrackedRange(rangeKey);
		}
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		const storage = this.editor.storage?.editorPaste;
		if (storage?.confirm === this.confirm) storage.confirm = null;
		this.current = null;
		this._abortRequest();
		this.requestLifecycle.destroy();
		this.target?.removeEventListener("submit", this.submit);
		this.target?.removeEventListener("keydown", this.keydown);
		this._detachEditorEvents?.();
		this._detachEditorEvents = null;
		this.editor.off("transaction", this.transaction);
		this.target?.remove();
	}
}
