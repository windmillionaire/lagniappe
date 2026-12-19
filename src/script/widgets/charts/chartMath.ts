import {
	type ColumnOrdering,
	formatAggregationNumber,
	formatAggregationTime,
	normalizeOrdering,
	parseTimeSeconds,
} from "../tables/aggregationMath.ts";

export interface ChartColumn {
	id: string;
	title: string;
	ordering: ColumnOrdering;
	kind: "builtin" | "form";
	field_type: string;
}

export interface ChartRow {
	key: string;
	current: boolean;
	generation?: number;
	completed_on: number | null;
	completed_date: string | null;
	completed_display: string;
	completed_by: string;
	name: string;
	description: string;
	files: number;
	values: Record<string, unknown>;
}

export type ChartMetricMode =
	"numeric" | "time" | "boolean" | "categorical" | "cadence";

export type RollupMode = "raw" | "weekly" | "monthly";
export type RollupReducer = "average" | "sum";
export type BucketResolution = "auto" | "weekly" | "monthly";
export type CompareViewMode = "stacked" | "scatter";
export type CompareLag = -1 | 0 | 1;
export type GroupStyle = "bands" | "points" | "lines";
export type CategoricalViewMode = "total" | "weekly" | "monthly";
export type MarkerShape =
	"circle" | "square" | "diamond" | "triangle" | "ring" | "cross";

export interface ChartMetricOption {
	id: string;
	title: string;
	mode: ChartMetricMode;
	column: ChartColumn | null;
}

export type ChartGroupKind =
	"categorical" | "boolean" | "author" | "generation";

export interface ChartGroupOption {
	id: string;
	title: string;
	kind: ChartGroupKind;
	column: ChartColumn | null;
}

export interface CategoryStyle {
	label: string;
	color: string;
	bgColor: string;
	lightColor: string;
	shape: MarkerShape;
	isOther?: boolean;
}

export interface PhaseBand {
	label: string;
	startX: number;
	endX: number;
	count: number;
	style: CategoryStyle;
}

export interface PhaseBandSeries {
	bands: PhaseBand[];
	categories: CategoryStyle[];
	totalLabeled: number;
}

export interface CategorizedSeriesPoint extends SeriesPoint {
	categoryLabel: string | null;
	categoryStyle: CategoryStyle | null;
}

export interface CategoryLineSeries {
	label: string;
	style: CategoryStyle;
	rawPoints: SeriesPoint[];
	rolledPoints: SeriesPoint[];
	stats: NumericSeriesStats | null;
	trend: LinearTrendline | null;
}

export interface PartitionedNumericSeries {
	points: CategorizedSeriesPoint[];
	series: CategoryLineSeries[];
	categories: CategoryStyle[];
	missingValueCount: number;
	unlabeledCount: number;
	totalRows: number;
}

export interface GenerationBoundary {
	x: number;
	fromGeneration: number;
	toGeneration: number;
	label: string;
}

export interface AlignedNumericPair {
	x: number;
	y: number;
	primaryPoint: SeriesPoint;
	secondaryPoint: SeriesPoint;
	groupLabel: string | null;
	dayGap: number;
}

export interface AlignedDiscretePair<T> {
	primaryPoint: SeriesPoint;
	secondaryValue: T;
	secondaryRowKey: string;
	secondaryLabel: string;
	secondaryIsoDate: string;
	dayGap: number;
}

export interface LagRowLinks {
	primaryToSecondary: Map<string, string>;
	secondaryToPrimary: Map<string, string>;
}

export interface PearsonCorrelation {
	r: number;
	r2: number;
	strength: "Strong" | "Moderate" | "Weak" | "Very weak";
	direction: "positive" | "inverse" | "none";
	slope: number;
	intercept: number;
	minX: number;
	maxX: number;
	startY: number;
	endY: number;
	sampleCount: number;
}

export interface BooleanGroupComparison {
	trueCount: number;
	trueAvg: number | null;
	falseCount: number;
	falseAvg: number | null;
	delta: number | null;
	percentDelta: number | null;
	totalPairs: number;
}

export interface CategoricalGroupStat {
	label: string;
	count: number;
	avg: number;
	min: number;
	max: number;
	style: CategoryStyle;
}

export interface CategoricalGroupComparison {
	groups: CategoricalGroupStat[];
	highest: CategoricalGroupStat | null;
	lowest: CategoricalGroupStat | null;
	spread: number | null;
	totalPairs: number;
}

export interface StackedCategorySegment {
	label: string;
	count: number;
	style: CategoryStyle;
}

export interface StackedCategoryBucket {
	key: string;
	label: string;
	dateRange: string;
	total: number;
	segments: StackedCategorySegment[];
}

export interface StackedCategorySummary {
	resolvedBucketMode: "weekly" | "monthly";
	buckets: StackedCategoryBucket[];
	categories: CategoryStyle[];
	totalEntries: number;
	labeledEntries: number;
	unlabeledEntries: number;
	peakBucket: StackedCategoryBucket | null;
}

export interface SeriesPoint {
	x: number;
	y: number;
	isoDate: string;
	label: string;
	rowKey: string;
	current: boolean;
	count: number;
	min?: number;
	max?: number;
	dateRange?: string;
}

export interface ExtractedNumericSeries {
	points: SeriesPoint[];
	missingCount: number;
	totalRows: number;
}

export interface DownsampleResult {
	points: SeriesPoint[];
	downsampled: boolean;
	rawCount: number;
}

export interface LinearTrendline {
	slopePerDay: number;
	slopePer30Days: number;
	intercept: number;
	startX: number;
	endX: number;
	startY: number;
	endY: number;
	delta: number;
	percentDelta: number | null;
	r2: number;
	spanDays: number;
	sampleCount: number;
}

export interface MovingAveragePoint {
	x: number;
	y: number;
	isoDate: string;
	label: string;
	sampleCount: number;
}

export interface NumericSeriesStats {
	count: number;
	latest: number;
	earliest: number;
	average: number;
	sum: number;
	min: number;
	max: number;
	minPoint: SeriesPoint;
	maxPoint: SeriesPoint;
	latestPoint: SeriesPoint;
}

export interface BooleanBucket {
	key: string;
	label: string;
	dateRange: string;
	checked: number;
	total: number;
	rate: number;
}

export interface BooleanSeriesSummary {
	resolvedBucketMode: "weekly" | "monthly";
	buckets: BooleanBucket[];
	checkedCount: number;
	uncheckedCount: number;
	totalCount: number;
	missingCount: number;
	overallRate: number;
	currentStreak: number;
	longestStreak: number;
}

export interface CategoricalItem {
	label: string;
	count: number;
	percent: number;
	isOther?: boolean;
}

export interface CategoricalDistribution {
	items: CategoricalItem[];
	totalRows: number;
	respondedRows: number;
	uniqueCount: number;
	isMultiSelect: boolean;
}

export interface CadenceBucket {
	key: string;
	label: string;
	dateRange: string;
	count: number;
}

export interface CompletionCadenceSummary {
	resolvedBucketMode: "weekly" | "monthly";
	buckets: CadenceBucket[];
	totalCompletions: number;
	activeBuckets: number;
	avgPerBucket: number;
	peakBucket: CadenceBucket | null;
	spanDays: number;
}

export interface AxisTick {
	value: number;
	label: string;
}

export const CADENCE_METRIC_ID = "__cadence__";
export const GENERATION_GROUP_ID = "__generation__";
export const OTHER_CATEGORY_LABEL = "Other";
const DAY_MS = 86_400_000;
const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

const CATEGORY_PALETTE: ReadonlyArray<{
	color: string;
	bgColor: string;
	lightColor: string;
	shape: MarkerShape;
}> = [
	{
		color: "var(--color-task-default)",
		bgColor: "var(--color-task-bg)",
		lightColor: "var(--color-task-light)",
		shape: "circle",
	},
	{
		color: "var(--color-page-default)",
		bgColor: "var(--color-page-bg)",
		lightColor: "var(--color-page-light)",
		shape: "square",
	},
	{
		color: "var(--color-project-default)",
		bgColor: "var(--color-project-bg)",
		lightColor: "var(--color-project-light)",
		shape: "diamond",
	},
	{
		color: "var(--color-category-default)",
		bgColor: "var(--color-category-bg)",
		lightColor: "var(--color-category-light)",
		shape: "triangle",
	},
	{
		color: "var(--color-user-default)",
		bgColor: "var(--color-user-bg)",
		lightColor: "var(--color-user-light)",
		shape: "ring",
	},
	{
		color: "var(--color-note-dark)",
		bgColor: "var(--color-note-bg)",
		lightColor: "var(--color-note-light)",
		shape: "cross",
	},
];

const BOOLEAN_TRUE_STYLE: CategoryStyle = {
	label: "True",
	color: "var(--color-project-default)",
	bgColor: "var(--color-project-bg)",
	lightColor: "var(--color-project-light)",
	shape: "circle",
};

const BOOLEAN_FALSE_STYLE: CategoryStyle = {
	label: "False",
	color: "var(--color-delete-default)",
	bgColor: "var(--color-delete-bg)",
	lightColor: "var(--color-delete-light)",
	shape: "square",
};

