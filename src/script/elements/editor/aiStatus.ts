import { createIcon } from "../../shared/icons.ts";
import type { PollingCoordinator } from "../../shared/polling.ts";
import { request } from "../../shared/request.ts";
import type {
	DeferredOperationStatus,
	RequestResult,
} from "../../types/api.d.ts";
import type { Toolbar } from "./toolbar.ts";

export interface DocumentAIStartResponse {
	deferred?: boolean;
	already_running?: boolean;
	kind?: "text" | "image";
	operation?: string;
	revision?: number;
	status?: DocumentAIOperationStatus | null;
	result_url?: string;
	notification?: Record<string, unknown> | null;
	message?: string;
}

export interface DocumentAIOperationStatus extends DeferredOperationStatus {
	cancel_url?: string;
}

interface DocumentAIResultPayload {
	status?: DocumentAIOperationStatus | null;
	result?: {
		kind?: "text" | "image" | null;
		mode?: "append" | "replace" | null;
		field?: string | null;
		markup?: string | null;
		src?: string | null;
		applied?: boolean;
	} | null;
}

function formatElapsed(seconds: number): string {
	const value = Math.max(Math.floor(seconds || 0), 0);
	if (value < 10) return "just now";
	if (value < 60) return `${value}s`;
	const minutes = Math.floor(value / 60);
	const rem = value % 60;
	return rem > 0 ? `${minutes}m ${rem}s` : `${minutes}m`;
}

function inferKind(
	status: DocumentAIOperationStatus | null,
	fallback: "text" | "image" = "text",
): "text" | "image" {
	const source = status?.source_widget || "";
	if (source.startsWith("document-ai:image")) return "image";
	if (source.startsWith("document-ai:text")) return "text";
	return fallback;
}

