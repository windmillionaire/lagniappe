import { FormController } from "../../../forms/controller.ts";
import { buttons } from "../../buttons.ts";
import { primitives } from "../../primitives.ts";

import type { Toolbar } from "../toolbar.ts";

const normalizeYoutubeUrl = (value: string) => {
	const trimmed = value.trim();
	if (!trimmed) return "";
	try {
		const url = new URL(trimmed);
		const host = url.hostname.replace(/^www\./, "");
		if (host === "youtube.com" || host === "m.youtube.com") {
			const match = url.pathname.match(/^\/(?:shorts|live)\/([-\w]+)/);
			if (match?.[1]) {
				const watchUrl = new URL("https://www.youtube.com/watch");
				watchUrl.searchParams.set("v", match[1]);
				const t = url.searchParams.get("t");
				if (t) watchUrl.searchParams.set("t", t);
				return watchUrl.href;
			}
		}
	} catch {
		// Fall through to let extension validation reject invalid URLs.
	}
	return trimmed;
};

class AddYouTube {
	declare endpoints: Toolbar["endpoints"];
	declare _active: boolean;
	declare toolbar: Toolbar;
	declare name: "addYouTube";
	declare messages: Record<string, string>;
	declare target: HTMLFormElement;
	declare link: HTMLInputElement;
	declare html: HTMLElement[];
	declare form: FormController;

	constructor(toolbar: Toolbar) {
		this.toolbar = toolbar;
		this.submit = this.submit.bind(this);
		this.endpoints = toolbar.endpoints;
		this.name = "addYouTube" as const;
		this.messages = {
			url: "Please add a YouTube URL",
			invalid: "Please enter a valid YouTube URL",
			submit: "Add YouTube Video",
		};
		this._active = false;
	}

	get active() {
		return this._active;
	}

	set active(value: boolean) {
		this._active = value;
		if (value) this.focus();
	}

	focus() {
		this.link?.focus();
	}

	init() {
		this.target = this.toolbar.element.appendChild(
			document.createElement("form"),
		);
		this.target.className = `mt-4 hidden flex-col gap-4 rounded-md border border-base-light/50 bg-surface p-4 group-data-[open-form="addYouTube"]/toolbar:flex`;
		this.target.dataset.option = this.name;

		this.link = primitives.input({
			name: "url",
			placeholder: "YouTube URL...",
			type: "url",
		});
		const submit = buttons.submit({
			kind: "editor",
		});
		this.html = [this.link, submit];

		this.form = new FormController(this);
		this.form.init();
	}

	submit() {
		const url = normalizeYoutubeUrl(this.link.value);
		if (!url) {
			this.form.showError(this.messages.url);
			this.form.resetSubmitButton();
			return;
		}
		const inserted = this.toolbar.editor
			.chain()
			.focus()
			.setYoutubeVideo({ src: url })
			.run();
		if (!inserted) {
			this.form.showError(this.messages.invalid);
			this.form.resetSubmitButton();
			return;
		}
		this.form.hideError();
		this.form.resetSubmitButton();
		this.toolbar.toggleForm(this.name);
		this.link.value = "";
	}

	destroy() {
		this.form?.destroy();
	}
}

export { AddYouTube as addYouTube };