const OTHER_CATEGORY_STYLE: CategoryStyle = {
	label: OTHER_CATEGORY_LABEL,
	color: "var(--color-base-medium)",
	bgColor: "var(--color-base-bg)",
	lightColor: "var(--color-base-light)",
	shape: "circle",
	isOther: true,
};

const SHORT_DATE_FMT = new Intl.DateTimeFormat("en-US", {
	month: "short",
	day: "numeric",
	timeZone: "UTC",
});

const MEDIUM_DATE_FMT = new Intl.DateTimeFormat("en-US", {
	month: "short",
	day: "numeric",
	year: "numeric",
	timeZone: "UTC",
});

const MONTH_YEAR_FMT = new Intl.DateTimeFormat("en-US", {
	month: "short",
	year: "numeric",
	timeZone: "UTC",
});

const SHORT_MONTH_YEAR_FMT = new Intl.DateTimeFormat("en-US", {
	month: "short",
	year: "2-digit",
	timeZone: "UTC",
});

export function chartRawValue(row: ChartRow, column: ChartColumn): unknown {
	if (column.kind === "builtin") {
		if (column.id === "completed_on") return row.completed_on;
		if (column.id === "completed_by") return row.completed_by || null;
		if (column.id === "name") return row.name || null;
		if (column.id === "description") return row.description || null;
		if (column.id === "files") return row.files;
	}
	if (Object.hasOwn(row.values, column.id)) {
		return row.values[column.id];
	}
	return null;
}

export function rowTimestampMs(row: ChartRow): number | null {
	if (
		typeof row.completed_on === "number" &&
		Number.isFinite(row.completed_on)
	) {
		return row.completed_on * 1000;
	}
	if (row.completed_date && ISO_DATE_RE.test(row.completed_date)) {
		const parsed = Date.parse(`${row.completed_date}T12:00:00Z`);
		return Number.isFinite(parsed) ? parsed : null;
	}
	return null;
}

export function rowIsoDate(row: ChartRow): string | null {
	if (row.completed_date && ISO_DATE_RE.test(row.completed_date)) {
		return row.completed_date;
	}
	const ms = rowTimestampMs(row);
	if (ms === null) return null;
	return isoDateFromUtcMs(ms);
}

function isoDateFromUtcMs(ms: number): string {
	const d = new Date(ms);
	const y = d.getUTCFullYear();
	const m = String(d.getUTCMonth() + 1).padStart(2, "0");
	const day = String(d.getUTCDate()).padStart(2, "0");
	return `${y}-${m}-${day}`;
}

function parseIsoMidnightUtcMs(isoDate: string): number {
	return Date.parse(`${isoDate}T00:00:00Z`);
}

function mondayIsoForDate(isoDate: string): string {
	const ms = parseIsoMidnightUtcMs(isoDate);
	const d = new Date(ms);
	const weekday = d.getUTCDay(); // 0=Sun, 1=Mon, ..., 6=Sat
	const diffToMonday = weekday === 0 ? -6 : 1 - weekday;
	return isoDateFromUtcMs(ms + diffToMonday * DAY_MS);
}

function formatWeekLabel(mondayIso: string): {
	shortLabel: string;
	dateRange: string;
} {
	const startMs = parseIsoMidnightUtcMs(mondayIso);
	const endMs = startMs + 6 * DAY_MS;
	const startDate = new Date(startMs);
	const endDate = new Date(endMs);
	const sameYear = startDate.getUTCFullYear() === endDate.getUTCFullYear();
	const shortLabel = SHORT_DATE_FMT.format(startDate);
	const dateRange = sameYear
		? `${SHORT_DATE_FMT.format(startDate)} – ${MEDIUM_DATE_FMT.format(endDate)}`
		: `${MEDIUM_DATE_FMT.format(startDate)} – ${MEDIUM_DATE_FMT.format(endDate)}`;
	return { shortLabel, dateRange };
}

function formatMonthLabel(monthKey: string): {
	shortLabel: string;
	dateRange: string;
	midMs: number;
} {
	const midMs = Date.parse(`${monthKey}-15T12:00:00Z`);
	const d = new Date(midMs);
	const label = MONTH_YEAR_FMT.format(d);
	return { shortLabel: label, dateRange: label, midMs };
}

function parseNumericValue(raw: unknown): number | null {
	if (typeof raw === "number") {
		return Number.isFinite(raw) ? raw : null;
	}
	if (typeof raw === "string") {
		const trimmed = raw.trim();
		if (!trimmed) return null;
		const parsed = Number(trimmed);
		return Number.isFinite(parsed) ? parsed : null;
	}
	return null;
}

function extractCategoricalLabels(raw: unknown): string[] {
	if (raw === null || raw === undefined || raw === "") return [];
	if (Array.isArray(raw)) {
		return raw
			.map((item) => String(item ?? "").trim())
			.filter((item) => item.length > 0);
	}
	const text = String(raw).trim();
	return text ? [text] : [];
}

function chronologicalRows(rows: readonly ChartRow[]): Array<{
	row: ChartRow;
	x: number;
	isoDate: string;
	originalIndex: number;
}> {
	const entries: Array<{
		row: ChartRow;
		x: number;
		isoDate: string;
		originalIndex: number;
	}> = [];
	for (let i = 0; i < rows.length; i++) {
		const row = rows[i];
		if (!row) continue;
		const x = rowTimestampMs(row);
		const isoDate = rowIsoDate(row);
		if (x === null || !isoDate) continue;
		entries.push({ row, x, isoDate, originalIndex: i });
	}
	// Rows arrive newest-first from the server, so preserve chronological tie order
	// by ordering higher originalIndex (older) first when timestamps match.
	entries.sort((a, b) => a.x - b.x || b.originalIndex - a.originalIndex);
	return entries;
}

export function getChartableMetrics(
	columns: readonly ChartColumn[],
	rows: readonly ChartRow[],
): ChartMetricOption[] {
	const options: ChartMetricOption[] = [];
	let filesOption: ChartMetricOption | null = null;

	for (const column of columns) {
		const ordering = normalizeOrdering(column.ordering);
		if (column.kind === "builtin") {
			if (column.id === "files" && rows.some((row) => row.files > 0)) {
				filesOption = {
					id: column.id,
					title: column.title,
					mode: "numeric",
					column,
				};
			}
			continue;
		}
		if (ordering === "numeric") {
			options.push({
				id: column.id,
				title: column.title,
				mode: "numeric",
				column,
			});
		} else if (ordering === "time") {
			options.push({
				id: column.id,
				title: column.title,
				mode: "time",
				column,
			});
		} else if (ordering === "boolean") {
			options.push({
				id: column.id,
				title: column.title,
				mode: "boolean",
				column,
			});
		} else if (ordering === "categorical") {
			options.push({
				id: column.id,
				title: column.title,
				mode: "categorical",
				column,
			});
		}
	}

	if (filesOption) options.push(filesOption);
	options.push({
		id: CADENCE_METRIC_ID,
		title: "Completion cadence",
		mode: "cadence",
		column: null,
	});
	return options;
}

function metricHasData(
	metric: ChartMetricOption,
	rows: readonly ChartRow[],
): boolean {
	if (!metric.column) return rows.length > 0;
	for (const row of rows) {
		const raw = chartRawValue(row, metric.column);
		if (metric.mode === "numeric") {
			if (parseNumericValue(raw) !== null) return true;
		} else if (metric.mode === "time") {
			if (parseTimeSeconds(raw) !== null) return true;
		} else if (metric.mode === "boolean") {
			if (typeof raw === "boolean") return true;
		} else if (metric.mode === "categorical") {
			if (extractCategoricalLabels(raw).length > 0) return true;
		}
	}
	return false;
}

export function pickDefaultMetricId(
	metrics: readonly ChartMetricOption[],
	rows: readonly ChartRow[],
): string {
	const modePriority: ChartMetricMode[] = [
		"numeric",
		"time",
		"boolean",
		"categorical",
		"cadence",
	];
	for (const mode of modePriority) {
		const match = metrics.find(
			(metric) => metric.mode === mode && metricHasData(metric, rows),
		);
		if (match) return match.id;
	}
	return metrics[0]?.id ?? CADENCE_METRIC_ID;
}

export function extractNumericSeries(
	rows: readonly ChartRow[],
	column: ChartColumn,
	mode: "numeric" | "time" = "numeric",
): ExtractedNumericSeries {
	const ordered = chronologicalRows(rows);
	const points: SeriesPoint[] = [];
	let missingCount = 0;

	for (const { row, x, isoDate } of ordered) {
		const raw = chartRawValue(row, column);
		const value =
			mode === "time" ? parseTimeSeconds(raw) : parseNumericValue(raw);
		if (value === null) {
			missingCount++;
			continue;
		}
		points.push({
			x,
			y: value,
			isoDate,
			label: row.completed_display || MEDIUM_DATE_FMT.format(new Date(x)),
			rowKey: row.key,
			current: row.current,
			count: 1,
		});
	}

	return {
		points,
		missingCount,
		totalRows: ordered.length,
	};
}

