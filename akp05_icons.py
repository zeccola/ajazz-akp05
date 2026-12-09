"""
Status icons + text rendering for AKP05 button LCDs.

build_icon() renders any Material Design Icons name (the same "mdi:xxx"
names used throughout Home Assistant's own UI) -- so any icon name HA
itself recognizes just works, no manual per-icon drawing. build_text()
renders arbitrary text (a sensor value, anything) instead, in the text
font -- Inter since 0.18.0 (Roboto, Home Assistant's own UI font, before).

On first use, downloads and caches these next to this file in
.mdi_cache/ (git-ignored):
  - materialdesignicons-webfont.ttf + meta.json: the MDI icon font and
    its name -> codepoint lookup, from the @mdi npm packages via jsdelivr
    (~1.3MB + ~2MB).
  - Inter.ttf: static Regular (~300KB), from the same jsdelivr CDN as
    the MDI font above -- see TEXT_FONT_URL for why both live on one host.
  - Inter-Medium.ttf: static Medium, same host -- the weather strip's
    temperatures, which need the heavier stroke to read at a distance on
    the panel.

build_weather_strip() draws the touch strip's weather timeline (now + the
next few hours) from these same fonts, and build_bar_gauge() the card a
strip split shows for a few seconds while the knob under it turns.

Needs internet access on first use per font; after that, everything is
read from the local cache and no network call is needed to render. The
Home Assistant add-on doesn't rely on that first-use download at all --
its Dockerfile calls prefetch_fonts() at build time so the fonts ship
inside the image (see that function for why).
"""

import colorsys
import json
import os

import requests
from PIL import Image, ImageDraw, ImageFont

from akp05_device import BUTTON_IMAGE_SIZE, STRIP_IMAGE_SIZE

CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".mdi_cache")
FONT_PATH = os.path.join(CACHE_DIR, "materialdesignicons-webfont.ttf")
META_PATH = os.path.join(CACHE_DIR, "meta.json")

FONT_URL = "https://cdn.jsdelivr.net/npm/@mdi/font@latest/fonts/materialdesignicons-webfont.ttf"
META_URL = "https://cdn.jsdelivr.net/npm/@mdi/svg@latest/meta.json"

# The text font: Inter (OFL-licensed, free to embed same as MDI's font
# above), chosen over Roboto in 0.18.0 for crisper numbers on the panel.
# Any Google Font can go here -- @expo-google-fonts carries each one as
# static <Family>_400Regular.ttf / _500Medium.ttf -- and the cached file
# names change with it, so a stale download of the old font is never
# picked up. Served from jsdelivr -- the same host as the MDI font -- and
# deliberately NOT from raw.githubusercontent.com, where the text font
# used to live: that split the two fonts across two hosts, so a network
# that could reach one but not the other produced working icons and dead
# text, which is exactly what got reported. One host, one reachability
# question. Static weights rather than a variable font for the same
# reason -- one less thing that can behave differently on a given
# Pillow/FreeType build.
TEXT_FONT_URL = "https://cdn.jsdelivr.net/npm/@expo-google-fonts/inter@latest/Inter_400Regular.ttf"
TEXT_FONT_PATH = os.path.join(CACHE_DIR, "Inter.ttf")
# Same package and host as Regular above, one weight heavier.
TEXT_FONT_MEDIUM_URL = "https://cdn.jsdelivr.net/npm/@expo-google-fonts/inter@latest/Inter_500Medium.ttf"
TEXT_FONT_MEDIUM_PATH = os.path.join(CACHE_DIR, "Inter-Medium.ttf")

COLOR_ON = (40, 200, 60)
COLOR_OFF = (200, 40, 40)
TEXT_COLOR = (230, 230, 230)

_font_cache: dict[int, ImageFont.FreeTypeFont] = {}
_text_font_cache: dict[int, ImageFont.FreeTypeFont] = {}
_text_font_medium_cache: dict[int, ImageFont.FreeTypeFont] = {}
_codepoint_by_name: dict[str, str] | None = None


