import { CoalescingRunner } from "../../shared/coalescingRunner.ts";
import type { DeferredOperationManager } from "../../shared/deferredOperations.ts";
import { captureError } from "../../shared/errors.ts";
import type {
	OfflineMutationRecord,
	OfflineQueue,
} from "../../shared/offlineQueue.ts";
import {
	QueryLifecycle,
	type QueryToken,
} from "../../shared/queryLifecycle.ts";
import { request } from "../../shared/request.ts";
import { withTransition } from "../../shared/transitions.ts";
import { areEqual } from "../../shared/utilities.ts";
import type {
	FormRevisionChoice,
	FormRevisionConflict,
	FormRevisionFields,
	FormRevisionResponse,
	FormRevisionReviewOptions,
} from "../../types/forms";
import type {
	FormWidget,
	LocalRevisionOptions,
} from "../../widgets/base/formWidget.ts";
import { incompatibleSchema } from "../representation.ts";
import {
	currentReviewOperation,
	paintBanner,
	renderBanner,
} from "../reviewBar.ts";
import {
	ACTION_LABELS,
	createFormSyncState,
	deriveBanner,
	getFormSyncState,
	type RemoteConflictKind,
	type RemoteConflictSlice,
} from "../syncState.ts";
import { FormRevisionModal, WholeFormRevisionModal } from "./modals.ts";

const isConnected = (node: { isConnected?: boolean } | null | undefined) =>
	Boolean(node && node.isConnected !== false);

export interface MarkerRevision {
	fingerprint: string | null;
	modified: string | null;
}

type ProbedRevision = MarkerRevision & { fingerprint: string };

type QueuedRevision = OfflineMutationRecord &
	NonNullable<Parameters<FormWidget["buildLocalRevision"]>[1]>;

export interface FormRevisionState extends MarkerRevision {
	mode: RemoteConflictKind;
	response: FormRevisionResponse | null;
	record: QueuedRevision | null;
	remoteSnapshot: string | null;
	schemaChanged: boolean;
	autofillOnly: boolean;
	message: string | null;
	lifecycle: QueryLifecycle;
	probeRunner: CoalescingRunner<ProbedRevision>;
	readonly probePromise: Promise<void> | null;
	pendingConflictProbe: ProbedRevision | null;
	conflictPromise: Promise<boolean> | null;
}

interface ProbeSlot {
	lifecycle: QueryLifecycle;
	probeRunner: CoalescingRunner<ProbedRevision>;
	pendingConflictProbe: ProbedRevision | null;
	conflictPromise: Promise<boolean> | null;
	resolvePromise: Promise<boolean> | null;
	actionToken: symbol | null;
	fallbackConflict: RemoteConflictSlice | null;
	widget?: FormWidget;
	facade?: FormRevisionState;
}

export type RevisionMarker = HTMLElement;

export type RevisionForm = HTMLFormElement & {
	_lp_widget?: FormWidget;
};

export interface DeferredCompletion {
	key: string;
	operation: string;
}

type DeferredOperations = Pick<DeferredOperationManager, "track">;

export interface ReconcilerView {
	_destroyed?: boolean;
	dataset?: DOMStringMap;
	kind?: string | null;
	addFlash?(marker: RevisionMarker): void;
	reconcileChange?(change: {
		type: "poll" | "delete";
		key: string | null;
	}): unknown;
	offlineQueue?: Pick<
		OfflineQueue,
		"cancel" | "rebaseSubmit" | "replay"
	> | null;
	DeferredOperations?: DeferredOperations | null;
	ensureDeferredOperations?(): Promise<DeferredOperations | null | undefined>;
}

interface ReconcilerCallbacks {
	recordMarkerRevision(marker: RevisionMarker, revision: MarkerRevision): void;
	ownedDeferredCompletion(
		marker: RevisionMarker,
		widget?: FormWidget,
	): DeferredCompletion | null;
	forgetDeferredCompletion(completion: DeferredCompletion | null): void;
}

/**
 * Per-marker authoritative revision probing, comparison, and resolution for
 * forms discovered by EditWatcher.
 *
 */
export class EditReconciler {
	declare readonly view: ReconcilerView;
	declare readonly recordMarkerRevision: ReconcilerCallbacks["recordMarkerRevision"];
	declare readonly ownedDeferredCompletion: ReconcilerCallbacks["ownedDeferredCompletion"];
	declare readonly forgetDeferredCompletion: ReconcilerCallbacks["forgetDeferredCompletion"];
	declare private _destroyed: boolean;
	declare private _slots: WeakMap<RevisionMarker, ProbeSlot>;
	declare private _activeSlots: Set<ProbeSlot>;

	constructor(
		view: ReconcilerView,
		{
			recordMarkerRevision = () => {},
			ownedDeferredCompletion = () => null,
			forgetDeferredCompletion = () => {},
		}: Partial<ReconcilerCallbacks> = {},
	) {
		this.view = view;
		this.recordMarkerRevision = recordMarkerRevision;
		this.ownedDeferredCompletion = ownedDeferredCompletion;
		this.forgetDeferredCompletion = forgetDeferredCompletion;
		this._destroyed = false;
		this._slots = new WeakMap();
		this._activeSlots = new Set();
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		for (const slot of this._activeSlots) {
			slot.lifecycle.destroy();
			slot.probeRunner.destroy();
			slot.pendingConflictProbe = null;
		}
		this._activeSlots.clear();
	}

