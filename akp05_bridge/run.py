"""
AKP05 bridge add-on -- MQTT edition.

Talks to the Ajazz AKP05 over raw HID (the only container on a Home
Assistant OS host that can, via this add-on's usb/udev options) and
exposes it to Home Assistant purely through MQTT discovery -- no
separate integration to install anywhere. Requires an MQTT broker
(this add-on declares `mqtt:want` in config.yaml so Supervisor can
auto-inject connection details, with mqtt_host/mqtt_username/
mqtt_password options as a manual fallback -- that auto-injection has
been seen not to work in some setups) and the MQTT integration
configured in Home Assistant itself.

What gets published:
  - (removed in 0.12.0: the Brightness light entity. It and the Display
    switch were two overlapping screen controls -- turning the light off
    dimmed to 0 without wiping, which looks identical to Display off but
    isn't, and both wrote the same brightness state. The Display switch
    is the only one now. The panel still runs at ON_BRIGHTNESS
    internally, since a brightness value has to go out with every
    wake/upload, and akp05/cmd's set_brightness action still sets it.)
  - homeassistant/event/akp05/<id>/config (retained) -- one MQTT `event`
    entity per button, encoder button, and encoder twist pair (18
    total). Each is a real entity (Settings -> Devices & Services ->
    MQTT -> Ajazz AKP05), and its presses are usable as automation
    triggers the standard way (Add Trigger -> Entity -> When an event
    occurs). This was tried first as the *only* mechanism for buttons
    (as device_automation triggers, device-only, no entities) -- that
    produced zero visible triggers with no validation error logged
    anywhere, so entities are the one actually confirmed working, via
    the same discovery code path already confirmed for the light.
  - homeassistant/device_automation/akp05/<id>/config (retained) --
    published *in addition* to the event entities above, purely so the
    same presses also show up under Add Trigger -> Device -> Ajazz
    AKP05, for whoever prefers that picker. Redundant with the event
    entities, not required for anything to work.
  - homeassistant/text/akp05/button_<n>_icon/config (retained) -- one
    MQTT `text` entity per button (1-10, the only ones with a screen --
    encoders don't have one). Type any Material Design Icons name
    straight into it in the HA UI (e.g. "floor-lamp-outline") and it
    renders via akp05_icons.build_icon and uploads, same as
    akp05_set_image.py/the akp05/cmd set_icon action. No automation or
    mqtt.publish needed for this one -- it's the direct answer to "let
    me set the mdi from Home Assistant". An unrecognized name just
    doesn't update (see akp05/button_<n>/icon/state below); MQTT text
    entities have no other way to surface an error.
  - homeassistant/text/akp05/button_<n>_text/config (retained) -- a
    second `text` entity per button: pushes an already-formatted string
    (e.g. "21.4°C") straight to the screen via akp05_icons.build_text
    (Inter, the add-on's text font --
    auto-shrunk to fit). A button shows an icon OR a text value, never
    both; setting one clears the other's remembered state for that
    button.
  - homeassistant/text/akp05/bar_<n>_icon/config (retained) -- same idea
    as button_<n>_icon, but for one of the touch strip's four 200x112
    splits (<n> is 1-4, left to right). Renders via akp05_icons.build_icon
    sized to the split, then composites into the strip cache and
    re-uploads the whole 800x112 strip (same mechanism set_strip_chunk/
    akp05_set_image.py already use for the CLI's "chunk 11-14" targets --
    bar <n> is just the friendlier 1-4 name for the same four slots).
  - homeassistant/text/akp05/bar_<n>_text/config (retained) -- the
    button_<n>_text equivalent for the same split: an already-formatted
    string rendered via build_text at the split's size. A split shows an
    icon OR a text value, never both, same rule as a button.
  - homeassistant/text/akp05/strip_text/config (retained) -- one more
    `text` entity, same idea as button_<n>_text but rendering to the
    full 800x112 touch strip (build_text with the strip's size --
    Inter, auto-shrunk to fit the width). The direct answer to "let me
    put something on the strip from Home Assistant" without needing the
    base64-image akp05/cmd path. Like a button, the strip shows the
    text OR whatever image was last pushed via set_strip/
    set_strip_chunk, never both -- setting either forgets the other
    (the strip is a single full-write surface, so the add-on remembers
    at most one thing to restore after a reconnect/display_on). Setting
    a bar's icon/text also forgets this (and strip_url) -- they all
    paint over the same strip, so only the most recent of "whole-strip
    text", "whole-strip URL", "raw image/chunks", or "per-bar icon/text"
    sticks around to be restored later.
  - homeassistant/text/akp05/strip_url/config (retained) -- the third
    strip mode: set an image URL and the add-on re-fetches and paints
    it every strip_refresh_seconds (add-on option, default 30). Built
    for balloob's Puppet add-on -- design a dashboard view in the
    normal Lovelace editor, then point this at
    http://homeassistant.local:10000/<dashboard>/0?viewport=800x112 for
    a live card on the strip -- but any URL serving an image works.
    Text, URL, and raw images are mutually exclusive; setting any one
    forgets the others.
  - homeassistant/switch/akp05/display/config (retained) -- one MQTT
    `switch` entity, "Display": ON/OFF is exactly what akp05/cmd's
    display_on / display_off actions do (see below), with the current
    state echoed on akp05/display/state so it reads as a real toggle
    on a dashboard, in a script/automation (switch.turn_on/off), or
    via a voice assistant -- no mqtt.publish JSON needed for the most
    common use. Replaced a pair of Display Off / Display On `button`
    entities (0.9.1) -- a toggle with state is the more natural shape.
  - akp05/status -- retained "online"/"offline" (MQTT last-will), used
    as every entity's availability topic.
  - akp05/event/<id> -- NOT retained, JSON {"event_type": "pressed"}
    etc., one topic per event entity above.
  - akp05/event -- NOT retained, plain "<event_type>:<object_id>", feeds
    only the device_automation triggers (which match a raw payload
    string, not a JSON field, hence the separate topic/format).
  - akp05/button_<n>/icon/state, .../text/state, akp05/strip/text/state
    -- retained, echo back whatever was actually set. icon/state only
    updates on a successful render (an unrecognized MDI name is
    silently rejected rather than echoed, the only feedback an MQTT
    text entity can give); text always echoes since there's nothing to
    validate.
  - akp05/bar_<n>/icon/state, akp05/bar_<n>/text/state -- same rules as
    the button versions above, for the strip split <n> (1-4).

What it subscribes to:
  - akp05/button_<n>/icon/set, .../text/set -- the two text entities'
    command topics above; empty string clears the button.
  - akp05/bar_<n>/icon/set, .../text/set -- same as the button ones,
    for strip split <n> (1-4); empty string clears just that split.
  - akp05/strip/text/set -- the Strip Text entity's command topic;
    empty string clears the strip to black.
  - akp05/strip/url/set -- the Strip URL entity's command topic; empty
    string leaves URL mode (stops the poller repainting).
  - akp05/display/set -- the Display switch's command topic: "OFF" runs
    display_off, "ON" runs display_on.
  - (removed in 0.10.0: akp05/entity_update and the per-button "Follow
    Entity" text entities. Showing a live sensor value on a button is
    now just an automation calling text.set_value on that button's
    Text entity directly -- see text_monitor_automation_example.yaml at
    the repo root. On every MQTT connect the add-on clears the retained
    discovery configs of removed entities so they disappear from Home
    Assistant on their own; see _stale_retained_topics().)
  - akp05/cmd -- JSON commands for things that don't map to a single
    entity: raw images (there's no MQTT entity type for uploading a
    file from the UI, so this stays automation/script-only), strip
    images, clearing, display_off/display_on, set_text, set_strip_text,
    set_strip_weather (the strip's weather timeline, fed by an automation
    -- see weather_strip_automation_example.yaml), show_bar_gauge (a few
    seconds of "what this knob just changed" on the split above it -- see
    encoder_gauge_automation_example.yaml), experimental_sleep. See the
    add-on's README for the payload shapes; call these from automations
    with the mqtt.publish service.

akp05/cmd's display_off/display_on (and the Display switch, which is the
same code path) actually black the screen: brightness alone doesn't --
LIG is backlight/PWM only, content stays faintly visible at 0%, confirmed
in akp05_set_brightness.py's docstring -- so display_off also wipes every
button/strip image, and display_on is the way back, restoring brightness
and re-rendering everything that was showing (icons and text values
alike), which previously needed a full add-on restart to get back
(connect_device()'s own restore logic, now also reachable on demand).

Off is a mode, not a one-shot wipe (since 0.16.0): until display_on,
nothing is drawn. Updates that arrive meanwhile (a clock, a sensor value)
are still remembered and echoed back to Home Assistant, so display_on
draws the latest of everything -- but they no longer redraw their own
button on the dark panel one by one, which made Off useless as a bedtime
switch. It also holds across a reconnect (a USB drop in the night) and
an add-on restart, both of which used to light the panel back up.

Note display_on can only bring back what the add-on still remembers: if
nothing is stored for any button/bar, it raises brightness onto a screen
display_off wiped and you get a lit but blank panel, which reads as "the
switch did nothing". A render that fails (an unreachable font, say --
see akp05_icons) has the same effect for everything it covers, since
each button/bar is restored independently and one failure only skips
that one.

experimental_sleep is a different, unconfirmed attempt at a *real* power
state rather than dim+wipe -- a "HAN" command found in mirajazz's source
(distinct from LIG), used by its own Device::sleep()/Device::shutdown().
opendeck-akp05 (the AKP05-specific project) does call shutdown() itself,
which is a real signal this is relevant to this device, not just some
other Mirabox model mirajazz also supports -- but nobody has confirmed
on real AKP05 hardware whether it behaves differently from 0% brightness,
or how the panel wakes back up afterward. See Bridge.sleep_display()'s
docstring before relying on this for anything -- worst case, if the panel
stops responding to anything, a physical unplug/replug may be the only
way to recover it.

Threading: paho's network thread only ever parses an incoming message
and queues it (see on_message); the work itself -- rendering, and every
write to the device -- happens on the Bridge's own worker thread. That
separation is the point. When the two were the same thread, a single
write stuck on an unresponsive panel froze it permanently, so no later
command was even read: icons, text and the display switch all went dead
together and stayed dead through restarts and replugs, while button
presses carried on working (they're published from the HID read thread).
Device writes also no longer wait forever for the write lock -- see
akp05_device.WRITE_LOCK_TIMEOUT and DeviceBusyError -- so one stuck
write can't silently take the keepalive with it either; it raises, gets
logged, and the keepalive's failure path triggers a reconnect.

Startup order: MQTT first, then the device. Until the AKP05 is found,
akp05/status reads "offline" (so its entities show unavailable in Home
Assistant rather than silently stale) and every command is logged and
dropped. If the log shows "No hidraw device found" repeating while the
device is plugged in, power-cycle it (unplug, wait 5s, replug) and
restart the add-on -- seen once on real hardware and that was the fix.

For syncing a button's icon to an entity's on/off state (green/red)
rather than a text value, use an automation triggered on that entity's
state, calling the akp05/cmd set_icon action with the appropriate
"state" -- see icon_sync_automation_example.yaml at the repo root.
"""

