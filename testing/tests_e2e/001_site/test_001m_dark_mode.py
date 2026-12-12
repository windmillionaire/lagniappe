"""E2E verification of automatic browser/OS dark mode and light-paper isolation."""

from uuid import uuid4

import pytest
from playwright.sync_api import expect

from config import SETTINGS
from testing.definitions import SitePages
from testing.definitions.form_definitions import FormDefinition
from testing.definitions.schema_fields import SchemaFields
from testing.resources.form import Form

pytestmark = pytest.mark.e2e


_COLOR_PROBE_JS = """(selectors) => {
    const canvas = document.createElement("canvas");
    canvas.width = 1;
    canvas.height = 1;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });

    const toRgb = (cssColor) => {
        ctx.clearRect(0, 0, 1, 1);
        ctx.fillStyle = "rgb(0, 0, 0)";
        ctx.fillStyle = cssColor;
        ctx.fillRect(0, 0, 1, 1);
        const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
        return [r, g, b];
    };

    const luminance = ([r, g, b]) => {
        const lin = [r, g, b].map((c) => {
            const s = c / 255;
            return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
        });
        return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2];
    };

    const out = {};
    for (const [name, selector] of Object.entries(selectors)) {
        const el = document.querySelector(selector);
        if (!el) {
            out[name] = null;
            continue;
        }
        const style = getComputedStyle(el);
        const bgRgb = toRgb(style.backgroundColor);
        const fgRgb = toRgb(style.color);
        out[name] = {
            bgRgb,
            fgRgb,
            bgY: luminance(bgRgb),
            fgY: luminance(fgRgb),
            colorScheme: style.colorScheme,
        };
    }
    return out;
}"""


def _contrast(y1: float, y2: float) -> float:
    hi, lo = (y1, y2) if y1 >= y2 else (y2, y1)
    return (hi + 0.05) / (lo + 0.05)