	_createProbeRunner(marker: RevisionMarker): CoalescingRunner<ProbedRevision> {
		return new CoalescingRunner<ProbedRevision>(
			(revision) =>
				this._runProbe(marker, revision.fingerprint, revision.modified),
			{
				equals: (left, right) => this._sameProbeRevision(left, right),
			},
		);
	}

	private _slot(marker: RevisionMarker): ProbeSlot {
		let slot = this._slots.get(marker);
		if (!slot) {
			slot = {
				lifecycle: new QueryLifecycle(),
				probeRunner: this._createProbeRunner(marker),
				pendingConflictProbe: null,
				conflictPromise: null,
				resolvePromise: null,
				actionToken: null,
				fallbackConflict: null,
			};
			this._slots.set(marker, slot);
		}
		return slot;
	}

	private _isAlive(
		marker?: RevisionMarker | null,
		widget?: FormWidget | null,
	): boolean {
		if (this._destroyed || this.view._destroyed) return false;
		if (marker && marker.isConnected === false) return false;
		if (widget?.target && widget.target.isConnected === false) return false;
		return true;
	}

	_widgetFor(marker: RevisionMarker): FormWidget | undefined {
		const live =
			marker.closest?.<RevisionForm>("form[data-widget]")?._lp_widget;
		if (live) {
			const slot = this._slots.get(marker);
			if (slot) slot.widget = live;
			return live;
		}
		return this._slots.get(marker)?.widget;
	}

	_conflictFor(
		marker: RevisionMarker,
		widget: FormWidget | undefined = this._widgetFor(marker),
	): RemoteConflictSlice | null {
		if (widget) {
			return getFormSyncState(widget).remoteConflict;
		}
		return this._slot(marker).fallbackConflict;
	}

	private _createEmptyConflict(
		kind: RemoteConflictKind = "reset",
	): RemoteConflictSlice {
		return {
			kind,
			response: null,
			fingerprint: null,
			modified: null,
			record: null,
			remoteSnapshot: null,
			schemaChanged: false,
			autofillOnly: false,
			message: null,
		};
	}

	private _writeConflict(
		marker: RevisionMarker,
		widget: FormWidget | undefined,
		conflict: RemoteConflictSlice | null,
	) {
		const slot = this._slot(marker);
		if (widget) {
			slot.widget = widget;
			getFormSyncState(widget).remoteConflict = conflict;
			slot.fallbackConflict = null;
		} else {
			slot.fallbackConflict = conflict;
		}
	}

	private _ensureConflict(
		marker: RevisionMarker,
		kind: RemoteConflictKind = "reset",
	): RemoteConflictSlice {
		const widget = this._widgetFor(marker);
		let conflict = this._conflictFor(marker, widget);
		if (!conflict) {
			conflict = this._createEmptyConflict(kind);
			this._writeConflict(marker, widget, conflict);
		}
		return conflict;
	}

	_setConflict(
		marker: RevisionMarker,
		widget: FormWidget | undefined,
		conflict: RemoteConflictSlice | null,
		{ flash = false }: { flash?: boolean } = {},
	) {
		const resolvedWidget = widget ?? this._widgetFor(marker);
		const wasVisible = marker.dataset?.visible === "true";
		this._writeConflict(marker, resolvedWidget, conflict);

		if (resolvedWidget) {
			const syncState = getFormSyncState(resolvedWidget);
			const rendered = renderBanner(resolvedWidget, null, { flash: false });
			if (!rendered) {
				paintBanner(resolvedWidget.target, marker, deriveBanner(syncState));
			}
		} else {
			const form = marker.closest?.<RevisionForm>("form[data-widget]") ?? null;
			const temp = createFormSyncState(form);
			temp.remoteConflict = conflict;
			paintBanner(form, marker, deriveBanner(temp));
		}

		if (flash && !wasVisible && marker.dataset?.visible === "true") {
			this.view.addFlash?.(marker);
		}
	}

