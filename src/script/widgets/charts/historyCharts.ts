import { SelectBox } from "../../elements/combobox/select.ts";
import { primitives } from "../../elements/primitives.ts";
import { STYLES } from "../../generated/styles.mjs";
import { createIcon } from "../../shared/icons.ts";
import {
	formatAggregationNumber,
	formatAggregationPercent,
} from "../tables/aggregationMath.ts";
import {
	type AxisTick,
	alignBooleanComparisonPairs,
	alignCategoricalComparisonPairs,
	alignNumericCadenceBuckets,
	alignNumericComparisonPairs,
	assignCategoryStyles,
	type BooleanSeriesSummary,
	type BucketResolution,
	bucketCenterMs,
	buildLagRowLinks,
	CADENCE_METRIC_ID,
	type CategoricalDistribution,
	type CategoricalViewMode,
	type CategoryStyle,
	type ChartColumn,
	type ChartGroupOption,
	type ChartMetricOption,
	type ChartRow,
	type CompareLag,
	type CompareViewMode,
	type CompletionCadenceSummary,
	computeBooleanGroupComparison,
	computeBooleanSeries,
	computeCategoricalDistribution,
	computeCategoricalGroupComparison,
	computeCompletionCadence,
	computeDateTicks,
	computeGenerationBoundaries,
	computeLinearTrendline,
	computeMovingAverage,
	computeNiceTicks,
	computeNumericStats,
	computePearsonCorrelation,
	computePhaseBands,
	computeStackedCategoryBuckets,
	computeTimeTicks,
	downsampleLTTB,
	extractBooleanRawPoints,
	extractCategoricalRawPoints,
	extractGroupLabel,
	extractNumericSeries,
	formatChartValue,
	formatSignedDelta,
	type GenerationBoundary,
	type GroupStyle,
	getChartableMetrics,
	getGroupableDimensions,
	type LinearTrendline,
	type MarkerShape,
	type PearsonCorrelation,
	type PhaseBand,
	partitionNumericSeriesByCategory,
	pickDefaultMetricId,
	type RollupMode,
	type RollupReducer,
	rollupSeries,
	type SeriesPoint,
} from "./chartMath.ts";

const SVG_NS = "http://www.w3.org/2000/svg";
const DEFAULT_WIDTH = 720;
const DESKTOP_HEIGHT = 256;
const COMPACT_HEIGHT = 216;
const MAX_LTTB_POINTS = 200;
const NONE_OPTION_VALUE = "__none__";
const DAY_MS = 86_400_000;

let gradientIdSeq = 0;

export interface HistoryChartsState {
	metricId: string | null;
	compareMetricId: string | null;
	compareView: CompareViewMode;
	compareLag: CompareLag;
	groupById: string | null;
	groupStyle: GroupStyle;
	categoricalView: CategoricalViewMode;
	goals: Record<string, number>;
	rollup: RollupMode;
	reducer: RollupReducer;
	trendline: boolean;
	ma7: boolean;
	ma30: boolean;
	bucket: BucketResolution;
}

export interface HistoryChartsWindow {
	columns: readonly ChartColumn[];
	rows: readonly ChartRow[];
	period?: string;
	activeFilters?: readonly string[];
	totalLoaded?: number;
}

export interface HistoryChartsOptions {
	host: HTMLElement;
	initialState?: Partial<HistoryChartsState>;
	onStateChange?: (state: HistoryChartsState) => void;
	onSelectRow?: (row: ChartRow) => void;
}

interface KpiItem {
	label: string;
	value: string;
	subtext?: string;
	tone?: "default" | "accent" | "page";
}

interface TooltipLine {
	label: string;
	value: string;
	swatch?: string;
}

interface TooltipContent {
	title: string;
	badge?: string;
	lines: TooltipLine[];
	hint?: string;
}

interface LegendCategoryItem {
	label: string;
	style: CategoryStyle;
	detail?: string;
	variant: "line" | "dot" | "band" | "bar";
}

function svgEl<K extends keyof SVGElementTagNameMap>(
	tag: K,
	attrs: Record<string, string | number> = {},
): SVGElementTagNameMap[K] {
	const el = document.createElementNS(SVG_NS, tag);
	for (const [key, val] of Object.entries(attrs)) {
		el.setAttribute(key, String(val));
	}
	return el;
}

function truncateText(text: string, maxChars: number): string {
	if (text.length <= maxChars) return text;
	return `${text.slice(0, Math.max(1, maxChars - 1))}…`;
}

/**
 * Expand a Y-axis domain to include a trendline without pulling a non-negative
 * data series below zero (e.g. an extrapolated OLS line on 0..4 counts).
 */
function includeTrendInYDomain(
	minY: number,
	maxY: number,
	startY: number,
	endY: number,
): [number, number] {
	const trendMin = Math.min(startY, endY);
	const trendMax = Math.max(startY, endY);
	const nextMin =
		minY >= 0
			? Math.min(minY, Math.max(0, trendMin))
			: Math.min(minY, trendMin);
	const nextMax = Math.max(maxY, trendMax);
	return [nextMin, nextMax];
}

/**
 * Clip a straight line segment (x1, y1) -> (x2, y2) to [minY, maxY] so
 * regression lines stay cleanly inside the plot's Y-axis bounds.
 */
function clipSegmentToYBounds(
	x1: number,
	y1: number,
	x2: number,
	y2: number,
	minY: number,
	maxY: number,
): { x1: number; y1: number; x2: number; y2: number } | null {
	const dy = y2 - y1;
	if (Math.abs(dy) < 1e-12) {
		if (y1 < minY || y1 > maxY) return null;
		return { x1, y1, x2, y2 };
	}
	const tA = (minY - y1) / dy;
	const tB = (maxY - y1) / dy;
	const tLow = Math.max(0, Math.min(tA, tB));
	const tHigh = Math.min(1, Math.max(tA, tB));
	if (tLow > tHigh) return null;
	const dx = x2 - x1;
	return {
		x1: x1 + tLow * dx,
		y1: y1 + tLow * dy,
		x2: x1 + tHigh * dx,
		y2: y1 + tHigh * dy,
	};
}

function buildLinePath(coords: ReadonlyArray<[number, number]>): string {
	if (coords.length === 0) return "";
	let d = "";
	for (let i = 0; i < coords.length; i++) {
		const [x, y] = coords[i] as [number, number];
		d += `${i === 0 ? "M" : "L"}${x.toFixed(1)},${y.toFixed(1)}`;
	}
	return d;
}

function buildAreaPath(
	coords: ReadonlyArray<[number, number]>,
	baselineY: number,
): string {
	if (coords.length < 2) return "";
	const first = coords[0] as [number, number];
	const last = coords[coords.length - 1] as [number, number];
	return `${buildLinePath(coords)}L${last[0].toFixed(1)},${baselineY.toFixed(1)}L${first[0].toFixed(1)},${baselineY.toFixed(1)}Z`;
}

function buildTopRoundedRectPath(
	x: number,
	y: number,
	width: number,
	height: number,
	radius: number,
): string {
	const r = Math.max(0, Math.min(radius, width / 2, height));
	const x2 = x + width;
	const y2 = y + height;
	if (r <= 0.1) {
		return `M${x.toFixed(1)},${y.toFixed(1)}H${x2.toFixed(1)}V${y2.toFixed(1)}H${x.toFixed(1)}Z`;
	}
	return `M${x.toFixed(1)},${(y + r).toFixed(1)}Q${x.toFixed(1)},${y.toFixed(1)} ${(x + r).toFixed(1)},${y.toFixed(1)}H${(x2 - r).toFixed(1)}Q${x2.toFixed(1)},${y.toFixed(1)} ${x2.toFixed(1)},${(y + r).toFixed(1)}V${y2.toFixed(1)}H${x.toFixed(1)}Z`;
}

function computeLeftMargin(labels: readonly string[], minMargin = 26): number {
	let maxChars = 0;
	for (const label of labels) {
		if (label.length > maxChars) maxChars = label.length;
	}
	return Math.max(minMargin, Math.ceil(maxChars * 6.4) + 14);
}

function createMarkerElement(
	shape: MarkerShape,
	cx: number,
	cy: number,
	r: number,
	attrs: Record<string, string | number>,
): SVGElement {
	if (shape === "square") {
		return svgEl("rect", {
			x: (cx - r).toFixed(1),
			y: (cy - r).toFixed(1),
			width: (r * 2).toFixed(1),
			height: (r * 2).toFixed(1),
			rx: "1.2",
			...attrs,
		});
	}
	if (shape === "diamond") {
		const d = r * 1.28;
		const points = [
			`${cx.toFixed(1)},${(cy - d).toFixed(1)}`,
			`${(cx + d).toFixed(1)},${cy.toFixed(1)}`,
			`${cx.toFixed(1)},${(cy + d).toFixed(1)}`,
			`${(cx - d).toFixed(1)},${cy.toFixed(1)}`,
		].join(" ");
		return svgEl("polygon", { points, ...attrs });
	}
	if (shape === "triangle") {
		const top = cy - r * 1.25;
		const bot = cy + r * 0.95;
		const half = r * 1.22;
		const points = [
			`${cx.toFixed(1)},${top.toFixed(1)}`,
			`${(cx + half).toFixed(1)},${bot.toFixed(1)}`,
			`${(cx - half).toFixed(1)},${bot.toFixed(1)}`,
		].join(" ");
		return svgEl("polygon", { points, ...attrs });
	}
	if (shape === "cross") {
		const arm = r * 1.25;
		const t = Math.max(1.2, r * 0.42);
		const pts = [
			[cx - t, cy - arm],
			[cx + t, cy - arm],
			[cx + t, cy - t],
			[cx + arm, cy - t],
			[cx + arm, cy + t],
			[cx + t, cy + t],
			[cx + t, cy + arm],
			[cx - t, cy + arm],
			[cx - t, cy + t],
			[cx - arm, cy + t],
			[cx - arm, cy - t],
			[cx - t, cy - t],
		]
			.map(([x, y]) => `${x.toFixed(1)},${y.toFixed(1)}`)
			.join(" ");
		return svgEl("polygon", { points: pts, ...attrs });
	}
	if (shape === "ring") {
		return svgEl("circle", {
			cx: cx.toFixed(1),
			cy: cy.toFixed(1),
			r: (r * 1.05).toFixed(1),
			...attrs,
			fill: "var(--color-surface)",
			"stroke-width": "2.25",
		});
	}
	return svgEl("circle", {
		cx: cx.toFixed(1),
		cy: cy.toFixed(1),
		r: r.toFixed(1),
		...attrs,
	});
}

function createLegendSwatchSpan(
	style: CategoryStyle,
	variant: "line" | "dot" | "band" | "bar",
): HTMLSpanElement {
	const el = document.createElement("span");
	el.setAttribute("aria-hidden", "true");
	if (variant === "line") {
		el.className = "inline-block w-3.5 shrink-0";
		el.style.borderTop = `2.5px solid ${style.color}`;
		return el;
	}
	if (variant === "band") {
		el.className = "inline-block h-3 w-3.5 shrink-0 rounded-xs border";
		el.style.backgroundColor = style.bgColor;
		el.style.borderColor = style.color;
		return el;
	}
	if (variant === "bar") {
		el.className = "inline-block size-2.5 shrink-0 rounded-xs";
		el.style.backgroundColor = style.color;
		return el;
	}
	// Dot / marker shape swatch using CSS so no stray <svg> nodes precede chart SVG
	el.className = "inline-block size-2.5 shrink-0";
	if (style.shape === "circle") {
		el.style.borderRadius = "9999px";
		el.style.backgroundColor = style.color;
	} else if (style.shape === "square") {
		el.style.borderRadius = "1.5px";
		el.style.backgroundColor = style.color;
	} else if (style.shape === "diamond") {
		el.style.borderRadius = "1px";
		el.style.backgroundColor = style.color;
		el.style.transform = "rotate(45deg) scale(0.82)";
	} else if (style.shape === "triangle") {
		el.style.backgroundColor = style.color;
		el.style.clipPath = "polygon(50% 6%, 98% 94%, 2% 94%)";
	} else if (style.shape === "ring") {
		el.style.borderRadius = "9999px";
		el.style.border = `2px solid ${style.color}`;
		el.style.backgroundColor = "var(--color-surface)";
	} else {
		el.style.backgroundColor = style.color;
		el.style.clipPath =
			"polygon(35% 0%, 65% 0%, 65% 35%, 100% 35%, 100% 65%, 65% 65%, 65% 100%, 35% 100%, 35% 65%, 0% 65%, 0% 35%, 35% 35%)";
	}
	return el;
}

function bindInteractivePointKeyboard(
	el: SVGElement,
	index: number,
	list: readonly SVGElement[],
	onInspect?: () => void,
) {
	el.addEventListener("keydown", (event) => {
		if (event.key === "ArrowRight" || event.key === "ArrowDown") {
			event.preventDefault();
			list[Math.min(list.length - 1, index + 1)]?.focus();
		} else if (event.key === "ArrowLeft" || event.key === "ArrowUp") {
			event.preventDefault();
			list[Math.max(0, index - 1)]?.focus();
		} else if (event.key === "Home") {
			event.preventDefault();
			list[0]?.focus();
		} else if (event.key === "End") {
			event.preventDefault();
			list[list.length - 1]?.focus();
		} else if (event.key === "Enter") {
			event.preventDefault();
			onInspect?.();
		} else if (event.key === " ") {
			event.preventDefault();
		}
	});
	el.addEventListener("keyup", (event) => {
		if (event.key === " ") {
			event.preventDefault();
			onInspect?.();
		}
	});
}

function formatCorrelationValue(corr: PearsonCorrelation | null): string {
	if (!corr) return "—";
	const abs = Math.abs(corr.r).toFixed(2);
	if (corr.r > 0.005) return `r = +${abs}`;
	if (corr.r < -0.005) return `r = −${abs}`;
	return "r = 0.00";
}

function formatCorrelationSubtext(corr: PearsonCorrelation | null): string {
	if (!corr) return "Need 2+ varying pairs";
	const dir = corr.direction === "none" ? "" : ` ${corr.direction}`;
	return `${corr.strength}${dir} · R² ${corr.r2.toFixed(2)}`;
}

export class HistoryChartsPanel {
	readonly host: HTMLElement;
	readonly _onStateChange: ((state: HistoryChartsState) => void) | null;
	readonly _onSelectRow: ((row: ChartRow) => void) | null;
	_state: HistoryChartsState;
	_window: HistoryChartsWindow;
	_metrics: ChartMetricOption[];
	_groups: ChartGroupOption[];
	_rowMap: Map<string, ChartRow>;
	_width: number;
	_resizeObserver: ResizeObserver | null;
	_resizeRaf: number | null;
	_destroyed: boolean;
	_soloCategory: string | null;
	_renderedCategoryLabels: Set<string>;
	_goalEditorOpen: boolean;
	_controlsEl: HTMLDivElement;
	_metricHostEl: HTMLDivElement;
	_modeControlsEl: HTMLDivElement;
	_metricSelectBox: SelectBox | null;
	_compareSelectBox: SelectBox | null;
	_groupSelectBox: SelectBox | null;
	_pickersSignature: string;
	_kpiEl: HTMLDivElement;
	_stageEl: HTMLDivElement;
	_svgHostEl: HTMLDivElement;
	_tooltipEl: HTMLDivElement;
	_legendEl: HTMLDivElement;
	_liveEl: HTMLDivElement;
	_gradientId: string;

	constructor(options: HistoryChartsOptions) {
		this.host = options.host;
		this._onStateChange = options.onStateChange ?? null;
		this._onSelectRow = options.onSelectRow ?? null;
		const initialGoals: Record<string, number> = {};
		if (options.initialState?.goals) {
			for (const [key, value] of Object.entries(options.initialState.goals)) {
				if (typeof value === "number" && Number.isFinite(value)) {
					initialGoals[key] = value;
				}
			}
		}
		this._state = {
			metricId: options.initialState?.metricId ?? null,
			compareMetricId: options.initialState?.compareMetricId ?? null,
			compareView: options.initialState?.compareView ?? "stacked",
			compareLag: options.initialState?.compareLag ?? 0,
			groupById: options.initialState?.groupById ?? null,
			groupStyle: options.initialState?.groupStyle ?? "bands",
			categoricalView: options.initialState?.categoricalView ?? "total",
			goals: initialGoals,
			rollup: options.initialState?.rollup ?? "raw",
			reducer: options.initialState?.reducer ?? "average",
			trendline: options.initialState?.trendline ?? true,
			ma7: options.initialState?.ma7 ?? false,
			ma30: options.initialState?.ma30 ?? false,
			bucket: options.initialState?.bucket ?? "auto",
		};
		this._window = { columns: [], rows: [] };
		this._metrics = [];
		this._groups = [];
		this._rowMap = new Map();
		this._width = DEFAULT_WIDTH;
		this._resizeObserver = null;
		this._resizeRaf = null;
		this._destroyed = false;
		this._soloCategory = null;
		this._renderedCategoryLabels = new Set();
		this._goalEditorOpen = false;
		this._gradientId = `lp-history-chart-area-${++gradientIdSeq}`;

		this._controlsEl = document.createElement("div");
		this._controlsEl.dataset.role = "chart-controls";
		this._controlsEl.className = "flex flex-col gap-3";

		this._metricHostEl = document.createElement("div");
		this._metricHostEl.dataset.role = "chart-pickers";
		this._metricHostEl.className =
			"flex flex-wrap items-end gap-x-3.5 gap-y-2.5";

		this._modeControlsEl = document.createElement("div");
		this._modeControlsEl.dataset.role = "chart-mode-controls";
		this._modeControlsEl.className = "flex flex-wrap items-center gap-2";

		this._controlsEl.append(this._metricHostEl, this._modeControlsEl);
		this._metricSelectBox = null;
		this._compareSelectBox = null;
		this._groupSelectBox = null;
		this._pickersSignature = "";

		this._kpiEl = document.createElement("div");
		this._kpiEl.dataset.role = "chart-kpis";
		this._kpiEl.className = "mt-4 grid grid-cols-2 gap-2 sm:grid-cols-4";

		this._stageEl = document.createElement("div");
		this._stageEl.dataset.role = "chart-stage";
		this._stageEl.className = "relative mt-4 w-full";

		this._svgHostEl = document.createElement("div");
		this._svgHostEl.dataset.role = "chart-svg-host";
		this._svgHostEl.className = "w-full";

		this._tooltipEl = document.createElement("div");
		this._tooltipEl.dataset.role = "chart-tooltip";
		this._tooltipEl.dataset.visible = "false";
		this._tooltipEl.className = STYLES.table.history.chartTooltip;

		this._stageEl.append(this._svgHostEl, this._tooltipEl);

		this._legendEl = document.createElement("div");
		this._legendEl.dataset.role = "chart-legend";
		this._legendEl.className =
			"mt-2 flex flex-wrap items-center justify-between gap-2 text-xs text-base-medium";

		this._liveEl = document.createElement("div");
		this._liveEl.dataset.role = "chart-live-region";
		this._liveEl.className = "sr-only";
		this._liveEl.setAttribute("aria-live", "polite");

		this.host.replaceChildren(
			this._controlsEl,
			this._kpiEl,
			this._stageEl,
			this._legendEl,
			this._liveEl,
		);

		this._bindResize();
	}

	get state(): HistoryChartsState {
		return {
			...this._state,
			goals: { ...this._state.goals },
		};
	}

	_bindResize() {
		const measure = () => {
			if (this._destroyed) return;
			const rect = this._stageEl.getBoundingClientRect?.();
			const measured = rect && rect.width >= 200 ? Math.round(rect.width) : 0;
			if (measured > 0 && Math.abs(measured - this._width) >= 8) {
				this._width = measured;
				this._renderVisualization();
			}
		};

		if (typeof ResizeObserver === "function") {
			this._resizeObserver = new ResizeObserver(() => {
				if (this._destroyed) return;
				if (this._resizeRaf !== null) cancelAnimationFrame(this._resizeRaf);
				if (typeof requestAnimationFrame === "function") {
					this._resizeRaf = requestAnimationFrame(() => {
						this._resizeRaf = null;
						measure();
					});
				} else {
					measure();
				}
			});
			this._resizeObserver.observe(this._stageEl);
		}
	}

	update(window: HistoryChartsWindow) {
		if (this._destroyed) return;
		this._window = window;
		this._rowMap = new Map(window.rows.map((row) => [row.key, row]));
		this._metrics = getChartableMetrics(window.columns, window.rows);
		this._groups = getGroupableDimensions(window.columns, window.rows);

		let resetSolo = false;
		const hasSelected =
			this._state.metricId !== null &&
			this._metrics.some((metric) => metric.id === this._state.metricId);
		if (!hasSelected) {
			this._state.metricId = pickDefaultMetricId(this._metrics, window.rows);
			resetSolo = true;
		}
		if (
			this._state.compareMetricId !== null &&
			(this._state.compareMetricId === this._state.metricId ||
				!this._metrics.some(
					(metric) => metric.id === this._state.compareMetricId,
				))
		) {
			this._state.compareMetricId = null;
			resetSolo = true;
		}
		if (
			this._state.groupById !== null &&
			!this._groups.some((grp) => grp.id === this._state.groupById)
		) {
			this._state.groupById = null;
			resetSolo = true;
		}
		if (resetSolo) {
			this._soloCategory = null;
		}

		const rect = this._stageEl.getBoundingClientRect?.();
		if (rect && rect.width >= 200) {
			this._width = Math.round(rect.width);
		}

		this._renderControls();
		this._renderVisualization();
		if (
			this._soloCategory !== null &&
			!this._renderedCategoryLabels.has(this._soloCategory)
		) {
			this._soloCategory = null;
			this._renderVisualization();
		}
	}

	setState(patch: Partial<HistoryChartsState>) {
		if (this._destroyed) return;
		const metricChanged =
			patch.metricId !== undefined && patch.metricId !== this._state.metricId;
		const compareChanged =
			patch.compareMetricId !== undefined &&
			patch.compareMetricId !== this._state.compareMetricId;
		const groupChanged =
			patch.groupById !== undefined &&
			patch.groupById !== this._state.groupById;
		const catViewChanged =
			patch.categoricalView !== undefined &&
			patch.categoricalView !== this._state.categoricalView;

		const nextState: HistoryChartsState = {
			...this._state,
			...patch,
			goals: patch.goals ? { ...patch.goals } : { ...this._state.goals },
		};
		if (
			nextState.compareMetricId !== null &&
			nextState.compareMetricId === nextState.metricId
		) {
			nextState.compareMetricId = null;
		}
		if (metricChanged || compareChanged || groupChanged || catViewChanged) {
			this._soloCategory = null;
		}
		if (metricChanged) {
			this._goalEditorOpen = false;
		}
		this._state = nextState;
		this._onStateChange?.(this.state);
		this._renderControls();
		this._renderVisualization();
	}

	_activeMetric(): ChartMetricOption {
		const found = this._metrics.find((m) => m.id === this._state.metricId);
		return (
			found ??
			this._metrics[0] ?? {
				id: CADENCE_METRIC_ID,
				title: "Completion cadence",
				mode: "cadence",
				column: null,
			}
		);
	}

	_activeCompareMetric(primary: ChartMetricOption): ChartMetricOption | null {
		if (primary.mode !== "numeric" && primary.mode !== "time") return null;
		if (!this._state.compareMetricId) return null;
		if (this._state.compareMetricId === primary.id) return null;
		return (
			this._metrics.find((m) => m.id === this._state.compareMetricId) ?? null
		);
	}

	_activeGroupDimension(primary: ChartMetricOption): ChartGroupOption | null {
		if (
			primary.mode !== "numeric" &&
			primary.mode !== "time" &&
			primary.mode !== "cadence"
		) {
			return null;
		}
		if (!this._state.groupById) return null;
		return this._groups.find((g) => g.id === this._state.groupById) ?? null;
	}

	_goalForMetric(metricId: string): number | null {
		const val = this._state.goals[metricId];
		return typeof val === "number" && Number.isFinite(val) ? val : null;
	}

	_setGoalForMetric(metricId: string, value: number | null) {
		const nextGoals = { ...this._state.goals };
		if (value === null || !Number.isFinite(value)) {
			delete nextGoals[metricId];
		} else {
			nextGoals[metricId] = value;
		}
		this._goalEditorOpen = false;
		this.setState({ goals: nextGoals });
	}

	_destroyPickerSelectBoxes() {
		this._metricSelectBox?.destroy();
		this._metricSelectBox = null;
		this._compareSelectBox?.destroy();
		this._compareSelectBox = null;
		this._groupSelectBox?.destroy();
		this._groupSelectBox = null;
	}

