import { STYLES } from "../generated/styles.mjs";
import { setIcon } from "../shared/icons.ts";

export function wrapDateInput(input: HTMLInputElement): HTMLSpanElement {
	const wrap = document.createElement("span");
	wrap.className = STYLES.datePicker.wrap;
	wrap.dataset.role = "date-input-wrap";

	const trigger = document.createElement("button");
	trigger.type = "button";
	trigger.className = STYLES.datePicker.trigger;
	trigger.dataset.role = "date-picker-trigger";
	trigger.setAttribute("aria-label", "Choose date");
	trigger.setAttribute("aria-haspopup", "dialog");
	trigger.setAttribute("aria-expanded", "false");
	trigger.title = "Choose date";
	if (input.disabled) trigger.disabled = true;
	setIcon(trigger.appendChild(document.createElement("span")), "date");

	trigger.addEventListener("click", (e) => {
		e.preventDefault();
		e.stopPropagation();
		if (input.disabled || input.readOnly) return;
		void import("./datePicker.ts").then(({ toggleDatePicker }) => {
			toggleDatePicker(input, trigger);
		});
	});

	wrap.append(input, trigger);
	return wrap;
}

type DataAttributes = Record<
	string,
	string | number | boolean | null | undefined
>;

interface PrimitiveStyles {
	label?: string;
	container?: string;
	icon?: string;
	input?: string;
	textarea?: string;
	checkbox?: string;
	radio?: string;
	select?: string;
	badge?: string;
	text?: string;
}

interface LabelAttributes<Tag extends keyof HTMLElementTagNameMap = "label"> {
	label?: string | false | null;
	icon?: string | null;
	role?: string;
	tag?: Tag;
	styles?: PrimitiveStyles;
}

interface ControlAttributes
	extends LabelAttributes<keyof HTMLElementTagNameMap> {
	name?: string | null;
	id?: string | null;
	value?: unknown;
	required?: boolean;
	disabled?: boolean;
	kind?: string | null;
	index?: number | string | null;
	data?: DataAttributes;
}

interface TextControlAttributes extends ControlAttributes {
	placeholder?: string | null;
}

interface InputAttributes extends TextControlAttributes {
	type?: string;
}

interface TextareaAttributes extends TextControlAttributes {
	rows?: number;
}

interface CheckAttributes extends ControlAttributes {
	checked?: boolean;
	visible?: boolean;
}

interface SelectOption {
	value: string;
	label: string;
	details?: object;
	selected?: boolean;
}

interface SelectAttributes extends TextControlAttributes {
	options?: readonly SelectOption[];
	selectIcon?: string;
}

type PrimitiveControl = (
	| HTMLInputElement
	| HTMLTextAreaElement
	| HTMLSelectElement
	| HTMLButtonElement
) & { readOnly?: boolean; required?: boolean };

let controlIdCounter = 0;

const linkLabelToControl = (
	labelElt: HTMLElement,
	control: HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement,
) => {
	if (labelElt.tagName !== "LABEL") return;
	if (!control.id) {
		controlIdCounter += 1;
		control.id = `lp-control-${controlIdCounter}`;
	}
	labelElt.setAttribute("for", control.id);
};

const setAttributes = (
	elt: PrimitiveControl,
	attributes: ControlAttributes,
) => {
	if (attributes.name) elt.name = attributes.name;
	if (attributes.id) elt.id = attributes.id;
	if (attributes.value != null) elt.value = String(attributes.value);
	if (attributes.required) elt.required = true;

	if (attributes.disabled) {
		elt.classList.add("pointer-events-none", "select-none");
		elt.readOnly = true;
		elt.tabIndex = -1;
		elt.disabled = true;
	}
	for (const [k, v] of Object.entries(attributes.data || {})) {
		if (v != null) elt.dataset[k] = String(v);
	}
};

