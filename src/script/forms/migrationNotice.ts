import { STYLES } from "../generated/styles.mjs";
import { Modal } from "../shared/modal.ts";
import type { FormMigrationNotice } from "../types/forms.d.ts";
import type { FormSyncState } from "./syncState.ts";

type MigrationNoticeWidget = {
	target?: HTMLElement | null;
	view?:
		| (NonNullable<ConstructorParameters<typeof Modal>[0]> & {
				kind?: string | null;
		  })
		| null;
	component?: { kind?: string | null } | null;
	kind?: string | null;
	revisionPreview?: boolean;
	syncState?: FormSyncState;
	_migrationNotice?: { destroy(): void } | null;
};

function readMigrationValues(
	target: HTMLElement,
	widget: MigrationNoticeWidget,
): FormMigrationNotice[] {
	if (target.dataset.migrationNotice !== undefined) {
		try {
			const parsed = JSON.parse(target.dataset.migrationNotice || "[]");
			return Array.isArray(parsed) ? parsed : [];
		} catch {
			return [];
		}
	}
	return widget.syncState?.migrationNotice ?? [];
}

export function installMigrationNotice(
	widget: MigrationNoticeWidget,
	{
		target = widget.target,
		attach = true,
	}: { target?: HTMLElement | null; attach?: boolean } = {},
): { destroy(): void } | null {
	if (attach) widget._migrationNotice?.destroy();
	if (!target || widget.revisionPreview || target.dataset.completed === "true")
		return null;
	const values = readMigrationValues(target, widget);
	if (!values.length) return null;
	let trigger = target.querySelector<HTMLButtonElement>(
		"[data-role='migration-changes']",
	);
	let banner: HTMLParagraphElement | null = null;
	if (!trigger) {
		banner = document.createElement("p");
		banner.dataset.role = "migration-notice";
		banner.className = STYLES.message;
		banner.textContent = "This form was updated. ";
		trigger = banner.appendChild(document.createElement("button"));
		trigger.type = "button";
		trigger.className = "font-semibold underline underline-offset-2";
		trigger.textContent = "View changes";
		target.prepend(banner);
	}
	const modal = new Modal(widget.view, trigger);
	const click = async () => {
		const root = document.createElement("div");
		root.id = "modal";
		root.className = STYLES.modal.wrapper;
		root.dataset.kind =
			widget.kind || widget.component?.kind || widget.view?.kind || "default";
		const content = root.appendChild(document.createElement("section"));
		content.id = "modal-content";
		content.className = `${STYLES.modal.content} w-full sm:max-w-3xl`;
		content.setAttribute("role", "dialog");
		content.setAttribute("aria-modal", "true");
		content.setAttribute("aria-label", "Form changes");
		const header = content.appendChild(document.createElement("header"));
		header.className = STYLES.modal.header;
		const heading = header.appendChild(document.createElement("h2"));
		heading.className = "text-lg font-bold text-base-dark";
		heading.textContent = "Form changes";
		const close = header.appendChild(document.createElement("button"));
		close.type = "button";
		close.setAttribute("lp-control", "close");
		close.className = STYLES.button.close;
		close.textContent = "Close";
		const body = content.appendChild(document.createElement("div"));
		body.className = "space-y-4 p-4 sm:p-6";
		const intro = body.appendChild(document.createElement("p"));
		intro.className = "text-sm text-base-medium";
		intro.textContent =
			"These values changed when the form was updated. The notice clears when this submission is next saved or completed.";
		const fields = body.appendChild(document.createElement("div"));
		fields.className = "space-y-4";
		for (const value of values) {
			const row = fields.appendChild(document.createElement("section"));
			row.className = "rounded-md border border-base-light/50 bg-base-bg p-3";
			const title = row.appendChild(document.createElement("h3"));
			title.className = "mb-2 font-semibold text-base-dark";
			title.textContent = value.label;
			const cells = row.appendChild(document.createElement("div"));
			cells.className = "grid gap-2 sm:grid-cols-2";
			for (const key of ["before", "after"] as const) {
				const cell = cells.appendChild(document.createElement("div"));
				cell.dataset.role = `migration-${key}`;
				cell.className =
					"min-w-0 rounded-md border border-base-light/50 bg-white p-3";
				const label = cell.appendChild(document.createElement("h4"));
				label.className = "mb-2 text-xs font-semibold text-base-medium";
				label.textContent = key === "before" ? "Before" : "After the update";
				const content = cell.appendChild(document.createElement("p"));
				content.className = "whitespace-pre-wrap break-words text-sm";
				if (key === "after" && value.reason === "invalid") {
					content.dataset.kind = "error";
					content.className += " italic text-kind-default";
					content.textContent = "Value not able to be converted";
				} else if (key === "after" && value.reason === "deleted") {
					content.dataset.kind = "error";
					content.className += " italic text-kind-default";
					content.textContent = "Deleted from form";
				} else {
					if (key === "after") label.textContent = "Converted value";
					content.textContent = value[key];
				}
			}
		}
		await modal.attach(root, widget.component);
		close.focus();
	};
	trigger.addEventListener("click", click);
	const handle = {
		destroy: () => {
			modal.destroy();
			trigger.removeEventListener("click", click);
			banner?.remove();
		},
	};
	if (attach) widget._migrationNotice = handle;
	return handle;
}
