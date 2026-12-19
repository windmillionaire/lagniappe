import {
	FormController,
	type FormControllerMountOptions,
	type FormFragment,
	type FormSubmitOptions,
} from "../../forms/controller.ts";
import { installMigrationNotice } from "../../forms/migrationNotice.ts";
import { compatibleField } from "../../forms/representation.ts";
import { installReviewBar, renderBanner } from "../../forms/reviewBar.ts";
import type { EditWatcher } from "../../forms/revisions/watcher.ts";
import {
	EXCLUDED_SNAPSHOT_KEYS,
	extractNativeControls,
	filesFromDraft,
	normalizeFields,
	normalizeSubmission,
	overlayDraftFields,
	type SnapshotFileMeta,
	serializeCanonicalSnapshot,
	snapshotFromFormData,
} from "../../forms/stateSnapshot.ts";
import {
	createFormSyncState,
	currentReviewOperation,
	type FormSyncState,
	getFormSyncState,
	hydrateFormSyncState,
} from "../../forms/syncState.ts";
import { CoalescingRunner } from "../../shared/coalescingRunner.ts";
import type { DeferredOperationManager } from "../../shared/deferredOperations.ts";
import { Disposables } from "../../shared/disposables.ts";
import { captureError } from "../../shared/errors.ts";
import type { Modal } from "../../shared/modal.ts";
import type { OfflineQueue } from "../../shared/offlineQueue.ts";
import { QueryLifecycle } from "../../shared/queryLifecycle.ts";
import { withTransition } from "../../shared/transitions.ts";
import type { RequestResult } from "../../types/api";
import type {
	CapturedFormState,
	FormReviewOperation,
	FormReviewState,
	FormRevisionConflict,
	FormRevisionResponse,
	FormSchema,
	FormSubmission,
} from "../../types/forms";
import type { WidgetSettings } from "../../types/widgets";
import {
	type ProtectionState,
	Widget,
	type WidgetDestroyable,
	type WidgetTarget,
} from "./widget.ts";

interface FormWidgetComponent {
	active?: object | null;
	elt?: HTMLElement | null;
	formData?: FormData | null;
	key?: string | null;
	kind?: string | null;
	readonly?: boolean;
	visible?: boolean;
	isVisibleInTree?(): boolean;
	showEmptyFields?: boolean;
	showError?(message: string): void;
}

type FormQueueWidget = NonNullable<Parameters<OfflineQueue["presentFor"]>[0]>;
type FormEditWatcher = Pick<EditWatcher, "stageConflict">;
type FormDeferredOperations = Pick<
	DeferredOperationManager,
	"receive" | "scan" | "track"
>;
type FormTaskDeferredOperations = Partial<
	Pick<
		DeferredOperationManager,
		"receive" | "scan" | "track" | "resumeTaskForm" | "suspendTaskForm"
	>
>;

type FormWidgetView = NonNullable<ConstructorParameters<typeof Modal>[0]> & {
	elt?: HTMLElement | null;
	key?: string | null;
	kind?: string | null;
	offline?: boolean;
	offlineQueue?: Pick<OfflineQueue, "presentFor"> | null;
	PollingCoordinator?: {
		boost?(
			id: string,
			options?: { durationMs?: number; pollAfterMs?: number },
		): boolean;
	} | null;
	DeferredOperations?: FormTaskDeferredOperations | null;
	EditWatcher?: FormEditWatcher | null;
	ensureEditWatcher?(): Promise<FormEditWatcher | null | undefined>;
	ensureDeferredOperations?(): Promise<
		FormDeferredOperations | null | undefined
	>;
	reportStartupError?(error: unknown, target: HTMLElement, stage: string): void;
	operationId?(): string;
};

export interface FormWidgetSettings
	extends Partial<
		WidgetSettings<FormWidgetComponent | null, FormWidgetView | null>
	> {
	target: HTMLElement;
	name: string;
	readonly?: boolean;
	headless?: boolean;
	historyFillEnabled?: boolean;
	html?: (Node | string | null | false)[] | null;
	prepend?: FormWidgetSettings["html"];
	append?: FormWidgetSettings["html"];
	htmlFields?: Record<string, string> | null;
	icon?: string | null;
	error?: HTMLElement | null;
	handleOfflineQueue?: FormQueueWidget["handleOfflineQueue"];
	offline?: FormQueueWidget["offline"];
	[attribute: string]: unknown;
}

interface DeferredOperationDescriptor {
	operation?: string | null;
	key?: string | null;
	revision?: FormReviewOperation["revision"] | null;
	scope?: FormReviewOperation["scope"];
	blocks_edit?: boolean;
	status?: FormReviewOperation | null;
}

export interface LocalRevisionOptions {
	remoteSnapshot?: string | null;
	markUnsaved?: boolean;
	selectedSubmission?: FormSubmission;
	draft?: RevisionDraft | null;
}

export interface RevisionDraft {
	fields?: CapturedFormState["fields"] | null;
	files?: Pick<CapturedFormState["files"][number], "name" | "file">[] | null;
	form_controls?: CapturedFormState["form_controls"] | null;
	renderer_schema?: FormSchema | null;
	renderer_submission?: FormSubmission | null;
}

function parseDatasetJson<T>(raw: string | undefined): T | null {
	if (!raw) return null;
	try {
		return JSON.parse(raw) as T;
	} catch {
		return null;
	}
}

type FormCombobox = {
	name?: string;
	options?: { id: string }[];
	values?: ReadonlySet<string>;
};

type FormFieldTarget = HTMLElement & {
	_lp_element?: { clear?(): void; refreshRead?(): HTMLElement | null };
};

export interface MountedFormState {
	target: HTMLElement;
	initialTarget: HTMLElement | null;
	form: FormController | null;
	disposables: Disposables;
	destroyables: WidgetDestroyable[];
	initialized: boolean;
	loaded: boolean | undefined;
	reviewBar: { destroy(): void } | null;
	migrationNotice: { destroy(): void } | null;
	revisionBaseline: string | null;
	baselineSubmission: FormSubmission;
	schema: FormSchema | null;
	submission: FormSubmission | null;
	handles: Record<string, unknown>;
}

export interface PreparedFormMount {
	mount: MountedFormState;
	version?: number;
	commit: () => boolean;
	discard: () => void;
}

export interface InitFormOptions {
	replace?: boolean;
	mount?: MountedFormState;
}

export interface FormResetOptions<TWidget extends FormWidget> {
	nextTarget?: HTMLElement;
	staged?: Partial<Record<PropertyKey, unknown>>;
	beforeInit?:
		| ((widget: TWidget, mount?: MountedFormState) => void | Promise<void>)
		| null;
	afterInit?:
		| ((widget: TWidget, mount?: MountedFormState) => void | Promise<void>)
		| null;
	schema?: FormSchema | null;
	submission?: FormSubmission | null;
	afterMount?: ((mount: MountedFormState) => void | Promise<void>) | null;
}

interface ParsedResponseMount {
	updatedTarget: HTMLElement | null;
	nextTarget: HTMLElement | null;
	ownsRendererState: boolean;
	hasSchema: boolean;
	schema: FormSchema | null;
	hasSubmission: boolean;
	submission: FormSubmission | null;
	deferredOperation: string | null;
	operationToLock: FormReviewOperation | null;
}