def state_color(is_on: bool | None):
    """Green/red when a caller tracks on/off state (akp05/cmd set_icon with
    "state", akp05_homeassistant.py). With no state -- every icon set
    through a Button/Bar Icon entity -- the icon is drawn in the same
    white as text, so icons and values sit together on the panel. (That
    case used to be a mid grey, (120,120,120), which read as dimmed next
    to the text buttons.)"""
    if is_on is True:
        return COLOR_ON
    if is_on is False:
        return COLOR_OFF
    return TEXT_COLOR


def _download(url: str, dest: str, label: str):
    """Fetch to a temp file, then rename into place. The caching checks
    below only test whether the file exists, so a half-written one (the
    process killed mid-write) would look cached forever and fail every
    later render -- surviving restarts, since nothing re-downloads a
    file that's already there."""
    print(f"Downloading {label} (one-time)...")
    resp = requests.get(url, timeout=30)
    resp.raise_for_status()
    tmp = f"{dest}.part"
    with open(tmp, "wb") as f:
        f.write(resp.content)
    os.replace(tmp, dest)


def _ensure_cached():
    os.makedirs(CACHE_DIR, exist_ok=True)
    if not os.path.exists(FONT_PATH):
        _download(FONT_URL, FONT_PATH, "MDI icon font, ~1.3MB")
    if not os.path.exists(META_PATH):
        _download(META_URL, META_PATH, "MDI icon metadata, ~2MB")


def _codepoint_map() -> dict[str, str]:
    global _codepoint_by_name
    if _codepoint_by_name is None:
        _ensure_cached()
        with open(META_PATH, encoding="utf-8") as f:
            meta = json.load(f)
        by_name = {}
        for entry in meta:
            by_name[entry["name"]] = entry["codepoint"]
            for alias in entry.get("aliases", []):
                by_name.setdefault(alias, entry["codepoint"])
        _codepoint_by_name = by_name
    return _codepoint_by_name


def _load_font(path: str, size: int, ensure) -> ImageFont.FreeTypeFont:
    """Load a cached font, repairing it once if it won't open. The
    caching checks only test whether the file exists, so a file that's
    there but unparseable -- a partial download from before these were
    written atomically, most likely -- would fail every render from then
    on and nothing would ever re-fetch it. Neither a restart nor a
    reinstall clears that; deleting and re-downloading once does."""
    ensure()
    try:
        return ImageFont.truetype(path, size)
    except OSError as exc:
        print(f"Font at {path} wouldn't load ({exc}) -- discarding it and re-downloading once")
        try:
            os.remove(path)
        except OSError:
            pass
        ensure()
        return ImageFont.truetype(path, size)


def _font(size: int) -> ImageFont.FreeTypeFont:
    if size not in _font_cache:
        _font_cache[size] = _load_font(FONT_PATH, size, _ensure_cached)
    return _font_cache[size]


def _ensure_text_font_cached():
    os.makedirs(CACHE_DIR, exist_ok=True)
    if not os.path.exists(TEXT_FONT_PATH):
        _download(TEXT_FONT_URL, TEXT_FONT_PATH, "Inter font, ~300KB")


def prefetch_fonts():
    """Download both fonts now rather than on the first render. The
    add-on's Dockerfile calls this at build time so the container never
    needs network access to draw anything: CACHE_DIR sits in the image
    layer, so a rebuild used to wipe it and leave every icon/text render
    failing until jsdelivr/GitHub were reachable again -- with button
    presses still working, since they never come through here, and
    neither a restart nor a replug fixing it. Failing here breaks the
    image build loudly instead."""
    _ensure_cached()
    _ensure_text_font_cached()
    _ensure_text_font_medium_cached()


def _ensure_text_font_medium_cached():
    os.makedirs(CACHE_DIR, exist_ok=True)
    if not os.path.exists(TEXT_FONT_MEDIUM_PATH):
        _download(TEXT_FONT_MEDIUM_URL, TEXT_FONT_MEDIUM_PATH, "Inter Medium font, ~300KB")


