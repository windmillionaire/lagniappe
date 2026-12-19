import { FormRenderer } from "../../../forms/renderer.ts";
import { captureError, request } from "../../../shared/index.ts";
import { withTransition } from "../../../shared/transitions.ts";
import type { RequestResult } from "../../../types/api.d.ts";
import type FormBuilder from "../builder.ts";
import { builderControl } from "../controls.ts";
import type {
	DraftAttempt,
	DraftChangeResponse,
	DraftPublication,
} from "../types.ts";

interface SavedFilterImpactItem {
	key: string;
	name: string;
	parent_name: string;
	parent_kind: string;
	action: "update" | "delete";
	dropped_fields?: string[];
	pruned_options?: string[];
}

interface SavedFilterImpactResponse {
	affected_total?: number;
	visible?: SavedFilterImpactItem[];
	restricted_count?: number;
}

export class Header {
	declare builder: FormBuilder;
	declare _destroyed: boolean;
	declare _previewGeneration: number;
	declare _messageTimer: number | null;
	declare _savePromise: Promise<boolean> | null;
	declare _saveAttempt?: (DraftAttempt & { baseline: string | null }) | null;
	declare _originalName: string;
	declare nameDisplay: HTMLElement;
	declare nameInput: HTMLInputElement;
	declare nameHidden: HTMLInputElement;
	declare saveButton: HTMLButtonElement | null;
	declare schemaForm: HTMLFormElement | null;
	declare notification: HTMLElement;
	declare previewToggle: HTMLElement;
	declare previewPanel: HTMLElement;
	declare mobilePreviewPanel: HTMLElement | null;
	declare draftControls: HTMLElement | null;
	declare renderer: FormRenderer | null;
	declare mobileRenderer: FormRenderer | null;
	declare _mobileMedia: MediaQueryList | null;
	declare _mobilePreviewGeneration: number;
	declare _onMobileMedia: (() => void) | null;

	constructor(builder: FormBuilder) {
		this._destroyed = false;
		this._previewGeneration = 0;
		this._messageTimer = null;
		this._savePromise = null;
		this.builder = builder;
		this.nameDisplay = builderControl("form-name-display");
		this.nameInput = document.getElementById(
			"form-name-input",
		) as HTMLInputElement;
		this.nameHidden = document.getElementById(
			"form-name-hidden",
		) as HTMLInputElement;
		this.saveButton = document.querySelector<HTMLButtonElement>("[data-saved]");
		this.schemaForm = document.getElementById(
			"schema-form",
		) as HTMLFormElement | null;
		this.notification = builderControl("notification");
		this.previewToggle = builderControl("preview-toggle");
		this.previewPanel = builderControl("preview-panel");
		this.mobilePreviewPanel = document.getElementById("mobile-preview-panel");
		this.draftControls = document.querySelector<HTMLElement>(
			"[data-role='draft-history']",
		);
		this.saveButton?.setAttribute("aria-describedby", "notification");
		this.notification?.setAttribute("role", "status");
		this.notification?.setAttribute("aria-live", "polite");
		this.notification?.setAttribute("aria-atomic", "true");

		this.togglePreviewPanel = this.togglePreviewPanel.bind(this);
		this.saveForm = this.saveForm.bind(this);
		this.editFormName = this.editFormName.bind(this);
		this._nameBlur = this._nameBlur.bind(this);
		this._nameKeyDown = this._nameKeyDown.bind(this);
		this._nameInput = this._nameInput.bind(this);

		this.renderer = null;
		this.mobileRenderer = null;
		this._mobileMedia = null;
		this._mobilePreviewGeneration = 0;
		this._onMobileMedia = null;

		this.init();
	}

	init() {
		this.nameInput.addEventListener("blur", this._nameBlur);
		this.nameInput.addEventListener("keydown", this._nameKeyDown);
		this.nameInput.addEventListener("input", this._nameInput);
	}