export function rollupSeries(
	points: readonly SeriesPoint[],
	rollup: RollupMode,
	reducer: RollupReducer = "average",
): SeriesPoint[] {
	if (rollup === "raw" || points.length === 0) {
		return points.slice();
	}

	interface Acc {
		key: string;
		sum: number;
		count: number;
		min: number;
		max: number;
		current: boolean;
		lastRowKey: string;
	}

	const buckets = new Map<string, Acc>();
	for (const pt of points) {
		const bucketKey =
			rollup === "weekly"
				? mondayIsoForDate(pt.isoDate)
				: pt.isoDate.slice(0, 7);
		let acc = buckets.get(bucketKey);
		if (!acc) {
			acc = {
				key: bucketKey,
				sum: 0,
				count: 0,
				min: pt.y,
				max: pt.y,
				current: pt.current,
				lastRowKey: pt.rowKey,
			};
			buckets.set(bucketKey, acc);
		}
		acc.sum += pt.y;
		acc.count += 1;
		if (pt.y < acc.min) acc.min = pt.y;
		if (pt.y > acc.max) acc.max = pt.y;
		if (pt.current) acc.current = true;
		acc.lastRowKey = pt.rowKey;
	}

	const sortedKeys = Array.from(buckets.keys()).sort();
	return sortedKeys.map((key) => {
		const acc = buckets.get(key) as Acc;
		const y = reducer === "sum" ? acc.sum : acc.sum / acc.count;
		if (rollup === "weekly") {
			const { shortLabel, dateRange } = formatWeekLabel(key);
			const x = parseIsoMidnightUtcMs(key) + 3.5 * DAY_MS;
			return {
				x,
				y,
				isoDate: key,
				label: `Week of ${shortLabel}`,
				dateRange,
				rowKey: acc.lastRowKey,
				current: acc.current,
				count: acc.count,
				min: acc.min,
				max: acc.max,
			};
		}
		const { shortLabel, dateRange, midMs } = formatMonthLabel(key);
		return {
			x: midMs,
			y,
			isoDate: `${key}-01`,
			label: shortLabel,
			dateRange,
			rowKey: acc.lastRowKey,
			current: acc.current,
			count: acc.count,
			min: acc.min,
			max: acc.max,
		};
	});
}

/**
 * Largest-Triangle-Three-Buckets (LTTB) downsampling.
 * Preserves first and last points and visually dominant local extrema in O(n).
 */
export function downsampleLTTB(
	points: readonly SeriesPoint[],
	maxPoints = 200,
): DownsampleResult {
	const rawCount = points.length;
	if (maxPoints < 3 || rawCount <= maxPoints) {
		return { points: points.slice(), downsampled: false, rawCount };
	}

	const sampled: SeriesPoint[] = [];
	const bucketSize = (rawCount - 2) / (maxPoints - 2);
	let prevIndex = 0;
	sampled.push(points[0] as SeriesPoint);

	for (let i = 0; i < maxPoints - 2; i++) {
		const avgRangeStart = Math.floor((i + 1) * bucketSize) + 1;
		const avgRangeEnd = Math.min(
			Math.floor((i + 2) * bucketSize) + 1,
			rawCount,
		);
		let avgX = 0;
		let avgY = 0;
		const avgLen = Math.max(1, avgRangeEnd - avgRangeStart);
		for (let j = avgRangeStart; j < avgRangeEnd; j++) {
			const p = points[j] as SeriesPoint;
			avgX += p.x;
			avgY += p.y;
		}
		avgX /= avgLen;
		avgY /= avgLen;

		const rangeStart = Math.floor(i * bucketSize) + 1;
		const rangeEnd = Math.min(
			Math.floor((i + 1) * bucketSize) + 1,
			rawCount - 1,
		);
		const prevPoint = points[prevIndex] as SeriesPoint;
		let maxArea = -1;
		let bestIndex = rangeStart;

		for (let j = rangeStart; j < rangeEnd; j++) {
			const candidate = points[j] as SeriesPoint;
			const area =
				Math.abs(
					(prevPoint.x - avgX) * (candidate.y - prevPoint.y) -
						(prevPoint.x - candidate.x) * (avgY - prevPoint.y),
				) * 0.5;
			if (area > maxArea) {
				maxArea = area;
				bestIndex = j;
			}
		}

		sampled.push(points[bestIndex] as SeriesPoint);
		prevIndex = bestIndex;
	}

	sampled.push(points[rawCount - 1] as SeriesPoint);
	return { points: sampled, downsampled: true, rawCount };
}

/**
 * Ordinary Least Squares linear regression against elapsed days from points[0].x.
 */
export function computeLinearTrendline(
	points: readonly SeriesPoint[],
): LinearTrendline | null {
	const n = points.length;
	if (n < 2) return null;

	const first = points[0] as SeriesPoint;
	const last = points[n - 1] as SeriesPoint;
	const x0 = first.x;
	const spanDays = (last.x - x0) / DAY_MS;
	if (!Number.isFinite(spanDays) || spanDays <= 0) return null;

	let sumX = 0;
	let sumY = 0;
	for (const pt of points) {
		sumX += (pt.x - x0) / DAY_MS;
		sumY += pt.y;
	}
	const meanX = sumX / n;
	const meanY = sumY / n;

	let sxx = 0;
	let sxy = 0;
	let syy = 0;
	for (const pt of points) {
		const dx = (pt.x - x0) / DAY_MS - meanX;
		const dy = pt.y - meanY;
		sxx += dx * dx;
		sxy += dx * dy;
		syy += dy * dy;
	}
	if (sxx <= 1e-12) return null;

	const slopePerDay = sxy / sxx;
	const intercept = meanY - slopePerDay * meanX;
	const startY = intercept;
	const endY = intercept + slopePerDay * spanDays;
	const delta = endY - startY;
	const percentDelta =
		Math.abs(startY) > 1e-9 ? (delta / Math.abs(startY)) * 100 : null;
	const r2 =
		syy <= 1e-12 ? 1 : Math.max(0, Math.min(1, (sxy * sxy) / (sxx * syy)));

	return {
		slopePerDay,
		slopePer30Days: slopePerDay * 30,
		intercept,
		startX: first.x,
		endX: last.x,
		startY,
		endY,
		delta,
		percentDelta,
		r2,
		spanDays,
		sampleCount: n,
	};
}

/**
 * Calendar-time trailing moving average over chronologically sorted points.
 */
export function computeMovingAverage(
	points: readonly SeriesPoint[],
	windowDays: number,
): MovingAveragePoint[] {
	if (points.length === 0 || windowDays <= 0) return [];
	const windowMs = windowDays * DAY_MS;
	const result: MovingAveragePoint[] = [];
	let left = 0;
	let runningSum = 0;

	for (let right = 0; right < points.length; right++) {
		const current = points[right] as SeriesPoint;
		runningSum += current.y;
		while (
			left < right &&
			current.x - (points[left] as SeriesPoint).x > windowMs
		) {
			runningSum -= (points[left] as SeriesPoint).y;
			left++;
		}
		const sampleCount = right - left + 1;
		result.push({
			x: current.x,
			y: runningSum / sampleCount,
			isoDate: current.isoDate,
			label: current.label,
			sampleCount,
		});
	}

	return result;
}

export function computeNumericStats(
	points: readonly SeriesPoint[],
): NumericSeriesStats | null {
	if (points.length === 0) return null;
	const first = points[0] as SeriesPoint;
	const last = points[points.length - 1] as SeriesPoint;
	let sum = 0;
	let minPoint = first;
	let maxPoint = first;

	for (const pt of points) {
		sum += pt.y;
		if (pt.y < minPoint.y) minPoint = pt;
		if (pt.y > maxPoint.y) maxPoint = pt;
	}

	return {
		count: points.length,
		latest: last.y,
		earliest: first.y,
		average: sum / points.length,
		sum,
		min: minPoint.y,
		max: maxPoint.y,
		minPoint,
		maxPoint,
		latestPoint: last,
	};
}

function resolveBucketMode(
	ordered: ReadonlyArray<{ x: number }>,
	requested: BucketResolution,
): "weekly" | "monthly" {
	if (requested === "weekly" || requested === "monthly") return requested;
	if (ordered.length < 2) return "weekly";
	const first = ordered[0];
	const last = ordered[ordered.length - 1];
	if (!first || !last) return "weekly";
	const spanDays = (last.x - first.x) / DAY_MS;
	return spanDays <= 140 ? "weekly" : "monthly";
}

function enumerateBucketKeys(
	firstIso: string,
	lastIso: string,
	mode: "weekly" | "monthly",
	maxContinuous = 64,
): string[] | null {
	if (mode === "weekly") {
		const startMonday = mondayIsoForDate(firstIso);
		const endMonday = mondayIsoForDate(lastIso);
		const startMs = parseIsoMidnightUtcMs(startMonday);
		const endMs = parseIsoMidnightUtcMs(endMonday);
		const weeks = Math.round((endMs - startMs) / (7 * DAY_MS)) + 1;
		if (weeks <= 0 || weeks > maxContinuous) return null;
		const keys: string[] = [];
		for (let i = 0; i < weeks; i++) {
			keys.push(isoDateFromUtcMs(startMs + i * 7 * DAY_MS));
		}
		return keys;
	}

	const [sy, sm] = firstIso.slice(0, 7).split("-").map(Number);
	const [ey, em] = lastIso.slice(0, 7).split("-").map(Number);
	if (!sy || !sm || !ey || !em) return null;
	const months = (ey - sy) * 12 + (em - sm) + 1;
	if (months <= 0 || months > maxContinuous) return null;
	const keys: string[] = [];
	for (let i = 0; i < months; i++) {
		const totalM = sm - 1 + i;
		const year = sy + Math.floor(totalM / 12);
		const month = (totalM % 12) + 1;
		keys.push(`${year}-${String(month).padStart(2, "0")}`);
	}
	return keys;
}

