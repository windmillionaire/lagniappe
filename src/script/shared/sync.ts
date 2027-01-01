import { loadHeadlessWidget } from "../elements/editor/headless.ts";
import type { RequestResult } from "../types/api.d.ts";
import type {
	DocumentCursor,
	DocumentPollPayload,
	DocumentUpdateContent,
	PersistedSyncRecord,
	SyncAcknowledgement,
	SyncComponent,
	SyncResponse,
	SyncSendOptions,
	SyncUpdate,
	SyncView,
	SyncWidget,
} from "../types/sync.d.ts";
import { CoalescingRunner } from "./coalescingRunner.ts";
import { ENDPOINTS } from "./endpoints.ts";
import { captureError } from "./errors.ts";
import {
	deleteSyncRecord,
	deleteSyncRecords,
	getAllSyncRecords,
	getSyncRecord,
	updateSyncRecord,
} from "./offline.ts";
import { offlineDatabaseName, offlineHeaders } from "./offlineOwner.ts";
import {
	POLL_PROTOCOL_VERSION,
	type PollDescriptor,
	type PollResult,
} from "./polling/protocol.ts";
import { request } from "./request.ts";
import { waitForAttribute } from "./utilities.ts";

type SyncSendResult = RequestResult<SyncResponse> | null | undefined;

// Match the update limit in validate_sync_payload.
const REPLAY_BATCH_SIZE = 64;

function notifyOfflineWorkChanged() {
	if (
		typeof window !== "undefined" &&
		typeof window.dispatchEvent === "function" &&
		typeof CustomEvent === "function"
	) {
		window.dispatchEvent(new CustomEvent("offline-work-changed"));
	}
}

function currentDocumentSourceMeta() {
	if (typeof window === "undefined" || typeof document === "undefined") {
		return { source_url: null, label: null };
	}
	const pathname = window.location?.pathname || "";
	const source_url =
		pathname && pathname !== "/" ? `${pathname}?tab=document` : null;
	const label =
		document
			.querySelector<HTMLElement>(
				"nav[data-nav='view'] [data-role='title'], [data-role='page-header'] [data-role='title']",
			)
			?.textContent?.trim() ||
		document.title?.split(" - ")[0]?.trim() ||
		null;
	return { source_url, label };
}

function isParentTouch(record: PersistedSyncRecord) {
	return (
		record.touch_parent &&
		!record.update &&
		!record.ydoc &&
		!Object.hasOwn(record, "html")
	);
}

type QueuedSyncSend = {
	save: boolean;
	keepalive: boolean;
	touchSyncIds: Set<string>;
};

// The legacy editor factory accepts replay options with no remote state yet.
const loadReplayWidget = loadHeadlessWidget as (options: {
	sync_id: string;
	offline: PersistedSyncRecord;
}) => Promise<SyncWidget | null>;

/**
 * Coordinate Yjs document updates through the shared polling protocol.
 *
 */
export class SyncManager {
	declare view: SyncView;
	declare _initialized: boolean;
	declare _subscriptions: Map<string, () => void>;
	declare _cursors: Map<string, DocumentCursor>;
	declare _checkpointRetries: Set<string>;
	declare _checkpointPollFirst: Set<string>;
	declare _pendingParentTouches: Set<string>;
	declare _activating: Set<string>;
	declare _offlineReplayAttempts: Map<string, number>;
	declare _discardedSyncIds: Set<string>;
	declare _registerPromise: Promise<void> | null;
	declare _sendRunner: CoalescingRunner<QueuedSyncSend, SyncSendResult>;
	declare _explicitSendPromise: Promise<SyncSendResult> | null;
	declare _offlineSnapshot: Map<string, PersistedSyncRecord> | null;
	declare ready: Promise<this> | Promise<void>;
	declare _syncSave: () => Promise<SyncSendResult>;