	_buildPickerCombobox(config: {
		label: string;
		name: string;
		selectRole: string;
		wrapRole: string;
		ariaLabel: string;
		widthClass: string;
		options: ReadonlyArray<{ value: string; label: string }>;
		activeValue: string;
		onChange: (value: string) => void;
	}): { group: HTMLDivElement; combobox: SelectBox } {
		const group = document.createElement("div");
		group.className = "flex flex-col items-start gap-1";

		const labelText = document.createElement("span");
		labelText.className =
			"text-[11px] font-semibold uppercase tracking-wide text-base-medium leading-none";
		labelText.textContent = config.label;

		const selectWrap = primitives.select({
			options: config.options.map((opt) => ({
				value: opt.value,
				label: opt.label,
				selected: opt.value === config.activeValue,
			})),
			name: config.name,
			kind: "task",
			styles: {
				select: `${STYLES.select.default} !h-8 !py-1 cursor-pointer text-xs font-semibold sm:text-xs`,
			},
			data: {
				role: config.selectRole,
				placeholder: "Select…",
				preload: JSON.stringify([{ id: config.activeValue }]),
			},
		});
		selectWrap.dataset.role = config.wrapRole;
		selectWrap.classList.add(
			"!h-8",
			"max-w-full",
			...config.widthClass.split(" "),
		);

		const combobox = new SelectBox(selectWrap);
		combobox.clearable = false;
		combobox.matchReferenceWidth = true;
		combobox.init();
		combobox.element.setAttribute("aria-label", config.ariaLabel);
		combobox.select.addEventListener("change", () => {
			const nextValue =
				combobox.select.value || Array.from(combobox.values)[0] || "";
			if (nextValue) {
				config.onChange(nextValue);
			}
		});

		group.append(labelText, selectWrap);
		return { group, combobox };
	}

	_renderPickers(
		metric: ChartMetricOption,
		compare: ChartMetricOption | null,
		group: ChartGroupOption | null,
	) {
		const isNumericOrTime = metric.mode === "numeric" || metric.mode === "time";
		const compareOptions = isNumericOrTime
			? this._metrics.filter((m) => m.id !== metric.id)
			: [];
		const showCompare = isNumericOrTime && compareOptions.length > 0;
		const showGroup =
			(isNumericOrTime || metric.mode === "cadence") && this._groups.length > 0;

		const signature = [
			`m:${metric.id}:${this._metrics.map((m) => `${m.id}=${m.title}`).join(",")}`,
			`c:${showCompare ? (compare?.id ?? NONE_OPTION_VALUE) : "off"}:${compareOptions.map((m) => m.id).join(",")}`,
			`g:${showGroup ? (group?.id ?? NONE_OPTION_VALUE) : "off"}:${this._groups.map((g) => `${g.id}=${g.title}`).join(",")}`,
		].join("|");

		if (signature === this._pickersSignature && this._metricSelectBox) {
			return;
		}

		this._destroyPickerSelectBoxes();
		this._pickersSignature = signature;
		this._metricHostEl.replaceChildren();

		const primaryPicker = this._buildPickerCombobox({
			label: "Chart",
			name: "chart-metric",
			selectRole: "chart-metric",
			wrapRole: "chart-metric-combobox",
			ariaLabel: "Chart metric",
			widthClass: "w-44 sm:w-52",
			options: this._metrics.map((opt) => ({
				value: opt.id,
				label: opt.title,
			})),
			activeValue: metric.id,
			onChange: (nextValue) => {
				if (nextValue !== this._state.metricId) {
					this.setState({ metricId: nextValue });
				}
			},
		});
		this._metricSelectBox = primaryPicker.combobox;
		this._metricHostEl.appendChild(primaryPicker.group);

		if (showCompare) {
			const comparePicker = this._buildPickerCombobox({
				label: "Compare",
				name: "chart-compare",
				selectRole: "chart-compare",
				wrapRole: "chart-compare-combobox",
				ariaLabel: "Compare metric",
				widthClass: "w-40 sm:w-44",
				options: [
					{ value: NONE_OPTION_VALUE, label: "None" },
					...compareOptions.map((opt) => ({
						value: opt.id,
						label: opt.title,
					})),
				],
				activeValue: compare?.id ?? NONE_OPTION_VALUE,
				onChange: (nextValue) => {
					const resolved = nextValue === NONE_OPTION_VALUE ? null : nextValue;
					if (resolved !== this._state.compareMetricId) {
						this.setState({ compareMetricId: resolved });
					}
				},
			});
			this._compareSelectBox = comparePicker.combobox;
			this._metricHostEl.appendChild(comparePicker.group);
		}

		if (showGroup) {
			const groupPicker = this._buildPickerCombobox({
				label: "Shade by",
				name: "chart-group",
				selectRole: "chart-group",
				wrapRole: "chart-group-combobox",
				ariaLabel: "Shade by field",
				widthClass: "w-36 sm:w-44",
				options: [
					{ value: NONE_OPTION_VALUE, label: "None" },
					...this._groups.map((opt) => ({
						value: opt.id,
						label: opt.title,
					})),
				],
				activeValue: group?.id ?? NONE_OPTION_VALUE,
				onChange: (nextValue) => {
					const resolved = nextValue === NONE_OPTION_VALUE ? null : nextValue;
					if (resolved !== this._state.groupById) {
						this.setState({ groupById: resolved });
					}
				},
			});
			this._groupSelectBox = groupPicker.combobox;
			this._metricHostEl.appendChild(groupPicker.group);
		}
	}

	_lagUnit(compare?: ChartMetricOption | null): string {
		if (
			compare &&
			(compare.mode === "boolean" || compare.mode === "categorical")
		) {
			return "entry";
		}
		if (compare?.mode === "cadence") {
			return this._state.rollup === "monthly" ? "month" : "week";
		}
		if (this._state.rollup === "weekly") return "week";
		if (this._state.rollup === "monthly") return "month";
		return "entry";
	}

	_lagSummaryText(
		primaryTitle: string,
		compareTitle: string,
		lag: CompareLag,
		compare?: ChartMetricOption | null,
	): string {
		const unit = this._lagUnit(compare);
		if (lag === 1) return `Prev ${compareTitle} → ${primaryTitle}`;
		if (lag === -1) return `${primaryTitle} → next ${compareTitle}`;
		return `Same ${unit}`;
	}

	_renderControls() {
		const metric = this._activeMetric();
		const compare = this._activeCompareMetric(metric);
		const group = this._activeGroupDimension(metric);
		this._renderPickers(metric, compare, group);
		this._modeControlsEl.replaceChildren();

		const bar = this._modeControlsEl;

		if (metric.mode === "numeric" || metric.mode === "time") {
			const isScatter =
				compare !== null &&
				(compare.mode === "numeric" || compare.mode === "time") &&
				this._state.compareView === "scatter";

			if (compare !== null) {
				if (compare.mode === "numeric" || compare.mode === "time") {
					bar.appendChild(
						this._createSegmentedGroup<CompareViewMode>(
							"Comparison view",
							"chart-compare-view",
							[
								{ value: "stacked", label: "Stacked" },
								{ value: "scatter", label: "Scatter" },
							],
							this._state.compareView,
							(value) => this.setState({ compareView: value }),
						),
					);
				}

				const unit = this._lagUnit(compare);
				const lagOptions: Array<{
					value: string;
					label: string;
					title: string;
					ariaLabel: string;
				}> = [
					{
						value: "1",
						label: "B leads",
						title: `Pair previous ${compare.title} ${unit} with each ${metric.title}`,
						ariaLabel: `${compare.title} leads by 1 ${unit}`,
					},
					{
						value: "0",
						label: "Same",
						title: `Pair ${metric.title} and ${compare.title} from the same ${unit}`,
						ariaLabel: `Same ${unit}`,
					},
					{
						value: "-1",
						label: "A leads",
						title: `Pair each ${metric.title} with the next ${compare.title} ${unit}`,
						ariaLabel: `${metric.title} leads by 1 ${unit}`,
					},
				];
				bar.appendChild(
					this._createSegmentedGroup<string>(
						"Entry alignment",
						"chart-lag",
						lagOptions,
						String(this._state.compareLag),
						(value) => {
							const parsed = Number(value);
							const nextLag: CompareLag =
								parsed === 1 ? 1 : parsed === -1 ? -1 : 0;
							this.setState({ compareLag: nextLag });
						},
					),
				);
			} else if (group !== null) {
				const styleOptions: Array<{ value: GroupStyle; label: string }> =
					this._state.rollup === "raw"
						? [
								{ value: "bands", label: "Bands" },
								{ value: "points", label: "Points" },
								{ value: "lines", label: "Lines" },
							]
						: [
								{ value: "bands", label: "Bands" },
								{ value: "lines", label: "Lines" },
							];
				const effectiveStyle: GroupStyle =
					this._state.rollup !== "raw" && this._state.groupStyle === "points"
						? "bands"
						: this._state.groupStyle;
				bar.appendChild(
					this._createSegmentedGroup<GroupStyle>(
						"Shading style",
						"chart-group-style",
						styleOptions,
						effectiveStyle,
						(value) => this.setState({ groupStyle: value }),
					),
				);
			}

			// Rollup grouping
			if (compare?.mode === "cadence") {
				const cadenceRollup: "weekly" | "monthly" =
					this._state.rollup === "monthly" ? "monthly" : "weekly";
				bar.appendChild(
					this._createSegmentedGroup<"weekly" | "monthly">(
						"Grouping",
						"chart-rollup",
						[
							{ value: "weekly", label: "Weekly" },
							{ value: "monthly", label: "Monthly" },
						],
						cadenceRollup,
						(value) => this.setState({ rollup: value }),
					),
				);
			} else {
				bar.appendChild(
					this._createSegmentedGroup<RollupMode>(
						"Grouping",
						"chart-rollup",
						[
							{ value: "raw", label: "Raw" },
							{ value: "weekly", label: "Weekly" },
							{ value: "monthly", label: "Monthly" },
						],
						this._state.rollup,
						(value) => this.setState({ rollup: value }),
					),
				);
			}

			const hasNumericForSum =
				metric.mode === "numeric" || compare?.mode === "numeric";
			const effectiveRollupIsBucketed =
				this._state.rollup !== "raw" || compare?.mode === "cadence";
			if (hasNumericForSum && effectiveRollupIsBucketed) {
				bar.appendChild(
					this._createSegmentedGroup<RollupReducer>(
						"Aggregation",
						"chart-reducer",
						[
							{ value: "average", label: "Avg" },
							{ value: "sum", label: "Sum" },
						],
						this._state.reducer,
						(value) => this.setState({ reducer: value }),
					),
				);
			}

			const chips = document.createElement("div");
			chips.className = "flex flex-wrap items-center gap-1.5";
			chips.dataset.role = "chart-overlays";

			chips.appendChild(
				this._createOverlayChip(
					"trendline",
					isScatter ? "Best fit" : "Trendline",
					this._state.trendline,
					"var(--color-page-default)",
					true,
					() => this.setState({ trendline: !this._state.trendline }),
				),
			);

			const isSplitLines =
				compare === null &&
				group !== null &&
				this._state.groupStyle === "lines";
			if (
				!isScatter &&
				!isSplitLines &&
				this._state.rollup === "raw" &&
				compare?.mode !== "cadence"
			) {
				chips.appendChild(
					this._createOverlayChip(
						"ma7",
						"7d avg",
						this._state.ma7,
						"var(--color-project-default)",
						false,
						() => this.setState({ ma7: !this._state.ma7 }),
					),
				);
				chips.appendChild(
					this._createOverlayChip(
						"ma30",
						"30d avg",
						this._state.ma30,
						"var(--color-category-default)",
						false,
						() => this.setState({ ma30: !this._state.ma30 }),
					),
				);
			}

			if (!isScatter && metric.mode === "numeric") {
				chips.appendChild(this._createGoalControls(metric));
			}

			bar.appendChild(chips);
		} else if (metric.mode === "categorical") {
			bar.appendChild(
				this._createSegmentedGroup<CategoricalViewMode>(
					"Distribution view",
					"chart-categorical-view",
					[
						{ value: "total", label: "Total" },
						{ value: "weekly", label: "Weekly" },
						{ value: "monthly", label: "Monthly" },
					],
					this._state.categoricalView,
					(value) => this.setState({ categoricalView: value }),
				),
			);
		} else if (metric.mode === "boolean" || metric.mode === "cadence") {
			bar.appendChild(
				this._createSegmentedGroup<BucketResolution>(
					"Bucket size",
					"chart-bucket",
					[
						{ value: "auto", label: "Auto" },
						{ value: "weekly", label: "Weekly" },
						{ value: "monthly", label: "Monthly" },
					],
					this._state.bucket,
					(value) => this.setState({ bucket: value }),
				),
			);
		}
	}

	_createGoalControls(metric: ChartMetricOption): HTMLDivElement {
		const wrap = document.createElement("div");
		wrap.className = "inline-flex items-center gap-1";
		wrap.dataset.role = "chart-goal-wrap";

		const currentGoal = this._goalForMetric(metric.id);
		const toggleBtn = document.createElement("button");
		toggleBtn.type = "button";
		toggleBtn.dataset.role = "chart-goal-toggle";
		toggleBtn.dataset.active = currentGoal !== null ? "true" : "false";
		toggleBtn.setAttribute(
			"aria-expanded",
			this._goalEditorOpen ? "true" : "false",
		);
		toggleBtn.className = STYLES.table.history.chartChip;

		const swatch = document.createElement("span");
		swatch.setAttribute("aria-hidden", "true");
		swatch.className = "inline-block w-3.5 shrink-0";
		swatch.style.borderTop = "2px dashed var(--color-project-default)";

		const label = document.createElement("span");
		label.textContent =
			currentGoal !== null
				? `Goal: ${formatAggregationNumber(currentGoal)}`
				: "Goal";
		toggleBtn.append(swatch, label);
		toggleBtn.addEventListener("click", () => {
			this._goalEditorOpen = !this._goalEditorOpen;
			this._renderControls();
			if (this._goalEditorOpen) {
				const input = this._modeControlsEl.querySelector<HTMLInputElement>(
					"input[data-role='chart-goal-input']",
				);
				input?.focus();
				input?.select();
			}
		});
		wrap.appendChild(toggleBtn);

		if (this._goalEditorOpen) {
			const editor = document.createElement("div");
			editor.dataset.role = "chart-goal-editor";
			editor.className =
				"inline-flex h-8 items-center gap-1 rounded-md border border-base-light/80 bg-surface px-1.5";

			const input = document.createElement("input");
			input.type = "number";
			input.step = "any";
			input.dataset.role = "chart-goal-input";
			input.setAttribute("aria-label", `Goal value for ${metric.title}`);
			input.placeholder = "Target…";
			input.value = currentGoal !== null ? String(currentGoal) : "";
			input.className =
				"h-6 w-20 bg-transparent px-1 text-xs tabular-nums text-base-dark outline-none";

			const commit = () => {
				const raw = input.value.trim();
				if (!raw) {
					this._setGoalForMetric(metric.id, null);
					return;
				}
				const parsed = Number(raw);
				if (Number.isFinite(parsed)) {
					this._setGoalForMetric(metric.id, parsed);
				}
			};

			input.addEventListener("keydown", (event) => {
				if (event.key === "Enter") {
					event.preventDefault();
					commit();
				} else if (event.key === "Escape") {
					event.preventDefault();
					this._goalEditorOpen = false;
					this._renderControls();
					this._modeControlsEl
						.querySelector<HTMLButtonElement>(
							"button[data-role='chart-goal-toggle']",
						)
						?.focus();
				}
			});

			const setBtn = document.createElement("button");
			setBtn.type = "button";
			setBtn.dataset.role = "chart-goal-apply";
			setBtn.className =
				"inline-flex h-6 min-w-6 cursor-pointer items-center justify-center rounded px-1.5 text-xs font-semibold text-task-dark hover:bg-task-bg";
			setBtn.textContent = "Set";
			setBtn.addEventListener("click", commit);

			editor.append(input, setBtn);

			if (currentGoal !== null) {
				const clearBtn = document.createElement("button");
				clearBtn.type = "button";
				clearBtn.dataset.role = "chart-goal-clear";
				clearBtn.setAttribute("aria-label", `Clear goal for ${metric.title}`);
				clearBtn.className =
					"inline-flex h-6 min-w-6 cursor-pointer items-center justify-center rounded px-1 text-xs font-medium text-base-medium hover:bg-base-bg hover:text-base-dark";
				clearBtn.textContent = "×";
				clearBtn.addEventListener("click", () => {
					this._setGoalForMetric(metric.id, null);
				});
				editor.appendChild(clearBtn);
			}

			wrap.appendChild(editor);
		}

		return wrap;
	}

	_createSegmentedGroup<T extends string>(
		ariaLabel: string,
		role: string,
		options: ReadonlyArray<{
			value: T;
			label: string;
			title?: string;
			ariaLabel?: string;
		}>,
		activeValue: T,
		onSelect: (value: T) => void,
	): HTMLDivElement {
		const group = document.createElement("div");
		group.setAttribute("role", "group");
		group.setAttribute("aria-label", ariaLabel);
		group.dataset.role = role;
		group.className =
			"inline-flex h-8 items-center gap-0.5 rounded-md border border-base-light/70 bg-base-bg/70 p-0.5";

		for (const opt of options) {
			const btn = document.createElement("button");
			btn.type = "button";
			btn.dataset.role = `${role}-option`;
			btn.dataset.value = opt.value;
			const active = opt.value === activeValue;
			btn.dataset.active = active ? "true" : "false";
			btn.setAttribute("aria-pressed", active ? "true" : "false");
			if (opt.title) btn.title = opt.title;
			if (opt.ariaLabel) btn.setAttribute("aria-label", opt.ariaLabel);
			btn.className = `${STYLES.table.history.periodButton} !h-7 px-2`;
			btn.textContent = opt.label;
			btn.addEventListener("click", () => onSelect(opt.value));
			group.appendChild(btn);
		}
		return group;
	}

	_createOverlayChip(
		key: string,
		label: string,
		active: boolean,
		swatchColor: string,
		dashed: boolean,
		onToggle: () => void,
	): HTMLButtonElement {
		const btn = document.createElement("button");
		btn.type = "button";
		btn.dataset.role = "chart-overlay-toggle";
		btn.dataset.overlay = key;
		btn.dataset.active = active ? "true" : "false";
		btn.setAttribute("aria-pressed", active ? "true" : "false");
		btn.className = STYLES.table.history.chartChip;

		const swatch = document.createElement("span");
		swatch.setAttribute("aria-hidden", "true");
		swatch.className = "inline-block w-3.5 shrink-0";
		swatch.style.borderTop = dashed
			? `2px dashed ${swatchColor}`
			: `2px solid ${swatchColor}`;

		const text = document.createElement("span");
		text.textContent = label;
		btn.append(swatch, text);
		btn.addEventListener("click", onToggle);
		return btn;
	}

	_renderKpis(items: readonly KpiItem[]) {
		this._kpiEl.replaceChildren();
		if (items.length === 0) {
			this._kpiEl.hidden = true;
			return;
		}
		this._kpiEl.hidden = false;
		for (const item of items) {
			const card = document.createElement("div");
			card.dataset.role = "chart-kpi";
			card.className =
				"rounded-md border border-base-light/50 bg-base-bg/60 px-3 py-2";
			const label = document.createElement("div");
			label.className =
				"truncate text-[11px] font-semibold uppercase tracking-wide text-base-medium";
			label.textContent = item.label;
			label.title = item.label;

			const value = document.createElement("div");
			const toneClass =
				item.tone === "accent"
					? "text-task-dark"
					: item.tone === "page"
						? "text-page-dark"
						: "text-base-dark";
			value.className = `mt-0.5 truncate text-base font-bold tabular-nums ${toneClass}`;
			value.textContent = item.value;
			value.title = item.value;

			card.append(label, value);
			if (item.subtext) {
				const sub = document.createElement("div");
				sub.className = "mt-0.5 truncate text-[11px] text-base-medium";
				sub.textContent = item.subtext;
				sub.title = item.subtext;
				card.appendChild(sub);
			}
			this._kpiEl.appendChild(card);
		}
	}

	_hideTooltip() {
		this._tooltipEl.dataset.visible = "false";
		this._tooltipEl.replaceChildren();
	}

	_showTooltip(
		content: TooltipContent,
		anchorX: number,
		anchorY: number,
		svgWidth: number,
		svgHeight: number,
	) {
		this._tooltipEl.replaceChildren();

		const header = document.createElement("div");
		header.className =
			"flex items-center justify-between gap-2 font-semibold text-base-dark";
		const title = document.createElement("span");
		title.textContent = content.title;
		header.appendChild(title);
		if (content.badge) {
			const badge = document.createElement("span");
			badge.className = STYLES.table.history.currentBadge;
			badge.textContent = content.badge;
			header.appendChild(badge);
		}
		this._tooltipEl.appendChild(header);

		const list = document.createElement("div");
		list.className = "mt-1 flex flex-col gap-0.5";
		for (const line of content.lines) {
			const row = document.createElement("div");
			row.className = "flex items-center justify-between gap-3";
			const left = document.createElement("span");
			left.className = "inline-flex items-center gap-1.5 text-base-medium";
			if (line.swatch) {
				const dot = document.createElement("span");
				dot.className = "inline-block size-2 shrink-0 rounded-full";
				dot.style.backgroundColor = line.swatch;
				left.appendChild(dot);
			}
			const lbl = document.createElement("span");
			lbl.textContent = line.label;
			left.appendChild(lbl);

			const val = document.createElement("span");
			val.className = "font-semibold tabular-nums text-base-dark";
			val.textContent = line.value;
			row.append(left, val);
			list.appendChild(row);
		}
		this._tooltipEl.appendChild(list);

		if (content.hint) {
			const hint = document.createElement("div");
			hint.className =
				"mt-1 border-t border-base-light/50 pt-1 text-[11px] text-base-medium";
			hint.textContent = content.hint;
			this._tooltipEl.appendChild(hint);
		}

		this._tooltipEl.dataset.visible = "true";

		const stageWidth = this._stageEl.clientWidth || svgWidth;
		const stageHeight = this._stageEl.clientHeight || svgHeight;
		const tipWidth = this._tooltipEl.offsetWidth || 180;
		const tipHeight = this._tooltipEl.offsetHeight || 76;

		const scaledX = svgWidth > 0 ? (anchorX / svgWidth) * stageWidth : anchorX;
		const scaledY =
			svgHeight > 0 ? (anchorY / svgHeight) * stageHeight : anchorY;

		const placeLeft = scaledX > stageWidth * 0.6;
		const rawLeft = placeLeft ? scaledX - tipWidth - 12 : scaledX + 12;
		const left = Math.max(6, Math.min(stageWidth - tipWidth - 6, rawLeft));
		const top = Math.max(
			6,
			Math.min(stageHeight - tipHeight - 6, scaledY - tipHeight / 2),
		);

		this._tooltipEl.style.left = `${Math.round(left)}px`;
		this._tooltipEl.style.top = `${Math.round(top)}px`;
	}

	_announce(message: string) {
		this._liveEl.textContent = message;
	}

	_renderEmpty(message: string) {
		this._hideTooltip();
		this._renderKpis([]);
		this._legendEl.replaceChildren();
		this._appendLegendRight();
		const empty = document.createElement("div");
		empty.dataset.role = "chart-empty";
		empty.className =
			"flex min-h-36 items-center justify-center rounded-md border border-dashed border-base-light/70 bg-base-bg/40 px-4 py-8 text-center text-sm italic text-base-medium";
		empty.textContent = message;
		this._svgHostEl.replaceChildren(empty);
	}

	_appendLegendRight(notes: readonly string[] = []) {
		const activeFilters = this._window.activeFilters ?? [];
		const hasNotes = notes.length > 0;
		const hasFilters = activeFilters.length > 0;
		if (!hasNotes && !hasFilters) return;

		const right = document.createElement("div");
		right.className =
			"ml-auto flex flex-wrap items-center justify-end gap-2 text-[11px] text-base-medium";

		if (hasNotes) {
			const noteEl = document.createElement("span");
			noteEl.dataset.role = "chart-meta-note";
			noteEl.textContent = notes.join(" · ");
			right.appendChild(noteEl);
		}

		if (hasFilters) {
			const badge = document.createElement("span");
			badge.dataset.role = "chart-active-filters";
			badge.className =
				"inline-flex items-center gap-1 rounded-md border border-task-light/80 bg-task-bg/70 px-2 py-0.5 text-[11px] font-medium text-task-dark";
			badge.appendChild(createIcon("filter.active", "icon-xs"));
			const countNote =
				typeof this._window.totalLoaded === "number" &&
				this._window.totalLoaded !== this._window.rows.length
					? ` · ${this._window.rows.length.toLocaleString("en-US")} of ${this._window.totalLoaded.toLocaleString("en-US")}`
					: "";
			const text = document.createElement("span");
			text.textContent = `Filtered: ${activeFilters.join(", ")}${countNote}`;
			badge.appendChild(text);
			right.appendChild(badge);
		}

		this._legendEl.appendChild(right);
	}

	_toggleSoloCategory(label: string) {
		this._soloCategory = this._soloCategory === label ? null : label;
		this._renderVisualization();
	}