	_state(marker: RevisionMarker): FormRevisionState {
		const slot = this._slot(marker);
		if (slot.facade) return slot.facade;
		const reconciler = this;
		const facade: FormRevisionState = {
			get mode(): RemoteConflictKind {
				return reconciler._conflictFor(marker)?.kind ?? "reset";
			},
			set mode(value: RemoteConflictKind) {
				reconciler._ensureConflict(marker, value).kind = value;
			},
			get response(): FormRevisionResponse | null {
				return reconciler._conflictFor(marker)?.response ?? null;
			},
			set response(value: FormRevisionResponse | null) {
				const widget = reconciler._widgetFor(marker);
				const current = reconciler._conflictFor(marker, widget);
				if (value === null) {
					if (current) {
						if (current.kind === "reload") {
							current.response = null;
						} else {
							reconciler._writeConflict(marker, widget, null);
						}
					}
					return;
				}
				reconciler._ensureConflict(marker).response = value;
			},
			get fingerprint(): string | null {
				return reconciler._conflictFor(marker)?.fingerprint ?? null;
			},
			set fingerprint(value: string | null) {
				if (value === null && !reconciler._conflictFor(marker)) return;
				reconciler._ensureConflict(marker).fingerprint = value;
			},
			get modified(): string | null {
				return reconciler._conflictFor(marker)?.modified ?? null;
			},
			set modified(value: string | null) {
				if (value === null && !reconciler._conflictFor(marker)) return;
				reconciler._ensureConflict(marker).modified = value;
			},
			get record(): QueuedRevision | null {
				return (
					(reconciler._conflictFor(marker)?.record as QueuedRevision | null) ??
					null
				);
			},
			set record(value: QueuedRevision | null) {
				if (value === null && !reconciler._conflictFor(marker)) return;
				reconciler._ensureConflict(marker).record = value;
			},
			get remoteSnapshot(): string | null {
				return reconciler._conflictFor(marker)?.remoteSnapshot ?? null;
			},
			set remoteSnapshot(value: string | null) {
				if (value === null && !reconciler._conflictFor(marker)) return;
				reconciler._ensureConflict(marker).remoteSnapshot = value;
			},
			get schemaChanged(): boolean {
				return reconciler._conflictFor(marker)?.schemaChanged ?? false;
			},
			set schemaChanged(value: boolean) {
				if (!value && !reconciler._conflictFor(marker)) return;
				reconciler._ensureConflict(marker).schemaChanged = value;
			},
			get autofillOnly(): boolean {
				return reconciler._conflictFor(marker)?.autofillOnly ?? false;
			},
			set autofillOnly(value: boolean) {
				if (!value && !reconciler._conflictFor(marker)) return;
				reconciler._ensureConflict(marker).autofillOnly = value;
			},
			get message(): string | null {
				return reconciler._conflictFor(marker)?.message ?? null;
			},
			set message(value: string | null) {
				if (value === null && !reconciler._conflictFor(marker)) return;
				reconciler._ensureConflict(marker).message = value;
			},
			get lifecycle(): QueryLifecycle {
				return slot.lifecycle;
			},
			set lifecycle(value: QueryLifecycle) {
				slot.lifecycle = value;
			},
			get probeRunner(): CoalescingRunner<ProbedRevision> {
				return slot.probeRunner;
			},
			set probeRunner(value: CoalescingRunner<ProbedRevision>) {
				slot.probeRunner = value;
			},
			get probePromise(): Promise<void> | null {
				return slot.probeRunner.active;
			},
			get pendingConflictProbe(): ProbedRevision | null {
				return slot.pendingConflictProbe;
			},
			set pendingConflictProbe(value: ProbedRevision | null) {
				slot.pendingConflictProbe = value;
			},
			get conflictPromise(): Promise<boolean> | null {
				return slot.conflictPromise;
			},
			set conflictPromise(value: Promise<boolean> | null) {
				slot.conflictPromise = value;
			},
		};
		slot.facade = facade;
		return facade;
	}

	async _prepareRevision(widget: FormWidget, response: FormRevisionResponse) {
		if (widget.prepareRevision) return await widget.prepareRevision(response);
		return () => {
			const result = widget.applyRevision(response);
			if (typeof result?.then === "function") void result.catch(captureError);
		};
	}

	async _prepareLocalRevision(
		widget: FormWidget,
		response: FormRevisionResponse,
		options: LocalRevisionOptions,
	) {
		if (widget.prepareLocalRevision) {
			return await widget.prepareLocalRevision(response, options);
		}
		return () => {
			const result = widget.applyLocalRevision(response, options);
			if (typeof result?.then === "function") void result.catch(captureError);
		};
	}

	_setAction(
		marker: RevisionMarker,
		mode: RemoteConflictKind,
		message: string | null = null,
	) {
		const widget = this._widgetFor(marker);
		const existing = this._conflictFor(marker, widget);
		const conflict: RemoteConflictSlice = existing
			? {
					...existing,
					kind: mode,
					...(message !== null ? { message } : {}),
				}
			: {
					...this._createEmptyConflict(mode),
					message,
				};
		this._setConflict(marker, widget, conflict, { flash: false });
	}

	_hide(marker: RevisionMarker | null | undefined, widget?: FormWidget) {
		if (!marker) return;
		this._setConflict(marker, widget, null, { flash: false });
	}

	fallback(marker: RevisionMarker, error: unknown = null, widget?: FormWidget) {
		this._setConflict(
			marker,
			widget,
			{
				kind: "reload",
				response: null,
				fingerprint: null,
				modified: null,
				record: null,
				remoteSnapshot: null,
				schemaChanged: false,
				autofillOnly: false,
				message: null,
			},
			{ flash: true },
		);
		if (error) captureError(error, marker);
	}

	_rendererCapable(widget: FormWidget, response: FormRevisionResponse) {
		const objectSubmission = (submission: unknown) =>
			Boolean(submission) &&
			typeof submission === "object" &&
			!Array.isArray(submission);
		return Boolean(
			widget.form?.renderer &&
				Array.isArray(widget.schema) &&
				widget.schema.length &&
				objectSubmission(widget.submission) &&
				Array.isArray(response.schema) &&
				response.schema.length &&
				objectSubmission(response.submission),
		);
	}

