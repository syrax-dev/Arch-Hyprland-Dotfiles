"""Apply the active Island desktop palette to KDE / Kirigami apps via kdeglobals."""

from configparser import RawConfigParser
from io import StringIO
from pathlib import Path
import os


def _rgb_csv(hex_color):
    value = hex_color.lstrip("#")
    return ",".join(str(int(value[i:i + 2], 16)) for i in (0, 2, 4))


def _color_set(palette, bg_normal, bg_alt, fg_normal="text", fg_inactive="sub"):
    return {
        "BackgroundNormal": _rgb_csv(palette[bg_normal]),
        "BackgroundAlternate": _rgb_csv(palette[bg_alt]),
        "ForegroundNormal": _rgb_csv(palette[fg_normal]),
        "ForegroundInactive": _rgb_csv(palette[fg_inactive]),
        "ForegroundActive": _rgb_csv(palette["mauve"]),
        "ForegroundLink": _rgb_csv(palette["blue"]),
        "ForegroundVisited": _rgb_csv(palette["lavender"]),
        "ForegroundPositive": _rgb_csv(palette["green"]),
        "ForegroundNeutral": _rgb_csv(palette["peach"]),
        "ForegroundNegative": _rgb_csv(palette["red"]),
        "DecorationFocus": _rgb_csv(palette["mauve"]),
        "DecorationHover": _rgb_csv(palette["lavender"]),
    }


def _selection_set(palette):
    crust = _rgb_csv(palette["crust"])
    return {
        "BackgroundNormal": _rgb_csv(palette["mauve"]),
        "BackgroundAlternate": _rgb_csv(palette["lavender"]),
        "ForegroundNormal": crust,
        "ForegroundInactive": crust,
        "ForegroundActive": crust,
        "ForegroundLink": crust,
        "ForegroundVisited": crust,
        "ForegroundPositive": crust,
        "ForegroundNeutral": crust,
        "ForegroundNegative": crust,
        "DecorationFocus": _rgb_csv(palette["mauve"]),
        "DecorationHover": _rgb_csv(palette["lavender"]),
    }


def _icon_theme_name(palette):
    icons_dir = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local/share")) / "icons"
    tinted = f"WhiteSur-Dark-{palette['mauve'].lower()}"
    if (icons_dir / tinted).is_dir():
        return tinted
    if (icons_dir / "WhiteSur-dark").is_dir():
        return "WhiteSur-dark"
    return "breeze-dark"


def build_kdeglobals(existing_text, palette, theme_name="Syrax"):
    """Merge the Island palette into an existing kdeglobals INI document."""
    parser = RawConfigParser()
    parser.optionxform = str
    if existing_text:
        parser.read_string(existing_text)

    scheme_id = "Island" + "".join(ch for ch in theme_name if ch.isalnum())
    header_colors = _color_set(palette, "mantle", "base")

    updates = {
        "ColorEffects:Disabled": {
            "Color": "56,56,56",
            "ColorAmount": "0",
            "ColorEffect": "0",
            "ContrastAmount": "0.65",
            "ContrastEffect": "1",
            "IntensityAmount": "0.1",
            "IntensityEffect": "2",
        },
        "ColorEffects:Inactive": {
            "ChangeSelectionColor": "true",
            "Color": _rgb_csv(palette["surface1"]),
            "ColorAmount": "0.025",
            "ColorEffect": "2",
            "ContrastAmount": "0.1",
            "ContrastEffect": "2",
            "Enable": "false",
            "IntensityAmount": "0",
            "IntensityEffect": "0",
        },
        "Colors:Button": _color_set(palette, "surface1", "mantle"),
        "Colors:Complementary": _color_set(palette, "crust", "mantle"),
        "Colors:Header": header_colors,
        "Colors:Header][Inactive": header_colors,
        "Colors:Selection": _selection_set(palette),
        "Colors:Tooltip": _color_set(palette, "crust", "mantle"),
        "Colors:View": _color_set(palette, "mantle", "crust"),
        "Colors:Window": _color_set(palette, "base", "mantle"),
        "General": {
            "ColorScheme": scheme_id,
            "Name": f"Island {theme_name}",
            "fixed": "JetBrainsMono Nerd Font Propo,10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1",
            "font": "Adwaita Sans,11,-1,5,400,0,0,0,0,0,0,0,0,0,0,1",
            "menuFont": "Adwaita Sans,11,-1,5,400,0,0,0,0,0,0,0,0,0,0,1",
            "smallestReadableFont": "Adwaita Sans,9,-1,5,400,0,0,0,0,0,0,0,0,0,0,1",
            "toolBarFont": "Adwaita Sans,10,-1,5,400,0,0,0,0,0,0,0,0,0,0,1",
        },
        "Icons": {
            "Theme": _icon_theme_name(palette),
        },
        "KDE": {
            "contrast": "4",
            "widgetStyle": "Fusion",
        },
    }

    for section, values in updates.items():
        if not parser.has_section(section):
            parser.add_section(section)
        for key, value in values.items():
            parser.set(section, key, value)

    buffer = StringIO()
    parser.write(buffer, space_around_delimiters=False)
    return buffer.getvalue()


def sync_kde_palette(config_dir, palette, theme_name="Syrax", write_file=None):
    """Write ~/.config/kdeglobals matching the active Island palette."""
    target = Path(config_dir) / "kdeglobals"
    try:
        existing = target.read_text(encoding="utf-8") if target.is_file() else ""
        updated = build_kdeglobals(existing, palette, theme_name=theme_name)
        if not target.is_file() or existing != updated:
            if write_file is not None:
                write_file(target, updated)
            else:
                target.write_text(updated, encoding="utf-8")
    except OSError as error:
        return [f"{target}: {error}"]
    return []