	_appendInteractiveCategoryButtons(
		container: HTMLElement,
		items: readonly LegendCategoryItem[],
	) {
		for (const item of items) {
			this._renderedCategoryLabels.add(item.label);
			const isSolo = this._soloCategory === item.label;
			const isDimmed = this._soloCategory !== null && !isSolo;
			const btn = document.createElement("button");
			btn.type = "button";
			btn.dataset.role = "chart-legend-toggle";
			btn.dataset.category = item.label;
			btn.dataset.active = isSolo ? "true" : "false";
			btn.setAttribute("aria-pressed", isSolo ? "true" : "false");
			btn.title = isSolo ? `Show all categories` : `Isolate ${item.label}`;
			btn.className = `inline-flex min-h-7 cursor-pointer items-center gap-1.5 rounded-md border px-2 py-0.5 text-xs transition-opacity focus-visible:outline-2 focus-visible:outline-offset-1 focus-visible:outline-task-default ${
				isSolo
					? "border-task-light bg-task-bg/75 font-semibold text-base-dark"
					: "border-transparent bg-base-bg/60 text-base-dark hover:border-base-light/70"
			} ${isDimmed ? "opacity-45 hover:opacity-80" : ""}`;

			btn.appendChild(createLegendSwatchSpan(item.style, item.variant));

			const name = document.createElement("span");
			name.textContent = item.label;
			btn.appendChild(name);

			if (item.detail) {
				const detail = document.createElement("span");
				detail.className = "tabular-nums text-base-medium";
				detail.textContent = `· ${item.detail}`;
				btn.appendChild(detail);
			}

			btn.addEventListener("click", () => this._toggleSoloCategory(item.label));
			container.appendChild(btn);
		}
	}

	_appendPhaseBands(
		svg: SVGSVGElement,
		bands: readonly PhaseBand[],
		scaleX: (x: number) => number,
		topY: number,
		bottomY: number,
		options: { showLabels?: boolean } = {},
	) {
		const height = Math.max(0, bottomY - topY);
		if (bands.length === 0 || height <= 0) return;
		const showLabels = options.showLabels !== false;

		const layer = svgEl("g", {
			"data-chart-layer": "phase-bands",
			"pointer-events": "none",
		});

		for (const band of bands) {
			const x1 = scaleX(band.startX);
			const x2 = scaleX(band.endX);
			const w = Math.max(1, x2 - x1);
			const isSolo = this._soloCategory === band.label;
			const isDimmed = this._soloCategory !== null && !isSolo;

			layer.appendChild(
				svgEl("rect", {
					x: x1.toFixed(1),
					y: topY.toFixed(1),
					width: w.toFixed(1),
					height: height.toFixed(1),
					fill: band.style.bgColor,
					"fill-opacity": isDimmed ? "0.18" : isSolo ? "0.95" : "0.78",
					"data-phase-label": band.label,
				}),
			);

			layer.appendChild(
				svgEl("rect", {
					x: x1.toFixed(1),
					y: topY.toFixed(1),
					width: w.toFixed(1),
					height: "2.5",
					fill: band.style.color,
					"fill-opacity": isDimmed ? "0.15" : isSolo ? "0.85" : "0.45",
				}),
			);

			if (showLabels && w >= 44) {
				const maxChars = Math.max(4, Math.floor((w - 10) / 6.2));
				const lbl = svgEl("text", {
					x: (x1 + 5).toFixed(1),
					y: (topY + 12).toFixed(1),
					fill: band.style.color,
					"fill-opacity": isDimmed ? "0.3" : "0.85",
					"font-size": "10",
					"font-weight": "600",
				});
				lbl.textContent = truncateText(band.label, maxChars);
				layer.appendChild(lbl);
			}
		}

		svg.appendChild(layer);
	}

	_appendGenerationBoundaries(
		svg: SVGSVGElement,
		boundaries: readonly GenerationBoundary[],
		scaleX: (x: number) => number,
		topY: number,
		bottomY: number,
		leftX: number,
		rightX: number,
	) {
		if (boundaries.length === 0) return;
		const layer = svgEl("g", {
			"data-chart-layer": "generation-markers",
			"pointer-events": "none",
		});
		let lastLabelX = -Infinity;

		for (const boundary of boundaries) {
			const x = scaleX(boundary.x);
			if (x < leftX || x > rightX) continue;
			layer.appendChild(
				svgEl("line", {
					x1: x.toFixed(1),
					y1: topY.toFixed(1),
					x2: x.toFixed(1),
					y2: bottomY.toFixed(1),
					stroke: "var(--color-base-light)",
					"stroke-width": "1",
					"stroke-dasharray": "2 3",
					"stroke-opacity": "0.85",
					"data-generation-label": boundary.label,
				}),
			);
			if (x - lastLabelX >= 28 && x <= rightX - 16) {
				const tag = svgEl("text", {
					x: (x + 3).toFixed(1),
					y: (topY + 10).toFixed(1),
					fill: "var(--color-base-medium)",
					"font-size": "9.5",
					"font-weight": "600",
				});
				tag.textContent = boundary.label;
				layer.appendChild(tag);
				lastLabelX = x;
			}
		}

		svg.appendChild(layer);
	}

	_appendGoalLine(
		svg: SVGSVGElement,
		goalValue: number,
		mode: "numeric" | "time",
		scaleY: (v: number) => number,
		leftX: number,
		rightX: number,
		topY: number,
	) {
		const y = scaleY(goalValue);
		const layer = svgEl("g", {
			"data-chart-layer": "goal-line",
			"pointer-events": "none",
		});
		layer.appendChild(
			svgEl("line", {
				x1: leftX.toFixed(1),
				y1: y.toFixed(1),
				x2: rightX.toFixed(1),
				y2: y.toFixed(1),
				stroke: "var(--color-project-default)",
				"stroke-width": "1.5",
				"stroke-dasharray": "4 3",
			}),
		);
		const labelText = `Goal ${formatChartValue(goalValue, mode)}`;
		const labelY = y - topY < 18 ? y + 12 : y - 5;
		const text = svgEl("text", {
			x: (rightX - 4).toFixed(1),
			y: labelY.toFixed(1),
			"text-anchor": "end",
			fill: "var(--color-project-dark)",
			"font-size": "10.5",
			"font-weight": "600",
		});
		text.textContent = labelText;
		layer.appendChild(text);
		svg.appendChild(layer);
	}

	_renderVisualization() {
		this._renderedCategoryLabels.clear();
		this._hideTooltip();
		const metric = this._activeMetric();
		const rows = this._window.rows;

		if (rows.length === 0) {
			this._renderEmpty("No completions in the active date window or filter.");
			return;
		}

		const compare = this._activeCompareMetric(metric);
		const group = this._activeGroupDimension(metric);

		if (
			compare !== null &&
			(metric.mode === "numeric" || metric.mode === "time") &&
			metric.column
		) {
			if (
				(compare.mode === "numeric" || compare.mode === "time") &&
				compare.column &&
				this._state.compareView === "scatter"
			) {
				this._renderScatterChart(
					metric,
					metric.column,
					metric.mode,
					compare,
					compare.column,
					compare.mode,
					group,
				);
			} else {
				this._renderStackedComparisonChart(
					metric,
					metric.column,
					metric.mode,
					compare,
					group,
				);
			}
			return;
		}

		if (
			(metric.mode === "numeric" || metric.mode === "time") &&
			metric.column
		) {
			if (group !== null) {
				const effectiveStyle: GroupStyle =
					this._state.rollup !== "raw" && this._state.groupStyle === "points"
						? "bands"
						: this._state.groupStyle;
				if (effectiveStyle === "lines") {
					this._renderGroupedLinesChart(
						metric,
						metric.column,
						metric.mode,
						group,
					);
					return;
				}
				if (effectiveStyle === "points") {
					this._renderGroupedPointsChart(
						metric,
						metric.column,
						metric.mode,
						group,
					);
					return;
				}
				this._renderNumericChart(metric, metric.column, metric.mode, group);
				return;
			}
			this._renderNumericChart(metric, metric.column, metric.mode, null);
		} else if (metric.mode === "boolean" && metric.column) {
			this._renderBooleanChart(metric, metric.column);
		} else if (metric.mode === "categorical" && metric.column) {
			if (this._state.categoricalView === "total") {
				this._renderCategoricalChart(metric, metric.column);
			} else {
				this._renderStackedCategoryBarChart(
					metric,
					{
						id: metric.id,
						title: metric.title,
						kind: "categorical",
						column: metric.column,
					},
					this._state.categoricalView,
					false,
				);
			}
		} else if (group !== null) {
			this._renderStackedCategoryBarChart(
				metric,
				group,
				this._state.bucket,
				true,
			);
		} else {
			this._renderCadenceChart(metric);
		}
	}

	_renderGroupComparisonKpis(
		metric: ChartMetricOption,
		column: ChartColumn,
		mode: "numeric" | "time",
		group: ChartGroupOption,
		lag: CompareLag = 0,
		lagNote?: string,
	): Map<string, number> {
		const avgByLabel = new Map<string, number>();

		if (group.kind === "boolean" && group.column) {
			const pairs = alignBooleanComparisonPairs(
				this._window.rows,
				column,
				mode,
				group.column,
				lag,
			);
			const cmp = computeBooleanGroupComparison(pairs);
			if (cmp.trueAvg !== null) avgByLabel.set("True", cmp.trueAvg);
			if (cmp.falseAvg !== null) avgByLabel.set("False", cmp.falseAvg);
			const deltaText =
				cmp.delta !== null
					? cmp.percentDelta !== null && mode === "numeric"
						? `${formatSignedDelta(cmp.delta, mode)} (${cmp.percentDelta >= 0 ? "+" : "−"}${formatAggregationNumber(Math.abs(cmp.percentDelta))}%)`
						: formatSignedDelta(cmp.delta, mode)
					: "—";
			this._renderKpis([
				{
					label: `${group.title}: True`,
					value:
						cmp.trueAvg !== null ? formatChartValue(cmp.trueAvg, mode) : "—",
					subtext: `${cmp.trueCount} ${cmp.trueCount === 1 ? "entry" : "entries"}`,
					tone: "accent",
				},
				{
					label: `${group.title}: False`,
					value:
						cmp.falseAvg !== null ? formatChartValue(cmp.falseAvg, mode) : "—",
					subtext: `${cmp.falseCount} ${cmp.falseCount === 1 ? "entry" : "entries"}`,
				},
				{
					label: "Difference",
					value: deltaText,
					subtext: "True vs False avg",
					tone: cmp.delta !== null ? "page" : "default",
				},
				{
					label: "Paired",
					value: cmp.totalPairs.toLocaleString("en-US"),
					subtext: lagNote ?? `${cmp.trueCount} yes / ${cmp.falseCount} no`,
				},
			]);
			return avgByLabel;
		}

		const pairs = alignCategoricalComparisonPairs(
			this._window.rows,
			column,
			mode,
			group,
			lag,
		);
		const cmp = computeCategoricalGroupComparison(pairs, {
			maxCategories: 6,
			isBoolean: group.kind === "boolean",
		});
		for (const grp of cmp.groups) {
			avgByLabel.set(grp.label, grp.avg);
		}
		this._renderKpis([
			{
				label: "Highest Avg",
				value: cmp.highest ? formatChartValue(cmp.highest.avg, mode) : "—",
				subtext: cmp.highest
					? `${cmp.highest.label} (${cmp.highest.count})`
					: `No ${group.title} data`,
				tone: "accent",
			},
			{
				label: "Lowest Avg",
				value: cmp.lowest ? formatChartValue(cmp.lowest.avg, mode) : "—",
				subtext: cmp.lowest
					? `${cmp.lowest.label} (${cmp.lowest.count})`
					: undefined,
			},
			{
				label: "Group Spread",
				value: cmp.spread !== null ? formatSignedDelta(cmp.spread, mode) : "—",
				subtext:
					cmp.groups.length >= 2
						? `across ${cmp.groups.length} groups`
						: "Need 2+ groups",
				tone: cmp.spread !== null ? "page" : "default",
			},
			{
				label: "Paired",
				value: cmp.totalPairs.toLocaleString("en-US"),
				subtext: lagNote ?? `${metric.title} with ${group.title}`,
			},
		]);
		return avgByLabel;
	}

	_renderNumericChart(
		metric: ChartMetricOption,
		column: ChartColumn,
		mode: "numeric" | "time",
		phaseGroup: ChartGroupOption | null,
	) {
		const extracted = extractNumericSeries(this._window.rows, column, mode);
		if (extracted.points.length === 0) {
			this._renderEmpty(
				`No ${mode === "time" ? "time" : "numeric"} values recorded for ${metric.title} in the current window.`,
			);
			return;
		}

		const effectiveReducer: RollupReducer =
			mode === "time" ? "average" : this._state.reducer;
		const rolled = rollupSeries(
			extracted.points,
			this._state.rollup,
			effectiveReducer,
		);
		const stats = computeNumericStats(rolled);
		const trend = computeLinearTrendline(rolled);
		const ma7Full =
			this._state.rollup === "raw" && this._state.ma7
				? computeMovingAverage(rolled, 7)
				: [];
		const ma30Full =
			this._state.rollup === "raw" && this._state.ma30
				? computeMovingAverage(rolled, 30)
				: [];

		const sampled = downsampleLTTB(rolled, MAX_LTTB_POINTS);
		const displayPoints = sampled.points;
		const goalValue =
			mode === "numeric" ? this._goalForMetric(metric.id) : null;

		const ma7ByKey = new Map<string, number>();
		for (let i = 0; i < rolled.length && i < ma7Full.length; i++) {
			const pt = rolled[i];
			const ma = ma7Full[i];
			if (pt && ma) ma7ByKey.set(`${pt.rowKey}:${pt.x}`, ma.y);
		}
		const ma30ByKey = new Map<string, number>();
		for (let i = 0; i < rolled.length && i < ma30Full.length; i++) {
			const pt = rolled[i];
			const ma = ma30Full[i];
			if (pt && ma) ma30ByKey.set(`${pt.rowKey}:${pt.x}`, ma.y);
		}

		// KPI strip: group-aware when shading by a dimension, otherwise standard numeric KPIs
		let groupAvgMap = new Map<string, number>();
		if (phaseGroup !== null) {
			groupAvgMap = this._renderGroupComparisonKpis(
				metric,
				column,
				mode,
				phaseGroup,
				0,
			);
		} else if (stats) {
			const isSumRollup =
				this._state.rollup !== "raw" && effectiveReducer === "sum";
			const entrySubtext =
				extracted.missingCount > 0
					? `${extracted.points.length} of ${extracted.totalRows} entries`
					: `${extracted.points.length} ${extracted.points.length === 1 ? "entry" : "entries"}`;
			const trendValue = trend
				? trend.percentDelta !== null && mode === "numeric"
					? `${formatSignedDelta(trend.delta, mode)} (${trend.percentDelta >= 0 ? "+" : "−"}${formatAggregationNumber(Math.abs(trend.percentDelta))}%)`
					: formatSignedDelta(trend.delta, mode)
				: "—";
			const trendSub = trend
				? `${formatSignedDelta(trend.slopePer30Days, mode)} / 30d`
				: "Need 2+ dates";

			this._renderKpis([
				{
					label: this._state.rollup === "raw" ? "Latest" : "Latest Bucket",
					value: formatChartValue(stats.latest, mode),
					subtext: stats.latestPoint.label,
					tone: "accent",
				},
				{
					label: isSumRollup
						? `Total (${this._state.rollup})`
						: this._state.rollup === "raw"
							? "Average"
							: "Bucket Avg",
					value: formatChartValue(
						isSumRollup ? stats.sum : stats.average,
						mode,
					),
					subtext: entrySubtext,
				},
				{
					label: "Range",
					value: `${formatChartValue(stats.min, mode)} – ${formatChartValue(stats.max, mode)}`,
					subtext: mode === "time" ? "Earliest – Latest" : "Min – Max",
				},
				{
					label: "Trend",
					value: trendValue,
					subtext: trendSub,
					tone: trend ? "page" : "default",
				},
			]);
		}

		// Compute domains including overlays and Goal line
		let minY = Infinity;
		let maxY = -Infinity;
		for (const pt of displayPoints) {
			if (pt.y < minY) minY = pt.y;
			if (pt.y > maxY) maxY = pt.y;
		}
		if (this._state.trendline && trend) {
			[minY, maxY] = includeTrendInYDomain(
				minY,
				maxY,
				trend.startY,
				trend.endY,
			);
		}
		for (const pt of ma7Full) {
			if (pt.y < minY) minY = pt.y;
			if (pt.y > maxY) maxY = pt.y;
		}
		for (const pt of ma30Full) {
			if (pt.y < minY) minY = pt.y;
			if (pt.y > maxY) maxY = pt.y;
		}
		if (goalValue !== null) {
			minY = Math.min(minY, goalValue);
			maxY = Math.max(maxY, goalValue);
		}

		const yAxis =
			mode === "time"
				? computeTimeTicks(minY, maxY, 5)
				: computeNiceTicks(minY, maxY, 5);

		const width = Math.max(280, this._width);
		const height = width < 480 ? COMPACT_HEIGHT : DESKTOP_HEIGHT;
		const margin = {
			top: phaseGroup ? 20 : 16,
			right: 18,
			bottom: 30,
			left: computeLeftMargin(yAxis.ticks.map((t) => t.label)),
		};
		const plotW = Math.max(60, width - margin.left - margin.right);
		const plotH = Math.max(60, height - margin.top - margin.bottom);

		const firstPt = displayPoints[0] as SeriesPoint;
		const lastPt = displayPoints[displayPoints.length - 1] as SeriesPoint;
		const singleX = firstPt.x === lastPt.x;
		const minX = singleX ? firstPt.x - DAY_MS : firstPt.x;
		const maxX = singleX ? lastPt.x + DAY_MS : lastPt.x;

		const scaleX = (x: number): number =>
			margin.left + ((x - minX) / Math.max(1, maxX - minX)) * plotW;
		const scaleY = (y: number): number =>
			margin.top +
			plotH -
			((y - yAxis.min) / Math.max(1e-9, yAxis.max - yAxis.min)) * plotH;

		const phaseData = phaseGroup
			? computePhaseBands(this._window.rows, phaseGroup, minX, maxX)
			: null;
		const genBoundaries = computeGenerationBoundaries(this._window.rows);

		const svg = svgEl("svg", {
			viewBox: `0 0 ${width} ${height}`,
			role: "img",
			"aria-label": this._numericAriaSummary(metric.title, mode, stats, trend),
			class: STYLES.table.history.chartSvg,
		});
		svg.dataset.chartKind = mode;

		// Area gradient (only when no phase bands, so background bands stay crisp)
		if (!phaseData || phaseData.bands.length === 0) {
			const defs = svgEl("defs");
			const grad = svgEl("linearGradient", {
				id: this._gradientId,
				x1: "0",
				y1: "0",
				x2: "0",
				y2: "1",
			});
			grad.append(
				svgEl("stop", {
					offset: "0%",
					"stop-color": "var(--color-task-default)",
					"stop-opacity": "0.18",
				}),
				svgEl("stop", {
					offset: "100%",
					"stop-color": "var(--color-task-default)",
					"stop-opacity": "0.01",
				}),
			);
			defs.appendChild(grad);
			svg.appendChild(defs);
		}

		// Background phase bands (behind gridlines)
		if (phaseData && phaseData.bands.length > 0) {
			this._appendPhaseBands(
				svg,
				phaseData.bands,
				scaleX,
				margin.top,
				margin.top + plotH,
			);
		}

		// Horizontal gridlines & Y ticks
		this._appendYAxis(
			svg,
			yAxis.ticks,
			scaleY,
			margin.left,
			width - margin.right,
		);

		// Form generation dividers
		this._appendGenerationBoundaries(
			svg,
			genBoundaries,
			scaleX,
			margin.top,
			margin.top + plotH,
			margin.left,
			width - margin.right,
		);

		// X axis ticks
		const maxXTicks = width < 440 ? 3 : width < 680 ? 5 : 6;
		const xTicks = singleX
			? [{ value: firstPt.x, label: firstPt.label }]
			: computeDateTicks(minX, maxX, maxXTicks);
		this._appendXAxisTicks(
			svg,
			xTicks,
			scaleX,
			margin.top + plotH,
			margin.left,
			width - margin.right,
		);

		// Goal reference line
		if (goalValue !== null) {
			this._appendGoalLine(
				svg,
				goalValue,
				mode,
				scaleY,
				margin.left,
				width - margin.right,
				margin.top,
			);
		}

		// Primary series area + line
		const primaryCoords: Array<[number, number]> = displayPoints.map((pt) => [
			scaleX(pt.x),
			scaleY(pt.y),
		]);
		if (primaryCoords.length >= 2) {
			if (!phaseData || phaseData.bands.length === 0) {
				svg.appendChild(
					svgEl("path", {
						d: buildAreaPath(primaryCoords, margin.top + plotH),
						fill: `url(#${this._gradientId})`,
						"data-chart-layer": "area",
					}),
				);
			}
			svg.appendChild(
				svgEl("path", {
					d: buildLinePath(primaryCoords),
					fill: "none",
					stroke: "var(--color-task-default)",
					"stroke-width": "2.25",
					"stroke-linejoin": "round",
					"stroke-linecap": "round",
					"data-chart-layer": "series",
				}),
			);
		}

		// Moving average overlays
		if (ma30Full.length >= 2) {
			const coords: Array<[number, number]> = ma30Full.map((pt) => [
				scaleX(pt.x),
				scaleY(pt.y),
			]);
			svg.appendChild(
				svgEl("path", {
					d: buildLinePath(coords),
					fill: "none",
					stroke: "var(--color-category-default)",
					"stroke-width": "1.75",
					"stroke-opacity": "0.9",
					"stroke-linejoin": "round",
					"stroke-linecap": "round",
					"data-chart-layer": "ma30",
				}),
			);
		}
		if (ma7Full.length >= 2) {
			const coords: Array<[number, number]> = ma7Full.map((pt) => [
				scaleX(pt.x),
				scaleY(pt.y),
			]);
			svg.appendChild(
				svgEl("path", {
					d: buildLinePath(coords),
					fill: "none",
					stroke: "var(--color-project-default)",
					"stroke-width": "1.75",
					"stroke-opacity": "0.95",
					"stroke-linejoin": "round",
					"stroke-linecap": "round",
					"data-chart-layer": "ma7",
				}),
			);
		}

		// Linear trendline overlay
		if (this._state.trendline && trend) {
			const clipped = clipSegmentToYBounds(
				trend.startX,
				trend.startY,
				trend.endX,
				trend.endY,
				yAxis.min,
				yAxis.max,
			);
			if (clipped) {
				svg.appendChild(
					svgEl("line", {
						x1: scaleX(clipped.x1).toFixed(1),
						y1: scaleY(clipped.y1).toFixed(1),
						x2: scaleX(clipped.x2).toFixed(1),
						y2: scaleY(clipped.y2).toFixed(1),
						stroke: "var(--color-page-default)",
						"stroke-width": "2",
						"stroke-dasharray": "6 4",
						"stroke-linecap": "round",
						"data-chart-layer": "trendline",
					}),
				);
			}
		}

		// Vertical crosshair & active halo
		const crosshair = svgEl("line", {
			x1: "0",
			y1: margin.top,
			x2: "0",
			y2: margin.top + plotH,
			stroke: "color-mix(in oklab, var(--color-base-medium) 45%, transparent)",
			"stroke-width": "1",
			"stroke-dasharray": "3 3",
			visibility: "hidden",
			"pointer-events": "none",
			"data-role": "chart-crosshair",
		});
		const activeHalo = svgEl("circle", {
			cx: "0",
			cy: "0",
			r: "7",
			fill: "color-mix(in oklab, var(--color-task-default) 22%, transparent)",
			stroke: "var(--color-task-default)",
			"stroke-width": "1.5",
			visibility: "hidden",
			"pointer-events": "none",
			"data-role": "chart-active-halo",
		});
		svg.append(crosshair, activeHalo);

		// Data point circles (focusable + clickable)
		const baseRadius =
			displayPoints.length <= 45
				? 3.75
				: displayPoints.length <= 100
					? 3
					: 2.25;
		const pointEls: SVGCircleElement[] = [];
		let activeIndex = -1;

		const activatePoint = (index: number, announce = false) => {
			const pt = displayPoints[index];
			const coord = primaryCoords[index];
			if (!pt || !coord) return;
			activeIndex = index;
			const [cx, cy] = coord;
			crosshair.setAttribute("x1", cx.toFixed(1));
			crosshair.setAttribute("x2", cx.toFixed(1));
			crosshair.setAttribute("visibility", "visible");
			activeHalo.setAttribute("cx", cx.toFixed(1));
			activeHalo.setAttribute("cy", cy.toFixed(1));
			activeHalo.setAttribute("visibility", "visible");

			const lines: TooltipLine[] = [
				{
					label:
						this._state.rollup === "raw"
							? metric.title
							: effectiveReducer === "sum"
								? `${metric.title} (sum)`
								: `${metric.title} (avg)`,
					value: formatChartValue(pt.y, mode),
					swatch: "var(--color-task-default)",
				},
			];
			if (phaseGroup) {
				const row = this._rowMap.get(pt.rowKey);
				const phaseVal = row ? extractGroupLabel(row, phaseGroup) : null;
				if (phaseVal) {
					const matchingBand = phaseData?.bands.find(
						(b) => pt.x >= b.startX && pt.x <= b.endX,
					);
					lines.push({
						label: phaseGroup.title,
						value: phaseVal,
						swatch: matchingBand?.style.color,
					});
				}
			}
			if (this._state.rollup !== "raw" && pt.count > 0) {
				lines.push({
					label: "Entries",
					value: `${pt.count}`,
				});
				if (pt.min !== undefined && pt.max !== undefined && pt.count > 1) {
					lines.push({
						label: "Range",
						value: `${formatChartValue(pt.min, mode)} – ${formatChartValue(pt.max, mode)}`,
					});
				}
			}
			const ma7Val = ma7ByKey.get(`${pt.rowKey}:${pt.x}`);
			if (ma7Val !== undefined) {
				lines.push({
					label: "7d avg",
					value: formatChartValue(ma7Val, mode),
					swatch: "var(--color-project-default)",
				});
			}
			const ma30Val = ma30ByKey.get(`${pt.rowKey}:${pt.x}`);
			if (ma30Val !== undefined) {
				lines.push({
					label: "30d avg",
					value: formatChartValue(ma30Val, mode),
					swatch: "var(--color-category-default)",
				});
			}

			const canInspectRaw =
				this._state.rollup === "raw" &&
				Boolean(this._onSelectRow) &&
				this._rowMap.has(pt.rowKey);

			this._showTooltip(
				{
					title: pt.dateRange ?? pt.label,
					badge:
						pt.current && this._state.rollup === "raw" ? "Current" : undefined,
					lines,
					hint: canInspectRaw ? "Click to inspect completion" : undefined,
				},
				cx,
				cy,
				width,
				height,
			);

			if (announce) {
				this._announce(
					`${pt.dateRange ?? pt.label}: ${metric.title} ${formatChartValue(pt.y, mode)}`,
				);
			}
		};

		const clearActive = () => {
			activeIndex = -1;
			crosshair.setAttribute("visibility", "hidden");
			activeHalo.setAttribute("visibility", "hidden");
			this._hideTooltip();
		};

		const inspectPoint = (index: number) => {
			if (this._state.rollup !== "raw" || !this._onSelectRow) return;
			const pt = displayPoints[index];
			if (!pt) return;
			const row = this._rowMap.get(pt.rowKey);
			if (row) this._onSelectRow(row);
		};

		const canInspectRawSeries =
			this._state.rollup === "raw" && Boolean(this._onSelectRow);
		for (let i = 0; i < displayPoints.length; i++) {
			const pt = displayPoints[i] as SeriesPoint;
			const [cx, cy] = primaryCoords[i] as [number, number];
			const canInspect = canInspectRawSeries && this._rowMap.has(pt.rowKey);
			const circle = svgEl("circle", {
				cx: cx.toFixed(1),
				cy: cy.toFixed(1),
				r:
					pt.current && this._state.rollup === "raw"
						? baseRadius + 1
						: baseRadius,
				fill:
					pt.current && this._state.rollup === "raw"
						? "var(--color-task-solid)"
						: "var(--color-surface)",
				stroke: "var(--color-task-default)",
				"stroke-width":
					pt.current && this._state.rollup === "raw" ? "2" : "1.75",
				tabindex: "0",
				role: "button",
				"aria-label": `${pt.dateRange ?? pt.label}: ${metric.title} ${formatChartValue(pt.y, mode)}`,
				"data-chart-focusable": "true",
				"data-chart-clickable": canInspect ? "true" : "false",
				"data-chart-point": "true",
				"data-point-index": String(i),
			});
			circle.addEventListener("mouseenter", () => activatePoint(i));
			circle.addEventListener("focus", () => activatePoint(i, true));
			circle.addEventListener("blur", () => {
				if (activeIndex === i) clearActive();
			});
			circle.addEventListener("click", (event) => {
				event.stopPropagation();
				activatePoint(i);
				inspectPoint(i);
			});
			bindInteractivePointKeyboard(circle, i, pointEls, () => inspectPoint(i));
			pointEls.push(circle);
			svg.appendChild(circle);
		}

		// Smooth horizontal scrubbing
		svg.addEventListener("pointermove", (event) => {
			const rect = svg.getBoundingClientRect();
			if (rect.width <= 0) return;
			const svgX = ((event.clientX - rect.left) / rect.width) * width;
			if (svgX < margin.left - 8 || svgX > width - margin.right + 8) {
				clearActive();
				return;
			}
			let nearest = 0;
			let minDist = Infinity;
			for (let i = 0; i < primaryCoords.length; i++) {
				const dist = Math.abs((primaryCoords[i] as [number, number])[0] - svgX);
				if (dist < minDist) {
					minDist = dist;
					nearest = i;
				}
			}
			activatePoint(nearest);
		});
		svg.addEventListener("pointerleave", () => clearActive());
		svg.addEventListener("click", () => {
			if (activeIndex >= 0) inspectPoint(activeIndex);
		});

		this._svgHostEl.replaceChildren(svg);
		this._renderNumericLegend(
			metric,
			trend,
			sampled.downsampled,
			sampled.rawCount,
			extracted.missingCount,
			phaseData && phaseData.categories.length > 0
				? phaseData.categories.map((style) => ({
						label: style.label,
						style,
						detail: groupAvgMap.has(style.label)
							? formatChartValue(groupAvgMap.get(style.label) as number, mode)
							: undefined,
						variant: "band" as const,
					}))
				: undefined,
		);
	}

