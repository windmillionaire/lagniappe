import type { RequestResult } from "../types/api";
import type {
	CapturedFormState,
	FormControlSelection,
	FormSchema,
	FormSubmission,
} from "../types/forms";
import {
	deleteOfflineMutations,
	getOfflineMutations,
	type StoredOfflineMutation,
	setOfflineMutation,
} from "./offline.ts";
import { offlineHeaders } from "./offlineOwner.ts";
import { request } from "./request.ts";
import { withTransition } from "./transitions.ts";

type FinalizableElement = Element & {
	_lp_component?: { destroy?(): void };
};

type MutationFields = CapturedFormState["fields"];
type MutationFile = Omit<CapturedFormState["files"][number], "type"> & {
	type?: string;
};

interface MutationState {
	kind?: string | null;
	client_key?: string | null;
	target_key?: string | null;
	fingerprint?: string | null;
	modified?: string | null;
	fields?: MutationFields | null;
	files?: MutationFile[] | null;
}

export interface OfflineMutationRecord
	extends StoredOfflineMutation,
		MutationState {
	action?: string | null;
	method?: string | null;
	route: string;
	created_at?: number | null;
	// Reconciliation owns interpretation of historical form snapshots.
	renderer_schema?: unknown;
	renderer_submission?: unknown;
	form_controls?: unknown;
	conflictResponse?: RequestResult;
}

interface QueueInput extends MutationState {
	id?: string;
	action?: string;
	method?: string;
	route: string;
	data?: FormData;
	created_at?: number;
	renderer_schema?: FormSchema | null;
	renderer_submission?: FormSubmission | null;
	form_controls?: FormControlSelection[] | null;
}

interface OfflineSubmissionContext {
	action: "create" | "update";
	queue: OfflineQueue;
	component: QueueComponent;
	data: FormData;
	method: "POST" | "PUT";
	route: string;
	widget: QueueWidget;
}

export interface QueueContext {
	phase: "queued" | "conflict" | "replayed" | "cancelled";
	queue: OfflineQueue;
	record: OfflineMutationRecord;
	response?: RequestResult;
}

type Handler = (context: QueueContext) => unknown;

interface QueueWidget {
	key?: string | null;
	target?: HTMLElement | null;
	component?: Pick<QueueComponent, "formData"> | null;
	formData?: FormData | null;
	form?: { renderer?: { _packageSubmission?(): FormSubmission } | null } | null;
	schema?: FormSchema | null;
	handleOfflineQueue?: Handler;
	offline?(
		context: OfflineSubmissionContext,
	):
		| Partial<QueueInput>
		| null
		| undefined
		| Promise<Partial<QueueInput> | null | undefined>;
}

interface QueueComponent {
	name: string;
	elt: HTMLElement;
	active?: QueueWidget | { standalone: boolean; target?: never } | null;
	formData?: FormData | null;
	widgets: Partial<Record<string, QueueWidget>>;
	loadWidget(name: string): Promise<QueueWidget | null | undefined>;
}

interface QueueWatcher {
	invalidate?(key?: string | null): unknown;
}

interface QueueView {
	online: boolean;
	components: Record<string, Pick<QueueComponent, "widgets">>;
	elt?: HTMLElement | null;
	getComponent(element: HTMLElement | null): QueueComponent | null;
	resolveTarget?(
		spec: string | null | undefined,
		options?: { currentComponent?: QueueComponent | null },
	): { component: QueueComponent; widgetName: string } | null;
	EditWatcher?: QueueWatcher | null;
	ensureEditWatcher?(): Promise<QueueWatcher | null>;
}

interface QueuedResponse {
	ok: boolean;
	html?: Document;
	removed?: boolean;
}

interface ReplayResponseFields {
	already_running?: boolean;
}

type QueueMatch =
	| Partial<OfflineMutationRecord>
	| ((record: OfflineMutationRecord) => boolean)
	| string
	| null;

const REPLAY_RESULT = Object.freeze({
	BLOCKED: "blocked",
	COMPLETED: "completed",
	REBASED: "rebased",
});

type ReplayResult =
	| { state: typeof REPLAY_RESULT.BLOCKED | typeof REPLAY_RESULT.COMPLETED }
	| { state: typeof REPLAY_RESULT.REBASED; record: OfflineMutationRecord };

function isRecord(value: unknown): value is Record<string, unknown> {
	return value !== null && typeof value === "object" && !Array.isArray(value);
}

function isOptionalText(value: unknown) {
	return value === undefined || value === null || typeof value === "string";
}

