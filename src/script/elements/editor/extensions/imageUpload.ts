import { type Editor, Extension } from "@tiptap/core";
import { Plugin, PluginKey } from "@tiptap/pm/state";
import { Decoration, DecorationSet, type EditorView } from "@tiptap/pm/view";
import { directUpload } from "../../../shared/directUpload.ts";
import { request } from "../../../shared/request.ts";
import type { EditorUIContext } from "./ui.ts";

const MAX_IMAGE_WIDTH = 1280;
const MAX_IMAGE_HEIGHT = 720;
const MAX_IMAGE_UPLOAD_BYTES = 100 * 1024 * 1024;
const MAX_DATA_URL_CHARS = 25 * 1024 * 1024;
const DIRECT_UPLOAD_FALLBACK_LIMIT = 30 * 1024 * 1024;
const IMAGE_INPUT_NAME = "add-image";
const ERROR_AUTO_HIDE_MS = 6000;
const STORAGE_ORIGIN = "https://storage.googleapis.com";
const EXTERNAL_IMAGE_DROP_NOTICE =
	"External web images can't be dragged directly. Right-click the image → Copy Image and paste (Ctrl+V / Cmd+V), or drop a local image file.";

export const IMAGE_UPLOAD_PLUGIN_KEY = new PluginKey<DecorationSet>(
	"editorImageUploadPlaceholder",
);

interface ImageUploadStorage {
	handlePaste: ((view: EditorView, event: ClipboardEvent) => boolean) | null;
	handleDrop:
		| ((view: EditorView, event: DragEvent, moved: boolean) => boolean)
		| null;
}

declare module "@tiptap/core" {
	interface Storage {
		imageUploadPlaceholder: ImageUploadStorage;
	}
}

interface ParsedHtmlImage {
	src: string;
	alt: string;
}

interface UploadCandidate {
	file: File;
	alt?: string;
}

interface PlaceholderMeta {
	add?: {
		id: string;
		pos: number;
		previewUrl: string | null;
		label: string;
	};
	update?: {
		id: string;
		label: string;
	};
	remove?: string;
}

const isLikelyImageFile = (file: File): boolean => {
	if (file.type?.startsWith("image/")) return true;
	if (file.type && file.type !== "application/octet-stream") return false;
	return /\.(png|jpe?g|gif|webp|bmp|svg|heic|heif|avif|ico|tiff?)$/i.test(
		file.name || "",
	);
};

const mimeToExtension = (mimeType: string): string => {
	const map: Record<string, string | undefined> = {
		"image/png": "png",
		"image/jpeg": "jpg",
		"image/jpg": "jpg",
		"image/webp": "webp",
		"image/gif": "gif",
	};
	if (map[mimeType]) return map[mimeType];
	const [, sub] = (mimeType || "").split("/");
	return sub?.split("+")[0]?.replace(/[^a-z0-9]/gi, "") || "png";
};

const ensureImageFilename = (file: File): File => {
	const existingName = (file.name || "").trim();
	if (existingName.includes(".")) return file;
	const mime = file.type || "image/png";
	const name = `image-${Date.now()}.${mimeToExtension(mime)}`;
	return new File([file], name, {
		type: mime,
		lastModified: file.lastModified || Date.now(),
	});
};

const parseImageOnlyHtml = (html: string): ParsedHtmlImage[] | null => {
	const trimmed = html.trim();
	if (!trimmed) return null;
	if (typeof DOMParser !== "undefined") {
		const doc = new DOMParser().parseFromString(trimmed, "text/html");
		const body = doc.body;
		if (!body) return null;
		// Spreadsheets and word processors attach a raster preview alongside tables or text.
		if (
			body.querySelector(
				"table, ul, ol, h1, h2, h3, h4, h5, h6, pre, blockquote",
			)
		) {
			return null;
		}
		if ((body.textContent || "").trim()) return null;
		const imgs = Array.from(body.querySelectorAll("img"));
		if (!imgs.length) return null;
		return imgs.map((img) => ({
			src: (img.getAttribute("src") || "").trim(),
			alt: (img.getAttribute("alt") || "").trim(),
		}));
	}
	const withoutMeta = trimmed
		.replace(/^<!--StartFragment-->/i, "")
		.replace(/<!--EndFragment-->$/i, "")
		.replace(/<meta\b[^>]*>/gi, "")
		.trim();
	if (!/^<img\b[^>]*\/?>$/i.test(withoutMeta)) return null;
	const srcMatch = withoutMeta.match(/\bsrc=["']([^"']*)["']/i);
	const altMatch = withoutMeta.match(/\balt=["']([^"']*)["']/i);
	return [
		{ src: srcMatch?.[1]?.trim() || "", alt: altMatch?.[1]?.trim() || "" },
	];
};

