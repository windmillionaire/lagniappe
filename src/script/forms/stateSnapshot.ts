import type {
	CapturedFormState,
	FormFieldSchema,
	FormSchema,
	FormSubmission,
} from "../types/forms.d.ts";

export interface SnapshotFileMeta {
	name: string;
	size: number;
	type: string;
	lastModified: number;
}

export interface CanonicalFormSnapshot {
	/** Normalized renderer submission (for renderer-capable forms), or null. */
	submission: FormSubmission | null;
	/** Non-schema / ordinary form fields: key -> sorted values[]. */
	fields: Record<string, string[]>;
	/** Pending file inputs or unsaved signatures keyed by field name. */
	files: Record<string, SnapshotFileMeta[]>;
}

export interface SnapshotDraft {
	fields?: CapturedFormState["fields"] | null;
	files?: Pick<CapturedFormState["files"][number], "name" | "file">[] | null;
	form_controls?: CapturedFormState["form_controls"] | null;
	renderer_schema?: FormSchema | null;
	renderer_submission?: FormSubmission | null;
}

export const EXCLUDED_SNAPSHOT_KEYS = new Set<string>([
	"form-revision",
	"reviewed-operation",
	"used-autofill-operation",
	"autofill-retry",
	"autofill-description",
	"autofill-file",
	"autofill-files",
	"autofill-page-files",
	"restriction-group",
]);

function canonicalizeValue(value: unknown): unknown {
	if (value === undefined || value === null) return null;
	if (Array.isArray(value)) {
		return value.map((item) => canonicalizeValue(item));
	}
	if (typeof value === "object") {
		const entries = Object.entries(value as Record<string, unknown>)
			.filter(([, entryValue]) => entryValue !== undefined)
			.sort(([left], [right]) => left.localeCompare(right))
			.map(([key, entryValue]) => [key, canonicalizeValue(entryValue)]);
		return Object.fromEntries(entries);
	}
	return value;
}

function isEmptyCollection(value: unknown): boolean {
	if (value === null || value === undefined || value === "") return true;
	if (Array.isArray(value)) return value.length === 0;
	if (typeof value === "object") {
		const record = value as Record<string, unknown>;
		const keys = Object.keys(record);
		if (keys.length === 0) return true;
		if (
			keys.length === 1 &&
			(("rows" in record &&
				Array.isArray(record.rows) &&
				record.rows.length === 0) ||
				("items" in record &&
					Array.isArray(record.items) &&
					record.items.length === 0))
		) {
			return true;
		}
	}
	return false;
}

function normalizeBookmarkValue(
	value: unknown,
): Record<string, unknown> | null {
	if (!value || typeof value !== "object" || Array.isArray(value)) return null;
	const record = value as Record<string, unknown>;
	const url = typeof record.url === "string" ? record.url : "";
	const title = typeof record.title === "string" ? record.title : "";
	const defaultReplace = Boolean(url);
	const replaceImage =
		typeof record["replace-image"] === "boolean"
			? record["replace-image"]
			: defaultReplace;
	const replaceDescription =
		typeof record["replace-description"] === "boolean"
			? record["replace-description"]
			: defaultReplace;
	const replaceName =
		typeof record["replace-name"] === "boolean"
			? record["replace-name"]
			: defaultReplace;
	if (!url && !title && !replaceImage && !replaceDescription && !replaceName) {
		return null;
	}
	return {
		"replace-description": replaceDescription,
		"replace-image": replaceImage,
		"replace-name": replaceName,
		title,
		url,
	};
}

function normalizeLinkValue(value: unknown): unknown {
	if (!value || typeof value !== "object" || Array.isArray(value)) return null;
	const record = value as Record<string, unknown>;
	if (typeof record.id === "string" && record.id) {
		return { id: record.id };
	}
	const url = typeof record.url === "string" ? record.url : "";
	const title = typeof record.title === "string" ? record.title : "";
	if (!url && !title) return null;
	return { title, url };
}

