import { ENDPOINTS } from "../../../shared/endpoints.ts";
import type FormBuilder from "../builder.ts";
import { DraftDocument } from "../draftDocument.ts";
import { Condition } from "./base.ts";

export default class HtmlEditor extends Condition {
	declare endpoints: ReturnType<typeof ENDPOINTS.html>;
	declare kind: "form";
	declare _initialized: boolean;
	constructor(builder: FormBuilder) {
		super(builder);
		this.expand = true;
		this.endpoints = ENDPOINTS.html(builder.key, this.element.schema.id);
		this.kind = "form";
		this._initialized = false;
	}

	init() {
		if (this._initialized) return this.document?.ready;
		this._initialized = true;

		const container = document.createElement("div");
		container.className =
			"border-1 border-base-light/60 rounded-md overflow-hidden";
		container.dataset.aiCreate =
			this.builder.elt.dataset.aiConversion || "false";

		this.document = new DraftDocument({
			target: container,
			kind: this.kind,
			endpoints: this.endpoints,
			builder: this.builder,
			fieldId: this.element.schema.id,
		});
		this.builder.registerIndependentDocument(this.document);
		const ready = this.document.init();
		this.destroyables.push(this.document);

		this.setTitle("Text Editor");
		this.target.append(this.header, container);
		return ready;
	}

	destroy() {
		if (this.document) {
			this.builder.unregisterIndependentDocument(this.document);
		}
		super.destroy();
		this.document = null;
	}
}