export function computeBooleanSeries(
	rows: readonly ChartRow[],
	column: ChartColumn,
	bucketMode: BucketResolution = "auto",
): BooleanSeriesSummary {
	const ordered = chronologicalRows(rows);
	const resolvedBucketMode = resolveBucketMode(ordered, bucketMode);
	const bucketMap = new Map<string, { checked: number; total: number }>();

	let checkedCount = 0;
	let uncheckedCount = 0;
	let missingCount = 0;
	let currentRun = 0;
	let longestStreak = 0;
	let firstIso: string | null = null;
	let lastIso: string | null = null;

	for (const { row, isoDate } of ordered) {
		const raw = chartRawValue(row, column);
		if (typeof raw !== "boolean") {
			missingCount++;
			continue;
		}
		if (firstIso === null) firstIso = isoDate;
		lastIso = isoDate;
		if (raw) {
			checkedCount++;
			currentRun++;
			if (currentRun > longestStreak) longestStreak = currentRun;
		} else {
			uncheckedCount++;
			currentRun = 0;
		}
		const bucketKey =
			resolvedBucketMode === "weekly"
				? mondayIsoForDate(isoDate)
				: isoDate.slice(0, 7);
		let bucket = bucketMap.get(bucketKey);
		if (!bucket) {
			bucket = { checked: 0, total: 0 };
			bucketMap.set(bucketKey, bucket);
		}
		bucket.total += 1;
		if (raw) bucket.checked += 1;
	}

	const totalCount = checkedCount + uncheckedCount;
	const overallRate = totalCount > 0 ? (checkedCount / totalCount) * 100 : 0;
	const continuousKeys =
		firstIso && lastIso
			? enumerateBucketKeys(firstIso, lastIso, resolvedBucketMode)
			: null;
	const sortedKeys = continuousKeys ?? Array.from(bucketMap.keys()).sort();

	const buckets: BooleanBucket[] = sortedKeys.map((key) => {
		const entry = bucketMap.get(key) ?? { checked: 0, total: 0 };
		const rate = entry.total > 0 ? (entry.checked / entry.total) * 100 : 0;
		if (resolvedBucketMode === "weekly") {
			const { shortLabel, dateRange } = formatWeekLabel(key);
			return {
				key,
				label: shortLabel,
				dateRange,
				checked: entry.checked,
				total: entry.total,
				rate,
			};
		}
		const { shortLabel, dateRange } = formatMonthLabel(key);
		return {
			key,
			label: shortLabel,
			dateRange,
			checked: entry.checked,
			total: entry.total,
			rate,
		};
	});

	return {
		resolvedBucketMode,
		buckets,
		checkedCount,
		uncheckedCount,
		totalCount,
		missingCount,
		overallRate,
		currentStreak: currentRun,
		longestStreak,
	};
}

export function computeCategoricalDistribution(
	rows: readonly ChartRow[],
	column: ChartColumn,
	maxCategories = 10,
): CategoricalDistribution {
	const counts = new Map<string, number>();
	let respondedRows = 0;
	let isMultiSelect = false;

	for (const row of rows) {
		const raw = chartRawValue(row, column);
		if (Array.isArray(raw)) isMultiSelect = true;
		const labels = extractCategoricalLabels(raw);
		if (labels.length === 0) continue;
		respondedRows++;
		for (const label of labels) {
			counts.set(label, (counts.get(label) ?? 0) + 1);
		}
	}

	const uniqueCount = counts.size;
	const sorted = Array.from(counts.entries()).sort(
		(a, b) =>
			b[1] - a[1] ||
			a[0].localeCompare(b[0], undefined, {
				numeric: true,
				sensitivity: "base",
			}),
	);

	const denom = Math.max(1, respondedRows);
	let items: CategoricalItem[];
	if (sorted.length > maxCategories && maxCategories >= 2) {
		const head = sorted.slice(0, maxCategories - 1);
		const tail = sorted.slice(maxCategories - 1);
		const otherCount = tail.reduce((acc, [, count]) => acc + count, 0);
		items = head.map(([label, count]) => ({
			label,
			count,
			percent: (count / denom) * 100,
		}));
		items.push({
			label: `Other (${tail.length})`,
			count: otherCount,
			percent: (otherCount / denom) * 100,
			isOther: true,
		});
	} else {
		items = sorted.map(([label, count]) => ({
			label,
			count,
			percent: (count / denom) * 100,
		}));
	}

	return {
		items,
		totalRows: rows.length,
		respondedRows,
		uniqueCount,
		isMultiSelect,
	};
}

export function computeCompletionCadence(
	rows: readonly ChartRow[],
	bucketMode: BucketResolution = "auto",
): CompletionCadenceSummary {
	const ordered = chronologicalRows(rows);
	const resolvedBucketMode = resolveBucketMode(ordered, bucketMode);
	if (ordered.length === 0) {
		return {
			resolvedBucketMode,
			buckets: [],
			totalCompletions: 0,
			activeBuckets: 0,
			avgPerBucket: 0,
			peakBucket: null,
			spanDays: 0,
		};
	}

	const counts = new Map<string, number>();
	for (const { isoDate } of ordered) {
		const bucketKey =
			resolvedBucketMode === "weekly"
				? mondayIsoForDate(isoDate)
				: isoDate.slice(0, 7);
		counts.set(bucketKey, (counts.get(bucketKey) ?? 0) + 1);
	}

	const first = ordered[0] as { x: number; isoDate: string };
	const last = ordered[ordered.length - 1] as { x: number; isoDate: string };
	const spanDays = Math.max(0, Math.round((last.x - first.x) / DAY_MS));

	const continuousKeys = enumerateBucketKeys(
		first.isoDate,
		last.isoDate,
		resolvedBucketMode,
	);
	const keys = continuousKeys ?? Array.from(counts.keys()).sort();

	let peakBucket: CadenceBucket | null = null;
	let activeBuckets = 0;

	const buckets: CadenceBucket[] = keys.map((key) => {
		const count = counts.get(key) ?? 0;
		if (count > 0) activeBuckets++;
		const meta =
			resolvedBucketMode === "weekly"
				? formatWeekLabel(key)
				: formatMonthLabel(key);
		const bucket: CadenceBucket = {
			key,
			label: meta.shortLabel,
			dateRange: meta.dateRange,
			count,
		};
		if (!peakBucket || bucket.count > peakBucket.count) {
			peakBucket = bucket;
		}
		return bucket;
	});

	return {
		resolvedBucketMode,
		buckets,
		totalCompletions: ordered.length,
		activeBuckets,
		avgPerBucket: buckets.length > 0 ? ordered.length / buckets.length : 0,
		peakBucket,
		spanDays,
	};
}

function niceStep(rawStep: number): number {
	const exponent = Math.floor(Math.log10(rawStep));
	const fraction = rawStep / 10 ** exponent;
	let niceFraction: number;
	if (fraction <= 1) niceFraction = 1;
	else if (fraction <= 2) niceFraction = 2;
	else if (fraction <= 2.5) niceFraction = 2.5;
	else if (fraction <= 5) niceFraction = 5;
	else niceFraction = 10;
	return niceFraction * 10 ** exponent;
}

export function computeNiceTicks(
	minVal: number,
	maxVal: number,
	targetCount = 5,
): { min: number; max: number; ticks: AxisTick[] } {
	let lo = minVal;
	let hi = maxVal;
	if (!Number.isFinite(lo) || !Number.isFinite(hi)) {
		return {
			min: 0,
			max: 1,
			ticks: [
				{ value: 0, label: "0" },
				{ value: 1, label: "1" },
			],
		};
	}
	if (lo > hi) [lo, hi] = [hi, lo];
	if (Math.abs(hi - lo) < 1e-9) {
		const pad = Math.abs(lo) > 1e-6 ? Math.abs(lo) * 0.1 : 1;
		lo -= pad;
		hi += pad;
	}

	const count = Math.max(2, targetCount);
	const step = niceStep((hi - lo) / (count - 1));
	const niceMin = Math.floor(lo / step) * step;
	const niceMax = Math.ceil(hi / step) * step;

	const ticks: AxisTick[] = [];
	const maxSteps = 20;
	for (let i = 0; i <= maxSteps; i++) {
		const raw = niceMin + i * step;
		// Snap tiny floating-point noise like 0.30000000000000004
		const snapped =
			Math.abs(raw) < step * 1e-9 ? 0 : Number(raw.toPrecision(12));
		if (snapped > niceMax + step * 1e-6) break;
		ticks.push({ value: snapped, label: formatAggregationNumber(snapped) });
	}
	return { min: niceMin, max: niceMax, ticks };
}

