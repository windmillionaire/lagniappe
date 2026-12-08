import type { Editor } from "@tiptap/core";
import { closeHistory } from "@tiptap/pm/history";
import { STYLES } from "../../generated/styles.mjs";
import { captureError } from "../../shared/errors.ts";
import { request } from "../../shared/request.ts";
import type { EditorDocumentAttributes } from "./config.ts";
import { independentEditor } from "./editor.ts";
import { Toolbar } from "./toolbar.ts";

const EMPTY_HTML = new Set(["", "<p></p>", "<p><br></p>"]);
const KEEPALIVE_BODY_LIMIT = 64 * 1024;

const normalizeHTML = (html: unknown) => {
	const normalized = typeof html === "string" ? html.trim() : "";
	return EMPTY_HTML.has(normalized) ? "" : normalized;
};

const keepaliveCompatible = (body: { html: string }) => {
	const serialized = JSON.stringify(body);
	return (
		new TextEncoder().encode(serialized).byteLength <= KEEPALIVE_BODY_LIMIT
	);
};

type StatusScope = "load" | "save";

interface IndependentContentResponse {
	markup?: string;
}

export interface IndependentDocumentAttributes
	extends EditorDocumentAttributes {
	endpoints?: EditorDocumentAttributes["endpoints"] & {
		getContent?: string;
		save?: string;
	};
}

export class IndependentDocument {
	declare _destroyed: boolean;
	declare _pendingKeepalive: boolean;
	declare target: HTMLElement;
	declare kind: EditorDocumentAttributes["kind"];
	declare view: EditorDocumentAttributes["view"];
	declare readonly?: boolean;
	declare endpoints: IndependentDocumentAttributes["endpoints"];
	declare draftOnly?: boolean;
	declare acknowledgedContent: string | null;
	declare dirtyContent: string | null;
	declare pendingContent: string | null;
	declare _loadPromise: Promise<boolean> | null;
	declare _savePromise: Promise<boolean> | null;
	declare _statusScope: StatusScope | null;
	declare ready: Promise<boolean>;
	declare status: HTMLDivElement;
	declare statusMessage: HTMLSpanElement;
	declare retryButton: HTMLButtonElement;
	declare _retry: () => void;
	declare container: HTMLDivElement;
	declare editor: Editor | null;
	declare toolbar?: Toolbar | null;

	constructor(attributes: IndependentDocumentAttributes) {
		Object.assign(this, attributes);
		this.acknowledgedContent = null;
		this.dirtyContent = null;
		this.pendingContent = null;

		this._destroyed = false;
		this._loadPromise = null;
		this._savePromise = null;
		this._pendingKeepalive = false;
		this._statusScope = null;
	}

	init() {
		this._createSurface();
		this.ready = this.load();
		return this.ready;
	}

	/**
	 * Keep the independent editor inert until the authoritative value is known.
	 * A failed request remains visibly retryable and never publishes blank
	 * content as loaded state.
	 *
	 */
	load() {
		if (this._destroyed) return Promise.resolve(false);
		if (this.container?.hasAttribute("loaded")) return Promise.resolve(true);
		if (this._loadPromise) return this._loadPromise;

		const pending = (async () => {
			this._showLoading();
			const endpoint = this.endpoints?.getContent;
			if (!endpoint) throw new Error("Missing document content endpoint");
			const response = await request.get<IndependentContentResponse>(
				endpoint,
				null,
				{
					replaceErrorPage: false,
				},
			);
			if (response?.ok !== true) {
				this._showFailure(
					response?.error || "Could not load this text. Try again.",
					"load",
				);
				return false;
			}

			const html = normalizeHTML(response.markup ?? response.html);
			this.acknowledgedContent = html;
			this.dirtyContent = null;
			this.pendingContent = null;
			await this._publishLoadedContent(html);
			if (this._destroyed) return false;
			this._hideStatus();
			return true;
		})()
			.catch((error) => {
				this.acknowledgedContent = null;
				this._captureUnexpected(error, "independent-document-load");
				this._showFailure("Could not load this text. Try again.", "load");
				return false;
			})
			.finally(() => {
				if (this._loadPromise === pending) this._loadPromise = null;
			});
		this._loadPromise = pending;
		this.ready = pending;
		return pending;
	}

