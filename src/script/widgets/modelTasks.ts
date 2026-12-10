import { BaseList, type ListAttributes } from "../elements/base/baseList.ts";
import { InputElement } from "../elements/input.ts";
import { SectionToggle } from "../elements/sectionToggle.ts";
import { extractPreloadIds } from "../forms/stateSnapshot.ts";
import { request } from "../shared/index.ts";
import { withTransition } from "../shared/transitions.ts";
import {
	FormWidget,
	type FormWidgetSettings,
	type MountedFormState,
} from "./base/formWidget.ts";

class ModelTask extends FormWidget {
	declare private _fallbackNameElement?: InputElement;

	get nameElement(): InputElement {
		if (this._mount) {
			return this._mount.handles.nameElement as InputElement;
		}
		return this._fallbackNameElement as InputElement;
	}

	set nameElement(value: InputElement) {
		if (this._mount) {
			this._mount.handles.nameElement = value;
		} else {
			this._fallbackNameElement = value;
		}
	}

	_buildFormSelectElement(mount: MountedFormState) {
		const target = mount.target.querySelector<HTMLElement>(
			'[data-action="select-form"]',
		);
		if (!target) return null;

		const control = SectionToggle.facet(this, target);
		control.init();
		mount.destroyables.push(control);
		return control.elt;
	}

	buildHtml(mount: MountedFormState = this._ensureMount()) {
		const nameElement = new InputElement(
			{
				kind: "task",
				readonly: this._isMountReadonly(mount),
			},
			{
				id: "name",
				name: "name",
				title: "Name",
				input: "text",
				required: true,
				label: "Name",
			},
			mount.target.dataset.name || "",
		);
		mount.handles.nameElement = nameElement;
		return [nameElement.elt, this._buildFormSelectElement(mount)];
	}
}

export class CreateModelTask extends ModelTask {
	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.messages = {
			submit: "Create Model Task",
			submitting: "Creating Model Task",
			submitted: "Model Task Created",
		};
	}

	postreconcile() {
		const created = this._created;
		super.postreconcile();

		if (created) {
			this.nameElement.clear();
			if (this.visible) this.form?.success();
			this.form?.resetSubmitButton();
		}
		if (this.visible) this.nameElement.focus();
	}
}

export class ModelTaskInfo extends ModelTask {
	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.messages = {
			submit: "Update Model Task",
			submitting: "Updating Model Task",
			submitted: "Model Task Updated",
		};
	}

	extractRemoteFields(target: HTMLElement): Record<string, string[]> {
		const fields: Record<string, string[]> = {
			name: [target.dataset.name || ""],
		};
		const formEl = target.querySelector<HTMLElement>(
			'[data-action="select-form"]',
		);
		if (
			formEl &&
			(this.readonly ||
				(!(formEl as HTMLButtonElement).disabled &&
					formEl.dataset.readonly !== "true"))
		) {
			const formIds = extractPreloadIds(formEl);
			if (formIds.length) fields.form = formIds;
		}
		return fields;
	}

	postreconcile() {
		super.postreconcile();
		const component = this.component?.elt;
		if (!component) return;
		const name =
			this.nameElement?.value ||
			this.target.dataset.name ||
			component.dataset.title ||
			"";
		if (!name) return;

		component.dataset.title = name;
		const title = component.querySelector("span[data-role='title']");
		if (title && name !== title.textContent) {
			title.textContent = name;
		}
	}
}

interface ModelTaskListSettings extends ListAttributes {
	component: ListAttributes["component"] & { elt: HTMLElement };
	view: ListAttributes["view"] & { online?: boolean };
}

export class ModelTaskList extends BaseList {
	declare component: ModelTaskListSettings["component"];
	declare view: ModelTaskListSettings["view"];
	declare _moving: boolean;
	declare _observer?: MutationObserver;

	constructor(attributes: ModelTaskListSettings) {
		super(attributes);
		this._click = this._click.bind(this);
		this._moving = false;
	}

