export type ColumnOrdering =
	| "lexical"
	| "numeric"
	| "date"
	| "time"
	| "categorical"
	| "exists"
	| "boolean"
	| null;

export type AggregationOp =
	| "none"
	| "count_all"
	| "count_values"
	| "count_empty"
	| "percent_empty"
	| "percent_not_empty"
	| "count_unique"
	| "sum"
	| "average"
	| "median"
	| "min"
	| "max"
	| "range"
	| "checked"
	| "unchecked"
	| "percent_checked"
	| "percent_unchecked"
	| "earliest"
	| "latest"
	| "date_range"
	| "time_range";

export type AggregationOptionGroup =
	"none" | "count" | "numeric" | "boolean" | "date" | "time";

export interface AggregationOption {
	op: AggregationOp;
	label: string;
	shortLabel: string;
	group: AggregationOptionGroup;
}

export interface ExtractedValue {
	empty: boolean;
	numeric?: number | null;
	boolean?: boolean | null;
	uniqueKeys?: string[];
}

export interface AggregationResult {
	op: AggregationOp;
	label: string;
	shortLabel: string;
	formatted: string;
	tooltip: string | null;
	empty: boolean;
	count: number;
	valueCount: number;
	rawValue: number | null;
}

export interface ComputeAggregationOptions {
	timeZone?: string;
}

const VALID_ORDERINGS = new Set<Exclude<ColumnOrdering, null>>([
	"lexical",
	"numeric",
	"date",
	"time",
	"categorical",
	"exists",
	"boolean",
]);

const OPTION_NONE: AggregationOption = {
	op: "none",
	label: "None",
	shortLabel: "",
	group: "none",
};

const UNIVERSAL_OPTIONS: readonly AggregationOption[] = [
	{ op: "count_all", label: "Count all", shortLabel: "Count", group: "count" },
	{
		op: "count_values",
		label: "Count values",
		shortLabel: "Values",
		group: "count",
	},
	{
		op: "count_empty",
		label: "Count empty",
		shortLabel: "Empty",
		group: "count",
	},
	{
		op: "percent_empty",
		label: "Percent empty",
		shortLabel: "Empty",
		group: "count",
	},
	{
		op: "percent_not_empty",
		label: "Percent not empty",
		shortLabel: "Filled",
		group: "count",
	},
];

const UNIQUE_OPTION: AggregationOption = {
	op: "count_unique",
	label: "Count unique",
	shortLabel: "Unique",
	group: "count",
};

const NUMERIC_OPTIONS: readonly AggregationOption[] = [
	{ op: "sum", label: "Sum", shortLabel: "Sum", group: "numeric" },
	{ op: "average", label: "Average", shortLabel: "Avg", group: "numeric" },
	{ op: "median", label: "Median", shortLabel: "Median", group: "numeric" },
	{ op: "min", label: "Min", shortLabel: "Min", group: "numeric" },
	{ op: "max", label: "Max", shortLabel: "Max", group: "numeric" },
	{ op: "range", label: "Range", shortLabel: "Range", group: "numeric" },
];

const BOOLEAN_OPTIONS: readonly AggregationOption[] = [
	{ op: "checked", label: "Checked", shortLabel: "Checked", group: "boolean" },
	{
		op: "unchecked",
		label: "Unchecked",
		shortLabel: "Unchecked",
		group: "boolean",
	},
	{
		op: "percent_checked",
		label: "Percent checked",
		shortLabel: "Checked",
		group: "boolean",
	},
	{
		op: "percent_unchecked",
		label: "Percent unchecked",
		shortLabel: "Unchecked",
		group: "boolean",
	},
];

const DATE_OPTIONS: readonly AggregationOption[] = [
	{ op: "earliest", label: "Earliest", shortLabel: "Earliest", group: "date" },
	{ op: "latest", label: "Latest", shortLabel: "Latest", group: "date" },
	{ op: "date_range", label: "Date range", shortLabel: "Span", group: "date" },
];

const TIME_OPTIONS: readonly AggregationOption[] = [
	{ op: "earliest", label: "Earliest", shortLabel: "Earliest", group: "time" },
	{ op: "latest", label: "Latest", shortLabel: "Latest", group: "time" },
	{ op: "time_range", label: "Time range", shortLabel: "Span", group: "time" },
];

const OPTIONS_BY_ORDERING: Record<
	Exclude<ColumnOrdering, null> | "null",
	readonly AggregationOption[]
