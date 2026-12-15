import { STYLES } from "../generated/styles.mjs";
import type { Disposables } from "../shared/disposables.ts";
import { withTransition } from "../shared/transitions.ts";
import { type AutofillParent, AutofillUpload } from "./autofill.ts";
import { buttons } from "./buttons.ts";
import { primitives } from "./primitives.ts";

interface SectionMountContext {
	target: HTMLElement;
	destroyables?: { destroy?(): void }[];
	disposables?: Disposables;
}

const autofill = (
	form: AutofillParent & { destroyables: { destroy?(): void }[] },
	mount?: SectionMountContext,
) => {
	const target = mount?.target ?? form.target;
	const destroyables = mount?.destroyables ?? form.destroyables;
	const section = target.querySelector<HTMLElement>('[data-role="autofill"]');
	if (!section) return null;

	const autofill = new AutofillUpload({
		target: section,
		parent: form,
		listenerTarget: target,
	});
	autofill.init();
	destroyables.push(autofill);
	return section;
};

const generateEntityForm = (
	form: { target: HTMLElement },
	mount?: SectionMountContext,
) => {
	const target = mount?.target ?? form.target;
	const section = target.querySelector<HTMLElement>(
		'div[data-role="generate"]',
	);
	if (!section) return null;

	const manualButton = section.querySelector<HTMLButtonElement>(
		'button[data-role="manual"]',
	);
	const aiButton = section.querySelector<HTMLButtonElement>(
		'button[data-role="ai"]',
	);
	const generate = section.querySelector<HTMLInputElement>('[name="generate"]');
	const description = section.querySelector<HTMLElement>(
		'[name="user_description"]',
	);
	const aiFields = section.querySelectorAll<HTMLElement>(
		'[data-role="ai"]:not(button)',
	);
	if (!manualButton || !aiButton || !generate || !description) return section;

	const setMode = (mode: string) => {
		target.dataset.mode = mode;
		aiFields.forEach((element) => {
			element.dataset.visible = mode === "ai" ? "true" : "false";
		});
		target
			.querySelectorAll<HTMLElement>('[data-role="manual"]')
			.forEach((element) => {
				if (!section.contains(element)) {
					element.dataset.visible = mode === "manual" ? "true" : "false";
				}
			});
	};

	setMode(target.dataset.mode || "manual");

	const onAiClick = () => {
		withTransition(() => {
			const changed = !generate.checked;
			setMode("ai");
			manualButton.dataset.active = "false";
			aiButton.dataset.active = "true";
			generate.checked = true;
			if (changed)
				generate.dispatchEvent(new Event("change", { bubbles: true }));
			description.focus();
		});
	};

	const onManualClick = () => {
		withTransition(() => {
			const changed = generate.checked;
			setMode("manual");
			manualButton.dataset.active = "true";
			aiButton.dataset.active = "false";
			generate.checked = false;
			if (changed)
				generate.dispatchEvent(new Event("change", { bubbles: true }));
		});
	};

	if (mount?.disposables) {
		mount.disposables.listen(aiButton, "click", onAiClick);
		mount.disposables.listen(manualButton, "click", onManualClick);
	} else {
		aiButton.addEventListener("click", onAiClick);
		manualButton.addEventListener("click", onManualClick);
	}

	return section;
};

const generateImageForm = () => {
	const container = document.createElement("div");
	container.dataset.role = "generate-image";
	container.className = "flex flex-col gap-4";
	container.dataset.visible = "false";

	const usePageInfo = primitives.checkbox({
		label: "Use page info",
		name: "info",
		checked: true,
		kind: "page",
	});
	const usePageInfoInput = usePageInfo.querySelector<HTMLInputElement>(
		"input[type='checkbox']",
	);

	const prompt = primitives.textarea({
		name: "prompt",
		placeholder: "or describe the image you wish to create",
		rows: 3,
		kind: "page",
	});

	const submitGroup = document.createElement("div");
	submitGroup.dataset.role = "submit-group";
	submitGroup.className = STYLES.button.actionRow;

	submitGroup.appendChild(
		buttons.submit({
			role: "generate",
			text: "Generate",
			kind: "page",
			icon: "generate",
		}),
	);

	const cancelButton = buttons.default({
		role: "cancel",
		icon: "close",
		kind: "default",
		type: "button",
		style: STYLES.button.compactCancel,
	});
	cancelButton.setAttribute("aria-label", "Cancel");
	cancelButton.title = "Cancel";
	submitGroup.appendChild(cancelButton);

	container.append(usePageInfo, prompt, submitGroup);

	return {
		element: container,
		submitGroup: submitGroup,
		reset: () => {
			if (usePageInfoInput) usePageInfoInput.checked = true;
			prompt.value = "";
		},
		visible: () => {
			return container.dataset.visible === "true";
		},
		hide: () => {
			container.dataset.visible = "false";
		},
		show: () => {
			container.dataset.visible = "true";
			prompt.focus();
		},
	};
};

export const sections = {
	generateEntityForm,
	generateImageForm,
	autofill,
};
