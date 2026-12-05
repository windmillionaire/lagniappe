import { type ReviewBarWidget, renderBanner } from "../forms/reviewBar.ts";
import { getFormSyncState } from "../forms/syncState.ts";
import type { DeferredOperationStatus } from "../types/api.d.ts";
import type { FormReviewOperation, FormReviewState } from "../types/forms.d.ts";
import { captureError } from "./errors.ts";
import { createIcon } from "./icons.ts";
import type { PollingCoordinator } from "./polling.ts";
import { withTransition } from "./transitions.ts";

type RevisionInput = number | string | null | undefined;
interface DeferredOperationWidget extends ReviewBarWidget {
	visible?: boolean;
	isVisibleInTree?(): boolean;
	component?:
		| (NonNullable<ReviewBarWidget["component"]> & {
				active?: unknown;
				isVisibleInTree?(): boolean;
		  })
		| null;
}

export interface DeferredOperationNode extends HTMLElement {
	_lp_widget?: DeferredOperationWidget;
}

export interface DeferredOperationAdapter {
	/** Return false to skip tracking this node during scan(). */
	shouldScan?(
		node: DeferredOperationNode,
		status: FormReviewOperation | null,
		root: Document | DeferredOperationNode,
	): boolean;
	/** Decorate a pending node when tracking begins. Return true if handled. */
	decorate?(node: DeferredOperationNode, key: string): boolean;
	/** Render operation progress/terminal status onto a node. Return true if handled. */
	render?(
		node: DeferredOperationNode,
		status: FormReviewOperation,
		elapsedSeconds: number,
	): boolean;
	/** Render poll-delay status onto a node. Return true if handled. */
	renderDelay?(node: DeferredOperationNode, key: string): boolean;
	/** Return false to keep polling if terminal reconciliation hasn't landed yet. */
	isReconciled?(key: string, status: DeferredOperationStatus): boolean;
}

interface DeferredCompletion {
	type: "deferred-complete";
	key: string | null;
	source_widget: string | null;
	destination: string | null;
	deferred_revision: string;
}

interface EditWatcher {
	expectDeferredCompletion?: (key: string | null, operation: string) => void;
}

interface DeferredOperationView {
	elt?: HTMLElement | null;
	PollingCoordinator?: Pick<
		PollingCoordinator,
		"subscribe" | "trigger" | "reschedule" | "blur"
	> | null;
	hidden?: boolean;
	blurred?: boolean;
	blurredAt?: number | null;
	EditWatcher?: EditWatcher | null;
	ensureEditWatcher?: () => Promise<EditWatcher | null | undefined>;
	reconcileChange?: (change: DeferredCompletion) => unknown;
}

interface TrackOptions {
	revision?: RevisionInput;
	node?: DeferredOperationNode | null;
	immediate?: boolean;
	status?: FormReviewOperation | null;
}

type TrackedOperation = { revision: number | string } & (
	| { status: FormReviewOperation; receivedAt: number }
	| { status?: undefined; receivedAt?: undefined }
);

function operationRevision<T extends RevisionInput>(value: T): T | number {
	if (typeof value === "number") return value;
	if (typeof value === "string" && /^(0|[1-9][0-9]*)$/.test(value)) {
		return Number(value);
	}
	return value;
}

function isInteger(value: unknown): value is number {
	return Number.isInteger(value);
}

function elapsedLabel(value: unknown) {
	const seconds = Math.max(Number(value) || 0, 0);
	if (seconds < 10) return "just now";
	if (seconds < 60) return `${Math.floor(seconds)} seconds`;
	const minutes = Math.floor(seconds / 60);
	if (minutes < 60) return `${minutes} min`;
	const hours = Math.floor(minutes / 60);
	return `${hours} hr ${minutes % 60} min`;
}

function operationNodes(key: string) {
	return Array.from(
		document.querySelectorAll<DeferredOperationNode>("[data-operation]"),
	).filter(
		(node) =>
			node.dataset.operation === key &&
			node.dataset.role !== "document-ai-status",
	);
}