	saved() {
		if (!this.saveButton) return;
		this.saveButton.dataset.saved = "true";
		this.saveButton.dataset.kind = "saved";
		this.saveButton.setAttribute("aria-disabled", "true");
		this.saveButton.setAttribute("aria-label", "All changes saved");
		this.saveButton.title = "All changes saved";
		if (!this.builder.pendingChange) this.clearMessage();
	}

	unsaved() {
		if (!this.saveButton) return;
		this.saveButton.dataset.saved = "false";
		this.saveButton.dataset.kind = "unsaved";
		this.saveButton.setAttribute("aria-label", "Save form");
		this.saveButton.title = "Save form";
		this.saveButton.setAttribute(
			"aria-disabled",
			String(
				Boolean(
					this._savePromise ||
						this.builder.pendingChange ||
						this.builder.online === false,
				),
			),
		);
	}

	clearMessage() {
		clearTimeout(this._messageTimer ?? undefined);
		this._messageTimer = null;
		if (!this.notification) return;
		this.notification.textContent = "";
		this.notification.dataset.visible = "false";
	}

	message(text: string, { persistent = false } = {}) {
		if (this._destroyed) return;
		clearTimeout(this._messageTimer ?? undefined);
		this._messageTimer = null;
		this.notification.textContent = text;
		this.notification.dataset.visible = "true";
		if (!persistent) {
			this._messageTimer = setTimeout(() => {
				if (this._destroyed) return;
				this.notification.dataset.visible = "false";
			}, 3000);
		}
	}

	showConflict(
		response: RequestResult<{ saved_url?: string }> | null | undefined,
	) {
		if (response?.code !== "stale_form_draft" || !response.saved_url)
			return false;
		this.message(
			`${response.error || "The saved form changed. Your draft is preserved."} `,
			{ persistent: true },
		);
		const link = document.createElement("a");
		link.href = response.saved_url;
		link.target = "_blank";
		link.rel = "noopener";
		link.dataset.role = "open-saved-form";
		link.className = "underline";
		link.textContent = "Open saved form";
		this.notification.append(link);
		return true;
	}

	get persistenceState() {
		return this.builder.captureDraft();
	}

	closePreview() {
		this._previewGeneration += 1;
		this.renderer?.destroy();
		this.renderer = null;
		this.previewToggle.dataset.active = "false";
		this.previewToggle.setAttribute("aria-checked", "false");
		this.previewPanel.dataset.visible = "false";
		if (this.draftControls) this.draftControls.dataset.visible = "true";
	}

	async syncMobilePreview() {
		if (this._destroyed || !this.mobilePreviewPanel) return;
		if (!this._mobileMedia && typeof window.matchMedia === "function") {
			this._mobileMedia = window.matchMedia("(max-width: 1023.98px)");
			this._onMobileMedia = () => {
				void this.syncMobilePreview();
			};
			this._mobileMedia.addEventListener?.("change", this._onMobileMedia);
		}
		const isMobile = this._mobileMedia ? this._mobileMedia.matches : false;
		if (!isMobile || this.mobileRenderer || !this.builder.schema.length) return;

		const generation = ++this._mobilePreviewGeneration;
		const renderer = new FormRenderer({
			target: this.mobilePreviewPanel,
			schema: this.builder.schema,
			kind: "form",
			key: this.builder.key,
			submission: {},
			htmlFields: Object.fromEntries(
				Object.entries(this.builder.htmlFields).map(([id, html]) => [
					id,
					this.builder.previewHtml(html),
				]),
			),
		});
		await renderer.render();
		if (this._destroyed || generation !== this._mobilePreviewGeneration) {
			renderer.destroy();
			return;
		}
		this.mobileRenderer = renderer;
	}