def _text_font(size: int) -> ImageFont.FreeTypeFont:
    if size not in _text_font_cache:
        _text_font_cache[size] = _load_font(TEXT_FONT_PATH, size, _ensure_text_font_cached)
    return _text_font_cache[size]


def _text_font_medium(size: int) -> ImageFont.FreeTypeFont:
    if size not in _text_font_medium_cache:
        _text_font_medium_cache[size] = _load_font(TEXT_FONT_MEDIUM_PATH, size, _ensure_text_font_medium_cached)
    return _text_font_medium_cache[size]


def resolve_icon_name(name: str) -> str:
    """Accepts 'floor-lamp-outline' or the HA-style 'mdi:floor-lamp-outline'."""
    return name[4:] if name.startswith("mdi:") else name


def icon_exists(name: str) -> bool:
    return resolve_icon_name(name) in _codepoint_map()


def build_icon(name: str, is_on: bool | None, size=BUTTON_IMAGE_SIZE) -> Image.Image:
    """Render any MDI icon name (e.g. 'floor-lamp-outline', 'fan',
    'light-switch') colored by state. Raises KeyError with a clear
    message if the name isn't a real MDI icon. Defaults to a button's
    size; pass a strip chunk's size (e.g. (200, 112)) to center the same
    glyph in a wider, non-square tile -- glyph_size below is derived from
    min(size), so a wide tile just gets extra side margin instead of a
    stretched icon."""
    codepoints = _codepoint_map()
    key = resolve_icon_name(name)
    codepoint = codepoints.get(key)
    if codepoint is None:
        raise KeyError(f"'{name}' isn't a known MDI icon name -- check https://pictogrammers.com/library/mdi/")

    img = Image.new("RGB", size, (8, 8, 8))
    draw = ImageDraw.Draw(img)
    color = state_color(is_on)

    glyph_size = int(min(size) * 0.72)
    font = _font(glyph_size)
    ch = chr(int(codepoint, 16))
    bbox = draw.textbbox((0, 0), ch, font=font)
    w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    x = size[0] / 2 - w / 2 - bbox[0]
    y = size[1] / 2 - h / 2 - bbox[1]
    draw.text((x, y), ch, font=font, fill=color)

    return img


def build_text(text: str, size=BUTTON_IMAGE_SIZE, color=TEXT_COLOR) -> Image.Image:
    """Renders arbitrary text (a sensor value, "21.4°C", a media title,
    whatever) centered in the text font (Inter), auto-shrinking to fit `size` -- unlike
    build_icon this isn't tied to on/off coloring, it's just a plain
    readable value display. Same dark background as build_icon so
    text-monitor buttons and icon buttons look consistent next to each
    other. Defaults to a button's size; pass STRIP_IMAGE_SIZE for the
    touch strip (akp05_write_strip_text.py) -- both share the same
    112px height, so starting the font size from a fraction of the
    height (rather than a fixed guess) scales sensibly for either
    without needing separate logic: a short string on the much wider
    strip actually uses the extra room instead of rendering at a small
    fixed size just because that's what fit a 112px-wide button."""
    img = Image.new("RGB", size, (8, 8, 8))
    draw = ImageDraw.Draw(img)

    margin = 12
    max_width, max_height = size[0] - 2 * margin, size[1] - 2 * margin

    font_size = max(12, int(size[1] * 0.7))
    font = _text_font(font_size)
    bbox = draw.textbbox((0, 0), text, font=font)
    w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    while (w > max_width or h > max_height) and font_size > 12:
        font_size -= 4
        font = _text_font(font_size)
        bbox = draw.textbbox((0, 0), text, font=font)
        w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]

    x = size[0] / 2 - w / 2 - bbox[0]
    y = size[1] / 2 - h / 2 - bbox[1]
    draw.text((x, y), text, font=font, fill=color)

    return img


# --- Touch-strip weather timeline ---------------------------------------