> = {
	null: [OPTION_NONE, ...UNIVERSAL_OPTIONS],
	exists: [OPTION_NONE, ...UNIVERSAL_OPTIONS],
	lexical: [OPTION_NONE, ...UNIVERSAL_OPTIONS, UNIQUE_OPTION],
	categorical: [OPTION_NONE, ...UNIVERSAL_OPTIONS, UNIQUE_OPTION],
	numeric: [
		OPTION_NONE,
		...NUMERIC_OPTIONS,
		...UNIVERSAL_OPTIONS,
		UNIQUE_OPTION,
	],
	boolean: [OPTION_NONE, ...BOOLEAN_OPTIONS, ...UNIVERSAL_OPTIONS],
	date: [OPTION_NONE, ...DATE_OPTIONS, ...UNIVERSAL_OPTIONS],
	time: [OPTION_NONE, ...TIME_OPTIONS, ...UNIVERSAL_OPTIONS],
};

const COMPACT_NUMBER = new Intl.NumberFormat("en-US", {
	maximumFractionDigits: 2,
});
const FULL_NUMBER = new Intl.NumberFormat("en-US", {
	maximumFractionDigits: 10,
});
const PERCENT_NUMBER = new Intl.NumberFormat("en-US", {
	maximumFractionDigits: 1,
});
const INTEGER_NUMBER = new Intl.NumberFormat("en-US", {
	maximumFractionDigits: 0,
});
const COMPACT_DATE_FORMATTERS = new Map<string, Intl.DateTimeFormat>();
const FULL_DATE_FORMATTERS = new Map<string, Intl.DateTimeFormat>();

function getDateFormatter(
	cache: Map<string, Intl.DateTimeFormat>,
	timeZone: string | undefined,
	includeTime: boolean,
): Intl.DateTimeFormat {
	const key = timeZone || "";
	const cached = cache.get(key);
	if (cached) return cached;
	const options: Intl.DateTimeFormatOptions = includeTime
		? {
				month: "short",
				day: "numeric",
				year: "numeric",
				hour: "numeric",
				minute: "2-digit",
				...(timeZone ? { timeZone } : {}),
			}
		: {
				month: "short",
				day: "numeric",
				year: "numeric",
				...(timeZone ? { timeZone } : {}),
			};
	const formatter = new Intl.DateTimeFormat("en-US", options);
	cache.set(key, formatter);
	return formatter;
}

export function normalizeOrdering(
	raw: string | null | undefined,
): ColumnOrdering {
	if (!raw) return null;
	const lowered = raw.trim().toLowerCase();
	if (VALID_ORDERINGS.has(lowered as Exclude<ColumnOrdering, null>)) {
		return lowered as Exclude<ColumnOrdering, null>;
	}
	return null;
}

export function getAggregationOptions(
	ordering: ColumnOrdering,
): readonly AggregationOption[] {
	return OPTIONS_BY_ORDERING[ordering ?? "null"];
}

export function isValidAggregationOp(
	op: unknown,
	ordering: ColumnOrdering,
): op is AggregationOp {
	if (typeof op !== "string") return false;
	return getAggregationOptions(ordering).some((option) => option.op === op);
}

export function getAggregationOption(
	op: AggregationOp,
	ordering: ColumnOrdering,
): AggregationOption {
	return (
		getAggregationOptions(ordering).find((option) => option.op === op) ??
		OPTION_NONE
	);
}

export function parseTimeSeconds(raw: unknown): number | null {
	if (typeof raw === "number" && Number.isFinite(raw)) {
		if (raw >= 0 && raw < 86_400) return raw;
		return null;
	}
	if (typeof raw !== "string") return null;
	const trimmed = raw.trim();
	if (!trimmed) return null;
	const match =
		/^(?:\d{4}-\d{2}-\d{2}T)?(\d{1,2}):(\d{2})(?::(\d{2}))?(?:\.\d+)?$/.exec(
			trimmed,
		);
	if (!match) return null;
	const hours = Number(match[1]);
	const minutes = Number(match[2]);
	const seconds = Number(match[3] ?? 0);
	if (
		!Number.isInteger(hours) ||
		!Number.isInteger(minutes) ||
		!Number.isInteger(seconds) ||
		hours < 0 ||
		hours > 23 ||
		minutes < 0 ||
		minutes > 59 ||
		seconds < 0 ||
		seconds > 59
	) {
		return null;
	}
	return hours * 3600 + minutes * 60 + seconds;
}