	_createSurface() {
		this.status = document.createElement("div");
		this.status.className = STYLES.message;
		this.status.dataset.kind = "error";
		this.status.dataset.role = "editor-status";
		this.status.dataset.visible = "false";
		this.status.setAttribute("aria-live", "polite");
		this.status.hidden = true;

		this.statusMessage = document.createElement("span");
		this.statusMessage.dataset.role = "message";
		this.retryButton = document.createElement("button");
		this.retryButton.type = "button";
		this.retryButton.className = STYLES.button.submit;
		this.retryButton.dataset.role = "retry";
		this.retryButton.textContent = "Retry";
		this.retryButton.hidden = true;
		this._retry = this._retryFailedOperation.bind(this);
		this.retryButton.addEventListener("click", this._retry);
		this.status.append(this.statusMessage, this.retryButton);

		this.container = document.createElement("div");
		this.container.dataset.role = "editor";
		this.container.className = `${STYLES.editor.container} opacity-50 pointer-events-none`;
		this.container.inert = true;
		this.container.setAttribute("aria-busy", "true");
		this.target.replaceChildren(this.status, this.container);
	}

	_showLoading() {
		if (this._destroyed) return;
		this._statusScope = "load";
		this.status.dataset.kind = "form";
		this.statusMessage.textContent = "Loading text…";
		this.retryButton.hidden = true;
		this.retryButton.disabled = true;
		this.status.hidden = false;
		this.status.dataset.visible = "true";
		this.container.inert = true;
		this.container.setAttribute("aria-busy", "true");
	}

	_showFailure(message: string, scope: StatusScope) {
		if (this._destroyed) return;
		this._statusScope = scope;
		this.status.dataset.kind = "error";
		this.statusMessage.textContent = message;
		this.retryButton.hidden = false;
		this.retryButton.disabled = false;
		this.status.hidden = false;
		this.status.dataset.visible = "true";
		if (scope === "load") this.container.removeAttribute("aria-busy");
	}

	_hideStatus(scope: StatusScope | null = null) {
		if (!this.status || (scope && this._statusScope !== scope)) return;
		this._statusScope = null;
		this.statusMessage.textContent = "";
		this.retryButton.hidden = true;
		this.retryButton.disabled = false;
		this.status.hidden = true;
		this.status.dataset.visible = "false";
	}

	_retryFailedOperation() {
		if (this._destroyed || this.retryButton.disabled) return;
		this.retryButton.disabled = true;
		const retry = this._statusScope === "load" ? this.load() : this.flush();
		void retry.finally(() => {
			if (!this._destroyed) this.retryButton.disabled = false;
		});
	}

	async _publishLoadedContent(html: string) {
		if (this._destroyed) return;
		if (this.readonly) {
			this.container.innerHTML = html;
			this._markLoaded();
			return;
		}

		const ready = this._initEditor(html);
		this._initToolbar();
		await ready;
	}

	_markLoaded() {
		if (this._destroyed) return;
		this.container.inert = false;
		this.container.removeAttribute("aria-busy");
		this.container.classList.remove("opacity-50", "pointer-events-none");
		this.container.setAttribute("loaded", "");
	}

