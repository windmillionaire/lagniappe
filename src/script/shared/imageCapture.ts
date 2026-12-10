import { directUpload } from "./directUpload.ts";

export const AUTOMATION_IMAGE_INPUT_NAME = "automation-image";
export const AUTOMATION_IMAGE_MAX_BYTES = 100 * 1024 * 1024;

const IMAGE_EXTENSION_RE =
	/\.(png|jpe?g|gif|webp|bmp|svg|heic|heif|avif|ico|tiff?)$/i;

const MIME_TO_EXTENSION: Record<string, string> = {
	"image/png": "png",
	"image/jpeg": "jpg",
	"image/jpg": "jpg",
	"image/webp": "webp",
	"image/gif": "gif",
	"image/bmp": "bmp",
	"image/svg+xml": "svg",
	"image/heic": "heic",
	"image/heif": "heif",
	"image/avif": "avif",
};

const PREFERRED_CLIPBOARD_IMAGE_TYPES = [
	"image/png",
	"image/jpeg",
	"image/webp",
	"image/gif",
] as const;

export function isImageFile(file: File): boolean {
	if (file.type?.startsWith("image/")) return true;
	if (file.type && file.type !== "application/octet-stream") return false;
	return IMAGE_EXTENSION_RE.test(file.name || "");
}

export function imageMimeExtension(mimeType: string): string {
	const base = mimeType.split(";")[0]?.trim().toLowerCase() || "";
	if (MIME_TO_EXTENSION[base]) return MIME_TO_EXTENSION[base];
	const [, sub] = base.split("/");
	if (!sub) return "png";
	const cleaned = sub.split("+")[0]?.replace(/[^a-z0-9]/gi, "");
	return cleaned || "png";
}

export function normalizeImageFile(blob: Blob, typeHint = ""): File {
	const mime = blob.type || typeHint || "image/png";
	const maybeNamed = blob as Blob & { name?: unknown; lastModified?: number };
	if (typeof maybeNamed.name === "string") {
		const trimmed = maybeNamed.name.trim();
		if (trimmed.includes(".")) {
			if (blob.type) return blob as File;
			return new File([blob], trimmed, {
				type: mime,
				lastModified: maybeNamed.lastModified,
			});
		}
	}
	const filename = `image-${Date.now()}.${imageMimeExtension(mime)}`;
	return new File([blob], filename, { type: mime });
}

export function validateAutomationImageFile(file: File): string | null {
	if (!isImageFile(file)) {
		return "Only image files are supported (for example PNG, JPEG, or WebP).";
	}
	if (file.size <= 0) {
		return "The selected image file is empty.";
	}
	if (file.size > AUTOMATION_IMAGE_MAX_BYTES) {
		const sizeMb = (file.size / (1024 * 1024)).toFixed(1);
		const maxMb = Math.round(AUTOMATION_IMAGE_MAX_BYTES / (1024 * 1024));
		return `Image is too large (${sizeMb} MB). Maximum size is ${maxMb} MB.`;
	}
	return null;
}

export function formatImageFileSize(bytes: number): string {
	if (!Number.isFinite(bytes) || bytes <= 0) return "";
	if (bytes < 1024) return `${bytes} B`;
	if (bytes < 1024 * 1024) return `${Math.max(1, Math.round(bytes / 1024))} KB`;
	return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

export function extractImageFromDataTransfer(
	transfer: DataTransfer | null | undefined,
): File | null {
	if (!transfer) return null;
	if (transfer.files?.length) {
		for (const file of Array.from(transfer.files)) {
			if (isImageFile(file)) {
				return normalizeImageFile(file, file.type);
			}
		}
	}
	if (transfer.items?.length) {
		for (const item of Array.from(transfer.items)) {
			if (item.kind !== "file") continue;
			const file = item.getAsFile();
			if (file && (isImageFile(file) || item.type.startsWith("image/"))) {
				return normalizeImageFile(file, item.type || file.type);
			}
		}
	}
	return null;
}

export async function readImageFromClipboard(): Promise<File> {
	if (
		typeof navigator === "undefined" ||
		typeof navigator.clipboard?.read !== "function"
	) {
		throw new Error(
			"Clipboard access isn't available here—press Cmd+V / Ctrl+V or choose an image.",
		);
	}
	let items: ClipboardItems;
	try {
		items = await navigator.clipboard.read();
	} catch (error) {
		if (error instanceof DOMException && error.name === "NotAllowedError") {
			throw new Error(
				"Clipboard permission denied. Press Cmd+V / Ctrl+V or choose an image.",
			);
		}
		throw new Error(
			"Couldn't read clipboard. Press Cmd+V / Ctrl+V or choose an image.",
		);
	}
	for (const item of items) {
		for (const preferred of PREFERRED_CLIPBOARD_IMAGE_TYPES) {
			if (item.types.includes(preferred)) {
				const blob = await item.getType(preferred);
				return normalizeImageFile(blob, preferred);
			}
		}
		const fallbackType = item.types.find((type) => type.startsWith("image/"));
		if (fallbackType) {
			const blob = await item.getType(fallbackType);
			return normalizeImageFile(blob, fallbackType);
		}
	}
	throw new Error("No image found in clipboard.");
}

export async function uploadAutomationImageFile(
	directUploadRoute: string,
	file: File,
): Promise<Record<string, unknown>> {
	const normalized = normalizeImageFile(file, file.type);
	const session = await directUpload.createSession({
		route: directUploadRoute,
		file: normalized,
		inputName: AUTOMATION_IMAGE_INPUT_NAME,
		replaceErrorPage: false,
	});
	const metadata = await directUpload.upload({
		file: normalized,
		sessionUrl: session.session_url,
		chunkSize: session.chunk_size,
	});
	return {
		token: session.token,
		input_name: AUTOMATION_IMAGE_INPUT_NAME,
		filename: normalized.name,
		content_type: normalized.type || "application/octet-stream",
		size: normalized.size,
		...(metadata.generation !== undefined
			? { generation: metadata.generation }
			: {}),
	};
}