export function parseDateSeconds(raw: unknown): number | null {
	if (typeof raw === "number" && Number.isFinite(raw)) {
		return raw;
	}
	if (typeof raw === "string") {
		const trimmed = raw.trim();
		if (!trimmed) return null;
		const asNumber = Number(trimmed);
		if (Number.isFinite(asNumber)) return asNumber;
		const parsedMs = Date.parse(trimmed);
		if (Number.isFinite(parsedMs)) return parsedMs / 1000;
	}
	return null;
}

export function extractRawValue(
	value: unknown,
	ordering: ColumnOrdering,
	options: { displayText?: string | null } = {},
): ExtractedValue {
	const displayText = options.displayText?.trim() || "";

	if (ordering === "lexical") {
		if (displayText) {
			return { empty: false, uniqueKeys: [displayText] };
		}
		if (typeof value === "string" && value.trim() !== "") {
			return { empty: false, uniqueKeys: [value.trim()] };
		}
		return { empty: true };
	}

	if (value === null || value === undefined || value === "") {
		return { empty: true };
	}

	if (ordering === "exists") {
		if (value === false) return { empty: true };
		if (Array.isArray(value)) return { empty: value.length === 0 };
		if (typeof value === "object") {
			return {
				empty: Object.keys(value as Record<string, unknown>).length === 0,
			};
		}
		return { empty: false };
	}

	if (ordering === "boolean") {
		if (typeof value === "boolean") {
			return {
				empty: false,
				boolean: value,
				uniqueKeys: [value ? "true" : "false"],
			};
		}
		return { empty: true };
	}

	if (ordering === "numeric") {
		let parsed: number | null = null;
		if (typeof value === "number" && Number.isFinite(value)) {
			parsed = value;
		} else if (typeof value === "string" && value.trim() !== "") {
			const candidate = Number(value);
			if (Number.isFinite(candidate)) parsed = candidate;
		}
		if (parsed === null) return { empty: true };
		return {
			empty: false,
			numeric: parsed,
			uniqueKeys: [String(parsed)],
		};
	}

	if (ordering === "date") {
		const seconds = parseDateSeconds(value);
		if (seconds === null) return { empty: true };
		return {
			empty: false,
			numeric: seconds,
			uniqueKeys: [String(seconds)],
		};
	}

	if (ordering === "time") {
		const seconds = parseTimeSeconds(value);
		if (seconds === null) return { empty: true };
		return {
			empty: false,
			numeric: seconds,
			uniqueKeys: [String(seconds)],
		};
	}

	if (ordering === "categorical") {
		if (Array.isArray(value)) {
			const keys = value
				.filter((item): item is string | number =>
					typeof item === "string"
						? item.trim() !== ""
						: typeof item === "number",
				)
				.map((item) => String(item).trim());
			return keys.length ? { empty: false, uniqueKeys: keys } : { empty: true };
		}
		if (typeof value === "object") {
			const keys = Object.keys(value as Record<string, unknown>);
			return keys.length ? { empty: false, uniqueKeys: keys } : { empty: true };
		}
		if (typeof value === "string" && value.trim() !== "") {
			return { empty: false, uniqueKeys: [value.trim()] };
		}
		return { empty: true };
	}

	// Unordered columns (ordering === null), e.g., description (bool), files (count | [])
	if (typeof value === "boolean") {
		return { empty: !value };
	}
	if (Array.isArray(value)) {
		return value.length > 0
			? { empty: false, uniqueKeys: value.map(String) }
			: { empty: true };
	}
	if (typeof value === "object") {
		const keys = Object.keys(value as Record<string, unknown>);
		return keys.length > 0
			? { empty: false, uniqueKeys: keys }
			: { empty: true };
	}
	if (typeof value === "number") {
		return Number.isFinite(value)
			? { empty: false, numeric: value, uniqueKeys: [String(value)] }
			: { empty: true };
	}
	if (typeof value === "string") {
		const trimmed = value.trim();
		return trimmed ? { empty: false, uniqueKeys: [trimmed] } : { empty: true };
	}
	return { empty: true };
}

function readLexicalDisplayText(cell: HTMLElement): string {
	const title = cell
		.querySelector<HTMLElement>("[data-role='title']")
		?.textContent?.trim();
	if (title) return title;
	const link = cell
		.querySelector<HTMLElement>(
			":scope > div > span:first-child a:last-of-type",
		)
		?.textContent?.trim();
	if (link) return link;
	return cell.textContent?.trim() ?? "";
}

