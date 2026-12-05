import type { OfflineMutationRecord } from "../shared/offlineQueue.ts";
import type {
	FormMigrationNotice,
	FormReviewOperation,
	FormReviewState,
	FormRevisionResponse,
} from "../types/forms.d.ts";

export type RemoteConflictKind = "review" | "whole-review" | "reset" | "reload";

export const ACTION_LABELS: Record<RemoteConflictKind, string> = {
	reset: "Reset form",
	reload: "Reload page",
	review: "Review values",
	"whole-review": "Review versions",
};

export interface RemoteConflictSlice {
	kind: RemoteConflictKind;
	response: FormRevisionResponse | null;
	fingerprint: string | null;
	modified: string | null;
	record: OfflineMutationRecord | null;
	remoteSnapshot: string | null;
	schemaChanged: boolean;
	autofillOnly: boolean;
	message: string | null;
}

export interface FormSyncUiState {
	openingReview: boolean;
	cancelling: boolean;
	retrying: boolean;
	pollDelayed: boolean;
}

export interface FormSyncState {
	/** Authoritative server form_state baseline (revision, reviews, stale_autofill, retry_operation, urls). */
	reviewState: FormReviewState;
	/** Active or terminal deferred operation (both 'autofill' and 'form-change' schema migration). */
	operation: FormReviewOperation | null;
	/** Staged remote conflict / fallback (written ONLY by EditReconciler). */
	remoteConflict: RemoteConflictSlice | null;
	/** Read-only schema migration changes (hydrated from data-migration-notice). */
	migrationNotice: FormMigrationNotice[];
	/** Ephemeral UI busy flags (never stored as DOM data-* hacks). */
	ui: FormSyncUiState;
	/** Operations already reviewed/applied in this tab session. */
	reviewedOperations: Set<string>;
	usedAutofillOperations: Set<string>;
}

export interface BannerViewModel {
	visible: boolean;
	/** True ONLY for active form-change schema migration lock (blocks inputs + Submit). */
	lockForm: boolean;
	/** True when an active operation disables autofill submit buttons. */
	disableAutofillSubmit: boolean;
	/** Primary summary message(s). */
	messages: string[];
	/** Operation status/progress/terminal line (handles BOTH autofill and form-change accurately). */
	operationLine: string | null;
	/** Single primary action button ([data-role='edited-reset']). */
	primaryAction: {
		mode: RemoteConflictKind;
		label: string;
		disabled: boolean;
		busy: boolean;
	} | null;
	/** Secondary action buttons. */
	showMigrationChanges: boolean;
	cancelAction: { label: string; disabled: boolean } | null;
	retryAction: { label: string; disabled: boolean } | null;
}

export interface FormSyncHost {
	target?: HTMLElement | null;
	syncState?: FormSyncState;
	reviewState?: FormReviewState | null;
	_reviewedOperations?: Set<string> | ReadonlySet<string> | null;
	_usedAutofillOperations?: Set<string> | ReadonlySet<string> | null;
	_autofillRetryPending?: boolean;
}

function parseJsonDataset<T>(raw: string | undefined, fallback: T): T {
	if (!raw) return fallback;
	try {
		return JSON.parse(raw) as T;
	} catch {
		return fallback;
	}
}

export function createFormSyncState(
	target?: HTMLElement | null,
): FormSyncState {
	const reviewState = parseJsonDataset<FormReviewState>(
		target?.dataset?.formState,
		{},
	);
	const migrationNotice = parseJsonDataset<FormMigrationNotice[]>(
		target?.dataset?.migrationNotice,
		[],
	);
	return {
		reviewState,
		operation: reviewState.operation ?? null,
		remoteConflict: null,
		migrationNotice: Array.isArray(migrationNotice) ? migrationNotice : [],
		ui: {
			openingReview: false,
			cancelling: false,
			retrying: false,
			pollDelayed: false,
		},
		reviewedOperations: new Set<string>(),
		usedAutofillOperations: new Set<string>(),
	};
}

export function hydrateFormSyncState(
	state: FormSyncState,
	target?: HTMLElement | null,
	{ preserveOperation = false }: { preserveOperation?: boolean } = {},
): FormSyncState {
	if (!target?.dataset) return state;
	if (target.dataset.formState !== undefined) {
		const parsed = parseJsonDataset<FormReviewState>(
			target.dataset.formState,
			{},
		);
		const nextOperation = preserveOperation
			? currentReviewOperation(state, parsed.operation ?? null)
			: (parsed.operation ?? null);
		state.reviewState = {
			...parsed,
			...(nextOperation ? { operation: nextOperation } : {}),
		};
		state.operation = nextOperation ?? null;
	}
	if (target.dataset.migrationNotice !== undefined) {
		const parsed = parseJsonDataset<FormMigrationNotice[]>(
			target.dataset.migrationNotice,
			[],
		);
		state.migrationNotice = Array.isArray(parsed) ? parsed : [];
	}
	return state;
}