	_renderGroupedPointsChart(
		metric: ChartMetricOption,
		column: ChartColumn,
		mode: "numeric" | "time",
		group: ChartGroupOption,
	) {
		const partitioned = partitionNumericSeriesByCategory(
			this._window.rows,
			column,
			mode,
			group,
			{ rollup: "raw", maxCategories: 6 },
		);
		if (partitioned.points.length === 0) {
			this._renderEmpty(
				`No ${mode === "time" ? "time" : "numeric"} values recorded for ${metric.title} in the current window.`,
			);
			return;
		}

		const groupAvgMap = this._renderGroupComparisonKpis(
			metric,
			column,
			mode,
			group,
			0,
		);

		const allPoints = partitioned.points;
		const trend = computeLinearTrendline(allPoints);
		const ma7Full = this._state.ma7 ? computeMovingAverage(allPoints, 7) : [];
		const ma30Full = this._state.ma30
			? computeMovingAverage(allPoints, 30)
			: [];
		const goalValue =
			mode === "numeric" ? this._goalForMetric(metric.id) : null;

		let minY = Infinity;
		let maxY = -Infinity;
		for (const pt of allPoints) {
			if (pt.y < minY) minY = pt.y;
			if (pt.y > maxY) maxY = pt.y;
		}
		if (this._state.trendline && trend) {
			[minY, maxY] = includeTrendInYDomain(
				minY,
				maxY,
				trend.startY,
				trend.endY,
			);
		}
		for (const pt of ma7Full) {
			if (pt.y < minY) minY = pt.y;
			if (pt.y > maxY) maxY = pt.y;
		}
		for (const pt of ma30Full) {
			if (pt.y < minY) minY = pt.y;
			if (pt.y > maxY) maxY = pt.y;
		}
		if (goalValue !== null) {
			minY = Math.min(minY, goalValue);
			maxY = Math.max(maxY, goalValue);
		}

		const yAxis =
			mode === "time"
				? computeTimeTicks(minY, maxY, 5)
				: computeNiceTicks(minY, maxY, 5);

		const width = Math.max(280, this._width);
		const height = width < 480 ? COMPACT_HEIGHT : DESKTOP_HEIGHT;
		const margin = {
			top: 16,
			right: 18,
			bottom: 30,
			left: computeLeftMargin(yAxis.ticks.map((t) => t.label)),
		};
		const plotW = Math.max(60, width - margin.left - margin.right);
		const plotH = Math.max(60, height - margin.top - margin.bottom);

		const firstPt = allPoints[0] as SeriesPoint;
		const lastPt = allPoints[allPoints.length - 1] as SeriesPoint;
		const singleX = firstPt.x === lastPt.x;
		const minX = singleX ? firstPt.x - DAY_MS : firstPt.x;
		const maxX = singleX ? lastPt.x + DAY_MS : lastPt.x;

		const scaleX = (x: number): number =>
			margin.left + ((x - minX) / Math.max(1, maxX - minX)) * plotW;
		const scaleY = (y: number): number =>
			margin.top +
			plotH -
			((y - yAxis.min) / Math.max(1e-9, yAxis.max - yAxis.min)) * plotH;

		const genBoundaries = computeGenerationBoundaries(this._window.rows);
		const svg = svgEl("svg", {
			viewBox: `0 0 ${width} ${height}`,
			role: "img",
			"aria-label": `${metric.title} colored by ${group.title}: ${allPoints.length} entries across ${partitioned.categories.length} groups`,
			class: STYLES.table.history.chartSvg,
		});
		svg.dataset.chartKind = mode;
		svg.dataset.groupStyle = "points";

		this._appendYAxis(
			svg,
			yAxis.ticks,
			scaleY,
			margin.left,
			width - margin.right,
		);
		this._appendGenerationBoundaries(
			svg,
			genBoundaries,
			scaleX,
			margin.top,
			margin.top + plotH,
			margin.left,
			width - margin.right,
		);

		const maxXTicks = width < 440 ? 3 : width < 680 ? 5 : 6;
		const xTicks = singleX
			? [{ value: firstPt.x, label: firstPt.label }]
			: computeDateTicks(minX, maxX, maxXTicks);
		this._appendXAxisTicks(
			svg,
			xTicks,
			scaleX,
			margin.top + plotH,
			margin.left,
			width - margin.right,
		);

		if (goalValue !== null) {
			this._appendGoalLine(
				svg,
				goalValue,
				mode,
				scaleY,
				margin.left,
				width - margin.right,
				margin.top,
			);
		}

		// Subtle neutral connecting line
		const coords: Array<[number, number]> = allPoints.map((pt) => [
			scaleX(pt.x),
			scaleY(pt.y),
		]);
		if (coords.length >= 2) {
			svg.appendChild(
				svgEl("path", {
					d: buildLinePath(coords),
					fill: "none",
					stroke: "var(--color-base-light)",
					"stroke-width": "1.5",
					"stroke-opacity": this._soloCategory ? "0.25" : "0.55",
					"stroke-linejoin": "round",
					"stroke-linecap": "round",
					"data-chart-layer": "series",
				}),
			);
		}

		if (ma30Full.length >= 2) {
			svg.appendChild(
				svgEl("path", {
					d: buildLinePath(ma30Full.map((pt) => [scaleX(pt.x), scaleY(pt.y)])),
					fill: "none",
					stroke: "var(--color-category-default)",
					"stroke-width": "1.5",
					"stroke-opacity": "0.75",
					"data-chart-layer": "ma30",
				}),
			);
		}
		if (ma7Full.length >= 2) {
			svg.appendChild(
				svgEl("path", {
					d: buildLinePath(ma7Full.map((pt) => [scaleX(pt.x), scaleY(pt.y)])),
					fill: "none",
					stroke: "var(--color-project-default)",
					"stroke-width": "1.5",
					"stroke-opacity": "0.8",
					"data-chart-layer": "ma7",
				}),
			);
		}
		if (this._state.trendline && trend) {
			const clipped = clipSegmentToYBounds(
				trend.startX,
				trend.startY,
				trend.endX,
				trend.endY,
				yAxis.min,
				yAxis.max,
			);
			if (clipped) {
				svg.appendChild(
					svgEl("line", {
						x1: scaleX(clipped.x1).toFixed(1),
						y1: scaleY(clipped.y1).toFixed(1),
						x2: scaleX(clipped.x2).toFixed(1),
						y2: scaleY(clipped.y2).toFixed(1),
						stroke: "var(--color-page-default)",
						"stroke-width": "1.75",
						"stroke-dasharray": "6 4",
						"data-chart-layer": "trendline",
					}),
				);
			}
		}

		const crosshair = svgEl("line", {
			x1: "0",
			y1: margin.top,
			x2: "0",
			y2: margin.top + plotH,
			stroke: "color-mix(in oklab, var(--color-base-medium) 45%, transparent)",
			"stroke-width": "1",
			"stroke-dasharray": "3 3",
			visibility: "hidden",
			"pointer-events": "none",
			"data-role": "chart-crosshair",
		});
		const activeHalo = svgEl("circle", {
			cx: "0",
			cy: "0",
			r: "8",
			fill: "color-mix(in oklab, var(--color-task-default) 18%, transparent)",
			stroke: "var(--color-task-default)",
			"stroke-width": "1.5",
			visibility: "hidden",
			"pointer-events": "none",
			"data-role": "chart-active-halo",
		});
		svg.append(crosshair, activeHalo);

		const radius =
			allPoints.length <= 45 ? 4.4 : allPoints.length <= 100 ? 3.6 : 2.8;
		const markerEls: SVGElement[] = [];
		let activeIndex = -1;

		const activatePoint = (index: number, announce = false) => {
			const pt = allPoints[index];
			const coord = coords[index];
			if (!pt || !coord) return;
			activeIndex = index;
			const [cx, cy] = coord;
			const ptColor = pt.categoryStyle?.color ?? "var(--color-base-medium)";
			crosshair.setAttribute("x1", cx.toFixed(1));
			crosshair.setAttribute("x2", cx.toFixed(1));
			crosshair.setAttribute("visibility", "visible");
			activeHalo.setAttribute("cx", cx.toFixed(1));
			activeHalo.setAttribute("cy", cy.toFixed(1));
			activeHalo.setAttribute("stroke", ptColor);
			activeHalo.setAttribute("visibility", "visible");

			const lines: TooltipLine[] = [
				{
					label: metric.title,
					value: formatChartValue(pt.y, mode),
					swatch: ptColor,
				},
				{
					label: group.title,
					value: pt.categoryLabel ?? "Unlabeled",
					swatch: ptColor,
				},
			];
			const canInspect =
				Boolean(this._onSelectRow) && this._rowMap.has(pt.rowKey);
			this._showTooltip(
				{
					title: pt.label,
					badge: pt.current ? "Current" : undefined,
					lines,
					hint: canInspect ? "Click to inspect completion" : undefined,
				},
				cx,
				cy,
				width,
				height,
			);
			if (announce) {
				this._announce(
					`${pt.label}: ${metric.title} ${formatChartValue(pt.y, mode)}, ${group.title} ${pt.categoryLabel ?? "Unlabeled"}`,
				);
			}
		};

		const clearActive = () => {
			activeIndex = -1;
			crosshair.setAttribute("visibility", "hidden");
			activeHalo.setAttribute("visibility", "hidden");
			this._hideTooltip();
		};

		const inspectPoint = (index: number) => {
			if (!this._onSelectRow) return;
			const pt = allPoints[index];
			if (!pt) return;
			const row = this._rowMap.get(pt.rowKey);
			if (row) this._onSelectRow(row);
		};

		for (let i = 0; i < allPoints.length; i++) {
			const pt = allPoints[i];
			const coord = coords[i];
			if (!pt || !coord) continue;
			const [cx, cy] = coord;
			const color = pt.categoryStyle?.color ?? "var(--color-base-medium)";
			const shape: MarkerShape = pt.categoryStyle?.shape ?? "circle";
			const dimmed =
				this._soloCategory !== null && pt.categoryLabel !== this._soloCategory;
			const canInspect =
				Boolean(this._onSelectRow) && this._rowMap.has(pt.rowKey);
			const el = createMarkerElement(shape, cx, cy, radius, {
				fill: color,
				stroke: "var(--color-surface)",
				"stroke-width": "1.25",
				opacity: dimmed ? "0.15" : "0.95",
				tabindex: "0",
				role: "button",
				"aria-label": `${pt.label}: ${metric.title} ${formatChartValue(pt.y, mode)}, ${group.title} ${pt.categoryLabel ?? "Unlabeled"}`,
				"data-chart-focusable": "true",
				"data-chart-clickable": canInspect ? "true" : "false",
				"data-chart-point": "true",
				"data-category": pt.categoryLabel ?? "",
				"data-point-index": String(i),
			});
			el.addEventListener("mouseenter", () => activatePoint(i));
			el.addEventListener("focus", () => activatePoint(i, true));
			el.addEventListener("blur", () => {
				if (activeIndex === i) clearActive();
			});
			el.addEventListener("click", (event) => {
				event.stopPropagation();
				activatePoint(i);
				inspectPoint(i);
			});
			bindInteractivePointKeyboard(el, i, markerEls, () => inspectPoint(i));
			markerEls.push(el);
			svg.appendChild(el);
		}

		svg.addEventListener("pointermove", (event) => {
			const rect = svg.getBoundingClientRect();
			if (rect.width <= 0) return;
			const svgX = ((event.clientX - rect.left) / rect.width) * width;
			if (svgX < margin.left - 8 || svgX > width - margin.right + 8) {
				clearActive();
				return;
			}
			let nearest = -1;
			let minDist = Infinity;
			for (let i = 0; i < allPoints.length; i++) {
				const pt = allPoints[i];
				if (
					this._soloCategory !== null &&
					pt?.categoryLabel !== this._soloCategory
				) {
					continue;
				}
				const dist = Math.abs((coords[i] as [number, number])[0] - svgX);
				if (dist < minDist) {
					minDist = dist;
					nearest = i;
				}
			}
			if (nearest >= 0) activatePoint(nearest);
		});
		svg.addEventListener("pointerleave", () => clearActive());
		svg.addEventListener("click", () => {
			if (activeIndex >= 0) inspectPoint(activeIndex);
		});

		this._svgHostEl.replaceChildren(svg);
		this._legendEl.replaceChildren();
		const left = document.createElement("div");
		left.className = "flex flex-wrap items-center gap-1.5";
		this._appendInteractiveCategoryButtons(
			left,
			partitioned.categories.map((style) => ({
				label: style.label,
				style,
				detail: groupAvgMap.has(style.label)
					? formatChartValue(groupAvgMap.get(style.label) as number, mode)
					: undefined,
				variant: "dot",
			})),
		);
		this._legendEl.appendChild(left);
		const notes: string[] = [];
		if (partitioned.unlabeledCount > 0) {
			notes.push(`${partitioned.unlabeledCount} unlabeled`);
		}
		if (this._soloCategory) {
			notes.push(`Showing ${this._soloCategory} · click again for all`);
		}
		this._appendLegendRight(notes);
	}

	_renderGroupedLinesChart(
		metric: ChartMetricOption,
		column: ChartColumn,
		mode: "numeric" | "time",
		group: ChartGroupOption,
	) {
		const effectiveReducer: RollupReducer =
			mode === "time" ? "average" : this._state.reducer;
		const partitioned = partitionNumericSeriesByCategory(
			this._window.rows,
			column,
			mode,
			group,
			{
				rollup: this._state.rollup,
				reducer: effectiveReducer,
				maxCategories: 6,
			},
		);
		if (partitioned.series.length === 0) {
			this._renderEmpty(
				`No ${group.title} groups with ${metric.title} data in the current window.`,
			);
			return;
		}

		const groupAvgMap = this._renderGroupComparisonKpis(
			metric,
			column,
			mode,
			group,
			0,
		);

		const goalValue =
			mode === "numeric" ? this._goalForMetric(metric.id) : null;
		let minX = Infinity;
		let maxX = -Infinity;
		let minY = Infinity;
		let maxY = -Infinity;
		const displaySeries = partitioned.series.map((s) => {
			const sampled = downsampleLTTB(s.rolledPoints, MAX_LTTB_POINTS);
			for (const pt of sampled.points) {
				if (pt.x < minX) minX = pt.x;
				if (pt.x > maxX) maxX = pt.x;
				if (pt.y < minY) minY = pt.y;
				if (pt.y > maxY) maxY = pt.y;
			}
			return { ...s, displayPoints: sampled.points };
		});
		if (this._state.trendline) {
			const dataMinY = minY;
			for (const s of displaySeries) {
				if (s.trend) {
					const [nextMin, nextMax] = includeTrendInYDomain(
						dataMinY,
						maxY,
						s.trend.startY,
						s.trend.endY,
					);
					minY = Math.min(minY, nextMin);
					maxY = Math.max(maxY, nextMax);
				}
			}
		}
		if (goalValue !== null) {
			minY = Math.min(minY, goalValue);
			maxY = Math.max(maxY, goalValue);
		}
		const singleX = minX === maxX;
		if (singleX) {
			minX -= DAY_MS;
			maxX += DAY_MS;
		}

		const yAxis =
			mode === "time"
				? computeTimeTicks(minY, maxY, 5)
				: computeNiceTicks(minY, maxY, 5);

		const width = Math.max(280, this._width);
		const height = width < 480 ? COMPACT_HEIGHT : DESKTOP_HEIGHT;
		const margin = {
			top: 16,
			right: 18,
			bottom: 30,
			left: computeLeftMargin(yAxis.ticks.map((t) => t.label)),
		};
		const plotW = Math.max(60, width - margin.left - margin.right);
		const plotH = Math.max(60, height - margin.top - margin.bottom);
		const scaleX = (x: number): number =>
			margin.left + ((x - minX) / Math.max(1, maxX - minX)) * plotW;
		const scaleY = (y: number): number =>
			margin.top +
			plotH -
			((y - yAxis.min) / Math.max(1e-9, yAxis.max - yAxis.min)) * plotH;

		const genBoundaries = computeGenerationBoundaries(this._window.rows);
		const svg = svgEl("svg", {
			viewBox: `0 0 ${width} ${height}`,
			role: "img",
			"aria-label": `${metric.title} split by ${group.title} into ${displaySeries.length} series`,
			class: STYLES.table.history.chartSvg,
		});
		svg.dataset.chartKind = mode;
		svg.dataset.groupStyle = "lines";

		this._appendYAxis(
			svg,
			yAxis.ticks,
			scaleY,
			margin.left,
			width - margin.right,
		);
		this._appendGenerationBoundaries(
			svg,
			genBoundaries,
			scaleX,
			margin.top,
			margin.top + plotH,
			margin.left,
			width - margin.right,
		);

		const maxXTicks = width < 440 ? 3 : width < 680 ? 5 : 6;
		const xTicks = computeDateTicks(minX, maxX, maxXTicks);
		this._appendXAxisTicks(
			svg,
			xTicks,
			scaleX,
			margin.top + plotH,
			margin.left,
			width - margin.right,
		);

		if (goalValue !== null) {
			this._appendGoalLine(
				svg,
				goalValue,
				mode,
				scaleY,
				margin.left,
				width - margin.right,
				margin.top,
			);
		}

		// Render each category's line + optional trendline
		interface FlatMarker {
			pt: SeriesPoint;
			cx: number;
			cy: number;
			label: string;
			style: CategoryStyle;
		}
		const flatMarkers: FlatMarker[] = [];

		for (const s of displaySeries) {
			const dimmed =
				this._soloCategory !== null && s.label !== this._soloCategory;
			const coords: Array<[number, number]> = s.displayPoints.map((pt) => [
				scaleX(pt.x),
				scaleY(pt.y),
			]);
			if (coords.length >= 2) {
				svg.appendChild(
					svgEl("path", {
						d: buildLinePath(coords),
						fill: "none",
						stroke: s.style.color,
						"stroke-width": dimmed ? "1.5" : "2.15",
						"stroke-opacity": dimmed ? "0.16" : "0.95",
						"stroke-linejoin": "round",
						"stroke-linecap": "round",
						"data-chart-layer": "series",
						"data-category": s.label,
					}),
				);
			}
			if (this._state.trendline && s.trend && !dimmed) {
				const clipped = clipSegmentToYBounds(
					s.trend.startX,
					s.trend.startY,
					s.trend.endX,
					s.trend.endY,
					yAxis.min,
					yAxis.max,
				);
				if (clipped) {
					svg.appendChild(
						svgEl("line", {
							x1: scaleX(clipped.x1).toFixed(1),
							y1: scaleY(clipped.y1).toFixed(1),
							x2: scaleX(clipped.x2).toFixed(1),
							y2: scaleY(clipped.y2).toFixed(1),
							stroke: s.style.color,
							"stroke-width": "1.5",
							"stroke-dasharray": "5 4",
							"stroke-opacity": "0.65",
							"data-chart-layer": "trendline",
							"data-category": s.label,
						}),
					);
				}
			}
			for (let i = 0; i < s.displayPoints.length; i++) {
				const pt = s.displayPoints[i];
				const coord = coords[i];
				if (!pt || !coord) continue;
				flatMarkers.push({
					pt,
					cx: coord[0],
					cy: coord[1],
					label: s.label,
					style: s.style,
				});
			}
		}

		flatMarkers.sort((a, b) => a.cx - b.cx);

		const crosshair = svgEl("line", {
			x1: "0",
			y1: margin.top,
			x2: "0",
			y2: margin.top + plotH,
			stroke: "color-mix(in oklab, var(--color-base-medium) 45%, transparent)",
			"stroke-width": "1",
			"stroke-dasharray": "3 3",
			visibility: "hidden",
			"pointer-events": "none",
			"data-role": "chart-crosshair",
		});
		const activeHalo = svgEl("circle", {
			cx: "0",
			cy: "0",
			r: "7.5",
			fill: "color-mix(in oklab, var(--color-task-default) 18%, transparent)",
			stroke: "var(--color-task-default)",
			"stroke-width": "1.5",
			visibility: "hidden",
			"pointer-events": "none",
			"data-role": "chart-active-halo",
		});
		svg.append(crosshair, activeHalo);

		const radius = flatMarkers.length <= 60 ? 3.5 : 2.6;
		const markerEls: SVGElement[] = [];
		let activeIndex = -1;

		const activateMarker = (index: number, announce = false) => {
			const item = flatMarkers[index];
			if (!item) return;
			activeIndex = index;
			crosshair.setAttribute("x1", item.cx.toFixed(1));
			crosshair.setAttribute("x2", item.cx.toFixed(1));
			crosshair.setAttribute("visibility", "visible");
			activeHalo.setAttribute("cx", item.cx.toFixed(1));
			activeHalo.setAttribute("cy", item.cy.toFixed(1));
			activeHalo.setAttribute("stroke", item.style.color);
			activeHalo.setAttribute("visibility", "visible");

			const lines: TooltipLine[] = [
				{
					label: item.label,
					value: formatChartValue(item.pt.y, mode),
					swatch: item.style.color,
				},
			];
			if (this._state.rollup !== "raw" && item.pt.count > 0) {
				lines.push({ label: "Entries", value: `${item.pt.count}` });
			}
			const canInspect =
				this._state.rollup === "raw" &&
				Boolean(this._onSelectRow) &&
				this._rowMap.has(item.pt.rowKey);
			this._showTooltip(
				{
					title: item.pt.dateRange ?? item.pt.label,
					badge:
						item.pt.current && this._state.rollup === "raw"
							? "Current"
							: undefined,
					lines,
					hint: canInspect ? "Click to inspect completion" : undefined,
				},
				item.cx,
				item.cy,
				width,
				height,
			);
			if (announce) {
				this._announce(
					`${item.pt.dateRange ?? item.pt.label}, ${item.label}: ${formatChartValue(item.pt.y, mode)}`,
				);
			}
		};

		const clearActive = () => {
			activeIndex = -1;
			crosshair.setAttribute("visibility", "hidden");
			activeHalo.setAttribute("visibility", "hidden");
			this._hideTooltip();
		};

		const inspectMarker = (index: number) => {
			if (this._state.rollup !== "raw" || !this._onSelectRow) return;
			const item = flatMarkers[index];
			if (!item) return;
			const row = this._rowMap.get(item.pt.rowKey);
			if (row) this._onSelectRow(row);
		};

		const canInspectGroupedLines =
			this._state.rollup === "raw" && Boolean(this._onSelectRow);
		for (let i = 0; i < flatMarkers.length; i++) {
			const item = flatMarkers[i];
			if (!item) continue;
			const dimmed =
				this._soloCategory !== null && item.label !== this._soloCategory;
			const canInspect =
				canInspectGroupedLines && this._rowMap.has(item.pt.rowKey);
			const el = createMarkerElement(
				item.style.shape,
				item.cx,
				item.cy,
				radius,
				{
					fill: item.style.color,
					stroke: "var(--color-surface)",
					"stroke-width": "1.2",
					opacity: dimmed ? "0.14" : "0.95",
					tabindex: "0",
					role: "button",
					"aria-label": `${item.pt.dateRange ?? item.pt.label}, ${item.label}: ${formatChartValue(item.pt.y, mode)}`,
					"data-chart-focusable": "true",
					"data-chart-clickable": canInspect ? "true" : "false",
					"data-chart-point": "true",
					"data-category": item.label,
					"data-point-index": String(i),
				},
			);
			el.addEventListener("mouseenter", () => activateMarker(i));
			el.addEventListener("focus", () => activateMarker(i, true));
			el.addEventListener("blur", () => {
				if (activeIndex === i) clearActive();
			});
			el.addEventListener("click", (event) => {
				event.stopPropagation();
				activateMarker(i);
				inspectMarker(i);
			});
			bindInteractivePointKeyboard(el, i, markerEls, () => inspectMarker(i));
			markerEls.push(el);
			svg.appendChild(el);
		}

		svg.addEventListener("pointermove", (event) => {
			const rect = svg.getBoundingClientRect();
			if (rect.width <= 0) return;
			const svgX = ((event.clientX - rect.left) / rect.width) * width;
			const svgY = ((event.clientY - rect.top) / rect.height) * height;
			if (svgX < margin.left - 8 || svgX > width - margin.right + 8) {
				clearActive();
				return;
			}
			let nearest = -1;
			let minScore = Infinity;
			for (let i = 0; i < flatMarkers.length; i++) {
				const item = flatMarkers[i];
				if (!item) continue;
				if (this._soloCategory !== null && item.label !== this._soloCategory) {
					continue;
				}
				const dx = Math.abs(item.cx - svgX);
				const dy = Math.abs(item.cy - svgY);
				const score = dx + dy * 0.25;
				if (score < minScore) {
					minScore = score;
					nearest = i;
				}
			}
			if (nearest >= 0) activateMarker(nearest);
		});
		svg.addEventListener("pointerleave", () => clearActive());
		svg.addEventListener("click", () => {
			if (activeIndex >= 0) inspectMarker(activeIndex);
		});

		this._svgHostEl.replaceChildren(svg);
		this._legendEl.replaceChildren();
		const left = document.createElement("div");
		left.className = "flex flex-wrap items-center gap-1.5";
		this._appendInteractiveCategoryButtons(
			left,
			displaySeries.map((s) => ({
				label: s.label,
				style: s.style,
				detail: groupAvgMap.has(s.label)
					? formatChartValue(groupAvgMap.get(s.label) as number, mode)
					: undefined,
				variant: "line",
			})),
		);
		this._legendEl.appendChild(left);
		const notes: string[] = [];
		if (partitioned.unlabeledCount > 0) {
			notes.push(`${partitioned.unlabeledCount} unlabeled skipped`);
		}
		if (this._soloCategory) {
			notes.push(`Showing ${this._soloCategory} · click again for all`);
		}
		this._appendLegendRight(notes);
	}