function normalizeLocationValue(value: unknown): unknown {
	if (!value || typeof value !== "object" || Array.isArray(value)) return null;
	const record = value as Record<string, unknown>;
	const cleaned: Record<string, unknown> = {};
	for (const [key, entry] of Object.entries(record)) {
		if (entry === undefined || entry === null || entry === "") continue;
		cleaned[key] =
			typeof entry === "string" ? entry.trim() : canonicalizeValue(entry);
	}
	return Object.keys(cleaned).length > 0 ? canonicalizeValue(cleaned) : null;
}

export function normalizeFieldValue(
	field: FormFieldSchema,
	rawValue: unknown,
): unknown {
	if (field.type === "html" || field.type === "status") {
		return undefined;
	}
	if (field.type === "checkbox") {
		if (rawValue === undefined || rawValue === null) {
			return Boolean(field.checked);
		}
		if (typeof rawValue === "string") {
			return rawValue === "true" || rawValue === "on" || rawValue === "1";
		}
		return Boolean(rawValue);
	}
	if (field.type === "bookmark") {
		return normalizeBookmarkValue(rawValue);
	}
	if (field.type === "link") {
		return normalizeLinkValue(rawValue);
	}
	if (field.type === "location") {
		return normalizeLocationValue(rawValue);
	}
	if (field.type === "select") {
		if (field.multiple) {
			const values = Array.isArray(rawValue)
				? rawValue.filter(Boolean).map(String).sort()
				: rawValue
					? [String(rawValue)]
					: [];
			return values.length > 0 ? values : null;
		}
		if (Array.isArray(rawValue)) {
			const first = rawValue.find(Boolean);
			return first ? String(first) : null;
		}
		return rawValue === null || rawValue === undefined || rawValue === ""
			? null
			: String(rawValue);
	}
	if (field.type === "radio") {
		return rawValue === null || rawValue === undefined || rawValue === ""
			? null
			: String(rawValue);
	}
	if (field.type === "input") {
		if (rawValue === null || rawValue === undefined || rawValue === "") {
			return null;
		}
		if (field.input === "number") {
			const numeric = Number(rawValue);
			return Number.isFinite(numeric) ? String(numeric) : String(rawValue);
		}
		return String(rawValue);
	}
	if (field.type === "textarea") {
		return rawValue === null || rawValue === undefined || rawValue === ""
			? null
			: String(rawValue);
	}
	if (field.type === "signature") {
		if (rawValue === null || rawValue === undefined || rawValue === "") {
			return null;
		}
		return canonicalizeValue(rawValue);
	}
	if (field.type === "table" || field.type === "todo") {
		if (isEmptyCollection(rawValue)) return null;
		return canonicalizeValue(rawValue);
	}
	if (isEmptyCollection(rawValue)) return null;
	return canonicalizeValue(rawValue);
}

export function normalizeSubmission(
	schema: FormSchema | null | undefined,
	submission: FormSubmission | null | undefined,
): FormSubmission | null {
	if (!Array.isArray(schema) || schema.length === 0) return null;
	const source = submission ?? {};
	const entries: [string, unknown][] = [];
	const sortedFields = [...schema]
		.filter((field) => Boolean(field?.id))
		.sort((left, right) => left.id.localeCompare(right.id));
	for (const field of sortedFields) {
		const normalized = normalizeFieldValue(field, source[field.id]);
		if (normalized === undefined) continue;
		entries.push([field.id, normalized]);
	}
	return Object.fromEntries(entries);
}

export function normalizeFields(
	raw: Record<string, readonly string[] | undefined>,
	excludeKeys: ReadonlySet<string> = EXCLUDED_SNAPSHOT_KEYS,
): Record<string, string[]> {
	const entries: [string, string[]][] = [];
	for (const key of Object.keys(raw).sort((left, right) =>
		left.localeCompare(right),
	)) {
		if (excludeKeys.has(key)) continue;
		const values = raw[key];
		if (!values || values.length === 0) continue;
		entries.push([key, [...values].map(String).sort()]);
	}
	return Object.fromEntries(entries);
}