export function getFormSyncState(host: FormSyncHost): FormSyncState {
	let state = host.syncState;
	if (!state) {
		state = createFormSyncState(host.target);
		host.syncState = state;
	}

	if (host.reviewState && host.reviewState !== state.reviewState) {
		state.reviewState = host.reviewState;
		if (host.reviewState.operation !== undefined) {
			state.operation = host.reviewState.operation ?? null;
		}
	} else if (!host.reviewState && host.target?.dataset?.formState) {
		const parsed = parseJsonDataset<FormReviewState>(
			host.target.dataset.formState,
			{},
		);
		state.reviewState = parsed;
		if (parsed.operation !== undefined) {
			state.operation = parsed.operation ?? null;
		}
		host.reviewState = state.reviewState;
	} else if (
		state.reviewState.operation !== undefined &&
		state.operation !== state.reviewState.operation
	) {
		state.operation = state.reviewState.operation ?? null;
	}

	if (
		host._reviewedOperations &&
		host._reviewedOperations !== state.reviewedOperations
	) {
		state.reviewedOperations =
			host._reviewedOperations instanceof Set
				? host._reviewedOperations
				: new Set(host._reviewedOperations);
	}
	if (
		host._usedAutofillOperations &&
		host._usedAutofillOperations !== state.usedAutofillOperations
	) {
		state.usedAutofillOperations =
			host._usedAutofillOperations instanceof Set
				? host._usedAutofillOperations
				: new Set(host._usedAutofillOperations);
	}
	if (typeof host._autofillRetryPending === "boolean") {
		state.ui.retrying = host._autofillRetryPending;
	}
	if (host.target?.dataset?.migrationNotice !== undefined) {
		const parsed = parseJsonDataset<FormMigrationNotice[]>(
			host.target.dataset.migrationNotice,
			[],
		);
		state.migrationNotice = Array.isArray(parsed) ? parsed : [];
	}

	return state;
}

export function currentReviewOperation(
	source:
		| Pick<FormSyncHost, "reviewState" | "syncState">
		| Pick<FormSyncState, "operation" | "reviewState">,
	incoming?: FormReviewOperation | null,
): FormReviewOperation | null | undefined {
	const current =
		"operation" in source && source.operation !== undefined
			? source.operation
			: source.reviewState?.operation !== undefined
				? source.reviewState.operation
				: "syncState" in source && source.syncState
					? (source.syncState.operation ??
						source.syncState.reviewState.operation)
					: undefined;
	if (current?.key === incoming?.key) {
		return Number(current?.revision) > Number(incoming?.revision)
			? current
			: incoming;
	}
	// A response captured before a new run started cannot replace its controls.
	return current?.type === "autofill" &&
		!current.terminal &&
		incoming?.type !== "form-change" &&
		(!incoming || incoming.terminal)
		? current
		: incoming;
}

function isFormChangeOperation(
	operation: FormReviewOperation | null | undefined,
): boolean {
	if (!operation) return false;
	return Boolean(
		operation.type === "form-change" ||
			operation.scope === "form-change" ||
			operation.blocks_edit === true,
	);
}

/**
 * Pure reducer deriving the complete [lp-edited-marker] banner view-model from
 * per-form FormSyncState with deterministic priority rules and zero DOM reads.
 */
