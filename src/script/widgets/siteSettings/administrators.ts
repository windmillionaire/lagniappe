import { FacetsBox } from "../../elements/combobox/index.ts";
import type { ENDPOINTS } from "../../shared/endpoints.ts";
import { Modal, request } from "../../shared/index.ts";
import { SiteSetting, type SiteSettingAttributes } from "./base.ts";

type AdministratorEndpoints = ReturnType<typeof ENDPOINTS.SiteAdministrators>;

interface Administrator {
	key: string | null;
	name: string;
	email: string;
	page_url?: string | null;
	last_login: string | null;
	awaiting_first_sign_in: boolean;
	is_owner: boolean;
}

interface AdministratorResponse {
	administrators?: Administrator[];
	administrator_candidates?: Administrator[];
	can_manage_administrators?: boolean;
}

/**
 * Renders the primary Owner and additional-Administrator roster.
 *
 */
export class SiteAdministrators extends SiteSetting<AdministratorEndpoints> {
	declare _administrators: Administrator[];
	declare _candidates: Administrator[];
	declare _canManage: boolean;
	declare _demotionModal: Modal | null;
	declare form: HTMLFormElement | null;
	declare list: HTMLElement | null;
	declare error: HTMLElement | null;
	declare selector?: FacetsBox;

	constructor(attributes: SiteSettingAttributes<AdministratorEndpoints>) {
		super(attributes);
		this._administrators = [];
		this._candidates = [];
		this._canManage = false;
		this._demotionModal = null;
		this._submit = this._submit.bind(this);
		this._click = this._click.bind(this);
		this._syncSubmit = this._syncSubmit.bind(this);
	}

	init() {
		this.form = this.target.querySelector<HTMLFormElement>(
			"[data-role='administrator-form']",
		);
		this.list = this.target.querySelector<HTMLElement>(
			"[data-role='administrator-list']",
		);
		this.error = this.target.querySelector<HTMLElement>(
			"[data-role='administrator-error']",
		);
		const input = this.form?.querySelector<HTMLInputElement>(
			"input[name='user_key']",
		);
		if (!input) return;
		this.selector = new FacetsBox(input);
		this.selector.init();
		this.form?.addEventListener("submit", this._submit);
		this.form?.addEventListener("updated", this._syncSubmit);
		this.form?.addEventListener("change", this._syncSubmit);
		this.list?.addEventListener("click", this._click);
		this._syncSubmit();
	}

	updated(response: AdministratorResponse) {
		this._administrators = response.administrators || [];
		this._candidates = response.administrator_candidates || [];
		this._canManage = response.can_manage_administrators === true;
	}

	postreconcile() {
		this._render();
	}

	_render() {
		if (!this.list || !this.form) return;
		this.list.replaceChildren(
			...this._administrators.map((administrator) =>
				this._administratorRow(administrator),
			),
		);

		this.selector?.clear({ notify: false });
		this.selector?.updatePanel("");
		this.form.dataset.visible = this._canManage ? "true" : "false";
		this._syncSubmit();
		this.updateSummary(
			`${this._administrators.length} ${this._administrators.length === 1 ? "administrator" : "administrators"}`,
		);
	}

	_syncSubmit() {
		if (!this.form) return;
		const select = this.form.querySelector<HTMLSelectElement>(
			"select[name='user_key']",
		);
		const submit = this.form.querySelector<HTMLButtonElement>(
			"button[type='submit']",
		);
		if (submit) submit.disabled = !this._candidates.length || !select?.value;
	}