export function label<Tag extends keyof HTMLElementTagNameMap>(
	attributes: LabelAttributes<Tag> & { tag: Tag },
): HTMLElementTagNameMap[Tag];
export function label(attributes: LabelAttributes<"label">): HTMLLabelElement;
export function label(
	attributes: LabelAttributes<keyof HTMLElementTagNameMap>,
): HTMLElement;
export function label(
	attributes: LabelAttributes<keyof HTMLElementTagNameMap>,
) {
	const {
		label,
		icon,
		role = "label",
		tag = "label",
		styles = {},
	} = attributes;

	const labelElt = document.createElement(tag);
	labelElt.className = `${styles.label ?? STYLES.form.elementLabel}`;

	const container = labelElt.appendChild(div({ role }));
	container.className =
		styles.container ?? "flex min-h-6 flex-row flex-wrap items-center gap-1";

	if (icon) {
		const iconElt = container.appendChild(document.createElement("span"));
		setIcon(iconElt, icon, styles.icon ?? STYLES.icon.default);
		const span = container.appendChild(document.createElement("span"));
		span.textContent = label == null ? null : String(label);
	} else {
		const span = container.appendChild(document.createElement("span"));
		span.textContent = label == null ? null : String(label);
	}

	return labelElt;
}

export function input(
	attributes: InputAttributes & { label?: null | false | "" },
): HTMLInputElement;
export function input(attributes: InputAttributes): HTMLElement;
export function input(attributes: InputAttributes) {
	const { type = "text", placeholder, styles = {} } = attributes;

	const elt = document.createElement("input");
	elt.type = type;
	elt.autocomplete = "off";
	elt.setAttribute("data-1p-ignore", "");

	if (placeholder) {
		elt.placeholder = placeholder;
		elt.dataset.placeholder = placeholder;
	}

	elt.className = styles.input ?? STYLES.input;
	attributes.name = attributes.name ?? attributes.id;
	attributes.data = {
		kind: attributes.kind,
		index: attributes.index,
		...attributes.data,
	};
	setAttributes(elt, attributes);

	if (["text", "email", "url", "tel"].includes(type)) {
		elt.pattern = ".*";
	} else if (type === "number") {
		elt.step = "any";
	}

	if (attributes.label) {
		const container = label(attributes);
		const controlNode =
			type === "date" && !attributes.disabled ? wrapDateInput(elt) : elt;
		container.appendChild(controlNode);
		container.classList.add("flex-col");
		linkLabelToControl(container, elt);
		return container;
	}

	return elt;
}

export function textarea(
	attributes: TextareaAttributes & { label?: null | false | "" },
): HTMLTextAreaElement;
export function textarea(attributes: TextareaAttributes): HTMLElement;
export function textarea(attributes: TextareaAttributes) {
	const { rows = 3, placeholder, styles = {} } = attributes;

	const elt = document.createElement("textarea");
	elt.rows = rows;
	if (placeholder) elt.placeholder = placeholder;
	elt.className = styles.textarea ?? STYLES.textarea;
	setAttributes(elt, attributes);

	if (attributes.label) {
		const container = label(attributes);
		container.appendChild(elt);
		container.classList.add("flex-col");
		linkLabelToControl(container, elt);
		return container;
	}

	return elt;
}

export const checkbox = (attributes: CheckAttributes) => {
	const { checked = false, styles = {}, visible = true } = attributes;

	styles.label ??= STYLES.checkbox.label;

	let element = null;
	const wrapper = document.createElement("div");
	wrapper.className = styles.container ?? STYLES.checkbox.container;

	const elt = wrapper.appendChild(document.createElement("input"));
	elt.type = "checkbox";
	elt.checked = checked;
	elt.className = styles.checkbox ?? STYLES.checkbox.default;
	setAttributes(elt, attributes);

	const icon = wrapper.appendChild(document.createElement("span"));
	setIcon(icon, "check", styles.icon ?? STYLES.checkbox.icon);

	if (attributes.label) {
		element = document.createElement("label");
		element.dataset.role = "label";
		const text = document.createElement("span");
		text.textContent = attributes.label;
		element.className = styles.label ?? STYLES.checkbox.label;
		wrapper.classList.add("order-first");
		element.append(wrapper, text);
	} else {
		element = wrapper;
	}

	if (!visible) element.dataset.visible = "false";
	return element;
};

