import { STYLES } from "../generated/styles.mjs";
import { createIcon } from "./icons.ts";
import {
	type CapturedCoordinates,
	captureHighAccuracyLocation,
	classifyLocationPrecision,
	fetchNearbyPlaces,
	formatDistanceMeters,
	type NearbyPlace,
} from "./locationCapture.ts";
import {
	formatRecordingDuration,
	startVoiceRecording,
	uploadVoiceFile,
	type VoiceRecorderSession,
} from "./voiceCapture.ts";

export interface AutomationRunPayload {
	place?: Record<string, unknown>;
	quick_text?: string;
	upload_manifest?: Record<string, unknown>[];
}

export interface InlineCaptureOptions {
	container: HTMLElement;
	inputs: string[];
	textPlaceholder: string;
	nearbyRoute: string;
	directUploadRoute: string;
	onSubmit(payload: AutomationRunPayload): Promise<void>;
	onCancel(): void;
}

export interface InlineCaptureHandle {
	cancel(): void;
}

function makeAiActionButton(
	label: string,
	onClick: () => void,
	extraClass = "",
): HTMLButtonElement {
	const btn = document.createElement("button");
	btn.type = "button";
	btn.dataset.kind = "default";
	btn.className = extraClass
		? `${STYLES.button.submit} ${extraClass}`
		: STYLES.button.submit;
	const icon = document.createElement("span");
	icon.dataset.role = "icon";
	icon.dataset.visible = "true";
	icon.setAttribute("aria-hidden", "true");
	icon.appendChild(createIcon("generate"));
	const text = document.createElement("span");
	text.dataset.role = "text";
	text.textContent = label;
	btn.append(icon, text);
	btn.addEventListener("click", onClick);
	return btn;
}

function makeSecondaryButton(
	label: string,
	onClick: () => void,
	extraClass = "",
): HTMLButtonElement {
	const btn = document.createElement("button");
	btn.type = "button";
	btn.dataset.kind = "default";
	btn.textContent = label;
	btn.className = extraClass
		? `${STYLES.button.secondary} ${extraClass}`
		: STYLES.button.secondary;
	btn.addEventListener("click", onClick);
	return btn;
}

function makeButton(
	label: string,
	className: string,
	onClick: () => void,
): HTMLButtonElement {
	const btn = document.createElement("button");
	btn.type = "button";
	btn.textContent = label;
	btn.className = className;
	btn.addEventListener("click", onClick);
	return btn;
}

function buildPlacePayload(
	base: Record<string, unknown>,
	coords: CapturedCoordinates | null,
): Record<string, unknown> {
	const accuracy = coords?.accuracy ?? null;
	const payload: Record<string, unknown> = {
		...base,
		precision: classifyLocationPrecision(accuracy),
	};
	if (accuracy !== null) {
		payload.accuracy_m = accuracy;
	}
	return payload;
}

