import {
	autoUpdate,
	computePosition,
	flip,
	offset,
	shift,
} from "@floating-ui/dom";
import { STYLES } from "../generated/styles.mjs";
import { setIcon } from "../shared/icons.ts";
import {
	createTriggerToggleGuard,
	hidePopover,
	isPopoverOpen,
	overlayHostFor,
	showPopover,
} from "../shared/popover.ts";

const WEEKDAYS = ["Su", "Mo", "Tu", "We", "Th", "Fr", "Sa"] as const;
const MONTHS = [
	"January",
	"February",
	"March",
	"April",
	"May",
	"June",
	"July",
	"August",
	"September",
	"October",
	"November",
	"December",
] as const;
const SHORT_MONTHS = [
	"Jan",
	"Feb",
	"Mar",
	"Apr",
	"May",
	"Jun",
	"Jul",
	"Aug",
	"Sep",
	"Oct",
	"Nov",
	"Dec",
] as const;

type PickerMode = "days" | "months" | "years";

let activePicker: DatePicker | null = null;
const pickers = new WeakMap<HTMLInputElement, DatePicker>();

export function closeActiveDatePicker() {
	activePicker?.close();
}

export function toggleDatePicker(
	input: HTMLInputElement,
	trigger: HTMLButtonElement,
) {
	let picker = pickers.get(input);
	if (!picker) {
		picker = new DatePicker(input, trigger, { bindTrigger: false });
		pickers.set(input, picker);
	}
	picker.toggle();
}

export function formatIsoDate(year: number, monthIndex: number, day: number) {
	const y = String(year).padStart(4, "0");
	const m = String(monthIndex + 1).padStart(2, "0");
	const d = String(day).padStart(2, "0");
	return `${y}-${m}-${d}`;
}

export function todayIsoDate(now = new Date()) {
	return formatIsoDate(now.getFullYear(), now.getMonth(), now.getDate());
}

export function addDaysIsoDate(days: number, now = new Date()) {
	const next = new Date(
		now.getFullYear(),
		now.getMonth(),
		now.getDate() + days,
	);
	return formatIsoDate(next.getFullYear(), next.getMonth(), next.getDate());
}

export function parseIsoDate(
	value: string | null | undefined,
): { year: number; month: number; day: number } | null {
	if (!value) return null;
	const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value.trim());
	if (!match) return null;
	const year = Number(match[1]);
	const month = Number(match[2]) - 1;
	const day = Number(match[3]);
	const check = new Date(year, month, day);
	if (
		check.getFullYear() !== year ||
		check.getMonth() !== month ||
		check.getDate() !== day
	) {
		return null;
	}
	return { year, month, day };
}

export interface CalendarCell {
	iso: string;
	day: number;
	outside: boolean;
}

export function buildCalendarMonth(
	year: number,
	month: number,
): CalendarCell[] {
	const firstDayOfWeek = new Date(year, month, 1).getDay();
	const daysInMonth = new Date(year, month + 1, 0).getDate();
	const prevMonthDays = new Date(year, month, 0).getDate();
	const cells: CalendarCell[] = [];

	const prevDate = new Date(year, month - 1, 1);
	for (let i = firstDayOfWeek - 1; i >= 0; i -= 1) {
		const day = prevMonthDays - i;
		cells.push({
			iso: formatIsoDate(prevDate.getFullYear(), prevDate.getMonth(), day),
			day,
			outside: true,
		});
	}

	for (let day = 1; day <= daysInMonth; day += 1) {
		cells.push({
			iso: formatIsoDate(year, month, day),
			day,
			outside: false,
		});
	}

	const nextDate = new Date(year, month + 1, 1);
	const trailing = (7 - (cells.length % 7)) % 7;
	for (let day = 1; day <= trailing; day += 1) {
		cells.push({
			iso: formatIsoDate(nextDate.getFullYear(), nextDate.getMonth(), day),
			day,
			outside: true,
		});
	}

	return cells;
}

