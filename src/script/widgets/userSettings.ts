import { initSelectBoxes } from "../elements/combobox/index.ts";
import { InputElement } from "../elements/input.ts";
import { primitives } from "../elements/primitives.ts";
import { RadioElement } from "../elements/radio.ts";
import { SectionToggle } from "../elements/sectionToggle.ts";
import {
	extractNativeControls,
	extractPreloadIds,
} from "../forms/stateSnapshot.ts";
import { STYLES } from "../generated/styles.mjs";
import { captureError, Modal, request } from "../shared/index.ts";
import {
	FormWidget,
	type FormWidgetSettings,
	type InitFormOptions,
	type MountedFormState,
} from "./base/formWidget.ts";

interface ApiKeyCredential {
	id?: string;
	name?: string;
	active?: boolean;
	expires_at?: string | null;
	expiry_preset?: string;
	issued_at?: string | null;
	last_used_at?: string | null;
	display_prefix?: string | null;
	execution_policy?: "review_only" | "safe_auto_execute" | null;
	legacy?: boolean;
}
interface ApiKeysResponse {
	credentials?: ApiKeyCredential[];
	credential?: ApiKeyCredential | null;
	max_keys?: number;
	site_auto_execute?: boolean;
	token?: string | null;
	error?: string;
}
interface ApiKeyConfirmation {
	title: string;
	description: string;
	label: string;
}
type SettingsFacet = ReturnType<typeof SectionToggle.facet>;

function formatApiKeyTimestamp(
	value: string | null | undefined,
	fallback: string,
): string {
	if (!value) return fallback;
	const parsed = new Date(value);
	return Number.isNaN(parsed.getTime())
		? fallback
		: parsed.toLocaleDateString();
}