	_administratorRow(administrator: Administrator) {
		const item = document.createElement("li");
		item.dataset.role = "administrator";
		item.dataset.owner = administrator.is_owner ? "true" : "false";
		item.className =
			"flex flex-col gap-2 rounded-md border border-base-light/70 bg-surface/90 p-3 sm:flex-row sm:items-center sm:justify-between";

		const details = document.createElement("div");
		const nameRow = document.createElement("div");
		nameRow.className =
			"flex flex-wrap items-center gap-1.5 text-sm font-semibold text-base-dark";
		if (administrator.page_url) {
			const link = document.createElement("a");
			link.href = administrator.page_url;
			link.className = "text-user-default underline hover:text-user-dark";
			link.textContent = administrator.name;
			nameRow.append(link);
		} else {
			const name = document.createElement("strong");
			name.textContent = administrator.name;
			nameRow.append(name);
		}
		if (administrator.is_owner) {
			const ownerTag = document.createElement("span");
			ownerTag.className = "font-normal text-base-medium";
			ownerTag.textContent = "— Primary Owner";
			nameRow.append(ownerTag);
		}
		const email = document.createElement("span");
		email.className = "block text-xs text-base-medium";
		email.textContent = administrator.email;
		const status = document.createElement("span");
		status.className = "block text-xs text-base-medium";
		status.dataset.role = "administrator-last-login";
		status.textContent = administrator.awaiting_first_sign_in
			? "Awaiting first sign-in"
			: administrator.last_login
				? `Last signed in ${new Date(administrator.last_login).toLocaleString()}`
				: "Never signed in";
		details.append(nameRow, email, status);
		item.append(details);

		if (this._canManage && !administrator.is_owner && administrator.key) {
			const button = document.createElement("button");
			button.type = "button";
			button.dataset.role = "demote-administrator";
			button.dataset.key = administrator.key;
			button.dataset.name = administrator.name;
			button.dataset.kind = "delete";
			button.className =
				"action-button shrink-0 rounded-md px-3 py-1.5 text-sm font-semibold";
			button.textContent = "Remove Administrator";
			item.append(button);
		}
		return item;
	}

	async _submit(event: SubmitEvent) {
		event.preventDefault();
		const select = this.form?.querySelector<HTMLSelectElement>(
			"select[name='user_key']",
		);
		if (!select?.value) return;
		this._showError();
		const response = await request.post<AdministratorResponse>(
			this.endpoints.promote,
			{ user_key: select.value },
		);
		if (!response?.ok) return this._showError(response?.error);
		this.updated(response);
		this._render();
	}

	async _click(event: MouseEvent) {
		const target = event.target;
		if (!(target instanceof Element)) return;
		const button = target.closest<HTMLButtonElement>(
			"[data-role='demote-administrator']",
		);
		if (!button?.dataset.key || !this.list?.contains(button)) return;
		const route = this.endpoints.demote(button.dataset.key);
		this._showError();
		this._demotionModal?.destroy();
		const modal = new Modal(this.view, button);
		this._demotionModal = modal;
		await modal.load(route, (modalElt) => {
			const confirm = modalElt.querySelector<HTMLButtonElement>(
				"[data-role='delete']",
			);
			if (!confirm) return false;
			let submitting = false;
			confirm.addEventListener("click", async () => {
				if (submitting) return;
				submitting = true;
				confirm.disabled = true;
				const spinner = confirm.querySelector<HTMLElement>("#spinner");
				if (spinner) spinner.dataset.visible = "true";

				const response = await request.delete<AdministratorResponse>(route);
				if (!response?.ok) {
					submitting = false;
					confirm.disabled = false;
					if (spinner) spinner.dataset.visible = "false";
					this._showError(response?.error);
					return;
				}

				await modal.remove();
				if (this._demotionModal === modal) this._demotionModal = null;
				this.updated(response);
				this._render();
			});
		});
		if (this._demotionModal !== modal || !modal.modal) return;

		const confirm = modal.modal.querySelector<HTMLButtonElement>(
			"[data-role='delete']",
		);
		if (!confirm) return;
		const activeModal = modal.modal;
		const closeBtn =
			activeModal.querySelector<HTMLElement>("[lp-control='close']") ?? confirm;
		closeBtn.focus();
		requestAnimationFrame(() => {
			if (
				this._demotionModal === modal &&
				activeModal.isConnected &&
				!activeModal.contains(document.activeElement)
			) {
				closeBtn.focus();
			}
		});
	}

	_showError(message = "") {
		if (!this.error) return;
		this.error.textContent = message;
		this.error.dataset.visible = message ? "true" : "false";
	}

	destroy() {
		this._demotionModal?.destroy();
		this._demotionModal = null;
		this.form?.removeEventListener("submit", this._submit);
		this.form?.removeEventListener("updated", this._syncSubmit);
		this.form?.removeEventListener("change", this._syncSubmit);
		this.list?.removeEventListener("click", this._click);
		this.selector?.destroy();
		super.destroy();
	}
}
