import type { ComboboxOption } from "../elements/combobox/combobox.ts";
import { InputElement } from "../elements/input.ts";
import { SectionToggle } from "../elements/sectionToggle.ts";
import { TextareaElement } from "../elements/textarea.ts";
import { withTransition } from "../shared/transitions.ts";
import type { LoadedWidget } from "../types/widgets";
import {
	FormWidget,
	type FormWidgetSettings,
	type InitFormOptions,
	type MountedFormState,
} from "./base/formWidget.ts";

const TASK_BUTTONS = {
	selectUser: "facet",
	selectForm: "facet",
	selectProject: "facet",
	selectCategory: "facet",
	schedule: "date",
	uploadFile: "upload",
} as const;

type TaskControl = ReturnType<
	(typeof SectionToggle)[(typeof TASK_BUTTONS)[keyof typeof TASK_BUTTONS]]
>;
type TaskButtons = Partial<Record<string, TaskControl>> & {
	selectForm?: ReturnType<typeof SectionToggle.facet>;
};
type TaskSettingsComponent = NonNullable<FormWidget["component"]> & {
	elt: HTMLElement;
	widgets: {
		TaskForm?: LoadedWidget;
		PageTaskList?: { itemCount: number };
		HomeTaskList?: { scope?: string };
	};
};
type TaskSettingsSelection = CustomEvent<{
	name: string;
	options: Record<string, ComboboxOption & { form?: ComboboxOption }>;
}>;

export class BaseTaskSettings extends FormWidget {
	declare component: TaskSettingsComponent | null | undefined;
	declare private _fallbackButtons?: TaskButtons;
	declare private _fallbackActions?: HTMLElement | null;

	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.buttons = {};
		this._actions = null;
		this._formUpdatedListener = this._formUpdatedListener.bind(this);
	}

	get buttons(): TaskButtons {
		if (this._mount) {
			let buttons = this._mount.handles.buttons as TaskButtons | undefined;
			if (!buttons) {
				buttons = {};
				this._mount.handles.buttons = buttons;
			}
			return buttons;
		}
		if (!this._fallbackButtons) {
			this._fallbackButtons = {};
		}
		return this._fallbackButtons;
	}

	set buttons(value: TaskButtons) {
		if (this._mount) {
			this._mount.handles.buttons = value;
		} else {
			this._fallbackButtons = value;
		}
	}

	get _actions(): HTMLElement | null {
		if (this._mount) {
			return (this._mount.handles._actions as HTMLElement | null) ?? null;
		}
		return this._fallbackActions ?? null;
	}

	set _actions(value: HTMLElement | null) {
		if (this._mount) {
			this._mount.handles._actions = value;
		} else {
			this._fallbackActions = value;
		}
	}

	_formUpdatedListener(e: Event) {
		const detail = (e as TaskSettingsSelection).detail;
		const project = detail.options ? Object.values(detail.options)[0] : null;
		const formControl = this.buttons.selectForm;
		if (
			detail.name === "project" &&
			project?.form &&
			formControl &&
			!formControl.readonly
		) {
			if (formControl.details?.id !== project.form.id) {
				formControl.clear();
				formControl.addOption(project.form);
			}
		} else if (detail.name === "form") {
			const options = Object.keys(detail.options);
			if (options.length === 0) return;

			const formKey = Object.keys(detail.options)[0];
			const component = this.component;
			if (!component) return;
			const existingForm = component.elt.querySelector<HTMLElement>(
				`[data-widget="TaskForm"]`,
			)?.dataset.formKey;
			if (!existingForm || existingForm === formKey) return;

			const form = component.widgets.TaskForm;
			void withTransition(
				() => {
					form?.destroy?.();
					delete component.widgets.TaskForm;
					component.elt.querySelector(`[data-widget="TaskForm"]`)?.remove();
					component.elt.querySelector('[lp-control="form"]')?.remove();
				},
				{ label: "task-settings:replace-attached-form" },
			);
		}
	}

	buildHtml(mount: MountedFormState = this._ensureMount()) {
		return [
			this._buildNameElement(mount),
			this._buildDescriptionElement(mount),
			mount.target.querySelector<HTMLElement>("[data-role='action-buttons']"),
		];
	}

	get actions() {
		return this.target.querySelector<HTMLElement>(
			"[data-role='action-buttons']",
		);
	}

	async _initForm(options?: InitFormOptions) {
		await super._initForm(options);
		await this._initActions(options?.mount);
	}

	async _initActions(mount: MountedFormState | undefined = this._mount) {
		const target = mount?.target ?? this.target;
		const actions =
			target?.querySelector<HTMLElement>("[data-role='action-buttons']") ??
			null;
		if (!actions) return;

		const buttons = Array.from(
			actions.querySelectorAll<HTMLButtonElement>("button[data-action]"),
		);
		if (buttons.length === 0) return;

		const buttonsMap: TaskButtons = {};
		if (mount) {
			mount.handles.buttons = buttonsMap;
		} else {
			this.buttons = buttonsMap;
		}
		const destroyables = mount?.destroyables ?? this.destroyables;

		for (const button of buttons) {
			const action = button.dataset.action;
			if (!action || !(action in TASK_BUTTONS)) continue;
			const factory = TASK_BUTTONS[action as keyof typeof TASK_BUTTONS];
			const control =
				factory && SectionToggle[factory]
					? SectionToggle[factory](this, button)
					: null;
			if (!control) continue;

			await control.init();
			if (mount?.disposables?.disposed) {
				if ("destroy" in control && typeof control.destroy === "function") {
					(control as { destroy(): void }).destroy();
				}
				return;
			}
			buttonsMap[action] = control;
			if ("destroy" in control && typeof control.destroy === "function") {
				destroyables.push(control as { destroy(): void });
			}
		}

		if (mount?.disposables) {
			mount.disposables.listen(actions, "updated", this._formUpdatedListener);
			mount.handles._actions = actions;
		} else {
			actions.addEventListener("updated", this._formUpdatedListener);
			this._actions = actions;
		}
	}

	_buildPageElement(mount: MountedFormState) {
		return this._facetElement(mount, '[data-role="page-select"]');
	}

	_buildNameElement(mount: MountedFormState) {
		const nameElement = new InputElement(
			{
				kind: "task",
				readonly: this._isMountReadonly(mount),
			},
			{
				id: "name",
				title: "Name",
				input: "text",
				placeholder: "name this task...",
			},
			mount.target.dataset.name,
		).elt;

		return nameElement;
	}

	_buildDescriptionElement(mount: MountedFormState) {
		return new TextareaElement(
			{
				kind: "task",
				readonly: this._isMountReadonly(mount),
			},
			{
				id: "description",
				title: "Description",
				input: "textarea",
				placeholder: "describe this task...",
			},
			mount.target.dataset.description,
		).elt;
	}

	get formData() {
		const data = super.formData;
		["task-file", "mimetype"].forEach((name) => {
			data.delete(name);
		});
		return data;
	}

	_facetElement(mount: MountedFormState, selector: string) {
		const target = mount.target.querySelector<HTMLElement>(selector);
		if (!target) return null;

		const control = SectionToggle.facet(this, target);
		control.init();
		mount.destroyables.push(control);
		return control.elt;
	}

	destroy() {
		if (!this._mount?.disposables) {
			this._actions?.removeEventListener("updated", this._formUpdatedListener);
		}
		this._actions = null;
		super.destroy();
		this.buttons = {};
	}
}