	_renderStackedComparisonChart(
		primary: ChartMetricOption,
		primaryCol: ChartColumn,
		primaryMode: "numeric" | "time",
		compare: ChartMetricOption,
		phaseGroup: ChartGroupOption | null,
	) {
		const lag = this._state.compareLag;
		const effectiveRollup: RollupMode =
			compare.mode === "cadence"
				? this._state.rollup === "monthly"
					? "monthly"
					: "weekly"
				: this._state.rollup;
		const primaryReducer: RollupReducer =
			primaryMode === "time" ? "average" : this._state.reducer;

		const primaryExtracted = extractNumericSeries(
			this._window.rows,
			primaryCol,
			primaryMode,
		);
		if (primaryExtracted.points.length === 0) {
			this._renderEmpty(
				`No ${primaryMode === "time" ? "time" : "numeric"} values recorded for ${primary.title} in the current window.`,
			);
			return;
		}
		const primaryRolled = rollupSeries(
			primaryExtracted.points,
			effectiveRollup,
			primaryReducer,
		);
		const primarySampled = downsampleLTTB(primaryRolled, MAX_LTTB_POINTS);
		const primaryPoints = primarySampled.points;
		const primaryTrend = computeLinearTrendline(primaryRolled);
		const primaryMa7 =
			effectiveRollup === "raw" && this._state.ma7
				? computeMovingAverage(primaryRolled, 7)
				: [];
		const primaryMa30 =
			effectiveRollup === "raw" && this._state.ma30
				? computeMovingAverage(primaryRolled, 30)
				: [];
		const goalValue =
			primaryMode === "numeric" ? this._goalForMetric(primary.id) : null;

		const lagNote =
			lag !== 0
				? this._lagSummaryText(primary.title, compare.title, lag, compare)
				: undefined;
		const lagLinks =
			effectiveRollup === "raw"
				? buildLagRowLinks(this._window.rows, lag)
				: {
						primaryToSecondary: new Map<string, string>(),
						secondaryToPrimary: new Map<string, string>(),
					};

		// Prepare secondary data + KPIs depending on compare.mode
		let secondaryNumericPoints: SeriesPoint[] = [];
		let secondaryNumericTrend: LinearTrendline | null = null;
		let secondaryNumericMa7: ReturnType<typeof computeMovingAverage> = [];
		let secondaryNumericMa30: ReturnType<typeof computeMovingAverage> = [];
		let secondaryBoolRaw: ReturnType<typeof extractBooleanRawPoints> = [];
		let secondaryBoolBuckets: BooleanSeriesSummary | null = null;
		let secondaryCatRaw: ReturnType<typeof extractCategoricalRawPoints> | null =
			null;
		let secondaryCatStacked: ReturnType<
			typeof computeStackedCategoryBuckets
		> | null = null;
		let secondaryCadence: CompletionCadenceSummary | null = null;
		const secondaryPointsByKey = new Map<
			string,
			{ x: number; display: string; label: string; color: string }
		>();

		const xValues: number[] = primaryPoints.map((pt) => pt.x);

		if (
			(compare.mode === "numeric" || compare.mode === "time") &&
			compare.column
		) {
			const secExtracted = extractNumericSeries(
				this._window.rows,
				compare.column,
				compare.mode,
			);
			const secReducer: RollupReducer =
				compare.mode === "time" ? "average" : this._state.reducer;
			const secRolled = rollupSeries(
				secExtracted.points,
				effectiveRollup,
				secReducer,
			);
			secondaryNumericPoints = downsampleLTTB(
				secRolled,
				MAX_LTTB_POINTS,
			).points;
			secondaryNumericTrend = computeLinearTrendline(secRolled);
			if (effectiveRollup === "raw" && this._state.ma7) {
				secondaryNumericMa7 = computeMovingAverage(secRolled, 7);
			}
			if (effectiveRollup === "raw" && this._state.ma30) {
				secondaryNumericMa30 = computeMovingAverage(secRolled, 30);
			}
			for (const pt of secRolled) {
				secondaryPointsByKey.set(pt.rowKey, {
					x: pt.x,
					display: formatChartValue(pt.y, compare.mode),
					label: pt.dateRange ?? pt.label,
					color: "var(--color-page-default)",
				});
			}
			for (const pt of secondaryNumericPoints) {
				xValues.push(pt.x);
			}

			const pairs = alignNumericComparisonPairs(
				this._window.rows,
				primaryCol,
				primaryMode,
				compare.column,
				compare.mode,
				{
					rollup: effectiveRollup,
					reducer: this._state.reducer,
					lag,
				},
			);
			const corr = computePearsonCorrelation(pairs);
			this._renderKpis([
				{
					label: `${primary.title} Trend`,
					value: primaryTrend
						? formatSignedDelta(primaryTrend.delta, primaryMode)
						: "—",
					subtext: primaryTrend
						? `${formatSignedDelta(primaryTrend.slopePer30Days, primaryMode)} / 30d`
						: "Need 2+ dates",
					tone: "accent",
				},
				{
					label: `${compare.title} Trend`,
					value: secondaryNumericTrend
						? formatSignedDelta(secondaryNumericTrend.delta, compare.mode)
						: "—",
					subtext: secondaryNumericTrend
						? `${formatSignedDelta(secondaryNumericTrend.slopePer30Days, compare.mode)} / 30d`
						: "Need 2+ dates",
					tone: "page",
				},
				{
					label: "Correlation",
					value: formatCorrelationValue(corr),
					subtext: formatCorrelationSubtext(corr),
					tone: corr && Math.abs(corr.r) >= 0.4 ? "page" : "default",
				},
				{
					label: "Paired",
					value: `${pairs.length.toLocaleString("en-US")}`,
					subtext:
						lagNote ??
						`${effectiveRollup === "raw" ? "shared entries" : `shared ${effectiveRollup === "weekly" ? "weeks" : "months"}`}`,
				},
			]);
		} else if (compare.mode === "boolean" && compare.column) {
			if (effectiveRollup === "raw") {
				secondaryBoolRaw = extractBooleanRawPoints(
					this._window.rows,
					compare.column,
				);
				for (const pt of secondaryBoolRaw) {
					xValues.push(pt.x);
					secondaryPointsByKey.set(pt.rowKey, {
						x: pt.x,
						display: pt.value ? "True" : "False",
						label: pt.label,
						color: pt.value
							? "var(--color-project-default)"
							: "var(--color-delete-default)",
					});
				}
			} else {
				secondaryBoolBuckets = computeBooleanSeries(
					this._window.rows,
					compare.column,
					effectiveRollup,
				);
				for (const b of secondaryBoolBuckets.buckets) {
					xValues.push(
						bucketCenterMs(b.key, secondaryBoolBuckets.resolvedBucketMode),
					);
				}
			}
			this._renderGroupComparisonKpis(
				primary,
				primaryCol,
				primaryMode,
				{
					id: compare.id,
					title: compare.title,
					kind: "boolean",
					column: compare.column,
				},
				lag,
				lagNote,
			);
		} else if (compare.mode === "categorical" && compare.column) {
			const catGroup: ChartGroupOption = {
				id: compare.id,
				title: compare.title,
				kind: "categorical",
				column: compare.column,
			};
			if (effectiveRollup === "raw") {
				secondaryCatRaw = extractCategoricalRawPoints(
					this._window.rows,
					catGroup,
					6,
				);
				for (const pt of secondaryCatRaw.points) {
					xValues.push(pt.x);
					secondaryPointsByKey.set(pt.rowKey, {
						x: pt.x,
						display: pt.value,
						label: pt.label,
						color: pt.style.color,
					});
				}
			} else {
				secondaryCatStacked = computeStackedCategoryBuckets(
					this._window.rows,
					catGroup,
					effectiveRollup,
					{ maxCategories: 6 },
				);
				for (const b of secondaryCatStacked.buckets) {
					xValues.push(
						bucketCenterMs(b.key, secondaryCatStacked.resolvedBucketMode),
					);
				}
			}
			this._renderGroupComparisonKpis(
				primary,
				primaryCol,
				primaryMode,
				catGroup,
				lag,
				lagNote,
			);
		} else {
			// compare.mode === "cadence"
			const bucketMode: "weekly" | "monthly" =
				effectiveRollup === "monthly" ? "monthly" : "weekly";
			const { pairs, cadence } = alignNumericCadenceBuckets(
				this._window.rows,
				primaryCol,
				primaryMode,
				bucketMode,
				this._state.reducer,
				lag,
			);
			secondaryCadence = cadence;
			for (const b of cadence.buckets) {
				xValues.push(bucketCenterMs(b.key, cadence.resolvedBucketMode));
			}
			const corr = computePearsonCorrelation(pairs);
			this._renderKpis([
				{
					label: `${primary.title} Trend`,
					value: primaryTrend
						? formatSignedDelta(primaryTrend.delta, primaryMode)
						: "—",
					subtext: primaryTrend
						? `${formatSignedDelta(primaryTrend.slopePer30Days, primaryMode)} / 30d`
						: "Need 2+ buckets",
					tone: "accent",
				},
				{
					label: "Completions",
					value: cadence.totalCompletions.toLocaleString("en-US"),
					subtext: `${formatAggregationNumber(cadence.avgPerBucket)} / ${bucketMode === "weekly" ? "week" : "month"}`,
				},
				{
					label: "Correlation",
					value: formatCorrelationValue(corr),
					subtext: formatCorrelationSubtext(corr),
					tone: corr && Math.abs(corr.r) >= 0.4 ? "page" : "default",
				},
				{
					label: "Paired Buckets",
					value: `${pairs.length}`,
					subtext:
						lagNote ?? `same ${bucketMode === "weekly" ? "week" : "month"}`,
				},
			]);
		}

		let minX = Math.min(...xValues);
		let maxX = Math.max(...xValues);
		const singleX = minX === maxX;
		if (singleX) {
			minX -= DAY_MS;
			maxX += DAY_MS;
		}
		// Pad bar-based bottom panels slightly so edge bars stay inside plot bounds
		const bottomIsBars =
			secondaryBoolBuckets !== null ||
			secondaryCatStacked !== null ||
			secondaryCadence !== null;
		if (bottomIsBars && maxX > minX) {
			const padX = (maxX - minX) * 0.04;
			minX -= padX;
			maxX += padX;
		}

		// Top Y domain (computed ahead of layout so leftMargin tightly fits both panels)
		let topMinY = Infinity;
		let topMaxY = -Infinity;
		for (const pt of primaryPoints) {
			if (pt.y < topMinY) topMinY = pt.y;
			if (pt.y > topMaxY) topMaxY = pt.y;
		}
		if (this._state.trendline && primaryTrend) {
			[topMinY, topMaxY] = includeTrendInYDomain(
				topMinY,
				topMaxY,
				primaryTrend.startY,
				primaryTrend.endY,
			);
		}
		for (const pt of primaryMa7) {
			if (pt.y < topMinY) topMinY = pt.y;
			if (pt.y > topMaxY) topMaxY = pt.y;
		}
		for (const pt of primaryMa30) {
			if (pt.y < topMinY) topMinY = pt.y;
			if (pt.y > topMaxY) topMaxY = pt.y;
		}
		if (goalValue !== null) {
			topMinY = Math.min(topMinY, goalValue);
			topMaxY = Math.max(topMaxY, goalValue);
		}
		const topYAxis =
			primaryMode === "time"
				? computeTimeTicks(topMinY, topMaxY, 4)
				: computeNiceTicks(topMinY, topMaxY, 4);

		// Bottom Y domain ticks for dynamic left margin sizing
		let botNumericYAxis: {
			min: number;
			max: number;
			ticks: AxisTick[];
		} | null = null;
		const botTickLabels: string[] = [];
		if (
			(compare.mode === "numeric" || compare.mode === "time") &&
			secondaryNumericPoints.length > 0
		) {
			let botMinY = Infinity;
			let botMaxY = -Infinity;
			for (const pt of secondaryNumericPoints) {
				if (pt.y < botMinY) botMinY = pt.y;
				if (pt.y > botMaxY) botMaxY = pt.y;
			}
			if (this._state.trendline && secondaryNumericTrend) {
				[botMinY, botMaxY] = includeTrendInYDomain(
					botMinY,
					botMaxY,
					secondaryNumericTrend.startY,
					secondaryNumericTrend.endY,
				);
			}
			for (const pt of secondaryNumericMa7) {
				if (pt.y < botMinY) botMinY = pt.y;
				if (pt.y > botMaxY) botMaxY = pt.y;
			}
			for (const pt of secondaryNumericMa30) {
				if (pt.y < botMinY) botMinY = pt.y;
				if (pt.y > botMaxY) botMaxY = pt.y;
			}
			botNumericYAxis =
				compare.mode === "time"
					? computeTimeTicks(botMinY, botMaxY, 4)
					: computeNiceTicks(botMinY, botMaxY, 4);
			for (const t of botNumericYAxis.ticks) botTickLabels.push(t.label);
		} else if (compare.mode === "boolean") {
			botTickLabels.push(effectiveRollup === "raw" ? "False" : "100%");
		} else if (compare.mode === "categorical" && secondaryCatStacked) {
			const maxT = Math.max(
				1,
				...secondaryCatStacked.buckets.map((b) => b.total),
			);
			for (const t of computeNiceTicks(0, maxT, 3).ticks) {
				botTickLabels.push(t.label);
			}
		} else if (secondaryCadence) {
			const maxC = Math.max(1, ...secondaryCadence.buckets.map((b) => b.count));
			for (const t of computeNiceTicks(0, maxC, 3).ticks) {
				botTickLabels.push(t.label);
			}
		}

		// Layout geometry
		const width = Math.max(280, this._width);
		const isCompact = width < 480;
		const leftMargin = computeLeftMargin([
			...topYAxis.ticks.map((t) => t.label),
			...botTickLabels,
		]);
		const rightMargin = 18;
		const topPanelTop = 24;
		const topPanelH = isCompact ? 132 : 156;
		const gapH = 46;
		const bottomPanelTop = topPanelTop + topPanelH + gapH;
		const bottomPanelH =
			compare.mode === "numeric" || compare.mode === "time"
				? isCompact
					? 118
					: 138
				: effectiveRollup === "raw" &&
						(compare.mode === "boolean" || compare.mode === "categorical")
					? 64
					: isCompact
						? 104
						: 118;
		const bottomMargin = 30;
		const totalHeight = bottomPanelTop + bottomPanelH + bottomMargin;
		const plotW = Math.max(60, width - leftMargin - rightMargin);

		const scaleX = (x: number): number =>
			leftMargin + ((x - minX) / Math.max(1, maxX - minX)) * plotW;

		const scaleTopY = (y: number): number =>
			topPanelTop +
			topPanelH -
			((y - topYAxis.min) / Math.max(1e-9, topYAxis.max - topYAxis.min)) *
				topPanelH;

		const phaseData = phaseGroup
			? computePhaseBands(this._window.rows, phaseGroup, minX, maxX)
			: null;
		const genBoundaries = computeGenerationBoundaries(this._window.rows);

		const svg = svgEl("svg", {
			viewBox: `0 0 ${width} ${totalHeight}`,
			role: "img",
			"aria-label": `Stacked comparison of ${primary.title} and ${compare.title}`,
			class: STYLES.table.history.chartSvg,
		});
		svg.dataset.chartKind = "stacked";
		svg.dataset.primaryKind = primaryMode;
		svg.dataset.compareKind = compare.mode;

		// Synchronized Phase Bands behind BOTH panels
		if (phaseData && phaseData.bands.length > 0) {
			this._appendPhaseBands(
				svg,
				phaseData.bands,
				scaleX,
				topPanelTop,
				topPanelTop + topPanelH,
				{ showLabels: true },
			);
			this._appendPhaseBands(
				svg,
				phaseData.bands,
				scaleX,
				bottomPanelTop,
				bottomPanelTop + bottomPanelH,
				{ showLabels: false },
			);
		}

		// Panel headers
		const topHeader = svgEl("text", {
			x: leftMargin,
			y: topPanelTop - 9,
			fill: "var(--color-task-dark)",
			"font-size": "11",
			"font-weight": "700",
			"data-panel-title": "primary",
		});
		topHeader.textContent = `A · ${primary.title}`;
		svg.appendChild(topHeader);

		const botHeader = svgEl("text", {
			x: leftMargin,
			y: bottomPanelTop - 10,
			fill: "var(--color-page-dark)",
			"font-size": "11",
			"font-weight": "700",
			"data-panel-title": "compare",
		});
		botHeader.textContent = `B · ${compare.title}`;
		svg.appendChild(botHeader);

		// Top Y axis + generation markers + goal line
		this._appendYAxis(
			svg,
			topYAxis.ticks,
			scaleTopY,
			leftMargin,
			width - rightMargin,
		);
		this._appendGenerationBoundaries(
			svg,
			genBoundaries,
			scaleX,
			topPanelTop,
			bottomPanelTop + bottomPanelH,
			leftMargin,
			width - rightMargin,
		);
		if (goalValue !== null) {
			this._appendGoalLine(
				svg,
				goalValue,
				primaryMode,
				scaleTopY,
				leftMargin,
				width - rightMargin,
				topPanelTop,
			);
		}

		// Top series
		const topCoords: Array<[number, number]> = primaryPoints.map((pt) => [
			scaleX(pt.x),
			scaleTopY(pt.y),
		]);
		if (topCoords.length >= 2) {
			svg.appendChild(
				svgEl("path", {
					d: buildLinePath(topCoords),
					fill: "none",
					stroke: "var(--color-task-default)",
					"stroke-width": "2.2",
					"stroke-linejoin": "round",
					"stroke-linecap": "round",
					"data-chart-layer": "series",
				}),
			);
		}
		if (primaryMa30.length >= 2) {
			svg.appendChild(
				svgEl("path", {
					d: buildLinePath(
						primaryMa30.map((pt) => [scaleX(pt.x), scaleTopY(pt.y)]),
					),
					fill: "none",
					stroke: "var(--color-category-default)",
					"stroke-width": "1.5",
					"stroke-opacity": "0.85",
					"data-chart-layer": "ma30",
				}),
			);
		}
		if (primaryMa7.length >= 2) {
			svg.appendChild(
				svgEl("path", {
					d: buildLinePath(
						primaryMa7.map((pt) => [scaleX(pt.x), scaleTopY(pt.y)]),
					),
					fill: "none",
					stroke: "var(--color-project-default)",
					"stroke-width": "1.5",
					"stroke-opacity": "0.9",
					"data-chart-layer": "ma7",
				}),
			);
		}
		if (this._state.trendline && primaryTrend) {
			const clipped = clipSegmentToYBounds(
				primaryTrend.startX,
				primaryTrend.startY,
				primaryTrend.endX,
				primaryTrend.endY,
				topYAxis.min,
				topYAxis.max,
			);
			if (clipped) {
				svg.appendChild(
					svgEl("line", {
						x1: scaleX(clipped.x1).toFixed(1),
						y1: scaleTopY(clipped.y1).toFixed(1),
						x2: scaleX(clipped.x2).toFixed(1),
						y2: scaleTopY(clipped.y2).toFixed(1),
						stroke: "var(--color-page-default)",
						"stroke-width": "1.75",
						"stroke-dasharray": "6 4",
						"data-chart-layer": "trendline",
					}),
				);
			}
		}

		// Bottom panel rendering
		const bottomCoordsByRowKey = new Map<string, [number, number]>();
		const bottomBucketReadout = new Map<
			string,
			{ cx: number; cy: number; display: string; label: string; color: string }
		>();
		const appendEmptyBottomNotice = () => {
			svg.appendChild(
				svgEl("rect", {
					x: leftMargin,
					y: bottomPanelTop,
					width: plotW,
					height: bottomPanelH,
					rx: "4",
					fill: "color-mix(in oklab, var(--color-base-bg) 55%, transparent)",
					stroke:
						"color-mix(in oklab, var(--color-base-light) 60%, transparent)",
					"stroke-dasharray": "4 3",
				}),
			);
			const msg = svgEl("text", {
				x: (leftMargin + plotW / 2).toFixed(1),
				y: (bottomPanelTop + bottomPanelH / 2).toFixed(1),
				"text-anchor": "middle",
				"dominant-baseline": "middle",
				fill: "var(--color-base-medium)",
				"font-size": "11.5",
				"font-style": "italic",
			});
			msg.textContent = `No ${compare.title} values in the active window`;
			svg.appendChild(msg);
		};

		if (compare.mode === "numeric" || compare.mode === "time") {
			if (secondaryNumericPoints.length === 0 || !botNumericYAxis) {
				appendEmptyBottomNotice();
			} else {
				const botYAxis = botNumericYAxis;
				const scaleBotY = (y: number): number =>
					bottomPanelTop +
					bottomPanelH -
					((y - botYAxis.min) / Math.max(1e-9, botYAxis.max - botYAxis.min)) *
						bottomPanelH;

				this._appendYAxis(
					svg,
					botYAxis.ticks,
					scaleBotY,
					leftMargin,
					width - rightMargin,
				);

				const botCoords: Array<[number, number]> = secondaryNumericPoints.map(
					(pt) => {
						const coord: [number, number] = [scaleX(pt.x), scaleBotY(pt.y)];
						bottomCoordsByRowKey.set(pt.rowKey, coord);
						if (effectiveRollup !== "raw") {
							const bk =
								effectiveRollup === "weekly"
									? pt.isoDate
									: pt.isoDate.slice(0, 7);
							bottomBucketReadout.set(bk, {
								cx: coord[0],
								cy: coord[1],
								display: formatChartValue(
									pt.y,
									compare.mode as "numeric" | "time",
								),
								label: pt.dateRange ?? pt.label,
								color: "var(--color-page-default)",
							});
						}
						return coord;
					},
				);
				if (botCoords.length >= 2) {
					svg.appendChild(
						svgEl("path", {
							d: buildLinePath(botCoords),
							fill: "none",
							stroke: "var(--color-page-default)",
							"stroke-width": "2.1",
							"stroke-linejoin": "round",
							"stroke-linecap": "round",
							"data-chart-layer": "compare-series",
						}),
					);
				}
				if (secondaryNumericMa30.length >= 2) {
					svg.appendChild(
						svgEl("path", {
							d: buildLinePath(
								secondaryNumericMa30.map((pt) => [
									scaleX(pt.x),
									scaleBotY(pt.y),
								]),
							),
							fill: "none",
							stroke: "var(--color-category-default)",
							"stroke-width": "1.5",
							"stroke-opacity": "0.8",
							"data-chart-layer": "compare-ma30",
						}),
					);
				}
				if (secondaryNumericMa7.length >= 2) {
					svg.appendChild(
						svgEl("path", {
							d: buildLinePath(
								secondaryNumericMa7.map((pt) => [
									scaleX(pt.x),
									scaleBotY(pt.y),
								]),
							),
							fill: "none",
							stroke: "var(--color-project-default)",
							"stroke-width": "1.5",
							"stroke-opacity": "0.85",
							"data-chart-layer": "compare-ma7",
						}),
					);
				}
				if (this._state.trendline && secondaryNumericTrend) {
					const clipped = clipSegmentToYBounds(
						secondaryNumericTrend.startX,
						secondaryNumericTrend.startY,
						secondaryNumericTrend.endX,
						secondaryNumericTrend.endY,
						botNumericYAxis.min,
						botNumericYAxis.max,
					);
					if (clipped) {
						svg.appendChild(
							svgEl("line", {
								x1: scaleX(clipped.x1).toFixed(1),
								y1: scaleBotY(clipped.y1).toFixed(1),
								x2: scaleX(clipped.x2).toFixed(1),
								y2: scaleBotY(clipped.y2).toFixed(1),
								stroke: "var(--color-category-default)",
								"stroke-width": "1.6",
								"stroke-dasharray": "5 4",
								"data-chart-layer": "compare-trendline",
							}),
						);
					}
				}
				const r = secondaryNumericPoints.length <= 45 ? 3.25 : 2.3;
				for (let i = 0; i < secondaryNumericPoints.length; i++) {
					const pt = secondaryNumericPoints[i];
					const coord = botCoords[i];
					if (!pt || !coord) continue;
					svg.appendChild(
						svgEl("circle", {
							cx: coord[0].toFixed(1),
							cy: coord[1].toFixed(1),
							r: r.toFixed(1),
							fill: "var(--color-surface)",
							stroke: "var(--color-page-default)",
							"stroke-width": "1.6",
							"data-chart-compare-point": "true",
						}),
					);
				}
			}
		} else if (compare.mode === "boolean") {
			if (effectiveRollup === "raw") {
				if (secondaryBoolRaw.length === 0) {
					appendEmptyBottomNotice();
				} else {
					const trueY = bottomPanelTop + bottomPanelH * 0.3;
					const falseY = bottomPanelTop + bottomPanelH * 0.72;
					// Lane guide lines & True/False labels
					for (const lane of [
						{ y: trueY, label: "True", color: "var(--color-project-dark)" },
						{ y: falseY, label: "False", color: "var(--color-base-medium)" },
					]) {
						svg.appendChild(
							svgEl("line", {
								x1: leftMargin,
								y1: lane.y.toFixed(1),
								x2: width - rightMargin,
								y2: lane.y.toFixed(1),
								stroke:
									"color-mix(in oklab, var(--color-base-light) 55%, transparent)",
								"stroke-width": "1",
							}),
						);
						const lbl = svgEl("text", {
							x: leftMargin - 8,
							y: lane.y.toFixed(1),
							"text-anchor": "end",
							"dominant-baseline": "middle",
							fill: lane.color,
							"font-size": "10.5",
							"font-weight": "600",
						});
						lbl.textContent = lane.label;
						svg.appendChild(lbl);
					}
					const r = secondaryBoolRaw.length <= 50 ? 4.2 : 3.2;
					for (const pt of secondaryBoolRaw) {
						const cx = scaleX(pt.x);
						const cy = pt.value ? trueY : falseY;
						bottomCoordsByRowKey.set(pt.rowKey, [cx, cy]);
						svg.appendChild(
							createMarkerElement(pt.value ? "circle" : "square", cx, cy, r, {
								fill: pt.value
									? "var(--color-project-default)"
									: "var(--color-surface)",
								stroke: pt.value
									? "var(--color-project-dark)"
									: "var(--color-delete-default)",
								"stroke-width": "1.6",
								"data-chart-compare-point": "true",
							}),
						);
					}
				}
			} else if (secondaryBoolBuckets && secondaryBoolBuckets.totalCount > 0) {
				const scaleBotY = (v: number): number =>
					bottomPanelTop + bottomPanelH - (v / 100) * bottomPanelH;
				this._appendYAxis(
					svg,
					[
						{ value: 0, label: "0%" },
						{ value: 50, label: "50%" },
						{ value: 100, label: "100%" },
					],
					scaleBotY,
					leftMargin,
					width - rightMargin,
				);
				const barW = Math.max(
					4,
					Math.min(
						26,
						(plotW / Math.max(1, secondaryBoolBuckets.buckets.length)) * 0.58,
					),
				);
				for (const b of secondaryBoolBuckets.buckets) {
					if (b.total <= 0) continue;
					const cx = scaleX(
						bucketCenterMs(b.key, secondaryBoolBuckets.resolvedBucketMode),
					);
					const barY = scaleBotY(b.rate);
					const barH = Math.max(3, bottomPanelTop + bottomPanelH - barY);
					bottomBucketReadout.set(b.key, {
						cx,
						cy: barY,
						display: `${formatAggregationNumber(b.rate)}% (${b.checked}/${b.total})`,
						label: b.dateRange,
						color: "var(--color-project-default)",
					});
					svg.appendChild(
						svgEl("rect", {
							x: (cx - barW / 2).toFixed(1),
							y: barY.toFixed(1),
							width: barW.toFixed(1),
							height: barH.toFixed(1),
							rx: "2.5",
							fill:
								b.checked > 0
									? "var(--color-project-default)"
									: "color-mix(in oklab, var(--color-delete-default) 55%, var(--color-base-medium))",
							"data-chart-compare-bar": "true",
						}),
					);
				}
			} else {
				appendEmptyBottomNotice();
			}
		} else if (compare.mode === "categorical") {
			if (
				effectiveRollup === "raw" &&
				secondaryCatRaw &&
				secondaryCatRaw.points.length > 0
			) {
				const midY = bottomPanelTop + bottomPanelH * 0.5;
				svg.appendChild(
					svgEl("line", {
						x1: leftMargin,
						y1: midY.toFixed(1),
						x2: width - rightMargin,
						y2: midY.toFixed(1),
						stroke:
							"color-mix(in oklab, var(--color-base-light) 55%, transparent)",
						"stroke-width": "1",
					}),
				);
				const r = secondaryCatRaw.points.length <= 50 ? 4.4 : 3.2;
				for (const pt of secondaryCatRaw.points) {
					const cx = scaleX(pt.x);
					bottomCoordsByRowKey.set(pt.rowKey, [cx, midY]);
					const dimmed =
						!phaseData &&
						this._soloCategory !== null &&
						pt.value !== this._soloCategory;
					svg.appendChild(
						createMarkerElement(pt.style.shape, cx, midY, r, {
							fill: pt.style.color,
							stroke: "var(--color-surface)",
							"stroke-width": "1.2",
							opacity: dimmed ? "0.15" : "0.95",
							"data-chart-compare-point": "true",
							"data-category": pt.value,
						}),
					);
				}
			} else if (
				secondaryCatStacked &&
				secondaryCatStacked.buckets.length > 0
			) {
				const maxTotal = Math.max(
					1,
					...secondaryCatStacked.buckets.map((b) => b.total),
				);
				const botYAxis = computeNiceTicks(0, maxTotal, 3);
				const yMax = Math.max(1, botYAxis.max);
				const scaleBotY = (v: number): number =>
					bottomPanelTop + bottomPanelH - (v / yMax) * bottomPanelH;
				this._appendYAxis(
					svg,
					botYAxis.ticks.filter((t) => Number.isInteger(t.value)),
					scaleBotY,
					leftMargin,
					width - rightMargin,
				);
				const barW = Math.max(
					4,
					Math.min(
						26,
						(plotW / Math.max(1, secondaryCatStacked.buckets.length)) * 0.58,
					),
				);
				for (const b of secondaryCatStacked.buckets) {
					if (b.total <= 0) continue;
					const cx = scaleX(
						bucketCenterMs(b.key, secondaryCatStacked.resolvedBucketMode),
					);
					let acc = 0;
					for (let segIdx = 0; segIdx < b.segments.length; segIdx++) {
						const seg = b.segments[segIdx];
						if (!seg) continue;
						const segTop = scaleBotY(acc + seg.count);
						const segBot = scaleBotY(acc);
						acc += seg.count;
						const dimmed =
							!phaseData &&
							this._soloCategory !== null &&
							seg.label !== this._soloCategory;
						const overlap = segIdx > 0 && !dimmed ? 0.6 : 0;
						const segH = Math.max(1.5, segBot - segTop) + overlap;
						const isTop = acc === b.total;
						svg.appendChild(
							isTop
								? svgEl("path", {
										d: buildTopRoundedRectPath(
											cx - barW / 2,
											segTop,
											barW,
											segH,
											2.5,
										),
										fill: seg.style.color,
										opacity: dimmed ? "0.18" : "1",
										"data-chart-compare-bar": "true",
										"data-category": seg.label,
									})
								: svgEl("rect", {
										x: (cx - barW / 2).toFixed(1),
										y: segTop.toFixed(1),
										width: barW.toFixed(1),
										height: segH.toFixed(1),
										fill: seg.style.color,
										opacity: dimmed ? "0.18" : "1",
										"data-chart-compare-bar": "true",
										"data-category": seg.label,
									}),
						);
					}
					bottomBucketReadout.set(b.key, {
						cx,
						cy: scaleBotY(b.total),
						display: b.segments
							.slice(0, 2)
							.map((s) => `${s.label} (${s.count})`)
							.join(", "),
						label: b.dateRange,
						color: b.segments[0]?.style.color ?? "var(--color-page-default)",
					});
				}
			} else {
				appendEmptyBottomNotice();
			}
		} else if (secondaryCadence) {
			const maxCount = Math.max(
				1,
				...secondaryCadence.buckets.map((b) => b.count),
			);
			const botYAxis = computeNiceTicks(0, maxCount, 3);
			const yMax = Math.max(1, botYAxis.max);
			const scaleBotY = (v: number): number =>
				bottomPanelTop + bottomPanelH - (v / yMax) * bottomPanelH;
			const intTicks = botYAxis.ticks.filter((t) => Number.isInteger(t.value));
			this._appendYAxis(
				svg,
				intTicks.length >= 2 ? intTicks : botYAxis.ticks,
				scaleBotY,
				leftMargin,
				width - rightMargin,
			);
			const barW = Math.max(
				4,
				Math.min(
					26,
					(plotW / Math.max(1, secondaryCadence.buckets.length)) * 0.58,
				),
			);
			for (const b of secondaryCadence.buckets) {
				const cx = scaleX(
					bucketCenterMs(b.key, secondaryCadence.resolvedBucketMode),
				);
				const barY = scaleBotY(b.count);
				const barH =
					b.count > 0 ? Math.max(3, bottomPanelTop + bottomPanelH - barY) : 2;
				bottomBucketReadout.set(b.key, {
					cx,
					cy: barY,
					display: `${b.count} ${b.count === 1 ? "completion" : "completions"}`,
					label: b.dateRange,
					color: "var(--color-page-default)",
				});
				svg.appendChild(
					svgEl("rect", {
						x: (cx - barW / 2).toFixed(1),
						y: (b.count > 0 ? barY : bottomPanelTop + bottomPanelH - 2).toFixed(
							1,
						),
						width: barW.toFixed(1),
						height: barH.toFixed(1),
						rx: "2.5",
						fill:
							b.count > 0
								? "var(--color-page-default)"
								: "color-mix(in oklab, var(--color-base-light) 55%, transparent)",
						"data-chart-compare-bar": "true",
					}),
				);
			}
		}

		// Shared X axis at bottom of SVG
		const maxXTicks = width < 440 ? 3 : width < 680 ? 5 : 6;
		const xTicks = singleX
			? [
					{
						value: primaryPoints[0]?.x ?? minX,
						label: primaryPoints[0]?.label ?? "",
					},
				]
			: computeDateTicks(minX, maxX, maxXTicks);
		this._appendXAxisTicks(
			svg,
			xTicks,
			scaleX,
			bottomPanelTop + bottomPanelH,
			leftMargin,
			width - rightMargin,
		);

		// Linked crosshair + lag partner marker + halos
		const crosshair = svgEl("line", {
			x1: "0",
			y1: topPanelTop,
			x2: "0",
			y2: bottomPanelTop + bottomPanelH,
			stroke: "color-mix(in oklab, var(--color-base-medium) 45%, transparent)",
			"stroke-width": "1",
			"stroke-dasharray": "3 3",
			visibility: "hidden",
			"pointer-events": "none",
			"data-role": "chart-crosshair",
		});
		const lagHairline = svgEl("line", {
			x1: "0",
			y1: bottomPanelTop,
			x2: "0",
			y2: bottomPanelTop + bottomPanelH,
			stroke: "var(--color-page-default)",
			"stroke-width": "1.25",
			"stroke-dasharray": "2 2",
			visibility: "hidden",
			"pointer-events": "none",
			"data-role": "chart-lag-crosshair",
		});
		const topHalo = svgEl("circle", {
			cx: "0",
			cy: "0",
			r: "7",
			fill: "color-mix(in oklab, var(--color-task-default) 20%, transparent)",
			stroke: "var(--color-task-default)",
			"stroke-width": "1.5",
			visibility: "hidden",
			"pointer-events": "none",
			"data-role": "chart-active-halo",
		});
		const botHalo = svgEl("circle", {
			cx: "0",
			cy: "0",
			r: "7",
			fill: "color-mix(in oklab, var(--color-page-default) 20%, transparent)",
			stroke: "var(--color-page-default)",
			"stroke-width": "1.5",
			visibility: "hidden",
			"pointer-events": "none",
			"data-role": "chart-compare-halo",
		});
		svg.append(crosshair, lagHairline, topHalo, botHalo);

		// Sorted bucket keys for lagged bucket lookups
		const sortedBucketKeys =
			effectiveRollup !== "raw"
				? Array.from(
						new Set([
							...primaryPoints.map((pt) =>
								effectiveRollup === "weekly"
									? pt.isoDate
									: pt.isoDate.slice(0, 7),
							),
							...bottomBucketReadout.keys(),
						]),
					).sort()
				: [];

		// Focusable primary points driving the synchronized tooltip
		const baseRadius = primaryPoints.length <= 45 ? 3.5 : 2.5;
		const pointEls: SVGCircleElement[] = [];
		let activeIndex = -1;

		const activatePoint = (index: number, announce = false) => {
			const pt = primaryPoints[index];
			const coord = topCoords[index];
			if (!pt || !coord) return;
			activeIndex = index;
			const [cx, cy] = coord;

			crosshair.setAttribute("x1", cx.toFixed(1));
			crosshair.setAttribute("x2", cx.toFixed(1));
			crosshair.setAttribute("visibility", "visible");
			topHalo.setAttribute("cx", cx.toFixed(1));
			topHalo.setAttribute("cy", cy.toFixed(1));
			topHalo.setAttribute("visibility", "visible");

			const lines: TooltipLine[] = [
				{
					label: primary.title,
					value: formatChartValue(pt.y, primaryMode),
					swatch: "var(--color-task-default)",
				},
			];

			// Find paired secondary point/readout respecting lag
			let secCoord: [number, number] | null = null;
			let secDisplay = "—";
			let secDateNote: string | null = null;
			let secColor = "var(--color-page-default)";

			if (effectiveRollup === "raw") {
				const pairedKey =
					lagLinks.primaryToSecondary.get(pt.rowKey) ??
					(lag === 0 ? pt.rowKey : undefined);
				if (pairedKey) {
					const info = secondaryPointsByKey.get(pairedKey);
					const bc = bottomCoordsByRowKey.get(pairedKey);
					if (info) {
						secDisplay = info.display;
						secColor = info.color;
						if (lag !== 0) {
							secDateNote = info.label;
						}
					}
					if (bc) secCoord = bc;
				}
			} else {
				const pk =
					effectiveRollup === "weekly" ? pt.isoDate : pt.isoDate.slice(0, 7);
				const pkIdx = sortedBucketKeys.indexOf(pk);
				const sk = pkIdx >= 0 ? sortedBucketKeys[pkIdx - lag] : undefined;
				const info = sk ? bottomBucketReadout.get(sk) : undefined;
				if (info) {
					secDisplay = info.display;
					secColor = info.color;
					secCoord = [info.cx, info.cy];
					if (lag !== 0) secDateNote = info.label;
				}
			}

			if (secCoord) {
				botHalo.setAttribute("cx", secCoord[0].toFixed(1));
				botHalo.setAttribute("cy", secCoord[1].toFixed(1));
				botHalo.setAttribute("stroke", secColor);
				botHalo.setAttribute("visibility", "visible");
				if (Math.abs(secCoord[0] - cx) >= 2) {
					lagHairline.setAttribute("x1", secCoord[0].toFixed(1));
					lagHairline.setAttribute("x2", secCoord[0].toFixed(1));
					lagHairline.setAttribute("visibility", "visible");
				} else {
					lagHairline.setAttribute("visibility", "hidden");
				}
			} else {
				botHalo.setAttribute("visibility", "hidden");
				lagHairline.setAttribute("visibility", "hidden");
			}

			lines.push({
				label: secDateNote
					? `${compare.title} (${secDateNote})`
					: compare.title,
				value: secDisplay,
				swatch: secColor,
			});

			if (phaseGroup) {
				const row = this._rowMap.get(pt.rowKey);
				const phaseVal = row ? extractGroupLabel(row, phaseGroup) : null;
				if (phaseVal) {
					const matchingBand = phaseData?.bands.find(
						(b) => pt.x >= b.startX && pt.x <= b.endX,
					);
					lines.push({
						label: phaseGroup.title,
						value: phaseVal,
						swatch: matchingBand?.style.color,
					});
				}
			}

			const canInspect =
				effectiveRollup === "raw" &&
				Boolean(this._onSelectRow) &&
				this._rowMap.has(pt.rowKey);

			this._showTooltip(
				{
					title: pt.dateRange ?? pt.label,
					badge:
						pt.current && effectiveRollup === "raw" ? "Current" : undefined,
					lines,
					hint: canInspect ? "Click to inspect completion" : undefined,
				},
				cx,
				cy,
				width,
				totalHeight,
			);

			if (announce) {
				this._announce(
					`${pt.dateRange ?? pt.label}: ${primary.title} ${formatChartValue(pt.y, primaryMode)}, ${compare.title} ${secDisplay}`,
				);
			}
		};

		const clearActive = () => {
			activeIndex = -1;
			crosshair.setAttribute("visibility", "hidden");
			lagHairline.setAttribute("visibility", "hidden");
			topHalo.setAttribute("visibility", "hidden");
			botHalo.setAttribute("visibility", "hidden");
			this._hideTooltip();
		};

		const inspectPoint = (index: number) => {
			if (effectiveRollup !== "raw" || !this._onSelectRow) return;
			const pt = primaryPoints[index];
			if (!pt) return;
			const row = this._rowMap.get(pt.rowKey);
			if (row) this._onSelectRow(row);
		};

		const canInspectStacked =
			effectiveRollup === "raw" && Boolean(this._onSelectRow);
		for (let i = 0; i < primaryPoints.length; i++) {
			const pt = primaryPoints[i];
			const coord = topCoords[i];
			if (!pt || !coord) continue;
			const canInspect = canInspectStacked && this._rowMap.has(pt.rowKey);
			const circle = svgEl("circle", {
				cx: coord[0].toFixed(1),
				cy: coord[1].toFixed(1),
				r: baseRadius.toFixed(1),
				fill:
					pt.current && effectiveRollup === "raw"
						? "var(--color-task-solid)"
						: "var(--color-surface)",
				stroke: "var(--color-task-default)",
				"stroke-width": "1.75",
				tabindex: "0",
				role: "button",
				"aria-label": `${pt.dateRange ?? pt.label}: ${primary.title} ${formatChartValue(pt.y, primaryMode)}`,
				"data-chart-focusable": "true",
				"data-chart-clickable": canInspect ? "true" : "false",
				"data-chart-point": "true",
				"data-point-index": String(i),
			});
			circle.addEventListener("mouseenter", () => activatePoint(i));
			circle.addEventListener("focus", () => activatePoint(i, true));
			circle.addEventListener("blur", () => {
				if (activeIndex === i) clearActive();
			});
			circle.addEventListener("click", (event) => {
				event.stopPropagation();
				activatePoint(i);
				inspectPoint(i);
			});
			bindInteractivePointKeyboard(circle, i, pointEls, () => inspectPoint(i));
			pointEls.push(circle);
			svg.appendChild(circle);
		}

		svg.addEventListener("pointermove", (event) => {
			const rect = svg.getBoundingClientRect();
			if (rect.width <= 0) return;
			const svgX = ((event.clientX - rect.left) / rect.width) * width;
			if (svgX < leftMargin - 8 || svgX > width - rightMargin + 8) {
				clearActive();
				return;
			}
			let nearest = 0;
			let minDist = Infinity;
			for (let i = 0; i < topCoords.length; i++) {
				const dist = Math.abs((topCoords[i] as [number, number])[0] - svgX);
				if (dist < minDist) {
					minDist = dist;
					nearest = i;
				}
			}
			activatePoint(nearest);
		});
		svg.addEventListener("pointerleave", () => clearActive());
		svg.addEventListener("click", () => {
			if (activeIndex >= 0) inspectPoint(activeIndex);
		});

		this._svgHostEl.replaceChildren(svg);

		// Legend
		this._legendEl.replaceChildren();
		const left = document.createElement("div");
		left.className = "flex flex-wrap items-center gap-x-3 gap-y-1.5";
		const addLineSwatch = (label: string, color: string) => {
			const item = document.createElement("span");
			item.className = "inline-flex items-center gap-1.5";
			const line = document.createElement("span");
			line.setAttribute("aria-hidden", "true");
			line.className = "inline-block w-4 shrink-0";
			line.style.borderTop = `2px solid ${color}`;
			const text = document.createElement("span");
			text.textContent = label;
			item.append(line, text);
			left.appendChild(item);
		};
		addLineSwatch(`A: ${primary.title}`, "var(--color-task-default)");
		addLineSwatch(`B: ${compare.title}`, "var(--color-page-default)");

		if (phaseData && phaseData.categories.length > 0) {
			this._appendInteractiveCategoryButtons(
				left,
				phaseData.categories.map((style) => ({
					label: style.label,
					style,
					variant: "band",
				})),
			);
		} else if (secondaryCatRaw && secondaryCatRaw.categories.length > 0) {
			this._appendInteractiveCategoryButtons(
				left,
				secondaryCatRaw.categories.map((style) => ({
					label: style.label,
					style,
					variant: "dot",
				})),
			);
		} else if (
			secondaryCatStacked &&
			secondaryCatStacked.categories.length > 0
		) {
			this._appendInteractiveCategoryButtons(
				left,
				secondaryCatStacked.categories.map((style) => ({
					label: style.label,
					style,
					variant: "bar",
				})),
			);
		}

		this._legendEl.appendChild(left);
		const notes: string[] = [];
		if (lagNote) notes.push(`Aligned: ${lagNote}`);
		if (this._soloCategory) {
			notes.push(`Highlighting ${this._soloCategory} · click again for all`);
		}
		this._appendLegendRight(notes);
	}