# Home Assistant weather condition -> (MDI icon, colour), covering HA's
# full condition list. Anything unrecognised falls back to a plain cloud.
WEATHER_CONDITIONS = {
    "sunny": ("weather-sunny", (253, 184, 19)),
    "clear-night": ("weather-night", (176, 190, 255)),
    "partlycloudy": ("weather-partly-cloudy", (242, 201, 76)),
    "cloudy": ("weather-cloudy", (176, 190, 197)),
    "fog": ("weather-fog", (144, 164, 174)),
    "rainy": ("weather-rainy", (79, 195, 247)),
    "pouring": ("weather-pouring", (41, 182, 246)),
    "lightning": ("weather-lightning", (255, 213, 79)),
    "lightning-rainy": ("weather-lightning-rainy", (255, 213, 79)),
    "snowy": ("weather-snowy", (225, 245, 254)),
    "snowy-rainy": ("weather-snowy-rainy", (179, 229, 252)),
    "hail": ("weather-hail", (179, 229, 252)),
    "windy": ("weather-windy", (165, 214, 167)),
    "windy-variant": ("weather-windy-variant", (165, 214, 167)),
    "exceptional": ("alert-circle-outline", (255, 112, 67)),
}
WEATHER_FALLBACK = ("weather-cloudy", (176, 190, 197))
# Day conditions that have a night glyph, used when a slot says night=true.
# Needed because some sources keep reporting the day condition after dark
# (the BoM's current condition is the daily one, so "sunny" at 11pm).
WEATHER_NIGHT = {
    "sunny": ("weather-night", (176, 190, 255)),
    "partlycloudy": ("weather-night-partly-cloudy", (176, 190, 255)),
}

_STRIP_BG = (8, 8, 8)  # same near-black as every button
_NOW_CARD = (27, 29, 34)
_DIVIDER = (32, 34, 39)
_MUTED = (138, 145, 155)
_BRIGHT = (244, 245, 247)
_RAIN = (79, 195, 247)
# Drawn at 3x and downsampled: PIL doesn't anti-alias rounded rectangles,
# and the glyph edges come out cleaner on the panel too.
_SUPERSAMPLE = 3
# Rain chance below this is noise in most feeds (BoM reports 5% all night).
_RAIN_MIN_PERCENT = 10


def _ink(draw, text, font):
    """(width, height, x-offset, y-offset) of the text's actual ink, so
    glyphs line up by what's drawn rather than by font metrics."""
    b = draw.textbbox((0, 0), text, font=font)
    return b[2] - b[0], b[3] - b[1], b[0], b[1]


def _weather_icon(slot: dict):
    condition = str(slot.get("condition", ""))
    if slot.get("night") and condition in WEATHER_NIGHT:
        return WEATHER_NIGHT[condition]
    return WEATHER_CONDITIONS.get(condition, WEATHER_FALLBACK)


def _temp_text(value) -> str:
    try:
        return f"{round(float(value))}°"
    except (TypeError, ValueError):
        return "--°"  # one missing hour shouldn't blank the whole strip


def _rain_percent(value) -> int:
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return 0


