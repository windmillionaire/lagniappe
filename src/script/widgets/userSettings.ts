import { InputElement } from "../elements/input.ts";
import { RadioElement } from "../elements/radio.ts";
import { SectionToggle } from "../elements/sectionToggle.ts";
import {
	extractNativeControls,
	extractPreloadIds,
} from "../forms/stateSnapshot.ts";
import { captureError, Modal, request } from "../shared/index.ts";
import {
	FormWidget,
	type FormWidgetSettings,
	type InitFormOptions,
	type MountedFormState,
} from "./base/formWidget.ts";

interface ApiKeyCredential {
	active?: boolean;
	expires_at?: string;
	display_prefix?: string;
}
interface ApiKeyResponse {
	credential: ApiKeyCredential | null;
	token: string | null;
}
interface ApiKeyConfirmation {
	title: string;
	description: string;
	label: string;
}
type SettingsFacet = ReturnType<typeof SectionToggle.facet>;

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
	}

	_initApiKey(mount: MountedFormState | undefined = this._mount) {
		const target = mount?.target ?? this.target;
		const section = target.querySelector("[data-role='api-key-settings']");
		const route = target.dataset.apiKeyRoute;
		if (!section || !route) return;

		const controller = new AbortController();
		const signal = controller.signal;
		section
			.querySelector<HTMLButtonElement>("[data-action='issue-api-key']")
			?.addEventListener(
				"click",
				() => void this._issueApiKey(section, route),
				{ signal },
			);
		section
			.querySelector<HTMLButtonElement>("[data-action='revoke-api-key']")
			?.addEventListener(
				"click",
				() => void this._revokeApiKey(section, route),
				{ signal },
			);
		const destroyables = mount?.destroyables ?? this.destroyables;
		destroyables.push({
			destroy: () => controller.abort(),
		});
		void request
			.get<ApiKeyResponse>(route, null, { signal, replaceErrorPage: false })
			.then((response) => {
				if (signal.aborted) return;
				if (response?.ok) this._renderApiKey(section, response.credential);
				else this._apiKeyError(section, response?.error);
			});
	}

	_renderApiKey(
		section: Element,
		credential: ApiKeyCredential | null = {},
		token: string | null = null,
	) {
		const active = credential?.active === true;
		const status = section.querySelector("[data-role='api-key-status']");
		const issue = section.querySelector<HTMLButtonElement>(
			"[data-action='issue-api-key']",
		);
		const revoke = section.querySelector<HTMLButtonElement>(
			"[data-action='revoke-api-key']",
		);
		const secret = section.querySelector<HTMLElement>(
			"[data-role='api-key-secret']",
		);
		const value = section.querySelector("[data-role='api-key-value']");
		if (status) {
			const expires = credential?.expires_at
				? new Date(credential.expires_at).toLocaleString()
				: null;
			status.textContent = active
				? `${credential.display_prefix || "API key"} — expires ${expires}`
				: "No active API key.";
		}
		if (issue)
			issue.textContent = active ? "Regenerate API key" : "Generate API key";
		if (revoke) revoke.dataset.visible = active.toString();
		if (secret) secret.dataset.visible = Boolean(token).toString();
		if (value) value.textContent = token || "";
		this._apiKeyError(section, null);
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

	async _issueApiKey(section: Element, route: string) {
		const issue = section.querySelector<HTMLButtonElement>(
			"[data-action='issue-api-key']",
		);
		const isRotation = issue?.textContent?.includes("Regenerate");
		if (
			isRotation &&
			!(await this._confirmApiKeyAction(section, issue, {
				title: "Regenerate API key",
				description:
					"The current key will stop working immediately. Any client using it must be updated with the new key.",
				label: "Regenerate API key",
			}))
		) {
			return;
		}
		if (issue) issue.disabled = true;
		const response = await request.post<ApiKeyResponse>(route, {});
		if (issue) issue.disabled = false;
		if (!response?.ok) return this._apiKeyError(section, response?.error);
		this._renderApiKey(section, response.credential, response.token);
	}

	async _revokeApiKey(section: Element, route: string) {
		const revoke = section.querySelector<HTMLButtonElement>(
			"[data-action='revoke-api-key']",
		);
		if (
			!(await this._confirmApiKeyAction(section, revoke, {
				title: "Revoke API key",
				description:
					"This key will stop working immediately. Any client using it will lose access until a new key is generated.",
				label: "Revoke API key",
			}))
		) {
			return;
		}
		if (revoke) revoke.disabled = true;
		const response = await request.delete<ApiKeyResponse>(route);
		if (revoke) revoke.disabled = false;
		if (!response?.ok) return this._apiKeyError(section, response?.error);
		this._renderApiKey(section, response.credential);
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

	get nameElement() {
		const name = this.target.dataset.name || "";
		const canEdit = !this.readonly && this.canEditName;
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

	get userEmailElement() {
		return this.target.querySelector("[data-role='user-email']");
	}

	get userAiAccessElement() {
		if (!this.canEditAi) return null;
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
			this.target.dataset.aiAccess || "NONE",
		).edit;
		field.dataset.role = "ai-access";
		return field;
	}

	get notificationEmailElement() {
		if (this.target.dataset.canEditNotificationEmail !== "true") return null;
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
			this.target.dataset.notificationEmailMode || "DAILY",
		).edit;
		field.dataset.role = "notification-email";
		field.className = "space-y-0 rounded-md border border-user-default p-3";
		field.querySelector("legend")?.classList.add("px-1");
		return field;
	}

	get userGroupsElement() {
		return this.target.querySelector("[data-role='user-groups']");
	}

	get apiKeyElement() {
		return this.target.querySelector("[data-role='api-key-settings']");
	}

	get autoExecuteElement() {
		return this.target.querySelector("[data-role='auto-execute-settings']");
	}

	get ownerInboundElement() {
		return this.target.querySelector("[data-role='owner-inbound']");
	}

	get userCardElement() {
		return this.target.querySelector("[data-role='user-card']");
	}

	get pageSelectElement() {
		return this.target.querySelector("[data-role='page-select']");
	}

	get removePageElement() {
		return this.target.querySelector("[data-role='remove-page']");
	}

	get html() {
		const card = this.userCardElement;
		const fields = card?.querySelector("[data-role='user-fields']");
		const publicEmailConsent = this.target.querySelector(
			"[data-role='public-email-consent']",
		);
		const userPage =
			this.removePageElement?.closest("[data-role='user-page']") ??
			this.pageSelectElement?.closest("[data-role='user-page']");
		fields?.replaceChildren(
			...[
				this.nameElement,
				this.userEmailElement,
				this.userGroupsElement,
				this.userAiAccessElement,
				this.notificationEmailElement,
				this.autoExecuteElement,
				this.apiKeyElement,
				publicEmailConsent,
				this.ownerInboundElement,
				userPage,
			].filter((element) => element !== null && element !== undefined),
		);

		return [
			this.target.querySelector("[data-role='visible-to']"),
			this.target.querySelector("[data-role='restrict-access']"),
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