	_rendererValuesDiffer(
		response: FormRevisionResponse,
		localResponse: FormRevisionResponse,
	) {
		const saved = response.submission ?? {};
		const local = localResponse.submission ?? {};
		return (response.schema ?? []).some(
			(field) =>
				field?.id &&
				!areEqual(local[field.id] ?? null, saved[field.id] ?? null),
		);
	}

	async _stageRevision(
		marker: RevisionMarker,
		widget: FormWidget,
		response: FormRevisionResponse,
		{
			fingerprint = null,
			modified = null,
			record: incomingRecord = null,
			token = null,
		}: Partial<MarkerRevision> & {
			record?: OfflineMutationRecord | null;
			token?: QueryToken<unknown> | null;
		} = {},
	) {
		const slot = this._slot(marker);
		slot.widget = widget;
		const activeToken =
			token ?? slot.lifecycle.begin("stage", { cancelTransport: false });
		if (!activeToken) return;
		const syncState = getFormSyncState(widget);
		// The queue keeps its optional renderer data opaque. Form projection uses
		// the schema, submission and combobox selections captured when it was queued.
		const record = (incomingRecord ??
			syncState.remoteConflict?.record ??
			null) as QueuedRevision | null;
		if (response.form_state) {
			const operation = currentReviewOperation(
				widget,
				response.form_state.operation,
			);
			// A new candidate is not acknowledgement of a new answer baseline.
			const nextReviewState = {
				...response.form_state,
				operation: operation ?? null,
				revision:
					syncState.reviewState.revision ??
					widget.reviewState?.revision ??
					response.form_state.revision,
			};
			syncState.reviewState = nextReviewState;
			syncState.operation = operation ?? null;
			widget.reviewState = nextReviewState;
			if (operation?.key) {
				widget.lockDeferredOperation?.({
					operation: operation.key,
					revision: operation.revision,
					scope: operation.scope,
					blocks_edit: operation.blocks_edit,
					status: operation,
				});
				const operations =
					this.view.DeferredOperations ||
					(await this.view.ensureDeferredOperations?.());
				if (!slot.lifecycle.isCurrent(activeToken)) return;
				operations?.track(operation.key, {
					node: widget.target,
					revision: operation.revision,
					status: operation,
				});
			}
			renderBanner(widget);
		}
		const explicitReview = Boolean(
			response.form_state?.reviews?.some(
				(review) =>
					!syncState.reviewedOperations.has(review.operation) &&
					!widget._reviewedOperations?.has(review.operation),
			),
		);
		const anchor = marker.closest?.<HTMLElement>("[lp-entity]");
		const baselineFingerprint =
			record?.fingerprint ?? anchor?.dataset?.fingerprint ?? null;
		const baselineModified =
			record?.modified ?? anchor?.dataset?.modified ?? null;
		const fingerprintChanged = Boolean(
			fingerprint && baselineFingerprint && baselineFingerprint !== fingerprint,
		);
		const schemaOnlyRevision = Boolean(
			fingerprintChanged &&
				modified &&
				baselineModified &&
				baselineModified === modified,
		);
		const observedSchemaChanged = !areEqual(
			widget.schema ?? null,
			response.schema ?? null,
		);
		const schemaChanged = observedSchemaChanged || schemaOnlyRevision;
		if (observedSchemaChanged) {
			syncState.reviewedOperations.clear();
			syncState.usedAutofillOperations.clear();
			widget._reviewedOperations?.clear();
			widget._usedAutofillOperations?.clear();
		}

		if (widget.canApplyRevision && !widget.canApplyRevision(response)) {
			this.fallback(marker, null, widget);
			return;
		}
		const remoteSnapshot = widget.extractRemoteSnapshot?.(response) ?? null;
		if (remoteSnapshot === null) {
			this.fallback(marker, null, widget);
			return;
		}

		const queued = Boolean(record || widget.form?._queued === true);
		const unsaved = widget.unsavedState === true;
		const focused = Boolean(
			typeof document !== "undefined" &&
				widget.target?.contains?.(document.activeElement),
		);
		const active =
			widget.component?.active === widget && widget.visible === true;
		const ownedDeferredCompletion =
			!unsaved &&
			!queued &&
			(syncState.operation ?? widget.reviewState?.operation)?.type !==
				"autofill"
				? this.ownedDeferredCompletion(marker, widget)
				: null;
		// A page image (or other metadata) can advance the entity revision without
		// changing this form. Keep its DOM, focus, and draft; the probe still records
		// the checked revision, and real value/schema changes follow normal review.
		if (
			!queued &&
			!explicitReview &&
			!ownedDeferredCompletion &&
			!schemaChanged &&
			!widget.hasRemoteMetadataChange?.(response) &&
			remoteSnapshot === widget.revisionBaseline
		) {
			this._hide(marker, widget);
			return;
		}
		const protectedRevision =
			explicitReview ||
			unsaved ||
			queued ||
			(!schemaChanged && !ownedDeferredCompletion && (active || focused));
		if (!protectedRevision) {
			await this._commitRemoteRevision(
				marker,
				widget,
				response,
				slot,
				activeToken,
				"edit-reconcile:apply-remote",
			);
			return;
		}

		const current = widget.revisionSnapshot();
		const rendererCapable = this._rendererCapable(widget, response);
		// A freshly rendered form starts from saved values after reload. The
		// queued command, not that form, is the local side of this conflict.
		const local = record
			? widget.buildLocalRevision(response, record)
			: widget.buildLocalRevision(response);
		const localSnapshot = widget.projectLocalSnapshot
			? widget.projectLocalSnapshot(response, local)
			: (widget.extractRemoteSnapshot?.(local.response) ?? null);
		if (localSnapshot === null) {
			this.fallback(marker, null, widget);
			return;
		}
		const rendererValuesDiffer =
			rendererCapable && this._rendererValuesDiffer(response, local.response);
		const incompatible = incompatibleSchema(
			record?.renderer_schema ?? widget.schema ?? [],
			response.schema ?? [],
		);
		// Projection drops incompatible local values. A matching projection cannot
		// acknowledge their loss while an unsaved or queued draft still owns them.
		const requiresReview =
			explicitReview || ((unsaved || queued) && incompatible);

		if (
			!requiresReview &&
			(localSnapshot === remoteSnapshot ||
				(!record && current === remoteSnapshot))
		) {
			if (record) {
				await this.view.offlineQueue?.cancel(record.id);
				if (!slot.lifecycle.isCurrent(activeToken)) return;
			}
			await this._commitRemoteRevision(
				marker,
				widget,
				response,
				slot,
				activeToken,
				"edit-reconcile:accept-matching",
			);
			return;
		}

		if (
			(explicitReview && rendererCapable) ||
			(rendererValuesDiffer && !schemaOnlyRevision) ||
			(rendererCapable && incompatible)
		) {
			const autofillOnly = Boolean(
				explicitReview &&
					!queued &&
					!schemaChanged &&
					!incompatible &&
					remoteSnapshot === widget.revisionBaseline,
			);
			this._setConflict(
				marker,
				widget,
				{
					kind: "review",
					response,
					fingerprint,
					modified,
					record,
					remoteSnapshot,
					schemaChanged,
					autofillOnly,
					message: schemaChanged
						? "This form's fields have changed."
						: "Another user has edited this form.",
				},
				{ flash: true },
			);
			return;
		}

		if (
			rendererCapable &&
			(schemaChanged || remoteSnapshot === widget.revisionBaseline)
		) {
			const commitRevision = await this._prepareLocalRevision(
				widget,
				response,
				{
					remoteSnapshot,
					...(record ? { draft: record } : {}),
				},
			);
			if (!slot.lifecycle.isCurrent(activeToken)) return;
			await withTransition(
				() => {
					commitRevision();
					marker =
						widget.target.querySelector<RevisionMarker>("[lp-edited-marker]") ??
						marker;
					this._hide(marker, widget);
				},
				{
					label: schemaChanged
						? "edit-reconcile:rebase-schema"
						: "edit-reconcile:rebase-values",
				},
			);
			if (!slot.lifecycle.isCurrent(activeToken)) return;
			if (record) {
				const rebased = await this.view.offlineQueue?.rebaseSubmit(
					record,
					widget,
					{ fingerprint, modified },
				);
				if (!slot.lifecycle.isCurrent(activeToken)) return;
				if (rebased) await this.view.offlineQueue?.replay();
			}
			return;
		}

		this._setConflict(
			marker,
			widget,
			{
				kind: queued ? "whole-review" : "reset",
				response,
				fingerprint,
				modified,
				record,
				remoteSnapshot,
				schemaChanged,
				autofillOnly: false,
				message: queued
					? "The saved form changed while this update was queued."
					: "This form changed elsewhere. Reset it to load the saved version.",
			},
			{ flash: true },
		);
	}

