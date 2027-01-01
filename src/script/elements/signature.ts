import { STYLES } from "../generated/styles.mjs";
import { setIcon } from "../shared/icons.ts";
import { debounce } from "../shared/index.ts";
import { areEqual } from "../shared/utilities.ts";
import { BaseElement, dispatchFieldChange } from "./base/baseElement.ts";
import { primitives } from "./primitives.ts";

export class SignatureElement extends BaseElement {
	declare signatureInput?: HTMLInputElement;
	declare signature?: Signature;

	get value() {
		return this.signatureInput?.value ?? null;
	}

	get previewSubmission(): unknown {
		if (this.signature?.fileInput?.files?.length && this.signature.canvas) {
			return this.signature.canvas.toDataURL("image/png");
		}
		return this.signatureInput?.value ? this.submission : null;
	}

	get snapshotValue(): unknown {
		const file = this.signature?.fileInput?.files?.[0];
		if (file) {
			return {
				pendingFile: {
					name: file.name,
					size: file.size,
					type: file.type,
					lastModified: file.lastModified,
				},
			};
		}
		return this.signatureInput?.value ? (this.submission ?? null) : null;
	}

	changed(value: unknown) {
		if (areEqual(this.value, value)) return false;
		return true;
	}

	get read() {
		if (this._read) return this._read;

		this._read = document.createElement("div");
		this._read.className = STYLES.signature.pad;

		const signature = this._read.appendChild(document.createElement("img"));
		signature.src = String(this.submission);
		signature.alt = "Signature";

		if (this.submission && this.signatureInput) {
			this.signatureInput.value = this.schema.id;
		}

		this._read.classList.add("group-data-[mode=edit]/element:hidden");

		return this._read;
	}

	get edit() {
		if (this._edit) return this._edit;

		this._edit = document.createElement("div");
		this._edit.className = "flex flex-col gap-2";
		if (this.label) {
			const label = primitives.label({
				label: this.label,
				tag: "h3",
			});
			this._edit.appendChild(label);
		}

		this.signatureInput = this._edit.appendChild(
			primitives.input({
				name: this.schema.id,
				type: "hidden",
			}),
		);
		if (this.submission) {
			this.signatureInput.value = this.schema.id;
		}

		const signatureContainer = this._edit.appendChild(
			document.createElement("div"),
		);
		signatureContainer.dataset.role = "signature";
		signatureContainer.className = STYLES.signature.pad;

		const reset = signatureContainer.appendChild(
			document.createElement("button"),
		);
		reset.type = "button";
		reset.className = STYLES.signature.reset;
		reset.dataset.role = "reset-signature";
		reset.setAttribute("aria-label", "Clear signature");
		reset.title = "Clear signature";

		const resetIcon = reset.appendChild(document.createElement("span"));
		setIcon(resetIcon, "reset");

		const signature = new Signature(
			signatureContainer,
			typeof this.submission === "string" ? this.submission : null,
			this.schema.id,
		);
		this.signature = signature;
		this.signature.init();
		this.destroyables.push(this.signature);

		reset.addEventListener("click", () => this.clear());

		this._edit.addEventListener("updated", () => {
			if (!this.signatureInput) return;
			this.signatureInput.value = signature.inputName;
			// Always notify on draw: redrawing over an existing signature replaces the blob.
			dispatchFieldChange(this.signatureInput);
		});

		signatureContainer.classList.add("group-data-[mode=read]/element:hidden");

		return this._edit;
	}

	clear() {
		const hadValue = Boolean(
			this.submission ||
				this.signatureInput?.value ||
				this.signature?.fileInput?.files?.length,
		);
		this.submission = null;
		if (this.signature) {
			this.signature.clear();
		}
		if (this.signatureInput) {
			this.signatureInput.value = "";
			if (hadValue) dispatchFieldChange(this.signatureInput);
		}
	}
}

