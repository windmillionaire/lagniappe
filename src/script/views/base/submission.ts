import { connectivity } from "../../shared/connectivity.ts";
import { captureError } from "../../shared/errors.ts";
import { request } from "../../shared/request.ts";
import { withTransition } from "../../shared/transitions.ts";
import type { RequestResult } from "../../types/api";
import type {
	FormReviewOperation,
	FormRevisionFields,
} from "../../types/forms";
import type { LoadedWidget } from "../../types/widgets";
import type { FormWidget } from "../../widgets/base/formWidget.ts";
import type ViewComponent from "./component.ts";
import { type default as Core, handleResponseEnvelope } from "./core.ts";

interface SubmitAction {
	role?: string;
	route?: string;
	update?: boolean;
	onSettled?(): void;
}

export type ViewSubmitEvent = SubmitEvent | CustomEvent<SubmitAction>;

type SubmissionFields = FormRevisionFields & {
	already_running: boolean;
	background: boolean;
	blocks_edit: boolean;
	deferred: boolean;
	form_revision: string;
	locked: boolean;
	message: string;
	notification: string | null;
	operation: string | null;
	revision: number | string;
	scope: string;
};

type SubmissionResponse = RequestResult<SubmissionFields>;
type Submitter = HTMLElement & { disabled: boolean };

interface SubmitterLease {
	submitter: Submitter;
	released: boolean;
}

function getSubmissionWidget(component: ViewComponent): LoadedWidget | null {
	const { active } = component;
	if (active) {
		return !("standalone" in active) ? active : null;
	}
	const unsaved = Object.values(component.widgets ?? {}).find(
		(widget): widget is LoadedWidget =>
			Boolean(
				widget &&
					!("standalone" in widget) &&
					widget.unsavedState === true &&
					widget.target?.isConnected,
			),
	);
	return unsaved ?? null;
}

function isRevisionWidget(
	widget: LoadedWidget | null,
): widget is LoadedWidget & FormWidget {
	return Boolean(
		widget &&
			"revisionSnapshot" in widget &&
			typeof widget.revisionSnapshot === "function",
	);
}

function isOperationStatus(value: unknown): value is FormReviewOperation {
	return Boolean(
		value &&
			typeof value === "object" &&
			"key" in value &&
			typeof value.key === "string",
	);
}

function isSubmitter(
	element: HTMLElement | null | undefined,
): element is Submitter {
	return Boolean(
		element && "disabled" in element && typeof element.disabled === "boolean",
	);
}

function isLockConflict(response: SubmissionResponse | undefined): boolean {
	return Boolean(
		response &&
			(response.conflict_kind === "lock" || response.already_running === true),
	);
}

function isSubmitTarget(target: EventTarget | null): target is Element {
	return Boolean(
		target && "closest" in target && typeof target.closest === "function",
	);
}

/**
 * Coordinates the view-scoped form submission lifecycle.
 *
 */
export class SubmissionManager {
	declare view: Core | null;
	declare activeSubmitters: Map<Submitter, Set<SubmitterLease>>;

	constructor(view: Core) {
		this.view = view;
		this.activeSubmitters = new Map();
		this.submit = this.submit.bind(this);
	}

	_acquireSubmitter(submitter: Submitter | null): SubmitterLease | null {
		if (!submitter) return null;
		const lease: SubmitterLease = { submitter, released: false };
		let leases = this.activeSubmitters.get(submitter);
		if (!leases) {
			leases = new Set();
			this.activeSubmitters.set(submitter, leases);
		}
		leases.add(lease);
		submitter.disabled = true;
		return lease;
	}

	_releaseSubmitter(lease: SubmitterLease | null | undefined) {
		if (!lease || lease.released) return;
		lease.released = true;
		const leases = this.activeSubmitters.get(lease.submitter);
		if (leases) {
			leases.delete(lease);
			if (leases.size === 0) {
				this.activeSubmitters.delete(lease.submitter);
				lease.submitter.disabled = false;
			}
		}
		this._syncOfflineSubmitStates();
	}

	_clearAllSubmitters() {
		for (const [submitter, leases] of this.activeSubmitters) {
			for (const lease of leases) lease.released = true;
			submitter.disabled = false;
		}
		this.activeSubmitters.clear();
		this._syncOfflineSubmitStates();
	}

