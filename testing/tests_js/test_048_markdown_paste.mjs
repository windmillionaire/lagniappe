import assert from "node:assert/strict";
import { test } from "node:test";
import { getSchema } from "@tiptap/core";
import { EditorState, TextSelection } from "@tiptap/pm/state";
import { StarterKit } from "@tiptap/starter-kit";
import { MarkdownSource } from "../../src/script/elements/editor/extensions/markdownSource.ts";
import {
	insertMarkdownSource,
	looksLikeConvertibleMarkup,
} from "../../src/script/elements/editor/extensions/paste.ts";
import { TrackedRanges } from "../../src/script/elements/editor/extensions/trackedRanges.ts";

test("test_markdown_detection_is_conservative", () => {
	for (const source of [
		"# Heading",
		"- [x] Completed task",
		"A **formatted** sentence.",
		"| Name | Value |\n| --- | --- |\n| A | B |",
		"<p>Plain HTML source</p>",
		"This is a long line of copied prose that should clearly exceed the threshold\nand continue on the next source line.",
	]) {
		assert.equal(looksLikeConvertibleMarkup(source), true, source);
	}

	for (const source of [
		"Ordinary single-line text",
		"123 Main Street\nSeattle, WA",
		"Short line\nAnother short line",
		"This is a long line with an intentional Markdown hard break.  \nNext line",
		"    const longIndentedCodeLine = 'not wrapped prose despite its length';\n    return longIndentedCodeLine;",
		"https://en.wikipedia.org/wiki/Rich_text_editor",
		"https://www.youtube.com/watch?v=ab_cd_ef123",
		"/pages/my_project_notes_v2",
		"report_2026_final.pdf",
		"my__var__name and my_snake_case_name",
		"2*3*4",
	]) {
		assert.equal(looksLikeConvertibleMarkup(source), false, source);
	}
});

test("test_markdown_source_schema_is_distinct_from_code_blocks", () => {
	const schema = getSchema([StarterKit, MarkdownSource]);
	const source = schema.nodes.markdownSource.create(
		null,
		schema.text("# Editable source\n- [ ] Task"),
	);

	assert.equal(source.type.name, "markdownSource");
	assert.equal(source.type.spec.code, true);
	assert.equal(source.textContent, "# Editable source\n- [ ] Task");
	assert.notEqual(source.type, schema.nodes.codeBlock);
	assert.equal(
		source.type.spec.parseDOM[0].tag,
		'pre[data-type="markdownSource"]',
	);
});

test("test_source_insertion_tracks_the_inserted_block", () => {
	const schema = getSchema([StarterKit, MarkdownSource]);
	const doc = schema.nodeFromJSON({
		type: "doc",
		content: [
			{ type: "paragraph", content: [{ type: "text", text: "Existing" }] },
		],
	});
	let state = EditorState.create({
		schema,
		doc,
		selection: TextSelection.create(doc, 1),
	});
	const storage = TrackedRanges.config.addStorage();
	const context = { storage };
	const view = {
		state,
		dispatch(transaction) {
			state = state.apply(transaction);
			this.state = state;
			TrackedRanges.config.onTransaction.call(context, {
				transaction,
				appendedTransactions: [],
			});
		},
	};

	assert.equal(
		insertMarkdownSource(view, "# Source\r\n- [ ] Task", "paste"),
		true,
	);
	const range = storage.ranges.get("paste");
	const source = state.doc.nodeAt(range.from);

	assert.deepEqual(range, { from: 0, to: source.nodeSize });
	assert.equal(source.type.name, "markdownSource");
	assert.equal(source.textContent, "# Source\n- [ ] Task");
	assert.equal(state.selection.$from.parent.type.name, "markdownSource");
});