	async _commitRemoteRevision(
		marker: RevisionMarker,
		widget: FormWidget,
		response: FormRevisionResponse,
		slot: ProbeSlot,
		activeToken: QueryToken<unknown>,
		label: string,
	) {
		const commitRevision = await this._prepareRevision(widget, response);
		if (!slot.lifecycle.isCurrent(activeToken)) return;
		await withTransition(
			() => {
				commitRevision();
				this._hide(
					widget.target?.querySelector<RevisionMarker>("[lp-edited-marker]") ??
						marker,
					widget,
				);
			},
			{ label },
		);
	}

	async _installUninitialized(
		marker: RevisionMarker,
		response: FormRevisionResponse,
	) {
		const form = marker.closest<RevisionForm>("form[data-widget]");
		const name = form?.dataset.widget;
		const replacement =
			name && response.html
				? response.html.querySelector<HTMLElement>(`[data-widget='${name}']`)
				: null;
		if (!form || !replacement) return false;

		const visible = form.dataset.visible;
		const fresh = replacement.cloneNode(true) as HTMLElement;
		if (visible !== undefined) fresh.dataset.visible = visible;
		await withTransition(() => form.replaceWith(fresh));
		return true;
	}

	_sameProbeRevision(
		left: ProbedRevision | null,
		right: ProbedRevision | null,
	) {
		return Boolean(
			left &&
				right &&
				left.fingerprint === right.fingerprint &&
				left.modified === right.modified,
		);
	}