	constructor(view: SyncView) {
		this.view = view;
		this._initialized = false;
		this._subscriptions = new Map();
		this._cursors = new Map();
		this._checkpointRetries = new Set();
		this._checkpointPollFirst = new Set();
		this._pendingParentTouches = new Set();
		this._activating = new Set();
		this._offlineReplayAttempts = new Map();
		this._discardedSyncIds = new Set();
		this._registerPromise = null;
		this._explicitSendPromise = null;
		this._sendRunner = new CoalescingRunner<QueuedSyncSend, SyncSendResult>(
			(item) =>
				this._sendUpdatesNow(item.save, null, {
					keepalive: item.keepalive,
					touchSyncIds: item.touchSyncIds,
				}),
			{
				coalesce: (pending, incoming) => ({
					save: Boolean(pending.save || incoming.save),
					keepalive: Boolean(pending.keepalive || incoming.keepalive),
					touchSyncIds: new Set([
						...pending.touchSyncIds,
						...incoming.touchSyncIds,
					]),
				}),
			},
		);
		this._offlineSnapshot = null;
		this.ready = Promise.resolve(this);
		this._syncSave = () => this.sendUpdates(true);
	}

	init() {
		if (this._initialized) return this;
		this._initialized = true;
		window.addEventListener("sync-save", this._syncSave);
		this.ready = this.register();
		return this;
	}

	get widgets() {
		const entries: [string, SyncWidget][] = [];
		for (const component of Object.values(this.view.components ?? {})) {
			for (const widget of Object.values(component.widgets ?? {})) {
				if (widget.syncId) {
					entries.push([widget.syncId, widget]);
				}
			}
		}
		return Object.fromEntries(entries);
	}

	_componentVisible(
		component:
			| (SyncComponent & { isVisibleInTree?(): boolean })
			| null
			| undefined,
	) {
		if (!component) return false;
		if (typeof component.isVisibleInTree === "function") {
			return component.isVisibleInTree();
		}
		if (component.visible !== true) return false;
		let ancestor =
			component.elt?.parentElement?.closest?.<HTMLElement>("[lp-component]");
		while (ancestor) {
			if (ancestor.dataset.visible === "false") return false;
			ancestor =
				ancestor.parentElement?.closest?.<HTMLElement>("[lp-component]");
		}
		return true;
	}

	_widgetVisible(widget: SyncWidget) {
		return Boolean(
			widget?.component?.active === widget &&
				this._componentVisible(widget.component) &&
				widget.visible === true,
		);
	}

	_descriptor(widget: SyncWidget) {
		const active = this.view.PollingCoordinator?.get(
			`document:${widget.syncId}`,
		);
		const protocol =
			(active as PollDescriptor<"document"> | null | undefined) ??
			this._cursors.get(widget.syncId);
		return {
			key: widget.component?.key ?? widget.key,
			sync_id: widget.syncId,
			generation: protocol?.generation ?? null,
			revision: protocol?.revision ?? 0,
		};
	}

	_rememberCursor(
		syncId: string,
		patch: Partial<DocumentCursor> | null = null,
	) {
		const active = this.view.PollingCoordinator?.get(`document:${syncId}`) as
			| PollDescriptor<"document">
			| null
			| undefined;
		const current = this._cursors.get(syncId) ?? {};
		const source = { ...current, ...active, ...patch };
		this._cursors.set(syncId, {
			generation: source.generation ?? null,
			revision: source.revision ?? 0,
		});
	}

	_replayBlocked(syncId: string) {
		return (
			this._offlineReplayAttempts.get(syncId) ===
			(this.view.connectivityGeneration ?? 0)
		);
	}