const isOwnedOrLocalImageUrl = (src: string): boolean => {
	if (!src) return false;
	if (src.startsWith("/") || src.startsWith("blob:")) return true;
	try {
		const parsed = new URL(src, globalThis.window?.location?.origin);
		if (
			globalThis.window?.location?.origin &&
			parsed.origin === globalThis.window.location.origin
		) {
			return true;
		}
		return parsed.origin === STORAGE_ORIGIN;
	} catch {
		return false;
	}
};

const dataUrlToImageFile = (dataUrl: string): File | null => {
	if (!dataUrl || dataUrl.length > MAX_DATA_URL_CHARS) return null;
	const match = dataUrl.match(
		/^data:(image\/[a-z0-9.+-]+);base64,([a-z0-9+/=\s]+)$/i,
	);
	if (!match || typeof atob !== "function") return null;
	const mime = match[1].toLowerCase();
	try {
		const binary = atob(match[2].replace(/\s+/g, ""));
		const bytes = new Uint8Array(binary.length);
		for (let i = 0; i < binary.length; i++) {
			bytes[i] = binary.charCodeAt(i);
		}
		return new File([bytes], `image-${Date.now()}.${mimeToExtension(mime)}`, {
			type: mime,
			lastModified: Date.now(),
		});
	} catch {
		return null;
	}
};

const collectTransferImageFiles = (
	transfer: DataTransfer | null | undefined,
): File[] => {
	if (!transfer) return [];
	const files: File[] = [];
	for (const file of Array.from(transfer.files || [])) {
		if (isLikelyImageFile(file)) files.push(file);
	}
	if (!files.length && transfer.items) {
		for (const item of Array.from(transfer.items)) {
			if (item.kind === "file" && item.type.startsWith("image/")) {
				const file = item.getAsFile?.();
				if (file) files.push(file);
			}
		}
	}
	return files;
};

const isPlainTextCompanionToFiles = (plain: string, files: File[]): boolean => {
	const trimmed = plain.trim();
	if (!trimmed) return true;
	if (/^(?:https?|file):\/\/\S+$/i.test(trimmed)) return true;
	const names = new Set(
		files.map((file) => (file.name || "").trim()).filter(Boolean),
	);
	if (!names.size) return false;
	const lines = trimmed
		.split(/\r?\n/)
		.map((line) => line.trim())
		.filter(Boolean);
	return (
		lines.length > 0 &&
		lines.every((line) => {
			const base = line.split(/[\\/]/).pop() || line;
			return names.has(line) || names.has(base);
		})
	);
};