	_renderScatterChart(
		primary: ChartMetricOption,
		primaryCol: ChartColumn,
		primaryMode: "numeric" | "time",
		compare: ChartMetricOption,
		compareCol: ChartColumn,
		compareMode: "numeric" | "time",
		group: ChartGroupOption | null,
	) {
		const lag = this._state.compareLag;
		const pairs = alignNumericComparisonPairs(
			this._window.rows,
			primaryCol,
			primaryMode,
			compareCol,
			compareMode,
			{
				rollup: this._state.rollup,
				reducer: this._state.reducer,
				lag,
				group,
			},
		);

		if (pairs.length === 0) {
			this._renderEmpty(
				`No paired values for ${primary.title} and ${compare.title} in the current window.`,
			);
			return;
		}

		const lagNote =
			lag !== 0
				? this._lagSummaryText(primary.title, compare.title, lag, compare)
				: undefined;

		// Assign category styles if Shade by is active
		let categories: CategoryStyle[] = [];
		let resolveGroupLabel: (raw: string) => string = (raw) => raw;
		let styleMap = new Map<string, CategoryStyle>();
		if (group !== null) {
			const counts = new Map<string, number>();
			for (const pair of pairs) {
				if (pair.groupLabel !== null) {
					counts.set(pair.groupLabel, (counts.get(pair.groupLabel) ?? 0) + 1);
				}
			}
			const assigned = assignCategoryStyles(counts, {
				maxCategories: 6,
				isBoolean: group.kind === "boolean",
			});
			categories = assigned.styles;
			styleMap = assigned.styleMap;
			resolveGroupLabel = assigned.resolveLabel;
		}

		const activePairs =
			this._soloCategory !== null && group !== null
				? pairs.filter(
						(p) =>
							p.groupLabel !== null &&
							resolveGroupLabel(p.groupLabel) === this._soloCategory,
					)
				: pairs;
		const corr = computePearsonCorrelation(activePairs);

		let sumX = 0;
		let sumY = 0;
		for (const p of activePairs) {
			sumX += p.x;
			sumY += p.y;
		}
		const avgX = activePairs.length > 0 ? sumX / activePairs.length : null;
		const avgY = activePairs.length > 0 ? sumY / activePairs.length : null;

		this._renderKpis([
			{
				label: "Correlation",
				value: formatCorrelationValue(corr),
				subtext: formatCorrelationSubtext(corr),
				tone: corr && Math.abs(corr.r) >= 0.4 ? "accent" : "default",
			},
			{
				label: "Paired",
				value: activePairs.length.toLocaleString("en-US"),
				subtext:
					lagNote ??
					(this._soloCategory ? `in ${this._soloCategory}` : "shared entries"),
				tone: lag !== 0 ? "page" : "default",
			},
			{
				label: `${primary.title} Avg`,
				value: avgX !== null ? formatChartValue(avgX, primaryMode) : "—",
				subtext: "X-axis",
			},
			{
				label: `${compare.title} Avg`,
				value: avgY !== null ? formatChartValue(avgY, compareMode) : "—",
				subtext: "Y-axis",
			},
		]);

		let minX = Infinity;
		let maxX = -Infinity;
		let minY = Infinity;
		let maxY = -Infinity;
		for (const pt of pairs) {
			if (pt.x < minX) minX = pt.x;
			if (pt.x > maxX) maxX = pt.x;
			if (pt.y < minY) minY = pt.y;
			if (pt.y > maxY) maxY = pt.y;
		}
		if (this._state.trendline && corr) {
			[minY, maxY] = includeTrendInYDomain(minY, maxY, corr.startY, corr.endY);
		}

		const xAxis =
			primaryMode === "time"
				? computeTimeTicks(minX, maxX, 5)
				: computeNiceTicks(minX, maxX, 5);
		const yAxis =
			compareMode === "time"
				? computeTimeTicks(minY, maxY, 5)
				: computeNiceTicks(minY, maxY, 5);

		const width = Math.max(280, this._width);
		const height = width < 480 ? 236 : 276;
		const margin = {
			top: 22,
			right: 20,
			bottom: 44,
			left: computeLeftMargin(yAxis.ticks.map((t) => t.label)),
		};
		const plotW = Math.max(60, width - margin.left - margin.right);
		const plotH = Math.max(60, height - margin.top - margin.bottom);

		const scaleX = (x: number): number =>
			margin.left +
			((x - xAxis.min) / Math.max(1e-9, xAxis.max - xAxis.min)) * plotW;
		const scaleY = (y: number): number =>
			margin.top +
			plotH -
			((y - yAxis.min) / Math.max(1e-9, yAxis.max - yAxis.min)) * plotH;

		const svg = svgEl("svg", {
			viewBox: `0 0 ${width} ${height}`,
			role: "img",
			"aria-label": `Scatter plot of ${primary.title} vs ${compare.title}: ${activePairs.length} pairs, ${formatCorrelationValue(corr)}`,
			class: STYLES.table.history.chartSvg,
		});
		svg.dataset.chartKind = "scatter";

		// Y-axis title & gridlines
		const yTitle = svgEl("text", {
			x: margin.left,
			y: 12,
			fill: "var(--color-page-dark)",
			"font-size": "11",
			"font-weight": "700",
		});
		yTitle.textContent = `Y · ${compare.title}`;
		svg.appendChild(yTitle);

		this._appendYAxis(
			svg,
			yAxis.ticks,
			scaleY,
			margin.left,
			width - margin.right,
		);

		// Vertical gridlines + X ticks
		for (const tick of xAxis.ticks) {
			const tx = scaleX(tick.value);
			svg.appendChild(
				svgEl("line", {
					x1: tx.toFixed(1),
					y1: margin.top,
					x2: tx.toFixed(1),
					y2: margin.top + plotH,
					stroke:
						"color-mix(in oklab, var(--color-base-light) 34%, transparent)",
					"stroke-width": "1",
				}),
			);
		}
		this._appendXAxisTicks(
			svg,
			xAxis.ticks,
			scaleX,
			margin.top + plotH,
			margin.left,
			width - margin.right,
		);

		// X-axis title
		const xTitle = svgEl("text", {
			x: (margin.left + plotW / 2).toFixed(1),
			y: (height - 5).toFixed(1),
			"text-anchor": "middle",
			fill: "var(--color-task-dark)",
			"font-size": "11",
			"font-weight": "700",
		});
		xTitle.textContent = `X · ${primary.title}`;
		svg.appendChild(xTitle);

		// OLS Best-fit regression line
		if (this._state.trendline && corr) {
			const clipped = clipSegmentToYBounds(
				corr.minX,
				corr.startY,
				corr.maxX,
				corr.endY,
				yAxis.min,
				yAxis.max,
			);
			if (clipped) {
				const soloStyle =
					this._soloCategory !== null
						? (styleMap.get(this._soloCategory) ?? null)
						: null;
				svg.appendChild(
					svgEl("line", {
						x1: scaleX(clipped.x1).toFixed(1),
						y1: scaleY(clipped.y1).toFixed(1),
						x2: scaleX(clipped.x2).toFixed(1),
						y2: scaleY(clipped.y2).toFixed(1),
						stroke: soloStyle?.color ?? "var(--color-page-default)",
						"stroke-width": "2",
						"stroke-dasharray": "6 4",
						"stroke-linecap": "round",
						"data-chart-layer": "trendline",
					}),
				);
			}
		}

		// Crosshairs + halo
		const vCross = svgEl("line", {
			x1: "0",
			y1: margin.top,
			x2: "0",
			y2: margin.top + plotH,
			stroke: "color-mix(in oklab, var(--color-base-medium) 40%, transparent)",
			"stroke-width": "1",
			"stroke-dasharray": "3 3",
			visibility: "hidden",
			"pointer-events": "none",
			"data-role": "chart-crosshair",
		});
		const hCross = svgEl("line", {
			x1: margin.left,
			y1: "0",
			x2: width - margin.right,
			y2: "0",
			stroke: "color-mix(in oklab, var(--color-base-medium) 40%, transparent)",
			"stroke-width": "1",
			"stroke-dasharray": "3 3",
			visibility: "hidden",
			"pointer-events": "none",
		});
		const halo = svgEl("circle", {
			cx: "0",
			cy: "0",
			r: "8",
			fill: "color-mix(in oklab, var(--color-task-default) 20%, transparent)",
			stroke: "var(--color-task-default)",
			"stroke-width": "1.5",
			visibility: "hidden",
			"pointer-events": "none",
			"data-role": "chart-active-halo",
		});
		svg.append(vCross, hCross, halo);

		const radius = pairs.length <= 50 ? 4.5 : pairs.length <= 120 ? 3.6 : 2.9;
		const markerEls: SVGElement[] = [];
		const coords: Array<[number, number]> = pairs.map((pt) => [
			scaleX(pt.x),
			scaleY(pt.y),
		]);
		let activeIndex = -1;

		const activateDot = (index: number, announce = false) => {
			const pt = pairs[index];
			const coord = coords[index];
			if (!pt || !coord) return;
			activeIndex = index;
			const [cx, cy] = coord;
			const resolvedGroup =
				pt.groupLabel !== null ? resolveGroupLabel(pt.groupLabel) : null;
			const style = resolvedGroup
				? (styleMap.get(resolvedGroup) ?? null)
				: null;
			const dotColor =
				style?.color ??
				(group !== null
					? "var(--color-base-medium)"
					: "var(--color-task-default)");

			vCross.setAttribute("x1", cx.toFixed(1));
			vCross.setAttribute("x2", cx.toFixed(1));
			vCross.setAttribute("visibility", "visible");
			hCross.setAttribute("y1", cy.toFixed(1));
			hCross.setAttribute("y2", cy.toFixed(1));
			hCross.setAttribute("visibility", "visible");
			halo.setAttribute("cx", cx.toFixed(1));
			halo.setAttribute("cy", cy.toFixed(1));
			halo.setAttribute("stroke", dotColor);
			halo.setAttribute("visibility", "visible");

			const lines: TooltipLine[] = [
				{
					label: primary.title,
					value: formatChartValue(pt.x, primaryMode),
					swatch: "var(--color-task-default)",
				},
				{
					label:
						lag !== 0
							? `${compare.title} (${pt.secondaryPoint.dateRange ?? pt.secondaryPoint.label})`
							: compare.title,
					value: formatChartValue(pt.y, compareMode),
					swatch: "var(--color-page-default)",
				},
			];
			if (group) {
				lines.push({
					label: group.title,
					value: resolvedGroup ?? "Unlabeled",
					swatch: dotColor,
				});
			}

			const canInspect =
				this._state.rollup === "raw" &&
				Boolean(this._onSelectRow) &&
				this._rowMap.has(pt.primaryPoint.rowKey);

			this._showTooltip(
				{
					title: pt.primaryPoint.dateRange ?? pt.primaryPoint.label,
					badge:
						pt.primaryPoint.current && this._state.rollup === "raw"
							? "Current"
							: undefined,
					lines,
					hint: canInspect ? "Click to inspect completion" : undefined,
				},
				cx,
				cy,
				width,
				height,
			);
			if (announce) {
				this._announce(
					`${pt.primaryPoint.dateRange ?? pt.primaryPoint.label}: ${primary.title} ${formatChartValue(pt.x, primaryMode)}, ${compare.title} ${formatChartValue(pt.y, compareMode)}`,
				);
			}
		};

		const clearActive = () => {
			activeIndex = -1;
			vCross.setAttribute("visibility", "hidden");
			hCross.setAttribute("visibility", "hidden");
			halo.setAttribute("visibility", "hidden");
			this._hideTooltip();
		};

		const inspectDot = (index: number) => {
			if (this._state.rollup !== "raw" || !this._onSelectRow) return;
			const pt = pairs[index];
			if (!pt) return;
			const row = this._rowMap.get(pt.primaryPoint.rowKey);
			if (row) this._onSelectRow(row);
		};

		const canInspectScatter =
			this._state.rollup === "raw" && Boolean(this._onSelectRow);
		const unshadedLayer = svgEl("g", {
			"data-chart-layer": "scatter-unshaded",
		});
		const shadedLayer = svgEl("g", { "data-chart-layer": "scatter-points" });
		svg.append(unshadedLayer, shadedLayer);
		for (let i = 0; i < pairs.length; i++) {
			const pt = pairs[i];
			const coord = coords[i];
			if (!pt || !coord) continue;
			const resolvedGroup =
				pt.groupLabel !== null ? resolveGroupLabel(pt.groupLabel) : null;
			const style = resolvedGroup
				? (styleMap.get(resolvedGroup) ?? null)
				: null;
			const isUnshaded = group !== null && style === null;
			const color =
				style?.color ??
				(group !== null
					? "var(--color-base-medium)"
					: "var(--color-task-default)");
			const shape: MarkerShape = style?.shape ?? "circle";
			const dimmed =
				this._soloCategory !== null && resolvedGroup !== this._soloCategory;
			const fillOpacity = dimmed ? "0.14" : isUnshaded ? "0.38" : "0.88";
			const canInspect =
				canInspectScatter && this._rowMap.has(pt.primaryPoint.rowKey);

			const el = createMarkerElement(shape, coord[0], coord[1], radius, {
				fill: color,
				"fill-opacity": fillOpacity,
				stroke: "var(--color-surface)",
				"stroke-width": "1.2",
				tabindex: "0",
				role: "button",
				"aria-label": `${pt.primaryPoint.dateRange ?? pt.primaryPoint.label}: ${primary.title} ${formatChartValue(pt.x, primaryMode)}, ${compare.title} ${formatChartValue(pt.y, compareMode)}`,
				"data-chart-focusable": "true",
				"data-chart-clickable": canInspect ? "true" : "false",
				"data-chart-point": "true",
				"data-category": resolvedGroup ?? "",
				"data-point-index": String(i),
			});
			el.addEventListener("mouseenter", () => activateDot(i));
			el.addEventListener("focus", () => activateDot(i, true));
			el.addEventListener("blur", () => {
				if (activeIndex === i) clearActive();
			});
			el.addEventListener("click", (event) => {
				event.stopPropagation();
				activateDot(i);
				inspectDot(i);
			});
			bindInteractivePointKeyboard(el, i, markerEls, () => inspectDot(i));
			markerEls.push(el);
			(isUnshaded ? unshadedLayer : shadedLayer).appendChild(el);
		}

		// Nearest-2D pointer scrubbing
		svg.addEventListener("pointermove", (event) => {
			const rect = svg.getBoundingClientRect();
			if (rect.width <= 0) return;
			const svgX = ((event.clientX - rect.left) / rect.width) * width;
			const svgY = ((event.clientY - rect.top) / rect.height) * height;
			if (
				svgX < margin.left - 8 ||
				svgX > width - margin.right + 8 ||
				svgY < margin.top - 8 ||
				svgY > margin.top + plotH + 8
			) {
				clearActive();
				return;
			}
			let nearest = -1;
			let minDistSq = Infinity;
			for (let i = 0; i < coords.length; i++) {
				const pt = pairs[i];
				if (this._soloCategory !== null && group !== null) {
					const rg =
						pt?.groupLabel !== null && pt?.groupLabel !== undefined
							? resolveGroupLabel(pt.groupLabel)
							: null;
					if (rg !== this._soloCategory) continue;
				}
				const [cx, cy] = coords[i] as [number, number];
				const dSq = (cx - svgX) ** 2 + (cy - svgY) ** 2;
				if (dSq < minDistSq) {
					minDistSq = dSq;
					nearest = i;
				}
			}
			if (nearest >= 0 && minDistSq <= 36 * 36) {
				activateDot(nearest);
			} else {
				clearActive();
			}
		});
		svg.addEventListener("pointerleave", () => clearActive());
		svg.addEventListener("click", () => {
			if (activeIndex >= 0) inspectDot(activeIndex);
		});

		this._svgHostEl.replaceChildren(svg);
		this._legendEl.replaceChildren();
		const left = document.createElement("div");
		left.className = "flex flex-wrap items-center gap-x-3 gap-y-1.5";
		if (categories.length > 0) {
			this._appendInteractiveCategoryButtons(
				left,
				categories.map((style) => ({
					label: style.label,
					style,
					variant: "dot",
				})),
			);
		} else {
			const dotItem = document.createElement("span");
			dotItem.className = "inline-flex items-center gap-1.5";
			const dot = document.createElement("span");
			dot.setAttribute("aria-hidden", "true");
			dot.className = "inline-block size-2.5 rounded-full";
			dot.style.backgroundColor = "var(--color-task-default)";
			const txt = document.createElement("span");
			txt.textContent = `${primary.title} vs ${compare.title}`;
			dotItem.append(dot, txt);
			left.appendChild(dotItem);
		}
		if (this._state.trendline && corr) {
			const fitItem = document.createElement("span");
			fitItem.className = "inline-flex items-center gap-1.5";
			const dash = document.createElement("span");
			dash.setAttribute("aria-hidden", "true");
			dash.className = "inline-block w-4 shrink-0";
			dash.style.borderTop = "2px dashed var(--color-page-default)";
			const txt = document.createElement("span");
			txt.textContent = `Best fit (${formatCorrelationValue(corr)})`;
			fitItem.append(dash, txt);
			left.appendChild(fitItem);
		}
		this._legendEl.appendChild(left);
		const notes: string[] = [];
		if (lagNote) notes.push(`Aligned: ${lagNote}`);
		if (this._soloCategory) {
			notes.push(`Showing ${this._soloCategory} · click again for all`);
		}
		this._appendLegendRight(notes);
	}