function isWidgetVisible(
	widget: DeferredOperationWidget | null | undefined,
): widget is DeferredOperationWidget {
	if (!widget) return false;
	if (typeof widget.isVisibleInTree === "function") {
		return widget.isVisibleInTree();
	}
	if (widget.visible !== true) return false;
	const component = widget.component;
	if (typeof component?.isVisibleInTree === "function") {
		return component.isVisibleInTree();
	}
	return true;
}

function operationNodeVisible(node: DeferredOperationNode) {
	if (!node || node.isConnected === false) return false;
	const widget = node._lp_widget;
	if (widget && !isWidgetVisible(widget)) return false;
	const component = (
		node.closest?.("[lp-component]") as
			| (HTMLElement & { _lp_component?: { isVisibleInTree?(): boolean } })
			| null
	)?._lp_component;
	if (
		typeof component?.isVisibleInTree === "function" &&
		!component.isVisibleInTree()
	) {
		return false;
	}
	if (node.closest?.("[hidden], .hidden, [data-visible='false']")) return false;
	const rects = node.getClientRects?.();
	return rects ? rects.length > 0 : true;
}

function parseFormStateOperation(
	node: DeferredOperationNode,
): FormReviewOperation | null {
	const raw = node.dataset.formState;
	if (!raw) return null;
	try {
		const parsed = JSON.parse(raw) as FormReviewState | null;
		return parsed && typeof parsed === "object"
			? (parsed.operation ?? null)
			: null;
	} catch {
		return null;
	}
}

function completedAutofillInMarkup(
	node: DeferredOperationNode,
	status: FormReviewOperation | null,
) {
	if (
		node.dataset.widget !== "TaskForm" ||
		!node.dataset.formState ||
		status?.type !== "autofill" ||
		!status.terminal
	)
		return false;
	try {
		const state: FormReviewState = JSON.parse(node.dataset.formState);
		return (
			state.operation?.key === status.key &&
			state.operation?.revision === status.revision &&
			(status.status !== "succeeded" ||
				state.reviews?.some((review) => review.operation === status.key))
		);
	} catch {
		return false;
	}
}

const defaultAdapters = new Map<string, DeferredOperationAdapter>();

/**
 * Register a default deferred-operation adapter picked up by every new
 * DeferredOperationManager instance. Returns an unregister callback.
 */
export function registerDeferredOperationAdapter(
	name: string,
	adapter: DeferredOperationAdapter,
): () => void {
	defaultAdapters.set(name, adapter);
	return () => {
		if (defaultAdapters.get(name) === adapter) {
			defaultAdapters.delete(name);
		}
	};
}