	_syncOfflineSubmitStates() {
		for (const component of Object.values(this.view?.components ?? {})) {
			for (const widget of Object.values(component.widgets)) {
				widget.form?.syncOfflineState?.();
			}
		}
	}

	async submit(event: ViewSubmitEvent) {
		const view = this.view;
		if (!view) return;
		const detail = "detail" in event ? event.detail : undefined;
		const submitForm = isSubmitTarget(event.target) ? event.target : null;
		const component = view.getComponent(submitForm);
		if (!component) {
			captureError(new Error("No component found"), event.target);
			detail?.onSettled?.();
			return;
		}

		event.preventDefault();
		event.stopPropagation();

		const expectedActive = component.active;
		const submitWidget = getSubmissionWidget(component);
		const settle = () => {
			submitWidget?.onSubmitSettled?.();
			detail?.onSettled?.();
		};
		const route = detail?.route || component.route;
		const submitter = "submitter" in event ? event.submitter : null;
		const restoreTask =
			detail?.role === "save-toggle" || detail?.role === "complete-toggle";

		const isCreate = Boolean(submitWidget?.target?.hasAttribute("lp-create"));
		const isUpdate = Boolean(
			detail?.update || submitWidget?.target?.hasAttribute("lp-update"),
		);
		const candidateFallback =
			isCreate || isUpdate ? submitWidget?.form?.submitButton : null;
		const fallbackButton =
			isSubmitter(candidateFallback) && !candidateFallback.disabled
				? candidateFallback
				: null;
		const lease = this._acquireSubmitter(
			isSubmitter(submitter) ? submitter : fallbackButton,
		);
		if (submitWidget?.form?.syncOfflineState?.()) {
			this._releaseSubmitter(lease);
			if (restoreTask) component.enable?.();
			settle();
			return;
		}

		let prepared: boolean | undefined;
		try {
			prepared = await submitWidget?.prepareSubmit?.({
				route,
				submitter,
			});
		} catch (error) {
			if (
				(component.active === expectedActive ||
					component.active === submitWidget) &&
				submitWidget?.target?.isConnected &&
				submitForm?.isConnected
			) {
				component.showError(
					(error instanceof Error && error.message) ||
						"Could not prepare upload",
				);
			}
			this._releaseSubmitter(lease);
			if (restoreTask) component.enable?.();
			settle();
			return;
		}
		if (prepared === false) {
			this._releaseSubmitter(lease);
			if (restoreTask) component.enable?.();
			settle();
			return;
		}

		if (
			(component.active !== expectedActive &&
				component.active !== submitWidget) ||
			!submitWidget?.target?.isConnected ||
			!submitForm?.isConnected
		) {
			this._releaseSubmitter(lease);
			if (restoreTask) component.enable?.();
			settle();
			return;
		}

		const data = component.formData;
		if (!data) {
			captureError(new Error("No form data found"), submitWidget.target);
			this._releaseSubmitter(lease);
			if (restoreTask) component.enable?.();
			settle();
			return;
		}

		const role = submitter?.dataset?.role || detail?.role;
		if (
			submitWidget.target?.hasAttribute("lp-deferred") &&
			(typeof data.has !== "function" || !data.has("operation-id"))
		) {
			data.append("operation-id", view.operationId());
		}
		if (role) data.append("role", role);

		if (isCreate) {
			try {
				// Keep the shell's per-form guard until the create request settles.
				await this.create(component, data, route, lease);
			} catch (error) {
				if (component.active === submitWidget && submitForm.isConnected) {
					component.showError?.(
						"Could not finish the request. Please try again.",
					);
				}
				this._releaseSubmitter(lease);
				captureError(error, submitWidget.target);
			} finally {
				settle();
			}
		} else if (isUpdate) {
			try {
				// Keep the shell's per-form guard until the update request settles.
				await this.update(component, data, route, lease);
			} catch (error) {
				if (detail?.onSettled) {
					component.showError?.(
						(error instanceof Error && error.message) ||
							"Could not retry autofill.",
					);
					captureError(error);
				} else {
					if (
						(component.active === expectedActive ||
							component.active === submitWidget) &&
						submitWidget?.target?.isConnected
					) {
						component.showError?.(
							"Could not finish the update. Please try again.",
						);
					}
					if (restoreTask) component.enable?.();
					captureError(error, submitWidget?.target);
				}
				this._releaseSubmitter(lease);
			} finally {
				settle();
			}
		} else {
			this._releaseSubmitter(lease);
			settle();
		}
	}

