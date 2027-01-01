import type { Editor } from "@tiptap/core";
import * as Y from "yjs";
import { STYLES } from "../../generated/styles.mjs";
import {
	base64ToUint8Array,
	uint8ArrayToBase64,
} from "../../shared/utilities.ts";
import type {
	DocumentCheckpoint,
	DocumentSaveState,
	DocumentState,
	PersistedSyncRecord,
	SyncMention,
} from "../../types/sync.d.ts";
import { Widget } from "../../widgets/base/widget.ts";
import type { EditorDocumentAttributes, EditorView } from "./config.ts";
import { collaborativeEditor } from "./editor.ts";
import { MentionSuggestions } from "./extensions/index.ts";
import { createFrameCoalesced, type FrameCoalesced } from "./extensions/ui.ts";
import { DocumentReadCache } from "./readCache.ts";
import { Toolbar } from "./toolbar.ts";
import { UserManager } from "./users.ts";
import { DocumentVersions } from "./versions.ts";

export interface CollaborativeDocumentAttributes
	extends EditorDocumentAttributes {
	key: string;
	headless?: boolean;
}

export function hasDocumentSyncId(
	document: CollaborativeDocument,
): document is CollaborativeDocument & { syncId: string } {
	return Boolean(document.syncId);
}

export const IDLE_SAVE_DELAY_MS = 2000;

export class CollaborativeDocument extends Widget<
	EditorDocumentAttributes["component"],
	EditorView | null | undefined