export const FORM_REVIEW_ADAPTER: DeferredOperationAdapter = {
	shouldScan(node, status, root) {
		// Task forms in the page's initial HTML are cold until opened. Their
		// operation state is already rendered, and opening the form scans it.
		if (
			root === document &&
			node.dataset.widget === "TaskForm" &&
			!isWidgetVisible(node._lp_widget)
		) {
			return false;
		}
		// A completed autofill and its review already came in this form's HTML.
		// Re-polling it would initialize closed task forms and refresh every
		// collection without adding any state the reader needs.
		if (completedAutofillInMarkup(node, status)) {
			return false;
		}
		return true;
	},

	decorate(node, key) {
		const hasMarker = Boolean(node.querySelector?.("[lp-edited-marker]"));
		if (hasMarker && (node._lp_widget || node.dataset.formState)) {
			if (node._lp_widget) {
				const syncState = getFormSyncState(node._lp_widget);
				if (!syncState.operation || syncState.operation.key !== key) {
					const isFormChange =
						node.dataset.operationScope === "form-change" ||
						node.dataset.deferredLock === "form";
					const seeded: FormReviewOperation = {
						key,
						revision: operationRevision(node.dataset.operationRevision),
						type: isFormChange ? "form-change" : "autofill",
						scope: node.dataset.operationScope || null,
						blocks_edit: isFormChange,
						phase_label:
							node.dataset.operationPhaseLabel ||
							(isFormChange ? "Schema migration in progress" : "Queued"),
						status: node.dataset.operationStatus || "queued",
						elapsed_seconds: Number(node.dataset.operationElapsed) || 0,
						terminal: node.dataset.operationTerminal === "true",
					};
					syncState.operation = seeded;
					syncState.reviewState.operation = seeded;
				}
				renderBanner(node._lp_widget, null, {
					target: node._lp_widget.target ?? node,
				});
			}
			return true;
		}
		if (
			node.dataset.formState &&
			node.dataset.operationScope !== "form-change"
		) {
			if (node._lp_widget) renderBanner(node._lp_widget);
			return true;
		}
		const formLocked = node.dataset.deferredLock === "form";
		const autofill = node.querySelector("[data-role='autofill']");
		const submitGroup = node.querySelector("[data-role='submit-group']");
		const autofillSubmitGroup = node.querySelector(
			"[data-role='autofill-submit-group']",
		);
		const autofillTarget = (autofill && submitGroup) || autofillSubmitGroup;
		const isFormChange = node.dataset.operationScope === "form-change";
		if (!formLocked && !autofillTarget && !isFormChange) return false;
		if (formLocked) {
			node.setAttribute("aria-busy", "true");
			for (const control of node.querySelectorAll<
				| HTMLInputElement
				| HTMLTextAreaElement
				| HTMLSelectElement
				| HTMLButtonElement
			>("input, textarea, select, button")) {
				control.disabled = true;
			}
		}
		if (node.querySelector("[data-role='deferred-phase']")) return true;
		const progress = document.createElement("p");
		progress.dataset.role = "deferred-progress";
		progress.className = autofillTarget
			? "flex min-h-10 items-center justify-center gap-2 rounded-md bg-kind-default px-4 py-2 text-sm font-semibold text-white shadow-sm"
			: "mt-2 text-sm text-base-medium";
		progress.setAttribute("aria-live", "polite");
		const phase = document.createElement("span");
		phase.dataset.role = "deferred-phase";
		phase.textContent =
			node.dataset.operationPhaseLabel ||
			(isFormChange
				? "Schema migration in progress"
				: autofillTarget
					? "Autofill queued"
					: "Waiting to start");
		const separator = document.createElement("span");
		separator.setAttribute("aria-hidden", "true");
		separator.textContent = " · ";
		const elapsed = document.createElement("span");
		elapsed.dataset.role = "deferred-elapsed";
		elapsed.textContent = "just now";
		if (autofillTarget) {
			const icon = createIcon("spinner");
			icon.setAttribute("aria-hidden", "true");
			progress.append(icon, phase, separator, elapsed);
			autofillTarget.replaceWith(progress);
			if (autofill && autofill !== autofillTarget) autofill.remove();
		} else {
			progress.append(phase, separator, elapsed);
			node.append(progress);
		}
		return true;
	},

	render(node, status, elapsedSeconds) {
		const widget = node._lp_widget;
		if (!widget) return false;
		const target = widget.target ?? node;
		if (!target.querySelector?.("[lp-edited-marker]")) {
			return false;
		}
		const isFormChange =
			status.type === "form-change" ||
			status.scope === "form-change" ||
			status.blocks_edit === true ||
			(status.type !== "autofill" &&
				(node.dataset.operationScope === "form-change" ||
					node.dataset.deferredLock === "form"));
		renderBanner(
			widget,
			{
				...status,
				type: status.type || (isFormChange ? "form-change" : undefined),
				scope: status.scope ?? (node.dataset.operationScope || null),
				blocks_edit: status.blocks_edit ?? isFormChange,
				elapsed_seconds: elapsedSeconds,
			},
			{ target },
		);
		return true;
	},

	renderDelay(node) {
		const widget = node._lp_widget;
		const target = widget?.target ?? node;
		if (!widget || !target.querySelector?.("[lp-edited-marker]")) {
			return false;
		}
		const syncState = getFormSyncState(widget);
		syncState.ui.pollDelayed = true;
		renderBanner(widget, null, { target });
		return true;
	},

	isReconciled(key, status) {
		if (status.type !== "autofill" || status.status !== "succeeded") {
			return true;
		}
		// reconcileChange now awaits watcher.invalidate(formKeys) directly (no
		// polling deadlock); this hook remains a lightweight eventual-consistency
		// guard if a visible form's review still has not arrived.
		return !operationNodes(key).some((node) => {
			const widget = node._lp_widget;
			if (!isWidgetVisible(widget) || widget.component?.active !== widget) {
				return false;
			}
			const syncState = getFormSyncState(widget);
			return (
				!syncState.reviewedOperations.has(key) &&
				!widget._reviewedOperations?.has(key) &&
				!syncState.reviewState.stale_autofill &&
				!widget.reviewState?.stale_autofill &&
				!syncState.reviewState.reviews?.some(
					(review) => review.operation === key,
				) &&
				!widget.reviewState?.reviews?.some((review) => review.operation === key)
			);
		});
	},
};

