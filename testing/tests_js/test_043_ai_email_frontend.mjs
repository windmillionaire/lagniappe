import assert from "node:assert/strict";
import { test } from "node:test";
import esmock from "esmock";

test("test_create_tool_report_preserves_and_resets_auto_execute_control", async () => {
	const autoExecuteInput = {
		checked: false,
		dataset: { defaultChecked: "true" },
	};
	const autoExecuteControl = { role: "auto-execute-control" };
	const contextElement = { role: "context-upload" };
	let contextOptions = null;
	const { CreateToolReport } = await esmock.strict(
		"../../src/script/widgets/tools.ts",
		{
			"../../src/script/elements/base/baseUpload.ts": {
				BaseUpload: class {
					constructor(attributes) {
						Object.assign(this, attributes);
					}
					reset() {}
				},
			},
			"../../src/script/elements/upload.ts": {
				UploadMenu: class {},
				uploadElement: {
					contextUpload: (options) => {
						contextOptions = options;
						return {
							element: contextElement,
							dropzone: { show() {} },
							clear() {},
						};
					},
				},
			},
		},
	);
	const widget = new CreateToolReport({
		target: {
			querySelector(selector) {
				if (selector === "[data-role='auto-execute-control']")
					return autoExecuteControl;
				if (selector === "[name='auto_execute']") return autoExecuteInput;
				return null;
			},
		},
	});
	assert.deepEqual(widget.html, [contextElement, autoExecuteControl]);
	assert.equal(widget.maxFiles, 12);
	assert.match(contextOptions.text, /up to 12 files/i);
	widget._resetUI();
	assert.equal(autoExecuteInput.checked, true);
});
