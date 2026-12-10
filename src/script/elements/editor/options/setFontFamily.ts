import { FONT_MENU } from "../config.ts";
import type { Toolbar } from "../toolbar.ts";
import { TogglePicker } from "./togglePicker.ts";

class FontFamilyPicker extends TogglePicker {
	declare name: "setFontFamily";

	constructor(toolbar: Toolbar) {
		super(toolbar, {
			name: "setFontFamily",
			openClass: 'group-data-[open-form="setFontFamily"]/toolbar:flex',
			datasetKey: "style",
		});
	}

	_fontToggle(style: string, name: string) {
		const fontButton = document.createElement("button");
		fontButton.className = `cursor-pointer rounded border border-base-light/50 bg-surface px-3 py-1.5 text-base text-base-dark transition-transform hover:scale-110 hover:bg-page-bg data-[active=true]:border-page-default data-[active=true]:bg-page-bg data-[active=true]:text-page-dark sm:text-sm`;
		fontButton.textContent = name;
		fontButton.dataset.style = style;
		fontButton.title = name;
		fontButton.dataset.active = "false";
		return fontButton;
	}

	setActiveFontStyle(activeFont: string | null | undefined) {
		this.setActive(activeFont);
	}

	protected _buildButtons(): Array<[string, HTMLButtonElement]> {
		return FONT_MENU.map(({ style, name }) => [
			style,
			this._fontToggle(style, name),
		]);
	}

	protected _apply(style: string) {
		this.toolbar.editor.chain().focus().setFontFamily(style).run();
	}

	protected _unset() {
		this.toolbar.editor.chain().focus().unsetFontFamily().run();
	}
}

export { FontFamilyPicker as setFontFamily };
