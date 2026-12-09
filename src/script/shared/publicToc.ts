export function initializePublicToc(
	root: ParentNode | null = typeof document !== "undefined" ? document : null,
): (() => void) | null {
	const aside = root?.querySelector<HTMLElement>('[data-role="public-toc"]');
	if (!aside) return null;

	const links = Array.from(
		aside.querySelectorAll<HTMLAnchorElement>("a[data-toc-target]"),
	);
	if (!links.length) return null;

	const linkById = new Map<string, HTMLAnchorElement>();
	const headings: HTMLElement[] = [];
	const doc = aside.ownerDocument;
	for (const link of links) {
		const targetId = link.dataset.tocTarget;
		if (!targetId) continue;
		const heading = doc.getElementById(targetId);
		if (!heading) continue;
		linkById.set(targetId, link);
		headings.push(heading);
	}
	if (!headings.length) return null;

	let activeId: string | null = null;
	const setActive = (id: string | null) => {
		if (!id || id === activeId || !linkById.has(id)) return;
		activeId = id;
		for (const [key, link] of linkById) {
			if (key === id) {
				link.setAttribute("aria-current", "location");
			} else {
				link.removeAttribute("aria-current");
			}
		}
	};

	const initialHash =
		typeof window !== "undefined" ? window.location.hash.slice(1) : "";
	setActive(
		initialHash && linkById.has(initialHash) ? initialHash : headings[0].id,
	);

	const onHashChange = () => {
		const hash =
			typeof window !== "undefined" ? window.location.hash.slice(1) : "";
		if (hash && linkById.has(hash)) setActive(hash);
	};
	if (typeof window !== "undefined") {
		window.addEventListener("hashchange", onHashChange);
	}

	const visible = new Set<string>();
	let observer: IntersectionObserver | null = null;
	if (typeof IntersectionObserver === "function") {
		observer = new IntersectionObserver(
			(entries) => {
				for (const entry of entries) {
					const id = (entry.target as HTMLElement).id;
					if (!id) continue;
					if (entry.isIntersecting) visible.add(id);
					else visible.delete(id);
				}
				const firstVisible = headings.find((h) => visible.has(h.id));
				if (firstVisible) {
					setActive(firstVisible.id);
					return;
				}
				const passed = headings.filter(
					(h) => h.getBoundingClientRect().top <= 104,
				);
				if (passed.length) {
					setActive(passed[passed.length - 1].id);
				}
			},
			{
				rootMargin: "-88px 0px -65% 0px",
				threshold: 0,
			},
		);
		for (const heading of headings) {
			observer.observe(heading);
		}
	}

	return () => {
		observer?.disconnect();
		if (typeof window !== "undefined") {
			window.removeEventListener("hashchange", onHashChange);
		}
	};
}
