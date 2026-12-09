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