export class Signature {
	declare container: HTMLElement;
	declare imageUrl: string | null;
	declare inputName: string;
	declare canvas: HTMLCanvasElement | null;
	declare ctx: CanvasRenderingContext2D | null;
	declare isDrawing: boolean;
	declare lastX: number;
	declare lastY: number;
	declare fileInput: HTMLInputElement | null;
	declare resizeObserver: ResizeObserver | null;
	declare intersectionObserver: IntersectionObserver | null;
	declare resetButton: HTMLButtonElement | null;
	declare boundHandlers: {
		resize?: () => void;
		pointerDown?: (event: PointerEvent) => void;
		pointerMove?: (event: PointerEvent) => void;
		pointerUp?: () => void;
		pointerLeave?: () => void;
	};
	declare debouncedSave: (() => void) & { cancel(): void };
	declare _destroyed: boolean;

	constructor(
		container: HTMLElement,
		imageUrl: string | null = null,
		inputName = "signature-image",
	) {
		this.container = container;
		this.imageUrl = imageUrl;
		this.inputName = inputName;
		this.canvas = null;
		this.ctx = null;
		this.isDrawing = false;
		this.lastX = 0;
		this.lastY = 0;
		this.fileInput = null;
		this.resizeObserver = null;
		this.intersectionObserver = null;
		this.resetButton = null;
		this.boundHandlers = {};
		this._destroyed = false;
		this.debouncedSave = debounce(() => this.saveSignature(), 300);
	}

	init() {
		this.canvas = this.container.appendChild(document.createElement("canvas"));
		this.canvas.className = `touch-none select-none cursor-crosshair`;

		this.fileInput = this.container.appendChild(
			document.createElement("input"),
		);
		this.fileInput.type = "file";
		this.fileInput.name = this.inputName;
		this.fileInput.accept = "image/png";
		this.fileInput.style.display = "none";

		this.ctx = this.canvas.getContext("2d", { willReadFrequently: true });

		this.setupCanvas();
		this.attachEventListeners();

		if (this.imageUrl) {
			this.loadSignature(this.imageUrl);
		}
	}

	setupCanvas() {
		// Use IntersectionObserver to set initial size when visible
		this.intersectionObserver = new IntersectionObserver(
			(entries, observer) => {
				for (const entry of entries) {
					if (entry.isIntersecting) {
						this.resizeCanvas();
						observer.disconnect();
					}
				}
			},
			{ threshold: 0.1 },
		);
		this.intersectionObserver.observe(this.container);

		// Watch for container size changes
		this.resizeObserver = new ResizeObserver(() => {
			this.resizeCanvas();
		});
		this.resizeObserver.observe(this.container);

		// Watch for window resize
		this.boundHandlers.resize = () => this.resizeCanvas();
		window.addEventListener("resize", this.boundHandlers.resize);
	}

	resizeCanvas() {
		const { canvas, ctx, fileInput } = this;
		if (!canvas || !ctx || !fileInput) return;
		const rect = this.container.getBoundingClientRect();

		// Skip resize when container is hidden (0 dimensions)
		if (rect.width === 0 || rect.height === 0) return;

		// Save current drawing
		const tempCanvas = document.createElement("canvas");
		const tempCtx = tempCanvas.getContext("2d");
		tempCanvas.width = canvas.width;
		tempCanvas.height = canvas.height;
		if (canvas.width > 0 && canvas.height > 0) {
			tempCtx?.drawImage(canvas, 0, 0);
		}

		// Resize canvas to container
		canvas.width = rect.width;
		canvas.height = rect.height;

		// Restore drawing
		const file = fileInput.files?.[0];
		if (file) {
			this.loadSignatureFromFile(file);
		} else if (tempCanvas.width > 0 && tempCanvas.height > 0) {
			ctx.drawImage(tempCanvas, 0, 0);
		}
	}

	attachEventListeners() {
		if (!this.canvas) return;
		this.boundHandlers.pointerDown = this.handlePointerDown.bind(this);
		this.boundHandlers.pointerMove = this.handlePointerMove.bind(this);
		this.boundHandlers.pointerUp = this.handlePointerUp.bind(this);
		this.boundHandlers.pointerLeave = this.handlePointerLeave.bind(this);

		this.canvas.addEventListener("pointerdown", this.boundHandlers.pointerDown);
		this.canvas.addEventListener("pointermove", this.boundHandlers.pointerMove);
		this.canvas.addEventListener("pointerup", this.boundHandlers.pointerUp);
		this.canvas.addEventListener(
			"pointerleave",
			this.boundHandlers.pointerLeave,
		);
	}