/**
 * Reconcile every visible deferred operation through the shared poll contract.
 *
 */
export class DeferredOperationManager {
	declare readonly view: DeferredOperationView;
	declare readonly operations: Map<string, TrackedOperation>;
	declare destroyed: boolean;
	declare readonly ignored: Set<string>;
	declare readonly unsubscribers: Map<string, () => void>;
	declare readonly adapters: Map<string, DeferredOperationAdapter>;

	constructor(view: DeferredOperationView) {
		this.view = view;
		this.operations = new Map();
		this.destroyed = false;
		this.ignored = new Set();
		this.unsubscribers = new Map();
		this.adapters = new Map([
			["form-review", FORM_REVIEW_ADAPTER],
			...defaultAdapters,
		]);
	}

	registerAdapter(name: string, adapter: DeferredOperationAdapter): () => void {
		this.adapters.set(name, adapter);
		return () => {
			if (this.adapters.get(name) === adapter) {
				this.adapters.delete(name);
			}
		};
	}

	init() {
		this.scan();
		return this;
	}

	scan(root: Document | DeferredOperationNode = document) {
		const nodes = Array.from(
			root.querySelectorAll?.<DeferredOperationNode>("[data-operation]") || [],
		);
		if ("matches" in root && root.matches?.("[data-operation]"))
			nodes.unshift(root);
		const terminalKeys = new Set<string>();
		const scannedKeys = new Set<string>();
		for (const node of nodes) {
			if (node.dataset.role === "document-ai-status") continue;
			const key = node.dataset.operation;
			if (!key) continue;
			const revision = operationRevision(node.dataset.operationRevision);
			const parsedFormStateOp = parseFormStateOperation(node);
			const formStateOp =
				parsedFormStateOp?.key === key ? parsedFormStateOp : null;
			const liveStatus: FormReviewOperation | null = node.dataset
				.operationStatus
				? {
						key,
						...(revision !== undefined ? { revision } : {}),
						status: node.dataset.operationStatus,
						phase: node.dataset.operationPhase || "unknown",
						phase_label: node.dataset.operationPhaseLabel || "Working",
						elapsed_seconds: Number(node.dataset.operationElapsed) || 0,
						recovering: node.dataset.operationRecovering === "true",
						terminal: node.dataset.operationTerminal === "true",
						...(node.dataset.operationError
							? { error: node.dataset.operationError }
							: {}),
					}
				: null;
			const formStateRevision = formStateOp
				? operationRevision(formStateOp.revision)
				: undefined;
			let status: FormReviewOperation | null = null;
			if (liveStatus) {
				if (formStateOp) {
					if (
						isInteger(formStateRevision) &&
						(!isInteger(revision) || formStateRevision > revision)
					) {
						status = formStateOp;
					} else {
						status = { ...formStateOp, ...liveStatus };
						if (!node.dataset.operationError) delete status.error;
					}
				} else {
					status = liveStatus;
				}
			} else if (formStateOp) {
				status = formStateOp;
			}
			if (!this._shouldScan(node, status, root)) continue;
			const tracked = this.track(key, {
				revision: status?.revision ?? revision,
				node,
				immediate: false,
				status,
			});
			if (tracked) {
				scannedKeys.add(key);
				if (status?.terminal) terminalKeys.add(status.key);
			}
		}
		// Finish reading every marker before painting: sibling fragments can have
		// different revisions, and the newest status must reach all of them.
		this._refreshCachedStatuses(scannedKeys);
		// HTML contains presentation state, not the complete destination contract.
		// Ask for the authoritative terminal payload before retiring the job.
		if (terminalKeys.size) {
			this.view.PollingCoordinator?.trigger(
				Array.from(terminalKeys, (key) => `operation:${key}`),
			);
		}
	}