export class DatePicker {
	declare input: HTMLInputElement;
	declare trigger: HTMLButtonElement;
	declare popover: HTMLDivElement | null;
	declare _liveRegion: HTMLDivElement | null;
	declare _lastAnnouncement: string;
	declare cleanupPosition: (() => void) | null;
	declare viewYear: number;
	declare viewMonth: number;
	declare mode: PickerMode;
	declare _toggleGuard: ReturnType<typeof createTriggerToggleGuard>;
	declare _onTriggerPointerDown: () => void;
	declare _onTriggerClick: (e: MouseEvent) => void;
	declare _onPopoverToggle: (e: Event) => void;
	declare _onPopoverKeydown: (e: KeyboardEvent) => void;
	declare _onExternalClose: () => void;

	constructor(
		input: HTMLInputElement,
		trigger: HTMLButtonElement,
		options: { bindTrigger?: boolean } = {},
	) {
		this.input = input;
		this.trigger = trigger;
		this.popover = null;
		this._liveRegion = null;
		this._lastAnnouncement = "";
		this.cleanupPosition = null;
		const now = new Date();
		this.viewYear = now.getFullYear();
		this.viewMonth = now.getMonth();
		this.mode = "days";

		this._toggleGuard = createTriggerToggleGuard(() => this.popover);
		this._onTriggerPointerDown = () => {
			this._toggleGuard.onPointerDown();
		};
		this._onTriggerClick = this._handleTriggerClick.bind(this);
		this._onPopoverToggle = this._handlePopoverToggle.bind(this);
		this._onPopoverKeydown = this._handlePopoverKeydown.bind(this);
		this._onExternalClose = () => this.close();

		if (options.bindTrigger !== false) {
			this.trigger.addEventListener("pointerdown", this._onTriggerPointerDown);
			this.trigger.addEventListener("click", this._onTriggerClick);
		}
	}

	get isOpen() {
		return Boolean(this.popover?.isConnected && isPopoverOpen(this.popover));
	}

	toggle() {
		if (this.input.disabled || this.input.readOnly) return;
		if (this.isOpen) {
			this.close();
		} else {
			this.open();
		}
	}

	_handleTriggerClick(e: MouseEvent) {
		e.preventDefault();
		e.stopPropagation();
		if (this._toggleGuard.shouldSuppressOpen()) return;
		this.toggle();
	}

	_handlePopoverToggle(e: Event) {
		if ((e as ToggleEvent).newState !== "closed") return;
		if (this.popover) {
			this.close();
		}
	}

	_handlePopoverKeydown(e: KeyboardEvent) {
		if (e.key !== "Escape" || !this.isOpen) return;
		e.preventDefault();
		e.stopPropagation();
		this.close(true);
	}

	_bounds(): { minIso: string | null; maxIso: string | null } {
		const parsedMin = parseIsoDate(this.input.min);
		const parsedMax = parseIsoDate(this.input.max);
		const minIso = parsedMin
			? formatIsoDate(parsedMin.year, parsedMin.month, parsedMin.day)
			: null;
		const maxIso = parsedMax
			? formatIsoDate(parsedMax.year, parsedMax.month, parsedMax.day)
			: null;
		if (minIso && maxIso && minIso > maxIso) {
			return { minIso: null, maxIso: null };
		}
		return { minIso, maxIso };
	}

	_isDateDisabled(iso: string, bounds = this._bounds()): boolean {
		if (bounds.minIso && iso < bounds.minIso) return true;
		if (bounds.maxIso && iso > bounds.maxIso) return true;
		return false;
	}

	_clampIso(iso: string, bounds = this._bounds()): string {
		if (bounds.minIso && iso < bounds.minIso) return bounds.minIso;
		if (bounds.maxIso && iso > bounds.maxIso) return bounds.maxIso;
		return iso;
	}

	_isMonthDisabled(
		year: number,
		month: number,
		bounds = this._bounds(),
	): boolean {
		const monthStart = formatIsoDate(year, month, 1);
		const monthEnd = formatIsoDate(
			year,
			month,
			new Date(year, month + 1, 0).getDate(),
		);
		if (bounds.minIso && monthEnd < bounds.minIso) return true;
		if (bounds.maxIso && monthStart > bounds.maxIso) return true;
		return false;
	}