	handlePointerDown(e: PointerEvent) {
		if (!this.canvas || !this.ctx) return;
		e.preventDefault();
		this.isDrawing = true;
		const rect = this.canvas.getBoundingClientRect();
		this.lastX = e.clientX - rect.left;
		this.lastY = e.clientY - rect.top;

		// Configure drawing style
		this.ctx.strokeStyle = "#000000";
		this.ctx.lineWidth = 2;
		this.ctx.lineCap = "round";
		this.ctx.lineJoin = "round";
	}

	handlePointerMove(e: PointerEvent) {
		if (!this.isDrawing || !this.canvas || !this.ctx) return;

		e.preventDefault();
		const rect = this.canvas.getBoundingClientRect();
		const x = e.clientX - rect.left;
		const y = e.clientY - rect.top;

		this.ctx.beginPath();
		this.ctx.moveTo(this.lastX, this.lastY);
		this.ctx.lineTo(x, y);
		this.ctx.stroke();

		this.lastX = x;
		this.lastY = y;
	}

	handlePointerUp() {
		if (!this.isDrawing) return;
		this.isDrawing = false;
		this.debouncedSave();
	}

	handlePointerLeave() {
		if (!this.isDrawing) return;
		this.isDrawing = false;
		this.debouncedSave();
	}

	async saveSignature() {
		if (this._destroyed) return;
		const { canvas, fileInput } = this;
		if (!canvas || !fileInput) return;
		const blob = await new Promise<Blob | null>((resolve) => {
			canvas.toBlob(resolve, "image/png", 1.0);
		});
		if (!blob || this._destroyed) return;

		const file = new File([blob], "signature.png", {
			type: "image/png",
			lastModified: Date.now(),
		});

		const dataTransfer = new DataTransfer();
		dataTransfer.items.add(file);
		fileInput.files = dataTransfer.files;

		this.container.dispatchEvent(new CustomEvent("updated", { bubbles: true }));
	}

	async loadSignature(url: string) {
		return new Promise<void>((resolve, reject) => {
			const img = new Image();
			img.crossOrigin = "anonymous";

			img.onload = () => {
				this._drawImage(img);
				resolve();
			};

			img.onerror = (error) => {
				console.error("Failed to load signature image:", error);
				reject(error);
			};

			img.src = url;
		});
	}

	loadSignatureFromFile(file: File) {
		const reader = new FileReader();
		reader.onload = () => {
			if (typeof reader.result !== "string") return;
			const img = new Image();
			img.onload = () => this._drawImage(img);
			img.src = reader.result;
		};
		reader.readAsDataURL(file);
	}

	_drawImage(image: HTMLImageElement) {
		if (!this.canvas || !this.ctx) return;
		this.ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
		this.ctx.drawImage(image, 0, 0, this.canvas.width, this.canvas.height);
	}

	clear() {
		if (this.canvas)
			this.ctx?.clearRect(0, 0, this.canvas.width, this.canvas.height);
		if (this.fileInput) this.fileInput.value = "";
	}

	destroy() {
		this._destroyed = true;
		this.debouncedSave.cancel();
		// Disconnect observers
		if (this.resizeObserver) {
			this.resizeObserver.disconnect();
		}
		if (this.intersectionObserver) {
			this.intersectionObserver.disconnect();
		}

		// Remove event listeners
		if (this.boundHandlers.resize) {
			window.removeEventListener("resize", this.boundHandlers.resize);
		}

		if (this.canvas) {
			const { pointerDown, pointerMove, pointerUp, pointerLeave } =
				this.boundHandlers;
			if (pointerDown)
				this.canvas.removeEventListener("pointerdown", pointerDown);
			if (pointerMove)
				this.canvas.removeEventListener("pointermove", pointerMove);
			if (pointerUp) this.canvas.removeEventListener("pointerup", pointerUp);
			if (pointerLeave)
				this.canvas.removeEventListener("pointerleave", pointerLeave);
		}
	}
}