	_subscribe(widget: SyncWidget, { force = false } = {}) {
		if (!widget?.syncId || this._subscriptions.has(widget.syncId)) return;
		if (!force && !this._widgetVisible(widget)) return;
		const id = `document:${widget.syncId}`;
		const descriptor: PollDescriptor<"document"> = {
			id,
			type: "document",
			...this._descriptor(widget),
		};
		const unsubscribe = this.view.PollingCoordinator?.subscribe(descriptor, {
			mode: "periodic",
			initial: "immediate",
			beforePoll: () => {
				const current = this.widgets[widget.syncId] ?? widget;
				if (
					current.readonly ||
					(!this._widgetVisible(current) &&
						!this._activating.has(widget.syncId))
				)
					return;
				return this.sendUpdates(
					this._checkpointRetries.has(widget.syncId) &&
						!this._checkpointPollFirst.has(widget.syncId),
				);
			},
			onResult: async (result) => {
				const current = this.widgets[widget.syncId] ?? widget;
				if (
					!this._widgetVisible(current) &&
					!this._activating.has(widget.syncId)
				)
					return false;
				if (result.status === "unavailable") {
					await current.readCache?.clear();
				}
				if (result.status !== "changed" || !result.payload) return;
				// state() consumes its forced result directly, so its cursor is
				// safe to accept while the editor's async create event is still
				// completing. Any later result must wait for the mounted widget.
				if (!current.initialized) return this._activating.has(widget.syncId);
				current.remote = result.payload;
				if ((await current.sync()) === false) return false;
				this._rememberCursor(widget.syncId);
				void Promise.resolve(current.readCache?.accept(result.payload)).catch(
					() => undefined,
				);
				if (
					!current.readonly &&
					(result.payload.checkpoint_required ||
						this._checkpointRetries.has(widget.syncId))
				) {
					this._checkpointPollFirst.delete(widget.syncId);
					await this.sendUpdates(true);
				}
			},
		});
		if (unsubscribe) {
			this._subscriptions.set(widget.syncId, unsubscribe);
			this._rememberCursor(widget.syncId, descriptor);
		}
	}

	async _readSyncRecord(syncId: string) {
		if (this.view.online && this._offlineSnapshot !== null) {
			return this._offlineSnapshot.get(syncId) ?? null;
		}
		return getSyncRecord(syncId);
	}

	async _writeSyncRecord(update: SyncUpdate, expected?: PersistedSyncRecord) {
		if (this._discardedSyncIds.has(update.sync_id)) return;
		this._offlineSnapshot = null;
		let record = update;
		if (!update.source_url || !update.label) {
			const meta = currentDocumentSourceMeta();
			record = {
				...record,
				source_url: record.source_url ?? meta.source_url,
				label: record.label ?? meta.label,
			};
		}
		if (!update.ydoc && !update.touch_parent) {
			const ydoc = this.widgets[update.sync_id]?._packageState?.();
			if (ydoc) record = { ...record, ydoc };
		}
		// Keep Yjs in the lazy editor chunk. Load it before the transaction starts.
		const combine = expected
			? undefined
			: (await import("../elements/editor/drafts.ts")).combineDrafts;
		await updateSyncRecord(record, expected, combine);
		notifyOfflineWorkChanged();
	}

	async _acknowledgeSave(
		update: SyncUpdate,
		touched: boolean,
		replay?: SyncSendOptions["replay"],
	) {
		const syncId = update.sync_id;
		this._offlineSnapshot = null;
		if (!replay) {
			const { checkpointCoversDraft } = await import(
				"../elements/editor/drafts.ts"
			);
			await deleteSyncRecord(syncId, (stored) =>
				checkpointCoversDraft(stored, update, touched),
			);
			notifyOfflineWorkChanged();
			return;
		}
		const queued = replay.records.get(syncId);
		if (!queued) return;
		const cleared = await deleteSyncRecord(syncId, queued);
		// Only this draft's receipt can release its editor. A newer draft or
		// another reconnect may have taken over during the request.
		if (
			cleared &&
			this._offlineReplayAttempts.get(syncId) === replay.generation
		) {
			this._offlineReplayAttempts.delete(syncId);
		}
		if (cleared) notifyOfflineWorkChanged();
	}

