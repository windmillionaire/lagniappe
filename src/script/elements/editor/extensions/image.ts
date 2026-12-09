import { mergeAttributes } from "@tiptap/core";
import Image from "@tiptap/extension-image";

type ImageAlignment = "left" | "center" | "right";
type ImageFloat = "left" | "right" | "none";

declare module "@tiptap/core" {
	interface Commands<ReturnType> {
		customImage: {
			setImageWidth: (delta: number) => ReturnType;
			setImageWidthPercent: (width: number) => ReturnType;
			setImageFloat: (float: ImageFloat) => ReturnType;
			setImageAlignment: (alignment: ImageAlignment) => ReturnType;
			setImageAlt: (alt: string) => ReturnType;
			setImageCaption: (caption: string) => ReturnType;
		};
	}
}

export const sanitizeImageText = (value: unknown): string | null => {
	const cleaned = Array.from(String(value ?? "").replace(/[\r\n\t]+/g, " "))
		.filter((char) => {
			const code = char.charCodeAt(0);
			return code >= 32 && code !== 127;
		})
		.join("")
		.replace(/\s+/g, " ")
		.trim()
		.slice(0, 500);
	return cleaned || null;
};

const parseImageAlignment = (style: CSSStyleDeclaration): ImageAlignment => {
	if (style.marginLeft === "auto" && style.marginRight === "auto") {
		return "center";
	}
	if (style.marginLeft === "auto") return "right";
	if (style.marginRight === "auto") return "left";
	return "center";
};

const getImageStyles = (attrs: {
	width?: string;
	float?: string;
	alignment?: string;
}) => {
	const styles = [`width: ${attrs.width || "100%"}`, "display: block"];

	if (attrs.float && attrs.float !== "none") {
		styles.push(
			`float: ${attrs.float}`,
			attrs.float === "left" ? "margin: 0 1em 1em 0" : "margin: 0 0 1em 1em",
		);
	} else {
		styles.push("float: none");
		switch (attrs.alignment) {
			case "left":
				styles.push("margin-right: auto", "margin-left: 0");
				break;
			case "right":
				styles.push("margin-left: auto", "margin-right: 0");
				break;
			default:
				styles.push("margin-left: auto", "margin-right: auto");
		}
	}

	return styles.join("; ");
};