const TIME_STEPS = [300, 600, 900, 1800, 3600, 7200, 10800, 14400, 21600];

export function computeTimeTicks(
	minSec: number,
	maxSec: number,
	targetCount = 5,
): { min: number; max: number; ticks: AxisTick[] } {
	let lo = Math.max(0, Math.min(86_399, minSec));
	let hi = Math.max(0, Math.min(86_399, maxSec));
	if (lo > hi) [lo, hi] = [hi, lo];
	if (hi - lo < 300) {
		lo = Math.max(0, lo - 900);
		hi = Math.min(86_400, hi + 900);
	}
	const rawStep = (hi - lo) / Math.max(1, targetCount - 1);
	const step =
		TIME_STEPS.find((candidate) => candidate >= rawStep) ??
		TIME_STEPS[TIME_STEPS.length - 1] ??
		3600;
	const niceMin = Math.max(0, Math.floor(lo / step) * step);
	const niceMax = Math.min(86_400, Math.ceil(hi / step) * step);
	const ticks: AxisTick[] = [];
	for (let v = niceMin; v <= niceMax; v += step) {
		ticks.push({
			value: v,
			label: formatAggregationTime(Math.min(86_399, v)),
		});
	}
	return { min: niceMin, max: niceMax, ticks };
}

export function computeDateTicks(
	minX: number,
	maxX: number,
	maxTicks = 6,
): AxisTick[] {
	if (!Number.isFinite(minX) || !Number.isFinite(maxX)) return [];
	if (maxX <= minX) {
		return [{ value: minX, label: MEDIUM_DATE_FMT.format(new Date(minX)) }];
	}
	const count = Math.max(2, maxTicks);
	const startDate = new Date(minX);
	const endDate = new Date(maxX);
	const crossesYear = startDate.getUTCFullYear() !== endDate.getUTCFullYear();
	const spanDays = (maxX - minX) / DAY_MS;

	const formatTick = (ms: number): string => {
		const d = new Date(ms);
		if (spanDays >= 240) {
			return SHORT_MONTH_YEAR_FMT.format(d);
		}
		if (crossesYear) {
			return SHORT_MONTH_YEAR_FMT.format(d);
		}
		return SHORT_DATE_FMT.format(d);
	};

	const ticks: AxisTick[] = [];
	for (let i = 0; i < count; i++) {
		const value = minX + ((maxX - minX) * i) / (count - 1);
		ticks.push({ value, label: formatTick(value) });
	}
	return ticks;
}

export function formatChartValue(
	value: number,
	mode: "numeric" | "time",
): string {
	return mode === "time"
		? formatAggregationTime(value)
		: formatAggregationNumber(value);
}

export function formatSignedDelta(
	delta: number,
	mode: "numeric" | "time",
): string {
	if (mode === "time") {
		const absMin = Math.round(Math.abs(delta) / 60);
		if (absMin === 0) return "0m";
		const sign = delta > 0 ? "+" : "−";
		if (absMin >= 60) {
			const h = Math.floor(absMin / 60);
			const m = absMin % 60;
			return m > 0 ? `${sign}${h}h ${m}m` : `${sign}${h}h`;
		}
		return `${sign}${absMin}m`;
	}
	const rounded = Math.abs(delta) < 1e-9 ? 0 : delta;
	if (rounded === 0) return "0";
	const sign = rounded > 0 ? "+" : "−";
	return `${sign}${formatAggregationNumber(Math.abs(rounded))}`;
}

export function getGroupableDimensions(
	columns: readonly ChartColumn[],
	rows: readonly ChartRow[],
): ChartGroupOption[] {
	const options: ChartGroupOption[] = [];

	for (const column of columns) {
		if (column.kind === "builtin") continue;
		const ordering = normalizeOrdering(column.ordering);
		if (ordering === "categorical") {
			options.push({
				id: column.id,
				title: column.title,
				kind: "categorical",
				column,
			});
		} else if (ordering === "boolean") {
			options.push({
				id: column.id,
				title: column.title,
				kind: "boolean",
				column,
			});
		}
	}

	const authors = new Set<string>();
	const generations = new Set<number>();
	for (const row of rows) {
		const author = row.completed_by?.trim();
		if (author) authors.add(author);
		if (typeof row.generation === "number" && Number.isFinite(row.generation)) {
			generations.add(row.generation);
		}
	}

	if (authors.size >= 2) {
		const authorCol = columns.find((col) => col.id === "completed_by") ?? null;
		options.push({
			id: "completed_by",
			title: authorCol?.title ?? "Completed by",
			kind: "author",
			column: authorCol,
		});
	}

	if (generations.size >= 2) {
		options.push({
			id: GENERATION_GROUP_ID,
			title: "Form version",
			kind: "generation",
			column: null,
		});
	}

	return options;
}

export function extractGroupLabel(
	row: ChartRow,
	group: ChartGroupOption,
): string | null {
	if (group.kind === "generation") {
		if (typeof row.generation === "number" && Number.isFinite(row.generation)) {
			return `v${row.generation}`;
		}
		return null;
	}
	if (group.kind === "author") {
		const author = row.completed_by?.trim();
		return author || null;
	}
	if (!group.column) return null;
	const raw = chartRawValue(row, group.column);
	if (group.kind === "boolean") {
		if (raw === true) return "True";
		if (raw === false) return "False";
		return null;
	}
	const labels = extractCategoricalLabels(raw);
	return labels[0] ?? null;
}

export function assignCategoryStyles(
	counts: ReadonlyMap<string, number>,
	options: { maxCategories?: number; isBoolean?: boolean } = {},
): {
	styles: CategoryStyle[];
	styleMap: Map<string, CategoryStyle>;
	resolveLabel: (rawLabel: string) => string;
} {
	const maxCategories = options.maxCategories ?? CATEGORY_PALETTE.length;
	const isBoolean = Boolean(options.isBoolean);

	if (isBoolean) {
		const styles: CategoryStyle[] = [];
		const styleMap = new Map<string, CategoryStyle>();
		if ((counts.get("True") ?? 0) > 0) {
			styles.push(BOOLEAN_TRUE_STYLE);
			styleMap.set("True", BOOLEAN_TRUE_STYLE);
		}
		if ((counts.get("False") ?? 0) > 0) {
			styles.push(BOOLEAN_FALSE_STYLE);
			styleMap.set("False", BOOLEAN_FALSE_STYLE);
		}
		return {
			styles,
			styleMap,
			resolveLabel: (rawLabel: string) => rawLabel,
		};
	}

	const sorted = Array.from(counts.entries()).sort(
		(a, b) =>
			b[1] - a[1] ||
			a[0].localeCompare(b[0], undefined, {
				numeric: true,
				sensitivity: "base",
			}),
	);

	const hasOverflow = sorted.length > maxCategories && maxCategories >= 2;
	const kept = hasOverflow ? sorted.slice(0, maxCategories) : sorted;
	const keptSet = new Set(kept.map(([label]) => label));

	const styles: CategoryStyle[] = [];
	const styleMap = new Map<string, CategoryStyle>();
	for (let i = 0; i < kept.length; i++) {
		const entry = kept[i];
		const token = CATEGORY_PALETTE[i % CATEGORY_PALETTE.length];
		if (!entry || !token) continue;
		const [label] = entry;
		const style: CategoryStyle = {
			label,
			color: token.color,
			bgColor: token.bgColor,
			lightColor: token.lightColor,
			shape: token.shape,
		};
		styles.push(style);
		styleMap.set(label, style);
	}

	if (hasOverflow) {
		styles.push(OTHER_CATEGORY_STYLE);
		styleMap.set(OTHER_CATEGORY_LABEL, OTHER_CATEGORY_STYLE);
	}

	return {
		styles,
		styleMap,
		resolveLabel: (rawLabel: string) =>
			keptSet.has(rawLabel) ? rawLabel : OTHER_CATEGORY_LABEL,
	};
}