const radio = (attributes: CheckAttributes) => {
	const { checked = false, styles = {} } = attributes;

	const elt = document.createElement("input");
	elt.type = "radio";
	elt.checked = checked;
	elt.className = styles.radio ?? STYLES.radio.default;
	setAttributes(elt, attributes);

	const labelElt = document.createElement("label");
	labelElt.dataset.role = "label";
	const text = document.createElement("span");
	text.textContent = attributes.label == null ? null : String(attributes.label);
	labelElt.className = styles.label ?? STYLES.radio.label;
	elt.classList.add("order-first");
	labelElt.append(elt, text);

	return labelElt;
};

const select = (attributes: SelectAttributes) => {
	const { placeholder, options = [], styles = {} } = attributes;

	const container = document.createElement("div");
	container.className = STYLES.select.wrapper;
	if (attributes.kind) container.dataset.kind = attributes.kind;

	const elt = container.appendChild(document.createElement("select"));
	elt.className = styles.select ?? STYLES.select.default;
	setAttributes(elt, attributes);

	if (attributes.name) elt.name = attributes.name;
	if (attributes.id) elt.id = attributes.id;
	if (attributes.required) elt.required = true;

	if (placeholder) {
		elt.dataset.placeholder = placeholder;
		const pl = elt.appendChild(document.createElement("option"));
		pl.textContent = placeholder;
		pl.value = "";
		pl.selected = true;
		pl.hidden = true;
	}

	for (const o of options) {
		const opt = elt.appendChild(document.createElement("option"));
		opt.value = o.value;
		opt.textContent = o.label;
		opt.dataset.details = JSON.stringify(
			o.details ?? { name: o.label, id: o.value },
		);
		if (o.selected) opt.selected = true;
	}

	const icon = container.appendChild(document.createElement("span"));
	const iconType =
		attributes.selectIcon || (options.length ? "dropdown" : "search");
	setIcon(icon, iconType, STYLES.select.icon);

	container.setAttribute("lp-select", "");

	if (attributes.label) {
		const labelElt = label(attributes);
		labelElt.appendChild(container);
		labelElt.classList.add("flex-col");
		linkLabelToControl(labelElt, elt);
		return labelElt;
	}

	return container;
};

type BadgeVariant = "default" | "compact" | "neutral" | "count";

interface BadgeAttributes {
	icon?: string | null;
	text?: string | null;
	kind?: string | null;
	variant?: BadgeVariant;
	role?: string | null;
	tag?: "div" | "span";
	classes?: string;
	styles?: PrimitiveStyles;
}

const badgeStyleFor = (variant: BadgeVariant) => {
	switch (variant) {
		case "compact":
			return STYLES.badge.compact;
		case "neutral":
			return STYLES.badge.neutral;
		case "count":
			return STYLES.badge.count;
		default:
			return STYLES.badge.default;
	}
};

const badge = (attributes: BadgeAttributes) => {
	const {
		icon,
		text,
		kind,
		variant = "default",
		role = null,
		tag = "div",
		classes = "",
		styles = {},
	} = attributes;

	const badge = document.createElement(tag);
	const baseClass = styles.badge ?? badgeStyleFor(variant);
	badge.className = classes ? `${baseClass} ${classes}`.trim() : baseClass;
	if (kind) badge.dataset.kind = kind;
	if (role) badge.dataset.role = role;

	if (icon) {
		const badgeIcon = badge.appendChild(document.createElement("span"));
		const iconClasses =
			styles.icon ?? (variant !== "default" ? "icon-xs" : STYLES.badge.icon);
		setIcon(badgeIcon, icon, iconClasses);
	}

	const name = badge.appendChild(document.createElement("span"));
	name.textContent = text ?? null;
	if (styles.text) {
		name.className = styles.text;
	} else if (variant === "default") {
		name.className = "text-kind-default";
	}

	return badge;
};

interface DisclosureAttributes {
	title: string | Node;
	content?: Node | string | null;
	open?: boolean;
	role?: string | null;
	detailsClass?: string;
	summaryClass?: string;
	bodyClass?: string;
}