function normalizeFiles(
	raw: Record<string, SnapshotFileMeta[]>,
	excludeKeys: ReadonlySet<string> = EXCLUDED_SNAPSHOT_KEYS,
): Record<string, SnapshotFileMeta[]> {
	const entries: [string, SnapshotFileMeta[]][] = [];
	for (const key of Object.keys(raw).sort((left, right) =>
		left.localeCompare(right),
	)) {
		if (excludeKeys.has(key)) continue;
		const list = raw[key];
		if (!list?.length) continue;
		const sorted = [...list].sort((left, right) =>
			JSON.stringify(left).localeCompare(JSON.stringify(right)),
		);
		entries.push([key, sorted]);
	}
	return Object.fromEntries(entries);
}

function appendRecord<T>(record: Record<string, T[]>, key: string, value: T) {
	const existing = record[key];
	if (existing) {
		existing.push(value);
	} else {
		record[key] = [value];
	}
}

function fileMetadata(file: Blob & Partial<File>): SnapshotFileMeta | null {
	const name = typeof file.name === "string" ? file.name : "";
	const size = typeof file.size === "number" ? file.size : 0;
	if (!name && size === 0) return null;
	return {
		name,
		size,
		type: typeof file.type === "string" ? file.type : "",
		lastModified: typeof file.lastModified === "number" ? file.lastModified : 0,
	};
}

export function snapshotFromFormData(
	formData: FormData,
	{
		excludeKeys = EXCLUDED_SNAPSHOT_KEYS,
	}: { excludeKeys?: ReadonlySet<string> } = {},
): Pick<CanonicalFormSnapshot, "fields" | "files"> {
	const fields: Record<string, string[]> = {};
	const files: Record<string, SnapshotFileMeta[]> = {};
	for (const [name, rawValue] of formData.entries()) {
		if (excludeKeys.has(name)) continue;
		if (typeof File !== "undefined" && rawValue instanceof File) {
			const meta = fileMetadata(rawValue);
			if (!meta) continue;
			appendRecord(files, name, meta);
		} else {
			appendRecord(fields, name, String(rawValue));
		}
	}
	return {
		fields: normalizeFields(fields, excludeKeys),
		files: normalizeFiles(files, excludeKeys),
	};
}

export function filesFromDraft(
	draft: SnapshotDraft | null | undefined,
	excludeKeys: ReadonlySet<string> = EXCLUDED_SNAPSHOT_KEYS,
): Record<string, SnapshotFileMeta[]> {
	const files: Record<string, SnapshotFileMeta[]> = {};
	for (const entry of draft?.files ?? []) {
		if (!entry?.name || excludeKeys.has(entry.name) || !entry.file) continue;
		const meta = fileMetadata(entry.file);
		if (!meta) continue;
		appendRecord(files, entry.name, meta);
	}
	return normalizeFiles(files, excludeKeys);
}

/**
 * Extract native HTML form control values directly from a detached response
 * element without instantiating FormController, Combobox, or any widgets.
 */
export function extractNativeControls(
	root: ParentNode,
	{
		excludeKeys = EXCLUDED_SNAPSHOT_KEYS,
	}: { excludeKeys?: ReadonlySet<string> } = {},
): Record<string, string[]> {
	const fields: Record<string, string[]> = {};
	const controls = root.querySelectorAll?.<
		HTMLInputElement | HTMLTextAreaElement | HTMLSelectElement
	>("input[name], textarea[name], select[name]");
	if (!controls) return {};

	for (const control of controls) {
		const name = control.getAttribute("name");
		if (!name || excludeKeys.has(name)) continue;
		if ("disabled" in control && control.disabled) continue;
		if (
			control.hasAttribute("data-index") ||
			control.dataset?.role === "permission-picker" ||
			control.dataset?.role === "restrict-group-input"
		) {
			continue;
		}
		if (control.closest?.("[data-role='autofill']")) continue;

		if (control.tagName === "INPUT") {
			const input = control as HTMLInputElement;
			const type = (input.getAttribute("type") || "text").toLowerCase();
			if (
				type === "file" ||
				type === "submit" ||
				type === "button" ||
				type === "reset" ||
				type === "image"
			) {
				continue;
			}
			if (type === "checkbox" || type === "radio") {
				if (input.checked) {
					appendRecord(fields, name, input.value || "on");
				}
				continue;
			}
			appendRecord(fields, name, input.value);
		} else if (control.tagName === "TEXTAREA") {
			appendRecord(fields, name, (control as HTMLTextAreaElement).value);
		} else if (control.tagName === "SELECT") {
			const select = control as HTMLSelectElement;
			for (const option of Array.from(select.options ?? [])) {
				if (option.selected && !option.disabled) {
					appendRecord(fields, name, option.value);
				}
			}
		}
	}

	return normalizeFields(fields, excludeKeys);
}