	async togglePreviewPanel() {
		if (this._destroyed) return;
		const generation = ++this._previewGeneration;
		const active = this.previewToggle.dataset.active === "true";
		this.previewToggle.dataset.active = active ? "false" : "true";
		this.previewToggle.setAttribute("aria-checked", active ? "false" : "true");

		let renderer: FormRenderer | null = null;
		if (!active) {
			renderer = new FormRenderer({
				target: this.previewPanel,
				schema: this.builder.schema,
				kind: "form",
				key: this.builder.key,
				submission: {},
				htmlFields: Object.fromEntries(
					Object.entries(this.builder.htmlFields).map(([id, html]) => [
						id,
						this.builder.previewHtml(html),
					]),
				),
			});
			await renderer.render();
			if (this._destroyed || generation !== this._previewGeneration) {
				renderer.destroy();
				return;
			}
		}

		await withTransition(
			() => {
				if (this._destroyed || generation !== this._previewGeneration) {
					renderer?.destroy();
					return;
				}
				if (this.draftControls)
					this.draftControls.dataset.visible = active ? "true" : "false";
				if (!active) {
					this.renderer = renderer;
					this.builder.elt.dataset.expanded = "true";
					this.previewPanel.dataset.visible = "true";
					this.builder.conditions.hide();
					this.builder.model.hide();
				} else {
					this.renderer?.destroy();
					this.renderer = null;
					this.builder.elt.dataset.expanded = "false";
					this.previewPanel.dataset.visible = "false";
					this.builder.model.show();
				}
			},
			{ label: "builder:toggle-preview" },
		);
	}

	saveForm() {
		if (this.builder.pendingChange) return Promise.resolve(false);
		if (this._savePromise) return this._savePromise;
		if (this.builder.online === false) return Promise.resolve(false);
		const route = this.schemaForm?.dataset.route;
		const draft = this.builder.draft;
		if (this._destroyed || !this.saveButton || !route || !draft) {
			return Promise.resolve(false);
		}

		const button = this.saveButton;
		const hadFocus = document.activeElement === button;
		this.builder.updateSchema();
		if (!draft.dirty) return Promise.resolve(true);
		draft.group = null;
		const state = this.persistenceState;
		if (
			!this._saveAttempt ||
			!draft.equal(this._saveAttempt.state, state) ||
			this._saveAttempt.baseline !== draft.baseline
		) {
			this._saveAttempt = {
				state,
				baseline: draft.baseline,
				id: crypto.randomUUID(),
			};
		}
		const attempt = this._saveAttempt;
		this.unsaved();
		this.clearMessage();
		// Keep keyboard focus; clean and in-flight saves are guarded above.
		button.setAttribute("aria-disabled", "true");
		button.setAttribute("aria-busy", "true");

		const pending = (async () => {
			try {
				const payload = await this.builder.draftPayload(
					state,
					route,
					attempt.id,
				);
				if (this._destroyed) return false;
				if (
					payload instanceof FormData &&
					payload.has("migration") &&
					typeof request.post === "function" &&
					route.endsWith("/update")
				) {
					const confirmed = await this._checkSavedFilterImpact(
						route.replace(/\/update$/, "/filter-impact"),
						state.schema,
					);
					if (this._destroyed) return false;
					if (!confirmed) {
						this._saveAttempt = null;
						return false;
					}
				}
				const response = await request.put<DraftChangeResponse>(
					route,
					payload,
					{ replaceErrorPage: false },
				);
				if (this._destroyed) return false;
				if (response?.rejected_change) {
					this._saveAttempt = null;
					this.message(response.rejected_change.error, { persistent: true });
					return false;
				}
				if (response?.ok === true && response.draft && response.baseline) {
					draft.acknowledge(state, response as DraftPublication);
					this._saveAttempt = null;
					this.builder.setPendingChange?.(response.pending_change || null);
					if (draft.equal(this.persistenceState, draft.state)) {
						this.builder.settings.refreshSavedState();
						this.builder.conditions.condition?.refreshSavedState?.();
						this.builder.refreshDraftControls();
					} else {
						await this.builder.restoreDraft({ preserveFocus: true });
					}
					return true;
				}
				if (!this.showConflict(response))
					this.message(
						response?.error || "Could not save this form. Try again.",
						{ persistent: true },
					);
				return false;
			} catch (error) {
				captureError(error, button, { context: "builder-save" });
				this.message("Could not save this form. Try again.", {
					persistent: true,
				});
				return false;
			} finally {
				if (!this._destroyed && button.isConnected !== false) {
					button.setAttribute(
						"aria-disabled",
						String(
							Boolean(
								this.builder.pendingChange || button.dataset.saved === "true",
							),
						),
					);
					button.removeAttribute("aria-busy");
					this.builder.offline?.(!this.builder.online);
					if (
						hadFocus &&
						(!document.activeElement ||
							document.activeElement === document.body ||
							document.activeElement === button)
					) {
						button.focus({ preventScroll: true });
					}
				}
			}
		})();
		this._savePromise = pending;
		const clearPending = () => {
			if (this._savePromise === pending) this._savePromise = null;
		};
		pending.then(clearPending, clearPending);
		return pending;
	}

