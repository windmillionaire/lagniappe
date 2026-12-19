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
	type BooleanSeriesSummary,
	type BucketResolution,
	CADENCE_METRIC_ID,
	type CategoricalDistribution,
	type ChartColumn,
	type ChartMetricOption,
	type ChartRow,
	type CompletionCadenceSummary,
	computeBooleanSeries,
	computeCategoricalDistribution,
	computeCompletionCadence,
	computeDateTicks,
	computeLinearTrendline,
	computeMovingAverage,
	computeNiceTicks,
	computeNumericStats,
	computeTimeTicks,
	downsampleLTTB,
	extractNumericSeries,
	formatChartValue,
	formatSignedDelta,
	getChartableMetrics,
	type LinearTrendline,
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

let gradientIdSeq = 0;

export interface HistoryChartsState {
	metricId: string | null;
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

export class HistoryChartsPanel {
	readonly host: HTMLElement;
	readonly _onStateChange: ((state: HistoryChartsState) => void) | null;
	readonly _onSelectRow: ((row: ChartRow) => void) | null;
	_state: HistoryChartsState;
	_window: HistoryChartsWindow;
	_metrics: ChartMetricOption[];
	_rowMap: Map<string, ChartRow>;
	_width: number;
	_resizeObserver: ResizeObserver | null;
	_resizeRaf: number | null;
	_destroyed: boolean;
	_controlsEl: HTMLDivElement;
	_metricHostEl: HTMLDivElement;
	_modeControlsEl: HTMLDivElement;
	_metricSelectBox: SelectBox | null;
	_metricSignature: string;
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
		this._state = {
			metricId: options.initialState?.metricId ?? null,
			rollup: options.initialState?.rollup ?? "raw",
			reducer: options.initialState?.reducer ?? "average",
			trendline: options.initialState?.trendline ?? true,
			ma7: options.initialState?.ma7 ?? false,
			ma30: options.initialState?.ma30 ?? false,
			bucket: options.initialState?.bucket ?? "auto",
		};
		this._window = { columns: [], rows: [] };
		this._metrics = [];
		this._rowMap = new Map();
		this._width = DEFAULT_WIDTH;
		this._resizeObserver = null;
		this._resizeRaf = null;
		this._destroyed = false;
		this._gradientId = `lp-history-chart-area-${++gradientIdSeq}`;

		this._controlsEl = document.createElement("div");
		this._controlsEl.dataset.role = "chart-controls";
		this._controlsEl.className =
			"flex flex-wrap items-center justify-between gap-2.5";

		this._metricHostEl = document.createElement("div");
		this._metricHostEl.className = "flex flex-wrap items-center gap-2";

		this._modeControlsEl = document.createElement("div");
		this._modeControlsEl.className = "flex flex-wrap items-center gap-2";

		this._controlsEl.append(this._metricHostEl, this._modeControlsEl);
		this._metricSelectBox = null;
		this._metricSignature = "";

		this._kpiEl = document.createElement("div");
		this._kpiEl.dataset.role = "chart-kpis";
		this._kpiEl.className = "mt-3 grid grid-cols-2 gap-2 sm:grid-cols-4";

		this._stageEl = document.createElement("div");
		this._stageEl.dataset.role = "chart-stage";
		this._stageEl.className = "relative mt-3 w-full";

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
		return { ...this._state };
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

		const hasSelected =
			this._state.metricId !== null &&
			this._metrics.some((metric) => metric.id === this._state.metricId);
		if (!hasSelected) {
			this._state.metricId = pickDefaultMetricId(this._metrics, window.rows);
		}

		const rect = this._stageEl.getBoundingClientRect?.();
		if (rect && rect.width >= 200) {
			this._width = Math.round(rect.width);
		}

		this._renderControls();
		this._renderVisualization();
	}