const extractImageTransfer = (
	transfer: DataTransfer | null | undefined,
	{ allowRawFiles }: { allowRawFiles: boolean },
): { candidates: UploadCandidate[]; blockedExternal: boolean } => {
	if (!transfer) return { candidates: [], blockedExternal: false };
	const rawFiles = collectTransferImageFiles(transfer);
	const html = transfer.getData?.("text/html") || "";
	const plain = transfer.getData?.("text/plain") || "";
	const htmlImages = parseImageOnlyHtml(html);

	if (rawFiles.length > 0) {
		const isAllowed =
			allowRawFiles ||
			(html.trim()
				? htmlImages !== null
				: isPlainTextCompanionToFiles(plain, rawFiles));
		if (!isAllowed) {
			return { candidates: [], blockedExternal: false };
		}
		const singleAlt =
			rawFiles.length === 1 && htmlImages?.length === 1
				? htmlImages[0].alt
				: "";
		return {
			candidates: rawFiles.map((file, index) => ({
				file,
				alt: index === 0 && singleAlt ? singleAlt : undefined,
			})),
			blockedExternal: false,
		};
	}

	if (!htmlImages) {
		return { candidates: [], blockedExternal: false };
	}

	const dataCandidates: UploadCandidate[] = [];
	let hasExternal = false;
	let hasOwned = false;
	for (const image of htmlImages) {
		if (image.src.startsWith("data:image/")) {
			const decoded = dataUrlToImageFile(image.src);
			if (decoded) {
				dataCandidates.push({
					file: decoded,
					alt: image.alt || undefined,
				});
			}
		} else if (isOwnedOrLocalImageUrl(image.src)) {
			hasOwned = true;
		} else if (/^https?:\/\//i.test(image.src)) {
			hasExternal = true;
		}
	}

	if (dataCandidates.length > 0) {
		return { candidates: dataCandidates, blockedExternal: false };
	}
	if (hasExternal && !hasOwned) {
		return { candidates: [], blockedExternal: true };
	}
	return { candidates: [], blockedExternal: false };
};

export const extractPastedImageFiles = (
	clipboardData: DataTransfer | null | undefined,
): File[] =>
	extractImageTransfer(clipboardData, { allowRawFiles: false }).candidates.map(
		(candidate) => candidate.file,
	);

export const extractDroppedImageFiles = (
	dataTransfer: DataTransfer | null | undefined,
): File[] =>
	extractImageTransfer(dataTransfer, { allowRawFiles: true }).candidates.map(
		(candidate) => candidate.file,
	);

const resizeImageIfNeeded = async (file: File): Promise<File> => {
	const normalized = ensureImageFilename(file);
	// Preserve animated GIFs and vector SVGs without rasterizing them.
	if (normalized.type === "image/gif" || normalized.type === "image/svg+xml") {
		return normalized;
	}
	if (
		typeof Image === "undefined" ||
		typeof URL === "undefined" ||
		typeof URL.createObjectURL !== "function"
	) {
		return normalized;
	}

	return new Promise<File>((resolve) => {
		const img = new Image();
		const objectUrl = URL.createObjectURL(normalized);
		const finish = (result: File) => {
			URL.revokeObjectURL?.(objectUrl);
			resolve(result);
		};

		img.onload = () => {
			const scale = Math.min(
				MAX_IMAGE_WIDTH / (img.width || MAX_IMAGE_WIDTH),
				MAX_IMAGE_HEIGHT / (img.height || MAX_IMAGE_HEIGHT),
				1,
			);
			if (scale >= 1) {
				finish(normalized);
				return;
			}
			const canvas = document.createElement("canvas");
			const ctx = canvas.getContext?.("2d");
			if (!ctx) {
				finish(normalized);
				return;
			}
			const width = Math.max(1, Math.round(img.width * scale));
			const height = Math.max(1, Math.round(img.height * scale));
			canvas.width = width;
			canvas.height = height;
			if (normalized.type === "image/jpeg" || normalized.type === "image/jpg") {
				ctx.fillStyle = "#FFFFFF";
				ctx.fillRect(0, 0, width, height);
			}
			ctx.drawImage(img, 0, 0, width, height);
			canvas.toBlob(
				(blob) => {
					if (!blob) {
						finish(normalized);
						return;
					}
					finish(
						new File([blob], normalized.name, {
							type: normalized.type || "image/png",
							lastModified: Date.now(),
						}),
					);
				},
				normalized.type || "image/png",
				0.92,
			);
		};

		img.onerror = () => {
			finish(normalized);
		};

		img.src = objectUrl;
	});
};