	async _checkSavedFilterImpact(
		impactRoute: string,
		schema: unknown,
	): Promise<boolean> {
		let response: RequestResult<SavedFilterImpactResponse> | undefined;
		try {
			response = await request.post<SavedFilterImpactResponse>(
				impactRoute,
				{ schema },
				{ replaceErrorPage: false },
			);
		} catch {
			return true;
		}
		if (
			this._destroyed ||
			!response?.ok ||
			!response.affected_total ||
			response.affected_total <= 0
		) {
			return true;
		}
		return this._confirmFilterImpact(response);
	}

	async _confirmFilterImpact(
		impact: SavedFilterImpactResponse,
	): Promise<boolean> {
		const [{ createModalDialog }, { createIcon }, { STYLES }] =
			await Promise.all([
				import("../../../shared/modalShell.ts"),
				import("../../../shared/icons.ts"),
				import("../../../generated/styles.mjs"),
			]);
		if (this._destroyed) return false;
		return new Promise<boolean>((resolve) => {
			const { modal, titleEl, closeButton, body } = createModalDialog({
				title: "Affected Saved Filters",
				role: "confirm-filter-impact",
				widthClass: "w-[min(28rem,calc(100vw-2rem))]",
				titleClass: "text-xl font-bold text-base-dark",
				bodyClass: "p-6",
			});
			titleEl.prepend(createIcon("error", "text-delete-default mr-2"));
			closeButton.textContent = "Cancel";

			const stack = body.appendChild(document.createElement("div"));
			stack.className = "space-y-4";

			const intro = stack.appendChild(document.createElement("div"));
			intro.className =
				"rounded-lg border border-delete-light bg-delete-bg p-3.5 text-sm text-delete-dark";
			intro.textContent =
				"Saving this form change will automatically remove broken filter conditions or options from the saved filters below. Filters with no remaining conditions will be deleted.";

			const visible = impact.visible || [];
			if (visible.length) {
				const list = stack.appendChild(document.createElement("ul"));
				list.className =
					"max-h-52 divide-y divide-base-light/50 overflow-y-auto rounded-md border border-base-light/60";
				for (const item of visible) {
					const li = list.appendChild(document.createElement("li"));
					li.className = "flex flex-col gap-0.5 px-3 py-2 text-sm";

					const top = li.appendChild(document.createElement("div"));
					top.className = "flex items-center justify-between gap-2";
					const label = top.appendChild(document.createElement("span"));
					label.className = "truncate font-semibold text-base-dark";
					label.textContent = item.name || "Unnamed saved filter";

					const badge = top.appendChild(document.createElement("span"));
					badge.className =
						item.action === "delete"
							? "shrink-0 rounded-sm bg-delete-bg px-1.5 py-0.5 text-xs font-semibold text-delete-default"
							: "shrink-0 rounded-sm bg-base-bg px-1.5 py-0.5 text-xs font-semibold text-base-dark";
					badge.textContent =
						item.action === "delete" ? "Will be deleted" : "Will be updated";

					const meta = li.appendChild(document.createElement("div"));
					meta.className = "text-xs text-base-medium";
					const parts: string[] = [];
					if (item.parent_name) parts.push(item.parent_name);
					const details = [
						...(item.dropped_fields || []).map((f) => `drops ${f}`),
						...(item.pruned_options || []).map((o) => `removes ${o}`),
					];
					if (details.length) parts.push(details.join("; "));
					meta.textContent = parts.join(" · ");
				}
			}

			const restricted = impact.restricted_count || 0;
			if (restricted > 0) {
				const note = stack.appendChild(document.createElement("p"));
				note.className = "text-xs text-base-medium";
				note.textContent =
					restricted === 1
						? "+ 1 saved filter in a restricted category or project will also be updated."
						: `+ ${restricted} saved filters in restricted categories or projects will also be updated.`;
			}

			const actions = stack.appendChild(document.createElement("div"));
			actions.className = STYLES.modal.actions;
			const confirmBtn = actions.appendChild(document.createElement("button"));
			confirmBtn.type = "button";
			confirmBtn.dataset.kind = "form";
			confirmBtn.dataset.role = "confirm-filter-impact-submit";
			confirmBtn.className = STYLES.button.submit;
			confirmBtn.textContent = "Continue & Save";

			let settled = false;
			const finish = (confirmed: boolean) => {
				if (settled) return;
				settled = true;
				modal.close();
				modal.remove();
				resolve(confirmed);
			};
			closeButton.addEventListener("click", () => finish(false));
			confirmBtn.addEventListener("click", () => finish(true));
			modal.addEventListener("cancel", () => finish(false));
			modal.addEventListener("close", () => finish(false));
			document.body.appendChild(modal);
			modal.showModal();
			confirmBtn.focus();
		});
	}