export function openInlineCapture(
	options: InlineCaptureOptions,
): InlineCaptureHandle {
	const {
		container,
		inputs,
		textPlaceholder,
		nearbyRoute,
		directUploadRoute,
		onSubmit,
		onCancel,
	} = options;
	const needsLocation = inputs.includes("location");
	const needsVoice = inputs.includes("voice");
	const needsText = inputs.includes("text");

	let activeVoice: VoiceRecorderSession | null = null;
	let selectedPlace: Record<string, unknown> | null = null;
	let capturedCoords: CapturedCoordinates | null = null;
	let quickTextInput: HTMLInputElement | null = null;
	let disposed = false;

	const cleanup = () => {
		disposed = true;
		if (activeVoice) {
			activeVoice.cancel();
			activeVoice = null;
		}
		container.replaceChildren();
		container.hidden = true;
	};

	const cancel = () => {
		cleanup();
		onCancel();
	};

	const renderError = (message: string) => {
		if (disposed) return;
		container.replaceChildren();
		container.hidden = false;
		const row = document.createElement("div");
		row.className =
			"flex items-center justify-between gap-2 rounded-lg border border-delete-light bg-delete-bg px-3 py-2 text-xs text-delete-dark";
		const span = document.createElement("span");
		span.textContent = message;
		row.appendChild(span);
		row.appendChild(
			makeButton("Dismiss", "font-semibold underline cursor-pointer", cancel),
		);
		container.appendChild(row);
	};

	const submitAll = async (voiceFile: File | null = null) => {
		if (disposed) return;
		const payload: AutomationRunPayload = {};
		if (selectedPlace) payload.place = selectedPlace;
		const textVal = quickTextInput?.value.trim();
		if (textVal) payload.quick_text = textVal;

		if (voiceFile) {
			container.innerHTML =
				'<p class="rounded-lg border border-base-light/50 bg-base-bg px-3 py-2 text-xs text-base-medium">Uploading voice note…</p>';
			try {
				const record = await uploadVoiceFile(directUploadRoute, voiceFile);
				payload.upload_manifest = [record];
			} catch (error) {
				renderError(
					error instanceof Error ? error.message : "Voice upload failed.",
				);
				return;
			}
		}

		cleanup();
		await onSubmit(payload);
	};

	const renderVoiceAndText = (parent: HTMLElement) => {
		if (needsText) {
			const textWrap = document.createElement("div");
			textWrap.className = "mt-1 flex flex-col gap-3";
			const input = document.createElement("input");
			input.type = "text";
			input.placeholder = textPlaceholder || "Add a quick note (optional)";
			input.className = STYLES.input;
			input.addEventListener("keydown", (event) => {
				if (event.key === "Enter" && !needsVoice) {
					if (event.isComposing || event.keyCode === 229) return;
					event.preventDefault();
					void submitAll(null);
				}
			});
			quickTextInput = input;
			textWrap.appendChild(input);
			if (!needsVoice) {
				const actions = document.createElement("div");
				actions.className = STYLES.button.group;
				actions.appendChild(
					makeSecondaryButton("Cancel", cancel, "sm:basis-1/2"),
				);
				actions.appendChild(
					makeAiActionButton("Run", () => void submitAll(null), "sm:basis-1/2"),
				);
				textWrap.appendChild(actions);
			}
			parent.appendChild(textWrap);
			if (!needsVoice) input.focus();
		}

		if (needsVoice) {
			const voiceWrap = document.createElement("div");
			voiceWrap.className =
				"mt-1 flex flex-col gap-3 rounded-lg border border-base-light/60 bg-base-bg p-3 text-xs";
			const statusRow = document.createElement("div");
			statusRow.className = "flex items-center justify-between gap-2";
			const left = document.createElement("div");
			left.className = "flex items-center gap-2";
			const dot = document.createElement("span");
			dot.className =
				"inline-block h-2.5 w-2.5 rounded-full bg-delete-default animate-pulse";
			const status = document.createElement("span");
			status.className = "font-semibold text-base-dark";
			status.textContent = "Listening…";
			const timerEl = document.createElement("span");
			timerEl.className = "font-mono tabular-nums text-base-medium";
			timerEl.textContent = "0:00";
			left.append(dot, status, timerEl);
			statusRow.appendChild(left);

			const actions = document.createElement("div");
			actions.className = STYLES.button.group;
			actions.appendChild(
				makeSecondaryButton("Cancel", cancel, "sm:basis-1/2"),
			);
			const stopBtn = makeAiActionButton(
				"Stop & Run",
				async () => {
					if (!activeVoice) return;
					stopBtn.setAttribute("aria-busy", "true");
					stopBtn.classList.add("pointer-events-none");
					try {
						const file = await activeVoice.stop();
						activeVoice = null;
						await submitAll(file);
					} catch (error) {
						renderError(
							error instanceof Error
								? error.message
								: "Voice recording failed.",
						);
					}
				},
				"sm:basis-1/2",
			);
			actions.appendChild(stopBtn);
			voiceWrap.append(statusRow, actions);
			parent.appendChild(voiceWrap);

			startVoiceRecording({
				onTick: (secs) => {
					timerEl.textContent = formatRecordingDuration(secs);
				},
				onAutoStop: (file) => {
					activeVoice = null;
					void submitAll(file);
				},
			})
				.then((session) => {
					if (disposed) {
						session.cancel();
						return;
					}
					activeVoice = session;
				})
				.catch((error) => {
					renderError(
						error instanceof Error
							? error.message
							: "Could not access microphone.",
					);
				});
		}
	};

	let defaultFallbackAddress = "";

	const renderPlacePicker = (
		places: NearbyPlace[],
		searchState: { query?: string; showSearch?: boolean } = {},
	) => {
		if (disposed) return;
		container.replaceChildren();
		container.hidden = false;

		const activeQuery = (searchState.query || "").trim();
		const showSearch = Boolean(searchState.showSearch || activeQuery);
		if (!defaultFallbackAddress && places[0]?.address) {
			defaultFallbackAddress = places[0].address;
		}

		const accuracy = capturedCoords?.accuracy ?? null;
		const precision = classifyLocationPrecision(accuracy);
		const formattedAcc = formatDistanceMeters(accuracy);

		const wrapper = document.createElement("div");
		wrapper.className =
			"flex flex-col gap-2 rounded-lg bg-base-bg p-2.5 sm:border sm:border-base-light/60 sm:p-3 text-xs";

		const header = document.createElement("div");
		header.className = "flex flex-wrap items-center justify-between gap-2";
		const titleGroup = document.createElement("div");
		titleGroup.className = "flex flex-wrap items-center gap-2";
		const title = document.createElement("span");
		title.className = "font-semibold text-base-dark";
		title.textContent = "Nearby places";
		const precisionBadge = document.createElement("span");
		precisionBadge.dataset.role = "location-precision";
		precisionBadge.dataset.precision = precision;
		precisionBadge.className =
			precision === "precise"
				? "inline-flex items-center rounded-md border border-project-light bg-project-bg px-2 py-0.5 font-semibold text-project-dark"
				: "inline-flex items-center rounded-md border border-task-light bg-task-bg px-2 py-0.5 font-semibold text-task-dark";
		precisionBadge.textContent =
			precision === "precise"
				? `Precise${formattedAcc ? ` (±${formattedAcc})` : ""}`
				: `Approximate${formattedAcc ? ` (±${formattedAcc})` : ""}`;
		titleGroup.append(title, precisionBadge);
		header.appendChild(titleGroup);
		header.appendChild(
			makeButton(
				"Cancel",
				"text-base-medium hover:text-base-dark font-semibold cursor-pointer",
				cancel,
			),
		);
		wrapper.appendChild(header);

		if (precision === "approximate") {
			const note = document.createElement("p");
			note.dataset.role = "location-approximate-note";
			note.className =
				"rounded-md border border-task-light bg-task-bg px-2.5 py-1.5 text-xs text-task-dark";
			note.textContent =
				"Your browser returned an approximate location (common on desktop or when Precise Location is off). Suggested places may be far from where you actually are.";
			wrapper.appendChild(note);
		}

		const pickPlace = (place: Record<string, unknown>) => {
			selectedPlace = buildPlacePayload(place, capturedCoords);
			if (!needsVoice && !needsText) {
				void submitAll(null);
				return;
			}
			container.replaceChildren();
			const nextWrap = document.createElement("div");
			nextWrap.className = "flex flex-col gap-2";
			const chosen = document.createElement("p");
			chosen.className = "text-xs text-base-medium";
			chosen.textContent = `Place: ${String(place.name || "Current location")}`;
			nextWrap.appendChild(chosen);
			renderVoiceAndText(nextWrap);
			container.appendChild(nextWrap);
		};

		if (places.length === 0 && activeQuery) {
			const emptyNote = document.createElement("p");
			emptyNote.dataset.role = "location-search-empty";
			emptyNote.className =
				"rounded-md border border-base-light/50 bg-surface px-2.5 py-2 text-base-medium";
			emptyNote.textContent = `No nearby places matched “${activeQuery}”.`;
			wrapper.appendChild(emptyNote);
		}

		for (const place of places) {
			const btn = document.createElement("button");
			btn.type = "button";
			btn.className =
				"flex flex-col gap-0.5 rounded-md border border-base-light/50 bg-surface px-2.5 py-2 text-left hover:border-base-dark cursor-pointer";
			const topRow = document.createElement("div");
			topRow.className = "flex items-center justify-between gap-2 w-full";
			const left = document.createElement("span");
			left.className = "font-semibold text-base-dark truncate";
			left.textContent = place.name;
			const right = document.createElement("span");
			right.className = "shrink-0 text-base-medium";
			const dist = formatDistanceMeters(place.distance_m);
			right.textContent = [place.primary_type, dist]
				.filter(Boolean)
				.join(" · ");
			topRow.append(left, right);
			btn.appendChild(topRow);
			if (place.address) {
				const addr = document.createElement("span");
				addr.className = "text-base-medium truncate";
				addr.textContent = place.address;
				btn.appendChild(addr);
			}
			btn.addEventListener("click", () =>
				pickPlace(place as unknown as Record<string, unknown>),
			);
			wrapper.appendChild(btn);
		}

		let focusSearchInput: HTMLInputElement | null = null;
		if (!showSearch) {
			const searchToggle = document.createElement("button");
			searchToggle.type = "button";
			searchToggle.dataset.role = "location-search-toggle";
			searchToggle.className =
				"flex items-center justify-between gap-2 rounded-md border border-dashed border-base-light bg-surface px-2.5 py-2 text-left font-semibold text-base-dark hover:border-base-dark cursor-pointer";
			searchToggle.textContent = "None of these — search nearby";
			searchToggle.addEventListener("click", () => {
				renderPlacePicker(places, { showSearch: true });
			});
			wrapper.appendChild(searchToggle);
		} else {
			const searchForm = document.createElement("form");
			searchForm.dataset.role = "location-search-form";
			searchForm.className = "flex items-center gap-1.5";
			const input = document.createElement("input");
			input.type = "search";
			input.autocomplete = "off";
			input.setAttribute("data-1p-ignore", "");
			input.dataset.role = "location-search-input";
			input.value = activeQuery;
			input.placeholder = "Name or type, e.g. market, coffee…";
			input.setAttribute("aria-label", "Search nearby places");
			input.className =
				"min-w-0 flex-1 rounded-md border border-base-light bg-surface px-2.5 py-1.5 text-xs text-base-dark focus:border-base-dark focus:outline-none";
			const searchBtn = document.createElement("button");
			searchBtn.type = "submit";
			searchBtn.dataset.role = "location-search-submit";
			searchBtn.textContent = "Search";
			searchBtn.className =
				"shrink-0 rounded-md bg-page-solid px-3 py-1.5 font-semibold text-white hover:bg-page-solid-hover cursor-pointer disabled:opacity-60";
			searchForm.append(input, searchBtn);
			searchForm.addEventListener("submit", (event) => {
				event.preventDefault();
				if (!capturedCoords) return;
				const nextQuery = input.value.trim();
				searchBtn.disabled = true;
				searchBtn.textContent = "Searching…";
				input.disabled = true;
				void fetchNearbyPlaces(
					nearbyRoute,
					capturedCoords,
					nextQuery || undefined,
				)
					.then((refined) => {
						if (disposed) return;
						renderPlacePicker(refined, {
							query: nextQuery,
							showSearch: true,
						});
					})
					.catch(() => {
						if (disposed) return;
						searchBtn.disabled = false;
						searchBtn.textContent = "Search";
						input.disabled = false;
					});
			});
			wrapper.appendChild(searchForm);
			focusSearchInput = input;
		}

		// Street address / raw coordinates fallback
		const coordsLabel =
			capturedCoords !== null
				? `${capturedCoords.latitude.toFixed(4)}, ${capturedCoords.longitude.toFixed(4)}`
				: "Current GPS coordinates";
		const fallbackAddress =
			places[0]?.address || defaultFallbackAddress || coordsLabel;

		if (activeQuery && places.length === 0) {
			const customPlaceBtn = document.createElement("button");
			customPlaceBtn.type = "button";
			customPlaceBtn.dataset.role = "location-custom-hint";
			customPlaceBtn.className =
				"flex items-center justify-between gap-2 rounded-md border border-base-light/50 bg-surface px-2.5 py-2 text-left font-semibold text-base-dark hover:border-base-dark cursor-pointer";
			customPlaceBtn.textContent = `Use “${activeQuery}” at current location`;
			customPlaceBtn.addEventListener("click", () =>
				pickPlace({
					name: activeQuery,
					address: defaultFallbackAddress || "",
					latitude: capturedCoords?.latitude,
					longitude: capturedCoords?.longitude,
				}),
			);
			wrapper.appendChild(customPlaceBtn);
		}

		const fallbackBtn = document.createElement("button");
		fallbackBtn.type = "button";
		fallbackBtn.className =
			"flex items-center justify-between gap-2 rounded-md border border-base-light/50 bg-surface px-2.5 py-2 text-left text-base-medium hover:border-base-dark cursor-pointer";
		fallbackBtn.textContent = `Use coordinates / address (${fallbackAddress})`;
		fallbackBtn.addEventListener("click", () =>
			pickPlace({
				name: fallbackAddress,
				address: places[0]?.address || defaultFallbackAddress || "",
				latitude: capturedCoords?.latitude,
				longitude: capturedCoords?.longitude,
			}),
		);
		wrapper.appendChild(fallbackBtn);
		container.appendChild(wrapper);
		if (focusSearchInput && !activeQuery) {
			focusSearchInput.focus();
		}
	};

	container.replaceChildren();
	container.hidden = false;

	if (needsLocation) {
		container.innerHTML =
			'<p class="rounded-lg border border-base-light/50 bg-base-bg px-3 py-2 text-xs text-base-medium">Getting current location…</p>';
		captureHighAccuracyLocation()
			.then(async (coords) => {
				if (disposed) return;
				capturedCoords = coords;
				const places = await fetchNearbyPlaces(nearbyRoute, coords);
				if (disposed) return;
				const precision = classifyLocationPrecision(coords.accuracy);
				if (places.length === 1 && precision === "precise") {
					selectedPlace = buildPlacePayload(
						places[0] as unknown as Record<string, unknown>,
						coords,
					);
					if (!needsVoice && !needsText) {
						await submitAll(null);
						return;
					}
					container.replaceChildren();
					renderVoiceAndText(container);
					return;
				}
				renderPlacePicker(places);
			})
			.catch((error) => {
				renderError(
					error instanceof Error
						? error.message
						: "Could not determine your location.",
				);
			});
	} else {
		renderVoiceAndText(container);
	}

	return { cancel };
}