export class UserSettings extends FormWidget {
	declare private _fallbackGroupSelect?: SettingsFacet | null;
	declare private _fallbackPageSelect?: SettingsFacet | null;

	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.messages = {
			submit: "Update User Settings",
			submitting: "Updating User Settings",
			submitted: "User Settings Updated",
		};
		this._groupSelect = null;
	}

	get _groupSelect(): SettingsFacet | null {
		if (this._mount) {
			return (this._mount.handles._groupSelect as SettingsFacet | null) ?? null;
		}
		return this._fallbackGroupSelect ?? null;
	}

	set _groupSelect(value: SettingsFacet | null) {
		if (this._mount) {
			this._mount.handles._groupSelect = value;
		} else {
			this._fallbackGroupSelect = value;
		}
	}

	get _pageSelect(): SettingsFacet | null {
		if (this._mount) {
			return (this._mount.handles._pageSelect as SettingsFacet | null) ?? null;
		}
		return this._fallbackPageSelect ?? null;
	}

	set _pageSelect(value: SettingsFacet | null) {
		if (this._mount) {
			this._mount.handles._pageSelect = value;
		} else {
			this._fallbackPageSelect = value;
		}
	}

	async _initForm(options?: InitFormOptions) {
		await super._initForm(options);
		const mount = options?.mount;
		if (mount) {
			mount.handles._groupSelect = null;
			mount.handles._pageSelect = null;
		} else {
			this._groupSelect = null;
			this._pageSelect = null;
		}
		this._initGroups(mount);
		this._initPageSelect(mount);
		this._initRemovePage(mount);
		this._initApiKey(mount);
		this._initNotificationEmailCategories(mount);
	}

	_initNotificationEmailCategories(
		mount: MountedFormState | undefined = this._mount,
	) {
		const target = mount?.target ?? this.target;
		if (!target || typeof target.querySelector !== "function") return;
		const section = target.querySelector<HTMLElement>(
			"[data-role='notification-email']",
		);
		const categories = section?.querySelector<HTMLElement>(
			"[data-role='notification-email-categories']",
		);
		if (!section || !categories) return;
		const syncDisabled = () => {
			const checked = section.querySelector<HTMLInputElement>(
				"[name='notification_email_mode']:checked",
			);
			const isNone = checked?.value === "NONE";
			categories.classList.toggle("opacity-50", isNone);
			for (const input of categories.querySelectorAll<HTMLInputElement>(
				"input[type='checkbox']",
			)) {
				input.disabled = isNone;
			}
		};
		syncDisabled();
		const controller = new AbortController();
		section.addEventListener("change", syncDisabled, {
			signal: controller.signal,
		});
		const destroyables = mount?.destroyables ?? this.destroyables;
		destroyables.push({ destroy: () => controller.abort() });
	}

	_initApiKey(mount: MountedFormState | undefined = this._mount) {
		const target = mount?.target ?? this.target;
		const section = target.querySelector("[data-role='api-key-settings']");
		const route = target.dataset.apiKeysRoute;
		if (!section || !route) return;

		const controller = new AbortController();
		const signal = controller.signal;
		const selectBoxes = initSelectBoxes(section);
		const createButton = section.querySelector<HTMLButtonElement>(
			"[data-action='create-api-key']",
		);
		const nameInput = section.querySelector<HTMLInputElement>(
			"[data-role='api-key-name-input']",
		);
		createButton?.addEventListener(
			"click",
			() => void this._createApiKey(section, route),
			{ signal },
		);
		nameInput?.addEventListener(
			"keydown",
			(event) => {
				if (event.key === "Enter" && !event.isComposing) {
					event.preventDefault();
					void this._createApiKey(section, route);
				}
			},
			{ signal },
		);
		const destroyables = mount?.destroyables ?? this.destroyables;
		destroyables.push({
			destroy: () => {
				controller.abort();
				for (const box of selectBoxes) box.destroy?.();
			},
		});
		const siteAutoExecute = target.dataset.siteAutoExecute === "true";
		void request
			.get<ApiKeysResponse>(route, null, { signal, replaceErrorPage: false })
			.then((response) => {
				if (signal.aborted) return;
				if (response?.ok) {
					this._renderApiKeys(section, route, {
						credentials: response.credentials ?? [],
						maxKeys: response.max_keys ?? 10,
						siteAutoExecute: response.site_auto_execute ?? siteAutoExecute,
					});
				} else {
					this._apiKeyError(section, response?.error);
				}
			});
	}

	_renderApiKeys(
		section: Element,
		route: string,
		state: {
			credentials: ApiKeyCredential[];
			maxKeys?: number;
			siteAutoExecute?: boolean;
			token?: string | null;
		},
	) {
		const credentials = state.credentials ?? [];
		const maxKeys = state.maxKeys ?? 10;
		const siteAutoExecute = Boolean(state.siteAutoExecute);
		const token = state.token ?? null;

		const status = section.querySelector("[data-role='api-key-status']");
		const list = section.querySelector<HTMLElement>(
			"[data-role='api-key-list']",
		);
		const createPanel = section.querySelector<HTMLElement>(
			"[data-role='api-key-create']",
		);
		const createButton = section.querySelector<HTMLButtonElement>(
			"[data-action='create-api-key']",
		);
		const secret = section.querySelector<HTMLElement>(
			"[data-role='api-key-secret']",
		);
		const value = section.querySelector("[data-role='api-key-value']");

		if (status) {
			status.textContent = credentials.length
				? `${credentials.length} of ${maxKeys} active API ${credentials.length === 1 ? "key" : "keys"}.`
				: "No active API keys.";
		}
		if (createButton) {
			createButton.disabled = credentials.length >= maxKeys;
		}
		if (createPanel) {
			createPanel.dataset.atLimit = String(credentials.length >= maxKeys);
		}
		if (secret) secret.dataset.visible = Boolean(token).toString();
		if (value) value.textContent = token || "";

		if (list) {
			list.hidden = credentials.length === 0;
			list.replaceChildren(
				...credentials.map((credential) =>
					this._buildApiKeyRow(
						section,
						route,
						credential,
						maxKeys,
						siteAutoExecute,
					),
				),
			);
		}
		this._apiKeyError(section, null);
	}

	_buildApiKeyRow(
		section: Element,
		route: string,
		credential: ApiKeyCredential,
		maxKeys: number,
		siteAutoExecute: boolean,
	): HTMLLIElement {
		const keyId = credential.id || "";
		const keyName = credential.name || "API key";
		const isLegacy = credential.legacy === true;
		const isAutoExecute = credential.execution_policy === "safe_auto_execute";

		const item = document.createElement("li");
		item.dataset.role = "api-key-item";
		item.dataset.keyId = keyId;
		item.className =
			"flex flex-col gap-2 rounded-md border border-base-light/60 bg-surface p-3";

		const header = document.createElement("div");
		header.className = "flex flex-wrap items-center justify-between gap-2";

		const titleGroup = document.createElement("div");
		titleGroup.className = "flex min-w-0 flex-wrap items-center gap-1.5";
		const nameEl = document.createElement("span");
		nameEl.dataset.role = "api-key-item-name";
		nameEl.className = "font-semibold text-base-dark break-words";
		nameEl.textContent = keyName;
		titleGroup.append(nameEl);

		if (isLegacy) {
			titleGroup.append(
				primitives.badge({
					text: "Legacy",
					variant: "neutral",
					role: "api-key-policy-badge",
				}),
			);
		} else {
			titleGroup.append(
				primitives.badge({
					text: isAutoExecute ? "Safe auto-execute" : "Review only",
					kind: isAutoExecute ? "project" : undefined,
					variant: isAutoExecute ? "compact" : "neutral",
					role: "api-key-policy-badge",
				}),
			);
		}

		const actions = document.createElement("div");
		actions.className = "flex flex-wrap items-center gap-1.5";

		if (!isLegacy && keyId) {
			const renameBtn = document.createElement("button");
			renameBtn.type = "button";
			renameBtn.dataset.action = "rename-api-key";
			renameBtn.setAttribute("aria-label", `Rename ${keyName}`);
			renameBtn.className =
				"inline-flex items-center rounded-md border border-base-light/70 bg-surface px-2 py-1 text-xs font-semibold text-base-dark hover:bg-base-bg";
			renameBtn.textContent = "Rename";
			renameBtn.addEventListener("click", () => {
				this._startInlineKeyRename(
					item,
					section,
					route,
					credential,
					maxKeys,
					siteAutoExecute,
				);
			});
			actions.append(renameBtn);
		}

		if (keyId) {
			const revokeBtn = document.createElement("button");
			revokeBtn.type = "button";
			revokeBtn.dataset.action = "revoke-api-key";
			revokeBtn.dataset.kind = "delete";
			revokeBtn.setAttribute("aria-label", `Revoke ${keyName}`);
			revokeBtn.className =
				"inline-flex items-center rounded-md border border-delete-light bg-delete-bg px-2 py-1 text-xs font-semibold text-delete-dark hover:bg-delete-light/30";
			revokeBtn.textContent = "Revoke";
			revokeBtn.addEventListener("click", () => {
				void this._revokeApiKeyById(
					section,
					route,
					keyId,
					keyName,
					revokeBtn,
					maxKeys,
					siteAutoExecute,
				);
			});
			actions.append(revokeBtn);
		}

		header.append(titleGroup, actions);

		const meta = document.createElement("p");
		meta.dataset.role = "api-key-item-meta";
		meta.className = "text-xs text-base-medium";
		const prefix = credential.display_prefix || "API key";
		const expiryText = credential.expires_at
			? `Expires ${formatApiKeyTimestamp(credential.expires_at, "")}`
			: "No expiry";
		const lastUsedText = credential.last_used_at
			? `Last used ${formatApiKeyTimestamp(credential.last_used_at, "")}`
			: "Never used";
		meta.textContent = `${prefix} · ${expiryText} · ${lastUsedText}`;

		item.append(header, meta);

		if (!isLegacy && siteAutoExecute && keyId) {
			const policyToggle = primitives.checkbox({
				label: "Allow safe automatic execution",
				checked: isAutoExecute,
				kind: "user",
				data: { role: "api-key-item-policy" },
			});
			const policyInput = policyToggle.querySelector<HTMLInputElement>(
				"input[type='checkbox']",
			);
			if (policyInput) {
				policyInput.setAttribute(
					"aria-label",
					`Allow safe automatic execution for ${keyName}`,
				);
				policyInput.addEventListener("change", () => {
					const nextPolicy = policyInput.checked
						? "safe_auto_execute"
						: "review_only";
					void this._updateApiKey(
						section,
						route,
						keyId,
						{ execution_policy: nextPolicy },
						maxKeys,
						siteAutoExecute,
						() => {
							policyInput.checked = !policyInput.checked;
						},
					);
				});
			}
			item.append(policyToggle);
		}

		return item;
	}

	_startInlineKeyRename(
		item: HTMLLIElement,
		section: Element,
		route: string,
		credential: ApiKeyCredential,
		maxKeys: number,
		siteAutoExecute: boolean,
	) {
		if (item.querySelector("[data-role='api-key-rename-editor']")) return;
		const keyId = credential.id || "";
		const currentName = credential.name || "";

		const editor = document.createElement("div");
		editor.dataset.role = "api-key-rename-editor";
		editor.className = "flex flex-wrap items-center gap-2 pt-1";

		const input = document.createElement("input");
		input.type = "text";
		input.value = currentName;
		input.maxLength = 64;
		input.autocomplete = "off";
		input.setAttribute("data-1p-ignore", "true");
		input.setAttribute("data-lpignore", "true");
		input.setAttribute("data-bwignore", "true");
		input.setAttribute("data-form-type", "other");
		input.setAttribute("aria-label", `New name for ${currentName}`);
		input.dataset.role = "api-key-rename-input";
		input.className = `${STYLES.input} flex-1 min-w-[10rem]`;

		const saveBtn = document.createElement("button");
		saveBtn.type = "button";
		saveBtn.dataset.action = "save-api-key-rename";
		saveBtn.className =
			"inline-flex items-center rounded-md border border-base-light/70 bg-surface px-2.5 py-1.5 text-xs font-semibold text-base-dark hover:bg-base-bg";
		saveBtn.textContent = "Save";

		const cancelBtn = document.createElement("button");
		cancelBtn.type = "button";
		cancelBtn.dataset.action = "cancel-api-key-rename";
		cancelBtn.className =
			"inline-flex items-center rounded-md border border-base-light/50 bg-base-bg px-2.5 py-1.5 text-xs font-semibold text-base-medium hover:text-base-dark";
		cancelBtn.textContent = "Cancel";

		const commit = async () => {
			const nextName = input.value.trim();
			if (!nextName) {
				this._apiKeyError(section, "Key name is required.");
				input.focus();
				return;
			}
			saveBtn.disabled = true;
			await this._updateApiKey(
				section,
				route,
				keyId,
				{ name: nextName },
				maxKeys,
				siteAutoExecute,
				() => {
					saveBtn.disabled = false;
				},
			);
		};

		saveBtn.addEventListener("click", () => void commit());
		cancelBtn.addEventListener("click", () => {
			editor.remove();
			this._apiKeyError(section, null);
		});
		input.addEventListener("keydown", (event) => {
			if (event.key === "Enter" && !event.isComposing) {
				event.preventDefault();
				void commit();
			} else if (event.key === "Escape") {
				event.preventDefault();
				editor.remove();
				this._apiKeyError(section, null);
			}
		});

		editor.append(input, saveBtn, cancelBtn);
		item.append(editor);
		input.focus();
		input.select();
	}

	_apiKeyError(section: Element, message?: string | null) {
		const target = section.querySelector<HTMLElement>(
			"[data-role='api-key-message']",
		);
		if (!target) return;
		target.textContent = message || "";
		target.dataset.visible = Boolean(message).toString();
	}

	async _confirmApiKeyAction(
		section: Element,
		trigger: HTMLButtonElement | null,
		options: ApiKeyConfirmation,
	) {
		const template = section.querySelector<HTMLTemplateElement>(
			"template[data-role='api-key-confirmation-template']",
		);
		const modalElement = template?.content
			?.querySelector("#modal")
			?.cloneNode(true) as HTMLElement | undefined;
		if (!modalElement) {
			captureError(
				new Error("API key confirmation template is missing."),
				trigger,
				this.view?.dataset,
			);
			return false;
		}

		const title = modalElement.querySelector(
			"[data-role='confirmation-title']",
		);
		const description = modalElement.querySelector(
			"[data-role='confirmation-description']",
		);
		const confirm = modalElement.querySelector<HTMLButtonElement>(
			"[data-role='confirmation-confirm']",
		);
		const label = confirm?.querySelector("[data-role='text']");
		if (!title || !description || !confirm || !label) return false;
		title.textContent = options.title;
		description.textContent = options.description;
		label.textContent = options.label;

		const modal = new Modal(this.view, trigger);
		const { promise: confirmation, resolve: settle } =
			Promise.withResolvers<boolean>();
		const remove = modal.remove.bind(modal);
		modal.remove = async () => {
			const result = await remove();
			settle(false);
			return result;
		};
		confirm.addEventListener(
			"click",
			async () => {
				confirm.disabled = true;
				await remove();
				settle(true);
			},
			{ once: true },
		);

		const attached = await modal.attach(modalElement);
		if (!attached) settle(false);
		else confirm.focus();
		return confirmation;
	}

	async _createApiKey(section: Element, route: string) {
		const nameInput = section.querySelector<HTMLInputElement>(
			"[data-role='api-key-name-input']",
		);
		const expirySelect = section.querySelector<HTMLSelectElement>(
			"[data-role='api-key-expiry-input']",
		);
		const policyCheckbox = section.querySelector<HTMLInputElement>(
			"[data-role='api-key-auto-execute-input']",
		);
		const button = section.querySelector<HTMLButtonElement>(
			"[data-action='create-api-key']",
		);
		const name = (nameInput?.value || "").trim();
		if (!name) {
			this._apiKeyError(section, "Enter a name for this API key.");
			nameInput?.focus();
			return;
		}
		const payload = {
			name,
			expiry: expirySelect?.value || "30d",
			execution_policy: policyCheckbox?.checked
				? "safe_auto_execute"
				: "review_only",
		};
		if (button) button.disabled = true;
		const response = await request.post<ApiKeysResponse>(route, payload, {
			replaceErrorPage: false,
		});
		if (button) button.disabled = false;
		if (!response?.ok) return this._apiKeyError(section, response?.error);
		if (nameInput) nameInput.value = "";
		if (policyCheckbox) policyCheckbox.checked = false;
		this._renderApiKeys(section, route, {
			credentials: response.credentials ?? [],
			maxKeys: response.max_keys ?? 10,
			siteAutoExecute:
				response.site_auto_execute ??
				this.target?.dataset?.siteAutoExecute === "true",
			token: response.token ?? null,
		});
	}

	async _updateApiKey(
		section: Element,
		route: string,
		keyId: string,
		patch: {
			name?: string;
			execution_policy?: "review_only" | "safe_auto_execute";
		},
		maxKeys: number,
		siteAutoExecute: boolean,
		onError?: () => void,
	) {
		const response = await request.patch<ApiKeysResponse>(
			`${route}/${encodeURIComponent(keyId)}`,
			patch,
			{ replaceErrorPage: false },
		);
		if (!response?.ok) {
			onError?.();
			return this._apiKeyError(section, response?.error);
		}
		this._renderApiKeys(section, route, {
			credentials: response.credentials ?? [],
			maxKeys: response.max_keys ?? maxKeys,
			siteAutoExecute: response.site_auto_execute ?? siteAutoExecute,
		});
	}

	async _revokeApiKeyById(
		section: Element,
		route: string,
		keyId: string,
		keyName: string,
		trigger: HTMLButtonElement | null,
		maxKeys: number,
		siteAutoExecute: boolean,
	) {
		if (
			!(await this._confirmApiKeyAction(section, trigger, {
				title: "Revoke API key",
				description: `"${keyName}" will stop working immediately. Any client using it will lose access until updated with another key.`,
				label: "Revoke API key",
			}))
		) {
			return;
		}
		if (trigger) trigger.disabled = true;
		const response = await request.delete<ApiKeysResponse>(
			`${route}/${encodeURIComponent(keyId)}`,
			null,
			{ replaceErrorPage: false },
		);
		if (trigger) trigger.disabled = false;
		if (!response?.ok) return this._apiKeyError(section, response?.error);
		this._renderApiKeys(section, route, {
			credentials: response.credentials ?? [],
			maxKeys: response.max_keys ?? maxKeys,
			siteAutoExecute: response.site_auto_execute ?? siteAutoExecute,
		});
	}

	_initGroups(mount: MountedFormState | undefined = this._mount) {
		const target = mount?.target ?? this.target;
		const groupInput = target.querySelector(
			"[data-role='user-groups'] [name='group']",
		);
		if (!groupInput || target.dataset.canEditGroups !== "true") return;

		const control = SectionToggle.facet(
			this,
			groupInput.closest<HTMLElement>("[lp-select]"),
		);
		control.init();
		if (mount) {
			mount.handles._groupSelect = control;
			mount.destroyables.push(control);
		} else {
			this._groupSelect = control;
			this.destroyables.push(control);
		}
	}

	_initPageSelect(mount: MountedFormState | undefined = this._mount) {
		const target = mount?.target ?? this.target;
		const pageInput = target.querySelector(
			"[data-role='page-select'] [name='reassign-page']",
		);
		if (!pageInput) return;

		const control = SectionToggle.facet(
			this,
			pageInput.closest<HTMLElement>("[lp-select]"),
		);
		control.init();
		if (mount) {
			mount.handles._pageSelect = control;
			mount.destroyables.push(control);
		} else {
			this._pageSelect = control;
			this.destroyables.push(control);
		}
	}

	_initRemovePage(mount: MountedFormState | undefined = this._mount) {
		const target = mount?.target ?? this.target;
		const removePageInput = target.querySelector(
			"[data-role='remove-page'] input[name='remove-user']",
		);
		if (!removePageInput) return;
		const handler = (e: Event) => {
			const pageSelect = mount
				? ((mount.handles._pageSelect as SettingsFacet | null) ?? null)
				: this._pageSelect;
			if (
				e.target instanceof HTMLInputElement &&
				e.target.checked &&
				pageSelect
			) {
				pageSelect.select?.clear();
			}
		};
		if (mount?.disposables) {
			mount.disposables.listen(removePageInput, "change", handler);
		} else {
			removePageInput.addEventListener("change", handler);
		}
	}

	get canEditGroups() {
		return this.target.dataset.canEditGroups === "true";
	}

	get canEditAi() {
		return this.target.dataset.canEditAi === "true";
	}

	get canEditName() {
		return this.target.dataset.canEditName === "true";
	}

	_buildNameElement(mount: MountedFormState) {
		const target = mount.target;
		const name = target.dataset.name || "";
		const canEdit =
			!this._isMountReadonly(mount) && target.dataset.canEditName === "true";
		const field = new InputElement(
			{ kind: "user", readonly: !canEdit, mode: canEdit ? "edit" : null },
			{
				input: "text",
				id: "name",
				title: "Name",
				placeholder: "name this user...",
			},
			name,
		).elt;
		if (!field) return null;
		field.querySelector("[data-role='label'] [data-role='clear']")?.remove();
		const input =
			field instanceof HTMLInputElement ? field : field.querySelector("input");
		if (input) input.value = name;
		return field;
	}

	_buildUserAiAccessElement(mount: MountedFormState) {
		const target = mount.target;
		if (target.dataset.canEditAi !== "true") return null;
		const field = new RadioElement(
			this,
			{
				id: "ai_access",
				label: "AI Access",
				required: true,
				layout: "row",
				options: [
					{ label: "None", value: "NONE" },
					{ label: "Ask", value: "ASK" },
					{ label: "Create", value: "CREATE" },
				],
			},
			target.dataset.aiAccess || "NONE",
		).edit;
		field.dataset.role = "ai-access";
		return field;
	}

	_buildNotificationEmailElement(mount: MountedFormState) {
		const target = mount.target;
		if (target.dataset.canEditNotificationEmail !== "true") return null;
		const field = new RadioElement(
			this,
			{
				id: "notification_email_mode",
				label: "Email Notifications",
				required: true,
				layout: "column",
				options: [
					{ label: "No email", value: "NONE" },
					{ label: "Email after five minutes", value: "IMMEDIATE" },
					{ label: "Daily digest at 8:00 AM local time", value: "DAILY" },
				],
			},
			target.dataset.notificationEmailMode || "DAILY",
		).edit;
		field.dataset.role = "notification-email";
		field.className = "space-y-0 rounded-md border border-base-light/60 p-3";
		field.querySelector("legend")?.classList.add("px-1");
		const categories = target.querySelector<HTMLElement>(
			"[data-role='notification-email-categories']",
		);
		if (categories) field.append(categories);
		return field;
	}

	get userCardElement() {
		return this.target.querySelector("[data-role='user-card']");
	}

	buildHtml(mount: MountedFormState = this._ensureMount()) {
		const target = mount.target;
		const card = target.querySelector("[data-role='user-card']");
		const fields = card?.querySelector("[data-role='user-fields']");
		const publicEmailConsent = target.querySelector(
			"[data-role='public-email-consent']",
		);
		const removePage = target.querySelector("[data-role='remove-page']");
		const pageSelect = target.querySelector("[data-role='page-select']");
		const userPage =
			removePage?.closest("[data-role='user-page']") ??
			pageSelect?.closest("[data-role='user-page']");
		fields?.replaceChildren(
			...[
				this._buildNameElement(mount),
				target.querySelector("[data-role='user-email']"),
				target.querySelector("[data-role='user-groups']"),
				target.querySelector("[data-role='user-groups-readonly']"),
				target.querySelector("[data-role='effective-permissions']"),
				this._buildUserAiAccessElement(mount),
				this._buildNotificationEmailElement(mount),
				target.querySelector("[data-role='auto-execute-settings']"),
				target.querySelector("[data-role='api-key-settings']"),
				target.querySelector("[data-role='ai-email-settings']"),
				publicEmailConsent,
				target.querySelector("[data-role='owner-inbound']"),
				userPage,
			].filter((element) => element !== null && element !== undefined),
		);

		return [
			target.querySelector("[data-role='visible-to']"),
			target.querySelector("[data-role='restrict-access']"),
			card,
		].filter((element) => element !== null && element !== undefined);
	}

	get formData() {
		const fields = super.formData;
		const data = new FormData();
		for (const key of ["restrictions", "admin", "group-key"]) {
			for (const value of fields.getAll(key)) data.append(key, value);
		}
		const card = this.userCardElement;
		const name = card?.querySelector<HTMLInputElement>("[name='name']");
		const email = card?.querySelector<HTMLInputElement>("[name='email']");

		const nameValue = name?.value || this.target.dataset.name;
		if (nameValue) data.set("name", nameValue);
		if (email && !email.disabled) {
			data.set("email", email.value);
		}
		const aiAccess = card?.querySelector<HTMLInputElement>(
			"[name='ai_access']:checked",
		);
		if (this.canEditAi && aiAccess) {
			data.set("ai_access", aiAccess.value);
		}
		const notificationEmail = card?.querySelector<HTMLInputElement>(
			"[name='notification_email_mode']:checked",
		);
		if (
			this.target.dataset.canEditNotificationEmail === "true" &&
			notificationEmail
		) {
			data.set("notification_email_mode", notificationEmail.value);
			for (const cat of ["collaboration", "tasks", "ai"]) {
				const checkbox = card?.querySelector<HTMLInputElement>(
					`[name='notification_email_cat_${cat}']`,
				);
				if (checkbox) {
					data.set(
						`notification_email_cat_${cat}`,
						checkbox.checked ? "true" : "false",
					);
				}
			}
		}
		if (this.target.dataset.canEditAutoExecute === "true") {
			const allowAutoExecute = card?.querySelector<HTMLInputElement>(
				"[name='allow_auto_execute']",
			);
			if (allowAutoExecute) {
				data.set(
					"allow_auto_execute",
					allowAutoExecute.checked ? "true" : "false",
				);
			}
		}
		if (this.target.dataset.canEditPublicEmail === "true") {
			const allowSiteEmail = card?.querySelector<HTMLInputElement>(
				"[name='allow_site_email']",
			);
			if (allowSiteEmail) {
				data.set("allow_site_email", allowSiteEmail.checked ? "true" : "false");
			}
		}
		if (this._groupSelect) {
			Array.from(this._groupSelect.select?.values ?? []).forEach((value) => {
				data.append("group", value);
			});
		}
		if (this._pageSelect) {
			Array.from(this._pageSelect.select?.values ?? []).forEach((value) => {
				data.append("reassign-page", value);
			});
		}
		if (this.target.dataset.canEditOwnerInbound === "true") {
			for (const name of [
				"allow_messages_and_mentions",
				"allow_task_assignments",
			]) {
				const toggle = card?.querySelector<HTMLInputElement>(
					`[name='${name}']`,
				);
				if (toggle) data.set(name, toggle.checked ? "true" : "false");
			}
		}
		card?.querySelector<HTMLInputElement>("[name='remove-user']")?.checked &&
			data.set("remove-user", "true");
		data.set("role", "user-settings");
		return data;
	}

	extractRemoteFields(target: HTMLElement): Record<string, string[]> {
		const native = extractNativeControls(target);
		const fields: Record<string, string[]> = { role: ["user-settings"] };
		for (const key of ["restrictions", "admin", "group-key"]) {
			if (native[key]?.length) fields[key] = native[key];
		}
		const card = target.querySelector("[data-role='user-card']");
		const nameValue = target.dataset.name || "";
		if (nameValue) fields.name = [nameValue];
		const email = card?.querySelector<HTMLInputElement>("[name='email']");
		if (email && !email.disabled) fields.email = [email.value];
		if (target.dataset.canEditAi === "true") {
			fields.ai_access = [target.dataset.aiAccess || "NONE"];
		}
		if (target.dataset.canEditNotificationEmail === "true") {
			fields.notification_email_mode = [
				target.dataset.notificationEmailMode || "DAILY",
			];
			for (const cat of ["collaboration", "tasks", "ai"]) {
				const checkbox = card?.querySelector<HTMLInputElement>(
					`[name='notification_email_cat_${cat}']`,
				);
				if (checkbox) {
					fields[`notification_email_cat_${cat}`] = [
						checkbox.checked ? "true" : "false",
					];
				}
			}
		}
		if (target.dataset.canEditAutoExecute === "true") {
			const toggle = card?.querySelector<HTMLInputElement>(
				"[name='allow_auto_execute']",
			);
			if (toggle) {
				fields.allow_auto_execute = [toggle.checked ? "true" : "false"];
			}
		}
		if (target.dataset.canEditPublicEmail === "true") {
			const toggle = card?.querySelector<HTMLInputElement>(
				"[name='allow_site_email']",
			);
			if (toggle) {
				fields.allow_site_email = [toggle.checked ? "true" : "false"];
			}
		}
		if (target.dataset.canEditGroups === "true") {
			const groupRoot = target.querySelector<HTMLElement>(
				"[data-role='user-groups'] [lp-select]",
			);
			const groupInput = target.querySelector(
				"[data-role='user-groups'] [name='group']",
			);
			if (groupInput && groupRoot) {
				const ids = extractPreloadIds(groupRoot);
				if (ids.length) fields.group = ids;
			}
		}
		const pageRoot = target.querySelector<HTMLElement>(
			"[data-role='page-select']",
		);
		const pageInput = target.querySelector(
			"[data-role='page-select'] [name='reassign-page']",
		);
		if (pageInput && pageRoot) {
			const ids = extractPreloadIds(pageRoot);
			if (ids.length) fields["reassign-page"] = ids;
		}
		if (target.dataset.canEditOwnerInbound === "true") {
			for (const name of [
				"allow_messages_and_mentions",
				"allow_task_assignments",
			]) {
				const toggle = card?.querySelector<HTMLInputElement>(
					`[name='${name}']`,
				);
				if (toggle) fields[name] = [toggle.checked ? "true" : "false"];
			}
		}
		if (
			card?.querySelector<HTMLInputElement>("[name='remove-user']")?.checked
		) {
			fields["remove-user"] = ["true"];
		}
		return fields;
	}

	onAfterMountCommit() {
		this.setEntityMetadata();
	}

	postreconcile() {
		const updated = this._updated;
		super.postreconcile();
		if (!updated || this._updated) return;
		this.setEntityMetadata();
	}
}