> {
	declare ydoc: Y.Doc;
	declare versions: DocumentVersions;
	declare readCache: DocumentReadCache;
	declare initialized: boolean;
	declare _applyingRemote: boolean;
	declare _dirty: boolean;
	declare target: HTMLElement;
	declare key: string;
	declare kind: EditorDocumentAttributes["kind"];
	declare endpoints: EditorDocumentAttributes["endpoints"];
	declare headless?: boolean;
	declare updateQueue: Uint8Array[];
	declare pendingMentions: Map<string, SyncMention>;
	declare syncId: string | null;
	declare update: string | null;
	declare offlineRecord: PersistedSyncRecord | null;
	declare remote: DocumentState | null;
	declare snapshot: string | null;
	declare initialStateReady: Promise<DocumentState | null>;
	declare _initialStateSettled?: PromiseWithResolvers<void>;
	declare _initialStateError?: boolean;
	declare _versionBusy?: boolean;
	declare resumeReplay?: () => Promise<void>;
	declare container: HTMLDivElement;
	declare editor: Editor;
	declare toolbar?: Toolbar;
	declare userManager?: UserManager;
	declare loadingStatus?: HTMLDivElement;
	declare wordCount?: HTMLDivElement;
	declare _wordCountScheduler?: FrameCoalesced;
	declare _loadingTimer?: ReturnType<typeof setTimeout>;
	declare _idleSaveTimer?: ReturnType<typeof setTimeout>;
	declare _saveState: DocumentSaveState;
	declare mentionSuggestions?: MentionSuggestions;

	constructor(attributes: CollaborativeDocumentAttributes) {
		super(attributes as unknown as Record<string, unknown>);
		this.ydoc = new Y.Doc();
		this.versions = new DocumentVersions(this);
		this.updateQueue = [];
		this.pendingMentions = new Map();
		this.syncId = this.target.getAttribute("lp-sync");
		this.readCache = new DocumentReadCache(
			this.target.dataset.cacheScope,
			this.syncId,
		);
		this.initialized = false;

		this._applyingRemote = false;
		this._dirty = false;
		this._saveState = "idle";

		this.update = null;
		this.offlineRecord = null;
		this.remote = null;
		this.snapshot = null;
		this.initialStateReady = Promise.resolve(null);
		this._wordCountScheduler = createFrameCoalesced(() => {
			this._updateWordCount();
		});
	}

	init() {
		this._initContainer();
		if (!this.headless) this._startLoading();
		this._initialStateSettled = Promise.withResolvers<void>();
		this._initEditor();
		if (!this.headless) this._initToolbar();

		if (!this.headless && this.syncId && !this.remote) {
			this.initialStateReady = this._loadInitialState();
		} else {
			this.container.setAttribute("loaded", "");
			this.initialStateReady = Promise.resolve(this.remote);
			this._initialStateSettled.resolve();
		}
	}

	async _loadInitialState(): Promise<DocumentState | null> {
		try {
			const syncManager = await (this.view?.ensureSyncManager?.() ??
				this.view?.syncReady ??
				this.view?.SyncManager);
			if (!this._destroyed && syncManager && hasDocumentSyncId(this)) {
				this.remote = await syncManager.state(this);
			}
			if (!this._destroyed && !this.remote && !this.offlineRecord?.ydoc) {
				this._initialStateError = true;
			}
			return this.remote;
		} catch (error) {
			this._initialStateError = true;
			this.view?.reportStartupError?.(
				error,
				this.target,
				"document-initial-state",
			);
			return null;
		} finally {
			if (!this._destroyed) this.container.setAttribute("loaded", "");
			this._initialStateSettled?.resolve();
		}
	}

	_startLoading() {
		this.container.inert = true;
		this.container.setAttribute("aria-busy", "true");
		const status = document.createElement("div");
		this.loadingStatus = status;
		this.loadingStatus.dataset.role = "document-status";
		// Overlay the empty editor space so showing/removing the message never
		// moves the toolbar or changes the document panel's height.
		this.target.classList.add("relative");
		this.loadingStatus.className =
			"pointer-events-none absolute inset-x-0 px-4 pt-6 font-serif leading-[1.7] text-base-medium italic opacity-65 sm:px-6 sm:pt-8";
		this.loadingStatus.setAttribute("role", "status");
		this.loadingStatus.hidden = true;
		this.target.insertBefore(this.loadingStatus, this.container);
		this._loadingTimer = setTimeout(() => {
			if (this._destroyed) return;
			status.textContent = "Loading document…";
			status.hidden = false;
		}, 150);
	}

	_finishLoading() {
		clearTimeout(this._loadingTimer);
		if (this._destroyed || this.headless) return;
		this.container.removeAttribute("aria-busy");
		this.toolbar?.element?.removeAttribute("aria-busy");
		if (this._initialStateError && this.loadingStatus) {
			this.loadingStatus.textContent =
				"Unable to load document. Reload to try again.";
			this.loadingStatus.hidden = false;
			return;
		}
		this.loadingStatus?.remove();
		this.container.inert = false;
		this.container.classList.remove("opacity-50", "pointer-events-none");
		if (this.toolbar?.element) this.toolbar.element.inert = false;
		this._updateWordCount();
	}

	get fingerprint() {
		return this.target.getAttribute("lp-fingerprint");
	}

	set fingerprint(value: string | null | undefined) {
		if (!value) return;
		this.target.setAttribute("lp-fingerprint", value);
	}

	_initContainer() {
		this.container = document.createElement("div");
		this.container.dataset.role = "editor";
		this.container.className = `${STYLES.editor.container} opacity-50 pointer-events-none`;
		this.target.replaceChildren(this.container);
		if (!this.headless) {
			this.wordCount = document.createElement("div");
			this.wordCount.dataset.role = "editor-word-count";
			this.wordCount.className =
				"px-4 pb-3 text-right text-xs text-base-medium tabular-nums sm:px-6";
			this.wordCount.hidden = true;
			this.target.appendChild(this.wordCount);
		}
	}

	_scheduleWordCount() {
		if (this._destroyed || !this.wordCount) return;
		this._wordCountScheduler?.();
	}

	_updateWordCount() {
		if (this._destroyed || !this.wordCount || this.editor?.isDestroyed) return;
		const storage = this.editor?.storage?.characterCount;
		const words =
			typeof storage?.words === "function"
				? storage.words()
				: (typeof this.editor?.getText === "function"
						? this.editor.getText()
						: ""
					)
						.trim()
						.split(/\s+/)
						.filter(Boolean).length;
		if (words <= 0) {
			this.wordCount.hidden = true;
			this.wordCount.textContent = "";
			return;
		}
		const wordLabel = `${words.toLocaleString()} ${words === 1 ? "word" : "words"}`;
		if (words >= 100) {
			const minutes = Math.max(1, Math.round(words / 225));
			this.wordCount.textContent = `${wordLabel} · ${minutes} min read`;
		} else {
			this.wordCount.textContent = wordLabel;
		}
		this.wordCount.hidden = false;
	}

	_initEditor() {
		this.editor = collaborativeEditor(
			this.container,
			this.ydoc,
			!this.readonly,
		);
		this.userManager = new UserManager(this.editor);
		const mentionDocument = this.component?.key || this.key;
		if (
			!this.readonly &&
			this.target?.dataset.publicLimited !== "true" &&
			mentionDocument
		) {
			this.mentionSuggestions = new MentionSuggestions(this.editor, {
				documentKey: mentionDocument,
				onInsert: (mention) =>
					this.pendingMentions.set(mention.occurrence_id, mention),
			}).init();
		}

		this.editor.on("create", async () => {
			await (this._initialStateSettled?.promise ?? this.initialStateReady);
			if (this._destroyed) return;

			if (!this.headless) {
				const hadOfflineChanges = Boolean(
					this.offlineRecord?.ydoc ||
						this.offlineRecord?.update ||
						Object.hasOwn(this.offlineRecord ?? {}, "html"),
				);
				try {
					if ((await this.sync()) === false)
						throw new Error(
							"Unable to preserve local document edits. Retry when online.",
						);
					await this.waitForRender();
					if (this._destroyed) return;
					if (hadOfflineChanges) {
						this._dirty = true;
						this.setSaveState("offline");
					} else {
						this._commitInitialBaseline();
					}
				} catch (error) {
					this._initialStateError = true;
					this.view?.reportStartupError?.(
						error,
						this.target,
						"document-initial-render",
					);
				}
			}

			if (this._destroyed) return;
			this.container.setAttribute("initialized", "");
			this._finishLoading();
			this.initialized = true;
		});

		this.editor.on("blur", async ({ event }) => {
			if (this.readonly || this._destroyed) return;
			await this.waitForRender();
			if (this.readonly || this._destroyed) return;
			const activeElement = event.relatedTarget as Element | null;
			if (
				activeElement?.closest(
					"[data-role='toolbar'], [role='listbox'], [data-role='editor-image-popover'], [data-role='editor-table-popover'], [data-role='editor-outline-popover']",
				)
			) {
				return;
			}
			clearTimeout(this._idleSaveTimer);
			window.dispatchEvent(new CustomEvent("sync-save"));
		});

		this.editor.on("update", () => {
			this._scheduleWordCount();
		});

		this.ydoc.on("update", (update, origin) => {
			if (this.readonly) return;
			if (origin !== "remote" && !this._applyingRemote) {
				this.updateQueue.push(update);
				if (this.initialized) {
					this._dirty = true;
					this.setSaveState("dirty");
					this._scheduleIdleSave();
				}
			}
		});
	}

	setSaveState(state: DocumentSaveState) {
		this._saveState = state;
		this.toolbar?.setSaveState(state);
		if (
			state === "saved" &&
			typeof this.target?.dispatchEvent === "function" &&
			typeof CustomEvent === "function"
		) {
			this.target.dispatchEvent(
				new CustomEvent("document-saved", { bubbles: true }),
			);
		}
	}

	onDeactivated() {
		if (
			this._destroyed ||
			!this._dirty ||
			!this.initialized ||
			this.headless ||
			this.readonly ||
			typeof window === "undefined"
		) {
			return;
		}
		clearTimeout(this._idleSaveTimer);
		window.dispatchEvent(new CustomEvent("sync-save"));
	}

	_scheduleIdleSave() {
		if (this.headless || this.readonly || this._destroyed) return;
		clearTimeout(this._idleSaveTimer);
		this._idleSaveTimer = setTimeout(() => {
			if (
				this._destroyed ||
				!this._dirty ||
				!this.initialized ||
				typeof window === "undefined" ||
				!this.target?.isConnected
			) {
				return;
			}
			window.dispatchEvent(new CustomEvent("sync-save"));
		}, IDLE_SAVE_DELAY_MS);
	}

	_initToolbar() {
		if (this.headless) return;

		this.toolbar = new Toolbar(this);
		this.toolbar.init();
		this.target.prepend(this.toolbar.element);
		this.toolbar.element.inert = true;
		this.toolbar.element.setAttribute("aria-busy", "true");
		this.toolbar.element.setAttribute("initialized", "");
	}

	/**
	 * Treat the hydrated editor as the initial baseline so Tiptap/Yjs setup
	 * transactions cannot be mistaken for user-authored empty content.
	 *
	 */
	_commitInitialBaseline() {
		this.snapshot = this._packageState();
		this.updateQueue.length = 0;
		this._dirty = false;
		clearTimeout(this._idleSaveTimer);
		this.setSaveState("idle");
	}

	/**
	 * Accept a persisted checkpoint without discarding an edit made while its
	 * request was in flight. Remote-only changes do not make the document dirty.
	 *
	 */
	commitSavedBaseline(snapshot: string, mentions: SyncMention[] = []) {
		this.snapshot = snapshot;
		for (const mention of mentions) {
			this.pendingMentions?.delete(mention.occurrence_id);
		}
		if (this.updateQueue.length === 0) {
			this._dirty = false;
			this.setSaveState("saved");
		} else {
			this.setSaveState("dirty");
		}
	}

	waitForRender() {
		// After Y.applyUpdate / setContent, y-prosemirror dispatches a PM
		// transaction to render the snapshot, but the DOM mutations and layout
		// aren't guaranteed to be flushed in the same microtask. Waiting two
		// animation frames lets ProseMirror commit pending transactions (frame
		// one) and the browser paint the resulting DOM (frame two) so that
		// anything watching for the "initialized" signal (e.g. e2e tests) sees
		// the editor in its final, interactive state.
		return new Promise((resolve) => {
			requestAnimationFrame(() => requestAnimationFrame(resolve));
		});
	}

	_packageUpdates() {
		if (this.updateQueue.length === 0) return null;
		const merged = Y.mergeUpdates(this.updateQueue);
		this.updateQueue.length = 0;
		return uint8ArrayToBase64(merged);
	}

	_packageState() {
		return uint8ArrayToBase64(Y.encodeStateAsUpdate(this.ydoc));
	}

	get syncData() {
		if (this.readonly || this._versionBusy) return null;
		if (
			!this.initialized ||
			this._initialStateError ||
			this.updateQueue.length === 0
		)
			return null;

		return {
			update: this._packageUpdates(),
		};
	}

	checkpoint(mode: "save" | "replay"): DocumentCheckpoint {
		if (!this.initialized || this._initialStateError || this._destroyed)
			return { status: "unavailable" };
		if (this._versionBusy) return { status: "busy" };
		if (mode === "save" && !this._dirty) return { status: "unchanged" };

		// Even an identical replay needs a durable checkpoint receipt.
		const ydoc = this._packageState();
		if (mode === "save" && ydoc === this.snapshot)
			return { status: "unchanged" };

		let html = this.editor.getHTML();
		if (html.trim() === "<p></p>" || html.trim() === "<p><br></p>") html = "";

		const update = this._packageUpdates();

		if (html) {
			this.target.dataset.history = "true";
			this.toolbar?.toggles?.documentHistory?.show?.();
		}

		return {
			status: "ready",
			payload: {
				update,
				ydoc,
				html,
				mentions: Array.from(this.pendingMentions.values()),
			},
		};
	}

	async sync() {
		const remote = this.remote;
		const offlineRecord = this.offlineRecord;
		if (
			(remote?.ydoc || remote?.updates?.length) &&
			(await this.versions?.beforeSync(remote, offlineRecord)) === false
		)
			return false;
		if (this._destroyed) return false;
		this.pendingMentions ||= new Map();
		for (const mention of offlineRecord?.mentions || []) {
			if (mention?.occurrence_id) {
				this.pendingMentions.set(mention.occurrence_id, mention);
			}
		}

		if (!remote) {
			if (offlineRecord?.ydoc) {
				Y.applyUpdate(
					this.ydoc,
					base64ToUint8Array(offlineRecord.ydoc),
					"local",
				);
			}
			if (this.offlineRecord === offlineRecord) this.offlineRecord = null;
			return;
		}

		if (remote.mode === "snapshot" && remote.ydoc) {
			this.userManager?.remoteUpdate(
				"user_hash" in remote ? remote.user_hash : undefined,
				"user_hash" in remote && remote.user_hash
					? remote.authors?.[remote.user_hash]
					: undefined,
			);
			try {
				Y.applyUpdate(this.ydoc, base64ToUint8Array(remote.ydoc), "remote");
			} finally {
				this.userManager?.clearRemoteUpdate();
			}
			this.snapshot = remote.ydoc;
			this.fingerprint = remote.fingerprint;
		} else if (remote.mode === "snapshot") {
			this._applyingRemote = true;
			try {
				this.editor.commands.setContent(remote.markup || "", {
					emitUpdate: false,
				});
			} finally {
				this._applyingRemote = false;
			}
			// The HTML fallback can mutate collaborative editor state before the
			// ProseMirror view repaints, which can leave first-opened seeded
			// documents blank until focus changes.
			this.editor.view.updateState(this.editor.state);
			this.snapshot = this._packageState();
			this.fingerprint = remote.fingerprint;
		}
		if (offlineRecord?.ydoc) {
			Y.applyUpdate(
				this.ydoc,
				base64ToUint8Array(offlineRecord.ydoc),
				"local",
			);
		}
		if (this.offlineRecord === offlineRecord) this.offlineRecord = null;
		for (const update of remote.updates ?? []) {
			if (!update?.update) continue;
			const userHash =
				"user_hash" in update && typeof update.user_hash === "string"
					? update.user_hash
					: undefined;
			this.userManager?.remoteUpdate(
				userHash,
				"authors" in remote && userHash ? remote.authors?.[userHash] : undefined,
			);
			try {
				Y.applyUpdate(this.ydoc, base64ToUint8Array(update.update), "remote");
			} finally {
				this.userManager?.clearRemoteUpdate();
			}
		}
		if (remote.fingerprint) this.fingerprint = remote.fingerprint;

		if (this.remote === remote) this.remote = null;
		// A later successful poll can recover an initial transport failure.
		if (this.initialized && this._initialStateError) {
			await this.waitForRender();
			if (this._destroyed) return;
			if (!this._dirty) this._commitInitialBaseline();
			this._initialStateError = false;
			this._finishLoading();
		}
	}

	destroy() {
		if (this._destroyed) return;
		this.resumeReplay = undefined;
		super.destroy();
		this._initialStateSettled?.resolve();
		this.versions?.destroy();
		clearTimeout(this._loadingTimer);
		clearTimeout(this._idleSaveTimer);
		this._wordCountScheduler?.cancel();
		this.loadingStatus?.remove();
		this.wordCount?.remove();
		this.mentionSuggestions?.destroy();
		this.userManager?.destroy();
		this.editor?.destroy?.();
		this.toolbar?.destroy?.();
		this.ydoc?.destroy?.();
	}
}