	async _deleteSyncRecords(syncIds: readonly string[]) {
		this._offlineSnapshot = null;
		await deleteSyncRecords(syncIds);
		if (syncIds.length) notifyOfflineWorkChanged();
	}

	async discardLocalDraft(syncId: string): Promise<boolean> {
		const active = Boolean(this.widgets[syncId]);
		if (active) {
			this._discardedSyncIds.add(syncId);
			this._subscriptions.get(syncId)?.();
			this._subscriptions.delete(syncId);
		}
		this._offlineSnapshot = null;
		await deleteSyncRecord(syncId);
		notifyOfflineWorkChanged();
		return active;
	}

	async state(widget: SyncWidget) {
		await this.ready;
		const offline = await this._readSyncRecord(widget.syncId);
		if (offline) widget.offlineRecord = offline;
		// Pending edits already include a complete Yjs state. Re-seeding legacy
		// cached HTML before merging it would create duplicate document nodes.
		if (!this.view.online)
			return offline?.ydoc ? null : ((await widget.readCache?.read()) ?? null);
		this._activating.add(widget.syncId);
		try {
			this._subscribe(widget, { force: true });
			const results = await this.view.PollingCoordinator?.trigger(
				`document:${widget.syncId}`,
				{ bypassPing: true },
			);
			const result = results?.find(
				(result): result is PollResult<"document"> =>
					result.id === `document:${widget.syncId}`,
			);
			if (result?.payload) {
				void Promise.resolve(widget.readCache?.accept(result.payload)).catch(
					() => undefined,
				);
				return result.payload;
			}
			if (!result || result.status === "error") {
				return offline?.ydoc
					? null
					: ((await widget.readCache?.read()) ?? null);
			}
			if (result.status === "unavailable") {
				await widget.readCache?.clear();
				widget.offlineRecord = null;
			}
			return null;
		} finally {
			this._activating.delete(widget.syncId);
		}
	}

	/**
	 * Coalesced lifecycle events may request registration more than once during
	 * one reconnect. A failed durable replay is attempted once per connectivity
	 * generation and remains queued for the next genuine recovery.
	 *
	 */
	register() {
		if (this._registerPromise) return this._registerPromise;
		const generation = this.view.connectivityGeneration ?? 0;
		const pending = this._register(generation);
		this._registerPromise = pending;
		const complete = () => {
			if (this._registerPromise === pending) this._registerPromise = null;
		};
		void pending.then(complete, complete);
		return pending;
	}

	async _register(generation: number) {
		this._offlineSnapshot = null;
		let allOffline: PersistedSyncRecord[];
		if (typeof globalThis.indexedDB?.databases === "function") {
			let exists = true;
			try {
				const databases = await globalThis.indexedDB.databases();
				const database = offlineDatabaseName();
				exists = databases.some(({ name }) => name === database);
			} catch {
				exists = true;
			}
			allOffline = exists ? await getAllSyncRecords() : [];
		} else {
			allOffline = await getAllSyncRecords();
		}
		const offline = allOffline.filter(
			({ sync_id }) =>
				sync_id?.endsWith(":document") &&
				this._offlineReplayAttempts.get(sync_id) !== generation,
		);
		const obsolete = allOffline.filter(
			({ sync_id }) => !sync_id?.endsWith(":document"),
		);
		if (obsolete.length) {
			await this._deleteSyncRecords(obsolete.map(({ sync_id }) => sync_id));
		}
		for (const widget of Object.values(this.widgets)) this._subscribe(widget);
		if (offline.length) {
			this._offlineSnapshot = null;
			for (const { sync_id } of offline) {
				this._offlineReplayAttempts.set(sync_id, generation);
			}
			for (let i = 0; i < offline.length; i += REPLAY_BATCH_SIZE) {
				await this._reconcile(
					offline.slice(i, i + REPLAY_BATCH_SIZE),
					generation,
				);
			}
		} else if (this.view.online) {
			const remaining = allOffline.filter(({ sync_id }) =>
				sync_id?.endsWith(":document"),
			);
			this._offlineSnapshot = new Map(
				remaining.map((record) => [record.sync_id, record]),
			);
		}
	}

