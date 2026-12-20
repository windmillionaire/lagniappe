import assert from "node:assert/strict";
import test from "node:test";
import { createBrowser } from "../utility/js/environment.mjs";

/**
 * @styles badge.default badge.compact badge.neutral badge.count
 */
test("test_primitives_badge_supports_squarish_lp_badge_variants_and_optional_icon", async (t) => {
	createBrowser(t);
	const { primitives } = await import(
		"../../src/script/elements/primitives.ts"
	);
	const { STYLES } = await import("../../src/script/generated/styles.mjs");

	const compact = primitives.badge({
		icon: "public",
		text: "Public",
		kind: "page",
		variant: "compact",
		role: "public-status-badge",
		tag: "span",
	});
	assert.equal(compact.tagName, "SPAN");
	assert.equal(compact.className, STYLES.badge.compact);
	assert.equal(compact.dataset.kind, "page");
	assert.equal(compact.dataset.role, "public-status-badge");
	assert.ok(compact.className.includes("lp-badge"));
	assert.ok(compact.className.includes("rounded-md"));
	assert.ok(!compact.className.includes("rounded-full"));
	assert.equal(compact.children.length, 2);
	assert.equal(compact.children[0].dataset.icon, "public");
	assert.equal(compact.children[1].tagName, "SPAN");
	assert.equal(compact.children[1].textContent, "Public");

	const neutral = primitives.badge({
		text: "PDF",
		variant: "neutral",
		tag: "span",
	});
	assert.equal(neutral.className, STYLES.badge.neutral);
	assert.equal(neutral.children.length, 1);
	assert.equal(neutral.children[0].tagName, "SPAN");
	assert.equal(neutral.children[0].textContent, "PDF");

	const count = primitives.badge({
		text: "3",
		kind: "user",
		variant: "count",
		tag: "span",
	});
	assert.equal(count.className, STYLES.badge.count);
	assert.equal(count.dataset.kind, "user");
	assert.equal(count.children.length, 1);
	assert.equal(count.children[0].textContent, "3");
});

/**
 * @styles disclosure.summary disclosure.chevron
 */
test("test_primitives_disclosure_uses_shared_summary_and_rotating_chevron", async (t) => {
	createBrowser(t);
	const { primitives } = await import(
		"../../src/script/elements/primitives.ts"
	);
	const { STYLES } = await import("../../src/script/generated/styles.mjs");

	const { details, summary, body } = primitives.disclosure({
		title: "Version 3.0 — 2/2 completed",
		content: "Details body",
		open: true,
		role: "release-history",
		summaryClass: "font-semibold",
	});
	assert.equal(details.tagName, "DETAILS");
	assert.equal(details.open, true);
	assert.ok(details.className.split(/\s+/).includes("group"));
	assert.equal(details.dataset.role, "release-history");
	assert.ok(summary.className.includes(STYLES.disclosure.summary));
	assert.ok(summary.className.includes("font-semibold"));
	assert.equal(summary.children[0].textContent, "Version 3.0 — 2/2 completed");
	assert.equal(summary.children[1].dataset.icon, "down");
	assert.ok(summary.children[1].className.includes(STYLES.disclosure.chevron));
	assert.equal(body?.textContent, "Details body");
});

test("test_init_select_boxes_mounts_combobox_and_supports_visible_empty_value_option", async (t) => {
	createBrowser(t, {
		html: `
			<div id="host">
				<div data-role="separator-select" lp-select>
					<select name="separator" class="form-input">
						<option value="" selected>Auto-detect (; | ,)</option>
						<option value=";">Semicolon (;)</option>
						<option value="__none__">None (do not split)</option>
					</select>
				</div>
			</div>
		`,
	});
	const { initSelectBoxes } = await import(
		"../../src/script/elements/combobox/index.ts"
	);
	const host = document.querySelector("#host");
	assert.ok(host);

	const boxes = initSelectBoxes(host);
	assert.equal(boxes.length, 1);
	const [box] = boxes;
	assert.equal(box.items.length, 3);
	assert.equal(box.items[0].id, "");
	assert.equal(box.items[0].name, "Auto-detect (; | ,)");
	assert.ok(box.values.has(""));
	assert.equal(box.element.placeholder, "Auto-detect (; | ,)");

	// Re-running initSelectBoxes does not double-mount
	assert.equal(initSelectBoxes(host).length, 0);

	// Selecting a different option updates the backing <select> and fires change
	let changeCount = 0;
	box.select.addEventListener("change", () => {
		changeCount += 1;
	});
	const semiOption = box.panel?.querySelector("[role='option'][data-id=';']");
	assert.ok(semiOption);
	box.selectOption(semiOption);
	assert.equal(box.select.value, ";");
	assert.equal(changeCount, 1);

	// Re-selecting the empty-value Auto-detect option works too
	const autoOption = box.panel?.querySelector("[role='option'][data-id='']");
	assert.ok(autoOption);
	box.selectOption(autoOption);
	assert.equal(box.select.value, "");
	assert.equal(changeCount, 2);

	box.destroy();
});
