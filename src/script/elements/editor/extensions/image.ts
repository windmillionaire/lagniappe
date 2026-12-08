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
		};
	}
}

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
				parseHTML: (element) => {
					const style = element.style;
					if (style.marginLeft === "auto" && style.marginRight === "auto")
						return "center";
					if (style.marginLeft === "auto") return "right";
					if (style.marginRight === "auto") return "left";
					return "center";
				},
			},
		};
	},

	renderHTML({ node, HTMLAttributes }) {
		return [
			"img",
			mergeAttributes(this.options.HTMLAttributes, HTMLAttributes, {
				style: getImageStyles(node.attrs),
			}),
		];
	},

	addNodeView() {
		return ({ node, HTMLAttributes }) => {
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
			const syncNodeAttrs = (current: typeof node) => {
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
				img.style.cssText = getImageStyles(current.attrs);
			};
			syncNodeAttrs(node);

			return {
				dom: img,
				update(updatedNode) {
					if (updatedNode.type.name !== "image") return false;
					syncNodeAttrs(updatedNode);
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
						const cleaned = Array.from(String(alt ?? ""))
							.filter((char) => {
								const code = char.charCodeAt(0);
								return code >= 32 && code !== 127;
							})
							.join("")
							.trim()
							.slice(0, 500);
						if (dispatch) {
							tr.setNodeMarkup(selection.from, null, {
								...node.attrs,
								alt: cleaned || null,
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