	/**
	 * Poll only the active, visible document widget.
	 *
	 */
	async reconcileSubscriptions() {
		if (!this.view.online || this.view.hidden) return;
		const widgets = this.widgets;
		const active = new Map(
			Object.entries(widgets).filter(([, widget]) =>
				this._widgetVisible(widget),
			),
		);
		const closing = [...this._subscriptions.keys()].filter(
			(syncId) => !active.has(syncId) && !this._activating.has(syncId),
		);
		if (closing.length) {
			await this.sendUpdates(true, null, { touchSyncIds: closing });
			for (const syncId of closing) {
				this._rememberCursor(syncId);
				this._subscriptions.get(syncId)?.();
				this._subscriptions.delete(syncId);
			}
		}
		for (const widget of active.values()) this._subscribe(widget);
	}

	/**
	 * Pull the latest server state for a visible collaborative document right
	 * away—even if its periodic poll is already in flight or the browser window
	 * is visibly unfocused.
	 */
	async pull(syncId: string): Promise<boolean> {
		if (!syncId || !this.view.online) return false;
		const id = `document:${syncId}`;
		if (this._subscriptions.has(syncId) && !this.view.hidden) {
			if (this.view.PollingCoordinator?.enqueue) {
				this.view.PollingCoordinator.enqueue(id);
			} else {
				void this.view.PollingCoordinator?.trigger(id, { fresh: true });
			}
			return true;
		}
		const widget = this.widgets[syncId];
		const clientId = this.view.PollingCoordinator?.clientId;
		if (!widget?.initialized || !this._widgetVisible(widget) || !clientId) {
			return false;
		}
		const descriptor: PollDescriptor<"document"> = {
			id,
			type: "document",
			...this._descriptor(widget),
		};
		const response = await request.post<{ results?: PollResult<"document">[] }>(
			ENDPOINTS.poll,
			{
				version: POLL_PROTOCOL_VERSION,
				client_id: clientId,
				subscriptions: [descriptor],
			},
			{ replaceErrorPage: false },
		);
		if (!response?.ok || !Array.isArray(response.results)) return false;
		const result = response.results.find((item) => item?.id === id);
		if (result?.status !== "changed" || !result.payload) return false;
		const payload = result.payload as DocumentPollPayload;
		widget.remote = payload;
		if ((await widget.sync()) === false) return false;
		this._rememberCursor(syncId, {
			generation: payload.generation,
			revision: payload.revision,
		});
		await widget.readCache?.accept(payload);
		return true;
	}

	async deregister() {
		// Persist any edits made after a failed replay while transitioning offline;
		// the next online generation owns the retry.
		this._offlineReplayAttempts.clear();
		const syncIds = [...this._subscriptions.keys()];
		await this.sendUpdates(true, null, {
			keepalive: true,
			touchSyncIds: syncIds,
		});
		for (const syncId of syncIds) this._rememberCursor(syncId);
		for (const unsubscribe of this._subscriptions.values()) unsubscribe();
		this._subscriptions.clear();
	}

	async _waitForWidgetInitialized(widget: SyncWidget) {
		if (widget.initialized) return;
		const target = widget.container ?? widget.target;
		if (target) await waitForAttribute(target, "initialized");
	}