	resumeTaskForm(node: DeferredOperationNode | null | undefined) {
		if (node?.dataset.widget !== "TaskForm") return;
		this.scan(node);
		const key = node.dataset.operation;
		if (
			key &&
			this.operations.has(key) &&
			node.dataset.operationTerminal !== "true"
		) {
			this.view.PollingCoordinator?.trigger(`operation:${key}`);
		}
	}

	suspendTaskForm(node: DeferredOperationNode | null | undefined) {
		if (node?.dataset.widget !== "TaskForm") return;
		const key = node.dataset.operation;
		if (
			!key ||
			operationNodes(key).some(
				(other) => other !== node && isWidgetVisible(other._lp_widget),
			)
		)
			return;
		this.operations.delete(key);
		this.unsubscribers.get(key)?.();
		this.unsubscribers.delete(key);
	}

	track(
		key: string,
		{
			revision = 0,
			node = null,
			immediate = true,
			status = null,
		}: TrackOptions = {},
	) {
		if (this.destroyed || !key || this.ignored.has(key)) return false;
		const decorationNode =
			node?.dataset?.deferredStatus === "false" ? null : node;
		const previous = decorationNode?.dataset?.operation;
		if (
			previous &&
			previous !== key &&
			!operationNodes(previous).some((node) => node !== decorationNode)
		) {
			this.operations.delete(previous);
			this.unsubscribers.get(previous)?.();
			this.unsubscribers.delete(previous);
			this._ignore(previous);
		}
		if (decorationNode) decorationNode.dataset.operation = key;
		if (
			decorationNode &&
			decorationNode.dataset.pending !== "false" &&
			!status?.terminal
		) {
			void withTransition(() => this.decorate(decorationNode, key), {
				label: "deferred-operation:decorate",
			});
		}
		const current = this.operations.get(key);
		const incomingRevision = operationRevision(
			revision ?? current?.revision ?? 0,
		);
		const resolvedRevision = isInteger(incomingRevision)
			? Math.max(
					isInteger(current?.revision) ? current.revision : 0,
					incomingRevision,
				)
			: incomingRevision;
		const latest =
			status && (!current?.status || incomingRevision > current.revision)
				? { status: { ...status }, receivedAt: Date.now() }
				: current;
		this.operations.set(key, { ...latest, revision: resolvedRevision });
		const polling = this.view.PollingCoordinator;
		if (this.view.hidden && this.view.blurred) {
			polling?.blur(this.view.blurredAt ?? Date.now());
		}
		let subscribed = false;
		if (!this.unsubscribers.has(key)) {
			const unsubscribe = polling?.subscribe(
				{
					id: `operation:${key}`,
					type: "operation",
					key,
					// A terminal HTML seed is not an acknowledgement of destination
					// reconciliation. Keep its cursor behind until receive succeeds.
					revision: status?.terminal
						? Math.max(Number(resolvedRevision) - 1, 0)
						: typeof resolvedRevision === "number"
							? resolvedRevision
							: NaN,
				},
				{
					mode: "periodic",
					initial: "scheduled",
					whileBlurred: () => this.visible(key),
					onResult: async (result) => {
						if (result.status === "changed" && result.payload) {
							return await this.receive(result.payload);
						} else if (
							result.status === "error" ||
							result.status === "unavailable"
						) {
							this._renderStatusDelay([key]);
						} else {
							this._refreshCachedStatuses([key]);
						}
					},
				},
			);
			if (unsubscribe) {
				this.unsubscribers.set(key, unsubscribe);
				subscribed = true;
			}
		}
		if (immediate && subscribed) {
			polling?.trigger(`operation:${key}`);
		}
		if (!subscribed) polling?.reschedule?.();
		return true;
	}