export function deriveBanner(state: FormSyncState): BannerViewModel {
	const reviewState = state.reviewState ?? {};
	const operation = state.operation ?? reviewState.operation ?? null;
	const remoteConflict = state.remoteConflict ?? null;
	const migrationNotice = state.migrationNotice ?? [];
	const reviewedOperations = state.reviewedOperations ?? new Set<string>();
	const ui = state.ui ?? {
		openingReview: false,
		cancelling: false,
		retrying: false,
		pollDelayed: false,
	};

	const running = Boolean(operation && !operation.terminal);
	const isFormChange = isFormChangeOperation(operation);
	const runningFormChange = running && isFormChange;
	const runningAutofill =
		running && !isFormChange && operation?.type === "autofill";

	const unresolvedReviews = (reviewState.reviews ?? []).filter(
		(review) => !reviewedOperations.has(review.operation),
	);
	const awaitingNewAutofill = Boolean(
		!reviewState.stale_autofill &&
			operation?.type === "autofill" &&
			(running || (operation.terminal && operation.status === "succeeded")) &&
			!reviewedOperations.has(operation.key) &&
			!unresolvedReviews.some((review) => review.operation === operation.key),
	);
	const reviews =
		runningFormChange || runningAutofill || awaitingNewAutofill
			? []
			: unresolvedReviews;

	const hasMigrationNotice = migrationNotice.length > 0;
	const isReload = remoteConflict?.kind === "reload";
	const hasRemoteEdit = Boolean(
		remoteConflict && !isReload && !remoteConflict.autofillOnly,
	);
	const hasSchemaChanged = Boolean(
		hasMigrationNotice ||
			(remoteConflict && !isReload && remoteConflict.schemaChanged),
	);

	// 1. Messages
	const messages: string[] = [];
	const remoteNotice = Boolean(
		!isReload &&
			hasRemoteEdit &&
			!runningAutofill &&
			!runningFormChange &&
			!reviews.length &&
			!remoteConflict?.schemaChanged,
	);

	if (isReload) {
		messages.push(
			remoteConflict.message || "Another user has edited this form.",
		);
	} else {
		if (reviews.length > 0) {
			messages.push("Autofill is complete.");
		}
		if (hasSchemaChanged) {
			if (
				!hasMigrationNotice &&
				!reviews.length &&
				!runningFormChange &&
				!runningAutofill &&
				remoteConflict?.message
			) {
				messages.push(remoteConflict.message);
			} else {
				messages.push("This form's fields have changed.");
			}
		}
		if (reviewState.stale_autofill && !running) {
			messages.push("Run Autofill again for new suggestions.");
		}
		if (remoteNotice) {
			messages.push(
				remoteConflict?.message || "Another user has edited this form.",
			);
		}
	}

	// 2. Operation status / progress / terminal line
	const showTerminal = Boolean(
		operation?.terminal &&
			["failed", "cancelled", "superseded"].includes(operation.status ?? ""),
	);
	const awaitingReview = Boolean(
		!isReload &&
			!reviewState.stale_autofill &&
			operation?.terminal &&
			operation.status === "succeeded" &&
			operation.type === "autofill" &&
			!reviewedOperations.has(operation.key) &&
			!reviews.some((review) => review.operation === operation.key) &&
			!remoteNotice,
	);

	let operationLine: string | null = null;
	if (running) {
		if (ui.cancelling && !isFormChange) {
			operationLine = "Cancellation requested…";
		} else {
			const label = isFormChange ? "Form update" : "Autofill";
			const phase =
				operation?.phase_label ||
				(isFormChange ? "Schema migration in progress" : "Queued");
			const elapsed = `${Math.max(0, operation?.elapsed_seconds || 0)}s`;
			const suffix = ui.pollDelayed
				? " · Status check delayed. Retrying."
				: operation?.retry_reason
					? " · Retrying"
					: "";
			operationLine = `${label} is running · ${phase} · ${elapsed}${suffix}`;
		}
	} else if (showTerminal && !remoteNotice) {
		if (isFormChange) {
			operationLine =
				operation?.status === "cancelled"
					? "Form update cancelled."
					: `Form update ${operation?.status}.${operation?.error ? ` ${operation.error}` : ""}`;
		} else {
			operationLine =
				operation?.status === "cancelled"
					? "Autofill cancelled. Retry can reuse the uploaded file."
					: `Autofill ${operation?.status}.${operation?.error ? ` ${operation.error}` : ""} Saved answers were unchanged. Retry can reuse the uploaded file.`;
		}
	} else if (awaitingReview) {
		operationLine = "Autofill is complete. Loading values to review…";
	}

	// 3. Primary action button ([data-role='edited-reset'])
	let primaryAction: BannerViewModel["primaryAction"] = null;
	if (isReload) {
		primaryAction = {
			mode: "reload",
			label: ACTION_LABELS.reload,
			disabled: false,
			busy: false,
		};
	} else if (!runningFormChange && !runningAutofill) {
		const mode: RemoteConflictKind | null =
			remoteConflict && !remoteConflict.autofillOnly
				? remoteConflict.kind
				: reviews.length > 0
					? "review"
					: null;
		if (mode) {
			primaryAction = {
				mode,
				label: ui.openingReview ? "Opening review…" : ACTION_LABELS[mode],
				disabled: ui.openingReview,
				busy: ui.openingReview,
			};
		}
	}

	// 4. Secondary action buttons
	const showMigrationChanges = hasMigrationNotice;
	const cancelAction =
		running && operation?.can_cancel
			? {
					label: ui.cancelling ? "Cancelling…" : "Cancel autofill",
					disabled: ui.cancelling,
				}
			: null;
	const retryAction =
		reviewState.retry_operation && !running
			? {
					label: ui.retrying ? "Retrying…" : "Retry autofill",
					disabled: ui.retrying,
				}
			: null;

	const visible = Boolean(
		messages.length > 0 ||
			operationLine !== null ||
			primaryAction !== null ||
			showMigrationChanges ||
			cancelAction !== null ||
			retryAction !== null,
	);

	return {
		visible,
		lockForm: runningFormChange,
		disableAutofillSubmit: running,
		messages,
		operationLine,
		primaryAction,
		showMigrationChanges,
		cancelAction,
		retryAction,
	};
}