	/**
	 * Fetch the authoritative state newer than an offline record's base cursor.
	 *
	 */
	async _pollOfflineState(offline: PersistedSyncRecord) {
		const id = `replay:${offline.sync_id}`;
		const polling = this.view.PollingCoordinator;
		if (!polling) return null;
		const unsubscribe = polling.subscribe(
			{
				id,
				type: "document",
				key: offline.key,
				sync_id: offline.sync_id,
				generation: offline.generation ?? null,
				revision: offline.revision ?? 0,
			},
			{ mode: "periodic", initial: "immediate" },
		);
		if (!unsubscribe) return null;

		try {
			const results = await polling.trigger(id);
			const result = results?.find(
				(candidate): candidate is PollResult<"document"> => candidate.id === id,
			);
			if (
				!result ||
				!["changed", "unchanged"].includes(result.status) ||
				(result.status === "changed" && !result.payload)
			) {
				return null;
			}
			const descriptor = polling.get(id) as PollDescriptor<"document"> | null;
			if (!descriptor?.generation) return null;
			const cursor = {
				generation: descriptor.generation,
				revision: descriptor.revision,
			};
			return { cursor, payload: result.payload ?? null };
		} finally {
			unsubscribe();
		}
	}

	// A version operation can start during the poll or the subsequent render.
	// No request was sent. Retry just this draft once the editor is available.
	_deferReplay(widget: SyncWidget, generation: number) {
		const id = widget.syncId;
		widget.resumeReplay = async () => {
			try {
				const draft = await getSyncRecord(id);
				if (
					!this.view.online ||
					this._offlineReplayAttempts.get(id) !== generation ||
					!this._replayBlocked(id)
				)
					return;
				if (draft) await this._reconcile([draft], generation);
				else this._offlineReplayAttempts.delete(id);
			} catch (error) {
				captureError(error, null, { context: "document-replay" });
			}
		};
		return null;
	}

	async _prepareReplay(
		offline: PersistedSyncRecord,
		headless: Map<string, SyncWidget>,
		generation: number,
	): Promise<SyncUpdate | null> {
		if (isParentTouch(offline)) {
			return {
				key: offline.key,
				sync_id: offline.sync_id,
				fingerprint: offline.fingerprint,
				generation: offline.generation ?? null,
				revision: Number(offline.revision) || 0,
				save: true,
				touch_parent: true,
			};
		}
		// Only a complete local YDoc can be merged with a delta response.
		if (!offline.ydoc) return null;
		let widget: SyncWidget | null = this.widgets[offline.sync_id];
		// A mounted editor may itself be waiting for this.ready in state().
		if (!widget?.initialized) {
			widget = await loadReplayWidget({
				sync_id: offline.sync_id,
				offline,
			});
			if (!widget) return null;
			headless.set(offline.sync_id, widget);
			await widget.init();
			await this._waitForWidgetInitialized(widget);
		}

		const current = await this._pollOfflineState(offline);
		if (!current) return null;
		if (widget._versionBusy) return this._deferReplay(widget, generation);
		widget.remote = current.payload;
		widget.offlineRecord = offline;
		if ((await widget.sync()) === false) return null;
		if (!headless.has(offline.sync_id))
			this._rememberCursor(offline.sync_id, current.cursor);
		await widget.waitForRender();

		const checkpoint = widget.checkpoint("replay");
		if (checkpoint.status === "busy")
			return this._deferReplay(widget, generation);
		if (checkpoint.status !== "ready") return null;
		return {
			key: widget.component?.key ?? widget.key ?? offline.key,
			sync_id: offline.sync_id,
			fingerprint: widget.fingerprint ?? offline.fingerprint,
			...current.cursor,
			...checkpoint.payload,
			save: true,
			touch_parent: true,
		};
	}

	async _reconcile(offlineRecords: PersistedSyncRecord[], generation: number) {
		const replays: SyncUpdate[] = [];
		const headless = new Map<string, SyncWidget>();
		const records = new Map<string, PersistedSyncRecord>();
		try {
			for (const offline of offlineRecords) {
				try {
					const update = await this._prepareReplay(
						offline,
						headless,
						generation,
					);
					if (!update) continue;
					records.set(offline.sync_id, offline);
					replays.push(update);
				} catch (error) {
					captureError(error, null, { context: "document-replay" });
				}
			}
			if (!replays.length) return;
			await this.sendUpdates(false, replays, {
				replay: { generation, headless, records },
			});
		} finally {
			for (const widget of headless.values()) {
				widget.destroy();
			}
		}
	}