const createPlaceholderWidget = (
	id: string,
	previewUrl: string | null,
	label: string,
) => {
	const wrapper = document.createElement("div");
	wrapper.dataset.role = "image-upload-placeholder";
	wrapper.dataset.uploadId = id;
	wrapper.contentEditable = "false";
	wrapper.setAttribute("role", "status");
	wrapper.setAttribute("aria-live", "polite");
	wrapper.className =
		"my-3 flex items-center gap-3 rounded-md border border-dashed border-base-light bg-base-bg/70 px-3 py-2.5 font-sans text-sm text-base-dark select-none";

	if (previewUrl) {
		const thumb = document.createElement("img");
		thumb.src = previewUrl;
		thumb.alt = "";
		thumb.className =
			"h-12 w-12 shrink-0 rounded object-cover opacity-75 !m-0 !w-12";
		wrapper.appendChild(thumb);
	}

	const text = document.createElement("span");
	text.dataset.role = "upload-placeholder-label";
	text.className = "truncate font-medium";
	text.textContent = label;
	wrapper.appendChild(text);

	return wrapper;
};

export const ImageUploadPlaceholder = Extension.create<
	Record<never, never>,
	ImageUploadStorage
>({
	name: "imageUploadPlaceholder",

	addStorage() {
		return {
			handlePaste: null,
			handleDrop: null,
		};
	},

	addProseMirrorPlugins() {
		const storage = this.storage;
		return [
			new Plugin<DecorationSet>({
				key: IMAGE_UPLOAD_PLUGIN_KEY,
				state: {
					init() {
						return DecorationSet.empty;
					},
					apply(tr, set) {
						let next = set.map(tr.mapping, tr.doc);
						const meta = tr.getMeta(IMAGE_UPLOAD_PLUGIN_KEY) as
							| PlaceholderMeta
							| undefined;
						if (!meta) return next;

						if (meta.add) {
							const { id, pos, previewUrl, label } = meta.add;
							const clampedPos = Math.max(
								0,
								Math.min(pos, tr.doc.content.size),
							);
							const widget = Decoration.widget(
								clampedPos,
								() => createPlaceholderWidget(id, previewUrl, label),
								{ id, previewUrl, label },
							);
							next = next.add(tr.doc, [widget]);
						}

						if (meta.update) {
							const { id, label } = meta.update;
							const found = next.find(
								undefined,
								undefined,
								(spec) => spec.id === id,
							);
							if (found.length) {
								const existing = found[0];
								const spec = existing.spec as {
									id: string;
									previewUrl: string | null;
								};
								next = next.remove(found);
								const replacement = Decoration.widget(
									existing.from,
									() => createPlaceholderWidget(id, spec.previewUrl, label),
									{ id, previewUrl: spec.previewUrl, label },
								);
								next = next.add(tr.doc, [replacement]);
							}
						}

						if (meta.remove) {
							const found = next.find(
								undefined,
								undefined,
								(spec) => spec.id === meta.remove,
							);
							if (found.length) {
								next = next.remove(found);
							}
						}

						return next;
					},
				},
				props: {
					decorations(state) {
						return IMAGE_UPLOAD_PLUGIN_KEY.getState(state);
					},
					handleDOMEvents: {
						paste(view, event) {
							return storage.handlePaste?.(view, event) ?? false;
						},
						drop(view, event) {
							const internalDrag = Boolean(
								(view as EditorView & { dragging?: unknown }).dragging,
							);
							return storage.handleDrop?.(view, event, internalDrag) ?? false;
						},
					},
				},
			}),
		];
	},
});

const findPlaceholderPos = (editor: Editor, id: string): number | null => {
	const set = IMAGE_UPLOAD_PLUGIN_KEY.getState(editor.state);
	if (!set) return null;
	const found = set.find(undefined, undefined, (spec) => spec.id === id);
	return found.length ? found[0].from : null;
};

let uploadSequence = 0;

export class ImageUploadController {
	declare toolbar: EditorUIContext;
	declare editor: Editor;
	declare _destroyed: boolean;
	declare _dragDepth: number;
	declare _previewUrls: Set<string>;
	declare _notice: HTMLDivElement | null;
	declare _noticeTimer: ReturnType<typeof setTimeout> | null;
	declare _surface: HTMLElement | null;
	declare _onDragEnter: (event: DragEvent) => void;
	declare _onDragOver: (event: DragEvent) => void;
	declare _onDragLeave: (event: DragEvent) => void;
	declare _onSurfaceDrop: (event: DragEvent) => void;