export class FormWidget extends Widget<
	FormWidgetComponent | null | undefined,
	FormWidgetView | null | undefined
> {
	declare target: HTMLElement;
	declare headless?: boolean;
	declare htmlFields?: FormWidgetSettings["htmlFields"];
	declare icon?: FormWidgetSettings["icon"];
	declare error?: FormWidgetSettings["error"];
	// Settings and subclasses can supply hooks used by offline submission.
	offline?(
		...args: Parameters<NonNullable<FormQueueWidget["offline"]>>
	): ReturnType<NonNullable<FormQueueWidget["offline"]>>;
	handleOfflineQueue?(
		...args: Parameters<NonNullable<FormQueueWidget["handleOfflineQueue"]>>
	): ReturnType<NonNullable<FormQueueWidget["handleOfflineQueue"]>>;
	declare _autofillRetry?: string | null;
	declare _offlineConflict?: FormRevisionConflict | null;
	declare _skipQueuedRestore?: boolean;
	declare _baselineSubmission?: FormSubmission;
	declare _mount: MountedFormState;
	declare private _syncState?: FormSyncState;

	declare messages: Record<string, string>;
	declare schema: FormSchema | null;
	declare submission: FormSubmission | null;
	declare form: FormController | null;
	declare initialTarget: HTMLElement | null;
	declare initialized: boolean;
	declare unsavedState: boolean;
	declare _revisionBaseline: string | null;
	declare _created: boolean;
	declare _updated: boolean;
	declare _success: boolean;
	declare _committingReset: boolean;
	declare _resetLifecycle: QueryLifecycle;
	declare _replacementVersion: number;
	declare _deferredOperation: string | null;
	declare _preparedReset: PreparedFormMount | null;
	declare _preparingReset: Promise<void> | null;
	declare _preparingMount: MountedFormState | null;
	declare _prereconcileRunner: CoalescingRunner<number>;
	declare _replacementInert: boolean | null;
	declare _migrationNotice: { destroy(): void } | null;
	declare _reviewBar: { destroy(): void } | null;
	declare private _configuredHtml?: FormFragment[] | null;
	declare private _configuredPrepend?: FormFragment[] | null;
	declare private _configuredAppend?: FormFragment[] | null;

	constructor(attributes: FormWidgetSettings) {
		const {
			html: configuredHtml,
			prepend: configuredPrepend,
			append: configuredAppend,
			...widgetAttributes
		} = attributes;
		super(widgetAttributes);
		this._configuredHtml = configuredHtml;
		this._configuredPrepend = configuredPrepend;
		this._configuredAppend = configuredAppend;
		this.messages = {};
		this.schema = attributes.schema || null;
		this.submission = attributes.submission || null;
		this.form = null;
		this.initialTarget = this.target
			? (this.target.cloneNode(true) as HTMLElement)
			: null;
		this.initialized = false;
		this.unsavedState = false;
		this._revisionBaseline = null;
		this._baselineSubmission = {};

		this._created = false;
		this._updated = false;
		this._success = false;
		this._committingReset = false;
		this._preparedReset = null;
		this._preparingReset = null;
		this._preparingMount = null;
		this._resetLifecycle = new QueryLifecycle();
		this._replacementVersion = 0;
		this._prereconcileRunner = new CoalescingRunner<number>(
			async (preparedVersion) => {
				this.discardPreparedReset();
				await this.prepareReset();
				if (this._preparedReset) this._preparedReset.version = preparedVersion;
				if (
					this._replacementVersion !== preparedVersion &&
					!this._prereconcileRunner.destroyed
				) {
					this._prereconcileRunner.enqueue(this._replacementVersion);
				}
			},
			{ equals: (left, right) => left === right },
		);
		this._replacementInert = null;
		this._migrationNotice = null;
		this._reviewBar = null;

		this._mount = {
			target: this.target,
			initialTarget: this.initialTarget,
			form: this.form,
			disposables: this.disposables,
			destroyables: this.destroyables,
			initialized: this.initialized,
			loaded: this.loaded,
			reviewBar: this._reviewBar,
			migrationNotice: this._migrationNotice,
			revisionBaseline: this._revisionBaseline,
			baselineSubmission: this._baselineSubmission,
			schema: this.schema,
			submission: this.submission,
			handles: {},
		};

		if (!this._syncState) {
			this._syncState = createFormSyncState(this.target);
		} else if (this.target) {
			if (!Object.hasOwn(attributes, "reviewState")) {
				hydrateFormSyncState(this._syncState, this.target, {
					preserveOperation: true,
				});
			} else if (this.target.dataset?.migrationNotice !== undefined) {
				this._syncState.migrationNotice = createFormSyncState(
					this.target,
				).migrationNotice;
			}
		}

		this._deferredOperation = this.target?.dataset?.operation || null;

		this._click = this._click.bind(this);
		this._syncFieldClearEvent = this._syncFieldClearEvent.bind(this);
	}

	_ensureMount(): MountedFormState {
		if (!this._mount) {
			this.disposables ??= new Disposables();
			this.destroyables ??= [];
			this._mount = {
				target: this.target,
				initialTarget: this.initialTarget ?? null,
				form: this.form ?? null,
				disposables: this.disposables,
				destroyables: this.destroyables,
				initialized: Boolean(this.initialized),
				loaded: this.loaded,
				reviewBar: this._reviewBar ?? null,
				migrationNotice: this._migrationNotice ?? null,
				revisionBaseline: this._revisionBaseline ?? null,
				baselineSubmission: this._baselineSubmission ?? {},
				schema: this.schema ?? null,
				submission: this.submission ?? null,
				handles: {},
			};
		}
		return this._mount;
	}

	get syncState(): FormSyncState {
		if (!this._syncState) {
			this._syncState = createFormSyncState(this.target);
		}
		return this._syncState;
	}

	set syncState(value: FormSyncState) {
		this._syncState = value;
	}

	get reviewState(): FormReviewState {
		return this.syncState.reviewState;
	}

	set reviewState(value: FormReviewState | null | undefined) {
		const state = this.syncState;
		state.reviewState = value ?? {};
		state.operation = state.reviewState.operation ?? null;
	}

	get _reviewedOperations(): Set<string> {
		return this.syncState.reviewedOperations;
	}

	set _reviewedOperations(value: Set<string> | undefined) {
		this.syncState.reviewedOperations = value ?? new Set<string>();
	}

	get _usedAutofillOperations(): Set<string> {
		return this.syncState.usedAutofillOperations;
	}

	set _usedAutofillOperations(value: Set<string> | undefined) {
		this.syncState.usedAutofillOperations = value ?? new Set<string>();
	}

	get _autofillRetryPending(): boolean {
		return this.syncState.ui.retrying;
	}

	set _autofillRetryPending(value: boolean | undefined) {
		this.syncState.ui.retrying = Boolean(value);
	}

	get deferredLocked() {
		return Boolean(
			this._deferredOperation && this.target?.dataset?.deferredLock,
		);
	}

	protectionState(): ProtectionState {
		if (this._offlineConflict || this.syncState.remoteConflict) {
			return "conflict";
		}
		if (this.form?._queued === true) return "queued";
		if (this.unsavedState === true) return "dirty";
		return super.protectionState();
	}

	lockDeferredOperation(descriptor: DeferredOperationDescriptor = {}) {
		const operation = descriptor.operation || descriptor.key;
		if (!operation) return false;
		const isFormChange =
			descriptor.blocks_edit === true || descriptor.scope === "form-change";
		const nextStatus: FormReviewOperation =
			descriptor.status && typeof descriptor.status === "object"
				? descriptor.status
				: {
						key: operation,
						revision: descriptor.revision ?? 0,
						type: isFormChange ? "form-change" : "autofill",
						scope: descriptor.scope ?? null,
						blocks_edit: isFormChange,
						status: "queued",
						phase_label: isFormChange
							? "Schema migration in progress"
							: "Queued",
						elapsed_seconds: 0,
						terminal: false,
					};
		this._deferredOperation = operation;
		for (const target of [this.target, this.initialTarget]) {
			if (!target) continue;
			target.dataset.operation = operation;
			target.dataset.operationRevision = String(descriptor.revision ?? 0);
			target.dataset.operationScope = descriptor.scope || "";
			if (isFormChange) target.dataset.deferredLock = "form";
			else delete target.dataset.deferredLock;
			if (descriptor.status && typeof descriptor.status === "object") {
				if (target.dataset.formState) {
					const state: FormReviewState = JSON.parse(target.dataset.formState);
					state.operation = descriptor.status;
					if (
						descriptor.status.type === "autofill" &&
						!descriptor.status.terminal
					)
						state.stale_autofill = false;
					target.dataset.formState = JSON.stringify(state);
				}
			}
		}
		const syncState = getFormSyncState(this);
		syncState.operation = nextStatus;
		syncState.reviewState = {
			...syncState.reviewState,
			operation: nextStatus,
		};
		if (nextStatus.type === "autofill" && !nextStatus.terminal) {
			syncState.reviewState.stale_autofill = false;
		}
		this.reviewState = syncState.reviewState;
		renderBanner(this, nextStatus);
		return true;
	}

	get showEmptyFields() {
		return this.readonly && this.component?.showEmptyFields === true;
	}
	get formData() {
		const data =
			this.target instanceof HTMLFormElement
				? new FormData(this.target)
				: new FormData();
		const targetState =
			!this.reviewState?.revision && this.target?.dataset?.formState
				? createFormSyncState(this.target).reviewState
				: null;
		const state: FormReviewState = targetState ?? this.reviewState;
		if (state.revision) data.set("form-revision", state.revision);
		for (const operation of this._reviewedOperations ?? [])
			data.append("reviewed-operation", operation);
		for (const operation of this._usedAutofillOperations ?? [])
			data.append("used-autofill-operation", operation);
		if (this._autofillRetry) data.set("autofill-retry", this._autofillRetry);
		return this.form?._subForm?.applyDirectUploads?.(data) ?? data;
	}

	get revisionBaseline() {
		return this._revisionBaseline;
	}

	_snapshotExcludedKeys(): ReadonlySet<string> {
		const pickers = this.target?.querySelectorAll?.<HTMLElement>(
			"[data-role='permission-picker'][name], [data-role='restrict-group-input'][name]",
		);
		if (!pickers?.length) return EXCLUDED_SNAPSHOT_KEYS;
		const excluded = new Set(EXCLUDED_SNAPSHOT_KEYS);
		for (const picker of pickers) {
			const name = picker.getAttribute("name");
			if (name) excluded.add(name);
		}
		return excluded;
	}

	canApplyRevision(response: FormRevisionResponse): boolean {
		const responseTarget =
			(response.html || null)?.querySelector?.<HTMLElement>(
				`[data-widget='${this.name}']`,
			) ?? null;
		if (!responseTarget) return false;
		if (
			Array.isArray(this.schema) &&
			this.schema.length > 0 &&
			Object.hasOwn(response, "schema")
		) {
			return response.schema === null || Array.isArray(response.schema);
		}
		return true;
	}

	hasRemoteMetadataChange(_response: FormRevisionResponse): boolean {
		return false;
	}

	extractCurrentNonSchemaFields(): Record<string, string[]> {
		const generation = this.target?.dataset?.formGeneration;
		return generation !== undefined ? { "form-generation": [generation] } : {};
	}

	extractRemoteFields(
		responseTarget: HTMLElement,
		response?: FormRevisionResponse,
	): Record<string, string[]> {
		const fields = extractNativeControls(responseTarget, {
			excludeKeys: EXCLUDED_SNAPSHOT_KEYS,
		});
		const generation =
			response &&
			Object.hasOwn(response, "generation") &&
			response.generation !== null &&
			response.generation !== undefined
				? String(response.generation)
				: responseTarget.dataset?.formGeneration;
		if (generation !== undefined) {
			fields["form-generation"] = [generation];
		}
		return normalizeFields(fields);
	}

	projectLocalFields(
		remoteFields: Record<string, string[]>,
		draft: RevisionDraft,
		_remoteTarget: HTMLElement,
		localTarget?: HTMLElement | null,
	): Record<string, string[]> {
		const excludeKeys = this._snapshotExcludedKeys();
		const base = Array.isArray(draft.fields)
			? {}
			: localTarget
				? this.extractRemoteFields(localTarget)
				: remoteFields;
		const projected = overlayDraftFields(base, draft, { excludeKeys });
		if (remoteFields["form-generation"]?.length) {
			projected["form-generation"] = [...remoteFields["form-generation"]];
		}
		return normalizeFields(projected, excludeKeys);
	}

	currentSnapshot(): string {
		const rendererCapable = Boolean(
			Array.isArray(this.schema) &&
				this.schema.length > 0 &&
				(this.readonly || this.form?.renderer),
		);
		if (this.readonly) {
			const sourceTarget = this.initialTarget ?? this.target;
			const submission = rendererCapable
				? normalizeSubmission(this.schema, this.submission ?? {})
				: null;
			const fields = sourceTarget ? this.extractRemoteFields(sourceTarget) : {};
			return serializeCanonicalSnapshot({ submission, fields, files: {} });
		}
		if (rendererCapable) {
			const rawSubmission =
				this.form?.renderer?._packageSnapshotSubmission?.() ??
				this.form?.renderer?._packageSubmission?.() ??
				this.submission ??
				{};
			const submission = normalizeSubmission(this.schema, rawSubmission);
			const fields = normalizeFields(this.extractCurrentNonSchemaFields());
			const { files } = snapshotFromFormData(this.formData, {
				excludeKeys: this._snapshotExcludedKeys(),
			});
			return serializeCanonicalSnapshot({ submission, fields, files });
		}
		const { fields, files } = snapshotFromFormData(this.formData, {
			excludeKeys: this._snapshotExcludedKeys(),
		});
		return serializeCanonicalSnapshot({ submission: null, fields, files });
	}

	revisionSnapshot(): string {
		return this.currentSnapshot();
	}

	extractRemoteSnapshot(
		response: FormRevisionResponse,
		{ files = {} }: { files?: Record<string, SnapshotFileMeta[]> } = {},
	): string | null {
		const responseTarget =
			(response.html || null)?.querySelector?.<HTMLElement>(
				`[data-widget='${this.name}']`,
			) ?? null;
		if (!responseTarget) return null;
		const rawSchema = Object.hasOwn(response, "schema")
			? response.schema
			: parseDatasetJson<FormSchema>(responseTarget.dataset?.schema);
		const remoteSchema =
			Array.isArray(rawSchema) && rawSchema.length > 0 ? rawSchema : null;
		const rawSubmission = Object.hasOwn(response, "submission")
			? response.submission
			: parseDatasetJson<FormSubmission>(responseTarget.dataset?.submission);
		const remoteSubmission =
			rawSubmission &&
			typeof rawSubmission === "object" &&
			!Array.isArray(rawSubmission)
				? rawSubmission
				: {};
		const submission = remoteSchema
			? normalizeSubmission(remoteSchema, remoteSubmission)
			: null;
		const fields = normalizeFields(
			this.extractRemoteFields(responseTarget, response),
		);
		return serializeCanonicalSnapshot({ submission, fields, files });
	}

	projectLocalSnapshot(
		response: FormRevisionResponse,
		local?: { state: RevisionDraft; response: FormRevisionResponse },
	): string | null {
		const responseTarget =
			(response.html || null)?.querySelector?.<HTMLElement>(
				`[data-widget='${this.name}']`,
			) ?? null;
		if (!responseTarget) return null;
		const resolvedLocal = local ?? this.buildLocalRevision(response);
		const localTarget =
			(resolvedLocal.response.html || null)?.querySelector?.<HTMLElement>(
				`[data-widget='${this.name}']`,
			) ?? null;
		const remoteSchema =
			Array.isArray(resolvedLocal.response.schema) &&
			resolvedLocal.response.schema.length > 0
				? resolvedLocal.response.schema
				: null;
		const remoteFields = normalizeFields(
			this.extractRemoteFields(responseTarget, response),
		);
		const fields = normalizeFields(
			this.projectLocalFields(
				remoteFields,
				resolvedLocal.state,
				responseTarget,
				localTarget,
			),
		);
		const submission = remoteSchema
			? normalizeSubmission(
					remoteSchema,
					resolvedLocal.response.submission ?? {},
				)
			: null;
		const files = filesFromDraft(resolvedLocal.state, EXCLUDED_SNAPSHOT_KEYS);
		return serializeCanonicalSnapshot({ submission, fields, files });
	}

	commitRevisionBaseline({ clearUnsaved = false } = {}) {
		this._revisionBaseline = this.revisionSnapshot();
		this._baselineSubmission = structuredClone(
			this.form?.renderer?._packageSubmission?.() ?? this.submission ?? {},
		);
		if (this._mount) {
			this._mount.revisionBaseline = this._revisionBaseline;
			this._mount.baselineSubmission = this._baselineSubmission;
		}
		if (clearUnsaved) this.clearUnsavedState();
		return this._revisionBaseline;
	}

	captureFormState(): CapturedFormState {
		const fields: CapturedFormState["fields"] = [];
		const files: CapturedFormState["files"] = [];
		for (const [name, value] of this.formData.entries()) {
			if (typeof File !== "undefined" && value instanceof File) {
				if (value.name && value.size > 0) {
					files.push({
						name,
						file: value,
						filename: value.name,
						type: value.type,
					});
				}
			} else {
				fields.push([name, value as string]);
			}
		}

		const formControls = Array.from(
			this.target?.querySelectorAll?.<
				HTMLElement & { _lp_combobox?: FormCombobox }
			>("[data-combobox-id]") || [],
		)
			.filter((control) => !control.closest?.(".form-element"))
			.map((control) => {
				const combobox = control._lp_combobox;
				if (!combobox?.name) return null;
				return {
					name: combobox.name,
					options: (combobox.options || []).filter((option) =>
						combobox.values?.has(option.id),
					),
				};
			})
			.filter((control) => control !== null);

		return {
			fields,
			files,
			form_controls: formControls,
			renderer_schema: structuredClone(this.schema),
			renderer_submission: this.form?.renderer?._packageSubmission?.() ?? null,
		};
	}

	buildLocalRevision(
		response: FormRevisionResponse,
		state: RevisionDraft = this.captureFormState(),
	) {
		const latestSchema = response.schema ?? [];
		const localSchema = state.renderer_schema ?? this.schema ?? [];
		const latestIds = new Set(
			latestSchema.map((field) => field?.id).filter(Boolean),
		);
		const localIds = new Set(
			localSchema.map((field) => field?.id).filter(Boolean),
		);
		const remoteSubmission = response.submission ?? {};
		const mergedSubmission = structuredClone(remoteSubmission);
		const localSubmission = state.renderer_submission ?? {};
		for (const id of localIds) {
			if (
				!latestIds.has(id) ||
				!Object.hasOwn(localSubmission, id) ||
				!compatibleField(
					localSchema.find((field) => field.id === id),
					latestSchema.find((field) => field.id === id),
				)
			)
				continue;
			mergedSubmission[id] = structuredClone(localSubmission[id]);
		}

		const html = response.html
			? (response.html.cloneNode(true) as Document)
			: null;
		const target = html?.querySelector<HTMLElement>(
			`[data-widget='${this.name}']`,
		);
		this._applyQueuedFields(target, state);
		return {
			state,
			response: {
				...response,
				html,
				schema: latestSchema,
				submission: mergedSubmission,
			},
		};
	}

	async prepareRevision(response: FormRevisionResponse) {
		const parsed = this._parseResponseMount(response, { clone: true });
		const prepared = await this.prepareMount({
			nextTarget: parsed.nextTarget ?? undefined,
			schema: parsed.schema,
			submission: parsed.submission,
			lifecycle: new QueryLifecycle(),
		});
		return () => {
			if (!prepared?.commit()) return;
			if (parsed.operationToLock?.key) {
				this.lockDeferredOperation({
					operation: parsed.operationToLock.key,
					revision: parsed.operationToLock.revision,
					scope: parsed.operationToLock.scope,
					blocks_edit: parsed.operationToLock.blocks_edit,
					status: parsed.operationToLock,
				});
			}
			this.commitRevisionBaseline({ clearUnsaved: true });
			if (this.visible) this.target.dataset.visible = "true";
		};
	}

	async applyRevision(response: FormRevisionResponse) {
		const commit = await this.prepareRevision(response);
		commit();
	}

	async prepareLocalRevision(
		response: FormRevisionResponse,
		{
			remoteSnapshot = null,
			markUnsaved = false,
			selectedSubmission = undefined,
			draft = undefined,
		}: LocalRevisionOptions = {},
	) {
		const wasUnsaved = this.unsavedState === true;
		const wasQueued = this.form?._queued === true;
		const local = draft
			? this.buildLocalRevision(response, draft)
			: this.buildLocalRevision(response);
		if (selectedSubmission !== undefined) {
			local.response.submission = selectedSubmission;
		}
		const parsed = this._parseResponseMount(local.response, { clone: true });
		const prepared = await this.prepareMount({
			nextTarget: parsed.nextTarget ?? undefined,
			schema: parsed.schema,
			submission: parsed.submission,
			lifecycle: new QueryLifecycle(),
		});

		return () => {
			this._skipQueuedRestore = true;
			try {
				if (prepared?.commit()) {
					if (parsed.operationToLock?.key) {
						this.lockDeferredOperation({
							operation: parsed.operationToLock.key,
							revision: parsed.operationToLock.revision,
							scope: parsed.operationToLock.scope,
							blocks_edit: parsed.operationToLock.blocks_edit,
							status: parsed.operationToLock,
						});
					}
					if (this.visible) this.target.dataset.visible = "true";
				}
				this._restoreQueuedFiles(local.state);
			} finally {
				this._skipQueuedRestore = false;
			}

			if (remoteSnapshot !== null) this._revisionBaseline = remoteSnapshot;
			this._baselineSubmission = structuredClone(response.submission ?? {});
			if (this._mount) {
				this._mount.revisionBaseline = this._revisionBaseline;
				this._mount.baselineSubmission = this._baselineSubmission;
			}
			if (wasQueued) {
				this.form?.queued();
			} else if (wasUnsaved || markUnsaved) {
				this.markUnsavedState();
			} else {
				this.commitRevisionBaseline({ clearUnsaved: true });
			}
			return local;
		};
	}

	async applyLocalRevision(
		response: FormRevisionResponse,
		options: LocalRevisionOptions = {},
	) {
		const commit = await this.prepareLocalRevision(response, options);
		return commit();
	}

	async prepareSubmit(options?: FormSubmitOptions) {
		if (this.deferredLocked) return false;
		return (await this.form?._subForm?.prepareSubmit?.(options)) ?? true;
	}

	markUnsavedState() {
		if (this.readonly || this.headless) return;

		this.unsavedState = true;
		this.form?.syncOfflineState?.();
	}

	clearUnsavedState() {
		this.unsavedState = false;
	}

	init(): void | Promise<void>;
	async init() {
		if (
			this.target?.hasAttribute("lp-load") &&
			!this.target.hasAttribute("loaded")
		)
			return;
		await this._initForm();
		this.commitRevisionBaseline();
		this.initialized = true;
		if (this._mount) this._mount.initialized = true;
		this.target.setAttribute("initialized", "");
		const queue = this.view?.offlineQueue;
		if (
			typeof queue?.presentFor === "function" &&
			typeof this.handleOfflineQueue === "function"
		) {
			void queue.presentFor(this).catch((error) => {
				this.view?.reportStartupError?.(
					error,
					this.target,
					"offline-conflict-restore",
				);
			});
		}
	}

	async stageOfflineConflict(conflict = this._offlineConflict) {
		if (!conflict) return;
		const watcher =
			this.view?.EditWatcher || (await this.view?.ensureEditWatcher?.());
		return watcher?.stageConflict?.(this, conflict);
	}

	_applyQueuedFields(
		target: HTMLElement | null | undefined,
		record: RevisionDraft,
	) {
		if (!target) return;

		const fields = new Map<string, string[]>();
		for (const [name, value] of record.fields || []) {
			const values = fields.get(name) || [];
			values.push(String(value));
			fields.set(name, values);
		}

		for (const name of ["name", "description"]) {
			const values = fields.get(name);
			if (values) target.dataset[name] = values[0] || "";
		}

		for (const control of target.querySelectorAll<
			HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement
		>("[name]")) {
			if (
				["form-generation", "form-revision", "reviewed-operation"].includes(
					control.name,
				)
			)
				continue;
			const values = fields.get(control.name) || [];
			if (control instanceof HTMLInputElement) {
				if (control.type !== "hidden" && control.closest?.("[lp-select]")) {
					continue;
				}
				if (["checkbox", "radio"].includes(control.type)) {
					const checked = values.includes(control.value);
					control.checked = checked;
					control.defaultChecked = checked;
					control.toggleAttribute("checked", checked);
					const attribute = control.closest<HTMLElement>(
						"[data-role='attribute']",
					);
					if (attribute) attribute.dataset.selected = checked.toString();
				} else if (control.type !== "file" && values.length > 0) {
					control.value = values[0];
					control.defaultValue = values[0];
					control.setAttribute("value", values[0]);
				}
			} else if (control instanceof HTMLTextAreaElement) {
				control.value = values[0] || "";
				control.defaultValue = control.value;
				control.textContent = control.value;
			} else if (control instanceof HTMLSelectElement) {
				for (const option of control.options) {
					const selected = values.includes(option.value);
					option.selected = selected;
					option.defaultSelected = selected;
					option.toggleAttribute("selected", selected);
				}
			}
		}

		const preloadSources = Array.from(
			target.querySelectorAll<HTMLElement>("[name], [data-index]"),
		);
		for (const state of record.form_controls || []) {
			const source = preloadSources.find(
				(element) =>
					element.getAttribute("name") === state.name ||
					element.dataset.index === state.name,
			);
			if (!source) continue;
			const root = source.closest<HTMLElement>("[lp-select]") || source;
			const preload = JSON.stringify(state.options || []);
			source.dataset.preload = preload;
			root.dataset.preload = preload;
		}
	}

	_restoreQueuedFiles(record: RevisionDraft) {
		if (typeof DataTransfer === "undefined") return;

		const files = new Map<string, Blob[]>();
		for (const entry of record.files || []) {
			const values = files.get(entry.name) || [];
			values.push(entry.file);
			files.set(entry.name, values);
		}

		for (const input of this.target.querySelectorAll<HTMLInputElement>(
			"input[type='file'][name]",
		)) {
			const saved = files.get(input.name);
			if (!saved?.length) continue;
			try {
				const transfer = new DataTransfer();
				for (const file of saved) transfer.items.add(file as File);
				input.files = transfer.files;
			} catch {
				// Some browsers do not allow programmatic file-input restoration.
			}
		}
	}

	_withMountSync<T>(mount: MountedFormState, fn: () => T): T {
		const liveMount = this._ensureMount();
		if (mount === liveMount) return fn();

		const prevMount = this._mount;
		const prevTarget = this.target;
		const prevInitialTarget = this.initialTarget;
		const prevForm = this.form;
		const prevDisposables = this.disposables;
		const prevDestroyables = this.destroyables;
		const prevSchema = this.schema;
		const prevSubmission = this.submission;

		this._mount = mount;
		this.target = mount.target;
		this.initialTarget = mount.initialTarget;
		this.form = mount.form;
		this.disposables = mount.disposables;
		this.destroyables = mount.destroyables;
		this.schema = mount.schema;
		this.submission = mount.submission;
		try {
			return fn();
		} finally {
			this._mount = prevMount;
			this.target = prevTarget;
			this.initialTarget = prevInitialTarget;
			this.form = prevForm;
			this.disposables = prevDisposables;
			this.destroyables = prevDestroyables;
			this.schema = prevSchema;
			this.submission = prevSubmission;
		}
	}

	afterMount(_mount: MountedFormState): void | Promise<void> {}

	onAfterMountCommit(_mount: MountedFormState): void {}

	_isMountReadonly(mount: MountedFormState = this._ensureMount()): boolean {
		if (this._readonlyOverride !== undefined) return this._readonlyOverride;
		const component = this.component as
			| { readonly?: boolean }
			| null
			| undefined;
		return Boolean(
			component?.readonly || mount.target?.dataset?.readonly === "true",
		);
	}

	buildHtml(
		_mount: MountedFormState = this._ensureMount(),
	): FormFragment[] | null | undefined {
		return this._configuredHtml;
	}

	buildPrepend(
		_mount: MountedFormState = this._ensureMount(),
	): FormFragment[] | null | undefined {
		return this._configuredPrepend;
	}

	buildAppend(
		_mount: MountedFormState = this._ensureMount(),
	): FormFragment[] | null | undefined {
		return this._configuredAppend;
	}

	async _initForm({
		replace = true,
		mount = this._ensureMount(),
	}: InitFormOptions = {}) {
		const liveMount = this._ensureMount();
		const isLive = mount === liveMount;

		if (isLive) {
			if (replace && this.initialTarget) {
				const visible = this.target?.dataset?.visible;
				if (visible !== undefined) {
					this.initialTarget.dataset.visible = visible;
				}
				this.target.replaceWith(this.initialTarget);
				this.rebindTarget(this.initialTarget);
				this.initialTarget = this.target.cloneNode(true) as HTMLElement;
			} else if (!this.initialTarget) {
				this.initialTarget = this.target.cloneNode(true) as HTMLElement;
			}
			mount.target = this.target;
			mount.initialTarget = this.initialTarget;
			mount.schema = this.schema;
			mount.submission = this.submission;
			mount.disposables = this.disposables;
			mount.destroyables = this.destroyables;
			(mount.target as WidgetTarget)._lp_widget = this;
		} else {
			mount.initialTarget = mount.target.cloneNode(true) as HTMLElement;
			(mount.target as WidgetTarget)._lp_widget = this;
		}

		const header =
			mount.target.querySelector?.<HTMLElement>("[data-role='header']") ?? null;
		const submitGroup =
			mount.target.querySelector?.<HTMLElement>("[data-role='submit-group']") ??
			null;
		const submitButton =
			mount.target.querySelector?.<HTMLButtonElement>(
				'button[type="submit"]:not([data-role])',
			) ?? null;
		const error = this.error ?? null;
		const prepend = this.buildPrepend(mount);
		const append = this.buildAppend(mount);
		const html = this.buildHtml(mount);
		const options: FormControllerMountOptions = {
			target: mount.target,
			schema: mount.schema,
			submission: mount.submission,
			header,
			submitGroup,
			submitButton,
			error,
			...(html !== undefined ? { html } : {}),
			...(prepend !== undefined ? { prepend } : {}),
			...(append !== undefined ? { append } : {}),
		};
		const mountForm = new FormController(this, options);
		mount.form = mountForm;
		if (isLive) this.form = mountForm;

		await mountForm.init();

		if (mount.target.dataset?.formState) {
			mount.reviewBar = installReviewBar(this, {
				target: mount.target,
				attach: isLive,
			});
			if (isLive) this._reviewBar = mount.reviewBar;
		}
		if (
			mount.target.dataset?.migrationNotice &&
			mount.target.dataset.migrationNotice !== "[]"
		) {
			mount.migrationNotice = installMigrationNotice(this, {
				target: mount.target,
				attach: isLive,
			});
			if (isLive) this._migrationNotice = mount.migrationNotice;
		}
		if (mount.target.dataset?.formGeneration !== undefined) {
			const generation = document.createElement("input");
			generation.type = "hidden";
			generation.name = "form-generation";
			generation.value = mount.target.dataset.formGeneration;
			mount.target.append(generation);
		}
		mount.disposables.listen(
			mount.target,
			"click",
			this._click as EventListener,
		);
		mount.disposables.listen(mount.target, "input", this._syncFieldClearEvent);
		mount.disposables.listen(mount.target, "change", this._syncFieldClearEvent);
		mount.disposables.listen(
			mount.target,
			"updated",
			this._syncFieldClearEvent,
		);
		if (isLive) {
			const hasDeferredOperation =
				mount.target.matches?.("[data-operation]") ||
				mount.target.querySelector?.("[data-operation]");
			if (hasDeferredOperation) {
				const manager = await this.view?.ensureDeferredOperations?.();
				manager?.scan(mount.target);
			}
		}
		await this.afterMount(mount);
		mount.initialized = true;
		mount.loaded = mount.target.hasAttribute?.("loaded");
		mount.target.setAttribute?.("initialized", "");
		if (isLive) {
			this.initialized = mount.initialized;
			this.loaded = mount.loaded;
			this.destroyables = mount.destroyables;
			this.disposables = mount.disposables;
		}
	}

	_hasFieldValue(element: FormFieldTarget) {
		const field =
			element._lp_element ?? this.form?.renderer?.elements.get(element.id);
		if (field && "value" in field) {
			const val = (field as { value?: unknown }).value;
			if (Array.isArray(val)) return val.length > 0;
			if (val && typeof val === "object") return Object.keys(val).length > 0;
			return val !== null && val !== undefined && val !== "";
		}
		if (
			element.querySelector(
				"input[type='radio']:checked, input[type='checkbox']:checked",
			)
		) {
			return true;
		}
		const textInput = element.querySelector<
			HTMLInputElement | HTMLTextAreaElement
		>("input:not([type='radio']):not([type='checkbox']), textarea");
		if (textInput) return textInput.value !== "";
		const select = element.querySelector<HTMLSelectElement>("select");
		if (select) return select.selectedOptions.length > 0 && select.value !== "";
		return false;
	}

	_syncFieldClear(element: FormFieldTarget | null) {
		if (!element) return;
		const clearButton = element.querySelector<HTMLButtonElement>(
			"[data-role='label'] [data-role='clear']",
		);
		if (!clearButton) return;
		clearButton.hidden = !this._hasFieldValue(element);
	}

	_syncFieldClearEvent(e: Event) {
		if (this.readonly) return;
		const target = e.target as Element | null;
		const element = target?.closest<FormFieldTarget>(".form-element") ?? null;
		this._syncFieldClear(element);
	}

	_focusFieldControl(element: FormFieldTarget) {
		const field =
			element._lp_element ?? this.form?.renderer?.elements.get(element.id);
		if (field && "focus" in field && typeof field.focus === "function") {
			field.focus();
			return;
		}
		const control = element.querySelector<HTMLElement>(
			"input:not([type='hidden']):not(:disabled), textarea:not(:disabled), select:not(:disabled)",
		);
		control?.focus();
	}

	_enterFieldEdit(element: FormFieldTarget, { focus = true } = {}) {
		void withTransition(
			() => {
				element.dataset.mode = "edit";
				this._syncFieldClear(element);
				if (focus) this._focusFieldControl(element);
			},
			{ label: "form:edit-field" },
		);
	}

	_click(e: MouseEvent) {
		if (this.readonly) return;

		const target = e.target as Element | null;
		if (!target?.closest) return;

		const element = target.closest<FormFieldTarget>(".form-element");
		const roleTarget = target.closest<HTMLElement>("[data-role]");
		const role = roleTarget?.dataset.role;

		if (!element) return;

		if (role === "clear") {
			e.preventDefault();
			e.stopPropagation();
			const field =
				element._lp_element ?? this.form?.renderer?.elements.get(element.id);
			field?.clear?.();
			this._syncFieldClear(element);
			return;
		}

		if (element.dataset.mode === "read") {
			if (target.closest("a, button, input, textarea, select, summary")) return;
			if (
				target.closest("[data-role='read']") ||
				target.closest("[data-role='label']")
			) {
				e.preventDefault();
				e.stopPropagation();
				this._enterFieldEdit(element);
			}
		}
	}

	get header() {
		return this.target?.querySelector?.<HTMLElement>("[data-role='header']");
	}

	get submitGroup() {
		return this.target?.querySelector?.<HTMLElement>(
			"[data-role='submit-group']",
		);
	}

	get submitButton() {
		return this.target?.querySelector?.<HTMLButtonElement>(
			'button[type="submit"]:not([data-role])',
		);
	}

	async prepareMount({
		nextTarget,
		staged,
		beforeInit = null,
		afterInit = null,
		afterMount = null,
		schema,
		submission,
		lifecycle = new QueryLifecycle(),
	}: FormResetOptions<this> & {
		lifecycle?: QueryLifecycle;
	} = {}): Promise<PreparedFormMount | null> {
		const target =
			nextTarget ??
			((this.initialTarget || this.target).cloneNode(true) as HTMLElement);
		const token = lifecycle.begin(target, { cancelTransport: false });
		if (!token) return null;

		const visible = this.target?.dataset?.visible;
		if (visible !== undefined && target.dataset) {
			target.dataset.visible = visible;
		}

		const nextMount: MountedFormState = {
			target,
			initialTarget: null,
			form: null,
			disposables: new Disposables(),
			destroyables: [],
			initialized: false,
			loaded: this.loaded,
			reviewBar: null,
			migrationNotice: null,
			revisionBaseline: null,
			baselineSubmission: {},
			schema: schema !== undefined ? schema : this.schema,
			submission: submission !== undefined ? submission : this.submission,
			handles: staged ? { ...(staged as Record<string, unknown>) } : {},
		};

		let finalized = false;
		let committed = false;
		let discarded = false;
		const cleanup = () => {
			if (discarded || committed) return;
			discarded = true;
			this._destroyMount(nextMount);
		};

		if (lifecycle === this._resetLifecycle) {
			this._preparingMount = nextMount;
		}
		try {
			await beforeInit?.(this, nextMount);
			if (!lifecycle.isCurrent(token) || this._destroyed) return null;

			await this._initForm({ replace: false, mount: nextMount });
			if (!lifecycle.isCurrent(token) || this._destroyed) return null;

			await afterMount?.(nextMount);
			if (!lifecycle.isCurrent(token) || this._destroyed) return null;

			await afterInit?.(this, nextMount);
			if (!lifecycle.isCurrent(token) || this._destroyed) return null;

			nextMount.revisionBaseline = this._withMountSync(nextMount, () =>
				this.revisionSnapshot(),
			);
			nextMount.baselineSubmission = structuredClone(
				nextMount.form?.renderer?._packageSubmission?.() ??
					nextMount.submission ??
					{},
			);

			finalized = true;
			return {
				mount: nextMount,
				commit: () => {
					if (committed || discarded || this._destroyed) return false;
					committed = true;
					return this.commitMount(nextMount);
				},
				discard: cleanup,
			};
		} finally {
			if (!finalized) cleanup();
			if (
				lifecycle === this._resetLifecycle &&
				this._preparingMount === nextMount
			) {
				this._preparingMount = null;
			}
		}
	}

	commitMount(nextMount: MountedFormState): boolean {
		if (this._destroyed) return false;
		const previousTarget = this.target;
		const previousInert = this._replacementInert;
		this._replacementInert = null;
		const visible = previousTarget?.dataset?.visible;
		if (visible !== undefined && nextMount.target?.dataset) {
			nextMount.target.dataset.visible = visible;
		}

		this.clearUnsavedState();
		this._committingReset = true;
		try {
			this.destroy();
		} finally {
			this._committingReset = false;
		}

		if (previousTarget && previousTarget !== nextMount.target) {
			if (previousInert != null) previousTarget.inert = previousInert;
			previousTarget.replaceWith(nextMount.target);
		}

		this._mount = nextMount;
		this.initialTarget = nextMount.initialTarget;
		this.form = nextMount.form;
		this.initialized = nextMount.initialized;
		this.loaded = nextMount.loaded;
		this.schema = nextMount.schema;
		this.submission = nextMount.submission;
		this.disposables = nextMount.disposables;
		this.destroyables = nextMount.destroyables;
		this._reviewBar = nextMount.reviewBar;
		this._migrationNotice = nextMount.migrationNotice;
		this._revisionBaseline = nextMount.revisionBaseline;
		this._baselineSubmission = nextMount.baselineSubmission;
		this._deferredOperation = nextMount.target?.dataset?.operation || null;

		this.rebindTarget(nextMount.target);
		nextMount.form?.releaseMountOverrides?.();
		if (previousInert != null) this.target.inert = previousInert;

		if (this.target?.dataset?.migrationNotice === undefined) {
			this.syncState.migrationNotice = [];
		}
		hydrateFormSyncState(this.syncState, this.target, {
			preserveOperation: true,
		});
		if (this.target?.querySelector?.("[lp-edited-marker]")) {
			renderBanner(this);
		}

		const hasDeferredOperation = Boolean(
			this.target?.matches?.("[data-operation]") ||
				this.target?.querySelector?.("[data-operation]"),
		);
		if (hasDeferredOperation) {
			const liveTarget = this.target;
			if (this.view?.DeferredOperations?.scan) {
				this.view.DeferredOperations.scan(liveTarget);
			} else {
				void this.view?.ensureDeferredOperations?.().then((manager) => {
					if (!this._destroyed && this.target === liveTarget) {
						manager?.scan(liveTarget);
					}
				});
			}
		}

		this.onAfterMountCommit(nextMount);
		return true;
	}

	async prepareReset(options: FormResetOptions<this> = {}) {
		if (this._preparingReset) return this._preparingReset;
		if (this._preparedReset) return;
		const pending = this._prepareReset(options);
		this._preparingReset = pending;
		try {
			await pending;
		} finally {
			if (this._preparingReset === pending) this._preparingReset = null;
		}
	}

	async _prepareReset(options: FormResetOptions<this> = {}) {
		if (this._preparedReset) return;
		const prepared = await this.prepareMount({
			...options,
			lifecycle: this._resetLifecycle,
		});
		if (prepared) {
			this._preparedReset = prepared;
		}
	}

	commitReset() {
		const prepared = this._preparedReset;
		if (!prepared) return false;
		this._preparedReset = null;
		return prepared.commit();
	}

	discardPreparedReset() {
		this._resetLifecycle.invalidate();
		if (this._preparingMount) {
			const preparing = this._preparingMount;
			this._preparingMount = null;
			this._destroyMount(preparing);
		}
		if (this._preparedReset) {
			const prepared = this._preparedReset;
			this._preparedReset = null;
			prepared.discard();
		}
	}

	_destroyMount(mount: MountedFormState) {
		mount.disposables?.dispose();
		mount.reviewBar?.destroy();
		mount.reviewBar = null;
		mount.migrationNotice?.destroy();
		mount.migrationNotice = null;
		mount.form?.destroy?.();
		mount.form = null;
		if (Array.isArray(mount.destroyables)) {
			const items = mount.destroyables;
			mount.destroyables = [];
			for (const destroyable of items) {
				try {
					destroyable?.destroy?.();
				} catch (error) {
					captureError(error);
				}
			}
		}
		mount.handles = {};
		const target = mount.target as WidgetTarget | null | undefined;
		if (target && target !== this.target && target._lp_widget === this) {
			delete target._lp_widget;
		}
	}

	async reset() {
		await this.prepareReset();
		this.commitReset();
	}

	setEntityMetadata() {
		const pageTitle = document.querySelector(
			"[data-nav='view'] [data-role='title']",
		);

		const name =
			this.target.querySelector<HTMLInputElement>("[name='name']")?.value ||
			this.target.dataset.name ||
			"";

		if (pageTitle && pageTitle.textContent !== name)
			pageTitle.textContent = name;
	}

	created(response?: RequestResult): void;
	created() {
		this._created = true;
	}

	success() {
		this._success = true;
	}

	_parseResponseMount(
		response: FormRevisionResponse,
		{ clone = true }: { clone?: boolean } = {},
	): ParsedResponseMount {
		const updatedTarget =
			(response.html || null)?.querySelector<HTMLElement>(
				`[data-widget='${this.name}']`,
			) ?? null;
		const ownsRendererState =
			!updatedTarget ||
			[updatedTarget, this.target, this.initialTarget].some(
				(target) =>
					target?.hasAttribute?.("data-schema") ||
					target?.hasAttribute?.("data-submission"),
			);
		const baseTarget = updatedTarget ?? this.initialTarget ?? this.target;
		const nextTarget = baseTarget
			? clone
				? (baseTarget.cloneNode(true) as HTMLElement)
				: baseTarget
			: null;

		const hasSchema = ownsRendererState && Object.hasOwn(response, "schema");
		const schema = hasSchema
			? (response.schema as FormSchema | null)
			: this.schema;
		const hasSubmission =
			ownsRendererState && Object.hasOwn(response, "submission");
		const submission = hasSubmission
			? (response.submission as FormSubmission | null)
			: this.submission;

		let operationToLock: FormReviewOperation | null = null;
		let formStateJson: string | null = null;
		if (ownsRendererState && Object.hasOwn(response, "form_state")) {
			const formState = (response.form_state ?? {}) as FormReviewState;
			const operation =
				currentReviewOperation(this, formState.operation) ?? null;
			formStateJson = JSON.stringify({
				...formState,
				operation,
			});
			if (operation?.key) {
				operationToLock = operation;
			}
		}

		const generation =
			ownsRendererState &&
			Object.hasOwn(response, "generation") &&
			response.generation !== null &&
			response.generation !== undefined
				? String(response.generation)
				: null;
		const migrationNoticeJson =
			ownsRendererState &&
			Object.hasOwn(response, "migration_notice") &&
			response.migration_notice !== null &&
			response.migration_notice !== undefined
				? JSON.stringify(response.migration_notice)
				: null;

		if (nextTarget?.dataset) {
			if (formStateJson !== null) {
				nextTarget.dataset.formState = formStateJson;
			}
			if (operationToLock?.key) {
				const isFormChange =
					operationToLock.blocks_edit === true ||
					operationToLock.scope === "form-change" ||
					operationToLock.type === "form-change";
				nextTarget.dataset.operation = operationToLock.key;
				nextTarget.dataset.operationRevision = String(
					operationToLock.revision ?? 0,
				);
				nextTarget.dataset.operationScope = operationToLock.scope || "";
				if (isFormChange) nextTarget.dataset.deferredLock = "form";
				else delete nextTarget.dataset.deferredLock;
			}
			if (generation !== null) {
				nextTarget.dataset.formGeneration = generation;
			}
			if (migrationNoticeJson !== null) {
				nextTarget.dataset.migrationNotice = migrationNoticeJson;
			}
		}

		return {
			updatedTarget,
			nextTarget,
			ownsRendererState,
			hasSchema,
			schema,
			hasSubmission,
			submission,
			deferredOperation:
				operationToLock?.key ??
				updatedTarget?.dataset?.operation ??
				nextTarget?.dataset?.operation ??
				null,
			operationToLock,
		};
	}

	updated(response: FormRevisionResponse) {
		const parsed = this._parseResponseMount(response, { clone: false });
		if (parsed.updatedTarget) {
			this.initialTarget = parsed.updatedTarget;
			this._deferredOperation = parsed.updatedTarget.dataset?.operation || null;
			this._updated = true;
			this._replacementVersion = (this._replacementVersion || 0) + 1;
		}
		if (parsed.hasSchema) {
			this.schema = parsed.schema;
		}
		if (parsed.hasSubmission) {
			this.submission = parsed.submission;
		}
		if (parsed.operationToLock?.key) {
			this.lockDeferredOperation({
				operation: parsed.operationToLock.key,
				revision: parsed.operationToLock.revision,
				scope: parsed.operationToLock.scope,
				blocks_edit: parsed.operationToLock.blocks_edit,
				status: parsed.operationToLock,
			});
		}
	}

	async prereconcile() {
		if (!this._updated || this._prereconcileRunner.destroyed) return;
		if (
			!this._prereconcileRunner.active &&
			this._preparedReset?.version === this._replacementVersion
		) {
			return;
		}
		if (!this._prereconcileRunner.active) {
			this._replacementInert ??= Boolean(this.target.inert);
			this.target.inert = true;
		}
		try {
			await this._prereconcileRunner.run(this._replacementVersion);
		} catch (error) {
			this._restoreInteractivity();
			throw error;
		}
	}

	_restoreInteractivity() {
		if (this._replacementInert == null) return;
		this.target.inert = this._replacementInert;
		this._replacementInert = null;
	}

	postreconcile() {
		const updated = this._updated;
		if (!this._created && !updated) return;
		if (
			updated &&
			(this._prereconcileRunner.active ||
				(this._preparedReset?.version !== undefined &&
					this._preparedReset.version !== this._replacementVersion))
		) {
			this.modified = true;
			return;
		}

		this._created = false;
		this._updated = false;

		if (updated) {
			this.commitReset();
			this._restoreInteractivity();
			if (this.visible) this.target.dataset.visible = "true";
		}

		if (this._success) {
			this.form?.success();
			this._success = false;
		}
	}

	destroy() {
		const liveMount = this._mount;
		if (this._committingReset) {
			if (liveMount) {
				liveMount.form = this.form;
				liveMount.reviewBar = this._reviewBar;
				liveMount.migrationNotice = this._migrationNotice;
				liveMount.destroyables = this.destroyables;
				liveMount.disposables = this.disposables;
				this._destroyMount(liveMount);
			} else {
				this.disposables?.dispose();
				this._reviewBar?.destroy();
				this._migrationNotice?.destroy();
				this.form?.destroy();
				for (const destroyable of this.destroyables ?? []) {
					destroyable?.destroy?.();
				}
			}
			this._reviewBar = null;
			this._migrationNotice = null;
			this.form = null;
			this.destroyables = [];
			return;
		}
		this.discardPreparedReset();
		this._restoreInteractivity();
		if (liveMount) {
			liveMount.form = this.form;
			liveMount.reviewBar = this._reviewBar;
			liveMount.migrationNotice = this._migrationNotice;
			liveMount.destroyables = this.destroyables;
			liveMount.disposables = this.disposables;
			this._destroyMount(liveMount);
		} else {
			this._reviewBar?.destroy();
			this._migrationNotice?.destroy();
			this.form?.destroy();
		}
		this._reviewBar = null;
		this._migrationNotice = null;
		this.form = null;
		this.destroyables = [];
		this._resetLifecycle.destroy();
		this._prereconcileRunner.destroy();
		super.destroy();
	}

	showError(error: string) {
		this.form?.showError(error);
	}
}