	_collect(save: boolean, { touchSyncIds = [] }: SyncSendOptions = {}) {
		const batch: SyncUpdate[] = [];
		const touches = new Set(touchSyncIds);
		const included = new Set<string>();
		for (const widget of Object.values(this.widgets)) {
			if (
				widget.readonly ||
				this._replayBlocked(widget.syncId) ||
				this._discardedSyncIds.has(widget.syncId)
			) {
				continue;
			}
			let payload: DocumentUpdateContent | null;
			if (save) {
				const checkpoint = widget.checkpoint("save");
				if (checkpoint.status !== "ready") continue;
				payload = checkpoint.payload;
			} else {
				payload = widget.syncData;
				if (!payload) continue;
			}
			const update: SyncUpdate = {
				...this._descriptor(widget),
				...payload,
				save,
			};
			if (save && touches.has(widget.syncId)) update.touch_parent = true;
			batch.push(update);
			included.add(widget.syncId);
		}
		if (save) {
			for (const syncId of touches) {
				if (
					this._replayBlocked(syncId) ||
					included.has(syncId) ||
					!this._pendingParentTouches.has(syncId)
				)
					continue;
				const widget = this.widgets[syncId];
				if (!widget || widget.readonly) continue;
				batch.push({
					...this._descriptor(widget),
					save: true,
					touch_parent: true,
				});
			}
		}
		return batch;
	}

	async _applyAcknowledgement(
		update: SyncUpdate,
		acknowledgement: SyncAcknowledgement,
		widget: SyncWidget | undefined,
		replay?: SyncSendOptions["replay"],
	) {
		const syncId = update.sync_id;
		const queued = replay?.records.get(syncId);
		// A headless checkpoint says nothing about the mounted editor's
		// baseline. Its first poll still needs the complete snapshot.
		if (
			!replay?.headless.has(syncId) &&
			(acknowledgement.checkpoint_accepted || acknowledgement.cursor_accepted)
		) {
			const cursor = {
				generation: acknowledgement.generation,
				revision: acknowledgement.revision,
			};
			this.view.PollingCoordinator?.update(`document:${syncId}`, cursor);
			this._rememberCursor(syncId, cursor);
		}
		if (acknowledgement.checkpoint_accepted) {
			this._checkpointRetries.delete(syncId);
			this._checkpointPollFirst.delete(syncId);
		}
		if (acknowledgement.checkpoint_persisted && update.save && update.ydoc) {
			await widget?.readCache?.accept({
				mode: "snapshot",
				ydoc: update.ydoc,
				fingerprint: widget.fingerprint,
			});
			if (widget?.commitSavedBaseline) {
				widget.commitSavedBaseline(update.ydoc, update.mentions || []);
			} else if (widget) {
				widget.snapshot = update.ydoc;
			}
			if (acknowledgement.entity_touched) {
				this._pendingParentTouches.delete(syncId);
			} else {
				this._pendingParentTouches.add(syncId);
			}
			await this._acknowledgeSave(
				update,
				acknowledgement.entity_touched,
				replay,
			);
		} else if (acknowledgement.entity_touched && isParentTouch(update)) {
			this._pendingParentTouches.delete(syncId);
			if (queued) await this._acknowledgeSave(update, true, replay);
		} else if (update.save) {
			this._checkpointRetries.add(syncId);
			this._checkpointPollFirst.add(syncId);
			await this._writeSyncRecord(update, queued);
			if (update.ydoc) widget?.setSaveState?.("error");
		}
	}