export const CustomImage = Image.extend({
	addAttributes() {
		return {
			...this.parent?.(),
			caption: {
				default: null,
				rendered: false,
				parseHTML: (element) => {
					if (element.tagName === "FIGURE") {
						return sanitizeImageText(
							element.querySelector("figcaption")?.textContent,
						);
					}
					return null;
				},
			},
			width: {
				default: "100%",
				rendered: false,
				parseHTML: (element) => element.style.width || "100%",
			},
			float: {
				default: "none",
				rendered: false,
				parseHTML: (element) => element.style.float || "none",
			},
			alignment: {
				default: "center",
				rendered: false,
				parseHTML: (element) => parseImageAlignment(element.style),
			},
		};
	},

	parseHTML() {
		return [
			{
				tag: "figure",
				priority: 60,
				getAttrs: (node) => {
					if (!(node instanceof HTMLElement)) return false;
					const img = node.querySelector("img");
					const src = img?.getAttribute("src");
					if (!img || !src) return false;
					if (
						!this.options.allowBase64 &&
						src.trim().toLowerCase().startsWith("data:")
					) {
						return false;
					}
					const style =
						node.style.width ||
						node.style.float ||
						node.style.marginLeft ||
						node.style.marginRight
							? node.style
							: img.style;
					const figcaption = node.querySelector("figcaption");
					return {
						src,
						alt: sanitizeImageText(img.getAttribute("alt")),
						title: sanitizeImageText(img.getAttribute("title")),
						caption: sanitizeImageText(figcaption?.textContent),
						width: style.width || "100%",
						float: style.float || "none",
						alignment: parseImageAlignment(style),
					};
				},
			},
			...(this.parent?.() ?? []),
		];
	},

	renderHTML({ node, HTMLAttributes }) {
		const caption = sanitizeImageText(node.attrs.caption);
		const style = getImageStyles(node.attrs);
		if (!caption) {
			return [
				"img",
				mergeAttributes(this.options.HTMLAttributes, HTMLAttributes, {
					style,
				}),
			];
		}
		return [
			"figure",
			{ "data-type": "image", style },
			["img", mergeAttributes(this.options.HTMLAttributes, HTMLAttributes)],
			["figcaption", {}, caption],
		];
	},

	addNodeView() {
		return ({ node, HTMLAttributes }) => {
			const createImage = () => {
				const img = document.createElement("img");
				const configuredAttrs = mergeAttributes(
					this.options.HTMLAttributes,
					HTMLAttributes,
				);
				for (const [attr, value] of Object.entries(configuredAttrs)) {
					if (value !== null && value !== undefined && value !== false) {
						img.setAttribute(attr, String(value));
					}
				}
				return img;
			};

			const syncImage = (
				img: HTMLImageElement,
				current: typeof node,
				applyLayoutStyle: boolean,
			) => {
				const nextSrc = current.attrs.src ?? "";
				if (img.getAttribute("src") !== nextSrc) {
					img.setAttribute("src", nextSrc);
				}
				img.alt = current.attrs.alt || "";
				if (current.attrs.title) {
					img.title = current.attrs.title;
				} else {
					img.removeAttribute("title");
				}
				if (applyLayoutStyle) {
					img.style.cssText = getImageStyles(current.attrs);
				} else {
					img.removeAttribute("style");
				}
			};

			const initialCaption = sanitizeImageText(node.attrs.caption);
			const img = createImage();

			if (!initialCaption) {
				syncImage(img, node, true);
				return {
					dom: img,
					update(updatedNode) {
						if (updatedNode.type.name !== "image") return false;
						if (sanitizeImageText(updatedNode.attrs.caption)) return false;
						syncImage(img, updatedNode, true);
						return true;
					},
				};
			}

			const figure = document.createElement("figure");
			figure.className = "editor-image-figure";
			figure.dataset.type = "image";

			const figcaption = document.createElement("figcaption");
			figcaption.className = "editor-image-caption";
			figure.append(img, figcaption);

			const syncFigure = (current: typeof node, captionText: string) => {
				figure.style.cssText = getImageStyles(current.attrs);
				syncImage(img, current, false);
				figcaption.textContent = captionText;
			};
			syncFigure(node, initialCaption);

			return {
				dom: figure,
				update(updatedNode) {
					if (updatedNode.type.name !== "image") return false;
					const nextCaption = sanitizeImageText(updatedNode.attrs.caption);
					if (!nextCaption) return false;
					syncFigure(updatedNode, nextCaption);
					return true;
				},
			};
		};
	},

	addCommands() {
		return {
			...this.parent?.(),
			setImageWidth:
				(delta) =>
				({ tr, dispatch }) => {
					const { selection } = tr;
					const node = tr.doc.nodeAt(selection.from);
					if (node && node.type.name === "image") {
						const currentWidth = parseInt(node.attrs.width, 10) || 100;
						const newWidth = Math.max(10, Math.min(100, currentWidth + delta));
						if (dispatch) {
							tr.setNodeMarkup(selection.from, null, {
								...node.attrs,
								width: `${newWidth}%`,
							});
							dispatch(tr);
						}
						return true;
					}
					return false;
				},
			setImageWidthPercent:
				(width) =>
				({ tr, dispatch }) => {
					const { selection } = tr;
					const node = tr.doc.nodeAt(selection.from);
					if (node && node.type.name === "image") {
						const clamped = Math.max(10, Math.min(100, Math.round(width)));
						if (dispatch) {
							tr.setNodeMarkup(selection.from, null, {
								...node.attrs,
								width: `${clamped}%`,
							});
							dispatch(tr);
						}
						return true;
					}
					return false;
				},
			setImageAlt:
				(alt) =>
				({ tr, dispatch }) => {
					const { selection } = tr;
					const node = tr.doc.nodeAt(selection.from);
					if (node && node.type.name === "image") {
						const cleaned = sanitizeImageText(alt);
						if (dispatch) {
							tr.setNodeMarkup(selection.from, null, {
								...node.attrs,
								alt: cleaned,
							});
							dispatch(tr);
						}
						return true;
					}
					return false;
				},
			setImageCaption:
				(caption) =>
				({ tr, dispatch }) => {
					const { selection } = tr;
					const node = tr.doc.nodeAt(selection.from);
					if (node && node.type.name === "image") {
						const cleaned = sanitizeImageText(caption);
						if (dispatch) {
							tr.setNodeMarkup(selection.from, null, {
								...node.attrs,
								caption: cleaned,
							});
							dispatch(tr);
						}
						return true;
					}
					return false;
				},
			setImageFloat:
				(float) =>
				({ tr, dispatch }) => {
					const { selection } = tr;
					const node = tr.doc.nodeAt(selection.from);
					if (node && node.type.name === "image") {
						if (dispatch) {
							tr.setNodeMarkup(selection.from, null, {
								...node.attrs,
								float,
								alignment: float === "none" ? node.attrs.alignment : "center",
							});
							dispatch(tr);
						}
						return true;
					}
					return false;
				},
			setImageAlignment:
				(alignment) =>
				({ tr, dispatch }) => {
					const { selection } = tr;
					const node = tr.doc.nodeAt(selection.from);
					if (node && node.type.name === "image") {
						if (dispatch) {
							tr.setNodeMarkup(selection.from, null, {
								...node.attrs,
								alignment,
								float: "none",
							});
							dispatch(tr);
						}
						return true;
					}
					return false;
				},
		};
	},
});