export function extractDomCellValue(
	cell: HTMLElement | null | undefined,
	ordering: ColumnOrdering,
): ExtractedValue {
	if (!cell) return { empty: true };
	const rawSort = cell.dataset?.sortValue;
	const displayText =
		ordering === "lexical" ? readLexicalDisplayText(cell) : null;

	if (rawSort === undefined || rawSort === "") {
		if (ordering === "lexical" && displayText) {
			return { empty: false, uniqueKeys: [displayText] };
		}
		return { empty: true };
	}

	let parsed: unknown;
	try {
		parsed = JSON.parse(rawSort);
	} catch {
		parsed = rawSort;
	}
	return extractRawValue(parsed, ordering, { displayText });
}

export function formatAggregationNumber(
	value: number,
	options: { full?: boolean } = {},
): string {
	const normalized = Object.is(value, -0) ? 0 : value;
	return (options.full ? FULL_NUMBER : COMPACT_NUMBER).format(normalized);
}

export function formatAggregationPercent(
	numerator: number,
	denominator: number,
): { compact: string; tooltip: string | null; raw: number } {
	if (denominator <= 0) {
		return { compact: "0%", tooltip: null, raw: 0 };
	}
	const pct = (numerator / denominator) * 100;
	const compact = `${PERCENT_NUMBER.format(pct)}%`;
	const exact = `${FULL_NUMBER.format(pct)}%`;
	const detail = `${INTEGER_NUMBER.format(numerator)} of ${INTEGER_NUMBER.format(denominator)} (${exact})`;
	return { compact, tooltip: detail, raw: pct };
}

export function formatAggregationDateCompact(
	epochSeconds: number,
	timeZone?: string,
): string {
	return getDateFormatter(COMPACT_DATE_FORMATTERS, timeZone, false).format(
		new Date(epochSeconds * 1000),
	);
}

export function formatAggregationDate(
	epochSeconds: number,
	timeZone?: string,
): { compact: string; full: string } {
	const date = new Date(epochSeconds * 1000);
	return {
		compact: getDateFormatter(COMPACT_DATE_FORMATTERS, timeZone, false).format(
			date,
		),
		full: getDateFormatter(FULL_DATE_FORMATTERS, timeZone, true).format(date),
	};
}

export function formatAggregationTime(secondsOfDay: number): string {
	const clamped = Math.max(0, Math.min(86_399, Math.round(secondsOfDay)));
	const hours24 = Math.floor(clamped / 3600);
	const minutes = Math.floor((clamped % 3600) / 60);
	const period = hours24 >= 12 ? "PM" : "AM";
	const hours12 = hours24 % 12 || 12;
	return `${hours12}:${String(minutes).padStart(2, "0")} ${period}`;
}

export function formatDateSpan(
	earliestSeconds: number,
	latestSeconds: number,
	timeZone?: string,
): { compact: string; full: string } {
	const diffSeconds = Math.max(0, latestSeconds - earliestSeconds);
	const start = formatAggregationDateCompact(earliestSeconds, timeZone);
	const end = formatAggregationDateCompact(latestSeconds, timeZone);
	const totalDays = Math.round(diffSeconds / 86_400);

	let compact: string;
	if (diffSeconds < 86_400) {
		const hours = Math.round(diffSeconds / 3600);
		compact = hours === 0 ? "0 days" : hours === 1 ? "1 hr" : `${hours} hrs`;
	} else if (totalDays < 90) {
		compact =
			totalDays === 1 ? "1 day" : `${INTEGER_NUMBER.format(totalDays)} days`;
	} else if (totalDays < 365) {
		const months = Math.round((totalDays / 30.4375) * 10) / 10;
		compact = `${COMPACT_NUMBER.format(months)} mos`;
	} else {
		const years = Math.floor(totalDays / 365);
		const remainingMonths = Math.round((totalDays % 365) / 30.4375);
		if (remainingMonths === 12) {
			const bumped = years + 1;
			compact = bumped === 1 ? "1 yr" : `${bumped} yrs`;
		} else if (remainingMonths > 0) {
			const yrLabel = years === 1 ? "1 yr" : `${years} yrs`;
			const moLabel = remainingMonths === 1 ? "1 mo" : `${remainingMonths} mos`;
			compact = `${yrLabel}, ${moLabel}`;
		} else {
			compact = years === 1 ? "1 yr" : `${years} yrs`;
		}
	}

	const dayLabel =
		totalDays === 1 ? "1 day" : `${INTEGER_NUMBER.format(totalDays)} days`;
	return {
		compact,
		full: `${dayLabel} (${start} – ${end})`,
	};
}