def build_weather_strip(slots: list) -> Image.Image:
    """The touch strip's weather timeline: one column per slot, typically
    "Now" plus the next four hours. Each column is a coloured condition
    icon next to the temperature, with the time (and rain chance, when
    it's at least _RAIN_MIN_PERCENT) underneath; the first column sits on
    a raised card so "now" reads at a glance.

    slots: 1-8 dicts, already formatted by the caller (the Home Assistant
    automation knows the local time zone; this doesn't need to):
        {"label": "3pm", "condition": "rainy", "temp": 17.4,
         "precip": 40, "night": false}
    condition is a Home Assistant weather condition; precip (rain chance,
    percent) and night are optional. Laid out for the 800x112 strip."""
    if not isinstance(slots, list) or not 1 <= len(slots) <= 8:
        raise ValueError("weather slots must be a list of 1-8 entries")
    codepoints = _codepoint_map()
    ss = _SUPERSAMPLE
    width, height = STRIP_IMAGE_SIZE[0] * ss, STRIP_IMAGE_SIZE[1] * ss
    img = Image.new("RGB", (width, height), _STRIP_BG)
    draw = ImageDraw.Draw(img)

    icon_font, temp_font = _font(46 * ss), _text_font_medium(34 * ss)
    drop_font, rain_font = _font(13 * ss), _text_font_medium(13 * ss)
    drop = chr(int(codepoints["water"], 16))
    col = width / len(slots)

    for i, slot in enumerate(slots):
        x0, is_now = col * i, i == 0
        if is_now:
            m = 6 * ss
            draw.rounded_rectangle((x0 + m, m, x0 + col - m, height - m), radius=16 * ss, fill=_NOW_CARD)
        elif i > 1:  # no divider against the card -- its edge already is one
            draw.line((x0, 30 * ss, x0, height - 30 * ss), fill=_DIVIDER, width=ss)

        name, colour = _weather_icon(slot)
        glyph = chr(int(codepoints[name], 16))
        gw, gh, gx, gy = _ink(draw, glyph, icon_font)

        temp = _temp_text(slot.get("temp"))
        tw, th, tx, ty = _ink(draw, temp, temp_font)

        label = str(slot.get("label", ""))
        label_font = (_text_font_medium if is_now else _text_font)(15 * ss)
        lw, lh, lx, ly = _ink(draw, label or " ", label_font)

        rain = _rain_percent(slot.get("precip"))
        show_rain = rain >= _RAIN_MIN_PERCENT
        pct = f"{rain}%"
        dw, dh, dx, dy = _ink(draw, drop, drop_font)
        pw, ph, px, py = _ink(draw, pct, rain_font)
        sub_w = lw + ((8 * ss + dw + 2 * ss + pw) if show_rain else 0)

        # Icon + text block, centred in the column as one unit.
        gap = 14 * ss
        left = x0 + (col - (gw + gap + max(tw, sub_w))) / 2
        draw.text((left - gx, (height - gh) / 2 - gy), glyph, font=icon_font, fill=colour)

        # Temperature over the time line, vertically centred together.
        right = left + gw + gap
        line_gap = 9 * ss
        top = (height - (th + line_gap + lh)) / 2
        draw.text((right - tx, top - ty), temp, font=temp_font, fill=_BRIGHT)
        sub_top = top + th + line_gap
        draw.text((right - lx, sub_top - ly), label, font=label_font, fill=_BRIGHT if is_now else _MUTED)
        if show_rain:
            rx, mid = right + lw + 8 * ss, sub_top + lh / 2
            draw.text((rx - dx, mid - dh / 2 - dy), drop, font=drop_font, fill=_RAIN)
            draw.text((rx + dw + 2 * ss - px, mid - ph / 2 - py), pct, font=rain_font, fill=_RAIN)

    return img.resize(STRIP_IMAGE_SIZE, Image.LANCZOS)


# --- Touch-strip gauge (what a knob is adjusting) -----------------------

