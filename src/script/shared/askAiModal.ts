import { STYLES } from "../generated/styles.mjs";
import { renderRemovableContextPill } from "./automationTargetPicker.ts";
import { createModalDialog } from "./modalShell.ts";
import { request } from "./request.ts";

export interface AskAiModalOptions {
	route: string;
	scopeKey: string;
	scopeKind: string;
	scopeName: string;
	canCreate: boolean;
	canAuto: boolean;
	autoDefault: boolean;
	onSubmitted?: (reportUrl: string) => void;
}

export function openAskAiModal(options: AskAiModalOptions): HTMLDialogElement {
	const { modal, body, closeButton } = createModalDialog({
		title: options.canCreate ? "Ask AI / Create Plan" : "Ask AI",
		widthClass: "max-w-lg",
		role: "ask-ai-modal",
		bodyClass: "p-4 sm:p-6",
	});

	let activeScopeKey: string | null = options.scopeKey || null;

	const form = document.createElement("form");
	form.className = "flex flex-col gap-4";
	form.dataset.role = "ask-ai-form";

	if (activeScopeKey) {
		const scopeHost = document.createElement("div");
		scopeHost.className = "flex flex-wrap items-center gap-2";
		const scopePill = renderRemovableContextPill({
			kind: options.scopeKind,
			name: options.scopeName,
			role: "ask-ai-scope-pill",
			clearRole: "ask-ai-clear-scope",
			clearLabel: "Remove scope context",
			clearTitle: "Ask across entire workspace instead",
			onClear: () => {
				activeScopeKey = null;
				scopeHost.remove();
			},
		});
		scopeHost.appendChild(scopePill);
		form.appendChild(scopeHost);
	}

	const promptLabel = document.createElement("label");
	promptLabel.className = STYLES.label.column;
	const promptSpan = document.createElement("span");
	promptSpan.textContent = options.canCreate
		? "Question or instructions"
		: "Question";
	const textarea = document.createElement("textarea");
	textarea.name = "instructions";
	textarea.rows = 5;
	textarea.required = true;
	textarea.placeholder = options.canCreate
		? "Ask a question or describe changes to plan…"
		: "Ask a question about this item…";
	textarea.className = STYLES.textarea;
	textarea.dataset.role = "ask-ai-instructions";
	promptLabel.append(promptSpan, textarea);
	form.appendChild(promptLabel);

	let autoBox: HTMLInputElement | null = null;
	if (options.canAuto) {
		const autoLabel = document.createElement("label");
		autoLabel.className =
			"inline-flex items-start gap-2 cursor-pointer text-sm";
		autoBox = document.createElement("input");
		autoBox.type = "checkbox";
		autoBox.name = "auto_execute";
		autoBox.checked = options.autoDefault;
		autoBox.className = "mt-0.5";
		const autoText = document.createElement("span");
		autoText.className = "flex flex-col gap-0.5";
		const strong = document.createElement("strong");
		strong.className = "font-semibold text-base-dark";
		strong.textContent = "Run safe changes automatically";
		const hint = document.createElement("span");
		hint.className = "text-xs text-base-medium";
		hint.textContent =
			"Form schema changes and flagged items still pause for review.";
		autoText.append(strong, hint);
		autoLabel.append(autoBox, autoText);
		form.appendChild(autoLabel);
	}

	const errorEl = document.createElement("p");
	errorEl.className = "text-sm text-delete-default";
	errorEl.setAttribute("role", "alert");
	errorEl.dataset.role = "ask-ai-error";
	errorEl.hidden = true;
	form.appendChild(errorEl);

	const actions = document.createElement("div");
	actions.className = STYLES.modal.actions;
	const submitBtn = document.createElement("button");
	submitBtn.type = "submit";
	submitBtn.dataset.kind = "default";
	submitBtn.dataset.role = "ask-ai-submit";
	submitBtn.className = STYLES.button.submit;
	submitBtn.textContent = "Start";
	actions.appendChild(submitBtn);
	form.appendChild(actions);

	body.appendChild(form);

	const cleanup = () => {
		if (modal.open) modal.close();
		modal.remove();
	};
	closeButton.addEventListener("click", cleanup);
	modal.addEventListener("close", () => modal.remove());

	textarea.addEventListener("keydown", (event) => {
		if (
			(event.metaKey || event.ctrlKey) &&
			!event.altKey &&
			event.key === "Enter"
		) {
			event.preventDefault();
			form.requestSubmit();
		}
	});

	let submitting = false;
	form.addEventListener("submit", async (event) => {
		event.preventDefault();
		if (submitting) return;
		const instructions = textarea.value.trim();
		if (!instructions) {
			errorEl.textContent = "Enter a question or instructions first.";
			errorEl.hidden = false;
			return;
		}
		submitting = true;
		errorEl.hidden = true;
		submitBtn.disabled = true;
		submitBtn.textContent = "Starting…";
		try {
			const formData = new FormData();
			formData.append("instructions", instructions);
			formData.append("response_mode", "json");
			if (activeScopeKey) {
				formData.append("scope_key", activeScopeKey);
			}
			if (autoBox?.checked) {
				formData.append("auto_execute", "true");
			}
			const response = await request.post<{
				ok?: boolean;
				report_url?: string;
				error?: string;
			}>(options.route, formData);
			if (response?.ok) {
				cleanup();
				options.onSubmitted?.(response.report_url || "");
				return;
			}
			errorEl.textContent = response?.error || "Could not start AI report.";
			errorEl.hidden = false;
		} catch (error) {
			errorEl.textContent =
				error instanceof Error ? error.message : "Could not start AI report.";
			errorEl.hidden = false;
		} finally {
			submitting = false;
			submitBtn.disabled = false;
			submitBtn.textContent = "Start";
		}
	});

	document.body.appendChild(modal);
	modal.showModal();
	textarea.focus();
	return modal;
}
