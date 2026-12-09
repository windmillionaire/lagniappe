export const FORM_REGISTRY = {
	pinVersion: () => import("./pinVersion.ts"),
	setColor: () => import("./setColor.ts"),
	setFontFamily: () => import("./setFontFamily.ts"),
	setImage: () => import("./setImage.ts"),
	addLink: () => import("./addLink.ts"),
	addImage: () => import("./addImage.ts"),
	addYouTube: () => import("./addYouTube.ts"),
	generateText: () => import("./generateText.ts"),
	findReplace: () => import("./findReplace.ts"),
};