function defaultResultUrl(toolbar: Toolbar, jobKey: string): string | null {
	const endpoint =
		toolbar.endpoints?.generateText || toolbar.endpoints?.addImage;
	if (!endpoint) return null;
	const match = endpoint.match(/^(\/assets\/[^/?#]+)\/document\//);
	if (!match) return null;
	return `${match[1]}/document/ai/${encodeURIComponent(jobKey)}`;
}

export class DocumentAIStatus {
	declare toolbar: Toolbar;
	declare element: HTMLDivElement;
	declare _unsubscribe: (() => void) | null;
	declare _tickTimer: ReturnType<typeof setInterval> | null;
	declare _activeKey: string | null;
	declare _activeRevision: number;
	declare _status: DocumentAIOperationStatus | null;
	declare _kind: "text" | "image";
	declare _resultUrl: string | null;
	declare _receivedAt: number;
	declare _cancelling: boolean;
	declare _destroyed: boolean;

	constructor(toolbar: Toolbar) {
		this.toolbar = toolbar;
		this._unsubscribe = null;
		this._tickTimer = null;
		this._activeKey = null;
		this._activeRevision = 0;
		this._status = null;
		this._kind = "text";
		this._resultUrl = null;
		this._receivedAt = 0;
		this._cancelling = false;
		this._destroyed = false;
	}

	init() {
		this.element = document.createElement("div");
		this.element.dataset.role = "document-ai-status";
		this.element.setAttribute("role", "status");
		this.element.setAttribute("aria-live", "polite");
		this.element.hidden = true;
		this.element.className =
			"mt-2 flex flex-wrap items-center gap-2 rounded-md border px-2.5 py-1.5 text-xs font-medium";
		this.toolbar.element.appendChild(this.element);

		const raw = this.toolbar.document.target?.dataset?.documentAiOperation;
		if (raw) {
			try {
				const parsed = JSON.parse(raw) as DocumentAIOperationStatus;
				if (parsed?.key && !parsed.terminal) {
					this.track(parsed);
				}
			} catch {
				// Ignore malformed bootstrap payload.
			}
		}
	}

	get active(): boolean {
		return Boolean(this._activeKey && this._status && !this._status.terminal);
	}

	start(response: DocumentAIStartResponse, kind: "text" | "image" = "text") {
		if (this._destroyed) return;
		if (response.notification) {
			void this.toolbar.document.view
				?.ensureNotifications?.()
				?.then((notifications) =>
					notifications?.upsertNotification?.(response.notification),
				);
		}
		const status = response.status ?? null;
		const key = status?.key || response.operation;
		if (!key) return;
		const normalized: DocumentAIOperationStatus = status ?? {
			key,
			type: "document-ai",
			status: "queued",
			phase: "queued",
			phase_label: "Waiting to start",
			attempt: 0,
			remaining_seconds: 240,
			last_progress_at: null,
			retry_reason: null,
			elapsed_seconds: 0,
			phase_elapsed_seconds: 0,
			updated_at: null,
			next_attempt_at: null,
			revision: response.revision ?? 0,
			terminal: false,
			stale: false,
			recovering: false,
			source_widget: `document-ai:${kind}`,
			destination: null,
			entity_key: null,
			can_cancel: false,
		};
		this._kind = response.kind || inferKind(normalized, kind);
		this._resultUrl =
			response.result_url || defaultResultUrl(this.toolbar, key);
		this.track(normalized);
	}

	track(status: DocumentAIOperationStatus) {
		if (this._destroyed || !status?.key) return;
		this._stopPolling();
		this._activeKey = status.key;
		this._activeRevision = Number(status.revision) || 0;
		this._status = { ...status };
		this._kind = inferKind(status, this._kind);
		this._resultUrl =
			this._resultUrl || defaultResultUrl(this.toolbar, status.key);
		this._receivedAt = Date.now();
		this._cancelling = false;
		this._render();

		if (status.terminal) {
			void this._handleTerminal(status);
			return;
		}

		const polling = this._pollingCoordinator();
		if (polling) {
			this._unsubscribe = polling.subscribe(
				{
					id: `operation:${status.key}`,
					type: "operation",
					key: status.key,
					revision: this._activeRevision,
				},
				{
					mode: "periodic",
					initial: "scheduled",
					whileBlurred: () => Boolean(this.element?.isConnected),
					onResult: async (result) => {
						if (this._destroyed || this._activeKey !== status.key) return;
						if (result.status === "changed" && result.payload) {
							await this._receive(result.payload as DocumentAIOperationStatus);
						} else if (result.status === "unchanged") {
							this._render();
						}
					},
				},
			);
			polling.trigger(`operation:${status.key}`);
		}

		this._tickTimer = setInterval(() => {
			if (this._destroyed || !this._status || this._status.terminal) {
				this._stopTick();
				return;
			}
			this._updateElapsedOnly();
		}, 1000);
	}

	async _receive(incoming: DocumentAIOperationStatus) {
		if (this._destroyed || incoming.key !== this._activeKey) return;
		const revision = Number(incoming.revision) || 0;
		if (revision < this._activeRevision) return;
		this._activeRevision = revision;
		this._status = {
			...incoming,
			cancel_url:
				incoming.cancel_url ||
				this._status?.cancel_url ||
				(incoming.can_cancel
					? `/tools/operations/${encodeURIComponent(incoming.key)}/cancel`
					: undefined),
		};
		this._kind = inferKind(this._status, this._kind);
		this._receivedAt = Date.now();
		this._render();

		if (incoming.terminal) {
			this._stopPolling();
			await this._handleTerminal(this._status);
		}
	}

	async _handleTerminal(status: DocumentAIOperationStatus) {
		if (this._destroyed) return;
		const syncId = this.toolbar.document.syncId;
		const polling = this._pollingCoordinator();

		if (status.status === "succeeded") {
			if (syncId) {
				polling?.trigger(`document:${syncId}`);
				void this.toolbar.toggles.documentHistory?.refresh?.();
			} else {
				await this._applyDraftResult(status.key);
			}
		}
		this._render();
	}

	async _applyDraftResult(jobKey: string) {
		const url = this._resultUrl || defaultResultUrl(this.toolbar, jobKey);
		if (!url) return;
		const response = await request.get<DocumentAIResultPayload>(url, null, {
			replaceErrorPage: false,
		});
		if (this._destroyed || !response?.ok || !response.result) return;
		const { kind, markup, src, applied } = response.result;
		if (applied) return;
		if (kind === "image" && typeof src === "string" && src) {
			this.toolbar.editor.chain().focus().setImage({ src }).run();
		} else if (typeof markup === "string") {
			this.toolbar.editor.chain().focus().setContent(markup).run();
		}
	}

	async _cancel() {
		const status = this._status;
		if (!status?.key || !status.operation_id || this._cancelling) return;
		const cancelUrl =
			status.cancel_url ||
			`/tools/operations/${encodeURIComponent(status.key)}/cancel`;
		this._cancelling = true;
		this._render();

		const formData = new FormData();
		formData.set("operation-id", status.operation_id);
		const response = (await request.post<{
			status?: DocumentAIOperationStatus | null;
			message?: string;
		}>(cancelUrl, formData, { replaceErrorPage: false })) as RequestResult<{
			status?: DocumentAIOperationStatus | null;
			message?: string;
		}>;

		if (this._destroyed) return;
		this._cancelling = false;
		if (response?.ok && response.status) {
			await this._receive(response.status);
		} else {
			this._render();
		}
	}

	dismiss() {
		this._stopPolling();
		this._activeKey = null;
		this._status = null;
		this._resultUrl = null;
		this.element.hidden = true;
		this.element.replaceChildren();
		delete this.element.dataset.operation;
	}

	_currentElapsed(): number {
		if (!this._status) return 0;
		const base = Number(this._status.elapsed_seconds) || 0;
		if (this._status.terminal) return base;
		return (
			base + Math.max(Math.floor((Date.now() - this._receivedAt) / 1000), 0)
		);
	}

	_updateElapsedOnly() {
		const elapsedEl = this.element.querySelector<HTMLElement>(
			"[data-role='deferred-elapsed']",
		);
		if (elapsedEl) {
			elapsedEl.textContent = formatElapsed(this._currentElapsed());
		}
	}

	_render() {
		const status = this._status;
		if (!status) {
			this.element.hidden = true;
			this.element.replaceChildren();
			return;
		}
		this.element.hidden = false;
		this.element.dataset.operation = status.key;
		this.element.dataset.operationStatus = status.status || "queued";
		this.element.dataset.operationTerminal = status.terminal ? "true" : "false";

		const isImage = this._kind === "image";
		const noun = isImage ? "image" : "text";
		const isFailed = status.status === "failed";
		const isSucceeded = status.status === "succeeded";
		const isCancelled =
			status.status === "cancelled" || status.status === "superseded";

		this.element.className = [
			"mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 rounded-md border px-2.5 py-1.5 text-xs font-medium",
			isFailed
				? "border-delete-light bg-delete-bg text-delete-dark"
				: isSucceeded
					? "border-project-light bg-project-bg text-project-dark"
					: "border-base-light/60 bg-white text-base-dark",
		].join(" ");

		const icon = createIcon(
			isSucceeded
				? "check"
				: isFailed
					? "error"
					: isCancelled
						? "remove"
						: "spinner",
			"icon-xs shrink-0",
		);

		const badge = document.createElement("span");
		badge.dataset.role = "document-ai-label";
		badge.className = "font-semibold";
		if (isSucceeded) {
			badge.textContent = isImage ? "AI image added" : "AI edit applied";
		} else if (isFailed) {
			badge.textContent = isImage ? "AI image failed" : "AI text failed";
		} else if (isCancelled) {
			badge.textContent = "AI generation cancelled";
		} else {
			badge.textContent = isImage ? "Generating image" : "Generating text";
		}

		const children: Node[] = [icon, badge];

		if (!status.terminal) {
			const sep1 = document.createElement("span");
			sep1.setAttribute("aria-hidden", "true");
			sep1.className = "text-base-medium";
			sep1.textContent = "·";

			const phase = document.createElement("span");
			phase.dataset.role = "deferred-phase";
			phase.className = "text-base-medium";
			phase.textContent = status.recovering
				? `${status.phase_label || "Working"} (taking longer than expected)`
				: status.phase_label || "Waiting to start";

			const sep2 = document.createElement("span");
			sep2.setAttribute("aria-hidden", "true");
			sep2.className = "text-base-medium";
			sep2.textContent = "·";

			const elapsed = document.createElement("span");
			elapsed.dataset.role = "deferred-elapsed";
			elapsed.className = "text-base-medium tabular-nums";
			elapsed.textContent = formatElapsed(this._currentElapsed());

			children.push(sep1, phase, sep2, elapsed);

			if (status.can_cancel && status.operation_id) {
				const cancelBtn = document.createElement("button");
				cancelBtn.type = "button";
				cancelBtn.dataset.role = "document-ai-cancel";
				cancelBtn.disabled = this._cancelling;
				cancelBtn.className =
					"ml-auto cursor-pointer rounded border border-base-light bg-base-bg px-2 py-0.5 text-xs font-semibold text-base-dark hover:bg-slate-200 disabled:opacity-50";
				cancelBtn.textContent = this._cancelling ? "Cancelling…" : "Cancel";
				cancelBtn.addEventListener("click", () => void this._cancel());
				children.push(cancelBtn);
			}
		} else {
			if (isFailed && status.error) {
				const detail = document.createElement("span");
				detail.dataset.role = "document-ai-error";
				detail.className = "min-w-0 break-words font-normal";
				detail.textContent = `— ${status.error}`;
				children.push(detail);
			} else if (isSucceeded && !isImage && this.toolbar.document.syncId) {
				const hint = document.createElement("span");
				hint.className = "font-normal text-base-medium";
				hint.textContent = `· ${noun === "text" ? "Updated in document" : ""}`;
				if (hint.textContent !== "· ") children.push(hint);
			}

			const dismissBtn = document.createElement("button");
			dismissBtn.type = "button";
			dismissBtn.dataset.role = "document-ai-dismiss";
			dismissBtn.setAttribute("aria-label", "Dismiss");
			dismissBtn.title = "Dismiss";
			dismissBtn.className =
				"ml-auto inline-flex size-5 cursor-pointer items-center justify-center rounded hover:bg-black/5";
			dismissBtn.appendChild(createIcon("x", "icon-xs"));
			dismissBtn.addEventListener("click", () => this.dismiss());
			children.push(dismissBtn);
		}

		this.element.replaceChildren(...children);
	}

	_pollingCoordinator(): Pick<
		PollingCoordinator,
		"subscribe" | "trigger"
	> | null {
		const view = this.toolbar.document.view;
		if (view?.PollingCoordinator) return view.PollingCoordinator;
		const builder = this.toolbar.document.builder;
		if (builder?.changeStatus?.polling) return builder.changeStatus.polling;
		return null;
	}

	_stopTick() {
		if (this._tickTimer !== null) {
			clearInterval(this._tickTimer);
			this._tickTimer = null;
		}
	}

	_stopPolling() {
		this._stopTick();
		this._unsubscribe?.();
		this._unsubscribe = null;
	}

	destroy() {
		this._destroyed = true;
		this._stopPolling();
		this.element?.remove();
	}
}
