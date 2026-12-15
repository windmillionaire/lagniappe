import assert from "node:assert/strict";
import { existsSync, readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";

const MAIN_CSS = readFileSync("./src/style/main.css", "utf8");
const KINDS_CSS = readFileSync("./src/style/kinds.css", "utf8");
const EDITOR_CSS = readFileSync("./src/style/editor.css", "utf8");
const SW_TEMPLATE = readFileSync("./src/script/sw.template.ts", "utf8");

function oklchToLinearSrgb(L, C, Hdeg) {
	const h = (Hdeg * Math.PI) / 180;
	const a = C * Math.cos(h);
	const b = C * Math.sin(h);
	const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
	const m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
	const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3;
	return [
		4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
		-1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
		-0.0041960863 * l - 0.7034186147 * m + 1.707614701 * s,
	];
}

function relativeLuminance([r, g, b]) {
	const clamp = (v) => Math.max(0, Math.min(1, v));
	return 0.2126 * clamp(r) + 0.7152 * clamp(g) + 0.0722 * clamp(b);
}

function contrastRatio(c1, c2) {
	const y1 = relativeLuminance(c1);
	const y2 = relativeLuminance(c2);
	const [hi, lo] = y1 > y2 ? [y1, y2] : [y2, y1];
	return (hi + 0.05) / (lo + 0.05);
}

function parseOklchMap(source) {
	const map = new Map();
	const pattern =
		/(--[a-z0-9-]+):\s*oklch\(\s*([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s*\)/g;
	for (const match of source.matchAll(pattern)) {
		map.set(match[1], [Number(match[2]), Number(match[3]), Number(match[4])]);
	}
	return map;
}

test("test_main_css_declares_automatic_color_scheme_and_token_parity", () => {
	assert.match(MAIN_CSS, /:root\s*\{[\s\S]*?color-scheme:\s*light dark;/);

	const themeMatch = MAIN_CSS.match(/@theme\s*\{([\s\S]*?)\n\}/);
	assert.ok(themeMatch, "Expected @theme block in main.css");
	const themeColorTokens = [
		...themeMatch[1].matchAll(/(--color-[a-z0-9-]+):/g),
	].map((m) => m[1]);
	assert.ok(
		themeColorTokens.length >= 60,
		`Expected semantic + kind color tokens, found ${themeColorTokens.length}`,
	);

	const mediaDarkMatch = MAIN_CSS.match(
		/@media\s*\(prefers-color-scheme:\s*dark\)\s*\{([\s\S]*?)\n\t\}/,
	);
	assert.ok(
		mediaDarkMatch,
		"Expected @media (prefers-color-scheme: dark) block",
	);
	const mediaDarkBlock = mediaDarkMatch[1];

	const supportsMatch = MAIN_CSS.match(
		/@supports\s*\(color:\s*light-dark\(white,\s*black\)\)\s*\{([\s\S]*?)\n\t\}/,
	);
	assert.ok(
		supportsMatch,
		"Expected @supports (color: light-dark(white, black)) block",
	);
	const supportsBlock = supportsMatch[1];

	for (const token of themeColorTokens) {
		const stem = token.replace(/^--color-/, "");
		assert.match(
			MAIN_CSS,
			new RegExp(`--${stem}-light:`),
			`Missing light primitive for ${token}`,
		);
		assert.match(
			MAIN_CSS,
			new RegExp(`--${stem}-dark:`),
			`Missing dark primitive for ${token}`,
		);
		assert.match(
			mediaDarkBlock,
			new RegExp(`${token}:\\s*var\\(--${stem}-dark\\);`),
			`Missing @media dark binding for ${token}`,
		);
		assert.match(
			supportsBlock,
			new RegExp(
				`${token}:\\s*light-dark\\(\\s*var\\(--${stem}-light\\),\\s*var\\(--${stem}-dark\\)\\s*\\);`,
			),
			`Missing light-dark() binding for ${token}`,
		);
	}
});

test("test_all_kinds_define_solid_fill_tokens", () => {
	const kindBlocks = [
		...KINDS_CSS.matchAll(/\[data-kind="([^"]+)"\]\s*\{([\s\S]*?)\}/g),
	];
	assert.ok(kindBlocks.length >= 9, "Expected all semantic kinds in kinds.css");
	for (const [, kind, body] of kindBlocks) {
		assert.match(
			body,
			/--kind-solid:\s*var\(--color-[a-z]+-solid\);/,
			`Kind ${kind} must define --kind-solid`,
		);
		assert.match(
			body,
			/--kind-solid-hover:\s*var\(--color-[a-z]+-solid-hover\);/,
			`Kind ${kind} must define --kind-solid-hover`,
		);
	}
});

test("test_authored_stylesheets_avoid_oklch_color_mix", () => {
	for (const filename of readdirSync("./src/style")) {
		if (!filename.endsWith(".css")) continue;
		const source = readFileSync(`./src/style/${filename}`, "utf8");
		assert.doesNotMatch(
			source,
			/color-mix\(\s*in\s+oklch\b/,
			`${filename} must use oklab (not oklch) in color-mix() to avoid neutral hue bugs`,
		);
	}
});

test("test_dark_oklch_palette_stays_in_srgb_gamut_and_meets_contrast", () => {
	const tokens = parseOklchMap(MAIN_CSS);
	const white = [1, 1, 1];
	const canvasDark = oklchToLinearSrgb(...tokens.get("--canvas-dark"));
	const surfaceDark = oklchToLinearSrgb(...tokens.get("--surface-dark"));
	const baseDefaultDark = oklchToLinearSrgb(
		...tokens.get("--base-default-dark"),
	);
	const baseDarkDark = oklchToLinearSrgb(...tokens.get("--base-dark-dark"));
	const baseMediumDark = oklchToLinearSrgb(...tokens.get("--base-medium-dark"));

	// Every dark-mode OKLCH primitive in main.css must remain within sRGB gamut.
	for (const [name, [L, C, H]] of tokens.entries()) {
		if (name.startsWith("--color-") || !name.endsWith("-dark")) continue;
		const [r, g, b] = oklchToLinearSrgb(L, C, H);
		for (const [channel, value] of [
			["R", r],
			["G", g],
			["B", b],
		]) {
			assert.ok(
				value >= -0.005 && value <= 1.005,
				`${name} (${L} ${C} ${H}) out of sRGB gamut on ${channel}=${value.toFixed(4)}`,
			);
		}
	}

	// Base dark text contrast checks
	assert.ok(
		contrastRatio(baseDarkDark, surfaceDark) >= 12.0,
		"Primary dark text must be high contrast on surface",
	);
	assert.ok(
		contrastRatio(baseDefaultDark, surfaceDark) >= 9.0,
		"Default dark text must be high contrast on surface",
	);
	assert.ok(
		contrastRatio(baseMediumDark, surfaceDark) >= 5.0,
		"Muted dark text must pass WCAG AA on surface",
	);
	assert.ok(
		relativeLuminance(surfaceDark) > relativeLuminance(canvasDark),
		"Dark surface elevation must be lighter than dark canvas",
	);

	// Kind dark ink and solid button fills
	const kinds = [
		"project",
		"page",
		"form",
		"category",
		"delete",
		"task",
		"user",
		"note",
		"file",
	];
	for (const kind of kinds) {
		const bg = oklchToLinearSrgb(...tokens.get(`--${kind}-bg-dark`));
		const def = oklchToLinearSrgb(...tokens.get(`--${kind}-default-dark`));
		const dark = oklchToLinearSrgb(...tokens.get(`--${kind}-dark-dark`));
		const solid = oklchToLinearSrgb(...tokens.get(`--${kind}-solid-dark`));
		const solidHover = oklchToLinearSrgb(
			...tokens.get(`--${kind}-solid-hover-dark`),
		);

		assert.ok(
			contrastRatio(def, surfaceDark) >= 4.5,
			`${kind} default ink must pass WCAG AA (>= 4.5:1) on dark surface`,
		);
		assert.ok(
			contrastRatio(dark, bg) >= 7.0,
			`${kind} dark ink must have >= 7:1 contrast on dark kind bg`,
		);
		assert.ok(
			contrastRatio(white, solid) >= 4.5,
			`${kind} solid fill must pass WCAG AA with white text`,
		);
		assert.ok(
			contrastRatio(white, solidHover) >= 5.5,
			`${kind} solid hover fill must pass WCAG AA with white text`,
		);
	}

	// Remapped inline editor text colors in dark mode must stay in sRGB gamut and pass AA
	const editorDarkMatch = EDITOR_CSS.match(
		/@media\s*\(prefers-color-scheme:\s*dark\)\s*\{([\s\S]*)\}/,
	);
	assert.ok(
		editorDarkMatch,
		"Expected dark-mode TipTap color remapping in editor.css",
	);
	const remapped = [
		...editorDarkMatch[1].matchAll(
			/oklch\(\s*([0-9.]+)\s+([0-9.]+)\s+([0-9.]+)\s*\)/g,
		),
	];
	assert.ok(
		remapped.length >= 8,
		"Expected dark-mode remaps for saved editor colors",
	);
	for (const [, L, C, H] of remapped) {
		const rgb = oklchToLinearSrgb(Number(L), Number(C), Number(H));
		for (const value of rgb) {
			assert.ok(value >= -0.005 && value <= 1.005);
		}
		assert.ok(
			contrastRatio(rgb, surfaceDark) >= 5.5,
			`Editor remapped color oklch(${L} ${C} ${H}) must pass AA on dark surface`,
		);
	}
});

test("test_compiled_css_and_offline_fallback_preserve_dark_mode", () => {
	assert.match(
		SW_TEMPLATE,
		/<meta name="color-scheme" content="light dark">/,
		"Offline 503 response must declare light dark color-scheme",
	);
	assert.match(
		SW_TEMPLATE,
		/light-dark\(#/,
		"Offline 503 response must adapt colors with light-dark()",
	);

	assert.match(
		EDITOR_CSS,
		/#preview\s*>\s*iframe\s*\{[^}]*background-color:\s*var\(--color-surface\);/,
		"Signed-in artifact preview iframe must use semantic --color-surface backdrop",
	);
	assert.doesNotMatch(
		EDITOR_CSS,
		/#preview\s*>\s*iframe\s*\{[^}]*background-color:\s*white;/,
		"Signed-in artifact preview iframe must not hardcode a white backdrop",
	);
	assert.match(
		EDITOR_CSS,
		/&#preview\s*>\s*iframe\s*\{[^}]*background-color:\s*var\(--color-canvas\);/,
		"Fullscreen artifact preview iframe must use semantic --color-canvas backdrop",
	);

	if (existsSync("./lagniappe/web/static/style.css")) {
		const compiled = readFileSync("./lagniappe/web/static/style.css", "utf8");
		assert.match(compiled, /color-scheme:\s*light dark/);
		assert.match(compiled, /light-dark\(/);
		assert.match(compiled, /prefers-color-scheme:\s*dark/);
		assert.doesNotMatch(compiled, /color-mix\(\s*in\s+oklch\b/);
	}
});