function isMutationFile(value: unknown): value is MutationFile {
	return (
		isRecord(value) &&
		typeof value.name === "string" &&
		value.file instanceof Blob &&
		typeof value.filename === "string" &&
		(value.type === undefined || typeof value.type === "string")
	);
}

function isOfflineMutation(
	record: StoredOfflineMutation,
): record is OfflineMutationRecord {
	return (
		isOptionalText(record.action) &&
		isOptionalText(record.method) &&
		typeof record.route === "string" &&
		(record.created_at == null || typeof record.created_at === "number") &&
		isOptionalText(record.kind) &&
		isOptionalText(record.client_key) &&
		isOptionalText(record.target_key) &&
		isOptionalText(record.fingerprint) &&
		isOptionalText(record.modified) &&
		(record.fields == null ||
			(Array.isArray(record.fields) &&
				record.fields.every(
					(value: unknown) =>
						Array.isArray(value) &&
						typeof value[0] === "string" &&
						typeof value[1] === "string",
				))) &&
		(record.files == null ||
			(Array.isArray(record.files) && record.files.every(isMutationFile))) &&
		record.conflictResponse === undefined
	);
}

function selectedFormControl(control: Element): FormControlSelection | null {
	if (control.closest?.(".form-element") || !("_lp_combobox" in control)) {
		return null;
	}
	const combobox = control._lp_combobox;
	if (
		!isRecord(combobox) ||
		typeof combobox.name !== "string" ||
		!combobox.name
	) {
		return null;
	}
	const { name, values } = combobox;
	const options: unknown[] = Array.isArray(combobox.options)
		? combobox.options
		: [];
	return {
		name,
		options: options.filter(
			(option): option is object =>
				isRecord(option) && values instanceof Set && values.has(option.id),
		),
	};
}

function createId() {
	if (globalThis.crypto?.randomUUID) return globalThis.crypto.randomUUID();
	return `offline-mutation-${Date.now()}-${Math.random().toString(16).slice(2)}`;
}

function elementResponse(element?: Node | null): QueuedResponse {
	const html = document.implementation.createHTMLDocument("");
	if (element) html.body.appendChild(element);
	return {
		ok: true,
		html,
	};
}

function serializeFormData(data: FormData) {
	const fields: MutationFields = [];
	const files: MutationFile[] = [];

	for (const [name, value] of data.entries()) {
		if (value instanceof File) {
			if (value.size > 0 && value.name) {
				files.push({
					name,
					file: value,
					filename: value.name,
					type: value.type,
				});
			}
		} else {
			fields.push([name, value]);
		}
	}

	return { fields, files };
}

function formDataFromRecord(record: OfflineMutationRecord) {
	const data = new FormData();
	for (const [name, value] of record.fields || []) {
		data.append(name, value);
	}
	for (const file of record.files || []) {
		data.append(file.name, file.file, file.filename);
	}
	if (record.method !== "DELETE") {
		data.set("offline", "True");
		if (record.fingerprint) {
			data.set("offline-fingerprint", record.fingerprint);
		}
		if (record.action === "create" && record.id) {
			data.set("offline-id", record.id);
		}
	}
	return data;
}

function field(record: Pick<MutationState, "fields">, name: string) {
	return (record.fields || []).find(([key]) => key === name)?.[1] || "";
}

export class OfflineQueue {
	declare view: QueueView;
	declare records: OfflineMutationRecord[];
	declare _replaying: boolean;
	declare _replayPromise: Promise<number> | null;
	declare _destroyed: boolean;

	constructor(view: QueueView) {
		this.view = view;
		this.records = [];
		this._replaying = false;
		this._replayPromise = null;
		this._destroyed = false;
	}

	async init() {
		if (this._destroyed) return;
		const records = (await getOfflineMutations()).filter(isOfflineMutation);
		if (this._destroyed) return;
		this.records = records;
	}

	get widgets() {
		return Object.values(this.view.components).flatMap((component) => {
			return Object.values(component.widgets).filter(
				(widget) => widget !== undefined,
			);
		});
	}

	get targets() {
		return this.widgets.filter(
			(widget) => typeof widget?.handleOfflineQueue === "function",
		);
	}

	async _dispatch(
		context: QueueContext,
		targets: (QueueWidget | Handler)[] = this.targets,
	) {
		if (this._destroyed) return [];
		return Promise.all(
			[...new Set(targets)].filter(Boolean).map(async (target) => {
				if (typeof target === "function") return target(context);
				return target.handleOfflineQueue?.(context);
			}),
		);
	}