	probe(
		marker: RevisionMarker,
		fingerprint: string,
		modified: string | null = null,
	): Promise<void> {
		if (this._destroyed || this.view._destroyed) return Promise.resolve();
		const slot = this._slot(marker);
		const requested: ProbedRevision = { fingerprint, modified };
		if (slot.conflictPromise) {
			slot.pendingConflictProbe = requested;
			return slot.conflictPromise
				.catch(() => false)
				.then(() => {
					if (this._destroyed || this.view._destroyed) return;
					const pending = slot.pendingConflictProbe;
					if (!pending) return slot.probeRunner.active ?? undefined;
					slot.pendingConflictProbe = null;
					return this.probe(marker, pending.fingerprint, pending.modified);
				});
		}
		this._activeSlots.add(slot);
		return slot.probeRunner
			.run(requested)
			.then(() => undefined)
			.finally(() => {
				if (!slot.probeRunner.active && !slot.conflictPromise) {
					this._activeSlots.delete(slot);
				}
			});
	}

	async _runProbe(
		marker: RevisionMarker,
		fingerprint: string,
		modified: string | null = null,
	) {
		if (this._destroyed || this.view._destroyed) return;
		if (!marker?.isConnected && marker?.isConnected !== undefined) return;
		const slot = this._slot(marker);
		const route = marker.dataset.editedRoute;
		const token = slot.lifecycle.begin(route ?? null);
		if (!token) return;
		if (!route) {
			this.fallback(
				marker,
				new Error("Edited marker has no replacement route"),
			);
			return;
		}

		try {
			const response = await request.get<FormRevisionFields>(route, null, {
				acknowledgeEntities: false,
				replaceErrorPage: false,
				signal: token.signal,
			});
			if (!slot.lifecycle.isCurrent(token)) return;
			const form = marker.closest<RevisionForm>("form[data-widget]");
			const widget = form?._lp_widget;
			const completion = this.ownedDeferredCompletion(marker, widget);
			if (response?.unchanged) {
				// A conditional response does not dismiss a still-unresolved review.
				if (!this._conflictFor(marker, widget)?.response) {
					this._hide(marker, widget);
				}
				this.recordMarkerRevision(marker, { fingerprint, modified });
				this.forgetDeferredCompletion(completion);
				return;
			}
			if (!response?.ok) {
				this.fallback(marker, null, widget);
				this.forgetDeferredCompletion(completion);
				return;
			}

			if (!widget) {
				if (await this._installUninitialized(marker, response)) return;
				this.fallback(marker, new Error("Replacement response has no form"));
				return;
			}

			if (widget.revisionBaseline === null) widget.commitRevisionBaseline();
			await this._stageRevision(marker, widget, response, {
				fingerprint,
				modified,
				token,
			});
			if (!slot.lifecycle.isCurrent(token)) return;
			this.recordMarkerRevision(marker, { fingerprint, modified });
			this.forgetDeferredCompletion(completion);
		} catch (error) {
			if (slot.lifecycle.isCurrent(token)) this.fallback(marker, error);
		}
	}

	async stageConflict(
		widget: FormWidget,
		{ record, response }: FormRevisionConflict = {},
	) {
		const marker =
			widget?.target?.querySelector?.<RevisionMarker>("[lp-edited-marker]");
		if (!marker || !response || !this._isAlive(marker, widget)) return false;
		const revision = (response.entities || []).find(
			(entity) => entity.key === (record?.target_key ?? widget.key),
		);
		const slot = this._slot(marker);
		slot.widget = widget;
		this._activeSlots.add(slot);
		const reconcile = (async () => {
			if (slot.probeRunner.active) await slot.probeRunner.active;
			if (!this._isAlive(marker, widget)) return false;
			const token = slot.lifecycle.begin("conflict", {
				cancelTransport: false,
			});
			if (!token) return false;
			if (widget.revisionBaseline === null) widget.commitRevisionBaseline();
			await this._stageRevision(marker, widget, response, {
				fingerprint: revision?.fingerprint ?? null,
				modified: revision?.modified ?? null,
				record,
				token,
			});
			if (!this._isAlive(marker, widget) || !slot.lifecycle.isCurrent(token))
				return false;
			delete widget._offlineConflict;
			return true;
		})();
		slot.conflictPromise = reconcile;
		try {
			return await reconcile;
		} catch (error) {
			if (this._isAlive(marker, widget)) this.fallback(marker, error, widget);
			return false;
		} finally {
			if (slot.conflictPromise === reconcile) {
				slot.conflictPromise = null;
			}
			if (!slot.probeRunner.active && !slot.conflictPromise) {
				this._activeSlots.delete(slot);
			}
		}
	}

	async openConflictReview(
		widget: FormWidget,
		{ blockedAction = null }: FormRevisionReviewOptions = {},
	) {
		const marker =
			widget?.target?.querySelector?.<RevisionMarker>("[lp-edited-marker]");
		if (!marker || !this._isAlive(marker, widget)) return false;
		this._slot(marker).widget = widget;
		const conflict = this._conflictFor(marker, widget);
		if (!conflict || !["review", "whole-review"].includes(conflict.kind)) {
			return false;
		}
		const button = marker.querySelector<HTMLButtonElement>(
			"[data-role='edited-reset']",
		);
		if (!button || button.disabled) return false;
		await this._activateAction(marker, button, {
			refresh: true,
			blockedAction,
		});
		return true;
	}