	visible(key: string) {
		return (
			this.operations.has(key) && operationNodes(key).some(operationNodeVisible)
		);
	}

	decorate(node: DeferredOperationNode, key: string) {
		if (!node || !key) return;
		node.dataset.operation = key;
		for (const adapter of this.adapters.values()) {
			if (adapter.decorate?.(node, key) === true) return;
		}
		if (node.querySelector("[data-role='deferred-phase']")) return;
		const progress = document.createElement("p");
		progress.dataset.role = "deferred-progress";
		progress.className = "mt-2 text-sm text-base-medium";
		progress.setAttribute("aria-live", "polite");
		const phase = document.createElement("span");
		phase.dataset.role = "deferred-phase";
		phase.textContent = node.dataset.operationPhaseLabel || "Waiting to start";
		const separator = document.createElement("span");
		separator.setAttribute("aria-hidden", "true");
		separator.textContent = " · ";
		const elapsed = document.createElement("span");
		elapsed.dataset.role = "deferred-elapsed";
		elapsed.textContent = "just now";
		progress.append(phase, separator, elapsed);
		node.append(progress);
	}

	nudge(key: string | null | undefined, revision: RevisionInput = null) {
		const current = key ? this.operations.get(key) : null;
		const incomingRevision =
			revision === null || revision === undefined
				? revision
				: operationRevision(revision);
		if (
			current &&
			isInteger(incomingRevision) &&
			isInteger(current.revision) &&
			incomingRevision < current.revision
		)
			return false;
		if (key && !this.track(key, { revision: incomingRevision })) return false;
		this.view.PollingCoordinator?.trigger(key ? `operation:${key}` : null);
		return true;
	}

	async poll() {
		return this.view.PollingCoordinator?.trigger(
			Array.from(this.operations.keys(), (key) => `operation:${key}`),
		);
	}

	async receive(status: DeferredOperationStatus | null | undefined) {
		if (this.destroyed || !status?.key || !this.operations.has(status.key))
			return false;
		const current = this.operations.get(status.key);
		const revision = operationRevision(status.revision);
		if (!isInteger(revision) || revision < 0) {
			captureError(
				new TypeError("Invalid deferred operation revision."),
				this.view.elt,
				{
					context: "polling-operation-payload",
				},
			);
			return false;
		}
		const previousRevision = current?.revision;
		if (!isInteger(previousRevision) || previousRevision < 0) return false;
		if (revision < previousRevision) return false;
		this.operations.set(status.key, {
			revision,
			status: { ...status },
			receivedAt: Date.now(),
		});
		this._render(status);

		window.dispatchEvent(
			new CustomEvent("deferred-operation", { detail: { ...status } }),
		);
		if (status.terminal) {
			let reconciled = true;
			try {
				const editWatcher =
					this.view.EditWatcher || (await this.view.ensureEditWatcher?.());
				editWatcher?.expectDeferredCompletion?.(status.entity_key, status.key);
				await this.view.reconcileChange?.({
					type: "deferred-complete",
					key: status.entity_key,
					source_widget: status.source_widget,
					destination: status.destination,
					deferred_revision: `${status.key}:${revision}`,
				});
				reconciled = this._isReconciled(status.key, status);
			} catch {
				reconciled = false;
			}
			if (reconciled) {
				this.operations.delete(status.key);
				this.unsubscribers.get(status.key)?.();
				this.unsubscribers.delete(status.key);
				this._ignore(status.key);
			} else {
				this._renderStatusDelay([status.key]);
			}
			return reconciled;
		}
		return true;
	}

