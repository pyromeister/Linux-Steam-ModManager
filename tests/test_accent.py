"""Accent colour from the game's Steam art (#154): pure colour maths."""
import colorsys

from lsmm.core.accent import DARK_BG, LIGHT_BG, WHITE, accent_colors, contrast, css_for, dominant_hue


def _rgb(hex_color):
    return tuple(int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5))


def test_grey_image_keeps_the_default_accent():
    assert dominant_hue([(30, 30, 30), (200, 200, 200), (0, 0, 0)] * 50) is None


def test_the_colourful_part_wins_over_dark_background():
    pixels = [(10, 10, 12)] * 900 + [(230, 200, 20)] * 100  # yellow logo on black
    hue, sat = dominant_hue(pixels)
    assert abs(hue - colorsys.rgb_to_hsv(230 / 255, 200 / 255, 20 / 255)[0]) < 0.03
    assert sat > 0.5


def test_colours_stay_readable_for_any_hue_in_both_schemes():
    for i in range(24):
        for dark in (True, False):
            colors = accent_colors(i / 24, 0.9, dark)
            assert contrast(_rgb(colors["accent_bg_color"]), WHITE) >= 4.5
            window = DARK_BG if dark else LIGHT_BG
            assert contrast(_rgb(colors["accent_color"]), window) >= 4.5
            assert colors["accent_fg_color"] == "#ffffff"


def test_css_sets_named_colours_and_variables_when_supported():
    colors = {"accent_bg_color": "#112233", "accent_color": "#445566", "accent_fg_color": "#ffffff"}
    old = css_for(colors, custom_properties=False)
    assert "@define-color accent_bg_color #112233;" in old and ":root" not in old
    new = css_for(colors, custom_properties=True)
    assert "--accent-bg-color: #112233;" in new and "--accent-color: #445566;" in new


def test_light_surfaces_are_a_touch_grey_and_keep_text_readable():
    from lsmm.core.accent import LIGHT_SURFACES
    black_ish = (0.0, 0.0, 0.0)
    for name, value in LIGHT_SURFACES.items():
        rgb = _rgb(value)
        assert all(0.85 <= c < 0.98 for c in rgb), name  # greyer than white, still light
        assert contrast(rgb, black_ish) >= 12, name
    assert LIGHT_BG == _rgb(LIGHT_SURFACES["window_bg_color"])
    css = css_for(LIGHT_SURFACES, custom_properties=True)
    assert "--window-bg-color: #ebebed;" in css and "@define-color view_bg_color" in css


def test_light_mode_dimmed_text_and_warnings_meet_wcag_aa():
    # Visual audit 2026-12-09: libadwaita's dimmed text fell to 2.8-3.1:1 on the grey surfaces
    from lsmm.core.accent import LIGHT_DIM_TEXT, LIGHT_SURFACES, LIGHT_WARNING, light_text_css
    selected_sidebar_row = "#d4d4d7"
    for bg in [*LIGHT_SURFACES.values(), selected_sidebar_row]:
        for fg in (LIGHT_DIM_TEXT, LIGHT_WARNING):
            assert contrast(_rgb(fg), _rgb(bg)) >= 4.5, (fg, bg)
    css = light_text_css()
    assert f".dim-label, .dimmed {{ opacity: 1; color: {LIGHT_DIM_TEXT}; }}" in css
    assert f"--warning-color: {LIGHT_WARNING};" in css