	async resolveRevision(marker: RevisionMarker, choice: FormRevisionChoice) {
		if (!this._isAlive(marker)) return false;
		const slot = this._slot(marker);
		if (slot.resolvePromise) return false;
		const widget = this._widgetFor(marker);
		const conflict = this._conflictFor(marker, widget);
		if (!widget || !conflict?.response) {
			this.fallback(marker, null, widget);
			return false;
		}
		if (!this._isAlive(marker, widget)) return false;

		const resolveTask = this._runResolveRevision(
			marker,
			widget,
			conflict,
			choice,
		);
		slot.resolvePromise = resolveTask;
		try {
			return await resolveTask;
		} finally {
			if (slot.resolvePromise === resolveTask) {
				slot.resolvePromise = null;
			}
		}
	}

	private async _runResolveRevision(
		marker: RevisionMarker,
		widget: FormWidget,
		conflict: RemoteConflictSlice,
		choice: FormRevisionChoice,
	) {
		const response = conflict.response;
		if (!response) return false;
		const record = conflict.record as QueuedRevision | null;
		const conflictIsCurrent = () =>
			this._isAlive(marker, widget) &&
			this._conflictFor(marker, widget) === conflict;

		const fieldChoice = choice && typeof choice === "object" ? choice : null;
		const fieldSelection = fieldChoice ? (fieldChoice.selections ?? {}) : null;
		const localSelected = fieldSelection
			? Object.values(fieldSelection).some((source) => source !== "server") ||
				(!!fieldChoice?.selectedSubmission && !record)
			: choice === "local";

		if (!localSelected) {
			if (record) {
				await this.view.offlineQueue?.cancel(record.id);
				if (!conflictIsCurrent()) return false;
			}
			const commitRevision = await this._prepareRevision(widget, response);
			if (!conflictIsCurrent()) return false;
			let committed = false;
			await withTransition(
				() => {
					if (!conflictIsCurrent()) return;
					commitRevision();
					committed = true;
				},
				{
					label: "edit-reconcile:resolve-server",
				},
			);
			if (!committed) return false;
		} else {
			let selectedSubmission = fieldChoice?.selectedSubmission;
			if (fieldSelection && selectedSubmission === undefined) {
				selectedSubmission = structuredClone(response.submission ?? {});
				const localSubmission = fieldChoice?.localResponse?.submission ?? {};
				for (const [id, source] of Object.entries(fieldSelection)) {
					if (source !== "local") continue;
					if (Object.hasOwn(localSubmission, id)) {
						selectedSubmission[id] = structuredClone(localSubmission[id]);
					} else {
						delete selectedSubmission[id];
					}
				}
			}
			const commitRevision = await this._prepareLocalRevision(
				widget,
				response,
				{
					remoteSnapshot: conflict.remoteSnapshot,
					markUnsaved: !record,
					selectedSubmission,
					...(record ? { draft: record } : {}),
				},
			);
			if (!conflictIsCurrent()) return false;
			let committed = false;
			await withTransition(
				() => {
					if (!conflictIsCurrent()) return;
					commitRevision();
					committed = true;
				},
				{
					label: "edit-reconcile:resolve-local",
				},
			);
			if (!committed) return false;
			if (record) {
				const resolvedMarker =
					widget.target?.querySelector<RevisionMarker>("[lp-edited-marker]") ??
					marker;
				if (!this._isAlive(resolvedMarker, widget)) return false;
				this._hide(resolvedMarker, widget);
				const rebased = await this.view.offlineQueue?.rebaseSubmit(
					record,
					widget,
					{
						fingerprint: conflict.fingerprint,
						modified: conflict.modified,
					},
				);
				if (!this._isAlive(resolvedMarker, widget)) return false;
				if (rebased) await this.view.offlineQueue?.replay();
			}
		}

		const currentMarker =
			widget.target?.querySelector<RevisionMarker>("[lp-edited-marker]") ??
			marker;
		if (!this._isAlive(currentMarker, widget)) return false;
		if (!record && response.form_state?.reviews?.length) {
			const syncState = getFormSyncState(widget);
			widget._reviewedOperations ??= syncState.reviewedOperations;
			widget._usedAutofillOperations ??= syncState.usedAutofillOperations;
			for (const review of response.form_state.reviews) {
				syncState.reviewedOperations.add(review.operation);
				widget._reviewedOperations.add(review.operation);
			}
			for (const source of Object.values(fieldSelection ?? {})) {
				if (source.startsWith("ai:")) {
					const operation = source.slice(3);
					syncState.usedAutofillOperations.add(operation);
					widget._usedAutofillOperations.add(operation);
				}
			}
			widget.markUnsavedState?.();
		}
		if (!localSelected || !record) {
			this._hide(currentMarker, widget);
		}
		return true;
	}

	async handleClick(event: MouseEvent) {
		const button = (
			event.target as Element | null
		)?.closest?.<HTMLButtonElement>("[data-role='edited-reset']");
		if (!button) return;
		const marker = button.closest<RevisionMarker>("[lp-edited-marker]");
		if (!marker) return;
		await this._activateAction(marker, button);
	}