export function computePhaseBands(
	rows: readonly ChartRow[],
	group: ChartGroupOption,
	minX: number,
	maxX: number,
	maxCategories = 6,
): PhaseBandSeries {
	const ordered = chronologicalRows(rows);
	if (
		ordered.length === 0 ||
		!Number.isFinite(minX) ||
		!Number.isFinite(maxX)
	) {
		return { bands: [], categories: [], totalLabeled: 0 };
	}

	const rawLabels: Array<string | null> = [];
	const counts = new Map<string, number>();
	let totalLabeled = 0;
	for (const { row } of ordered) {
		const lbl = extractGroupLabel(row, group);
		rawLabels.push(lbl);
		if (lbl !== null) {
			totalLabeled++;
			counts.set(lbl, (counts.get(lbl) ?? 0) + 1);
		}
	}

	if (totalLabeled === 0) {
		return { bands: [], categories: [], totalLabeled: 0 };
	}

	const { styles, styleMap, resolveLabel } = assignCategoryStyles(counts, {
		maxCategories,
		isBoolean: group.kind === "boolean",
	});

	interface Run {
		label: string;
		startIndex: number;
		endIndex: number;
		count: number;
	}
	const runs: Run[] = [];
	let current: Run | null = null;

	for (let i = 0; i < ordered.length; i++) {
		const raw = rawLabels[i] ?? null;
		const resolved = raw !== null ? resolveLabel(raw) : null;
		if (resolved === null) {
			if (current) {
				runs.push(current);
				current = null;
			}
			continue;
		}
		if (current && current.label === resolved) {
			current.endIndex = i;
			current.count++;
		} else {
			if (current) runs.push(current);
			current = { label: resolved, startIndex: i, endIndex: i, count: 1 };
		}
	}
	if (current) runs.push(current);

	const totalSpan = Math.max(DAY_MS, maxX - minX);
	const defaultPad = Math.min(totalSpan * 0.04, DAY_MS * 0.5);
	const bands: PhaseBand[] = [];

	for (const run of runs) {
		const startEntry = ordered[run.startIndex];
		const endEntry = ordered[run.endIndex];
		const style = styleMap.get(run.label);
		if (!startEntry || !endEntry || !style) continue;

		const prevEntry =
			run.startIndex > 0 ? ordered[run.startIndex - 1] : undefined;
		const nextEntry =
			run.endIndex < ordered.length - 1 ? ordered[run.endIndex + 1] : undefined;

		let bandStart = prevEntry
			? (prevEntry.x + startEntry.x) / 2
			: Math.min(minX, startEntry.x);
		let bandEnd = nextEntry
			? (endEntry.x + nextEntry.x) / 2
			: Math.max(maxX, endEntry.x);

		if (bandEnd - bandStart < 1) {
			bandStart = startEntry.x - defaultPad;
			bandEnd = endEntry.x + defaultPad;
		}

		bandStart = Math.max(minX, Math.min(maxX, bandStart));
		bandEnd = Math.max(minX, Math.min(maxX, bandEnd));
		if (bandEnd <= bandStart) continue;

		bands.push({
			label: run.label,
			startX: bandStart,
			endX: bandEnd,
			count: run.count,
			style,
		});
	}

	return { bands, categories: styles, totalLabeled };
}

export function partitionNumericSeriesByCategory(
	rows: readonly ChartRow[],
	column: ChartColumn,
	mode: "numeric" | "time",
	group: ChartGroupOption,
	options: {
		rollup?: RollupMode;
		reducer?: RollupReducer;
		maxCategories?: number;
	} = {},
): PartitionedNumericSeries {
	const rollup = options.rollup ?? "raw";
	const reducer = mode === "time" ? "average" : (options.reducer ?? "average");
	const maxCategories = options.maxCategories ?? 6;
	const ordered = chronologicalRows(rows);

	const counts = new Map<string, number>();
	const extracted: Array<{
		point: SeriesPoint;
		rawCategory: string | null;
	}> = [];
	let missingValueCount = 0;
	let unlabeledCount = 0;

	for (const { row, x, isoDate } of ordered) {
		const rawVal = chartRawValue(row, column);
		const value =
			mode === "time" ? parseTimeSeconds(rawVal) : parseNumericValue(rawVal);
		if (value === null) {
			missingValueCount++;
			continue;
		}
		const rawCategory = extractGroupLabel(row, group);
		if (rawCategory !== null) {
			counts.set(rawCategory, (counts.get(rawCategory) ?? 0) + 1);
		} else {
			unlabeledCount++;
		}
		extracted.push({
			point: {
				x,
				y: value,
				isoDate,
				label: row.completed_display || MEDIUM_DATE_FMT.format(new Date(x)),
				rowKey: row.key,
				current: row.current,
				count: 1,
			},
			rawCategory,
		});
	}

	const { styles, styleMap, resolveLabel } = assignCategoryStyles(counts, {
		maxCategories,
		isBoolean: group.kind === "boolean",
	});

	const pointsByCat = new Map<string, SeriesPoint[]>();
	const categorizedPoints: CategorizedSeriesPoint[] = [];

	for (const { point, rawCategory } of extracted) {
		const resolved = rawCategory !== null ? resolveLabel(rawCategory) : null;
		const style = resolved !== null ? (styleMap.get(resolved) ?? null) : null;
		categorizedPoints.push({
			...point,
			categoryLabel: resolved,
			categoryStyle: style,
		});
		if (resolved !== null) {
			let list = pointsByCat.get(resolved);
			if (!list) {
				list = [];
				pointsByCat.set(resolved, list);
			}
			list.push(point);
		}
	}

	const series: CategoryLineSeries[] = [];
	for (const style of styles) {
		const rawPoints = pointsByCat.get(style.label) ?? [];
		if (rawPoints.length === 0) continue;
		const rolledPoints = rollupSeries(rawPoints, rollup, reducer);
		series.push({
			label: style.label,
			style,
			rawPoints,
			rolledPoints,
			stats: computeNumericStats(rolledPoints),
			trend: computeLinearTrendline(rolledPoints),
		});
	}

	return {
		points: categorizedPoints,
		series,
		categories: styles,
		missingValueCount,
		unlabeledCount,
		totalRows: ordered.length,
	};
}

export function computeGenerationBoundaries(
	rows: readonly ChartRow[],
): GenerationBoundary[] {
	const ordered = chronologicalRows(rows);
	if (ordered.length < 2) return [];
	const seen = new Set<number>();
	for (const { row } of ordered) {
		if (typeof row.generation === "number" && Number.isFinite(row.generation)) {
			seen.add(row.generation);
		}
	}
	if (seen.size < 2) return [];

	const boundaries: GenerationBoundary[] = [];
	let prevGen: number | null = null;
	let prevX: number | null = null;

	for (const { row, x } of ordered) {
		if (
			typeof row.generation !== "number" ||
			!Number.isFinite(row.generation)
		) {
			continue;
		}
		if (prevGen !== null && prevX !== null && row.generation !== prevGen) {
			boundaries.push({
				x: (prevX + x) / 2,
				fromGeneration: prevGen,
				toGeneration: row.generation,
				label: `v${row.generation}`,
			});
		}
		prevGen = row.generation;
		prevX = x;
	}
	return boundaries;
}

export function buildLagRowLinks(
	rows: readonly ChartRow[],
	lag: CompareLag,
): LagRowLinks {
	const ordered = chronologicalRows(rows);
	const primaryToSecondary = new Map<string, string>();
	const secondaryToPrimary = new Map<string, string>();
	for (let i = 0; i < ordered.length; i++) {
		const primary = ordered[i];
		const j = i - lag;
		const secondary = ordered[j];
		if (!primary || !secondary) continue;
		primaryToSecondary.set(primary.row.key, secondary.row.key);
		secondaryToPrimary.set(secondary.row.key, primary.row.key);
	}
	return { primaryToSecondary, secondaryToPrimary };
}

function numericValueForRow(
	row: ChartRow,
	column: ChartColumn,
	mode: "numeric" | "time",
): number | null {
	const raw = chartRawValue(row, column);
	return mode === "time" ? parseTimeSeconds(raw) : parseNumericValue(raw);
}

export function alignNumericComparisonPairs(
	rows: readonly ChartRow[],
	primaryCol: ChartColumn,
	primaryMode: "numeric" | "time",
	secondaryCol: ChartColumn,
	secondaryMode: "numeric" | "time",
	options: {
		rollup?: RollupMode;
		reducer?: RollupReducer;
		lag?: CompareLag;
		group?: ChartGroupOption | null;
	} = {},
): AlignedNumericPair[] {
	const rollup = options.rollup ?? "raw";
	const reducer = options.reducer ?? "average";
	const lag = options.lag ?? 0;
	const group = options.group ?? null;

	if (rollup === "raw") {
		const ordered = chronologicalRows(rows);
		const pairs: AlignedNumericPair[] = [];
		for (let i = 0; i < ordered.length; i++) {
			const j = i - lag;
			const pEntry = ordered[i];
			const sEntry = ordered[j];
			if (!pEntry || !sEntry) continue;
			const pv = numericValueForRow(pEntry.row, primaryCol, primaryMode);
			const sv = numericValueForRow(sEntry.row, secondaryCol, secondaryMode);
			if (pv === null || sv === null) continue;
			const primaryPoint: SeriesPoint = {
				x: pEntry.x,
				y: pv,
				isoDate: pEntry.isoDate,
				label:
					pEntry.row.completed_display ||
					MEDIUM_DATE_FMT.format(new Date(pEntry.x)),
				rowKey: pEntry.row.key,
				current: pEntry.row.current,
				count: 1,
			};
			const secondaryPoint: SeriesPoint = {
				x: sEntry.x,
				y: sv,
				isoDate: sEntry.isoDate,
				label:
					sEntry.row.completed_display ||
					MEDIUM_DATE_FMT.format(new Date(sEntry.x)),
				rowKey: sEntry.row.key,
				current: sEntry.row.current,
				count: 1,
			};
			pairs.push({
				x: pv,
				y: sv,
				primaryPoint,
				secondaryPoint,
				groupLabel: group ? extractGroupLabel(pEntry.row, group) : null,
				dayGap: Math.round(Math.abs(pEntry.x - sEntry.x) / DAY_MS),
			});
		}
		return pairs;
	}

	const pSeries = rollupSeries(
		extractNumericSeries(rows, primaryCol, primaryMode).points,
		rollup,
		primaryMode === "time" ? "average" : reducer,
	);
	const sSeries = rollupSeries(
		extractNumericSeries(rows, secondaryCol, secondaryMode).points,
		rollup,
		secondaryMode === "time" ? "average" : reducer,
	);
	const bucketKeyOf = (pt: SeriesPoint): string =>
		rollup === "weekly" ? pt.isoDate : pt.isoDate.slice(0, 7);

	const pByKey = new Map(pSeries.map((pt) => [bucketKeyOf(pt), pt]));
	const sByKey = new Map(sSeries.map((pt) => [bucketKeyOf(pt), pt]));
	const allKeys = Array.from(
		new Set([...pByKey.keys(), ...sByKey.keys()]),
	).sort();

	// Dominant group label per bucket if group is active
	const bucketGroup = new Map<string, string>();
	if (group) {
		const bucketCounts = new Map<string, Map<string, number>>();
		for (const { row, isoDate } of chronologicalRows(rows)) {
			const lbl = extractGroupLabel(row, group);
			if (!lbl) continue;
			const bk =
				rollup === "weekly" ? mondayIsoForDate(isoDate) : isoDate.slice(0, 7);
			let map = bucketCounts.get(bk);
			if (!map) {
				map = new Map();
				bucketCounts.set(bk, map);
			}
			map.set(lbl, (map.get(lbl) ?? 0) + 1);
		}
		for (const [bk, map] of bucketCounts.entries()) {
			let best: string | null = null;
			let bestCount = -1;
			for (const [lbl, count] of map.entries()) {
				if (count > bestCount) {
					bestCount = count;
					best = lbl;
				}
			}
			if (best) bucketGroup.set(bk, best);
		}
	}

	const pairs: AlignedNumericPair[] = [];
	for (let i = 0; i < allKeys.length; i++) {
		const pk = allKeys[i];
		const sk = allKeys[i - lag];
		if (!pk || !sk) continue;
		const pp = pByKey.get(pk);
		const sp = sByKey.get(sk);
		if (!pp || !sp) continue;
		pairs.push({
			x: pp.y,
			y: sp.y,
			primaryPoint: pp,
			secondaryPoint: sp,
			groupLabel: bucketGroup.get(pk) ?? null,
			dayGap: Math.round(Math.abs(pp.x - sp.x) / DAY_MS),
		});
	}
	return pairs;
}