	async _sendUpdatesNow(
		save = false,
		updates: SyncUpdate[] | null = null,
		{ keepalive = false, touchSyncIds = [], replay }: SyncSendOptions = {},
	) {
		const batch = updates ?? this._collect(save, { touchSyncIds });
		if (!batch.length) return null;
		const headless = replay?.headless;
		const replayRecords = replay?.records;
		const target = (syncId: string) =>
			headless?.get(syncId) ?? this.widgets[syncId];
		const isContentSave = (update: SyncUpdate) =>
			Boolean(update.save && update.ydoc);
		if (!this.view.online) {
			for (const update of batch) {
				await this._writeSyncRecord(update, replayRecords?.get(update.sync_id));
				if (isContentSave(update)) {
					target(update.sync_id)?.setSaveState?.("offline");
				}
			}
			return null;
		}
		const savingIds = new Set<string>();
		for (const update of batch) {
			if (isContentSave(update)) {
				savingIds.add(update.sync_id);
				target(update.sync_id)?.setSaveState?.("saving");
			}
		}
		const response = await request.post<SyncResponse>(
			ENDPOINTS.sync,
			{
				client_id: this.view.PollingCoordinator?.clientId,
				updates: batch,
			},
			{
				keepalive,
				headers: offlineHeaders(),
				replaceErrorPage: false,
				autoRedirect: false,
			},
		);
		if (!response || response.ok === false) {
			for (const update of batch) {
				await this._writeSyncRecord(update, replayRecords?.get(update.sync_id));
				this._checkpointRetries.add(update.sync_id);
				this._checkpointPollFirst.delete(update.sync_id);
				if (isContentSave(update)) {
					savingIds.delete(update.sync_id);
					target(update.sync_id)?.setSaveState?.("error");
				}
			}
			if (
				response?.redirect &&
				typeof window !== "undefined" &&
				window.location
			) {
				window.location.href = response.redirect;
			}
			return response;
		}
		const submitted = new Map(batch.map((update) => [update.sync_id, update]));
		for (const acknowledgement of response?.updates ?? []) {
			const update = submitted.get(acknowledgement.sync_id);
			if (!update) continue;
			const widget = target(update.sync_id);
			try {
				await this._applyAcknowledgement(
					update,
					acknowledgement,
					widget,
					replay,
				);
			} catch (error) {
				if (!replay) throw error;
				// Keep this draft queued and process the other receipts.
				captureError(error, null, {
					context: "document-replay-acknowledgement",
				});
				if (isContentSave(update)) widget?.setSaveState?.("error");
			}
			savingIds.delete(update.sync_id);
		}
		for (const syncId of savingIds) {
			target(syncId)?.setSaveState?.(!response ? "error" : "dirty");
		}
		return response;
	}

	async sendUpdates(
		save = false,
		updates: SyncUpdate[] | null = null,
		options: SyncSendOptions = {},
	): Promise<SyncSendResult> {
		if (updates) {
			while (this._sendRunner.active || this._explicitSendPromise) {
				await (this._explicitSendPromise ?? this._sendRunner.active);
			}
			const pending = this._sendUpdatesNow(save, updates, options);
			this._explicitSendPromise = pending;
			try {
				return await pending;
			} finally {
				if (this._explicitSendPromise === pending) {
					this._explicitSendPromise = null;
				}
			}
		}
		if (this._explicitSendPromise) {
			await this._explicitSendPromise;
		}
		return await this._sendRunner.run({
			save: Boolean(save),
			keepalive: Boolean(options.keepalive),
			touchSyncIds: new Set(options.touchSyncIds ?? []),
		});
	}

	destroy() {
		this._sendRunner.destroy();
		for (const unsubscribe of this._subscriptions.values()) unsubscribe();
		this._subscriptions.clear();
		this._cursors.clear();
		this._checkpointRetries.clear();
		this._checkpointPollFirst.clear();
		this._pendingParentTouches.clear();
		this._activating.clear();
		this._offlineReplayAttempts.clear();
		this._discardedSyncIds.clear();
		this._registerPromise = null;
		window.removeEventListener("sync-save", this._syncSave);
		this._initialized = false;
	}
}