	async _activateAction(
		marker: RevisionMarker,
		button: HTMLButtonElement,
		{
			refresh = false,
			blockedAction = null,
		}: FormRevisionReviewOptions & { refresh?: boolean } = {},
	) {
		if (!marker || !this._isAlive(marker) || button.isConnected === false)
			return;
		const slot = this._slot(marker);
		const widget = this._widgetFor(marker);
		if (!this._isAlive(marker, widget)) return;
		const initialConflict = this._conflictFor(marker, widget);

		if (initialConflict?.kind === "reload") {
			window.location.reload();
			return;
		}
		if (button.disabled || slot.actionToken) return;

		const actionToken = Symbol("edit-reconcile:activate-action");
		slot.actionToken = actionToken;
		const isActionCurrent = (activeWidget = widget) =>
			this._isAlive(marker, activeWidget) &&
			isConnected(button) &&
			slot.actionToken === actionToken;

		const syncState = widget ? getFormSyncState(widget) : null;
		const reviewPending =
			initialConflict !== null
				? ["review", "whole-review"].includes(initialConflict.kind)
				: Boolean(widget?.target?.dataset?.formState);

		const originalLabel = button.textContent;
		if (syncState && reviewPending) {
			syncState.ui.openingReview = true;
			const rendered = renderBanner(widget, null, { flash: false });
			if (!rendered) {
				paintBanner(widget?.target, marker, deriveBanner(syncState));
			}
		} else {
			button.disabled = true;
			if (reviewPending) {
				button.textContent = "Opening review…";
				button.setAttribute?.("aria-busy", "true");
			}
		}

		try {
			await slot.probeRunner.active;
			if (!isActionCurrent()) return;
			await slot.conflictPromise;
			const activeWidget = widget ?? this._widgetFor(marker);
			if (!isActionCurrent(activeWidget)) return;
			let conflict = this._conflictFor(marker, activeWidget);
			if (
				(refresh || activeWidget?.target?.dataset?.formState) &&
				!conflict?.record
			) {
				// Completion can arrive before the revision probe finishes. Refresh on
				// opening, including cold loads with no staged response yet.
				const route = marker.dataset.editedRoute;
				const response = route
					? await request.get<FormRevisionFields>(route, null, {
							acknowledgeEntities: false,
							replaceErrorPage: false,
						})
					: null;
				if (!isActionCurrent(activeWidget)) return;
				if (
					slot.conflictPromise ||
					this._conflictFor(marker, activeWidget) !== conflict
				)
					return;
				if (!response?.ok)
					throw new Error(
						"Could not load the latest form values. Please try Review again.",
					);
				if (!response.unchanged) {
					if (!activeWidget) {
						this.fallback(marker);
						return;
					}
					const token = slot.lifecycle.begin("refresh", {
						cancelTransport: false,
					});
					if (!token) return;
					await this._stageRevision(marker, activeWidget, response, { token });
					if (
						!isActionCurrent(activeWidget) ||
						!slot.lifecycle.isCurrent(token)
					)
						return;
				}
				conflict = this._conflictFor(marker, activeWidget);
			}
			if (!conflict?.response && marker.dataset.visible === "false") return;
			if (!activeWidget || !conflict?.response) {
				this.fallback(marker, null, activeWidget);
				return;
			}
			const resolvedConflict = conflict;
			if (!isActionCurrent(activeWidget)) return;
			if (resolvedConflict.kind === "review") {
				const modal = new FormRevisionModal(
					this,
					marker,
					activeWidget,
					this._state(marker),
					{ blockedAction },
				);
				const shown = await modal.init();
				if (
					!isActionCurrent(activeWidget) ||
					this._conflictFor(marker, activeWidget) !== resolvedConflict
				)
					return;
				if (!shown && resolvedConflict.record) {
					await new WholeFormRevisionModal(this, marker, activeWidget).init();
				} else if (!shown) {
					this._setAction(
						marker,
						"reset",
						"This form changed elsewhere. Reset it to load the saved version.",
					);
				}
			} else if (resolvedConflict.kind === "whole-review") {
				await new WholeFormRevisionModal(this, marker, activeWidget).init();
			} else {
				await this.resolveRevision(marker, "server");
			}
		} catch (error) {
			const activeWidget = widget ?? this._widgetFor(marker);
			if (
				this._isAlive(marker, activeWidget) &&
				slot.actionToken === actionToken
			) {
				this.fallback(
					activeWidget?.target?.querySelector<RevisionMarker>(
						"[lp-edited-marker]",
					) ?? marker,
					error,
					activeWidget,
				);
			}
		} finally {
			if (slot.actionToken === actionToken) {
				slot.actionToken = null;
				if (syncState && reviewPending) {
					syncState.ui.openingReview = false;
					if (this._isAlive(marker, widget)) {
						const rendered = renderBanner(widget, null, { flash: false });
						if (!rendered) {
							paintBanner(widget?.target, marker, deriveBanner(syncState));
						}
					}
				} else if (this._isAlive(marker, widget) && isConnected(button)) {
					if (reviewPending) {
						button.removeAttribute?.("aria-busy");
						const mode = this._conflictFor(marker, widget)?.kind;
						button.textContent = mode ? ACTION_LABELS[mode] : originalLabel;
					}
					button.disabled = false;
				}
			}
		}
	}
}