	editFormName() {
		if (this.builder.readOnly || this.builder.pendingChange) return;
		this._originalName = this.nameDisplay.textContent ?? "";
		this.nameDisplay.dataset.visible = "false";
		this.nameInput.dataset.visible = "true";
		this.nameInput.focus();
		this.nameInput.select();
	}

	_nameBlur() {
		const newName = this.nameInput.value.trim();
		this.nameDisplay.textContent = newName;
		this.nameHidden.value = newName;
		this.builder.updateSchema(false, "form-name");
		if (this.builder.draft) this.builder.draft.group = null;
		this.nameInput.dataset.visible = "false";
		this.nameDisplay.dataset.visible = "true";
	}

	_nameInput() {
		this.nameHidden.value = this.nameInput.value.trim();
		this.builder.updateSchema(false, "form-name");
	}

	_nameKeyDown(e: KeyboardEvent) {
		if (e.key === "Enter") {
			e.preventDefault();
			this.nameInput.blur();
		} else if (e.key === "Escape") {
			this.nameInput.value = this._originalName;
			this.nameInput.blur();
		}
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		this._previewGeneration += 1;
		this._mobilePreviewGeneration += 1;
		clearTimeout(this._messageTimer ?? undefined);
		this._messageTimer = null;
		this.nameInput.removeEventListener("blur", this._nameBlur);
		this.nameInput.removeEventListener("keydown", this._nameKeyDown);
		this.nameInput.removeEventListener("input", this._nameInput);
		if (this._mobileMedia && this._onMobileMedia) {
			this._mobileMedia.removeEventListener?.("change", this._onMobileMedia);
		}
		this._mobileMedia = null;
		this._onMobileMedia = null;
		this.renderer?.destroy();
		this.renderer = null;
		this.mobileRenderer?.destroy();
		this.mobileRenderer = null;
	}
}