	/**
	 * Serialize saves and advance the baseline only after the server accepts the
	 * exact submitted value. Edits made while a PUT is active are coalesced into
	 * one latest follow-up value.
	 *
	 */
	flush({ keepalive = false } = {}) {
		if (this.readonly || this._destroyed || !this.editor) {
			return Promise.resolve(this.dirtyContent === null);
		}

		const html = this._currentContent();
		this.dirtyContent = html === this.acknowledgedContent ? null : html;
		if (this._savePromise) {
			this.pendingContent = html;
			this._pendingKeepalive ||= keepalive;
			return this._savePromise;
		}
		if (this.dirtyContent === null) {
			this._hideStatus("save");
			return Promise.resolve(true);
		}

		this.pendingContent = html;
		this._pendingKeepalive = keepalive;
		const pending = this._drainSaves()
			.catch((error) => {
				this._captureUnexpected(error, "independent-document-save");
				if (!this._destroyed) {
					this.dirtyContent = this._currentContent();
					this.pendingContent = null;
					this._pendingKeepalive = false;
					this._showFailure("Changes were not saved. Try again.", "save");
				}
				return false;
			})
			.finally(() => {
				if (this._savePromise === pending) this._savePromise = null;
			});
		this._savePromise = pending;
		return pending;
	}

	async _drainSaves() {
		while (this.pendingContent !== null && !this._destroyed) {
			const html = this.pendingContent;
			const keepalive = this._pendingKeepalive;
			this.pendingContent = null;
			this._pendingKeepalive = false;
			if (html === this.acknowledgedContent) {
				const latest = this._currentContent();
				if (latest === this.acknowledgedContent) {
					this.dirtyContent = null;
					this._hideStatus("save");
				} else {
					this.dirtyContent = latest;
					this.pendingContent = latest;
					this._pendingKeepalive = keepalive;
				}
				continue;
			}

			const body = { html };
			const endpoint = this.endpoints?.save;
			if (!endpoint) throw new Error("Missing document save endpoint");
			const response = await request.put(endpoint, body, {
				keepalive: keepalive && keepaliveCompatible(body),
				replaceErrorPage: false,
			});
			if (response?.ok !== true) {
				this.dirtyContent = this._destroyed ? null : this._currentContent();
				this.pendingContent = null;
				this._pendingKeepalive = false;
				this._showFailure(
					response?.error || "Changes were not saved. Try again.",
					"save",
				);
				return false;
			}

			this.acknowledgedContent = html;
			if (this._destroyed) {
				this.dirtyContent = null;
				return true;
			}

			const latest = this._currentContent();
			if (latest === this.acknowledgedContent) {
				this.dirtyContent = null;
				this._hideStatus("save");
				continue;
			}
			this.dirtyContent = latest;
			this.pendingContent = latest;
			this._pendingKeepalive ||= keepalive;
		}
		return this.dirtyContent === null;
	}

	_currentContent() {
		return normalizeHTML(this.editor?.getHTML());
	}

	_initEditor(html: string) {
		return new Promise<boolean>((resolve) => {
			const editor = independentEditor(this.container, html);
			this.editor = editor;

			editor.on("create", () => {
				if (this._destroyed) {
					resolve(false);
					return;
				}
				if (!html.length) {
					this.container
						.querySelector(".ProseMirror")
						?.classList.add("min-h-[200px]");
					editor.commands.focus("start");
				}
				this._markLoaded();
				resolve(true);
			});

			editor.on("blur", () => {
				requestAnimationFrame(() => {
					const activeElement = document.activeElement;
					if (
						activeElement?.closest(
							"[data-role='toolbar'], [role='listbox'], [data-role='editor-image-popover'], [data-role='editor-table-popover'], [data-role='editor-outline-popover']",
						)
					)
						return;
					void this.flush({ keepalive: true });
				});
			});
		});
	}

	_initToolbar() {
		this.toolbar = new Toolbar(this);
		this.toolbar.init();
		this.target.prepend(this.toolbar.element);
	}

	_captureUnexpected(error: unknown, context: string) {
		captureError(error, this.target, { context });
	}

	hide() {
		this.target.classList.add("hidden");
	}

	closeUndoGroup() {
		if (this._destroyed || !this.editor || this.editor.isDestroyed) return;
		this.editor.view.dispatch(closeHistory(this.editor.state.tr));
	}

	show() {
		this.target.classList.remove("hidden");
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		this.retryButton?.removeEventListener("click", this._retry);
		this.pendingContent = null;
		this._pendingKeepalive = false;
		this.toolbar?.destroy();
		this.editor?.destroy();
		this.editor = null;
		this.toolbar = null;
	}
}