/**
 * Extract selected option IDs from [data-preload] JSON on a detached combobox
 * or SectionToggle.facet shell.
 */
export function extractPreloadIds(
	root: Element | null | undefined,
	selector?: string,
): string[] {
	if (!root) return [];
	const target = selector ? root.querySelector<HTMLElement>(selector) : root;
	if (!target) return [];
	const preloadSource =
		target instanceof HTMLElement && target.dataset?.preload
			? target.dataset.preload
			: target.closest?.<HTMLElement>("[data-preload]")?.dataset?.preload;
	if (!preloadSource) return [];
	try {
		const parsed: unknown = JSON.parse(preloadSource);
		const items = Array.isArray(parsed) ? parsed : [parsed];
		const ids: string[] = [];
		for (const item of items) {
			if (
				item &&
				typeof item === "object" &&
				"id" in item &&
				typeof (item as { id?: unknown }).id === "string" &&
				(item as { id: string }).id
			) {
				ids.push((item as { id: string }).id);
			}
		}
		return ids.sort();
	} catch {
		return [];
	}
}

export function overlayDraftFields(
	baseFields: Record<string, string[]>,
	draft: SnapshotDraft | null | undefined,
	{
		excludeKeys = EXCLUDED_SNAPSHOT_KEYS,
		allowKeys = null,
		replaceKeys = null,
	}: {
		excludeKeys?: ReadonlySet<string>;
		allowKeys?: ReadonlySet<string> | null;
		replaceKeys?: ReadonlySet<string> | null;
	} = {},
): Record<string, string[]> {
	const merged: Record<string, string[]> = {};
	for (const [key, values] of Object.entries(baseFields)) {
		merged[key] = [...values];
	}
	if (!draft) return normalizeFields(merged, excludeKeys);

	const grouped = new Map<string, string[]>();
	for (const [name, value] of draft.fields ?? []) {
		if (excludeKeys.has(name)) continue;
		if (allowKeys && !allowKeys.has(name)) continue;
		const list = grouped.get(name) ?? [];
		list.push(String(value));
		grouped.set(name, list);
	}
	if (replaceKeys) {
		for (const key of replaceKeys) {
			if (excludeKeys.has(key)) continue;
			if (grouped.has(key)) {
				merged[key] = grouped.get(key) ?? [];
			} else {
				delete merged[key];
			}
		}
	}
	for (const [name, values] of grouped) {
		merged[name] = values;
	}

	for (const control of draft.form_controls ?? []) {
		const name = control?.name;
		if (!name || excludeKeys.has(name)) continue;
		if (allowKeys && !allowKeys.has(name)) continue;
		const ids = (control.options ?? [])
			.map((option) =>
				option && typeof option === "object" && "id" in option
					? String((option as { id?: unknown }).id ?? "")
					: "",
			)
			.filter(Boolean);
		if (ids.length > 0) {
			merged[name] = ids;
		} else {
			delete merged[name];
		}
	}

	return normalizeFields(merged, excludeKeys);
}

export function serializeCanonicalSnapshot(
	snapshot: CanonicalFormSnapshot,
): string {
	return JSON.stringify({
		fields: normalizeFields(snapshot.fields),
		files: normalizeFiles(snapshot.files),
		submission:
			snapshot.submission === null
				? null
				: canonicalizeValue(snapshot.submission),
	});
}