	/**
	 * A task form can mount after the first reconnect replay found its conflict.
	 * Give that form the retained record instead of requiring another replay.
	 *
	 */
	async presentFor(target?: QueueWidget | null) {
		if (
			this._destroyed ||
			!target?.key ||
			typeof target.handleOfflineQueue !== "function"
		)
			return;
		const record = this._sortedRecords().find(
			(candidate) => candidate.target_key === target.key,
		);
		if (!record) return;
		await this._dispatch(
			{
				phase: record.conflictResponse ? "conflict" : "queued",
				queue: this,
				record,
				response: record.conflictResponse,
			},
			[target],
		);
	}

	_responseFromResults(results: unknown[]) {
		return results.find(
			(result): result is QueuedResponse =>
				isRecord(result) &&
				typeof result.ok === "boolean" &&
				(result.html === undefined || result.html instanceof Document) &&
				(result.removed === undefined || typeof result.removed === "boolean"),
		);
	}

	async queueSubmit(
		component: QueueComponent,
		data: FormData,
		route: string,
		method: "POST" | "PUT" = "POST",
	) {
		const widget = component.active;
		const target = widget?.target;
		if (
			!widget ||
			"standalone" in widget ||
			!target?.hasAttribute("lp-offline")
		)
			return null;
		if (typeof widget.offline !== "function") return null;

		await this._destinationWidget(component);

		const action = method === "POST" ? "create" : "update";
		const partial = await widget.offline({
			action,
			queue: this,
			component,
			data,
			method,
			route,
			widget,
		});
		if (!partial) return null;
		const fingerprint =
			partial.fingerprint ??
			target.closest?.<HTMLElement>("[lp-entity]")?.dataset?.fingerprint ??
			this.view.elt?.dataset?.fingerprint ??
			null;
		const modified =
			partial.modified ??
			target.closest?.<HTMLElement>("[lp-entity]")?.dataset?.modified ??
			this.view.elt?.dataset?.modified ??
			null;
		const rendererSubmission =
			partial.renderer_submission ??
			widget.form?.renderer?._packageSubmission?.() ??
			null;
		const formControls = Array.from(
			target.querySelectorAll?.("[data-combobox-id]") || [],
		)
			.map(selectedFormControl)
			.filter((control) => control !== null);

		const result = await this.queue({
			action,
			method,
			route,
			data,
			...partial,
			fingerprint,
			modified,
			renderer_submission: rendererSubmission,
			renderer_schema: partial.renderer_schema ?? widget.schema ?? null,
			form_controls: formControls,
		});

		return result.response
			? { ...result.response, queued: true }
			: { ok: true, queued: true };
	}

	async _destinationWidget(component: QueueComponent) {
		const destination = component.active?.target?.dataset.destination;
		if (!destination) return null;

		let destinationComponent: QueueComponent | null = null;
		let widgetName = "";
		if (typeof this.view.resolveTarget === "function") {
			const resolved = this.view.resolveTarget(destination, {
				currentComponent: component,
			});
			destinationComponent = resolved?.component ?? null;
			widgetName = resolved?.widgetName ?? "";
		} else {
			const [componentId, targetWidget] = destination.split(":");
			widgetName = targetWidget ?? "";
			if (componentId && widgetName) {
				const componentElt =
					componentId === component.name
						? component.elt
						: document.getElementById(componentId);
				destinationComponent = this.view.getComponent(componentElt);
			}
		}
		if (!destinationComponent || !widgetName) return null;

		return (
			destinationComponent.widgets[widgetName] ||
			(await destinationComponent.loadWidget(widgetName))
		);
	}

	replay(): Promise<number> {
		if (this._destroyed || !this.view.online) return Promise.resolve(0);
		if (this._replayPromise) return this._replayPromise;

		this._replaying = true;
		const pending = this._runReplay().finally(() => {
			this._replaying = false;
			if (this._replayPromise === pending) this._replayPromise = null;
		});
		this._replayPromise = pending;
		return pending;
	}

	async _runReplay(): Promise<number> {
		let completed = 0;
		for (const record of this._sortedRecords()) {
			if (this._destroyed) return completed;
			let current = record;
			while (current) {
				if (this._destroyed) return completed;
				const result = await this._replayRecord(current);
				if (this._destroyed) return completed;
				if (result.state === REPLAY_RESULT.REBASED) {
					current = result.record;
					continue;
				}
				if (result.state === REPLAY_RESULT.BLOCKED) return completed;
				if (result.state === REPLAY_RESULT.COMPLETED) {
					completed += 1;
					break;
				}
				throw new TypeError(`Unknown replay result: ${result.state}`);
			}
		}
		return completed;
	}