export class TaskSettings extends BaseTaskSettings {
	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.messages = {
			submit: "Update Task",
			submitting: "Updating",
			submitted: "Task Updated",
		};
	}
}

export class TaskMove extends BaseTaskSettings {
	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.messages = {
			submit: "Move Task",
			submitting: "Moving",
			submitted: "Task Moved",
		};
	}

	buildHtml(mount: MountedFormState = this._ensureMount()) {
		return [this._buildPageElement(mount)];
	}
}

export class TaskCombine extends FormWidget {
	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.messages = {
			submit: "Combine Tasks",
			submitting: "Combining",
			submitted: "Tasks Combined",
		};
	}
}

export class CreateUserTask extends BaseTaskSettings {
	declare _resetAfterCreate?: boolean;

	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.messages = {
			submit: "Create Personal Task",
			submitting: "Creating",
			submitted: "Task Created",
		};
	}

	override get formData() {
		const data = super.formData;
		const scope =
			this.component?.widgets?.HomeTaskList?.scope ||
			this.component?.elt?.querySelector<HTMLElement>(
				"[data-widget='HomeTaskList']",
			)?.dataset.scope;
		if (scope) data.set("scope", scope);
		return data;
	}

	postreconcile() {
		if (this._resetAfterCreate) {
			this.commitReset();
			this._resetAfterCreate = false;
		}
		super.postreconcile();
		if (this.target.dataset.visible === "true") {
			this.target
				.querySelector<HTMLInputElement>("input[name='name']")
				?.focus();
		}
	}

	async created() {
		await this.prepareReset();
		this._resetAfterCreate = true;
	}

	offline() {
		return {
			action: "create",
			kind: "task",
		};
	}
}

export class CreateTask extends BaseTaskSettings {
	declare _resetAfterCreate?: boolean;
	declare _closeAfterCreate?: string | null;

	constructor(attributes: FormWidgetSettings) {
		super(attributes);
		this.messages = {
			submit: "Create Task",
			submitting: "Creating",
			submitted: "Task Created",
		};

		if (this.component?.widgets.PageTaskList?.itemCount === 0) {
			delete this.target.dataset.close;
		}
	}

	postreconcile() {
		if (this._resetAfterCreate) {
			this.commitReset();
			this._resetAfterCreate = false;
		}
		if (this._closeAfterCreate) {
			this.target.dataset.close = this._closeAfterCreate;
			this._closeAfterCreate = null;
		}
		super.postreconcile();
		if (this.target.dataset.visible === "true") {
			this.target
				.querySelector<HTMLInputElement>("input[name='name']")
				?.focus();
		}
	}

	async created() {
		await this.prepareReset();
		this._resetAfterCreate = true;
		if ((this.component?.widgets.PageTaskList?.itemCount ?? 0) > 0) {
			this._closeAfterCreate = "tasks:PageTaskList";
		}
	}
}