import base64
import json
import os
import queue
import sys
import threading
import time
from io import BytesIO

import paho.mqtt.client as mqtt
import requests
from PIL import Image

import akp05_device
from akp05_device import (
    BUTTON_IMAGE_SIZE,
    BUTTON_TO_WIRE_KEY,
    KEY_IDX,
    STATE_IDX,
    STRIP_CHUNK_WIDTH,
    STRIP_IMAGE_SIZE,
    STRIP_WIRE_KEY,
    connect,
    crt_command,
    encode_image,
    load_strip_canvas,
    save_strip_canvas,
    send_commands,
    upload_image,
)
from akp05_icons import build_bar_gauge, build_icon, build_text, build_weather_strip

OPTIONS_PATH = "/data/options.json"
CONFIG_PATH = "/app/config.yaml"
DEVICE_ID = "akp05"


def addon_version() -> str:
    """Read the version straight out of config.yaml, which the Dockerfile
    copies in beside this file. Printed at startup because there was
    otherwise no way to tell from a log which build produced it -- two
    rounds of fixes were debugged against logs from an older image before
    anyone noticed the running add-on hadn't been rebuilt."""
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            for line in f:
                if line.startswith("version:"):
                    return line.split(":", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return "unknown"

STATUS_TOPIC = f"{DEVICE_ID}/status"
# Plain "event_type:object_id" on one shared topic, used only by the
# device_automation triggers below -- separate from the per-entity JSON
# topics event entities use, since MQTT device triggers match on a raw
# payload string, not a JSON field.
TRIGGER_EVENT_TOPIC = f"{DEVICE_ID}/event"
CMD_TOPIC = f"{DEVICE_ID}/cmd"

# What the panel runs at when the display is on. The Brightness light
# entity that used to make this adjustable from the UI is gone (0.12.0);
# a brightness value still has to be sent with every wake/upload, and
# akp05/cmd's set_brightness action can still change it.
ON_BRIGHTNESS = 100

# A button upload is ~0.3s and a full strip ~0.75s, so anything past this
# means the device is dragging, not that the command was large.
SLOW_JOB_SECONDS = 5
BACKLOG_WARN = 5
# How often the watchdog checks the in-flight job, and how long that job
# has to have been running before it says so.
WATCHDOG_INTERVAL = 5
STUCK_JOB_SECONDS = 15
BACKLOG_WARN_INTERVAL = 30
# How long a reconnect waits for an in-flight write before closing the
# device out from under it anyway.
DEVICE_SWAP_TIMEOUT = 30


def _icon_set_topic(button: int) -> str:
    return f"{DEVICE_ID}/button_{button}/icon/set"


def _icon_state_topic(button: int) -> str:
    return f"{DEVICE_ID}/button_{button}/icon/state"


# button -> its set-topic, for on_message's dispatch (only images have a
# writable screen -- encoders don't, so this is buttons 1-10 only)
ICON_SET_TOPICS = {_icon_set_topic(button): button for button in range(1, 11)}


def _text_set_topic(button: int) -> str:
    return f"{DEVICE_ID}/button_{button}/text/set"


def _text_state_topic(button: int) -> str:
    return f"{DEVICE_ID}/button_{button}/text/state"


TEXT_SET_TOPICS = {_text_set_topic(button): button for button in range(1, 11)}


STRIP_BAR_COUNT = 4  # the four 200px-wide splits of the 800x112 strip
STRIP_BAR_SIZE = (STRIP_CHUNK_WIDTH, STRIP_IMAGE_SIZE[1])

# show_bar_gauge: how long the card stays up after the last turn of the
# knob, unless the command says otherwise, and the range it may say.
GAUGE_DEFAULT_SECONDS = 3
GAUGE_MIN_SECONDS = 0.5
GAUGE_MAX_SECONDS = 60


def _bar_icon_set_topic(bar: int) -> str:
    return f"{DEVICE_ID}/bar_{bar}/icon/set"


def _bar_icon_state_topic(bar: int) -> str:
    return f"{DEVICE_ID}/bar_{bar}/icon/state"


BAR_ICON_SET_TOPICS = {_bar_icon_set_topic(bar): bar for bar in range(1, STRIP_BAR_COUNT + 1)}


def _bar_text_set_topic(bar: int) -> str:
    return f"{DEVICE_ID}/bar_{bar}/text/set"


def _bar_text_state_topic(bar: int) -> str:
    return f"{DEVICE_ID}/bar_{bar}/text/state"


BAR_TEXT_SET_TOPICS = {_bar_text_set_topic(bar): bar for bar in range(1, STRIP_BAR_COUNT + 1)}


STRIP_TEXT_SET_TOPIC = f"{DEVICE_ID}/strip/text/set"
STRIP_TEXT_STATE_TOPIC = f"{DEVICE_ID}/strip/text/state"
STRIP_URL_SET_TOPIC = f"{DEVICE_ID}/strip/url/set"
STRIP_URL_STATE_TOPIC = f"{DEVICE_ID}/strip/url/state"

# The Display switch entity: ON/OFF commands in, current state echoed
# back (retained) so the toggle reads correctly after a HA restart.
DISPLAY_SET_TOPIC = f"{DEVICE_ID}/display/set"
DISPLAY_STATE_TOPIC = f"{DEVICE_ID}/display/state"
DISPLAY_OFF_PAYLOAD = "OFF"
DISPLAY_ON_PAYLOAD = "ON"

ICONS_PATH = "/data/button_icons.json"
TEXTS_PATH = "/data/button_texts.json"
BAR_ICONS_PATH = "/data/bar_icons.json"
BAR_TEXTS_PATH = "/data/bar_texts.json"
STRIP_TEXT_PATH = "/data/strip_text.json"
STRIP_URL_PATH = "/data/strip_url.json"
STRIP_WEATHER_PATH = "/data/strip_weather.json"
# The Display switch's state, so Off survives an add-on restart or update
# instead of the panel lighting back up at the next start.
DISPLAY_PATH = "/data/display_on.json"


def _load_json(path: str, default):
    if os.path.exists(path):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return default
    return default


def _save_json(path: str, data):
    # Temp file + rename: a save interrupted partway (the container being
    # stopped mid-write) leaves invalid JSON, and _load_json above then
    # silently falls back to its default -- every remembered icon/text
    # value gone, nothing restored on the next start, and the entities
    # reading back as unknown.
    tmp = f"{path}.part"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


BUTTON_KEYS = set(range(1, 11))
ENCODER_PRESS_KEYS = {0x37: 1, 0x35: 2, 0x33: 3, 0x36: 4}
ENCODER_TWIST_KEYS = {
    0xA0: (1, "ccw"), 0xA1: (1, "cw"),
    0x50: (2, "ccw"), 0x51: (2, "cw"),
    0x90: (3, "ccw"), 0x91: (3, "cw"),
    0x70: (4, "ccw"), 0x71: (4, "cw"),
}

DEVICE_INFO = {
    "identifiers": [DEVICE_ID],
    "name": "Ajazz AKP05",
    "manufacturer": "Ajazz",
    "model": "AKP05",
}


def load_options() -> dict:
    if os.path.exists(OPTIONS_PATH):
        with open(OPTIONS_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {}


OPTIONS = load_options()
DISCOVERY_PREFIX = OPTIONS.get("discovery_prefix") or "homeassistant"
# How often the Strip URL poller re-fetches (seconds). Floor of 5 in the
# schema -- every fetch is a full ~1s strip re-upload, so there's no
# point hammering faster, and Puppet itself takes ~10s on a cold render.
STRIP_REFRESH_SECONDS = max(5, int(OPTIONS.get("strip_refresh_seconds") or 30))
# Escape hatch for the no-blink wake sequence (see akp05_device.LEGACY_WAKE).
akp05_device.LEGACY_WAKE = bool(OPTIONS.get("legacy_wake_sequence", False))
if akp05_device.LEGACY_WAKE:
    print("legacy_wake_sequence is on: using the pre-0.10.3 (blinking) wake/upload sequence")
# The strip's composite canvas -- what set_strip_chunk (and so every Bar
# entity) pastes into. It defaults to sitting next to akp05_device.py,
# which inside this container is the image layer: an add-on rebuild wiped
# it, so the first bar write afterwards composited onto a black canvas
# and silently blanked the other three. /data survives updates.
akp05_device.STRIP_CACHE_PATH = "/data/strip_cache.png"


def _stale_retained_topics() -> list[str]:
    """Retained topics left behind by entities this add-on no longer
    publishes. An MQTT discovery entity lives on in Home Assistant until
    its retained config is cleared, so on every MQTT connect these get
    an empty retained publish -- HA removes the entity, the broker
    drops the topic, and after that it's a no-op. (0.7.0 removed "Link"
    without doing this, which is why those could still be lingering on
    some installs -- covered here too.)"""
    topics = []
    for button in range(1, 11):
        for removed in ("follow", "link"):
            topics.append(f"{DISCOVERY_PREFIX}/text/{DEVICE_ID}/button_{button}_{removed}/config")
            topics.append(f"{DEVICE_ID}/button_{button}/{removed}/state")
    # 0.9.1's Display Off / Display On buttons, replaced by the switch.
    topics.append(f"{DISCOVERY_PREFIX}/button/{DEVICE_ID}/display_off/config")
    topics.append(f"{DISCOVERY_PREFIX}/button/{DEVICE_ID}/display_on/config")
    # 0.12.0 removed the Brightness light entity -- the Display switch is
    # the only screen control now. Two overlapping ones was the problem:
    # turning the light off dimmed to 0 without wiping, which looks
    # identical to Display off but isn't, and both wrote the same
    # brightness state. The panel still runs at ON_BRIGHTNESS internally
    # (uploads and the keepalive have to send a brightness with every
    # wake), and akp05/cmd's set_brightness action still works.
    topics.append(f"{DISCOVERY_PREFIX}/light/{DEVICE_ID}/brightness/config")
    topics.append(f"{DEVICE_ID}/power/state")
    topics.append(f"{DEVICE_ID}/brightness/state")
    return topics

# Supervisor is *supposed* to inject these once an MQTT broker is
# available (this add-on declares `mqtt:want` in config.yaml), but that
# auto-provisioning only works with the official Mosquitto broker add-on
# and has been seen not to fire at all in some setups (falling back to
# an anonymous connection Mosquitto then rejects) -- so the add-on's own
# Configuration-tab options always win when set, as a manual escape
# hatch that doesn't depend on that mechanism working.
MQTT_HOST = OPTIONS.get("mqtt_host") or os.environ.get("MQTT_HOST", "core-mosquitto")
MQTT_PORT = int(OPTIONS.get("mqtt_port") or os.environ.get("MQTT_PORT", "1883"))
MQTT_USERNAME = OPTIONS.get("mqtt_username") or os.environ.get("MQTT_USERNAME") or None
MQTT_PASSWORD = OPTIONS.get("mqtt_password") or os.environ.get("MQTT_PASSWORD") or None


def _event_entities():
    """(object_id, event_types, device_class) for every button/encoder.
    Each gets its own MQTT `event` entity (a real entity, not just a
    device-only trigger -- MQTT device_automation triggers were tried
    first and silently produced nothing despite valid-looking, error-free
    discovery payloads; event entities go through the same discovery
    code path already confirmed working for the light, so this is the
    higher-confidence mechanism and it means these show up as normal
    entities too, not just as automation triggers."""
    for button in range(1, 11):
        yield f"button_{button}", ["pressed", "released"], "button"
    for encoder in range(1, 5):
        yield f"encoder_{encoder}_button", ["pressed", "released"], "button"
        yield f"encoder_{encoder}", ["cw", "ccw"], None


def _event_topic(object_id: str) -> str:
    return f"{DEVICE_ID}/event/{object_id}"


def _event_discovery_payload(object_id: str, event_types: list, device_class: str | None) -> dict:
    payload = {
        "name": object_id.replace("_", " ").title(),
        "unique_id": f"{DEVICE_ID}_{object_id}",
        "state_topic": _event_topic(object_id),
        "event_types": event_types,
        "availability_topic": STATUS_TOPIC,
        "device": DEVICE_INFO,
    }
    if device_class:
        payload["device_class"] = device_class
    return payload


def _trigger_discovery_payload(object_id: str, event_type: str) -> dict:
    return {
        "automation_type": "trigger",
        "type": event_type,
        "subtype": object_id,
        "topic": TRIGGER_EVENT_TOPIC,
        "payload": f"{event_type}:{object_id}",
        "device": DEVICE_INFO,
    }


def _icon_discovery_payload(button: int) -> dict:
    # MQTT `text` entity -- typing straight into this in the HA UI is
    # the whole point (no automation/mqtt.publish JSON needed). Renders
    # via akp05_icons.build_icon, same as akp05_set_image.py and the
    # akp05/cmd set_icon action; an unrecognized MDI name just fails
    # quietly here (logged, no state echo -- see on_message) since MQTT
    # text entities have no error-surfacing mechanism of their own.
    return {
        "name": f"Button {button} Icon",
        "unique_id": f"{DEVICE_ID}_button_{button}_icon",
        "command_topic": _icon_set_topic(button),
        "state_topic": _icon_state_topic(button),
        "icon": "mdi:image-edit-outline",
        "availability_topic": STATUS_TOPIC,
        "device": DEVICE_INFO,
    }


def _text_discovery_payload(button: int) -> dict:
    # A second MQTT `text` entity per button: pushes an already-formatted
    # string (e.g. "21.4°C") straight to the screen via akp05_icons.build_text
    # (Inter, auto-shrunk to fit). For a live sensor value, an automation
    # just calls text.set_value on this entity whenever the sensor
    # changes -- see text_monitor_automation_example.yaml.
    return {
        "name": f"Button {button} Text",
        "unique_id": f"{DEVICE_ID}_button_{button}_text",
        "command_topic": _text_set_topic(button),
        "state_topic": _text_state_topic(button),
        "icon": "mdi:format-text",
        "availability_topic": STATUS_TOPIC,
        "device": DEVICE_INFO,
    }


def _bar_icon_discovery_payload(bar: int) -> dict:
    # Same idea as _icon_discovery_payload, one per 200x112 strip split
    # instead of per button.
    return {
        "name": f"Bar {bar} Icon",
        "unique_id": f"{DEVICE_ID}_bar_{bar}_icon",
        "command_topic": _bar_icon_set_topic(bar),
        "state_topic": _bar_icon_state_topic(bar),
        "icon": "mdi:image-edit-outline",
        "availability_topic": STATUS_TOPIC,
        "device": DEVICE_INFO,
    }


def _bar_text_discovery_payload(bar: int) -> dict:
    # Same idea as _text_discovery_payload, one per strip split.
    return {
        "name": f"Bar {bar} Text",
        "unique_id": f"{DEVICE_ID}_bar_{bar}_text",
        "command_topic": _bar_text_set_topic(bar),
        "state_topic": _bar_text_state_topic(bar),
        "icon": "mdi:format-text",
        "availability_topic": STATUS_TOPIC,
        "device": DEVICE_INFO,
    }


def _strip_url_discovery_payload() -> dict:
    # The "pretty card on the strip" answer: point this at anything that
    # serves an image over HTTP and the add-on re-fetches it every
    # strip_refresh_seconds and paints it (resized to 800x112). Built
    # with balloob's Puppet add-on in mind -- design a dashboard view in
    # the normal Lovelace editor, then set this to e.g.
    # http://homeassistant.local:10000/<dashboard>/0?viewport=800x112
    # -- but any image URL works (cameras, graphs, whatever).
    return {
        "name": "Strip URL",
        "unique_id": f"{DEVICE_ID}_strip_url",
        "command_topic": STRIP_URL_SET_TOPIC,
        "state_topic": STRIP_URL_STATE_TOPIC,
        "icon": "mdi:link-variant",
        "availability_topic": STATUS_TOPIC,
        "device": DEVICE_INFO,
    }


def _strip_text_discovery_payload() -> dict:
    # Same idea as _text_discovery_payload but for the whole 800x112
    # touch strip -- the one directly-typeable control for it (raw
    # images stay on the akp05/cmd base64 path; MQTT has no entity type
    # for uploading a file from the UI).
    return {
        "name": "Strip Text",
        "unique_id": f"{DEVICE_ID}_strip_text",
        "command_topic": STRIP_TEXT_SET_TOPIC,
        "state_topic": STRIP_TEXT_STATE_TOPIC,
        "icon": "mdi:format-text",
        "availability_topic": STATUS_TOPIC,
        "device": DEVICE_INFO,
    }


def _display_switch_discovery_payload() -> dict:
    # MQTT `switch` entity for the screen -- ON/OFF map to the akp05/cmd
    # display_on/display_off actions, which were only reachable via a
    # mqtt.publish JSON payload before (fine inside an automation,
    # awkward as a dashboard tile or a voice-assistant target). A
    # switch with a state topic is the natural HA shape: one toggle
    # that also reads back correctly after a HA restart.
    return {
        "name": "Display",
        "unique_id": f"{DEVICE_ID}_display",
        "command_topic": DISPLAY_SET_TOPIC,
        "state_topic": DISPLAY_STATE_TOPIC,
        "payload_on": DISPLAY_ON_PAYLOAD,
        "payload_off": DISPLAY_OFF_PAYLOAD,
        "icon": "mdi:monitor",
        "availability_topic": STATUS_TOPIC,
        "device": DEVICE_INFO,
    }


def publish_discovery(client: mqtt.Client):
    client.publish(
        f"{DISCOVERY_PREFIX}/switch/{DEVICE_ID}/display/config",
        json.dumps(_display_switch_discovery_payload()),
        retain=True,
    )
    for button in range(1, 11):
        client.publish(
            f"{DISCOVERY_PREFIX}/text/{DEVICE_ID}/button_{button}_icon/config",
            json.dumps(_icon_discovery_payload(button)),
            retain=True,
        )
        client.publish(
            f"{DISCOVERY_PREFIX}/text/{DEVICE_ID}/button_{button}_text/config",
            json.dumps(_text_discovery_payload(button)),
            retain=True,
        )
    for bar in range(1, STRIP_BAR_COUNT + 1):
        client.publish(
            f"{DISCOVERY_PREFIX}/text/{DEVICE_ID}/bar_{bar}_icon/config",
            json.dumps(_bar_icon_discovery_payload(bar)),
            retain=True,
        )
        client.publish(
            f"{DISCOVERY_PREFIX}/text/{DEVICE_ID}/bar_{bar}_text/config",
            json.dumps(_bar_text_discovery_payload(bar)),
            retain=True,
        )
    client.publish(
        f"{DISCOVERY_PREFIX}/text/{DEVICE_ID}/strip_text/config",
        json.dumps(_strip_text_discovery_payload()),
        retain=True,
    )
    client.publish(
        f"{DISCOVERY_PREFIX}/text/{DEVICE_ID}/strip_url/config",
        json.dumps(_strip_url_discovery_payload()),
        retain=True,
    )
    for object_id, event_types, device_class in _event_entities():
        client.publish(
            f"{DISCOVERY_PREFIX}/event/{DEVICE_ID}/{object_id}/config",
            json.dumps(_event_discovery_payload(object_id, event_types, device_class)),
            retain=True,
        )
        # Also publish a device-only trigger for the same event -- shows
        # up under Add Trigger -> Device instead of -> Entity. Tried
        # first as the *only* mechanism; it silently produced zero
        # usable triggers with no validation error logged anywhere, so
        # the event entities above are the one actually confirmed
        # working, and this is now just an additional, redundant path
        # kept because it's a nicer picker for some people.
        for event_type in event_types:
            client.publish(
                f"{DISCOVERY_PREFIX}/device_automation/{DEVICE_ID}/{event_type}_{object_id}/config",
                json.dumps(_trigger_discovery_payload(object_id, event_type)),
                retain=True,
            )


class Bridge:
    """Owns the device connection. HID reads happen on a background
    thread (akp05_device's read loop); client.publish() is safe to call
    from there directly -- paho-mqtt's publish() is thread-safe, so no
    extra queue/event-loop bridging is needed the way an asyncio server
    would require."""

    def __init__(self, client: mqtt.Client):
        self.client = client
        self.device = None
        # Panel starts at ON_BRIGHTNESS (the full init sequence itself
        # says 50; connect_device() sets this right after).
        self.brightness = ON_BRIGHTNESS
        self._last_nonzero_brightness = ON_BRIGHTNESS
        self._reconnect_lock = threading.Lock()
        # Persisted across restarts. A button shows an icon OR a text
        # value, never both -- set_icon/set_text each clear the other's
        # entry for that button, so at most one of these two dicts has
        # any given button in it at a time.
        self.button_icons: dict[int, str] = {int(k): v for k, v in _load_json(ICONS_PATH, {}).items()}
        self.button_texts: dict[int, str] = {int(k): v for k, v in _load_json(TEXTS_PATH, {}).items()}
        # Same icon-or-text-never-both rule as buttons, keyed 1-4 for the
        # strip's four splits instead of 1-10 for the buttons.
        self.bar_icons: dict[int, str] = {int(k): v for k, v in _load_json(BAR_ICONS_PATH, {}).items()}
        self.bar_texts: dict[int, str] = {int(k): v for k, v in _load_json(BAR_TEXTS_PATH, {}).items()}
        # What the Display switch reports: False from display_off (dimmed
        # to 0 AND wiped -- see clear_all) until display_on. While False
        # no image upload draws anything (see set_button_image/set_strip),
        # and it's persisted, so a reconnect or restart keeps it off.
        self.display_on_state = bool(_load_json(DISPLAY_PATH, True))
        # What the strip is showing, if it's showing text (empty string
        # otherwise -- same one-or-the-other rule as a button's
        # icon-vs-text, but against set_strip/set_strip_chunk images).
        self.strip_text: str = _load_json(STRIP_TEXT_PATH, "")
        # ...or a periodically-refetched image URL (the "dashboard card
        # on the strip" mode, via e.g. the Puppet add-on). Text, URL,
        # and raw set_strip images are all mutually exclusive: setting
        # any one forgets the others. The poller thread runs for the
        # process's whole life and just idles while strip_url is empty.
        self.strip_url: str = _load_json(STRIP_URL_PATH, "")
        # ...or the weather timeline (set_strip_weather): the last slots
        # pushed, so a reconnect/restart/display_on can redraw it.
        self.strip_weather: list = _load_json(STRIP_WEATHER_PATH, [])
        # Knob gauges (show_bar_gauge): bar -> (card image, monotonic
        # deadline), drawn over the strip by set_strip until the deadline
        # and never written to the strip cache, so taking one down is
        # just repainting the cache. Not persisted -- they're seconds
        # long. Replaced wholesale rather than mutated, because the URL
        # poller's thread reads it too. The rest is worker-thread only:
        # the newest card per bar still waiting to be drawn, whether a
        # job to draw them is queued, and each bar's take-down timer.
        self._bar_overlays: dict[int, tuple[Image.Image, float]] = {}
        self._gauge_pending: dict[int, tuple[Image.Image, float]] = {}
        self._gauge_flush_scheduled = False
        self._gauge_timers: dict[int, threading.Timer] = {}
        self._strip_url_wake = threading.Event()
        threading.Thread(target=self._strip_url_loop, daemon=True).start()
        # Every incoming command runs here rather than on paho's network
        # thread -- see on_message. One queue, one worker, so commands
        # still execute in the order they arrived (two threads writing
        # images at once would fight over the device anyway).
        self._jobs: queue.Queue = queue.Queue()
        # (name, started) while a job is running, for the watchdog below.
        self._current_job: tuple[str, float] | None = None
        self._last_backlog_warning = 0.0
        # What each button/bar is physically showing right now, so an
        # identical repeat can be skipped instead of costing another
        # ~350ms device write (real logs show the same outdoor
        # temperature pushed four times in a row, byte-identical every
        # time). In memory only, and cleared whenever the panel is wiped
        # -- it tracks the panel, not what the user configured, so it
        # must never suppress a restore onto a blanked screen.
        self._on_screen: dict[str, tuple] = {}
        # Held around each job and around a device swap, so a reconnect
        # can't close the fd out from under an in-flight write.
        self._device_lock = threading.RLock()
        threading.Thread(target=self._job_loop, daemon=True).start()
        threading.Thread(target=self._watchdog_loop, daemon=True).start()

    def submit(self, name: str, job):
        self._jobs.put((name, job))

    def _job_loop(self):
        while True:
            name, job = self._jobs.get()
            # Before each upload, not just on the keepalive thread's own
            # schedule: that thread waits for the same write lock every
            # upload holds, so a queue of them starves it and the panel
            # drops its connection after ~15s without one. The drop then
            # triggers a reconnect whose restore is another burst of
            # uploads, starving the next keepalive in turn -- the panel
            # works for a few minutes, then dies. Sending it here, with
            # no upload in flight, breaks that cycle.
            if self.device is not None:
                try:
                    akp05_device.keepalive_if_due(self.device)
                except Exception as exc:  # noqa: BLE001 - the job itself is what matters
                    print(f"Keepalive before {name} failed: {exc}")
            self._current_job = (name, time.monotonic())
            started = time.monotonic()
            try:
                # Held across the job so a reconnect can't close the fd
                # (and swap self.device) while this write is in flight.
                # Both logs show the freeze arriving after a
                # disconnect/reconnect cycle, and a close during another
                # thread's write is exactly the kind of thing that ends
                # with the panel accepting writes it never displays.
                with self._device_lock:
                    job()
            except Exception as exc:  # noqa: BLE001 - one bad command shouldn't kill the worker
                print(f"Error handling {name}: {exc}")
            finally:
                self._current_job = None
            took = time.monotonic() - started
            if took > SLOW_JOB_SECONDS:
                print(f"{name} took {took:.1f}s -- device writes are running slow")
            backlog = self._jobs.qsize()
            # Rate-limited: this fired once per job before, so a backlog
            # of 50 buried the log in 50 near-identical lines just when
            # the surrounding lines were the ones worth reading.
            now = time.monotonic()
            if backlog > BACKLOG_WARN and now - self._last_backlog_warning > BACKLOG_WARN_INTERVAL:
                print(f"{backlog} commands queued behind the device -- it may be unresponsive")
                self._last_backlog_warning = now

    def _watchdog_loop(self):
        """Reports a job that is STILL running, from outside the worker.

        The timings above only print once a job returns, so a write that
        never returns produced no log line at all -- the add-on simply
        went quiet, which is the single least useful thing it could do
        while wedged. This says so while it's happening."""
        warned_at = None
        while True:
            time.sleep(WATCHDOG_INTERVAL)
            current = self._current_job
            if current is None:
                warned_at = None
                continue
            name, started = current
            running = time.monotonic() - started
            if running > STUCK_JOB_SECONDS and warned_at != started:
                print(
                    f"{name} has been running {running:.0f}s with no result -- the device has "
                    f"stopped accepting writes ({self._jobs.qsize()} command(s) queued behind it)"
                )
                warned_at = started

    def connect_device(self):
        self.device = connect(self._on_report, full_init=True, on_disconnect=self._handle_disconnect)
        # Every keepalive tick (10s) re-sends the current brightness
        # right after its DIS + bare-LIG wake pair (which carries 0) --
        # see akp05_device's keepalive note. Without this the panel
        # dropped to minimum brightness every 10 seconds.
        self.device.brightness_provider = lambda: self.brightness
        if not self.display_on_state:
            # Display is off: a reconnect (a USB drop in the night, an
            # add-on restart or update) must not light the panel back up.
            # full_init has already wiped it; clear_all also takes the
            # backlight to 0, which the keepalive then holds.
            self.clear_all()
            return
        # The init sequence just set 50; apply what we actually want.
        self.set_brightness(self.brightness)
        self._restore_button_displays()

    def _handle_disconnect(self):
        """Called from a background thread (akp05_device's read loop or
        keepalive loop -- possibly both, around the same time) once a
        physical unplug is noticed. Used to just end silently with no
        recovery, needing a manual add-on restart even after replugging
        the cable -- this reconnects in-process instead, reusing the
        same "wait for the device to reappear" retry loop startup already
        uses. Guarded by a lock since both detectors can fire together."""
        if not self._reconnect_lock.acquire(blocking=False):
            return
        threading.Thread(target=self._reconnect, daemon=True).start()

    def _reconnect(self):
        try:
            print("Device disconnected -- waiting for it to come back...")
            self.client.publish(STATUS_TOPIC, "offline", retain=True)
            # Wait for any in-flight write to finish before closing the
            # fd underneath it. Bounded: if a write is wedged and never
            # returns, reconnecting anyway beats never reconnecting.
            got_lock = self._device_lock.acquire(timeout=DEVICE_SWAP_TIMEOUT)
            if not got_lock:
                print(
                    f"A device write has been in flight for over {DEVICE_SWAP_TIMEOUT}s -- "
                    "reconnecting without waiting for it"
                )
            try:
                try:
                    self.device.close()
                except Exception:
                    pass
                _connect_device_with_retry(self)
            finally:
                if got_lock:
                    self._device_lock.release()
            print("Device reconnected")
            self.client.publish(STATUS_TOPIC, "online", retain=True)
        finally:
            self._reconnect_lock.release()

    def _restore_button_displays(self):
        """full_init wipes every button's screen (CLE) on every connect
        -- including a plain add-on restart, not just a fresh install --
        but nothing was re-uploading whatever each button is supposed to
        show, so restarting silently blanked them until something set a
        new value (the only thing that actually re-triggers a render).
        Re-render everything we remember, icons and text values alike --
        buttons, strip bars, then whichever whole-strip mode (text/URL)
        was active (bars restore first since setting a bar forgets
        whole-strip text/URL, so the two groups shouldn't both be
        populated at once in practice)."""
        # Every caller of this got here by wiping the panel (a connect's
        # full_init, or display_off's CLE). Nothing is on screen, so the
        # dedup must not think otherwise and skip the whole restore.
        self._on_screen.clear()
        for button, icon in list(self.button_icons.items()):
            try:
                self.set_icon(button, icon, None)
            except Exception as exc:  # noqa: BLE001 - one bad icon shouldn't block the rest
                print(f"Couldn't restore icon for button {button} ({icon!r}): {exc}")
        for button, text in list(self.button_texts.items()):
            try:
                self.set_text(button, text)
            except Exception as exc:  # noqa: BLE001 - one bad value shouldn't block the rest
                print(f"Couldn't restore text for button {button} ({text!r}): {exc}")
        for bar, icon in list(self.bar_icons.items()):
            try:
                self.set_bar_icon(bar, icon, None)
            except Exception as exc:  # noqa: BLE001 - one bad icon shouldn't block the rest
                print(f"Couldn't restore icon for bar {bar} ({icon!r}): {exc}")
        for bar, text in list(self.bar_texts.items()):
            try:
                self.set_bar_text(bar, text)
            except Exception as exc:  # noqa: BLE001 - one bad value shouldn't block the rest
                print(f"Couldn't restore text for bar {bar} ({text!r}): {exc}")
        if self.strip_text:
            try:
                self.set_strip_text(self.strip_text)
            except Exception as exc:  # noqa: BLE001
                print(f"Couldn't restore strip text ({self.strip_text!r}): {exc}")
        if self.strip_url:
            # Just nudge the poller -- it does the fetch/paint itself.
            self._strip_url_wake.set()
        if self.strip_weather:
            try:
                self.set_strip_weather(self.strip_weather)
            except Exception as exc:  # noqa: BLE001
                print(f"Couldn't restore the weather strip: {exc}")

    def _out_len(self) -> int:
        return self.device.hid_caps.output_report_byte_length

    def publish_state(self):
        self.client.publish(
            DISPLAY_STATE_TOPIC,
            DISPLAY_ON_PAYLOAD if self.display_on_state else DISPLAY_OFF_PAYLOAD,
            retain=True,
        )

    def set_brightness(self, value: int):
        value = max(0, min(100, int(value)))
        if value > 0 and not self.display_on_state:
            # Off means off: keep it for display_on rather than lighting
            # up a panel that's meant to stay dark.
            self._last_nonzero_brightness = value
            print(f"Display is off -- brightness {value}% saved for when it's turned back on")
            return
        send_commands(self.device, [crt_command("LIG", [0x00, 0x00, value], self._out_len())])
        self.brightness = value
        if value > 0:
            self._last_nonzero_brightness = value
        self.publish_state()

    def clear_all(self):
        """Dims to 0% AND wipes every button/strip image to black -- the
        actual way to make the screen go black. Brightness alone doesn't
        do it (confirmed in akp05_set_brightness.py's own docstring: LIG
        is backlight/PWM only, content stays faintly visible at 0%), so
        this is what display_off (below) uses under a clearer name for
        that specific use case. Doesn't touch button_icons -- the add-on
        still remembers what was showing, so display_on can restore it.

        Stays off until display_on: uploads are skipped while
        display_on_state is False (see set_button_image/set_strip), and
        the state is persisted for reconnects and restarts."""
        self._drop_bar_gauges()
        out_len = self._out_len()
        send_commands(self.device, [
            crt_command("LIG", [0x00, 0x00, 0], out_len),
            crt_command("CLE", [0x00, 0x00, 0x00, 0xFF], out_len),
            crt_command("CLE", [0x00, 0x00, 0x00, STRIP_WIRE_KEY], out_len),
            crt_command("STP", [], out_len),
        ])
        self.brightness = 0
        self.display_on_state = False
        _save_json(DISPLAY_PATH, False)
        print("Display off -- updates are remembered but not drawn until it's turned back on")
        self.publish_state()

    def display_on(self):
        """Pairs with clear_all/display_off: restores brightness and
        re-renders every button's remembered icon or text value (reuses
        the same restore logic connect_device() already uses after a
        reconnect -- this just triggers it on demand instead).

        Only re-renders if the display was actually off. Nothing wiped
        the screen in that case, so the restore is pure redundant work:
        every button and bar re-uploaded, ~350ms of held write lock
        each. Repeated ON commands (an automation re-asserting the
        switch, say) were turning that into seconds of back-to-back
        uploads that starve the keepalive and cost the connection --
        real logs showed four full restores inside two minutes."""
        was_off = not self.display_on_state
        self.display_on_state = True
        _save_json(DISPLAY_PATH, True)
        self.set_brightness(self._last_nonzero_brightness)
        if was_off:
            self._restore_button_displays()
        else:
            print("Display already on -- skipping the re-render of every button")

    def sleep_display(self):
        """EXPERIMENTAL, unconfirmed on real AKP05 hardware -- do not
        wire this into display_off/display_on until it's actually been
        tested. Found in mirajazz's source: a "HAN" command (distinct
        from LIG) that its own Device::sleep()/Device::shutdown() use --
        real signal it's relevant to this device specifically, not just
        some other Mirabox model mirajazz also supports: opendeck-akp05
        (the AKP05-specific project, not the general library) actually
        calls shutdown() somewhere in its own code, which goes through
        this same command. Whether it produces a genuinely different
        result than 0% brightness, and how (or whether) the panel wakes
        back up afterward via a normal command, is unknown -- if it
        doesn't respond to anything after this, a physical unplug/replug
        may be the only way to recover it. Test on real hardware with
        that in mind before relying on it for anything."""
        out_len = self._out_len()
        send_commands(self.device, [
            crt_command("DIS", [], out_len),
            crt_command("LIG", [0x00, 0x00], out_len),
            crt_command("HAN", [], out_len),
        ])

    def set_button_image(self, button: int, jpeg_bytes: bytes):
        # brightness=: upload_image's wake-up sequence includes a LIG
        # (brightness) command, which used to be hard-coded to 50 -- so
        # every text/icon refresh silently dragged the panel back to
        # 50% within seconds of setting anything else. Pass what the
        # light entity currently says instead.
        if not self.display_on_state:
            # Display is off: draw nothing. The caller still records the
            # new value, so display_on's restore shows the latest. (This
            # used to upload anyway, so each clock tick or sensor update
            # lit its own button back up on the "off" panel.)
            return
        started = time.monotonic()
        upload_image(self.device, BUTTON_TO_WIRE_KEY[button], jpeg_bytes, brightness=self.brightness)
        print(f"Uploaded button {button} image ({len(jpeg_bytes)} bytes) in {(time.monotonic() - started) * 1000:.0f}ms")

    def clear_button(self, button: int):
        out_len = self._out_len()
        wire_key = BUTTON_TO_WIRE_KEY[button]
        send_commands(self.device, akp05_device.wake_sequence(out_len, self.brightness) + [
            crt_command("CLE", [0x00, 0x00, 0x00, wire_key], out_len),
            crt_command("STP", [], out_len),
        ])
        # Forget what was here. Home Assistant sets these text entities by
        # clearing then writing, so without this the rewrite of the same
        # value would be skipped as redundant and the button would stay
        # blank -- and a reconnect would restore something explicitly
        # cleared.
        self._on_screen.pop(f"button_{button}", None)
        if self.button_icons.pop(button, None) is not None:
            _save_json(ICONS_PATH, self.button_icons)
        if self.button_texts.pop(button, None) is not None:
            _save_json(TEXTS_PATH, self.button_texts)

    def set_strip(self, img: Image.Image):
        """Uploads the whole 800x112 strip. img is what the strip shows
        as remembered (callers have already saved it to the strip cache);
        any knob gauge that's still up is drawn over its split on the way
        out, and only on the way out. The cache never holds a gauge, so
        one can lapse back to exactly what was underneath it, and a strip
        update landing while one is up (a URL refresh, a bar value) keeps
        the gauge on top instead of knocking it off early."""
        if not self.display_on_state:
            # Same as set_button_image. Callers have already saved the
            # strip canvas / remembered text, so display_on redraws it.
            return
        now = time.monotonic()
        live = [(bar, card) for bar, (card, until) in self._bar_overlays.items() if until > now]
        if live:
            img = img.copy()
            for bar, card in live:
                img.paste(card, ((bar - 1) * STRIP_CHUNK_WIDTH, 0))
        jpeg_bytes = encode_image(img, STRIP_IMAGE_SIZE)
        started = time.monotonic()
        upload_image(self.device, STRIP_WIRE_KEY, jpeg_bytes, brightness=self.brightness)
        print(f"Uploaded strip image ({len(jpeg_bytes)} bytes) in {(time.monotonic() - started) * 1000:.0f}ms")

    def set_strip_chunk(self, chunk: int, patch_img: Image.Image):
        x_offset = (chunk - 11) * STRIP_CHUNK_WIDTH
        canvas = load_strip_canvas()
        canvas.paste(patch_img, (x_offset, 0))
        save_strip_canvas(canvas)
        self.set_strip(canvas)

    def show_bar_gauge(self, bar: int, payload: dict):
        """Shows what a knob is adjusting on the strip split above it --
        icon, label, value and a fill bar (akp05_icons.build_bar_gauge)
        -- for a few seconds after the last turn, then puts back whatever
        the split showed before. The Home Assistant automation that
        handles the turn sends the new value along with it, the same
        "Home Assistant decides, the add-on draws" split as the weather
        strip: the add-on doesn't know what a knob is bound to.

        payload: value (required), min/max (default 0-100), label, icon,
        text (defaults to the value as a percentage of min-max), color
        ("#rrggbb", [r, g, b] or "hue"), seconds (default 3).

        Doesn't draw anything itself. It keeps only the newest card per
        split and queues one job to draw them (_flush_bar_gauges). A
        full strip upload takes ~0.75s and a quick spin sends a command
        per click, so drawing each one would leave the strip seconds
        behind the knob, working through values it's already past."""
        if not 1 <= bar <= STRIP_BAR_COUNT:
            raise ValueError(f"bar must be 1-{STRIP_BAR_COUNT}, got {bar}")
        if "value" not in payload:
            raise ValueError("show_bar_gauge needs a value")
        if not self.display_on_state:
            print("Display is off -- not showing the gauge")
            return
        seconds = float(payload.get("seconds") or GAUGE_DEFAULT_SECONDS)
        seconds = max(GAUGE_MIN_SECONDS, min(GAUGE_MAX_SECONDS, seconds))
        text = payload.get("text")
        # Raises on a bad payload (unknown icon, max <= min, bad colour)
        # before anything is queued.
        card = build_bar_gauge(
            payload["value"],
            min_value=payload.get("min", 0),
            max_value=payload.get("max", 100),
            label=payload.get("label") or "",
            icon=payload.get("icon") or None,
            text=None if text is None or text == "" else str(text),
            color=payload.get("color"),
            size=STRIP_BAR_SIZE,
        )
        self._gauge_pending[bar] = (card, seconds)
        if not self._gauge_flush_scheduled:
            self._gauge_flush_scheduled = True
            self.submit("bar gauge", self._flush_bar_gauges)

    def _flush_bar_gauges(self):
        """Draws the newest waiting card for each split. Queued behind
        the gauge commands that asked for it, so every command that
        arrives before it runs folds into this one upload."""
        self._gauge_flush_scheduled = False
        pending, self._gauge_pending = self._gauge_pending, {}
        if not pending or not self.display_on_state or self.device is None:
            return
        # Up with no deadline for the upload itself...
        self._bar_overlays = {**self._bar_overlays, **{bar: (card, float("inf")) for bar, (card, _) in pending.items()}}
        try:
            self.set_strip(load_strip_canvas())
        finally:
            # ...then timed from when the card is actually showing: the
            # upload is a sizeable bite out of a 3-second gauge. In a
            # finally so a failed upload can't leave one up for good.
            shown = time.monotonic()
            self._bar_overlays = {
                **self._bar_overlays,
                **{bar: (card, shown + seconds) for bar, (card, seconds) in pending.items()},
            }
            for bar, (_, seconds) in pending.items():
                self._restart_gauge_timer(bar, seconds)

    def _restart_gauge_timer(self, bar: int, seconds: float):
        """(Re)arms the bar's take-down. Another turn before it fires
        pushes it back, so the gauge stays up while the knob is moving.
        The timer only queues a job: the repaint is a device write, and
        those all happen on the worker thread."""
        old = self._gauge_timers.pop(bar, None)
        if old is not None:
            old.cancel()
        timer = threading.Timer(seconds, self.submit, args=("bar gauge timeout", self._expire_bar_gauges))
        timer.daemon = True
        self._gauge_timers[bar] = timer
        timer.start()

    def _expire_bar_gauges(self):
        """Takes down every gauge whose time is up by repainting the
        strip from its cache, i.e. exactly what was there before. A
        timer that fired just before its bar was turned again finds that
        bar's deadline pushed back and leaves it up."""
        now = time.monotonic()
        live = {bar: overlay for bar, overlay in self._bar_overlays.items() if overlay[1] > now}
        if len(live) == len(self._bar_overlays):
            return
        self._bar_overlays = live
        if self.device is None:
            return  # mid-reconnect: its restore repaints from the cache anyway
        self.set_strip(load_strip_canvas())

    def _drop_bar_gauges(self):
        """Display off wipes the strip, so any gauge goes with it; they
        aren't remembered for display_on like everything else."""
        for timer in self._gauge_timers.values():
            timer.cancel()
        self._gauge_timers = {}
        self._gauge_pending = {}
        self._bar_overlays = {}

    def set_strip_text(self, text: str):
        """Renders text across the whole strip (build_text at
        STRIP_IMAGE_SIZE -- Inter, auto-shrunk to fit the width) and
        remembers it for restore-after-reconnect, same as a button's
        text. Empty text clears the strip to black and forgets."""
        if text:
            img = build_text(text, size=STRIP_IMAGE_SIZE)
        else:
            img = Image.new("RGB", STRIP_IMAGE_SIZE, (0, 0, 0))
        # Either way this takes the strip over -- even an empty set means
        # "blank it", which URL mode would repaint over seconds later.
        self.forget_strip_url()
        self.forget_strip_weather()
        save_strip_canvas(img)
        self.set_strip(img)
        self.strip_text = text
        _save_json(STRIP_TEXT_PATH, text)

    def forget_strip_text(self):
        """Called when a raw image lands on the strip (set_strip/
        set_strip_chunk cmd actions) -- mirrors how a button's set_icon
        forgets its text: whatever was written last is the one thing
        remembered/restored, never both."""
        if self.strip_text:
            self.strip_text = ""
            _save_json(STRIP_TEXT_PATH, "")
            self.client.publish(STRIP_TEXT_STATE_TOPIC, "", retain=True)

    def forget_strip_url(self):
        """Same idea for URL mode -- stops the poller repainting over
        whatever just replaced it."""
        if self.strip_url:
            self.strip_url = ""
            _save_json(STRIP_URL_PATH, "")
            self.client.publish(STRIP_URL_STATE_TOPIC, "", retain=True)

    def set_strip_url(self, url: str):
        """Enters (or leaves, on empty) URL mode: the poller re-fetches
        the image every STRIP_REFRESH_SECONDS and paints it. The first
        fetch happens immediately (the poller is woken rather than
        waiting out its current sleep). An unreachable URL doesn't
        raise here -- the poller logs each failed fetch and keeps
        retrying on the same schedule, so a Puppet add-on restart heals
        on its own."""
        self.strip_url = url
        _save_json(STRIP_URL_PATH, url)
        if url:
            self.forget_strip_text()
            self.forget_strip_weather()
            self._strip_url_wake.set()

    def set_strip_weather(self, slots: list):
        """The weather timeline across the whole strip -- "Now" plus the
        next few hours, one column each (akp05_icons.build_weather_strip).
        Pushed by a Home Assistant automation via akp05/cmd's
        set_strip_weather action, already formatted (labels like "3pm"),
        since HA knows the local time zone and this container may not.

        Same one-mode-at-a-time rule as strip text/URL: takes the strip
        over, is remembered across reconnects/restarts, and is forgotten
        when anything else is written to the strip. An empty list clears
        the strip and leaves weather mode. An identical repeat is skipped:
        a full strip upload is ~20 packets."""
        if not slots:
            self.forget_strip_weather()
            img = Image.new("RGB", STRIP_IMAGE_SIZE, (0, 0, 0))
            save_strip_canvas(img)
            self.set_strip(img)
            return
        signature = ("weather", json.dumps(slots, sort_keys=True))
        if self._on_screen.get("strip") == signature:
            return
        img = build_weather_strip(slots)  # raises on a malformed payload, before anything changes
        self.forget_strip_text()
        self.forget_strip_url()
        self._forget_bars()
        save_strip_canvas(img)
        self.set_strip(img)
        self._on_screen["strip"] = signature
        self.strip_weather = slots
        _save_json(STRIP_WEATHER_PATH, slots)

    def forget_strip_weather(self):
        """Same idea as forget_strip_text/forget_strip_url for weather
        mode: whatever was written to the strip last is the one thing
        remembered and restored."""
        self._on_screen.pop("strip", None)
        if self.strip_weather:
            self.strip_weather = []
            _save_json(STRIP_WEATHER_PATH, [])

    def _forget_bars(self):
        """The weather timeline covers all four Bar splits, so it forgets
        them too. Otherwise a restore -- which paints remembered bars
        first, and a bar write forgets every whole-strip mode -- would
        put the old bars back and drop the weather."""
        for bar in list(self.bar_icons):
            self.client.publish(_bar_icon_state_topic(bar), "", retain=True)
        for bar in list(self.bar_texts):
            self.client.publish(_bar_text_state_topic(bar), "", retain=True)
        if self.bar_icons:
            self.bar_icons = {}
            _save_json(BAR_ICONS_PATH, {})
        if self.bar_texts:
            self.bar_texts = {}
            _save_json(BAR_TEXTS_PATH, {})
        for key in [k for k in self._on_screen if k.startswith("bar_")]:
            del self._on_screen[key]

    def _strip_url_loop(self):
        while True:
            woken = self._strip_url_wake.wait(timeout=STRIP_REFRESH_SECONDS)
            self._strip_url_wake.clear()
            url = self.strip_url
            # Display off: don't even fetch -- nothing would be drawn, and
            # display_on's restore wakes this loop for an immediate paint.
            if not url or self.device is None or not self.display_on_state:
                continue
            try:
                resp = requests.get(url, timeout=30)
                resp.raise_for_status()
                img = Image.open(BytesIO(resp.content)).convert("RGB").resize(STRIP_IMAGE_SIZE, Image.LANCZOS)
            except Exception as exc:  # noqa: BLE001 - a dead URL shouldn't kill the poller
                print(f"Strip URL fetch failed ({url}): {exc}")
                continue
            # Re-check: text/raw-image may have taken over during the
            # fetch (which can take seconds against a cold Puppet) --
            # don't paint a stale card over what the user just set.
            if self.strip_url != url:
                continue
            try:
                save_strip_canvas(img)
                self.set_strip(img)
            except Exception as exc:  # noqa: BLE001 - e.g. device mid-reconnect
                print(f"Strip URL paint failed: {exc}")

    def _already_showing(self, key: str, signature: tuple) -> bool:
        """True if the panel already shows exactly this, so the upload
        can be skipped. State is part of the signature, so an on/off
        recolour of the same icon still goes through."""
        if self._on_screen.get(key) != signature:
            return False
        print(f"{key} already shows {signature[1]!r} -- skipping a redundant upload")
        return True

    def set_icon(self, button: int, icon: str, state: str | None):
        if self._already_showing(f"button_{button}", ("icon", icon, state)):
            return
        is_on = {"on": True, "off": False}.get(state)
        img = build_icon(icon, is_on)  # raises KeyError for an unrecognized name -- caller decides how to handle
        self.set_button_image(button, encode_image(img, img.size))
        self._on_screen[f"button_{button}"] = ("icon", icon, state)
        self.button_icons[button] = icon
        _save_json(ICONS_PATH, self.button_icons)
        if self.button_texts.pop(button, None) is not None:
            _save_json(TEXTS_PATH, self.button_texts)

    def set_text(self, button: int, text: str):
        if self._already_showing(f"button_{button}", ("text", text, None)):
            return
        img = build_text(text)
        self.set_button_image(button, encode_image(img, img.size))
        self._on_screen[f"button_{button}"] = ("text", text, None)
        self.button_texts[button] = text
        _save_json(TEXTS_PATH, self.button_texts)
        if self.button_icons.pop(button, None) is not None:
            _save_json(ICONS_PATH, self.button_icons)

    def set_bar_icon(self, bar: int, icon: str, state: str | None):
        """Same idea as set_icon, for one of the strip's four splits --
        renders into that split's slice of the strip cache via
        set_strip_chunk (bar 1-4 maps onto the CLI's chunk 11-14
        numbering) and re-uploads the whole strip. Takes over the strip
        from whole-strip text/URL mode, same as a raw set_strip_chunk."""
        if self._already_showing(f"bar_{bar}", ("icon", icon, state)):
            return
        is_on = {"on": True, "off": False}.get(state)
        img = build_icon(icon, is_on, size=STRIP_BAR_SIZE)  # raises KeyError for an unrecognized name
        self.set_strip_chunk(bar + 10, img)
        self._on_screen[f"bar_{bar}"] = ("icon", icon, state)
        self.forget_strip_text()
        self.forget_strip_url()
        self.forget_strip_weather()
        self.bar_icons[bar] = icon
        _save_json(BAR_ICONS_PATH, self.bar_icons)
        if self.bar_texts.pop(bar, None) is not None:
            _save_json(BAR_TEXTS_PATH, self.bar_texts)

    def set_bar_text(self, bar: int, text: str):
        if self._already_showing(f"bar_{bar}", ("text", text, None)):
            return
        img = build_text(text, size=STRIP_BAR_SIZE)
        self.set_strip_chunk(bar + 10, img)
        self._on_screen[f"bar_{bar}"] = ("text", text, None)
        self.forget_strip_text()
        self.forget_strip_url()
        self.forget_strip_weather()
        self.bar_texts[bar] = text
        _save_json(BAR_TEXTS_PATH, self.bar_texts)
        if self.bar_icons.pop(bar, None) is not None:
            _save_json(BAR_ICONS_PATH, self.bar_icons)

    def clear_bar(self, bar: int):
        self._on_screen.pop(f"bar_{bar}", None)
        self.set_strip_chunk(bar + 10, Image.new("RGB", STRIP_BAR_SIZE, (0, 0, 0)))
        self.forget_strip_text()
        self.forget_strip_url()
        self.forget_strip_weather()
        if self.bar_icons.pop(bar, None) is not None:
            _save_json(BAR_ICONS_PATH, self.bar_icons)
        if self.bar_texts.pop(bar, None) is not None:
            _save_json(BAR_TEXTS_PATH, self.bar_texts)

    @staticmethod
    def _classify(key: int, state: int):
        """Returns (object_id, event_type) matching _event_entities()."""
        if key in BUTTON_KEYS:
            return f"button_{key}", ("pressed" if state == 1 else "released")
        if key in ENCODER_PRESS_KEYS:
            return f"encoder_{ENCODER_PRESS_KEYS[key]}_button", ("pressed" if state == 1 else "released")
        if key in ENCODER_TWIST_KEYS:
            enc_id, direction = ENCODER_TWIST_KEYS[key]
            return f"encoder_{enc_id}", direction
        return None, None

    def _on_report(self, data):
        if len(data) <= STATE_IDX:
            return
        key, state = data[KEY_IDX], data[STATE_IDX]
        if key == 0:
            return
        object_id, event_type = self._classify(key, state)
        if object_id:
            # Neither retained -- a stateless press shouldn't replay
            # itself to every future subscriber/on every HA restart.
            self.client.publish(_event_topic(object_id), json.dumps({"event_type": event_type}))
            self.client.publish(TRIGGER_EVENT_TOPIC, f"{event_type}:{object_id}")


bridge_holder: dict = {}


def _decode_image(image_b64: str) -> Image.Image:
    return Image.open(BytesIO(base64.b64decode(image_b64))).convert("RGB")


def _handle_cmd(bridge: Bridge, payload: dict):
    action = payload.get("action")
    print(f"cmd: {action} {({k: v for k, v in payload.items() if k not in ('action', 'image_b64')})}")
    if action == "set_brightness":
        bridge.set_brightness(payload["value"])
    elif action in ("clear_all", "display_off"):
        bridge.clear_all()
    elif action == "display_on":
        bridge.display_on()
    elif action == "experimental_sleep":
        bridge.sleep_display()
    elif action == "clear_button":
        bridge.clear_button(int(payload["button"]))
    elif action == "set_icon":
        bridge.set_icon(int(payload["button"]), payload["icon"], payload.get("state"))
    elif action == "set_text":
        bridge.set_text(int(payload["button"]), payload["text"])
    elif action == "set_bar_icon":
        bridge.set_bar_icon(int(payload["bar"]), payload["icon"], payload.get("state"))
    elif action == "set_bar_text":
        bridge.set_bar_text(int(payload["bar"]), payload["text"])
    elif action == "clear_bar":
        bridge.clear_bar(int(payload["bar"]))
    elif action == "set_image":
        img = _decode_image(payload["image_b64"])
        bridge.set_button_image(int(payload["button"]), encode_image(img, BUTTON_IMAGE_SIZE))
    elif action == "set_strip":
        if payload.get("clear"):
            img = Image.new("RGB", STRIP_IMAGE_SIZE, (0, 0, 0))
        else:
            img = _decode_image(payload["image_b64"]).resize(STRIP_IMAGE_SIZE, Image.LANCZOS)
        save_strip_canvas(img)
        bridge.set_strip(img)
        bridge.forget_strip_text()
        bridge.forget_strip_url()
        bridge.forget_strip_weather()
    elif action == "set_strip_chunk":
        chunk = int(payload["chunk"])
        size = (STRIP_CHUNK_WIDTH, STRIP_IMAGE_SIZE[1])
        if payload.get("clear"):
            patch = Image.new("RGB", size, (0, 0, 0))
        else:
            patch = _decode_image(payload["image_b64"]).resize(size, Image.LANCZOS)
        bridge.set_strip_chunk(chunk, patch)
        bridge.forget_strip_text()
        bridge.forget_strip_url()
        bridge.forget_strip_weather()
    elif action == "set_strip_text":
        bridge.set_strip_text(payload["text"])
        bridge.client.publish(STRIP_TEXT_STATE_TOPIC, payload["text"], retain=True)
    elif action == "set_strip_weather":
        bridge.set_strip_weather(payload["slots"])
    elif action == "show_bar_gauge":
        bridge.show_bar_gauge(int(payload["bar"]), payload)
    elif action == "set_strip_url":
        bridge.set_strip_url(payload["url"])
        bridge.client.publish(STRIP_URL_STATE_TOPIC, payload["url"], retain=True)
    else:
        print(f"Unknown akp05/cmd action: {action!r}")


def on_connect(client, userdata, flags, reason_code, properties=None):
    if getattr(reason_code, "is_failure", bool(reason_code)):
        print(
            f"MQTT connection rejected: {reason_code}. If this says "
            "unauthorized/not authorised, mqtt_username/mqtt_password "
            "are empty or wrong -- set them in this add-on's "
            "Configuration tab (see the README's Troubleshooting "
            "section for how to create an MQTT login)."
        )
        return
    print(f"Connected to MQTT broker (host={MQTT_HOST}, user={MQTT_USERNAME or '(none)'})")
    client.subscribe(CMD_TOPIC)
    for topic in ICON_SET_TOPICS:
        client.subscribe(topic)
    for topic in TEXT_SET_TOPICS:
        client.subscribe(topic)
    for topic in BAR_ICON_SET_TOPICS:
        client.subscribe(topic)
    for topic in BAR_TEXT_SET_TOPICS:
        client.subscribe(topic)
    client.subscribe(STRIP_TEXT_SET_TOPIC)
    client.subscribe(STRIP_URL_SET_TOPIC)
    client.subscribe(DISPLAY_SET_TOPIC)
    for topic in _stale_retained_topics():
        client.publish(topic, "", retain=True)
    publish_discovery(client)
    bridge = bridge_holder.get("bridge")
    # MQTT comes up before the device is found (see main) -- only claim
    # "online" once the AKP05 is actually open, so its entities show
    # unavailable rather than silently stale while it's missing.
    device_ready = bridge is not None and bridge.device is not None
    client.publish(STATUS_TOPIC, "online" if device_ready else "offline", retain=True)
    if device_ready:
        bridge.publish_state()


class _TimestampedOutput:
    """Prefixes every line printed to stdout with a wall-clock time.

    Wrapping the stream instead of changing call sites means lines from
    akp05_device get stamped too -- it's shared with the CLI scripts,
    which shouldn't grow timestamps -- and nothing has to remember to
    use a logger. Without these, working out when the panel stopped
    meant counting entries off whatever clock the user happened to have
    rendered on a button."""

    def __init__(self, stream):
        self._stream = stream
        self._line_start = True

    def write(self, text: str) -> int:
        if not text:
            return 0
        stamp = time.strftime("%H:%M:%S ")
        out = []
        for piece in text.splitlines(keepends=True):
            if self._line_start:
                out.append(stamp)
            out.append(piece)
            self._line_start = piece.endswith("\n")
        self._stream.write("".join(out))
        return len(text)

    def flush(self):
        self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)


class _Msg:
    """Just enough of paho's message object for _dispatch's body, which
    was written against it and is otherwise left alone."""

    __slots__ = ("topic", "payload")

    def __init__(self, topic: str, payload: bytes):
        self.topic = topic
        self.payload = payload


def on_message(client, userdata, msg):
    """Hands the message to the bridge's worker thread and returns
    immediately. This used to do the whole job inline, which meant every
    device write happened on paho's network thread -- so one write stuck
    on an unresponsive panel froze that thread for good and no later
    message was even read, while button presses (HID read thread, and
    paho publishes from the calling thread) kept working. Icons, text and
    the fontless display switch all dying together while buttons carry on
    is exactly what that looks like from Home Assistant."""
    bridge = bridge_holder["bridge"]
    # Copy what we need now: msg isn't ours to keep once this returns.
    topic, payload = msg.topic, bytes(msg.payload)
    bridge.submit(topic, lambda: _dispatch(client, bridge, topic, payload))


def _dispatch(client, bridge, topic: str, payload: bytes):
    """The actual work, on the bridge's worker thread. Body is unchanged
    from when this ran inline in on_message."""
    if bridge.device is None:
        print(f"Device not connected -- ignoring message on {topic}")
        return
    msg = _Msg(topic, payload)
    try:
        if msg.topic == CMD_TOPIC:
            _handle_cmd(bridge, json.loads(msg.payload.decode()))
        elif msg.topic == DISPLAY_SET_TOPIC:
            # The Display switch -- same code paths as akp05/cmd's
            # display_off/display_on, just reached by a toggle instead
            # of a JSON payload. State is echoed via publish_state().
            payload = msg.payload.decode().strip().upper()
            if payload == DISPLAY_OFF_PAYLOAD:
                bridge.clear_all()
            elif payload == DISPLAY_ON_PAYLOAD:
                bridge.display_on()
            else:
                print(f"Unknown {DISPLAY_SET_TOPIC} payload: {payload!r}")
        elif msg.topic in ICON_SET_TOPICS:
            button = ICON_SET_TOPICS[msg.topic]
            icon = msg.payload.decode().strip()
            print(f"Button {button} icon <- {icon!r}")
            if icon:
                bridge.set_icon(button, icon, None)
            else:
                bridge.clear_button(button)
            # Only echoed back on success -- an unrecognized MDI name
            # raises inside set_icon (caught below), so the text field
            # simply won't update to a name that didn't actually render,
            # which is the only feedback an MQTT text entity can give.
            client.publish(_icon_state_topic(button), icon, retain=True)
        elif msg.topic in TEXT_SET_TOPICS:
            button = TEXT_SET_TOPICS[msg.topic]
            text = msg.payload.decode().strip()
            print(f"Button {button} text <- {text!r}")
            if text:
                bridge.set_text(button, text)
            else:
                bridge.clear_button(button)
            client.publish(_text_state_topic(button), text, retain=True)
        elif msg.topic in BAR_ICON_SET_TOPICS:
            bar = BAR_ICON_SET_TOPICS[msg.topic]
            icon = msg.payload.decode().strip()
            print(f"Bar {bar} icon <- {icon!r}")
            if icon:
                bridge.set_bar_icon(bar, icon, None)
            else:
                bridge.clear_bar(bar)
            # Only echoed back on success, same reasoning as button icons.
            client.publish(_bar_icon_state_topic(bar), icon, retain=True)
        elif msg.topic in BAR_TEXT_SET_TOPICS:
            bar = BAR_TEXT_SET_TOPICS[msg.topic]
            text = msg.payload.decode().strip()
            print(f"Bar {bar} text <- {text!r}")
            if text:
                bridge.set_bar_text(bar, text)
            else:
                bridge.clear_bar(bar)
            client.publish(_bar_text_state_topic(bar), text, retain=True)
        elif msg.topic == STRIP_TEXT_SET_TOPIC:
            text = msg.payload.decode().strip()
            print(f"Strip text <- {text!r}")
            bridge.set_strip_text(text)
            client.publish(STRIP_TEXT_STATE_TOPIC, text, retain=True)
        elif msg.topic == STRIP_URL_SET_TOPIC:
            url = msg.payload.decode().strip()
            print(f"Strip URL <- {url!r}")
            bridge.set_strip_url(url)
            client.publish(STRIP_URL_STATE_TOPIC, url, retain=True)
    except Exception as exc:  # noqa: BLE001 - a bad command shouldn't kill the bridge
        print(f"Error handling message on {msg.topic}: {exc}")


DEVICE_RETRY_DELAY = 5  # seconds


def _connect_device_with_retry(bridge: Bridge):
    """akp05_device.open_device() calls sys.exit(1) if the hidraw node
    isn't found yet -- fine for a one-shot CLI script, but for this
    long-running add-on that previously meant the *entire* process
    (MQTT client and everything) died and had to be restarted by
    Supervisor on every transient miss, e.g. the USB device not having
    finished re-enumerating yet right after a restart. Retry in-process
    instead of crash-looping the whole container over it."""
    attempts = 0
    while True:
        try:
            bridge.connect_device()
            bridge.client.publish(STATUS_TOPIC, "online", retain=True)
            return
        except SystemExit:
            print(f"Device not found yet, retrying in {DEVICE_RETRY_DELAY}s...")
        except Exception as exc:  # noqa: BLE001 - e.g. a permission error on the hidraw node
            print(f"Opening the device failed ({exc!r}), retrying in {DEVICE_RETRY_DELAY}s...")
        attempts += 1
        if attempts == 12:
            # Seen on real hardware: plugged in, visible on the host,
            # yet never found here until the device itself was
            # power-cycled. Say so once rather than scrolling forever.
            print(
                "Still no device after a minute. If the AKP05 is plugged into this "
                "host, unplug it, wait 5 seconds, plug it back in, then restart "
                "this add-on -- that has fixed exactly this before."
            )
        time.sleep(DEVICE_RETRY_DELAY)


def main():
    sys.stdout = _TimestampedOutput(sys.stdout)
    print(f"AKP05 Bridge {addon_version()} starting")
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=DEVICE_ID)
    if MQTT_USERNAME:
        client.username_pw_set(MQTT_USERNAME, MQTT_PASSWORD)
    client.will_set(STATUS_TOPIC, "offline", retain=True)
    client.on_connect = on_connect
    client.on_message = on_message

    bridge = Bridge(client)
    bridge_holder["bridge"] = bridge
    # Device search runs off the main thread so MQTT comes up first:
    # while the AKP05 is missing, akp05/status reads "offline" and its
    # entities show unavailable in HA. Previously this blocked here
    # before ever touching MQTT, so a missing device left whatever
    # retained "online" the last run had published sitting there, and
    # HA looked healthy while nothing actually worked.
    threading.Thread(target=_connect_device_with_retry, args=(bridge,), daemon=True).start()

    # connect_async + loop_forever(retry_first_connection=True) instead
    # of a plain connect(): the mqtt:need service dependency should mean
    # Mosquitto is already up, but this survives it winning the startup
    # race anyway instead of crash-looping.
    client.connect_async(MQTT_HOST, MQTT_PORT)
    client.loop_forever(retry_first_connection=True)


if __name__ == "__main__":
    main()