	_shouldScan(
		node: DeferredOperationNode,
		status: FormReviewOperation | null,
		root: Document | DeferredOperationNode,
	): boolean {
		for (const adapter of this.adapters.values()) {
			if (adapter.shouldScan?.(node, status, root) === false) {
				return false;
			}
		}
		return true;
	}

	_isReconciled(key: string, status: DeferredOperationStatus): boolean {
		for (const adapter of this.adapters.values()) {
			if (adapter.isReconciled?.(key, status) === false) {
				return false;
			}
		}
		return true;
	}

	_render(
		status: FormReviewOperation,
		elapsedSeconds: number = status.elapsed_seconds ?? 0,
	) {
		for (const node of operationNodes(status.key)) {
			node.dataset.operationRevision = String(status.revision);
			node.dataset.operationStatus = status.status || "unknown";
			node.dataset.operationPhase = status.phase || "unknown";
			node.dataset.operationPhaseLabel = status.phase_label || "Working";
			node.dataset.operationElapsed = String(elapsedSeconds || 0);
			node.dataset.operationRecovering = status.recovering ? "true" : "false";
			if (status.error) node.dataset.operationError = status.error;
			else delete node.dataset.operationError;
			node.dataset.operationTerminal = status.terminal ? "true" : "false";

			let handled = false;
			for (const adapter of this.adapters.values()) {
				if (adapter.render?.(node, status, elapsedSeconds) === true) {
					handled = true;
					break;
				}
			}
			if (handled) continue;

			const phase = node.querySelector("[data-role='deferred-phase']");
			if (phase) {
				phase.textContent = status.error
					? `${status.phase_label}: ${status.error}`
					: status.recovering
						? `${status.phase_label}. Taking longer than expected.`
						: (status.phase_label ?? null);
			}
			const elapsed = node.querySelector("[data-role='deferred-elapsed']");
			if (elapsed) elapsed.textContent = elapsedLabel(elapsedSeconds);
		}
	}

	_refreshCachedStatuses(
		keys: Iterable<string> = Array.from(this.operations.keys()),
	) {
		for (const key of keys) {
			const operation = this.operations.get(key);
			if (!operation?.status) continue;
			const elapsed =
				(Number(operation.status.elapsed_seconds) || 0) +
				Math.max(Math.floor((Date.now() - operation.receivedAt) / 1000), 0);
			this._render(operation.status, elapsed);
		}
	}

	_renderStatusDelay(
		keys: Iterable<string> = Array.from(this.operations.keys()),
	) {
		for (const key of keys) {
			for (const node of operationNodes(key)) {
				let handled = false;
				for (const adapter of this.adapters.values()) {
					if (adapter.renderDelay?.(node, key) === true) {
						handled = true;
						break;
					}
				}
				if (handled) continue;
				const phase = node.querySelector("[data-role='deferred-phase']");
				if (phase) phase.textContent = "Status check delayed. Retrying.";
			}
		}
	}

	_ignore(key: string) {
		if (!key) return;
		this.ignored.add(key);
		if (this.ignored.size > 100) {
			const oldest = this.ignored.values().next();
			if (!oldest.done) this.ignored.delete(oldest.value);
		}
	}

	destroy() {
		this.destroyed = true;
		for (const unsubscribe of this.unsubscribers.values()) unsubscribe();
		this.unsubscribers.clear();
		this.operations.clear();
		this.ignored.clear();
	}
}