	setState(patch: Partial<HistoryChartsState>) {
		if (this._destroyed) return;
		this._state = { ...this._state, ...patch };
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

	_renderMetricCombobox(metric: ChartMetricOption) {
		const signature = this._metrics.map((m) => `${m.id}:${m.title}`).join("|");
		if (
			this._metricSelectBox &&
			signature === this._metricSignature &&
			this._metricSelectBox.values.has(metric.id)
		) {
			return;
		}

		this._metricSelectBox?.destroy();
		this._metricSelectBox = null;
		this._metricSignature = signature;
		this._metricHostEl.replaceChildren();

		const labelText = document.createElement("span");
		labelText.className =
			"text-xs font-semibold uppercase tracking-wide text-base-medium";
		labelText.textContent = "Chart";

		const selectWrap = primitives.select({
			options: this._metrics.map((opt) => ({
				value: opt.id,
				label: opt.title,
				selected: opt.id === metric.id,
			})),
			name: "chart-metric",
			kind: "task",
			styles: {
				select: `${STYLES.select.default} !h-8 !py-1 cursor-pointer text-xs font-semibold sm:text-xs`,
			},
			data: {
				role: "chart-metric",
				placeholder: "Select metric…",
				preload: JSON.stringify([{ id: metric.id }]),
			},
		});
		selectWrap.dataset.role = "chart-metric-combobox";
		selectWrap.classList.add("!h-8", "w-48", "max-w-full", "sm:w-56");

		const combobox = new SelectBox(selectWrap);
		combobox.clearable = false;
		combobox.matchReferenceWidth = true;
		combobox.init();
		combobox.element.setAttribute("aria-label", "Chart metric");
		combobox.select.addEventListener("change", () => {
			const nextValue =
				combobox.select.value || Array.from(combobox.values)[0] || "";
			if (nextValue && nextValue !== this._state.metricId) {
				this.setState({ metricId: nextValue });
			}
		});

		this._metricSelectBox = combobox;
		this._metricHostEl.append(labelText, selectWrap);
	}

	_renderControls() {
		const metric = this._activeMetric();
		this._renderMetricCombobox(metric);
		this._modeControlsEl.replaceChildren();

		const right = this._modeControlsEl;

		if (metric.mode === "numeric" || metric.mode === "time") {
			right.appendChild(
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

			if (metric.mode === "numeric" && this._state.rollup !== "raw") {
				right.appendChild(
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
					"Trendline",
					this._state.trendline,
					"var(--color-page-default)",
					true,
					() => this.setState({ trendline: !this._state.trendline }),
				),
			);

			if (this._state.rollup === "raw") {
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

			right.appendChild(chips);
		} else if (metric.mode === "boolean" || metric.mode === "cadence") {
			right.appendChild(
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

	_createSegmentedGroup<T extends string>(
		ariaLabel: string,
		role: string,
		options: ReadonlyArray<{ value: T; label: string }>,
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
				"text-[11px] font-semibold uppercase tracking-wide text-base-medium";
			label.textContent = item.label;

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
		const tipWidth = this._tooltipEl.offsetWidth || 168;
		const tipHeight = this._tooltipEl.offsetHeight || 68;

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

	_renderVisualization() {
		this._hideTooltip();
		const metric = this._activeMetric();
		const rows = this._window.rows;

		if (rows.length === 0) {
			this._renderEmpty("No completions in the active date window or filter.");
			return;
		}

		if (
			(metric.mode === "numeric" || metric.mode === "time") &&
			metric.column
		) {
			this._renderNumericChart(metric, metric.column, metric.mode);
		} else if (metric.mode === "boolean" && metric.column) {
			this._renderBooleanChart(metric, metric.column);
		} else if (metric.mode === "categorical" && metric.column) {
			this._renderCategoricalChart(metric, metric.column);
		} else {
			this._renderCadenceChart(metric);
		}
	}

	_renderNumericChart(
		metric: ChartMetricOption,
		column: ChartColumn,
		mode: "numeric" | "time",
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

		// Build index lookups for raw MA tooltips by rowKey+x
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

		// KPI strip
		if (stats) {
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
							: `Bucket Avg`,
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

		// Compute domains including active overlays so nothing clips
		let minY = Infinity;
		let maxY = -Infinity;
		for (const pt of displayPoints) {
			if (pt.y < minY) minY = pt.y;
			if (pt.y > maxY) maxY = pt.y;
		}
		if (this._state.trendline && trend) {
			minY = Math.min(minY, trend.startY, trend.endY);
			maxY = Math.max(maxY, trend.startY, trend.endY);
		}
		for (const pt of ma7Full) {
			if (pt.y < minY) minY = pt.y;
			if (pt.y > maxY) maxY = pt.y;
		}
		for (const pt of ma30Full) {
			if (pt.y < minY) minY = pt.y;
			if (pt.y > maxY) maxY = pt.y;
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
			left: mode === "time" ? 64 : 50,
		};
		const plotW = Math.max(60, width - margin.left - margin.right);
		const plotH = Math.max(60, height - margin.top - margin.bottom);

		const firstPt = displayPoints[0] as SeriesPoint;
		const lastPt = displayPoints[displayPoints.length - 1] as SeriesPoint;
		const singleX = firstPt.x === lastPt.x;
		const minX = singleX ? firstPt.x - 86_400_000 : firstPt.x;
		const maxX = singleX ? lastPt.x + 86_400_000 : lastPt.x;

		const scaleX = (x: number): number =>
			margin.left + ((x - minX) / Math.max(1, maxX - minX)) * plotW;
		const scaleY = (y: number): number =>
			margin.top +
			plotH -
			((y - yAxis.min) / Math.max(1e-9, yAxis.max - yAxis.min)) * plotH;

		const svg = svgEl("svg", {
			viewBox: `0 0 ${width} ${height}`,
			role: "img",
			"aria-label": this._numericAriaSummary(metric.title, mode, stats, trend),
			class: STYLES.table.history.chartSvg,
		});
		svg.dataset.chartKind = mode;

		// Area gradient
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

		// Horizontal gridlines & Y ticks
		this._appendYAxis(
			svg,
			yAxis.ticks,
			scaleY,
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

		// Primary series area + line
		const primaryCoords: Array<[number, number]> = displayPoints.map((pt) => [
			scaleX(pt.x),
			scaleY(pt.y),
		]);
		if (primaryCoords.length >= 2) {
			svg.appendChild(
				svgEl("path", {
					d: buildAreaPath(primaryCoords, margin.top + plotH),
					fill: `url(#${this._gradientId})`,
					"data-chart-layer": "area",
				}),
			);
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
			svg.appendChild(
				svgEl("line", {
					x1: scaleX(trend.startX).toFixed(1),
					y1: scaleY(trend.startY).toFixed(1),
					x2: scaleX(trend.endX).toFixed(1),
					y2: scaleY(trend.endY).toFixed(1),
					stroke: "var(--color-page-default)",
					"stroke-width": "2",
					"stroke-dasharray": "6 4",
					"stroke-linecap": "round",
					"data-chart-layer": "trendline",
				}),
			);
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

		for (let i = 0; i < displayPoints.length; i++) {
			const pt = displayPoints[i] as SeriesPoint;
			const [cx, cy] = primaryCoords[i] as [number, number];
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
			circle.addEventListener("keydown", (event) => {
				if (event.key === "ArrowRight") {
					event.preventDefault();
					pointEls[Math.min(pointEls.length - 1, i + 1)]?.focus();
				} else if (event.key === "ArrowLeft") {
					event.preventDefault();
					pointEls[Math.max(0, i - 1)]?.focus();
				} else if (event.key === "Home") {
					event.preventDefault();
					pointEls[0]?.focus();
				} else if (event.key === "End") {
					event.preventDefault();
					pointEls[pointEls.length - 1]?.focus();
				} else if (event.key === "Enter" || event.key === " ") {
					event.preventDefault();
					inspectPoint(i);
				}
			});
			pointEls.push(circle);
			svg.appendChild(circle);
		}

		// Smooth horizontal scrubbing anywhere over the SVG plot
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
		);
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
	) {
		this._legendEl.replaceChildren();
		const left = document.createElement("div");
		left.className = "flex flex-wrap items-center gap-x-4 gap-y-1";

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

		const notes: string[] = [];
		if (missingCount > 0) {
			notes.push(`${missingCount} empty skipped`);
		}
		if (downsampled) {
			notes.push(`Downsampled from ${rawCount.toLocaleString("en-US")} points`);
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

		const width = Math.max(280, this._width);
		const height = width < 480 ? COMPACT_HEIGHT : DESKTOP_HEIGHT;
		const margin = { top: 18, right: 16, bottom: 34, left: 46 };
		const plotW = Math.max(60, width - margin.left - margin.right);
		const plotH = Math.max(60, height - margin.top - margin.bottom);

		const yTicks: AxisTick[] = [0, 25, 50, 75, 100].map((v) => ({
			value: v,
			label: `${v}%`,
		}));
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
				bar.addEventListener("keydown", (event) => {
					if (event.key === "ArrowRight") {
						event.preventDefault();
						barEls[Math.min(barEls.length - 1, focusIdx + 1)]?.focus();
					} else if (event.key === "ArrowLeft") {
						event.preventDefault();
						barEls[Math.max(0, focusIdx - 1)]?.focus();
					}
				});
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
			bar.addEventListener("keydown", (event) => {
				if (event.key === "ArrowDown" || event.key === "ArrowRight") {
					event.preventDefault();
					barEls[Math.min(barEls.length - 1, i + 1)]?.focus();
				} else if (event.key === "ArrowUp" || event.key === "ArrowLeft") {
					event.preventDefault();
					barEls[Math.max(0, i - 1)]?.focus();
				}
			});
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

		const width = Math.max(280, this._width);
		const height = width < 480 ? COMPACT_HEIGHT : DESKTOP_HEIGHT;
		const margin = { top: 18, right: 16, bottom: 34, left: 42 };
		const plotW = Math.max(60, width - margin.left - margin.right);
		const plotH = Math.max(60, height - margin.top - margin.bottom);

		const maxCount = Math.max(1, ...cadence.buckets.map((b) => b.count));
		const yAxis = computeNiceTicks(0, maxCount, 4);
		const yMax = Math.max(1, yAxis.max);
		const integerTicks = yAxis.ticks.filter((t) => Number.isInteger(t.value));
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
			integerTicks.length >= 2 ? integerTicks : yAxis.ticks,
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
			bar.addEventListener("keydown", (event) => {
				if (event.key === "ArrowRight") {
					event.preventDefault();
					barEls[Math.min(barEls.length - 1, i + 1)]?.focus();
				} else if (event.key === "ArrowLeft") {
					event.preventDefault();
					barEls[Math.max(0, i - 1)]?.focus();
				}
			});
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
		this._metricSelectBox?.destroy();
		this._metricSelectBox = null;
		if (this._resizeRaf !== null) {
			cancelAnimationFrame(this._resizeRaf);
			this._resizeRaf = null;
		}
		this._resizeObserver?.disconnect();
		this._resizeObserver = null;
		this.host.replaceChildren();
	}
}