	constructor(toolbar: EditorUIContext) {
		this.toolbar = toolbar;
		this.editor = toolbar.editor;
		this._destroyed = false;
		this._dragDepth = 0;
		this._previewUrls = new Set();
		this._notice = null;
		this._noticeTimer = null;
		this._surface = null;

		this._onDragEnter = this._handleDragEnter.bind(this);
		this._onDragOver = this._handleDragOver.bind(this);
		this._onDragLeave = this._handleDragLeave.bind(this);
		this._onSurfaceDrop = (event: DragEvent) => {
			this._dragDepth = 0;
			this._setDropActive(false);
			if (event.defaultPrevented) return;
			// Handle drops landing on outer editor padding outside .ProseMirror.
			this._handleDrop(event, false);
		};
	}

	_dropSurface(): HTMLElement | null {
		return this.toolbar.document.container || this.editor.view?.dom || null;
	}

	init() {
		if (this._destroyed || !this.editor.view?.dom) return this;
		const storage = this.editor.storage?.imageUploadPlaceholder;
		if (storage) {
			storage.handlePaste = (_view, event) => this._handlePaste(event);
			storage.handleDrop = (_view, event, moved) =>
				this._handleDrop(event, moved);
		}
		const surface = this._dropSurface();
		this._surface = surface;
		surface?.addEventListener("dragenter", this._onDragEnter);
		surface?.addEventListener("dragover", this._onDragOver);
		surface?.addEventListener("dragleave", this._onDragLeave);
		surface?.addEventListener("drop", this._onSurfaceDrop);
		return this;
	}

	_canUpload(): boolean {
		if (this._destroyed || this.editor.isDestroyed || !this.editor.isEditable) {
			return false;
		}
		if (this.toolbar.publicLimited) return false;
		return Boolean(
			this.toolbar.document.addDraftImage || this.toolbar.endpoints?.addImage,
		);
	}

	_hasDraggedFiles(event: DragEvent): boolean {
		const types = event.dataTransfer?.types;
		if (!types) return false;
		return Array.from(types).includes("Files");
	}

	_setDropActive(active: boolean) {
		const container =
			this._surface ||
			this.toolbar.document.container ||
			(this.editor.isDestroyed ? null : this.editor.view?.dom);
		if (!container) return;
		if (active) {
			container.dataset.imageDrop = "true";
		} else {
			delete container.dataset.imageDrop;
		}
	}

	_handlePaste(event: ClipboardEvent): boolean {
		if (event.defaultPrevented || !this._canUpload()) return false;
		const { candidates, blockedExternal } = extractImageTransfer(
			event.clipboardData,
			{ allowRawFiles: false },
		);
		if (candidates.length > 0) {
			event.preventDefault();
			void this.uploadCandidates(candidates, this.editor.state.selection.from);
			return true;
		}
		if (blockedExternal) {
			event.preventDefault();
			this._showError(EXTERNAL_IMAGE_DROP_NOTICE);
			return true;
		}
		return false;
	}

	_handleDragEnter(event: DragEvent) {
		if (!this._canUpload() || !this._hasDraggedFiles(event)) return;
		this._dragDepth += 1;
		this._setDropActive(true);
	}

	_handleDragOver(event: DragEvent) {
		if (!this._canUpload() || !this._hasDraggedFiles(event)) return;
		event.preventDefault();
		if (event.dataTransfer) event.dataTransfer.dropEffect = "copy";
		this._setDropActive(true);
	}

	_handleDragLeave(event: DragEvent) {
		if (!this._hasDraggedFiles(event)) return;
		this._dragDepth = Math.max(0, this._dragDepth - 1);
		if (this._dragDepth === 0) this._setDropActive(false);
	}

	_handleDrop(event: DragEvent, moved: boolean): boolean {
		this._dragDepth = 0;
		this._setDropActive(false);
		if (moved || event.defaultPrevented || !this._canUpload()) return false;
		const { candidates, blockedExternal } = extractImageTransfer(
			event.dataTransfer,
			{ allowRawFiles: true },
		);
		if (candidates.length > 0) {
			event.preventDefault();
			const coords = this.editor.view.posAtCoords({
				left: event.clientX,
				top: event.clientY,
			});
			const insertPos = coords?.pos ?? this.editor.state.selection.from;
			void this.uploadCandidates(candidates, insertPos);
			return true;
		}
		if (blockedExternal) {
			event.preventDefault();
			this._showError(EXTERNAL_IMAGE_DROP_NOTICE);
			return true;
		}
		return false;
	}