def test_automatic_dark_mode_surfaces_navigation_and_signature_isolation(
    get_admin,
):
    """Browser prefers-color-scheme switches surfaces, nav, and CTAs while isolating signature paper."""
    user = get_admin()
    page = user.page

    # 1. Authenticated Home in light vs dark mode.
    home = user.go(SitePages.HOME)
    home.wait_for_interaction_readiness()

    expect(page.locator('meta[name="color-scheme"]')).to_have_attribute(
        "content", "light dark"
    )

    home_selectors = {
        "html": "html",
        "body": "body",
        "nav": "nav.main-nav",
        "searchInput": ".nav-search-input",
        "toggle": 'main button[data-toggle="true"]',
    }

    page.emulate_media(color_scheme="light")
    light = page.evaluate(_COLOR_PROBE_JS, home_selectors)
    assert "light" in light["html"]["colorScheme"]
    assert "dark" in light["html"]["colorScheme"]
    assert light["body"]["bgY"] > 0.90
    assert light["searchInput"]["bgY"] > 0.90
    # Light nav uses Lagniappe page blue (noticeably stronger blue than red channel).
    nav_r, _nav_g, nav_b = light["nav"]["bgRgb"]
    assert nav_b - nav_r > 40

    page.emulate_media(color_scheme="dark")
    dark = page.evaluate(_COLOR_PROBE_JS, home_selectors)
    assert dark["body"]["bgY"] < 0.05
    # Dark nav switches to cool charcoal rather than bright blue.
    dark_nav_r, _dark_nav_g, dark_nav_b = dark["nav"]["bgRgb"]
    assert dark["nav"]["bgY"] < 0.05
    assert dark_nav_b - dark_nav_r < 25
    # Search input and home surface cards elevate cleanly above the dark canvas with AAA text.
    assert dark["body"]["bgY"] < dark["searchInput"]["bgY"] < 0.08
    assert _contrast(dark["searchInput"]["fgY"], dark["searchInput"]["bgY"]) >= 7.0
    assert dark["toggle"]["bgY"] < 0.08
    assert _contrast(dark["toggle"]["fgY"], dark["toggle"]["bgY"]) >= 7.0

    # 2. Form Builder preview in dark mode keeps the signature pad isolated on light paper
    #    while solid submit buttons maintain >= 4.5:1 white-ink contrast.
    # A form accepts only one signature. The builder story saves its own.
    form = Form(
        user=user,
        definition=FormDefinition(
            name=f"Dark mode signature {uuid4().hex[:8]}", form_type="task"
        ),
    ).create()
    builder = form.builder
    signature = SchemaFields.SIGNATURE.get(title="Dark Mode Signature")
    builder.add_field(signature)
    preview = builder.toggle_preview()

    sig_pad = preview.locator("[data-role='signature']")
    expect(sig_pad).to_be_visible()

    sig_probe = page.evaluate(
        _COLOR_PROBE_JS,
        {
            "pad": "[data-role='signature']",
            "reset": "[data-role='reset-signature']",
            "submit": "#preview-panel .action-button, .builder-save-button[data-saved='false']",
        },
    )
    assert sig_probe["pad"]["bgY"] > 0.95
    assert sig_probe["pad"]["colorScheme"] == "light"
    assert _contrast(sig_probe["reset"]["fgY"], sig_probe["reset"]["bgY"]) >= 7.0
    if sig_probe["submit"] is not None:
        assert _contrast(sig_probe["submit"]["fgY"], sig_probe["submit"]["bgY"]) >= 4.5

    # 3. Unauthenticated login route adapts its canvas and login card in dark mode too.
    anon_context = page.context.browser.new_context(color_scheme="dark")
    try:
        login_page = anon_context.new_page()
        login_page.goto(
            f"{SETTINGS.test_config['BASE_URL']}/users/login",
            wait_until="load",
        )
        visible_card = login_page.locator("main > div:not(.hidden)").first
        expect(visible_card).to_be_visible()
        login_probe = login_page.evaluate(
            _COLOR_PROBE_JS,
            {
                "html": "html",
                "card": "main > div:not(.hidden)",
                "heading": "main > div:not(.hidden) h1",
            },
        )
        assert login_probe["html"]["bgY"] < 0.05
        assert login_probe["card"] is not None
        assert login_probe["html"]["bgY"] < login_probe["card"]["bgY"] < 0.08
        assert login_probe["heading"] is not None
        assert (
            _contrast(login_probe["heading"]["fgY"], login_probe["card"]["bgY"])
            >= 7.0
        )

        # Verify Google Sign-In container isolates iframe color-scheme to light
        # and swaps between filled_black (dark) and outline (light) automatically.
        google_slot = login_page.locator("#google-signin-method")
        if google_slot.count() > 0:
            google_dark = login_page.evaluate(
                """() => {
                    const slot = document.querySelector('#google-signin-method');
                    const lightWrap = slot.querySelector('.g_id_signin[data-theme="outline"]')?.parentElement;
                    const darkWrap = slot.querySelector('.g_id_signin[data-theme="filled_black"]')?.parentElement;
                    return {
                        colorScheme: getComputedStyle(slot).colorScheme,
                        lightDisplay: lightWrap ? getComputedStyle(lightWrap).display : null,
                        darkDisplay: darkWrap ? getComputedStyle(darkWrap).display : null,
                    };
                }"""
            )
            assert google_dark["colorScheme"] == "light"
            assert google_dark["lightDisplay"] == "none"
            assert google_dark["darkDisplay"] == "block"

            login_page.emulate_media(color_scheme="light")
            google_light = login_page.evaluate(
                """() => {
                    const slot = document.querySelector('#google-signin-method');
                    const lightWrap = slot.querySelector('.g_id_signin[data-theme="outline"]')?.parentElement;
                    const darkWrap = slot.querySelector('.g_id_signin[data-theme="filled_black"]')?.parentElement;
                    return {
                        lightDisplay: lightWrap ? getComputedStyle(lightWrap).display : null,
                        darkDisplay: darkWrap ? getComputedStyle(darkWrap).display : null,
                    };
                }"""
            )
            assert google_light["lightDisplay"] == "block"
            assert google_light["darkDisplay"] == "none"
    finally:
        anon_context.close()
        page.emulate_media(color_scheme="light")