BAR_GAUGE_SIZE = (STRIP_IMAGE_SIZE[0] // 4, STRIP_IMAGE_SIZE[1])  # one strip split, over one knob
_GAUGE_TRACK = (52, 55, 62)


def gauge_colour(color, value) -> tuple:
    """A gauge's fill colour: None for the default white, "#rrggbb", an
    [r, g, b] list, or "hue" -- the value read as a hue angle (0-360),
    for a knob that turns a light's colour. Slightly desaturated: pure
    blue is too dark to read on the panel's near-black card."""
    if color is None or color == "":
        return TEXT_COLOR
    if isinstance(color, str):
        name = color.strip().lower()
        if name == "hue":
            r, g, b = colorsys.hsv_to_rgb((float(value) % 360) / 360, 0.8, 1)
            return (round(r * 255), round(g * 255), round(b * 255))
        hex_digits = name.lstrip("#")
        if len(hex_digits) == 6:
            try:
                return tuple(int(hex_digits[i:i + 2], 16) for i in (0, 2, 4))
            except ValueError:
                pass
    elif isinstance(color, (list, tuple)) and len(color) == 3:
        return tuple(max(0, min(255, int(c))) for c in color)
    raise ValueError(f"gauge color {color!r} isn't '#rrggbb', [r, g, b] or 'hue'")


def _fit_text(draw, text: str, font, max_width: float) -> str:
    """Cuts text down with an ellipsis until it fits max_width."""
    if draw.textlength(text, font=font) <= max_width:
        return text
    while text and draw.textlength(text + "…", font=font) > max_width:
        text = text[:-1]
    return text.rstrip() + "…"


def build_bar_gauge(value, min_value=0, max_value=100, label: str = "", icon: str | None = None,
                    text: str | None = None, color=None, size=BAR_GAUGE_SIZE) -> Image.Image:
    """One strip split showing what the knob under it is adjusting: a
    raised card with an optional icon and label, the value in large
    type, and a fill bar for where the value sits between min_value and
    max_value. The value text defaults to that position as a percentage
    ("60%"); pass text to show something else ("240°" for a hue).

    Laid out by font baselines rather than each string's ink, so the
    card doesn't shift as the number changes under a turning knob.
    Raises KeyError for an unknown icon name and ValueError for bad
    numbers or a bad colour, before anything is drawn."""
    value, lo, hi = float(value), float(min_value), float(max_value)
    if hi <= lo:
        raise ValueError(f"gauge max ({hi:g}) must be greater than min ({lo:g})")
    fraction = min(1.0, max(0.0, (value - lo) / (hi - lo)))
    if text is None:
        text = f"{round(fraction * 100)}%"
    fill = gauge_colour(color, value)
    glyph = None
    if icon:
        codepoint = _codepoint_map().get(resolve_icon_name(icon))
        if codepoint is None:
            raise KeyError(f"'{icon}' isn't a known MDI icon name -- check https://pictogrammers.com/library/mdi/")
        glyph = chr(int(codepoint, 16))

    ss = _SUPERSAMPLE
    width, height = size[0] * ss, size[1] * ss
    img = Image.new("RGB", (width, height), _STRIP_BG)
    draw = ImageDraw.Draw(img)
    m = 4 * ss
    draw.rounded_rectangle((m, m, width - m, height - m), radius=14 * ss, fill=_NOW_CARD)

    pad = 16 * ss
    inner = width - 2 * pad
    header_h, header_gap, value_gap, track_h = 20 * ss, 10 * ss, 12 * ss, 8 * ss

    value_font = _text_font_medium(32 * ss)
    while draw.textlength(text, font=value_font) > inner and value_font.size > 14 * ss:
        value_font = _text_font_medium(value_font.size - 2 * ss)
    cap_h = _ink(draw, "0", value_font)[1]

    has_header = bool(glyph or label)
    block = (header_h + header_gap if has_header else 0) + cap_h + value_gap + track_h
    top = (height - block) / 2

    if has_header:
        mid = top + header_h / 2
        x = pad
        if glyph:
            icon_font = _font(header_h)
            gw, gh, gx, gy = _ink(draw, glyph, icon_font)
            draw.text((x - gx, mid - gh / 2 - gy), glyph, font=icon_font, fill=fill)
            x += gw + 7 * ss
        if label:
            label_font = _text_font(15 * ss)
            label_cap = _ink(draw, "H", label_font)[1]
            shown = _fit_text(draw, str(label), label_font, pad + inner - x)
            draw.text((x, mid + label_cap / 2), shown, font=label_font, fill=_MUTED, anchor="ls")
        top += header_h + header_gap

    draw.text((pad, top + cap_h), text, font=value_font, fill=_BRIGHT, anchor="ls")

    track_top = top + cap_h + value_gap
    draw.rounded_rectangle((pad, track_top, pad + inner, track_top + track_h), radius=track_h / 2, fill=_GAUGE_TRACK)
    if fraction > 0:
        # Never narrower than the bar is tall, so 1% still reads as a dot.
        fill_w = max(track_h, inner * fraction)
        draw.rounded_rectangle((pad, track_top, pad + fill_w, track_top + track_h), radius=track_h / 2, fill=fill)

    return img.resize(size, Image.LANCZOS)
