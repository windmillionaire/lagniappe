export const DEFAULT_MAX_IMAGE_WIDTH = 2560;
export const DEFAULT_MAX_IMAGE_HEIGHT = 4096;
export const DEFAULT_IMAGE_QUALITY = 0.92;

const PASSTHROUGH_MIME_TYPES = new Set(["image/gif", "image/svg+xml"]);
const PASSTHROUGH_EXTENSION_RE = /\.(gif|svg)$/i;
const JPEG_MIME_TYPES = new Set(["image/jpeg", "image/jpg"]);
const JPEG_EXTENSION_RE = /\.jpe?g$/i;

export interface ResizeImageOptions {
	maxWidth?: number;
	maxHeight?: number;
	quality?: number;
	fallbackOnError?: boolean;
}

export interface ImageDimensions {
	width: number;
	height: number;
	scale: number;
}

export function shouldPreserveOriginalImageFormat(file: File): boolean {
	const mime = (file.type || "").split(";")[0]?.trim().toLowerCase() || "";
	if (mime && PASSTHROUGH_MIME_TYPES.has(mime)) return true;
	if (!mime && PASSTHROUGH_EXTENSION_RE.test(file.name || "")) return true;
	return false;
}

function isJpegFile(file: File): boolean {
	const mime = (file.type || "").split(";")[0]?.trim().toLowerCase() || "";
	if (mime) return JPEG_MIME_TYPES.has(mime);
	return JPEG_EXTENSION_RE.test(file.name || "");
}

export function computeDownscaledDimensions(
	width: number,
	height: number,
	maxWidth = DEFAULT_MAX_IMAGE_WIDTH,
	maxHeight = DEFAULT_MAX_IMAGE_HEIGHT,
): ImageDimensions {
	const safeWidth = width > 0 ? width : maxWidth;
	const safeHeight = height > 0 ? height : maxHeight;
	const scale = Math.min(maxWidth / safeWidth, maxHeight / safeHeight, 1);
	if (scale >= 1) {
		return { width: safeWidth, height: safeHeight, scale: 1 };
	}
	return {
		width: Math.max(1, Math.round(safeWidth * scale)),
		height: Math.max(1, Math.round(safeHeight * scale)),
		scale,
	};
}

function configureHighQualitySmoothing(ctx: CanvasRenderingContext2D): void {
	ctx.imageSmoothingEnabled = true;
	if ("imageSmoothingQuality" in ctx) {
		ctx.imageSmoothingQuality = "high";
	}
}

/**
 * Step down oversized images by at most 2x per pass so single-shot Canvas 2D
 * downscaling doesn't blur fine typography or thin diagram strokes.
 */
function drawSteppedDownscale(
	source: CanvasImageSource,
	sourceWidth: number,
	sourceHeight: number,
	targetWidth: number,
	targetHeight: number,
	targetCtx: CanvasRenderingContext2D,
): void {
	let currentSource: CanvasImageSource = source;
	let currentWidth = sourceWidth;
	let currentHeight = sourceHeight;
	let intermediateCanvas: HTMLCanvasElement | null = null;

	while (currentWidth > targetWidth * 2 || currentHeight > targetHeight * 2) {
		const nextWidth = Math.max(targetWidth, Math.round(currentWidth / 2));
		const nextHeight = Math.max(targetHeight, Math.round(currentHeight / 2));
		const stepCanvas = document.createElement("canvas");
		stepCanvas.width = nextWidth;
		stepCanvas.height = nextHeight;
		const stepCtx = stepCanvas.getContext?.("2d");
		if (!stepCtx) break;
		configureHighQualitySmoothing(stepCtx);
		stepCtx.drawImage(currentSource, 0, 0, nextWidth, nextHeight);
		if (intermediateCanvas) {
			intermediateCanvas.width = 0;
			intermediateCanvas.height = 0;
		}
		intermediateCanvas = stepCanvas;
		currentSource = stepCanvas;
		currentWidth = nextWidth;
		currentHeight = nextHeight;
	}

	configureHighQualitySmoothing(targetCtx);
	targetCtx.drawImage(currentSource, 0, 0, targetWidth, targetHeight);
	if (intermediateCanvas) {
		intermediateCanvas.width = 0;
		intermediateCanvas.height = 0;
	}
}

function errorMessage(error: unknown): string {
	if (typeof error === "object" && error !== null && "message" in error) {
		return String((error as { message?: unknown }).message ?? "");
	}
	return "";
}

export async function resizeImageFile(
	file: File,
	options: ResizeImageOptions = {},
): Promise<File> {
	const {
		maxWidth = DEFAULT_MAX_IMAGE_WIDTH,
		maxHeight = DEFAULT_MAX_IMAGE_HEIGHT,
		quality = DEFAULT_IMAGE_QUALITY,
		fallbackOnError = true,
	} = options;

	// Preserve animated GIFs and vector SVGs without rasterizing them.
	if (shouldPreserveOriginalImageFormat(file)) {
		return file;
	}
	if (
		typeof Image === "undefined" ||
		typeof URL === "undefined" ||
		typeof URL.createObjectURL !== "function"
	) {
		return file;
	}

	return new Promise<File>((resolve, reject) => {
		const img = new Image();
		const objectUrl = URL.createObjectURL(file);
		const cleanup = () => {
			URL.revokeObjectURL?.(objectUrl);
		};
		const finish = (result: File) => {
			cleanup();
			resolve(result);
		};
		const fail = (message: string) => {
			cleanup();
			if (fallbackOnError) {
				resolve(file);
			} else {
				reject(new Error(message));
			}
		};

		img.onload = () => {
			const sourceWidth = img.naturalWidth || img.width;
			const sourceHeight = img.naturalHeight || img.height;
			const { width, height, scale } = computeDownscaledDimensions(
				sourceWidth,
				sourceHeight,
				maxWidth,
				maxHeight,
			);
			// Return original bytes untouched when the image already fits.
			if (scale >= 1) {
				finish(file);
				return;
			}

			const canvas = document.createElement("canvas");
			const ctx = canvas.getContext?.("2d");
			if (!ctx) {
				fail("Failed to process image");
				return;
			}
			canvas.width = width;
			canvas.height = height;
			if (isJpegFile(file)) {
				ctx.fillStyle = "#FFFFFF";
				ctx.fillRect(0, 0, width, height);
			}
			drawSteppedDownscale(img, sourceWidth, sourceHeight, width, height, ctx);

			const requestedType = file.type || "image/png";
			canvas.toBlob(
				(blob) => {
					canvas.width = 0;
					canvas.height = 0;
					if (!blob) {
						fail("Failed to process image");
						return;
					}
					finish(
						new File([blob], file.name, {
							type: blob.type || requestedType,
							lastModified: Date.now(),
						}),
					);
				},
				requestedType,
				quality,
			);
		};

		img.onerror = (event) => {
			const detail = errorMessage(event);
			fail(detail ? `Failed to load image: ${detail}` : "Failed to load image");
		};

		img.src = objectUrl;
	});
}