	_isYearDisabled(year: number, bounds = this._bounds()): boolean {
		const yearStart = formatIsoDate(year, 0, 1);
		const yearEnd = formatIsoDate(year, 11, 31);
		if (bounds.minIso && yearEnd < bounds.minIso) return true;
		if (bounds.maxIso && yearStart > bounds.maxIso) return true;
		return false;
	}

	_canStepHeader(delta: number, bounds = this._bounds()): boolean {
		if (this.mode === "days") {
			const next = new Date(this.viewYear, this.viewMonth + delta, 1);
			const nextYear = next.getFullYear();
			const nextMonth = next.getMonth();
			if (delta < 0) {
				const monthEnd = formatIsoDate(
					nextYear,
					nextMonth,
					new Date(nextYear, nextMonth + 1, 0).getDate(),
				);
				return !bounds.minIso || monthEnd >= bounds.minIso;
			}
			const monthStart = formatIsoDate(nextYear, nextMonth, 1);
			return !bounds.maxIso || monthStart <= bounds.maxIso;
		}
		if (this.mode === "months") {
			const nextYear = this.viewYear + delta;
			if (delta < 0) {
				return (
					!bounds.minIso || formatIsoDate(nextYear, 11, 31) >= bounds.minIso
				);
			}
			return !bounds.maxIso || formatIsoDate(nextYear, 0, 1) <= bounds.maxIso;
		}
		const startYear = Math.floor(this.viewYear / 12) * 12 + delta * 12;
		if (delta < 0) {
			return (
				!bounds.minIso || formatIsoDate(startYear + 11, 11, 31) >= bounds.minIso
			);
		}
		return !bounds.maxIso || formatIsoDate(startYear, 0, 1) <= bounds.maxIso;
	}

	_clampMonthForYear(year: number, month: number, bounds = this._bounds()) {
		if (!this._isMonthDisabled(year, month, bounds)) return month;
		for (let offset = 1; offset < 12; offset += 1) {
			if (
				month + offset < 12 &&
				!this._isMonthDisabled(year, month + offset, bounds)
			) {
				return month + offset;
			}
			if (
				month - offset >= 0 &&
				!this._isMonthDisabled(year, month - offset, bounds)
			) {
				return month - offset;
			}
		}
		return month;
	}

	_viewAnnouncement(): string {
		if (this.mode === "months") {
			return `${this.viewYear} — choose month`;
		}
		if (this.mode === "years") {
			const startYear = Math.floor(this.viewYear / 12) * 12;
			return `${startYear} to ${startYear + 11} — choose year`;
		}
		return `${MONTHS[this.viewMonth]} ${this.viewYear}`;
	}

	open() {
		if (activePicker && activePicker !== this) {
			activePicker.close();
		}
		activePicker = this;

		const parsed = parseIsoDate(this.input.value);
		const initial =
			parsed ?? parseIsoDate(this._clampIso(todayIsoDate())) ?? null;
		const now = new Date();
		this.viewYear = initial ? initial.year : now.getFullYear();
		this.viewMonth = initial ? initial.month : now.getMonth();
		this.mode = "days";

		const popover = document.createElement("div");
		popover.className = STYLES.datePicker.popover;
		popover.popover = "auto";
		popover.setAttribute("role", "dialog");
		popover.setAttribute("aria-label", "Choose date");
		popover.dataset.role = "date-picker-popover";
		const kind =
			this.input.closest<HTMLElement>("[data-kind]")?.dataset.kind || "task";
		popover.dataset.kind = kind;
		this.popover = popover;

		const liveRegion = document.createElement("div");
		liveRegion.className = "sr-only";
		liveRegion.dataset.role = "dp-live-region";
		liveRegion.setAttribute("role", "status");
		liveRegion.setAttribute("aria-live", "polite");
		liveRegion.setAttribute("aria-atomic", "true");
		popover.appendChild(liveRegion);
		this._liveRegion = liveRegion;
		this._lastAnnouncement = this._viewAnnouncement();

		this._renderPopover(undefined, { announce: false });
		overlayHostFor(this.trigger).appendChild(popover);
		popover.addEventListener("toggle", this._onPopoverToggle);
		popover.addEventListener("keydown", this._onPopoverKeydown);
		showPopover(popover, this.trigger);
		this.trigger.setAttribute("aria-expanded", "true");

		document.addEventListener("lp:close-date-picker", this._onExternalClose);

		const anchor =
			this.input.closest<HTMLElement>("[data-role='date-input-wrap']") ||
			this.input;
		this.cleanupPosition = autoUpdate(anchor, popover, () => {
			if (!this.input.isConnected || !this.trigger.isConnected) {
				this.close();
				return;
			}
			void computePosition(anchor, popover, {
				placement: "bottom-end",
				strategy: "fixed",
				middleware: [offset(8), flip(), shift({ padding: 8 })],
			}).then(({ x, y }) => {
				if (!this.popover) return;
				this.popover.style.left = `${x}px`;
				this.popover.style.top = `${y}px`;
			});
		});

		this._defaultFocusTarget(popover)?.focus({ preventScroll: true });
	}

