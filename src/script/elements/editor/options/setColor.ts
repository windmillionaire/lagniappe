import { COLOR_MENU } from "../config.ts";
import type { Toolbar } from "../toolbar.ts";
import { TogglePicker } from "./togglePicker.ts";

class ColorPicker extends TogglePicker {
	declare name: "setColor";

	constructor(toolbar: Toolbar) {
		super(toolbar, {
			name: "setColor",
			openClass: 'group-data-[open-form="setColor"]/toolbar:flex',
			datasetKey: "color",
		});
	}

	_colorSwatch(color: string, title: string) {
		const colorButton = document.createElement("button");
		colorButton.className = `size-6 rounded transition-transform hover:scale-110 hover:outline-2 hover:outline-offset-2 data-[active=true]:outline-2 data-[active=true]:outline-offset-2`;
		colorButton.style.backgroundColor = color;
		colorButton.style.outlineColor = color;
		colorButton.title = title;
		colorButton.dataset.active = "false";
		colorButton.dataset.color = color;
		return colorButton;
	}

	setActiveColor(activeColor: string | null | undefined) {
		this.setActive(activeColor);
	}

	protected _buildButtons(): Array<[string, HTMLButtonElement]> {
		return COLOR_MENU.map(({ color, title }) => [
			color,
			this._colorSwatch(color, title),
		]);
	}

	protected _apply(color: string) {
		this.toolbar.editor.chain().focus().setColor(color).run();
	}

	protected _unset() {
		this.toolbar.editor.chain().focus().unsetColor().run();
	}
}

export { ColorPicker as setColor };