	_renderStackedCategoryBarChart(
		metric: ChartMetricOption,
		group: ChartGroupOption,
		bucketMode: BucketResolution,
		includeUnlabeled: boolean,
	) {
		const stacked = computeStackedCategoryBuckets(
			this._window.rows,
			group,
			bucketMode,
			{ maxCategories: 6, includeUnlabeled },
		);
		if (stacked.buckets.length === 0 || stacked.categories.length === 0) {
			this._renderEmpty(
				`No ${group.title} entries available for a stacked breakdown in the current window.`,
			);
			return;
		}

		const unit = stacked.resolvedBucketMode === "weekly" ? "week" : "month";
		const pluralUnit =
			stacked.resolvedBucketMode === "weekly" ? "weeks" : "months";
		const avgPerBucket =
			stacked.buckets.length > 0
				? (includeUnlabeled ? stacked.totalEntries : stacked.labeledEntries) /
					stacked.buckets.length
				: 0;
		const topCategory = stacked.categories[0];

		this._renderKpis([
			{
				label: metric.mode === "cadence" ? "Completions" : "Responses",
				value: (includeUnlabeled
					? stacked.totalEntries
					: stacked.labeledEntries
				).toLocaleString("en-US"),
				subtext: `across ${stacked.buckets.length} ${pluralUnit}`,
				tone: "accent",
			},
			{
				label: `Avg / ${unit === "week" ? "Week" : "Month"}`,
				value: formatAggregationNumber(avgPerBucket),
				subtext: `by ${group.title}`,
			},
			{
				label: "Peak",
				value: stacked.peakBucket ? `${stacked.peakBucket.total}` : "0",
				subtext: stacked.peakBucket?.label,
				tone: "page",
			},
			{
				label: "Most Common",
				value: topCategory?.label ?? "—",
				subtext: `${stacked.categories.length} groups shown`,
			},
		]);

		const bucketTotals = stacked.buckets.map((b) =>
			this._soloCategory
				? (b.segments.find((s) => s.label === this._soloCategory)?.count ?? 0)
				: b.total,
		);
		const maxCount = Math.max(1, ...bucketTotals);
		const yAxis = computeNiceTicks(0, maxCount, 4);
		const yMax = Math.max(1, yAxis.max);
		const intTicks = yAxis.ticks.filter((t) => Number.isInteger(t.value));
		const shownTicks = intTicks.length >= 2 ? intTicks : yAxis.ticks;

		const width = Math.max(280, this._width);
		const height = width < 480 ? COMPACT_HEIGHT : DESKTOP_HEIGHT;
		const margin = {
			top: 18,
			right: 16,
			bottom: 34,
			left: computeLeftMargin(shownTicks.map((t) => t.label)),
		};
		const plotW = Math.max(60, width - margin.left - margin.right);
		const plotH = Math.max(60, height - margin.top - margin.bottom);
		const scaleY = (v: number): number =>
			margin.top + plotH - (v / yMax) * plotH;

		const svg = svgEl("svg", {
			viewBox: `0 0 ${width} ${height}`,
			role: "img",
			"aria-label": `${metric.title} stacked by ${group.title} per ${unit}`,
			class: STYLES.table.history.chartSvg,
		});
		svg.dataset.chartKind =
			metric.mode === "cadence" ? "cadence-stacked" : "categorical-time";

		this._appendYAxis(
			svg,
			shownTicks,
			scaleY,
			margin.left,
			width - margin.right,
		);

		const buckets = stacked.buckets;
		const slotW = plotW / Math.max(1, buckets.length);
		const barW = Math.max(4, Math.min(34, slotW * 0.64));
		const barEls: SVGElement[] = [];
		const minLabelGap = width < 480 ? 54 : 58;
		let lastLabelX = -Infinity;

		for (let i = 0; i < buckets.length; i++) {
			const b = buckets[i];
			if (!b) continue;
			const centerX = margin.left + slotW * (i + 0.5);
			const x = centerX - barW / 2;
			const visibleSegments = this._soloCategory
				? b.segments.filter((s) => s.label === this._soloCategory)
				: b.segments;
			const visibleTotal = visibleSegments.reduce((sum, s) => sum + s.count, 0);

			let acc = 0;
			const groupEl = svgEl("g", {
				tabindex: "0",
				role: "button",
				"aria-label": `${b.dateRange}: ${visibleTotal} total`,
				"data-chart-focusable": "true",
				"data-chart-bar": "true",
				"data-bar-index": String(i),
			});

			if (visibleTotal > 0) {
				for (let segIdx = 0; segIdx < visibleSegments.length; segIdx++) {
					const seg = visibleSegments[segIdx];
					if (!seg) continue;
					const segTop = scaleY(acc + seg.count);
					const segBot = scaleY(acc);
					acc += seg.count;
					const overlap = segIdx > 0 ? 0.6 : 0;
					const segH = Math.max(2, segBot - segTop) + overlap;
					const isTop = acc === visibleTotal;
					groupEl.appendChild(
						isTop
							? svgEl("path", {
									d: buildTopRoundedRectPath(x, segTop, barW, segH, 2.5),
									fill: seg.style.color,
									"data-category": seg.label,
								})
							: svgEl("rect", {
									x: x.toFixed(1),
									y: segTop.toFixed(1),
									width: barW.toFixed(1),
									height: segH.toFixed(1),
									fill: seg.style.color,
									"data-category": seg.label,
								}),
					);
				}
			} else {
				groupEl.appendChild(
					svgEl("rect", {
						x: x.toFixed(1),
						y: (margin.top + plotH - 2).toFixed(1),
						width: barW.toFixed(1),
						height: "2",
						rx: "1",
						fill: "color-mix(in oklab, var(--color-base-light) 55%, transparent)",
					}),
				);
			}

			const topY = visibleTotal > 0 ? scaleY(visibleTotal) : margin.top + plotH;
			const activate = (announce = false) => {
				groupEl.dataset.active = "true";
				const lines: TooltipLine[] =
					visibleSegments.length > 0
						? visibleSegments.map((seg) => ({
								label: seg.label,
								value: `${seg.count}`,
								swatch: seg.style.color,
							}))
						: [{ label: "Entries", value: "0" }];
				if (visibleSegments.length > 1) {
					lines.push({ label: "Total", value: `${visibleTotal}` });
				}
				this._showTooltip(
					{
						title: b.dateRange,
						lines,
					},
					centerX,
					topY,
					width,
					height,
				);
				if (announce) {
					this._announce(`${b.dateRange}: ${visibleTotal} entries`);
				}
			};
			const deactivate = () => {
				groupEl.dataset.active = "false";
				this._hideTooltip();
			};

			groupEl.addEventListener("mouseenter", () => activate());
			groupEl.addEventListener("mouseleave", deactivate);
			groupEl.addEventListener("focus", () => activate(true));
			groupEl.addEventListener("blur", deactivate);
			bindInteractivePointKeyboard(groupEl, i, barEls);
			barEls.push(groupEl);
			svg.appendChild(groupEl);

			const isFirst = i === 0;
			const isLast = i === buckets.length - 1;
			const farEnough = centerX - lastLabelX >= minLabelGap;
			const roomBeforeLast =
				isLast || margin.left + plotW - slotW * 0.5 - centerX >= minLabelGap;
			if (isFirst || (farEnough && (isLast || roomBeforeLast))) {
				const lbl = svgEl("text", {
					x: centerX.toFixed(1),
					y: margin.top + plotH + 18,
					"text-anchor": "middle",
					fill: "var(--color-base-medium)",
					"font-size": "11",
				});
				lbl.textContent = b.label;
				svg.appendChild(lbl);
				lastLabelX = centerX;
			}
		}

		this._svgHostEl.replaceChildren(svg);
		this._legendEl.replaceChildren();
		const left = document.createElement("div");
		left.className = "flex flex-wrap items-center gap-1.5";
		this._appendInteractiveCategoryButtons(
			left,
			stacked.categories.map((style) => ({
				label: style.label,
				style,
				variant: "bar",
			})),
		);
		this._legendEl.appendChild(left);
		const notes: string[] = [];
		if (this._soloCategory) {
			notes.push(`Showing ${this._soloCategory} · click again for all`);
		}
		this._appendLegendRight(notes);
	}