	close(returnFocus = false) {
		if (activePicker === this) activePicker = null;
		this._toggleGuard.reset();
		this.cleanupPosition?.();
		this.cleanupPosition = null;
		const popover = this.popover;
		this.popover = null;
		this._liveRegion = null;
		this._lastAnnouncement = "";
		if (popover) {
			popover.removeEventListener("toggle", this._onPopoverToggle);
			popover.removeEventListener("keydown", this._onPopoverKeydown);
			hidePopover(popover);
			popover.remove();
		}
		this.trigger.setAttribute("aria-expanded", "false");
		document.removeEventListener("lp:close-date-picker", this._onExternalClose);
		if (returnFocus && this.trigger.isConnected) {
			this.trigger.focus({ preventScroll: true });
		}
	}

	_selectIso(iso: string) {
		if (iso && this._isDateDisabled(iso)) return;
		this.input.value = iso;
		this.input.dispatchEvent(new Event("input", { bubbles: true }));
		this.input.dispatchEvent(new Event("change", { bubbles: true }));
		this.close(true);
	}

	_shiftMonth(delta: number) {
		if (!this._canStepHeader(delta)) return;
		const next = new Date(this.viewYear, this.viewMonth + delta, 1);
		this.viewYear = next.getFullYear();
		this.viewMonth = next.getMonth();
		this._renderPopover();
	}

	_focusDate(iso: string) {
		const parsed = parseIsoDate(iso);
		if (!parsed) return;
		if (parsed.year !== this.viewYear || parsed.month !== this.viewMonth) {
			this.viewYear = parsed.year;
			this.viewMonth = parsed.month;
			this._renderPopover();
		}
		this.popover
			?.querySelector<HTMLButtonElement>(`button[data-date='${iso}']`)
			?.focus({ preventScroll: true });
	}

	_stepHeader(delta: number) {
		if (!this._canStepHeader(delta)) return;
		if (this.mode === "days") {
			this._shiftMonth(delta);
		} else if (this.mode === "months") {
			this.viewYear += delta;
			this._renderPopover();
		} else {
			this.viewYear += delta * 12;
			this._renderPopover();
		}
	}

	_defaultFocusTarget(popover: HTMLElement): HTMLButtonElement | null {
		if (this.mode === "months") {
			return (
				popover.querySelector<HTMLButtonElement>(
					"button[data-month][aria-pressed='true']:not([aria-disabled='true'])",
				) ||
				popover.querySelector<HTMLButtonElement>(
					"button[data-month]:not([aria-disabled='true'])",
				) ||
				popover.querySelector<HTMLButtonElement>("button[data-month]")
			);
		}
		if (this.mode === "years") {
			return (
				popover.querySelector<HTMLButtonElement>(
					"button[data-year][aria-pressed='true']:not([aria-disabled='true'])",
				) ||
				popover.querySelector<HTMLButtonElement>(
					"button[data-year]:not([aria-disabled='true'])",
				) ||
				popover.querySelector<HTMLButtonElement>("button[data-year]")
			);
		}
		return (
			popover.querySelector<HTMLButtonElement>(
				"button[data-date][aria-pressed='true']:not([aria-disabled='true'])",
			) ||
			popover.querySelector<HTMLButtonElement>(
				"button[data-date][data-today='true']:not([aria-disabled='true'])",
			) ||
			popover.querySelector<HTMLButtonElement>(
				"button[data-date]:not([data-outside='true']):not([aria-disabled='true'])",
			) ||
			popover.querySelector<HTMLButtonElement>(
				"button[data-date]:not([data-outside='true'])",
			)
		);
	}