export function formatTimeSpan(
	earliestSeconds: number,
	latestSeconds: number,
): { compact: string; full: string } {
	const diffSeconds = Math.max(0, Math.round(latestSeconds - earliestSeconds));
	const totalMinutes = Math.round(diffSeconds / 60);
	const hours = Math.floor(totalMinutes / 60);
	const minutes = totalMinutes % 60;
	let compact: string;
	if (hours > 0 && minutes > 0) compact = `${hours}h ${minutes}m`;
	else if (hours > 0) compact = `${hours}h`;
	else compact = `${minutes}m`;

	const start = formatAggregationTime(earliestSeconds);
	const end = formatAggregationTime(latestSeconds);
	return {
		compact,
		full: `${compact} (${start} – ${end})`,
	};
}

function emptyResult(
	option: AggregationOption,
	totalCount: number,
	valueCount: number,
): AggregationResult {
	return {
		op: option.op,
		label: option.label,
		shortLabel: option.shortLabel,
		formatted: "—",
		tooltip: null,
		empty: true,
		count: totalCount,
		valueCount,
		rawValue: null,
	};
}

export function computeAggregation(
	values: readonly ExtractedValue[],
	op: AggregationOp,
	ordering: ColumnOrdering,
	options: ComputeAggregationOptions = {},
): AggregationResult {
	const option = getAggregationOption(op, ordering);
	const total = values.length;
	let nonEmpty = 0;
	for (const entry of values) {
		if (!entry.empty) nonEmpty += 1;
	}
	const emptyCount = total - nonEmpty;

	if (op === "none") {
		return {
			op: "none",
			label: option.label,
			shortLabel: option.shortLabel,
			formatted: "",
			tooltip: null,
			empty: true,
			count: total,
			valueCount: nonEmpty,
			rawValue: null,
		};
	}

	switch (op) {
		case "count_all":
			return {
				op,
				label: option.label,
				shortLabel: option.shortLabel,
				formatted: INTEGER_NUMBER.format(total),
				tooltip: null,
				empty: false,
				count: total,
				valueCount: nonEmpty,
				rawValue: total,
			};
		case "count_values":
			return {
				op,
				label: option.label,
				shortLabel: option.shortLabel,
				formatted: INTEGER_NUMBER.format(nonEmpty),
				tooltip: null,
				empty: false,
				count: total,
				valueCount: nonEmpty,
				rawValue: nonEmpty,
			};
		case "count_empty":
			return {
				op,
				label: option.label,
				shortLabel: option.shortLabel,
				formatted: INTEGER_NUMBER.format(emptyCount),
				tooltip: null,
				empty: false,
				count: total,
				valueCount: nonEmpty,
				rawValue: emptyCount,
			};
		case "percent_empty": {
			const pct = formatAggregationPercent(emptyCount, total);
			return {
				op,
				label: option.label,
				shortLabel: option.shortLabel,
				formatted: pct.compact,
				tooltip: pct.tooltip,
				empty: total === 0,
				count: total,
				valueCount: nonEmpty,
				rawValue: pct.raw,
			};
		}
		case "percent_not_empty": {
			const pct = formatAggregationPercent(nonEmpty, total);
			return {
				op,
				label: option.label,
				shortLabel: option.shortLabel,
				formatted: pct.compact,
				tooltip: pct.tooltip,
				empty: total === 0,
				count: total,
				valueCount: nonEmpty,
				rawValue: pct.raw,
			};
		}
		case "count_unique": {
			const unique = new Set<string>();
			for (const entry of values) {
				if (entry.empty || !entry.uniqueKeys) continue;
				for (const key of entry.uniqueKeys) unique.add(key);
			}
			return {
				op,
				label: option.label,
				shortLabel: option.shortLabel,
				formatted: INTEGER_NUMBER.format(unique.size),
				tooltip: null,
				empty: false,
				count: total,
				valueCount: nonEmpty,
				rawValue: unique.size,
			};
		}
		case "checked":
		case "unchecked":
		case "percent_checked":
		case "percent_unchecked": {
			let checked = 0;
			for (const entry of values) {
				if (!entry.empty && entry.boolean === true) checked += 1;
			}
			const unchecked = total - checked;
			if (op === "checked") {
				return {
					op,
					label: option.label,
					shortLabel: option.shortLabel,
					formatted: INTEGER_NUMBER.format(checked),
					tooltip: null,
					empty: false,
					count: total,
					valueCount: nonEmpty,
					rawValue: checked,
				};
			}
			if (op === "unchecked") {
				return {
					op,
					label: option.label,
					shortLabel: option.shortLabel,
					formatted: INTEGER_NUMBER.format(unchecked),
					tooltip: null,
					empty: false,
					count: total,
					valueCount: nonEmpty,
					rawValue: unchecked,
				};
			}
			const numerator = op === "percent_checked" ? checked : unchecked;
			const pct = formatAggregationPercent(numerator, total);
			return {
				op,
				label: option.label,
				shortLabel: option.shortLabel,
				formatted: pct.compact,
				tooltip: pct.tooltip,
				empty: total === 0,
				count: total,
				valueCount: nonEmpty,
				rawValue: pct.raw,
			};
		}
		case "sum":
		case "average":
		case "median":
		case "min":
		case "max":
		case "range": {
			const nums: number[] = [];
			let sum = 0;
			let min = Infinity;
			let max = -Infinity;
			for (const entry of values) {
				if (
					entry.empty ||
					typeof entry.numeric !== "number" ||
					!Number.isFinite(entry.numeric)
				) {
					continue;
				}
				const n = entry.numeric;
				nums.push(n);
				sum += n;
				if (n < min) min = n;
				if (n > max) max = n;
			}
			if (nums.length === 0) return emptyResult(option, total, nonEmpty);
			let rawValue: number;
			if (op === "sum") rawValue = sum;
			else if (op === "average") rawValue = sum / nums.length;
			else if (op === "min") rawValue = min;
			else if (op === "max") rawValue = max;
			else if (op === "range") rawValue = max - min;
			else {
				nums.sort((a, b) => a - b);
				const mid = Math.floor(nums.length / 2);
				rawValue =
					nums.length % 2 === 1 ? nums[mid] : (nums[mid - 1] + nums[mid]) / 2;
			}
			const compact = formatAggregationNumber(rawValue);
			const full = formatAggregationNumber(rawValue, { full: true });
			return {
				op,
				label: option.label,
				shortLabel: option.shortLabel,
				formatted: compact,
				tooltip: full !== compact ? full : null,
				empty: false,
				count: total,
				valueCount: nums.length,
				rawValue,
			};
		}
		case "earliest":
		case "latest":
		case "date_range":
		case "time_range": {
			let min = Infinity;
			let max = -Infinity;
			let validCount = 0;
			for (const entry of values) {
				if (
					entry.empty ||
					typeof entry.numeric !== "number" ||
					!Number.isFinite(entry.numeric)
				) {
					continue;
				}
				const n = entry.numeric;
				if (n < min) min = n;
				if (n > max) max = n;
				validCount += 1;
			}
			if (validCount === 0) return emptyResult(option, total, nonEmpty);

			if (ordering === "time" || op === "time_range") {
				if (op === "time_range") {
					const span = formatTimeSpan(min, max);
					return {
						op,
						label: option.label,
						shortLabel: option.shortLabel,
						formatted: span.compact,
						tooltip: span.full,
						empty: false,
						count: total,
						valueCount: validCount,
						rawValue: max - min,
					};
				}
				const target = op === "earliest" ? min : max;
				const formatted = formatAggregationTime(target);
				return {
					op,
					label: option.label,
					shortLabel: option.shortLabel,
					formatted,
					tooltip: null,
					empty: false,
					count: total,
					valueCount: validCount,
					rawValue: target,
				};
			}

			if (op === "date_range") {
				const span = formatDateSpan(min, max, options.timeZone);
				return {
					op,
					label: option.label,
					shortLabel: option.shortLabel,
					formatted: span.compact,
					tooltip: span.full,
					empty: false,
					count: total,
					valueCount: validCount,
					rawValue: max - min,
				};
			}
			const target = op === "earliest" ? min : max;
			const formatted = formatAggregationDate(target, options.timeZone);
			return {
				op,
				label: option.label,
				shortLabel: option.shortLabel,
				formatted: formatted.compact,
				tooltip: formatted.full,
				empty: false,
				count: total,
				valueCount: validCount,
				rawValue: target,
			};
		}
	}
}