	_numericAriaSummary(
		title: string,
		mode: "numeric" | "time",
		stats: ReturnType<typeof computeNumericStats>,
		trend: LinearTrendline | null,
	): string {
		if (!stats) return `${title} chart`;
		const base = `${title} over time: ${stats.count} points, latest ${formatChartValue(stats.latest, mode)}, average ${formatChartValue(stats.average, mode)}, range ${formatChartValue(stats.min, mode)} to ${formatChartValue(stats.max, mode)}`;
		return trend
			? `${base}, trend ${formatSignedDelta(trend.delta, mode)}`
			: base;
	}

	_renderNumericLegend(
		metric: ChartMetricOption,
		trend: LinearTrendline | null,
		downsampled: boolean,
		rawCount: number,
		missingCount: number,
		phaseItems?: readonly LegendCategoryItem[],
	) {
		this._legendEl.replaceChildren();
		const left = document.createElement("div");
		left.className = "flex flex-wrap items-center gap-x-4 gap-y-1.5";

		const addSwatch = (label: string, color: string, dashed = false) => {
			const item = document.createElement("span");
			item.className = "inline-flex items-center gap-1.5";
			const line = document.createElement("span");
			line.setAttribute("aria-hidden", "true");
			line.className = "inline-block w-4 shrink-0";
			line.style.borderTop = dashed
				? `2px dashed ${color}`
				: `2px solid ${color}`;
			const text = document.createElement("span");
			text.textContent = label;
			item.append(line, text);
			left.appendChild(item);
		};

		addSwatch(metric.title, "var(--color-task-default)");
		if (this._state.trendline && trend) {
			addSwatch(
				`Trendline (R² ${trend.r2.toFixed(2)})`,
				"var(--color-page-default)",
				true,
			);
		}
		if (this._state.rollup === "raw" && this._state.ma7) {
			addSwatch("7d moving avg", "var(--color-project-default)");
		}
		if (this._state.rollup === "raw" && this._state.ma30) {
			addSwatch("30d moving avg", "var(--color-category-default)");
		}
		if (phaseItems && phaseItems.length > 0) {
			this._appendInteractiveCategoryButtons(left, phaseItems);
		}

		const notes: string[] = [];
		if (missingCount > 0) {
			notes.push(`${missingCount} empty skipped`);
		}
		if (downsampled) {
			notes.push(`Downsampled from ${rawCount.toLocaleString("en-US")} points`);
		}
		if (this._soloCategory) {
			notes.push(`Highlighting ${this._soloCategory} · click again for all`);
		}

		this._legendEl.appendChild(left);
		this._appendLegendRight(notes);
	}

	_renderBooleanChart(metric: ChartMetricOption, column: ChartColumn) {
		const summary: BooleanSeriesSummary = computeBooleanSeries(
			this._window.rows,
			column,
			this._state.bucket,
		);
		if (summary.totalCount === 0) {
			this._renderEmpty(
				`No checked or unchecked entries for ${metric.title} in the current window.`,
			);
			return;
		}

		const rateFmt = formatAggregationPercent(
			summary.checkedCount,
			summary.totalCount,
		);
		this._renderKpis([
			{
				label: "Completion Rate",
				value: rateFmt.compact,
				subtext: `${summary.checkedCount} of ${summary.totalCount}`,
				tone: "accent",
			},
			{
				label: "Completed",
				value: summary.checkedCount.toLocaleString("en-US"),
				subtext: `${summary.uncheckedCount.toLocaleString("en-US")} unchecked`,
			},
			{
				label: "Current Streak",
				value: `${summary.currentStreak}`,
				subtext:
					summary.currentStreak === 1
						? "consecutive entry"
						: "consecutive entries",
				tone: summary.currentStreak > 0 ? "page" : "default",
			},
			{
				label: "Longest Streak",
				value: `${summary.longestStreak}`,
				subtext: "in active window",
			},
		]);

		const yTicks: AxisTick[] = [0, 25, 50, 75, 100].map((v) => ({
			value: v,
			label: `${v}%`,
		}));
		const width = Math.max(280, this._width);
		const height = width < 480 ? COMPACT_HEIGHT : DESKTOP_HEIGHT;
		const margin = {
			top: 18,
			right: 16,
			bottom: 34,
			left: computeLeftMargin(yTicks.map((t) => t.label)),
		};
		const plotW = Math.max(60, width - margin.left - margin.right);
		const plotH = Math.max(60, height - margin.top - margin.bottom);
		const scaleY = (v: number): number =>
			margin.top + plotH - (v / 100) * plotH;

		const svg = svgEl("svg", {
			viewBox: `0 0 ${width} ${height}`,
			role: "img",
			"aria-label": `${metric.title} completion rate: ${rateFmt.compact}, current streak ${summary.currentStreak}, longest streak ${summary.longestStreak}`,
			class: STYLES.table.history.chartSvg,
		});
		svg.dataset.chartKind = "boolean";

		this._appendYAxis(svg, yTicks, scaleY, margin.left, width - margin.right);

		const buckets = summary.buckets;
		const slotW = plotW / Math.max(1, buckets.length);
		const barW = Math.max(4, Math.min(34, slotW * 0.64));
		const barEls: SVGRectElement[] = [];
		const minLabelGap = width < 480 ? 54 : 58;
		let lastLabelX = -Infinity;

		for (let i = 0; i < buckets.length; i++) {
			const b = buckets[i];
			if (!b) continue;
			const centerX = margin.left + slotW * (i + 0.5);
			const x = centerX - barW / 2;

			if (b.total > 0) {
				const barY = scaleY(b.rate);
				const hasChecked = b.checked > 0;
				const barH = hasChecked ? Math.max(4, margin.top + plotH - barY) : 4;
				const drawY = hasChecked ? barY : margin.top + plotH - barH;

				const bar = svgEl("rect", {
					x: x.toFixed(1),
					y: drawY.toFixed(1),
					width: barW.toFixed(1),
					height: barH.toFixed(1),
					rx: hasChecked ? "3" : "2",
					fill: hasChecked
						? "var(--color-project-default)"
						: "color-mix(in oklab, var(--color-delete-default) 55%, var(--color-base-medium))",
					tabindex: "0",
					role: "button",
					"aria-label": `${b.dateRange}: ${formatAggregationNumber(b.rate)}% (${b.checked} of ${b.total})`,
					"data-chart-focusable": "true",
					"data-chart-bar": "true",
					"data-bar-index": String(i),
				});

				const activate = (announce = false) => {
					bar.dataset.active = "true";
					const pctText = `${formatAggregationNumber(b.rate)}%`;
					this._showTooltip(
						{
							title: b.dateRange,
							lines: [
								{
									label: "Rate",
									value: pctText,
									swatch: hasChecked
										? "var(--color-project-default)"
										: "var(--color-delete-default)",
								},
								{
									label: "Completed",
									value: `${b.checked} of ${b.total}`,
								},
							],
						},
						centerX,
						drawY,
						width,
						height,
					);
					if (announce) {
						this._announce(
							`${b.dateRange}: ${pctText}, ${b.checked} of ${b.total}`,
						);
					}
				};
				const deactivate = () => {
					bar.dataset.active = "false";
					this._hideTooltip();
				};

				bar.addEventListener("mouseenter", () => activate());
				bar.addEventListener("mouseleave", deactivate);
				bar.addEventListener("focus", () => activate(true));
				bar.addEventListener("blur", deactivate);
				const focusIdx = barEls.length;
				bindInteractivePointKeyboard(bar, focusIdx, barEls);
				barEls.push(bar);
				svg.appendChild(bar);
			}

			const isFirst = i === 0;
			const isLast = i === buckets.length - 1;
			const farEnough = centerX - lastLabelX >= minLabelGap;
			const roomBeforeLast =
				isLast || margin.left + plotW - slotW * 0.5 - centerX >= minLabelGap;
			if (isFirst || (farEnough && (isLast || roomBeforeLast))) {
				const lbl = svgEl("text", {
					x: centerX.toFixed(1),
					y: margin.top + plotH + 18,
					"text-anchor": "middle",
					fill: "var(--color-base-medium)",
					"font-size": "11",
				});
				lbl.textContent = b.label;
				svg.appendChild(lbl);
				lastLabelX = centerX;
			}
		}

		// Overall average dashed reference line
		const avgY = scaleY(summary.overallRate);
		svg.appendChild(
			svgEl("line", {
				x1: margin.left,
				y1: avgY.toFixed(1),
				x2: width - margin.right,
				y2: avgY.toFixed(1),
				stroke: "var(--color-page-default)",
				"stroke-width": "1.5",
				"stroke-dasharray": "5 4",
				"pointer-events": "none",
				"data-chart-layer": "average-line",
			}),
		);

		this._svgHostEl.replaceChildren(svg);
		this._renderBucketLegend(
			`${summary.resolvedBucketMode === "weekly" ? "Weekly" : "Monthly"} completion rate`,
			"var(--color-project-default)",
			`Overall avg (${rateFmt.compact})`,
			summary.missingCount > 0
				? `${summary.missingCount} empty skipped`
				: undefined,
		);
	}

	_renderCategoricalChart(metric: ChartMetricOption, column: ChartColumn) {
		const dist: CategoricalDistribution = computeCategoricalDistribution(
			this._window.rows,
			column,
		);
		if (dist.items.length === 0) {
			this._renderEmpty(
				`No values recorded for ${metric.title} in the current window.`,
			);
			return;
		}

		const top = dist.items[0];
		const coverage = formatAggregationPercent(
			dist.respondedRows,
			dist.totalRows,
		);
		this._renderKpis([
			{
				label: "Most Common",
				value: top?.label ?? "—",
				subtext: top
					? `${top.count} (${formatAggregationNumber(top.percent)}%)`
					: undefined,
				tone: "accent",
			},
			{
				label: "Unique Values",
				value: dist.uniqueCount.toLocaleString("en-US"),
				subtext: dist.isMultiSelect ? "multi-select" : "options used",
			},
			{
				label: "Responses",
				value: dist.respondedRows.toLocaleString("en-US"),
				subtext: `of ${dist.totalRows.toLocaleString("en-US")} completions`,
			},
			{
				label: "Coverage",
				value: coverage.compact,
				subtext:
					dist.totalRows - dist.respondedRows > 0
						? `${dist.totalRows - dist.respondedRows} empty`
						: "all entries filled",
			},
		]);

		const width = Math.max(280, this._width);
		const rowHeight = 36;
		const padY = 10;
		const height = Math.max(120, dist.items.length * rowHeight + padY * 2);
		const leftCol = width < 460 ? 94 : 132;
		const rightCol = 90;
		const barAreaW = Math.max(60, width - leftCol - rightCol);
		const maxCount = Math.max(1, ...dist.items.map((item) => item.count));

		const svg = svgEl("svg", {
			viewBox: `0 0 ${width} ${height}`,
			role: "img",
			"aria-label": `${metric.title} distribution: ${dist.items.map((it) => `${it.label} ${it.count} (${formatAggregationNumber(it.percent)}%)`).join(", ")}`,
			class: STYLES.table.history.chartSvg,
		});
		svg.dataset.chartKind = "categorical";

		const barEls: SVGRectElement[] = [];

		for (let i = 0; i < dist.items.length; i++) {
			const item = dist.items[i];
			if (!item) continue;
			const rowTop = padY + i * rowHeight;
			const centerY = rowTop + rowHeight / 2;
			const barH = 20;
			const barY = centerY - barH / 2;
			const barW = Math.max(4, (item.count / maxCount) * barAreaW);

			const labelEl = svgEl("text", {
				x: leftCol - 10,
				y: centerY,
				"text-anchor": "end",
				"dominant-baseline": "middle",
				fill: "var(--color-base-dark)",
				"font-size": "12",
				"font-weight": i === 0 ? "600" : "500",
			});
			labelEl.textContent = truncateText(item.label, width < 460 ? 12 : 18);
			svg.appendChild(labelEl);

			// Track
			svg.appendChild(
				svgEl("rect", {
					x: leftCol,
					y: barY,
					width: barAreaW,
					height: barH,
					rx: "4",
					fill: "color-mix(in oklab, var(--color-base-light) 30%, transparent)",
					"pointer-events": "none",
				}),
			);

			const bar = svgEl("rect", {
				x: leftCol,
				y: barY,
				width: barW.toFixed(1),
				height: barH,
				rx: "4",
				fill: item.isOther
					? "var(--color-base-medium)"
					: "var(--color-task-default)",
				"fill-opacity": item.isOther ? "0.65" : i === 0 ? "0.95" : "0.78",
				tabindex: "0",
				role: "button",
				"aria-label": `${item.label}: ${item.count} (${formatAggregationNumber(item.percent)}%)`,
				"data-chart-focusable": "true",
				"data-chart-bar": "true",
				"data-bar-index": String(i),
			});

			const activate = (announce = false) => {
				bar.dataset.active = "true";
				const pct = `${formatAggregationNumber(item.percent)}%`;
				this._showTooltip(
					{
						title: item.label,
						lines: [
							{
								label: "Entries",
								value: item.count.toLocaleString("en-US"),
								swatch: item.isOther
									? "var(--color-base-medium)"
									: "var(--color-task-default)",
							},
							{
								label: "Share",
								value: pct,
							},
						],
					},
					leftCol + Math.min(barW, barAreaW * 0.7),
					centerY,
					width,
					height,
				);
				if (announce) {
					this._announce(`${item.label}: ${item.count}, ${pct}`);
				}
			};
			const deactivate = () => {
				bar.dataset.active = "false";
				this._hideTooltip();
			};

			bar.addEventListener("mouseenter", () => activate());
			bar.addEventListener("mouseleave", deactivate);
			bar.addEventListener("focus", () => activate(true));
			bar.addEventListener("blur", deactivate);
			bindInteractivePointKeyboard(bar, i, barEls);
			barEls.push(bar);
			svg.appendChild(bar);

			const readout = svgEl("text", {
				x: leftCol + barAreaW + 10,
				y: centerY,
				"text-anchor": "start",
				"dominant-baseline": "middle",
				fill: "var(--color-base-medium)",
				"font-size": "11",
				"font-weight": "600",
			});
			readout.textContent = `${item.count} (${formatAggregationNumber(item.percent)}%)`;
			svg.appendChild(readout);
		}

		this._svgHostEl.replaceChildren(svg);
		this._legendEl.replaceChildren();
		const note = document.createElement("span");
		note.className = "text-[11px] text-base-medium";
		note.textContent = dist.isMultiSelect
			? "Percentages reflect share of responded completions (multi-select values may exceed 100%)."
			: `Distribution across ${dist.respondedRows.toLocaleString("en-US")} responded completions.`;
		this._legendEl.appendChild(note);
		this._appendLegendRight();
	}

	_renderCadenceChart(metric: ChartMetricOption) {
		const cadence: CompletionCadenceSummary = computeCompletionCadence(
			this._window.rows,
			this._state.bucket,
		);
		if (cadence.buckets.length === 0) {
			this._renderEmpty("No dated completions available for cadence chart.");
			return;
		}

		const unit = cadence.resolvedBucketMode === "weekly" ? "week" : "month";
		const pluralUnit =
			cadence.resolvedBucketMode === "weekly" ? "weeks" : "months";

		this._renderKpis([
			{
				label: "Completions",
				value: cadence.totalCompletions.toLocaleString("en-US"),
				subtext: "in active window",
				tone: "accent",
			},
			{
				label: `Avg / ${unit === "week" ? "Week" : "Month"}`,
				value: formatAggregationNumber(cadence.avgPerBucket),
				subtext: `across ${cadence.buckets.length} ${pluralUnit}`,
			},
			{
				label: "Peak",
				value: cadence.peakBucket ? `${cadence.peakBucket.count}` : "0",
				subtext: cadence.peakBucket?.label,
				tone: "page",
			},
			{
				label: "Active Span",
				value: `${cadence.spanDays.toLocaleString("en-US")} days`,
				subtext: `${cadence.activeBuckets} of ${cadence.buckets.length} ${pluralUnit} active`,
			},
		]);

		const maxCount = Math.max(1, ...cadence.buckets.map((b) => b.count));
		const yAxis = computeNiceTicks(0, maxCount, 4);
		const yMax = Math.max(1, yAxis.max);
		const integerTicks = yAxis.ticks.filter((t) => Number.isInteger(t.value));
		const shownTicks = integerTicks.length >= 2 ? integerTicks : yAxis.ticks;

		const width = Math.max(280, this._width);
		const height = width < 480 ? COMPACT_HEIGHT : DESKTOP_HEIGHT;
		const margin = {
			top: 18,
			right: 16,
			bottom: 34,
			left: computeLeftMargin(shownTicks.map((t) => t.label)),
		};
		const plotW = Math.max(60, width - margin.left - margin.right);
		const plotH = Math.max(60, height - margin.top - margin.bottom);
		const scaleY = (v: number): number =>
			margin.top + plotH - (v / yMax) * plotH;

		const svg = svgEl("svg", {
			viewBox: `0 0 ${width} ${height}`,
			role: "img",
			"aria-label": `${metric.title}: ${cadence.totalCompletions} completions, averaging ${formatAggregationNumber(cadence.avgPerBucket)} per ${unit}`,
			class: STYLES.table.history.chartSvg,
		});
		svg.dataset.chartKind = "cadence";

		this._appendYAxis(
			svg,
			shownTicks,
			scaleY,
			margin.left,
			width - margin.right,
		);

		const buckets = cadence.buckets;
		const slotW = plotW / Math.max(1, buckets.length);
		const barW = Math.max(4, Math.min(34, slotW * 0.64));
		const barEls: SVGRectElement[] = [];
		const minLabelGap = width < 480 ? 54 : 58;
		let lastLabelX = -Infinity;

		for (let i = 0; i < buckets.length; i++) {
			const b = buckets[i];
			if (!b) continue;
			const centerX = margin.left + slotW * (i + 0.5);
			const x = centerX - barW / 2;
			const barY = scaleY(b.count);
			const barH = Math.max(b.count > 0 ? 3 : 2, margin.top + plotH - barY);

			const bar = svgEl("rect", {
				x: x.toFixed(1),
				y: (b.count > 0 ? barY : margin.top + plotH - 2).toFixed(1),
				width: barW.toFixed(1),
				height: (b.count > 0 ? barH : 2).toFixed(1),
				rx: "3",
				fill:
					b.count > 0
						? "var(--color-task-default)"
						: "color-mix(in oklab, var(--color-base-light) 55%, transparent)",
				tabindex: "0",
				role: "button",
				"aria-label": `${b.dateRange}: ${b.count} ${b.count === 1 ? "completion" : "completions"}`,
				"data-chart-focusable": "true",
				"data-chart-bar": "true",
				"data-bar-index": String(i),
			});

			const activate = (announce = false) => {
				bar.dataset.active = "true";
				const noun = b.count === 1 ? "completion" : "completions";
				this._showTooltip(
					{
						title: b.dateRange,
						lines: [
							{
								label: "Completions",
								value: `${b.count}`,
								swatch: "var(--color-task-default)",
							},
						],
					},
					centerX,
					barY,
					width,
					height,
				);
				if (announce) {
					this._announce(`${b.dateRange}: ${b.count} ${noun}`);
				}
			};
			const deactivate = () => {
				bar.dataset.active = "false";
				this._hideTooltip();
			};

			bar.addEventListener("mouseenter", () => activate());
			bar.addEventListener("mouseleave", deactivate);
			bar.addEventListener("focus", () => activate(true));
			bar.addEventListener("blur", deactivate);
			bindInteractivePointKeyboard(bar, i, barEls);
			barEls.push(bar);
			svg.appendChild(bar);

			const isFirst = i === 0;
			const isLast = i === buckets.length - 1;
			const farEnough = centerX - lastLabelX >= minLabelGap;
			const roomBeforeLast =
				isLast || margin.left + plotW - slotW * 0.5 - centerX >= minLabelGap;
			if (isFirst || (farEnough && (isLast || roomBeforeLast))) {
				const lbl = svgEl("text", {
					x: centerX.toFixed(1),
					y: margin.top + plotH + 18,
					"text-anchor": "middle",
					fill: "var(--color-base-medium)",
					"font-size": "11",
				});
				lbl.textContent = b.label;
				svg.appendChild(lbl);
				lastLabelX = centerX;
			}
		}

		// Average reference line
		const avgY = scaleY(cadence.avgPerBucket);
		svg.appendChild(
			svgEl("line", {
				x1: margin.left,
				y1: avgY.toFixed(1),
				x2: width - margin.right,
				y2: avgY.toFixed(1),
				stroke: "var(--color-page-default)",
				"stroke-width": "1.5",
				"stroke-dasharray": "5 4",
				"pointer-events": "none",
				"data-chart-layer": "average-line",
			}),
		);

		this._svgHostEl.replaceChildren(svg);
		this._renderBucketLegend(
			`Completions per ${unit}`,
			"var(--color-task-default)",
			`Average (${formatAggregationNumber(cadence.avgPerBucket)} / ${unit})`,
		);
	}

	_renderBucketLegend(
		primaryLabel: string,
		primaryColor: string,
		avgLabel: string,
		note?: string,
	) {
		this._legendEl.replaceChildren();
		const left = document.createElement("div");
		left.className = "flex flex-wrap items-center gap-x-4 gap-y-1";

		const barItem = document.createElement("span");
		barItem.className = "inline-flex items-center gap-1.5";
		const box = document.createElement("span");
		box.setAttribute("aria-hidden", "true");
		box.className = "inline-block size-2.5 shrink-0 rounded-xs";
		box.style.backgroundColor = primaryColor;
		const barText = document.createElement("span");
		barText.textContent = primaryLabel;
		barItem.append(box, barText);

		const avgItem = document.createElement("span");
		avgItem.className = "inline-flex items-center gap-1.5";
		const dash = document.createElement("span");
		dash.setAttribute("aria-hidden", "true");
		dash.className = "inline-block w-4 shrink-0";
		dash.style.borderTop = "2px dashed var(--color-page-default)";
		const avgText = document.createElement("span");
		avgText.textContent = avgLabel;
		avgItem.append(dash, avgText);

		left.append(barItem, avgItem);
		this._legendEl.appendChild(left);
		this._appendLegendRight(note ? [note] : []);
	}

	_appendYAxis(
		svg: SVGSVGElement,
		ticks: readonly AxisTick[],
		scaleY: (v: number) => number,
		leftX: number,
		rightX: number,
	) {
		for (let i = 0; i < ticks.length; i++) {
			const tick = ticks[i];
			if (!tick) continue;
			const y = scaleY(tick.value);
			svg.appendChild(
				svgEl("line", {
					x1: leftX,
					y1: y.toFixed(1),
					x2: rightX,
					y2: y.toFixed(1),
					stroke:
						i === 0
							? "color-mix(in oklab, var(--color-base-light) 85%, transparent)"
							: "color-mix(in oklab, var(--color-base-light) 48%, transparent)",
					"stroke-width": "1",
				}),
			);
			const text = svgEl("text", {
				x: leftX - 8,
				y: y.toFixed(1),
				"text-anchor": "end",
				"dominant-baseline": "middle",
				fill: "var(--color-base-medium)",
				"font-size": "11",
			});
			text.textContent = tick.label;
			svg.appendChild(text);
		}
	}

	_appendXAxisTicks(
		svg: SVGSVGElement,
		ticks: readonly AxisTick[],
		scaleX: (x: number) => number,
		baselineY: number,
		leftX: number,
		rightX: number,
	) {
		for (let i = 0; i < ticks.length; i++) {
			const tick = ticks[i];
			if (!tick) continue;
			const x = Math.max(leftX, Math.min(rightX, scaleX(tick.value)));
			const anchor =
				ticks.length === 1
					? "middle"
					: i === 0
						? "start"
						: i === ticks.length - 1
							? "end"
							: "middle";
			const text = svgEl("text", {
				x: x.toFixed(1),
				y: baselineY + 18,
				"text-anchor": anchor,
				fill: "var(--color-base-medium)",
				"font-size": "11",
			});
			text.textContent = tick.label;
			svg.appendChild(text);
		}
	}

	destroy() {
		this._destroyed = true;
		this._destroyPickerSelectBoxes();
		if (this._resizeRaf !== null) {
			cancelAnimationFrame(this._resizeRaf);
			this._resizeRaf = null;
		}
		this._resizeObserver?.disconnect();
		this._resizeObserver = null;
		this.host.replaceChildren();
	}
}