	async _replayRecord(record: OfflineMutationRecord): Promise<ReplayResult> {
		const response = await this._send(record);
		if (
			record.kind === "task" &&
			record.action === "complete" &&
			response?.status === 409 &&
			response.code === "stale_occurrence"
		) {
			// Reapplying this command to the new occurrence would complete it.
			await this.cancel(record.id);
			return { state: REPLAY_RESULT.COMPLETED };
		}
		if (response?.conflict_kind === "lock" || response?.already_running) {
			return { state: REPLAY_RESULT.BLOCKED };
		}
		if (response?.conflict) {
			if (this._destroyed) return { state: REPLAY_RESULT.BLOCKED };
			const attemptedFingerprint = record.fingerprint;
			record.conflictResponse = response;
			await this._dispatch({
				phase: "conflict",
				queue: this,
				record,
				response,
			});
			if (this._destroyed) return { state: REPLAY_RESULT.BLOCKED };
			const rebased = this.records.find((queued) => queued.id === record.id);
			if (!rebased || rebased.fingerprint === attemptedFingerprint) {
				return { state: REPLAY_RESULT.BLOCKED };
			}
			return { state: REPLAY_RESULT.REBASED, record: rebased };
		}
		if (!response?.ok || response.error) {
			return { state: REPLAY_RESULT.BLOCKED };
		}

		await deleteOfflineMutations([record.id]);
		this.records = this.records.filter((queued) => queued.id !== record.id);
		if (this._destroyed) return { state: REPLAY_RESULT.COMPLETED };
		const targets = this.targets;
		const mountedUpdateTargets =
			record.method === "PUT"
				? this._mountedUpdateTargets(record, targets)
				: [];
		await this._finalize(record, response);
		if (this._destroyed) return { state: REPLAY_RESULT.COMPLETED };
		await this._dispatch(
			{
				phase: "replayed",
				queue: this,
				record,
				response,
			},
			targets.filter((target) => !mountedUpdateTargets.includes(target)),
		);
		if (record.method === "PUT") {
			await this._pollMountedUpdate(record, mountedUpdateTargets);
		}
		return { state: REPLAY_RESULT.COMPLETED };
	}

	_mountedUpdateTargets(record: OfflineMutationRecord, targets = this.targets) {
		return targets.filter(
			(target) =>
				target?.key === record.target_key &&
				target.target?.matches?.("form[data-widget]"),
		);
	}

	async _pollMountedUpdate(
		record: OfflineMutationRecord,
		targets = this._mountedUpdateTargets(record),
	) {
		if (!targets.length) return;
		const watcher =
			this.view.EditWatcher || (await this.view.ensureEditWatcher?.());
		await watcher?.invalidate?.(record.target_key);
	}

	async rebaseSubmit(
		record: OfflineMutationRecord | null,
		widget: QueueWidget | null,
		{
			fingerprint,
			modified,
		}: Pick<MutationState, "fingerprint" | "modified"> = {},
	) {
		if (!record?.id || !widget) return null;
		const data = widget.component?.formData ?? widget.formData;
		if (!(data instanceof FormData)) return null;

		const serialized = serializeFormData(data);
		const currentFileNames = new Set(serialized.files.map((file) => file.name));
		serialized.files.push(
			...(record.files || []).filter(
				(file) => !currentFileNames.has(file.name),
			),
		);
		const rebased = {
			...record,
			fingerprint: fingerprint || record.fingerprint || null,
			modified: modified || record.modified || null,
			renderer_submission:
				widget.form?.renderer?._packageSubmission?.() ??
				record.renderer_submission ??
				null,
			renderer_schema: widget.schema ?? record.renderer_schema ?? null,
			fields: serialized.fields,
			files: serialized.files,
		};
		delete rebased.conflictResponse;

		await this._store(rebased);
		await this._dispatch({
			phase: "queued",
			queue: this,
			record: rebased,
		});
		return rebased;
	}

	async queue(record: QueueInput) {
		const queued = this._queuedRecord(record);
		await this._store(queued);
		const results = await this._dispatch({
			phase: "queued",
			queue: this,
			record: queued,
		});
		return {
			record: queued,
			response: this._responseFromResults(results),
		};
	}