const disclosure = (attributes: DisclosureAttributes) => {
	const {
		title,
		content = null,
		open = false,
		role = null,
		detailsClass = "group",
		summaryClass = "",
		bodyClass = "",
	} = attributes;

	const details = document.createElement("details");
	const detailTokens = detailsClass.split(/\s+/).filter(Boolean);
	if (
		!detailTokens.some(
			(token) => token === "group" || token.startsWith("group/"),
		)
	) {
		detailTokens.unshift("group");
	}
	details.className = detailTokens.join(" ");
	details.open = open;
	if (role) details.dataset.role = role;

	const summary = details.appendChild(document.createElement("summary"));
	summary.className = summaryClass
		? `${STYLES.disclosure.summary} ${summaryClass}`.trim()
		: STYLES.disclosure.summary;

	if (typeof title === "string") {
		const titleSpan = document.createElement("span");
		titleSpan.textContent = title;
		summary.appendChild(titleSpan);
	} else {
		summary.appendChild(title);
	}

	const chevron = summary.appendChild(document.createElement("span"));
	setIcon(chevron, "down", STYLES.disclosure.chevron);

	let body: HTMLDivElement | null = null;
	if (content !== null || bodyClass) {
		body = details.appendChild(document.createElement("div"));
		if (bodyClass) body.className = bodyClass;
		if (typeof content === "string") body.textContent = content;
		else if (content) body.appendChild(content);
	}

	return { details, summary, body };
};

const toggle = (attributes: ControlAttributes) => {
	const { icon, styles = {} } = attributes;
	const toggle = document.createElement("button");
	toggle.className = styles.container ?? STYLES.toggle.container;

	const iconElt = toggle.appendChild(document.createElement("span"));
	setIcon(iconElt, icon, styles.icon ?? "");
	setAttributes(toggle, attributes);

	return toggle;
};

const loading = () => {
	const wrapper = document.createElement("div");
	wrapper.className = STYLES.loading.wrapper;

	const pulse = "h-4 bg-base-light rounded-full animate-pulse";
	const delays = [0, 200, 400];
	wrapper.innerHTML = delays
		.map(
			(d) =>
				`<div class="${pulse}${d ? ` [animation-delay:${d}ms]` : ""}"></div>`,
		)
		.join("");

	return wrapper;
};

const icon = (attributes: {
	icon?: string | null;
	kind?: string | null;
	role?: string | null;
	style?: string | null;
}) => {
	const { icon, kind = null, role = null, style = null } = attributes;

	const elt = document.createElement("span");
	if (kind) elt.dataset.kind = kind;
	if (role) elt.dataset.role = role;
	setIcon(elt, icon, `${style ?? ""} text-kind-default`.trim());

	return elt;
};

const div = (attributes: {
	kind?: string | null;
	role?: string | null;
	style?: string | null;
	data?: DataAttributes;
}) => {
	const { kind = null, role = null, style = null, data = {} } = attributes;

	const elt = document.createElement("div");
	if (kind) elt.dataset.kind = kind;
	if (role) elt.dataset.role = role;
	if (style) elt.className = style;
	for (const [k, v] of Object.entries(data)) {
		if (v != null) elt.dataset[k] = String(v);
	}

	return elt;
};

export const error = (message?: string | null) => {
	const error = document.createElement("div");
	error.className = STYLES.message;
	error.dataset.role = "error";
	error.dataset.visible = "false";
	error.dataset.kind = "error";
	error.setAttribute("role", "status");
	error.setAttribute("aria-live", "polite");
	error.setAttribute("aria-atomic", "true");
	if (message) error.textContent = message;
	return error;
};

export const span = (attributes: {
	text?: string | null;
	style?: string | null;
	data?: DataAttributes;
}) => {
	const { text = "", style = null, data = {} } = attributes;
	const span = document.createElement("span");
	span.textContent = text;
	if (style) span.className = style;
	for (const [k, v] of Object.entries(data)) {
		if (v != null) span.dataset[k] = String(v);
	}
	return span;
};

export const primitives = {
	checkbox,
	input,
	radio,
	textarea,
	select,
	label,
	badge,
	disclosure,
	toggle,
	loading,
	icon,
	div,
	error,
	span,
};
