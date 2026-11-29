import { STYLES } from "../generated/styles.mjs";
import { createIcon } from "./icons.ts";
import {
	type CapturedCoordinates,
	captureHighAccuracyLocation,
	fetchNearbyPlaces,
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
): HTMLButtonElement {
	const btn = document.createElement("button");
	btn.type = "button";
	btn.dataset.kind = "default";
	btn.className = `${STYLES.button.submit} w-auto grow-0 shrink-0 text-sm`;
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
		container.innerHTML = "";
		container.hidden = true;
	};

	const cancel = () => {
		cleanup();
		onCancel();
	};

	const renderError = (message: string) => {
		if (disposed) return;
		container.innerHTML = "";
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
			const textRow = document.createElement("div");
			textRow.className = "flex items-center gap-2";
			const input = document.createElement("input");
			input.type = "text";
			input.placeholder = textPlaceholder || "Add a quick note (optional)";
			input.className = `${STYLES.input} flex-1`;
			input.addEventListener("keydown", (event) => {
				if (event.key === "Enter" && !needsVoice) {
					event.preventDefault();
					void submitAll(null);
				}
			});
			quickTextInput = input;
			textRow.appendChild(input);
			if (!needsVoice) {
				textRow.appendChild(
					makeAiActionButton("Run", () => void submitAll(null)),
				);
				textRow.appendChild(
					makeButton("Cancel", `${STYLES.button.close} ml-0 text-sm`, cancel),
				);
			}
			parent.appendChild(textRow);
			if (!needsVoice) input.focus();
		}

		if (needsVoice) {
			const voiceBar = document.createElement("div");
			voiceBar.className =
				"flex items-center justify-between gap-2 rounded-lg border border-base-light/60 bg-base-bg px-3 py-2 text-xs";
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

			const actions = document.createElement("div");
			actions.className = "flex items-center gap-2";
			actions.appendChild(
				makeButton("Cancel", `${STYLES.button.close} ml-0 text-sm`, cancel),
			);
			const stopBtn = makeAiActionButton("Stop & Run", async () => {
				if (!activeVoice) return;
				stopBtn.setAttribute("aria-busy", "true");
				stopBtn.classList.add("pointer-events-none");
				try {
					const file = await activeVoice.stop();
					activeVoice = null;
					await submitAll(file);
				} catch (error) {
					renderError(
						error instanceof Error ? error.message : "Voice recording failed.",
					);
				}
			});
			actions.appendChild(stopBtn);
			voiceBar.append(left, actions);
			parent.appendChild(voiceBar);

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

	const renderPlacePicker = (places: NearbyPlace[]) => {
		if (disposed) return;
		container.innerHTML = "";
		container.hidden = false;

		const wrapper = document.createElement("div");
		wrapper.className =
			"flex flex-col gap-2 rounded-lg border border-base-light/60 bg-base-bg p-2.5 text-xs";

		const header = document.createElement("div");
		header.className = "flex items-center justify-between gap-2";
		const title = document.createElement("span");
		title.className = "font-semibold text-base-dark";
		const acc =
			capturedCoords?.accuracy !== null &&
			capturedCoords?.accuracy !== undefined
				? ` (±${capturedCoords.accuracy}m)`
				: "";
		title.textContent = `Nearby places${acc}`;
		header.appendChild(title);
		header.appendChild(
			makeButton(
				"Cancel",
				"text-base-medium hover:text-base-dark cursor-pointer",
				cancel,
			),
		);
		wrapper.appendChild(header);

		const pickPlace = (place: Record<string, unknown>) => {
			selectedPlace = place;
			if (!needsVoice && !needsText) {
				void submitAll(null);
				return;
			}
			container.innerHTML = "";
			const nextWrap = document.createElement("div");
			nextWrap.className = "flex flex-col gap-2";
			const chosen = document.createElement("p");
			chosen.className = "text-xs text-base-medium";
			chosen.textContent = `Place: ${String(place.name || "Current location")}`;
			nextWrap.appendChild(chosen);
			renderVoiceAndText(nextWrap);
			container.appendChild(nextWrap);
		};

		for (const place of places) {
			const btn = document.createElement("button");
			btn.type = "button";
			btn.className =
				"flex items-center justify-between gap-2 rounded-md border border-base-light/50 bg-white px-2.5 py-1.5 text-left hover:border-base-dark cursor-pointer";
			const left = document.createElement("span");
			left.className = "font-semibold text-base-dark truncate";
			left.textContent = place.name;
			const right = document.createElement("span");
			right.className = "shrink-0 text-base-medium";
			const dist = place.distance_m !== null ? `${place.distance_m}m` : "";
			right.textContent = [place.primary_type, dist]
				.filter(Boolean)
				.join(" · ");
			btn.append(left, right);
			btn.addEventListener("click", () =>
				pickPlace(place as unknown as Record<string, unknown>),
			);
			wrapper.appendChild(btn);
		}

		// Street address / raw coordinates fallback
		const fallbackBtn = document.createElement("button");
		fallbackBtn.type = "button";
		fallbackBtn.className =
			"flex items-center justify-between gap-2 rounded-md border border-base-light/50 bg-white px-2.5 py-1.5 text-left text-base-medium hover:border-base-dark cursor-pointer";
		const fallbackAddress = places[0]?.address || "Current GPS coordinates";
		fallbackBtn.textContent = `Use coordinates / address (${fallbackAddress})`;
		fallbackBtn.addEventListener("click", () =>
			pickPlace({
				name: fallbackAddress,
				address: places[0]?.address || "",
				latitude: capturedCoords?.latitude,
				longitude: capturedCoords?.longitude,
			}),
		);
		wrapper.appendChild(fallbackBtn);
		container.appendChild(wrapper);
	};

	container.innerHTML = "";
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
				if (places.length <= 1) {
					selectedPlace =
						places.length === 1
							? (places[0] as unknown as Record<string, unknown>)
							: {
									name: "Current location",
									latitude: coords.latitude,
									longitude: coords.longitude,
								};
					if (!needsVoice && !needsText) {
						await submitAll(null);
						return;
					}
					container.innerHTML = "";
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