	_queuedRecord(record: QueueInput): OfflineMutationRecord {
		const id = record.id || createId();
		const serialized = record.data
			? serializeFormData(record.data)
			: {
					fields: record.fields || [],
					files: record.files || [],
				};
		return {
			id,
			action:
				record.action || (record.method === "DELETE" ? "delete" : "submit"),
			kind: record.kind,
			method: record.method || "POST",
			route: record.route,
			client_key:
				record.client_key ||
				(record.action === "create" ? `offline:${id}` : null),
			target_key: record.target_key,
			fingerprint: record.fingerprint || null,
			modified: record.modified || null,
			renderer_submission: record.renderer_submission ?? null,
			renderer_schema: record.renderer_schema ?? null,
			form_controls: record.form_controls || [],
			fields: serialized.fields,
			files: serialized.files,
			created_at: record.created_at || Date.now(),
		};
	}

	response(element?: Node | null) {
		return elementResponse(element);
	}

	field(record: Pick<MutationState, "fields">, name: string) {
		return field(record, name);
	}

	recordsFor({
		kind = null,
		action = null,
	}: {
		kind?: string | null;
		action?: string | null;
	} = {}) {
		return this._sortedRecords().filter((record) => {
			if (kind && record.kind !== kind) return false;
			if (action && record.action !== action) return false;
			return true;
		});
	}

	async cancel(match?: QueueMatch) {
		const records = this.records.filter((record) => {
			return this._recordMatches(record, match);
		});
		if (records.length === 0) return [];

		await deleteOfflineMutations(records.map((record) => record.id));
		const ids = new Set(records.map((record) => record.id));
		this.records = this.records.filter((record) => !ids.has(record.id));
		await Promise.all(
			records.map((record) => {
				return this._dispatch({
					phase: "cancelled",
					queue: this,
					record,
				});
			}),
		);
		return records;
	}

	_recordMatches(record: OfflineMutationRecord, match?: QueueMatch) {
		if (typeof match === "function") return match(record);
		if (typeof match === "string") {
			return [record.id, record.client_key, record.target_key].includes(match);
		}
		if (!match || typeof match !== "object") return false;

		return Object.entries(match).every(([key, value]) => record[key] === value);
	}

	async _store(record: OfflineMutationRecord) {
		await setOfflineMutation(record);
		this.records = [
			...this.records.filter((existing) => existing.id !== record.id),
			record,
		];
	}

	_sortedRecords() {
		return this.records.toSorted(
			(a, b) => Number(a.created_at) - Number(b.created_at),
		);
	}

	async _send(record: OfflineMutationRecord) {
		const headers = offlineHeaders();
		if (record.method === "DELETE")
			return request.delete<ReplayResponseFields>(record.route, undefined, {
				requestHeaders: headers,
			});

		const data = formDataFromRecord(record);
		if (record.method === "PUT") {
			return request.put<ReplayResponseFields>(record.route, data, {
				requestHeaders: headers,
				acknowledgeEntities: false,
			});
		}
		return request.post<ReplayResponseFields>(record.route, data, { headers });
	}

	async _finalize(record: OfflineMutationRecord, response: RequestResult) {
		const key =
			record.action === "create" ? record.client_key : record.target_key;
		if (!key) return;
		const current = document.querySelector<FinalizableElement>(
			`[data-key="${key}"]`,
		);
		if (!current) return;

		if (record.action === "create") {
			const html = response.html || undefined;
			const replacement = html?.querySelector("li,[lp-entity]");
			if (replacement) {
				await withTransition(
					() => {
						if (
							this._destroyed ||
							("isConnected" in current && !current.isConnected)
						)
							return;
						current._lp_component?.destroy?.();
						current.replaceWith(replacement);
					},
					{ label: "offline:finalize-replace" },
				);
			} else if (response.removed) {
				await withTransition(
					() => {
						if (
							this._destroyed ||
							("isConnected" in current && !current.isConnected)
						)
							return;
						current._lp_component?.destroy?.();
						current.remove();
					},
					{ label: "offline:finalize-remove" },
				);
			}
			return;
		}

		if (record.action === "complete" || record.action === "delete") {
			await withTransition(
				() => {
					if (
						this._destroyed ||
						("isConnected" in current && !current.isConnected)
					)
						return;
					current._lp_component?.destroy?.();
					current.remove();
				},
				{ label: `offline:finalize-${record.action}` },
			);
		}
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		this._replaying = false;
		this._replayPromise = null;
		this.records = [];
	}
}