	successfulResponse(
		response: SubmissionResponse | undefined,
		component: ViewComponent,
		lease: SubmitterLease | null = null,
	): response is SubmissionResponse {
		if (!response) {
			this._releaseSubmitter(lease);
			return false;
		}
		if (isLockConflict(response)) {
			const widget = getSubmissionWidget(component);
			if (isRevisionWidget(widget)) {
				widget.lockDeferredOperation?.({
					...response,
					status: isOperationStatus(response.status)
						? response.status
						: undefined,
				});
			}
			const operation = response.operation;
			if (operation) {
				void this.view
					?.ensureDeferredOperations?.()
					.then((manager) =>
						manager?.track(operation, { node: component.active?.target }),
					);
			}
			component?.showError?.(
				response.message || "Autofill is already running. Your draft was kept.",
			);
			this._releaseSubmitter(lease);
			return false;
		}
		if (response.conflict) return false;

		if (
			!handleResponseEnvelope(this.view, response, component, {
				failOnNotOk: true,
			})
		) {
			this._releaseSubmitter(lease);
			return false;
		}

		return true;
	}

	async update(
		component: ViewComponent,
		data: FormData,
		route: string | URL | undefined = component.route,
		lease: SubmitterLease | null = null,
	) {
		const view = this.view;
		if (!view) {
			this._releaseSubmitter(lease);
			return;
		}
		try {
			if (!view.online || !connectivity.online) {
				const queue = view.offlineQueue || (await view.ensureOfflineQueue?.());
				const response =
					route &&
					(await queue?.queueSubmit(component, data, String(route), "PUT"));
				if (response) {
					await withTransition(
						() => {
							getSubmissionWidget(component)?.form?.queued?.();
							component.enable?.();
							this._releaseSubmitter(lease);
						},
						{ label: "submission:queue-offline" },
					);
				} else {
					component.showError?.("This action isn't available offline.");
					component.enable?.();
					this._releaseSubmitter(lease);
				}
				return;
			}

			const expectedActive = component.active;
			const submittedWidget = getSubmissionWidget(component);
			const revisionWidget = isRevisionWidget(submittedWidget)
				? submittedWidget
				: null;
			const submittedSnapshot = revisionWidget?.revisionSnapshot();
			const response = await request.put<SubmissionFields>(
				route ?? String(route),
				data,
			);
			if (
				(component.active !== expectedActive &&
					component.active !== submittedWidget) ||
				submittedWidget?.target?.isConnected === false
			) {
				// The request still belongs to its original form after navigation.
				if (response?.deferred && response.operation) {
					const operations = await this.view?.ensureDeferredOperations?.();
					operations?.track(response.operation, {
						status: isOperationStatus(response.status)
							? response.status
							: undefined,
						revision: response.revision,
					});
				}
				return;
			}
			if (isLockConflict(response)) {
				this.successfulResponse(response, component, lease);
				return;
			}
			if (response?.conflict) {
				try {
					const watcher = await this.view?.ensureEditWatcher?.();
					if (
						revisionWidget &&
						(await watcher?.stageConflict?.(revisionWidget, { response }))
					)
						await watcher?.openConflictReview?.(revisionWidget, {
							blockedAction:
								data.get("role") === "autofill-submit" ? "autofill" : null,
						});
				} finally {
					submittedWidget?.form?.resetSubmitButton?.();
				}
				return;
			}
			if (!this.successfulResponse(response, component, lease)) return;
			const changedDuringSave =
				revisionWidget &&
				submittedSnapshot !== revisionWidget.revisionSnapshot();
			if (response.deferred) {
				if (response.form_revision && revisionWidget) {
					revisionWidget.reviewState =
						response.form_state ?? revisionWidget.reviewState ?? {};
					revisionWidget.reviewState.revision = response.form_revision;
					if (revisionWidget.initialTarget) {
						revisionWidget.initialTarget.dataset.formState = JSON.stringify(
							revisionWidget.reviewState,
						);
					}
					// A deferred start does not change the saved baseline or this tab's draft.
					delete revisionWidget._autofillRetry;
				}
				await this._deferredUpdated(response, component, lease);
				return;
			}
			// A successful ordinary save consumed the review markers on the server.
			// Carrying them into a later Update would refer to an obsolete review.
			revisionWidget?._reviewedOperations?.clear();
			revisionWidget?._usedAutofillOperations?.clear();
			if (changedDuringSave && revisionWidget) {
				if (Object.hasOwn(response, "submission"))
					revisionWidget._baselineSubmission = structuredClone(
						response.submission ?? {},
					);
				const watcher = await this.view?.ensureEditWatcher?.();
				await watcher?.stageConflict?.(revisionWidget, { response });
				return;
			}
			submittedWidget?.form?.clearUnsavedState?.();
			await component.updated(response);
		} finally {
			this._releaseSubmitter(lease);
		}
	}