	init() {
		this.component.elt.addEventListener("click", this._click);
		this._observer = new MutationObserver(() => this._updateMoveButtons());
		this._observeRows();
	}

	get rows() {
		return Array.from(
			this.target.querySelectorAll<HTMLLIElement>(":scope > li[lp-entity]"),
		);
	}

	_observeRows() {
		this._observer?.disconnect();
		this._observer?.observe(this.target, { childList: true });
		this._updateMoveButtons();
	}

	_updateMoveButtons() {
		const rows = this.rows;
		rows.forEach((row, index) => {
			for (const button of row.querySelectorAll<HTMLButtonElement>(
				"[data-role='move-model']",
			)) {
				const atEnd =
					button.dataset.direction === "up"
						? index === 0
						: index === rows.length - 1;
				button.disabled =
					this._moving ||
					Boolean(this.readonly) ||
					this.view.online === false ||
					atEnd;
			}
		});
	}

	sync() {
		this._updateMoveButtons();
	}

	async _click(event: MouseEvent) {
		const button =
			event.target instanceof Element
				? event.target.closest<HTMLButtonElement>("[data-role='move-model']")
				: null;
		if (!button || !this.target.contains(button)) return;
		event.preventDefault();
		event.stopPropagation();
		if (
			button.disabled ||
			this._moving ||
			this.readonly ||
			this.view.online === false
		)
			return;
		const rows = this.rows;
		const row = button.closest<HTMLLIElement>("li[lp-entity]");
		if (!row) return;
		const index = rows.indexOf(row);
		const next = index + (button.dataset.direction === "up" ? -1 : 1);
		if (index < 0 || next < 0 || next >= rows.length) return;
		[rows[index], rows[next]] = [rows[next], rows[index]];
		const error = this.component.elt.querySelector<HTMLElement>(
			"[data-role='model-order-error']",
		);
		const route = this.target.dataset.reorderRoute;
		if (!route) return;
		if (error) error.dataset.visible = "false";
		this._moving = true;
		this.target.setAttribute("aria-busy", "true");
		this._updateMoveButtons();
		try {
			const response = await request.put<{ model_tasks: string[] }>(
				route,
				{
					model_tasks: rows.map((row) => row.dataset.key),
				},
				{ replaceErrorPage: false },
			);
			if (!response?.ok) {
				if (error) {
					error.textContent =
						response?.error ||
						"Could not save the model task order. Try again.";
					error.dataset.visible = "true";
				}
				return;
			}
			const current = new Map(this.rows.map((row) => [row.dataset.key, row]));
			await withTransition(
				() => {
					response.model_tasks?.forEach((key, order) => {
						const row = current.get(key);
						if (!row) return;
						row.dataset.order = String(order + 1);
						this.target.append(row);
					});
				},
				{ label: "model-tasks:reorder" },
			);
		} finally {
			this._moving = false;
			this.target.setAttribute("aria-busy", "false");
			this._updateMoveButtons();
			if (button.isConnected && !button.disabled)
				button.focus({ preventScroll: true });
		}
	}

	_sortRows() {
		const rows = this.rows;
		const ordered = [...rows].sort(
			(a, b) => Number(a.dataset.order) - Number(b.dataset.order),
		);
		if (ordered.some((row, index) => row !== rows[index]))
			this.target.append(...ordered);
	}

	_syncRows() {
		this._sortRows();
		this._observeRows();
		this.target.setAttribute("loaded", "");
	}

	onAfterSwap() {
		this._sortRows();
		this._observeRows();
	}

	onAfterCommitRefresh() {
		this._syncRows();
	}

	postreconcile() {
		super.postreconcile();
		this._syncRows();
	}

	destroy() {
		if (this._destroyed) return;
		this.component.elt.removeEventListener("click", this._click);
		this._observer?.disconnect();
		super.destroy();
	}
}
