import { directUpload } from "./directUpload.ts";

export const MAX_VOICE_RECORDING_SECONDS = 180;

const PREFERRED_AUDIO_TYPES = [
	"audio/webm;codecs=opus",
	"audio/webm",
	"audio/mp4",
	"audio/ogg;codecs=opus",
	"audio/ogg",
] as const;

export function selectSupportedAudioMimeType(): string {
	if (typeof MediaRecorder === "undefined") return "";
	if (typeof MediaRecorder.isTypeSupported !== "function") return "";
	for (const candidate of PREFERRED_AUDIO_TYPES) {
		if (MediaRecorder.isTypeSupported(candidate)) return candidate;
	}
	return "";
}

export function canonicalAudioMimeType(rawType: string): {
	mimeType: string;
	extension: string;
} {
	const base = rawType.split(";")[0]?.trim().toLowerCase() || "audio/webm";
	if (base === "audio/mp4" || base === "audio/m4a") {
		return { mimeType: "audio/mp4", extension: "m4a" };
	}
	if (base === "audio/ogg") {
		return { mimeType: "audio/ogg", extension: "ogg" };
	}
	return { mimeType: "audio/webm", extension: "webm" };
}

export function formatRecordingDuration(seconds: number): string {
	const clamped = Math.max(0, Math.floor(seconds));
	const mins = Math.floor(clamped / 60);
	const secs = clamped % 60;
	return `${mins}:${String(secs).padStart(2, "0")}`;
}

export interface VoiceRecorderSession {
	stop(): Promise<File>;
	cancel(): void;
}

export async function startVoiceRecording(options: {
	onTick?: (elapsedSeconds: number) => void;
	onAutoStop?: (file: File) => void;
	maxSeconds?: number;
}): Promise<VoiceRecorderSession> {
	if (
		typeof navigator === "undefined" ||
		!navigator.mediaDevices?.getUserMedia ||
		typeof MediaRecorder === "undefined"
	) {
		throw new Error("Voice recording is not supported in this browser.");
	}

	const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
	const chosenType = selectSupportedAudioMimeType();
	const recorder = chosenType
		? new MediaRecorder(stream, { mimeType: chosenType })
		: new MediaRecorder(stream);

	const chunks: BlobPart[] = [];
	let elapsed = 0;
	let cancelled = false;
	let finished = false;
	const maxSeconds = options.maxSeconds ?? MAX_VOICE_RECORDING_SECONDS;

	const stopTracks = () => {
		for (const track of stream.getTracks()) {
			track.stop();
		}
	};

	let timer: ReturnType<typeof setInterval> | null = null;
	const clearTimer = () => {
		if (timer !== null) {
			clearInterval(timer);
			timer = null;
		}
	};

	const stoppedPromise = new Promise<File>((resolve, reject) => {
		recorder.addEventListener("dataavailable", (event) => {
			if (event.data && event.data.size > 0) chunks.push(event.data);
		});
		recorder.addEventListener("error", () => {
			clearTimer();
			stopTracks();
			reject(new Error("Voice recording failed."));
		});
		recorder.addEventListener("stop", () => {
			clearTimer();
			stopTracks();
			finished = true;
			if (cancelled) {
				reject(new Error("Recording cancelled."));
				return;
			}
			const { mimeType, extension } = canonicalAudioMimeType(
				recorder.mimeType || chosenType,
			);
			const blob = new Blob(chunks, { type: mimeType });
			if (!blob.size) {
				reject(new Error("No audio was captured."));
				return;
			}
			const file = new File([blob], `voice-note-${Date.now()}.${extension}`, {
				type: mimeType,
			});
			resolve(file);
		});
	});

	recorder.start(250);
	options.onTick?.(0);
	timer = setInterval(() => {
		elapsed += 1;
		options.onTick?.(elapsed);
		if (elapsed >= maxSeconds && !finished && recorder.state === "recording") {
			recorder.stop();
			if (options.onAutoStop) {
				stoppedPromise.then(options.onAutoStop).catch(() => {});
			}
		}
	}, 1000);

	return {
		async stop(): Promise<File> {
			if (!finished && recorder.state === "recording") {
				recorder.stop();
			}
			return stoppedPromise;
		},
		cancel(): void {
			cancelled = true;
			clearTimer();
			if (!finished && recorder.state === "recording") {
				recorder.stop();
			} else {
				stopTracks();
			}
			stoppedPromise.catch(() => {});
		},
	};
}

export async function uploadVoiceFile(
	directUploadRoute: string,
	file: File,
): Promise<Record<string, unknown>> {
	const session = await directUpload.createSession({
		route: directUploadRoute,
		file,
		inputName: "voice-note",
		replaceErrorPage: false,
	});
	const metadata = await directUpload.upload({
		file,
		sessionUrl: session.session_url,
		chunkSize: session.chunk_size,
	});
	return {
		token: session.token,
		input_name: "voice-note",
		filename: file.name,
		content_type: file.type,
		size: file.size,
		...(metadata.generation !== undefined
			? { generation: metadata.generation }
			: {}),
	};
}