	_renderPopover(focusRole?: string, { announce = true } = {}) {
		const popover = this.popover;
		if (!popover) return;

		const activeElement = document.activeElement;
		const hadFocus =
			activeElement instanceof HTMLElement && popover.contains(activeElement);
		const restoreRole =
			focusRole ??
			(hadFocus && activeElement instanceof HTMLElement
				? activeElement.dataset.role
				: undefined);

		const selectedIso = this.input.value || "";
		const today = todayIsoDate();
		const bounds = this._bounds();

		const header = document.createElement("div");
		header.className = "lp-dp-header";

		const prevLabel =
			this.mode === "days"
				? "Previous month"
				: this.mode === "months"
					? "Previous year"
					: "Previous 12 years";
		const prevDisabled = !this._canStepHeader(-1, bounds);
		const prevBtn = document.createElement("button");
		prevBtn.type = "button";
		prevBtn.className = "lp-dp-nav";
		prevBtn.dataset.role = "dp-prev";
		prevBtn.setAttribute("aria-label", prevLabel);
		prevBtn.title = prevLabel;
		if (prevDisabled) prevBtn.setAttribute("aria-disabled", "true");
		setIcon(prevBtn.appendChild(document.createElement("span")), "left");
		prevBtn.addEventListener("click", (e) => {
			e.preventDefault();
			e.stopPropagation();
			if (prevDisabled) return;
			this._stepHeader(-1);
		});

		const titleGroup = document.createElement("div");
		titleGroup.className = "lp-dp-title-group";

		const monthBtn = document.createElement("button");
		monthBtn.type = "button";
		monthBtn.className = "lp-dp-title-btn";
		monthBtn.dataset.role = "dp-month-btn";
		monthBtn.setAttribute("aria-expanded", String(this.mode === "months"));
		monthBtn.setAttribute("aria-label", "Choose month");
		monthBtn.append(
			document.createTextNode(MONTHS[this.viewMonth]),
			setIcon(document.createElement("span"), "down", "icon-xs"),
		);
		monthBtn.addEventListener("click", (e) => {
			e.preventDefault();
			e.stopPropagation();
			this.mode = this.mode === "months" ? "days" : "months";
			this._renderPopover(
				this.mode === "months" ? "dp-active" : "dp-month-btn",
			);
		});

		const yearBtn = document.createElement("button");
		yearBtn.type = "button";
		yearBtn.className = "lp-dp-title-btn";
		yearBtn.dataset.role = "dp-year-btn";
		yearBtn.setAttribute("aria-expanded", String(this.mode === "years"));
		yearBtn.setAttribute("aria-label", "Choose year");
		yearBtn.append(
			document.createTextNode(String(this.viewYear)),
			setIcon(document.createElement("span"), "down", "icon-xs"),
		);
		yearBtn.addEventListener("click", (e) => {
			e.preventDefault();
			e.stopPropagation();
			this.mode = this.mode === "years" ? "days" : "years";
			this._renderPopover(this.mode === "years" ? "dp-active" : "dp-year-btn");
		});

		titleGroup.append(monthBtn, yearBtn);

		const nextLabel =
			this.mode === "days"
				? "Next month"
				: this.mode === "months"
					? "Next year"
					: "Next 12 years";
		const nextDisabled = !this._canStepHeader(1, bounds);
		const nextBtn = document.createElement("button");
		nextBtn.type = "button";
		nextBtn.className = "lp-dp-nav";
		nextBtn.dataset.role = "dp-next";
		nextBtn.setAttribute("aria-label", nextLabel);
		nextBtn.title = nextLabel;
		if (nextDisabled) nextBtn.setAttribute("aria-disabled", "true");
		setIcon(nextBtn.appendChild(document.createElement("span")), "right");
		nextBtn.addEventListener("click", (e) => {
			e.preventDefault();
			e.stopPropagation();
			if (nextDisabled) return;
			this._stepHeader(1);
		});

		header.append(prevBtn, titleGroup, nextBtn);

		const bodyNodes: HTMLElement[] = [];

		if (this.mode === "months") {
			const monthGrid = document.createElement("div");
			monthGrid.className = "lp-dp-picker-grid";
			monthGrid.dataset.role = "dp-month-grid";
			SHORT_MONTHS.forEach((shortName, index) => {
				const disabled = this._isMonthDisabled(this.viewYear, index, bounds);
				const btn = document.createElement("button");
				btn.type = "button";
				btn.className = "lp-dp-picker-btn";
				btn.dataset.month = String(index);
				btn.textContent = shortName;
				btn.setAttribute("aria-label", MONTHS[index]);
				btn.setAttribute("aria-pressed", String(index === this.viewMonth));
				if (disabled) btn.setAttribute("aria-disabled", "true");
				btn.addEventListener("click", (e) => {
					e.preventDefault();
					e.stopPropagation();
					if (disabled) return;
					this.viewMonth = index;
					this.mode = "days";
					this._renderPopover("dp-active");
				});
				monthGrid.appendChild(btn);
			});
			bodyNodes.push(monthGrid);
		} else if (this.mode === "years") {
			const yearGrid = document.createElement("div");
			yearGrid.className = "lp-dp-picker-grid";
			yearGrid.dataset.role = "dp-year-grid";
			const startYear = Math.floor(this.viewYear / 12) * 12;
			for (let y = startYear; y < startYear + 12; y += 1) {
				const disabled = this._isYearDisabled(y, bounds);
				const btn = document.createElement("button");
				btn.type = "button";
				btn.className = "lp-dp-picker-btn";
				btn.dataset.year = String(y);
				btn.textContent = String(y);
				btn.setAttribute("aria-pressed", String(y === this.viewYear));
				if (disabled) btn.setAttribute("aria-disabled", "true");
				btn.addEventListener("click", (e) => {
					e.preventDefault();
					e.stopPropagation();
					if (disabled) return;
					this.viewYear = y;
					this.viewMonth = this._clampMonthForYear(y, this.viewMonth, bounds);
					this.mode = "days";
					this._renderPopover("dp-active");
				});
				yearGrid.appendChild(btn);
			}
			bodyNodes.push(yearGrid);
		} else {
			const weekdays = document.createElement("div");
			weekdays.className = "lp-dp-weekdays";
			weekdays.setAttribute("aria-hidden", "true");
			for (const day of WEEKDAYS) {
				const span = document.createElement("span");
				span.textContent = day;
				weekdays.appendChild(span);
			}

			const grid = document.createElement("div");
			grid.className = "lp-dp-grid";
			grid.setAttribute("role", "grid");

			for (const cell of buildCalendarMonth(this.viewYear, this.viewMonth)) {
				const disabled = this._isDateDisabled(cell.iso, bounds);
				const btn = document.createElement("button");
				btn.type = "button";
				btn.className = "lp-dp-day";
				btn.dataset.date = cell.iso;
				if (cell.outside) btn.dataset.outside = "true";
				if (cell.iso === today) btn.dataset.today = "true";
				btn.setAttribute(
					"aria-pressed",
					cell.iso === selectedIso ? "true" : "false",
				);
				if (disabled) btn.setAttribute("aria-disabled", "true");
				btn.textContent = String(cell.day);
				btn.addEventListener("click", (e) => {
					e.preventDefault();
					e.stopPropagation();
					if (disabled) return;
					this._selectIso(cell.iso);
				});
				btn.addEventListener("keydown", (e) => {
					const parsed = parseIsoDate(cell.iso);
					if (!parsed) return;
					let next: Date | null = null;
					if (e.key === "ArrowLeft") {
						next = new Date(parsed.year, parsed.month, parsed.day - 1);
					} else if (e.key === "ArrowRight") {
						next = new Date(parsed.year, parsed.month, parsed.day + 1);
					} else if (e.key === "ArrowUp") {
						next = new Date(parsed.year, parsed.month, parsed.day - 7);
					} else if (e.key === "ArrowDown") {
						next = new Date(parsed.year, parsed.month, parsed.day + 7);
					} else if (e.key === "PageUp" || e.key === "PageDown") {
						const delta = e.key === "PageUp" ? -1 : 1;
						const targetMonthStart = new Date(
							parsed.year,
							parsed.month + delta,
							1,
						);
						const maxDay = new Date(
							targetMonthStart.getFullYear(),
							targetMonthStart.getMonth() + 1,
							0,
						).getDate();
						next = new Date(
							targetMonthStart.getFullYear(),
							targetMonthStart.getMonth(),
							Math.min(parsed.day, maxDay),
						);
					}
					if (!next) return;
					e.preventDefault();
					e.stopPropagation();
					const targetIso = this._clampIso(
						formatIsoDate(next.getFullYear(), next.getMonth(), next.getDate()),
					);
					this._focusDate(targetIso);
				});
				grid.appendChild(btn);
			}

			bodyNodes.push(weekdays, grid);
		}

		const footer = document.createElement("div");
		footer.className = "lp-dp-footer";

		const todayDisabled = this._isDateDisabled(today, bounds);
		const todayBtn = document.createElement("button");
		todayBtn.type = "button";
		todayBtn.className = "lp-dp-foot-btn";
		todayBtn.dataset.role = "dp-today";
		todayBtn.textContent = "Today";
		if (todayDisabled) todayBtn.setAttribute("aria-disabled", "true");
		todayBtn.addEventListener("click", (e) => {
			e.preventDefault();
			e.stopPropagation();
			if (todayDisabled) return;
			this._selectIso(todayIsoDate());
		});
		footer.appendChild(todayBtn);

		if (selectedIso) {
			const clearBtn = document.createElement("button");
			clearBtn.type = "button";
			clearBtn.className = "lp-dp-foot-btn lp-dp-foot-clear";
			clearBtn.dataset.role = "dp-clear";
			clearBtn.textContent = "Clear";
			clearBtn.addEventListener("click", (e) => {
				e.preventDefault();
				e.stopPropagation();
				this._selectIso("");
			});
			footer.appendChild(clearBtn);
		}

		const fragment = document.createDocumentFragment();
		fragment.append(header, ...bodyNodes, footer);
		for (const child of Array.from(popover.childNodes)) {
			if (child !== this._liveRegion) child.remove();
		}
		popover.insertBefore(fragment, this._liveRegion);

		const announcement = this._viewAnnouncement();
		if (
			announce &&
			this._liveRegion &&
			announcement !== this._lastAnnouncement
		) {
			this._liveRegion.textContent = announcement;
			this._lastAnnouncement = announcement;
		} else {
			this._lastAnnouncement = announcement;
		}

		if (hadFocus || focusRole) {
			const target =
				restoreRole && restoreRole !== "dp-active"
					? popover.querySelector<HTMLButtonElement>(
							`button[data-role='${restoreRole}']`,
						)
					: this._defaultFocusTarget(popover);
			(target ?? this._defaultFocusTarget(popover))?.focus({
				preventScroll: true,
			});
		}
	}
}

export function enhanceDateInput(input: HTMLInputElement): HTMLSpanElement {
	const wrap = document.createElement("span");
	wrap.className = STYLES.datePicker.wrap;
	wrap.dataset.role = "date-input-wrap";

	const trigger = document.createElement("button");
	trigger.type = "button";
	trigger.className = STYLES.datePicker.trigger;
	trigger.dataset.role = "date-picker-trigger";
	trigger.setAttribute("aria-label", "Choose date");
	trigger.setAttribute("aria-haspopup", "dialog");
	trigger.setAttribute("aria-expanded", "false");
	trigger.title = "Choose date";
	if (input.disabled) trigger.disabled = true;
	setIcon(trigger.appendChild(document.createElement("span")), "date");

	wrap.append(input, trigger);
	new DatePicker(input, trigger);
	return wrap;
}