	async uploadFiles(files: File[], insertPos: number) {
		await this.uploadCandidates(
			files.map((file) => ({ file })),
			insertPos,
		);
	}

	async uploadCandidates(candidates: UploadCandidate[], insertPos: number) {
		let nextPos = insertPos;
		for (const candidate of candidates) {
			if (this._destroyed || this.editor.isDestroyed) return;
			const insertedEnd = await this.uploadFile(
				candidate.file,
				nextPos,
				candidate.alt,
			);
			if (typeof insertedEnd === "number") {
				nextPos = insertedEnd;
			}
		}
	}

	async uploadFile(
		file: File,
		pos: number,
		alt?: string,
	): Promise<number | null> {
		if (!this._canUpload()) return null;
		if (!isLikelyImageFile(file)) {
			this._showError(
				"Only image files can be dropped or pasted directly into the document.",
			);
			return null;
		}
		if (file.size > MAX_IMAGE_UPLOAD_BYTES) {
			const sizeMb = (file.size / (1024 * 1024)).toFixed(1);
			this._showError(
				`Image is too large (${sizeMb}MB). Maximum size is 100MB.`,
			);
			return null;
		}

		const id = `upload-${++uploadSequence}`;
		const previewUrl =
			typeof URL !== "undefined" && typeof URL.createObjectURL === "function"
				? URL.createObjectURL(file)
				: null;
		if (previewUrl) this._previewUrls.add(previewUrl);

		this._dispatchPlaceholder({
			add: {
				id,
				pos,
				previewUrl,
				label: `Uploading ${file.name || "image"}…`,
			},
		});

		try {
			const processed = await resizeImageIfNeeded(file);
			if (this._destroyed || this.editor.isDestroyed) return null;

			const src = await this._uploadProcessedFile(processed, (percent) => {
				this._dispatchPlaceholder({
					update: {
						id,
						label: `Uploading ${processed.name} — ${percent}%`,
					},
				});
			});
			if (this._destroyed || this.editor.isDestroyed) return null;

			if (!src) {
				this._showError(`Could not upload ${processed.name}.`);
				return null;
			}

			const mappedPos =
				findPlaceholderPos(this.editor, id) ??
				Math.min(pos, this.editor.state.doc.content.size);
			this._dispatchPlaceholder({ remove: id });
			this._hideError();

			const insertAt = Math.max(
				0,
				Math.min(mappedPos, this.editor.state.doc.content.size),
			);
			const trimmedAlt = (alt || "").trim().slice(0, 500);
			const imageAttrs: { src: string; alt?: string } = { src };
			if (trimmedAlt) imageAttrs.alt = trimmedAlt;
			const beforeSize = this.editor.state.doc.content.size;
			this.editor
				.chain()
				.insertContentAt(insertAt, { type: "image", attrs: imageAttrs })
				.run();
			const delta = Math.max(
				1,
				this.editor.state.doc.content.size - beforeSize,
			);
			return Math.min(insertAt + delta, this.editor.state.doc.content.size);
		} catch (error) {
			const message =
				error instanceof Error && error.message
					? error.message
					: `Could not upload ${file.name || "image"}.`;
			this._showError(message);
			return null;
		} finally {
			this._dispatchPlaceholder({ remove: id });
			if (previewUrl) {
				URL.revokeObjectURL?.(previewUrl);
				this._previewUrls.delete(previewUrl);
			}
		}
	}

