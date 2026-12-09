"""Accent colour from a game's Steam art (#154), pure colour maths without GTK.

The colour is picked from the image's pixels (weighted towards saturated,
mid-bright pixels, so a dark sky or a white logo does not win), then
brought to a lightness where white text on it and the colour as text on
the window background both stay readable.
"""

from __future__ import annotations

import colorsys
import math


def _relative_luminance(rgb: tuple[float, float, float]) -> float:
    def channel(c: float) -> float:
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = (channel(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    la, lb = sorted((_relative_luminance(a), _relative_luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def dominant_hue(pixels) -> tuple[float, float] | None:
    """(hue, saturation) of the most colourful part of the image.

    ``pixels`` yields (r, g, b) with 0-255 channels. Hues are binned and
    each pixel votes with its saturation times a mid-brightness weight.
    ``None`` for a grey image: then the default accent stays.
    """
    bins = [0.0] * 36
    sat_sum = [0.0] * 36
    for r, g, b in pixels:
        h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if s < 0.2 or v < 0.15:
            continue
        weight = s * (1 - abs(v - 0.65))
        index = int(h * 36) % 36
        bins[index] += weight
        sat_sum[index] += s * weight
    best = max(range(36), key=lambda i: bins[i])
    if bins[best] <= 0:
        return None
    # Smooth over the neighbouring bins for a stable hue
    total = 0.0
    x = y = 0.0
    for offset in (-1, 0, 1):
        i = (best + offset) % 36
        angle = (i + 0.5) / 36 * 2 * math.pi
        x += bins[i] * math.cos(angle)
        y += bins[i] * math.sin(angle)
        total += bins[i]
    hue = (math.atan2(y, x) / (2 * math.pi)) % 1.0
    saturation = sat_sum[best] / bins[best]
    return hue, saturation


WHITE = (1.0, 1.0, 1.0)
DARK_BG = (0x22 / 255, 0x22 / 255, 0x26 / 255)   # libadwaita dark window

# Light scheme surfaces, a touch darker than libadwaita's near-white
# defaults (Tony: plain light mode is too white). Only applied in light mode;
# the dark scheme keeps libadwaita's colours.
LIGHT_SURFACES = {
    "window_bg_color": "#ebebed",
    "dialog_bg_color": "#ebebed",
    "view_bg_color": "#f4f4f5",
    "card_bg_color": "#f4f4f5",
    "popover_bg_color": "#f4f4f5",
    "thumbnail_bg_color": "#f4f4f5",
    "headerbar_bg_color": "#e3e3e6",
    "headerbar_backdrop_color": "#ebebed",
    "sidebar_bg_color": "#e0e0e3",
    "sidebar_backdrop_color": "#e6e6e9",
    "secondary_sidebar_bg_color": "#e6e6e9",
}


# Text on those grey surfaces (visual audit 2026-12-09): libadwaita dims
# secondary text with ~55 % opacity, which lands at 2.8-3.1:1 on the grey
# surfaces above. These solid colours keep WCAG AA (4.5:1) on every light
# surface, the sidebar's selected row included.
LIGHT_DIM_TEXT = "#58585c"
LIGHT_WARNING = "#7a5400"


def light_text_css() -> str:
    """Rules for dimmed text and warnings, only loaded in the light scheme."""
    dim = f"opacity: 1; color: {LIGHT_DIM_TEXT};"
    return (
        f"@define-color warning_color {LIGHT_WARNING};\n"
        f":root {{ --warning-color: {LIGHT_WARNING}; }}\n"
        f".dim-label, .dimmed {{ {dim} }}\n"
        f"row .subtitle {{ {dim} }}\n"
        f"entry text placeholder, text placeholder {{ {dim} }}\n"
        f".warning {{ color: {LIGHT_WARNING}; }}\n"
    )


def _hex_rgb(value: str) -> tuple[float, float, float]:
    return tuple(int(value[i:i + 2], 16) / 255 for i in (1, 3, 5))


LIGHT_BG = _hex_rgb(LIGHT_SURFACES["window_bg_color"])  # tinted light window


def _hls(hue: float, light: float, sat: float) -> tuple[float, float, float]:
    """The colour as it will be written (8 bits per channel), so contrast checks hold."""
    r, g, b = colorsys.hls_to_rgb(hue, light, sat)
    return tuple(round(min(max(c, 0), 1) * 255) / 255 for c in (r, g, b))


def accent_colors(hue: float, saturation: float, dark: bool) -> dict[str, str]:
    """Hex colours for accent_bg_color, accent_color and accent_fg_color.

    The background takes the brightest lightness that still gives white
    text a 4.5:1 contrast; the text colour is tuned against the window
    background of the current scheme.
    """
    sat = min(max(saturation, 0.45), 0.85)
    bg = None
    for step in range(60, 20, -1):
        candidate = _hls(hue, step / 100, sat)
        if contrast(candidate, WHITE) >= 4.5:
            bg = candidate
            break
    if bg is None:
        bg = _hls(hue, 0.3, sat)
    window = DARK_BG if dark else LIGHT_BG
    lights = range(55, 95) if dark else range(50, 5, -1)
    fg_text = None
    for step in lights:
        candidate = _hls(hue, step / 100, sat)
        if contrast(candidate, window) >= 4.5:
            fg_text = candidate
            break
    if fg_text is None:
        fg_text = _hls(hue, 0.8 if dark else 0.3, sat)
    return {
        "accent_bg_color": to_hex(bg),
        "accent_color": to_hex(fg_text),
        "accent_fg_color": "#ffffff",
    }


def to_hex(rgb: tuple[float, float, float]) -> str:
    return "#" + "".join(f"{round(min(max(c, 0), 1) * 255):02x}" for c in rgb)


def css_for(colors: dict[str, str], custom_properties: bool) -> str:
    """CSS that overrides libadwaita's accent.

    libadwaita 1.6+ reads CSS variables (``--accent-bg-color``); older
    versions read the named colours. Both are set when the GTK version
    understands custom properties.
    """
    lines = [f"@define-color {name} {value};" for name, value in colors.items()]
    if custom_properties:
        props = " ".join(
            f"--{name.replace('_', '-')}: {value};" for name, value in colors.items()
        )
        lines.append(f":root {{ {props} }}")
    return "\n".join(lines) + "\n"