	async create(
		component: ViewComponent,
		data: FormData,
		route: string | URL | undefined = component.route,
		lease: SubmitterLease | null = null,
	) {
		const view = this.view;
		if (!view) {
			this._releaseSubmitter(lease);
			return;
		}
		try {
			if (!view.online || !connectivity.online) {
				const queue = view.offlineQueue || (await view.ensureOfflineQueue?.());
				const response =
					route &&
					(await queue?.queueSubmit(component, data, String(route), "POST"));
				if (response) {
					await component.created(response);
				} else {
					component.showError?.("This action isn't available offline.");
					component.enable?.();
				}
				return;
			}

			const response = await request.post<SubmissionFields>(
				route ?? String(route),
				data,
			);
			if (!this.successfulResponse(response, component, lease)) return;
			getSubmissionWidget(component)?.form?.clearUnsavedState?.();
			if (response.deferred) {
				await this._deferredCreated(response, component, lease);
				return;
			}

			await component.created(response);
		} finally {
			this._releaseSubmitter(lease);
		}
	}

	async _deferredCreated(
		response: SubmissionResponse,
		component: ViewComponent,
		lease: SubmitterLease | null = null,
	) {
		const [operations, notifications] = await Promise.all([
			this.view?.ensureDeferredOperations?.(),
			response.notification ? this.view?.ensureNotifications?.() : null,
		]);
		if (response.operation) {
			operations?.track(response.operation, {
				node: response.background ? null : component.active?.target,
			});
		}
		if (response.notification) {
			notifications?.upsertNotification?.(response.notification);
		}

		if (response.html) {
			try {
				await component.created(response);
			} finally {
				this._releaseSubmitter(lease);
			}
			return;
		}

		await getSubmissionWidget(component)?.created?.(response);
		await getSubmissionWidget(component)?.prereconcile?.();
		await withTransition(
			() => {
				const widget = getSubmissionWidget(component);
				widget?.postreconcile?.();
				widget?.success?.();
				this._releaseSubmitter(lease);
			},
			{ label: "submission:create-without-html" },
		);
	}

	async _deferredUpdated(
		response: SubmissionResponse,
		component: ViewComponent,
		lease: SubmitterLease | null = null,
	) {
		const widget = getSubmissionWidget(component);
		if (response.scope === "form-autofill" && !isLockConflict(response)) {
			const form = widget?.form;
			const subform = form?._subForm;
			if (subform) {
				if (subform.target) subform.target.dataset.visible = "false";
				subform.reset?.();
				form.toggleSubForm();
			}
		}
		if (response.locked && isRevisionWidget(widget)) {
			widget.lockDeferredOperation?.({
				...response,
				status: isOperationStatus(response.status)
					? response.status
					: undefined,
			});
		}
		const [operations, notifications] = await Promise.all([
			this.view?.ensureDeferredOperations?.(),
			response.notification ? this.view?.ensureNotifications?.() : null,
		]);
		if (response.operation) {
			operations?.track(response.operation, {
				node: component.active?.target,
				status: isOperationStatus(response.status)
					? response.status
					: undefined,
				revision: response.revision,
			});
		}
		if (response.notification) {
			notifications?.upsertNotification?.(response.notification);
		}

		if (response.html) {
			try {
				await component.updated(response);
			} finally {
				this._releaseSubmitter(lease);
			}
			return;
		}

		await withTransition(() => {
			if (
				response.scope !== "form-autofill" &&
				!component.active?.target?.querySelector(
					"[data-role='deferred-progress']",
				)
			) {
				getSubmissionWidget(component)?.form?.success?.();
			}
			this._releaseSubmitter(lease);
		});
	}

	destroy() {
		this._clearAllSubmitters();
		this.view = null;
	}
}