	async _uploadProcessedFile(
		file: File,
		onProgress: (percent: number) => void,
	): Promise<string | null> {
		if (this.toolbar.document.addDraftImage) {
			return this.toolbar.document.addDraftImage(file);
		}

		const route = this.toolbar.endpoints?.addImage;
		if (!route) return null;

		const formData = new FormData();
		formData.set("role", "upload");
		formData.set("content", this.editor.getText());

		let uploadedDirectly = false;
		if (file.size > 0) {
			try {
				const session = await directUpload.createSession({
					route,
					file,
					inputName: IMAGE_INPUT_NAME,
					replaceErrorPage: false,
				});
				const metadata = await directUpload.upload({
					file,
					sessionUrl: session.session_url,
					chunkSize: session.chunk_size,
					onProgress: (loaded, total) => {
						const percent = total ? Math.round((loaded / total) * 100) : 0;
						onProgress(percent);
					},
				});
				formData.set(
					"direct_uploads",
					JSON.stringify([
						{
							token: session.token,
							input_name: IMAGE_INPUT_NAME,
							filename: file.name,
							content_type: file.type || "application/octet-stream",
							size: file.size,
							generation: metadata.generation,
							path: metadata.name,
						},
					]),
				);
				uploadedDirectly = true;
			} catch {
				if (file.size > DIRECT_UPLOAD_FALLBACK_LIMIT) {
					throw new Error(
						`Could not upload ${file.name}. Try again in a moment.`,
					);
				}
			}
		}

		if (!uploadedDirectly) {
			formData.set(IMAGE_INPUT_NAME, file, file.name);
		}

		const response = await request.post<{ src?: string; error?: string }>(
			route,
			formData,
			{ replaceErrorPage: false },
		);
		if (response?.ok && response.src) {
			return response.src;
		}
		throw new Error(
			response?.error || `Could not upload ${file.name || "image"}.`,
		);
	}

	_dispatchPlaceholder(meta: PlaceholderMeta) {
		if (this._destroyed || this.editor.isDestroyed) return;
		if (!IMAGE_UPLOAD_PLUGIN_KEY.getState(this.editor.state)) return;
		this.editor.view.dispatch(
			this.editor.state.tr.setMeta(IMAGE_UPLOAD_PLUGIN_KEY, meta),
		);
	}

	_showError(message: string) {
		if (this._destroyed || !this.toolbar.element) return;
		if (!this._notice) {
			const notice = document.createElement("div");
			notice.dataset.role = "image-upload-error";
			notice.setAttribute("role", "alert");
			notice.className =
				"mt-2 flex items-center justify-between gap-2 rounded-md border border-delete-light bg-delete-bg px-3 py-1.5 text-xs text-delete-dark";
			const text = document.createElement("span");
			text.dataset.role = "message";
			const close = document.createElement("button");
			close.type = "button";
			close.setAttribute("aria-label", "Dismiss upload error");
			close.className =
				"cursor-pointer rounded px-1.5 py-0.5 font-semibold hover:bg-surface/60";
			close.textContent = "Dismiss";
			close.addEventListener("click", () => this._hideError());
			notice.append(text, close);
			this.toolbar.element.appendChild(notice);
			this._notice = notice;
		}
		const text = this._notice.querySelector("[data-role='message']");
		if (text) text.textContent = message;
		this._notice.hidden = false;
		if (this._noticeTimer !== null) clearTimeout(this._noticeTimer);
		this._noticeTimer = setTimeout(() => {
			this._noticeTimer = null;
			this._hideError();
		}, ERROR_AUTO_HIDE_MS);
	}

	_hideError() {
		if (this._noticeTimer !== null) {
			clearTimeout(this._noticeTimer);
			this._noticeTimer = null;
		}
		if (this._notice) this._notice.hidden = true;
	}

	destroy() {
		if (this._destroyed) return;
		this._destroyed = true;
		this._dragDepth = 0;
		this._setDropActive(false);
		this._hideError();
		this._notice?.remove();
		this._notice = null;
		const storage = this.editor.storage?.imageUploadPlaceholder;
		if (storage) {
			storage.handlePaste = null;
			storage.handleDrop = null;
		}
		const surface = this._surface;
		this._surface = null;
		surface?.removeEventListener("dragenter", this._onDragEnter);
		surface?.removeEventListener("dragover", this._onDragOver);
		surface?.removeEventListener("dragleave", this._onDragLeave);
		surface?.removeEventListener("drop", this._onSurfaceDrop);
		for (const url of this._previewUrls) {
			URL.revokeObjectURL?.(url);
		}
		this._previewUrls.clear();
	}
}