export function alignBooleanComparisonPairs(
	rows: readonly ChartRow[],
	primaryCol: ChartColumn,
	primaryMode: "numeric" | "time",
	booleanCol: ChartColumn,
	lag: CompareLag = 0,
): AlignedDiscretePair<boolean>[] {
	const ordered = chronologicalRows(rows);
	const pairs: AlignedDiscretePair<boolean>[] = [];
	for (let i = 0; i < ordered.length; i++) {
		const pEntry = ordered[i];
		const sEntry = ordered[i - lag];
		if (!pEntry || !sEntry) continue;
		const pv = numericValueForRow(pEntry.row, primaryCol, primaryMode);
		const sv = chartRawValue(sEntry.row, booleanCol);
		if (pv === null || typeof sv !== "boolean") continue;
		pairs.push({
			primaryPoint: {
				x: pEntry.x,
				y: pv,
				isoDate: pEntry.isoDate,
				label:
					pEntry.row.completed_display ||
					MEDIUM_DATE_FMT.format(new Date(pEntry.x)),
				rowKey: pEntry.row.key,
				current: pEntry.row.current,
				count: 1,
			},
			secondaryValue: sv,
			secondaryRowKey: sEntry.row.key,
			secondaryLabel:
				sEntry.row.completed_display ||
				MEDIUM_DATE_FMT.format(new Date(sEntry.x)),
			secondaryIsoDate: sEntry.isoDate,
			dayGap: Math.round(Math.abs(pEntry.x - sEntry.x) / DAY_MS),
		});
	}
	return pairs;
}

export function alignCategoricalComparisonPairs(
	rows: readonly ChartRow[],
	primaryCol: ChartColumn,
	primaryMode: "numeric" | "time",
	group: ChartGroupOption,
	lag: CompareLag = 0,
): AlignedDiscretePair<string>[] {
	const ordered = chronologicalRows(rows);
	const pairs: AlignedDiscretePair<string>[] = [];
	for (let i = 0; i < ordered.length; i++) {
		const pEntry = ordered[i];
		const sEntry = ordered[i - lag];
		if (!pEntry || !sEntry) continue;
		const pv = numericValueForRow(pEntry.row, primaryCol, primaryMode);
		const sv = extractGroupLabel(sEntry.row, group);
		if (pv === null || sv === null) continue;
		pairs.push({
			primaryPoint: {
				x: pEntry.x,
				y: pv,
				isoDate: pEntry.isoDate,
				label:
					pEntry.row.completed_display ||
					MEDIUM_DATE_FMT.format(new Date(pEntry.x)),
				rowKey: pEntry.row.key,
				current: pEntry.row.current,
				count: 1,
			},
			secondaryValue: sv,
			secondaryRowKey: sEntry.row.key,
			secondaryLabel:
				sEntry.row.completed_display ||
				MEDIUM_DATE_FMT.format(new Date(sEntry.x)),
			secondaryIsoDate: sEntry.isoDate,
			dayGap: Math.round(Math.abs(pEntry.x - sEntry.x) / DAY_MS),
		});
	}
	return pairs;
}

export function computePearsonCorrelation(
	pairs: ReadonlyArray<{ x: number; y: number }>,
): PearsonCorrelation | null {
	const n = pairs.length;
	if (n < 2) return null;

	let sumX = 0;
	let sumY = 0;
	let minX = Infinity;
	let maxX = -Infinity;
	for (const pt of pairs) {
		sumX += pt.x;
		sumY += pt.y;
		if (pt.x < minX) minX = pt.x;
		if (pt.x > maxX) maxX = pt.x;
	}
	const meanX = sumX / n;
	const meanY = sumY / n;

	let sxx = 0;
	let syy = 0;
	let sxy = 0;
	for (const pt of pairs) {
		const dx = pt.x - meanX;
		const dy = pt.y - meanY;
		sxx += dx * dx;
		syy += dy * dy;
		sxy += dx * dy;
	}

	if (sxx <= 1e-12 || syy <= 1e-12) return null;

	const rawR = sxy / Math.sqrt(sxx * syy);
	const r = Math.max(-1, Math.min(1, rawR));
	const absR = Math.abs(r);
	const strength: PearsonCorrelation["strength"] =
		absR >= 0.7
			? "Strong"
			: absR >= 0.4
				? "Moderate"
				: absR >= 0.2
					? "Weak"
					: "Very weak";
	const direction: PearsonCorrelation["direction"] =
		absR < 0.1 ? "none" : r > 0 ? "positive" : "inverse";

	const slope = sxy / sxx;
	const intercept = meanY - slope * meanX;

	return {
		r,
		r2: r * r,
		strength,
		direction,
		slope,
		intercept,
		minX,
		maxX,
		startY: intercept + slope * minX,
		endY: intercept + slope * maxX,
		sampleCount: n,
	};
}

export function computeBooleanGroupComparison(
	pairs: ReadonlyArray<{ primaryPoint: SeriesPoint; secondaryValue: boolean }>,
): BooleanGroupComparison {
	let trueSum = 0;
	let trueCount = 0;
	let falseSum = 0;
	let falseCount = 0;

	for (const pair of pairs) {
		if (pair.secondaryValue) {
			trueSum += pair.primaryPoint.y;
			trueCount++;
		} else {
			falseSum += pair.primaryPoint.y;
			falseCount++;
		}
	}

	const trueAvg = trueCount > 0 ? trueSum / trueCount : null;
	const falseAvg = falseCount > 0 ? falseSum / falseCount : null;
	const delta =
		trueAvg !== null && falseAvg !== null ? trueAvg - falseAvg : null;
	const percentDelta =
		delta !== null && falseAvg !== null && Math.abs(falseAvg) > 1e-9
			? (delta / Math.abs(falseAvg)) * 100
			: null;

	return {
		trueCount,
		trueAvg,
		falseCount,
		falseAvg,
		delta,
		percentDelta,
		totalPairs: trueCount + falseCount,
	};
}

export function computeCategoricalGroupComparison(
	pairs: ReadonlyArray<{ primaryPoint: SeriesPoint; secondaryValue: string }>,
	options: { maxCategories?: number; isBoolean?: boolean } = {},
): CategoricalGroupComparison {
	const counts = new Map<string, number>();
	for (const pair of pairs) {
		counts.set(pair.secondaryValue, (counts.get(pair.secondaryValue) ?? 0) + 1);
	}
	if (counts.size === 0) {
		return {
			groups: [],
			highest: null,
			lowest: null,
			spread: null,
			totalPairs: 0,
		};
	}

	const { styles, resolveLabel } = assignCategoryStyles(counts, options);
	const acc = new Map<
		string,
		{ sum: number; count: number; min: number; max: number }
	>();

	for (const pair of pairs) {
		const key = resolveLabel(pair.secondaryValue);
		const val = pair.primaryPoint.y;
		let entry = acc.get(key);
		if (!entry) {
			entry = { sum: 0, count: 0, min: val, max: val };
			acc.set(key, entry);
		}
		entry.sum += val;
		entry.count++;
		if (val < entry.min) entry.min = val;
		if (val > entry.max) entry.max = val;
	}

	const groups: CategoricalGroupStat[] = [];
	for (const style of styles) {
		const entry = acc.get(style.label);
		if (!entry || entry.count === 0) continue;
		groups.push({
			label: style.label,
			count: entry.count,
			avg: entry.sum / entry.count,
			min: entry.min,
			max: entry.max,
			style,
		});
	}

	let highest: CategoricalGroupStat | null = null;
	let lowest: CategoricalGroupStat | null = null;
	for (const grp of groups) {
		if (!highest || grp.avg > highest.avg) highest = grp;
		if (!lowest || grp.avg < lowest.avg) lowest = grp;
	}
	const spread =
		highest && lowest && groups.length >= 2 ? highest.avg - lowest.avg : null;

	return {
		groups,
		highest,
		lowest,
		spread,
		totalPairs: pairs.length,
	};
}

export function computeStackedCategoryBuckets(
	rows: readonly ChartRow[],
	group: ChartGroupOption,
	bucketMode: BucketResolution = "auto",
	options: { maxCategories?: number; includeUnlabeled?: boolean } = {},
): StackedCategorySummary {
	const ordered = chronologicalRows(rows);
	const resolvedBucketMode = resolveBucketMode(ordered, bucketMode);
	const maxCategories = options.maxCategories ?? 6;
	const includeUnlabeled = Boolean(options.includeUnlabeled);

	if (ordered.length === 0) {
		return {
			resolvedBucketMode,
			buckets: [],
			categories: [],
			totalEntries: 0,
			labeledEntries: 0,
			unlabeledEntries: 0,
			peakBucket: null,
		};
	}

	const counts = new Map<string, number>();
	let labeledEntries = 0;
	let unlabeledEntries = 0;
	const rowEntries: Array<{ isoDate: string; label: string | null }> = [];

	for (const { row, isoDate } of ordered) {
		const lbl = extractGroupLabel(row, group);
		rowEntries.push({ isoDate, label: lbl });
		if (lbl !== null) {
			labeledEntries++;
			counts.set(lbl, (counts.get(lbl) ?? 0) + 1);
		} else {
			unlabeledEntries++;
		}
	}

	const { styles, styleMap, resolveLabel } = assignCategoryStyles(counts, {
		maxCategories,
		isBoolean: group.kind === "boolean",
	});

	const UNLABELED_KEY = "Unlabeled";
	const UNLABELED_STYLE: CategoryStyle = {
		label: UNLABELED_KEY,
		color: "var(--color-base-light)",
		bgColor: "var(--color-base-bg)",
		lightColor: "var(--color-base-light)",
		shape: "circle",
		isOther: true,
	};

	const categories =
		includeUnlabeled && unlabeledEntries > 0
			? [...styles, UNLABELED_STYLE]
			: styles;
	const bucketCounts = new Map<string, Map<string, number>>();
	let firstIso: string | null = null;
	let lastIso: string | null = null;

	for (const { isoDate, label } of rowEntries) {
		if (label === null && !includeUnlabeled) continue;
		if (firstIso === null) firstIso = isoDate;
		lastIso = isoDate;
		const bk =
			resolvedBucketMode === "weekly"
				? mondayIsoForDate(isoDate)
				: isoDate.slice(0, 7);
		let map = bucketCounts.get(bk);
		if (!map) {
			map = new Map();
			bucketCounts.set(bk, map);
		}
		const resolved = label !== null ? resolveLabel(label) : UNLABELED_KEY;
		map.set(resolved, (map.get(resolved) ?? 0) + 1);
	}

	if (!firstIso || !lastIso) {
		return {
			resolvedBucketMode,
			buckets: [],
			categories,
			totalEntries: ordered.length,
			labeledEntries,
			unlabeledEntries,
			peakBucket: null,
		};
	}

	const continuousKeys = enumerateBucketKeys(
		firstIso,
		lastIso,
		resolvedBucketMode,
	);
	const keys = continuousKeys ?? Array.from(bucketCounts.keys()).sort();

	let peakBucket: StackedCategoryBucket | null = null;
	const buckets: StackedCategoryBucket[] = keys.map((key) => {
		const map = bucketCounts.get(key) ?? new Map<string, number>();
		const segments: StackedCategorySegment[] = [];
		let total = 0;
		for (const style of categories) {
			const count = map.get(style.label) ?? 0;
			if (count <= 0) continue;
			total += count;
			segments.push({
				label: style.label,
				count,
				style:
					style.label === UNLABELED_KEY
						? UNLABELED_STYLE
						: (styleMap.get(style.label) ?? style),
			});
		}
		const meta =
			resolvedBucketMode === "weekly"
				? formatWeekLabel(key)
				: formatMonthLabel(key);
		const bucket: StackedCategoryBucket = {
			key,
			label: meta.shortLabel,
			dateRange: meta.dateRange,
			total,
			segments,
		};
		if (!peakBucket || bucket.total > peakBucket.total) {
			peakBucket = bucket;
		}
		return bucket;
	});

	return {
		resolvedBucketMode,
		buckets,
		categories,
		totalEntries: ordered.length,
		labeledEntries,
		unlabeledEntries,
		peakBucket,
	};
}

export interface DiscreteRawPoint<T> {
	x: number;
	value: T;
	isoDate: string;
	label: string;
	rowKey: string;
	current: boolean;
}

export function extractBooleanRawPoints(
	rows: readonly ChartRow[],
	column: ChartColumn,
): DiscreteRawPoint<boolean>[] {
	const ordered = chronologicalRows(rows);
	const points: DiscreteRawPoint<boolean>[] = [];
	for (const { row, x, isoDate } of ordered) {
		const raw = chartRawValue(row, column);
		if (typeof raw !== "boolean") continue;
		points.push({
			x,
			value: raw,
			isoDate,
			label: row.completed_display || MEDIUM_DATE_FMT.format(new Date(x)),
			rowKey: row.key,
			current: row.current,
		});
	}
	return points;
}

export function extractCategoricalRawPoints(
	rows: readonly ChartRow[],
	group: ChartGroupOption,
	maxCategories = 6,
): {
	points: Array<DiscreteRawPoint<string> & { style: CategoryStyle }>;
	categories: CategoryStyle[];
} {
	const ordered = chronologicalRows(rows);
	const counts = new Map<string, number>();
	const rawList: Array<{
		x: number;
		isoDate: string;
		row: ChartRow;
		label: string;
	}> = [];
	for (const { row, x, isoDate } of ordered) {
		const lbl = extractGroupLabel(row, group);
		if (lbl === null) continue;
		counts.set(lbl, (counts.get(lbl) ?? 0) + 1);
		rawList.push({ x, isoDate, row, label: lbl });
	}
	const { styles, styleMap, resolveLabel } = assignCategoryStyles(counts, {
		maxCategories,
		isBoolean: group.kind === "boolean",
	});
	const points: Array<DiscreteRawPoint<string> & { style: CategoryStyle }> = [];
	for (const item of rawList) {
		const resolved = resolveLabel(item.label);
		const style = styleMap.get(resolved) ?? OTHER_CATEGORY_STYLE;
		points.push({
			x: item.x,
			value: resolved,
			isoDate: item.isoDate,
			label:
				item.row.completed_display || MEDIUM_DATE_FMT.format(new Date(item.x)),
			rowKey: item.row.key,
			current: item.row.current,
			style,
		});
	}
	return { points, categories: styles };
}

export function bucketCenterMs(
	bucketKey: string,
	mode: "weekly" | "monthly",
): number {
	if (mode === "weekly") {
		return parseIsoMidnightUtcMs(bucketKey) + 3.5 * DAY_MS;
	}
	return formatMonthLabel(bucketKey).midMs;
}

export function alignNumericCadenceBuckets(
	rows: readonly ChartRow[],
	primaryCol: ChartColumn,
	primaryMode: "numeric" | "time",
	bucketMode: "weekly" | "monthly",
	reducer: RollupReducer = "average",
	lag: CompareLag = 0,
): {
	pairs: Array<{ x: number; y: number; key: string }>;
	cadence: CompletionCadenceSummary;
} {
	const cadence = computeCompletionCadence(rows, bucketMode);
	const primaryRolled = rollupSeries(
		extractNumericSeries(rows, primaryCol, primaryMode).points,
		bucketMode,
		primaryMode === "time" ? "average" : reducer,
	);
	const pByKey = new Map<string, number>();
	for (const pt of primaryRolled) {
		const key = bucketMode === "weekly" ? pt.isoDate : pt.isoDate.slice(0, 7);
		pByKey.set(key, pt.y);
	}
	const pairs: Array<{ x: number; y: number; key: string }> = [];
	for (let i = 0; i < cadence.buckets.length; i++) {
		const pBucket = cadence.buckets[i];
		const sBucket = cadence.buckets[i - lag];
		if (!pBucket || !sBucket) continue;
		const pv = pByKey.get(pBucket.key);
		if (pv === undefined) continue;
		pairs.push({ x: pv, y: sBucket.count, key: pBucket.key });
	}
	return { pairs, cadence };
}
