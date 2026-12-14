"""Apply the active Island desktop palette to Discord via Vencord QuickCSS."""

import json
from pathlib import Path
import re

BEGIN = "/* BEGIN Island palette */"
END = "/* END Island palette */"
MANAGED = re.compile(r"(?m)^" + re.escape(BEGIN) + r"\n.*?^" + re.escape(END) + r"\n?", re.S)
CATPPUCCIN_IMPORT = '@import url("vencord:///themes/IslandBase.theme.css");'
REMOTE_CATPPUCCIN_IMPORT = '@import url("https://catppuccin.github.io/discord/dist/catppuccin-mocha.theme.css");'


def _rgb(hex_color):
    h = hex_color.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def _hex(rgb):
    return "#{:02x}{:02x}{:02x}".format(*(max(0, min(255, round(c))) for c in rgb))


def _blend(first, second, ratio=0.5):
    a, b = _rgb(first), _rgb(second)
    return _hex(tuple(a[i] * (1.0 - ratio) + b[i] * ratio for i in range(3)))


def _rgba(hex_color, alpha):
    r, g, b = _rgb(hex_color)
    return f"rgba({r}, {g}, {b}, {alpha:.2f})"


def _write_in_place(path, contents):
    """Overwrite existing file in place to preserve inode for Vencord file watchers."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file():
        with path.open("r+", encoding="utf-8") as handle:
            handle.seek(0)
            handle.write(contents)
            handle.flush()
            handle.truncate()
    else:
        path.write_text(contents, encoding="utf-8")


def build_discord_css(palette, theme_name="Syrax"):
    """Render Discord visual-refresh CSS variables and overrides for an Island palette."""
    base = "#" + palette["base"]
    mantle = "#" + palette["mantle"]
    crust = "#" + palette["crust"]
    text = "#" + palette["text"]
    sub = "#" + palette["sub"]
    mauve = "#" + palette["mauve"]
    lavender = "#" + palette["lavender"]
    blue = "#" + palette["blue"]
    green = "#" + palette["green"]
    red = "#" + palette["red"]
    peach = "#" + palette["peach"]
    teal = "#" + palette["teal"]
    pink = "#" + palette["pink"]
    surface1 = "#" + palette["surface1"]

    low = _blend(mantle, base, 0.45)
    higher = _blend(base, surface1, 0.45)
    highest = surface1
    hover_accent = _blend(mauve, text, 0.14)
    active_accent = _blend(mauve, crust, 0.16)
    danger_hover = _blend(red, crust, 0.12)
    danger_active = _blend(red, crust, 0.22)
    pos_hover = _blend(green, crust, 0.12)
    pos_active = _blend(green, crust, 0.22)
    sec_hover = _blend(surface1, base, 0.25)
    sec_active = _blend(surface1, base, 0.40)

    brand_steps = {
        360: _blend(mauve, text, 0.72),
        400: _blend(mauve, text, 0.54),
        430: _blend(mauve, text, 0.36),
        460: _blend(mauve, text, 0.18),
        500: mauve,
        530: _blend(mauve, crust, 0.10),
        560: _blend(mauve, crust, 0.20),
        600: _blend(mauve, crust, 0.30),
        630: _blend(mauve, crust, 0.40),
        660: _blend(mauve, crust, 0.50),
        700: _blend(mauve, crust, 0.60),
        730: _blend(mauve, crust, 0.68),
        760: _blend(mauve, crust, 0.75),
        800: _blend(mauve, crust, 0.82),
        830: _blend(mauve, crust, 0.87),
        860: _blend(mauve, crust, 0.91),
        900: _blend(mauve, crust, 0.94),
    }

    lines = [
        BEGIN,
        f"/* Theme: {theme_name} (Managed by Island desktop theme settings) */",
        ":root, .theme-dark, .visual-refresh.theme-dark, .visual-refresh .theme-dark {",
    ]
    for step, color in brand_steps.items():
        imp = " !important" if step == 500 else ""
        lines.append(f"  --brand-{step}: {color}{imp};")
    for pct in range(5, 100, 5):
        lines.append(f"  --brand-{pct:02d}a: {_rgba(mauve, pct / 100.0)};")

    vars_map = {
        "--__header-bar-background": f"{mantle} !important",
        "--app-frame-background": f"{crust} !important",
        "--bg-base-primary": f"{base} !important",
        "--bg-base-secondary": f"{mantle} !important",
        "--bg-base-tertiary": f"{crust} !important",
        "--background-primary": f"{base} !important",
        "--background-secondary": f"{mantle} !important",
        "--background-tertiary": f"{crust} !important",
        "--background-base-lowest": f"{crust} !important",
        "--background-base-lower": f"{mantle} !important",
        "--background-base-low": f"{low} !important",
        "--background-surface-high": f"{base} !important",
        "--background-surface-higher": f"{higher} !important",
        "--background-surface-highest": f"{highest} !important",
        "--background-secondary-alt": f"{low} !important",
        "--background-accent": f"{surface1} !important",
        "--bg-surface-raised": mantle,
        "--background-gradient-highest": low,
        "--home-background": base,
        "--chat-background": base,
        "--chat-background-default": base,
        "--chat-border": crust,
        "--chat-text-muted": sub,
        "--custom-channel-members-bg": mantle,
        "--custom-status-bubble-background": f"{crust} !important",
        "--custom-status-bubble-background-color": f"{mantle} !important",
        "--card-background-default": f"{highest} !important",
        "--modal-background": f"{base} !important",
        "--modal-footer-background": base,
        "--background-code": base,
        "--channeltextarea-background": mantle,
        "--input-background-default": crust,
        "--input-text-default": text,
        "--input-placeholder-text-default": sub,
        "--input-border-default": surface1,
        "--border-muted": highest,
        "--border-strong": mantle,
        "--border-normal": crust,
        "--border-subtle": f"{base} !important",
        "--background-mod-muted": _rgba(surface1, 0.14),
        "--background-mod-normal": _rgba(surface1, 0.24),
        "--background-mod-subtle": f"{_rgba(surface1, 0.34)} !important",
        "--background-mod-strong": f"{_rgba(surface1, 0.55)} !important",
        "--text-default": text,
        "--text-strong": f"{text} !important",
        "--text-subtle": sub,
        "--text-muted": f"{sub} !important",
        "--text-link": f"{mauve} !important",
        "--text-brand": mauve,
        "--text-feedback-positive": green,
        "--text-feedback-critical": red,
        "--text-feedback-warning": peach,
        "--text-feedback-info": blue,
        "--channels-default": f"{sub} !important",
        "--channel-icon": f"{sub} !important",
        "--channel-text-area-placeholder": _rgba(text, 0.5),
        "--interactive-icon-default": f"{text} !important",
        "--interactive-icon-hover": text,
        "--interactive-icon-active": text,
        "--interactive-text-default": f"{text} !important",
        "--interactive-text-hover": text,
        "--interactive-text-active": text,
        "--interactive-muted": surface1,
        "--interactive-background-hover": _rgba(mauve, 0.14),
        "--interactive-background-selected": _rgba(mauve, 0.22),
        "--interactive-background-active": _rgba(mauve, 0.28),
        "--icon-muted": f"{sub} !important",
        "--icon-voice-muted": red,
        "--icon-default": text,
        "--icon-strong": text,
        "--icon-subtle": sub,
        "--logo-primary": text,
        "--white": text,
        "--white-500": text,
        "--black-500": crust,
        "--plum-23": base,
        "--primary-100": sub,
        "--primary-200": sub,
        "--primary-300": sub,
        "--primary-400": sub,
        "--primary-630": highest,
        "--primary-700": surface1,
        "--primary-800": crust,
        "--checkbox-icon-active": crust,
        "--checkbox-border-default": surface1,
        "--radio-thumb-background-active": crust,
        "--control-brand-foreground": mauve,
        "--control-brand-foreground-new": mauve,
        "--blurple-50": mauve,
        "--blurple-60": active_accent,
        "--__adaptive-focus-ring-color": mauve,
        "--mention-foreground": mauve,
        "--mention-background": _rgba(mauve, 0.22),
        "--message-reacted-background-default": f"{_rgba(mauve, 0.24)} !important",
        "--message-reacted-text-default": mauve,
        "--message-mentioned-background-default": _rgba(peach, 0.12),
        "--message-mentioned-background-hover": _rgba(peach, 0.08),
        "--message-background-hover": f"{_rgba(crust, 0.35)} !important",
        "--message-highlight-background-default": _rgba(mauve, 0.10),
        "--message-highlight-background-hover": _rgba(mauve, 0.08),
        "--control-primary-background-default": mauve,
        "--control-primary-background-hover": hover_accent,
        "--control-primary-background-active": active_accent,
        "--control-secondary-background-default": f"{surface1} !important",
        "--control-secondary-background-hover": sec_hover,
        "--control-secondary-background-active": sec_active,
        "--control-secondary-border-default": highest,
        "--control-secondary-text-default": f"{text} !important",
        "--control-secondary-text-hover": text,
        "--control-critical-primary-background-default": red,
        "--control-critical-primary-background-hover": danger_hover,
        "--control-critical-primary-background-active": danger_active,
        "--control-critical-primary-text-default": crust,
        "--control-critical-primary-text-hover": crust,
        "--control-critical-secondary-border-default": red,
        "--control-critical-secondary-text-default": text,
        "--control-connected-background-default": green,
        "--control-connected-background-hover": pos_hover,
        "--control-connected-background-active": pos_active,
        "--control-connected-border-default": green,
        "--button-outline-primary-text": text,
        "--button-outline-brand-text": text,
        "--button-outline-brand-background-hover": hover_accent,
        "--button-outline-brand-border-active": hover_accent,
        "--scrollbar-thin-thumb": mauve,
        "--scrollbar-thin-track": "transparent",
        "--scrollbar-auto-thumb": mauve,
        "--scrollbar-auto-track": crust,
        "--scrollbar-auto-scrollbar-color-thumb": mauve,
        "--scrollbar-auto-scrollbar-color-track": crust,
        "--background-feedback-positive": _rgba(green, 0.16),
        "--background-feedback-warning": _rgba(peach, 0.16),
        "--background-feedback-critical": _rgba(red, 0.16),
        "--background-feedback-info": _rgba(blue, 0.16),
        "--background-feedback-notification": red,
        "--badge-notification-background": red,
        "--badge-text-brand": crust,
        "--icon-feedback-positive": green,
        "--icon-feedback-warning": peach,
        "--icon-feedback-critical": red,
        "--icon-feedback-info": teal,
        "--icon-feedback-notification": red,
        "--status-positive": green,
        "--status-positive-background": green,
        "--status-positive-text": crust,
        "--status-warning": peach,
        "--status-warning-background": peach,
        "--status-warning-text": crust,
        "--status-danger": red,
        "--text-status-online": green,
        "--text-status-idle": peach,
        "--text-status-dnd": red,
        "--text-status-offline": sub,
        "--icon-status-online": green,
        "--icon-status-idle": peach,
        "--icon-status-dnd": red,
        "--icon-status-offline": sub,
        "--notice-background-critical": red,
        "--notice-background-info": mauve,
        "--notice-background-positive": green,
        "--notice-background-warning": peach,
        "--notice-text-critical": crust,
        "--notice-text-info": crust,
        "--notice-text-positive": crust,
        "--notice-text-warning": crust,
        "--user-profile-overlay-background": mantle,
        "--user-profile-overlay-background-hover": highest,
        "--spoiler-revealed-background": highest,
        "--spoiler-hidden-background": surface1,
        "--__spoiler-background-color--hidden": surface1,
        "--__spoiler-warning-background-color": _blend(surface1, sub, 0.15),
        "--textbox-markdown-syntax": sub,
        "--guild-boosting-pink": pink,
        "--guild-boosting-blue": blue,
        "--guild-boosting-purple": mauve,
    }
    for key, val in vars_map.items():
        lines.append(f"  {key}: {val};")
    lines.append("}")

    # Override hardcoded Catppuccin Mocha dark selectors so no blue/mocha leaks through
    lines.extend([
        ".visual-refresh.theme-dark button.vc-btn-primary,",
        ".visual-refresh .theme-dark button.vc-btn-primary,",
        '.visual-refresh.theme-dark button[class^=button_][class*=" primary_"],',
        '.visual-refresh .theme-dark button[class^=button_][class*=" primary_"] {',
        f"  color: {crust} !important;",
        f"  background-color: {mauve} !important;",
        "}",
        ".visual-refresh.theme-dark button[class*=button_][class*=lookFilled_][class*=colorBrand_],",
        ".visual-refresh .theme-dark button[class*=button_][class*=lookFilled_][class*=colorBrand_] {",
        f"  color: {crust} !important;",
        f"  background-color: {mauve} !important;",
        "}",
        ".visual-refresh.theme-dark button[class*=button_][class*=lookFilled_][class*=colorBrand_]:hover,",
        ".visual-refresh .theme-dark button[class*=button_][class*=lookFilled_][class*=colorBrand_]:hover {",
        f"  background-color: {lavender} !important;",
        "}",
        ".visual-refresh.theme-dark span[class^=folderGroupBackground_],",
        ".visual-refresh .theme-dark span[class^=folderGroupBackground_] {",
        f"  --background-mod-subtle: {mantle} !important;",
        "}",
        ".visual-refresh.theme-dark div[class^=overlay_][class*=darkThemeGradient_],",
        ".visual-refresh .theme-dark div[class^=overlay_][class*=darkThemeGradient_] {",
        f"  background: linear-gradient(0deg, {base} 0, {_rgba(highest, 0.5)} 50%, {_rgba(surface1, 0.0)}) !important;",
        "}",
        ".visual-refresh.theme-dark div[class^=textContentFooter_],",
        ".visual-refresh .theme-dark div[class^=textContentFooter_] {",
        f"  background: linear-gradient(0deg, {base}, {_rgba(highest, 0.96)} 36px, {_rgba(surface1, 0.40)}) !important;",
        "}",
        ".visual-refresh.theme-dark div[class^=bar_][class*=unreadMentionsBar_],",
        ".visual-refresh .theme-dark div[class^=bar_][class*=unreadMentionsBar_],",
        ".visual-refresh.theme-dark div[class^=newMessagesBar_],",
        ".visual-refresh .theme-dark div[class^=newMessagesBar_] {",
        f"  color: {crust} !important;",
        f"  background-color: {mauve} !important;",
        "}",
        ".visual-refresh.theme-dark div.vc-switch-container.vc-switch-checked > svg.vc-switch-slider > rect,",
        ".visual-refresh .theme-dark div.vc-switch-container.vc-switch-checked > svg.vc-switch-slider > rect {",
        f"  fill: {crust} !important;",
        "}",
        ".visual-refresh.theme-dark.hljs, .visual-refresh .theme-dark.hljs {",
        f"  color: {text} !important;",
        f"  background: {mantle} !important;",
        "}",
        ".visual-refresh.theme-dark .hljs-title,",
        ".visual-refresh.theme-dark .hljs-section,",
        ".visual-refresh.theme-dark .hljs-attr,",
        ".visual-refresh.theme-dark .hljs-selector-id {",
        f"  color: {blue} !important;",
        "}",
        ".visual-refresh.theme-dark .hljs-string { color: " + green + " !important; }",
        ".visual-refresh.theme-dark .hljs-keyword { color: " + mauve + " !important; }",
        ".visual-refresh.theme-dark .hljs-number { color: " + peach + " !important; }",
        ".visual-refresh.theme-dark .hljs-comment { color: " + sub + " !important; }",
        ".visual-refresh.theme-dark,",
        ".visual-refresh .theme-dark,",
        '.visual-refresh .theme-dark [class*="app_"],',
        '.visual-refresh .theme-dark [class*="bg_"],',
        '.visual-refresh .theme-dark [class*="layers_"],',
        '.visual-refresh .theme-dark [class*="base_"],',
        '.visual-refresh .theme-dark [class*="sidebar_"],',
        '.visual-refresh .theme-dark [class*="guilds_"],',
        '.visual-refresh .theme-dark [class*="chat_"],',
        '.visual-refresh .theme-dark [class*="chatContent_"],',
        '.visual-refresh .theme-dark [class*="members_"],',
        '.visual-refresh .theme-dark [class*="membersWrap_"],',
        '.visual-refresh .theme-dark [class*="panels_"],',
        '.visual-refresh .theme-dark [class*="title_"],',
        '.visual-refresh .theme-dark [class*="scroller_"],',
        '.visual-refresh .theme-dark [class*="channelTextArea_"],',
        '.visual-refresh .theme-dark [class*="scrollableContainer_"],',
        '.visual-refresh .theme-dark [class*="themed_"],',
        '.visual-refresh .theme-dark [class*="headerBar_"],',
        '.visual-refresh .theme-dark [class*="container_"],',
        '.visual-refresh .theme-dark [class*="content_"],',
        '.visual-refresh .theme-dark [class*="form_"] {',
        "  transition-property: background-color, color, border-color;",
        "  transition-duration: 450ms;",
        "  transition-timing-function: cubic-bezier(0.22, 1, 0.36, 1);",
        "}",
        END,
    ])
    return "\n".join(lines) + "\n"


def sync_discord_palette(config, palette, theme_name="Syrax"):
    """Update Vencord QuickCSS and settings so Discord matches the active Island theme."""
    errors = []
    vencord_settings_dir = config / "Vencord/settings"
    if not vencord_settings_dir.is_dir():
        return errors

    quick_css = vencord_settings_dir / "quickCss.css"
    settings_json = vencord_settings_dir / "settings.json"

    try:
        if settings_json.is_file():
            raw_settings = settings_json.read_text(encoding="utf-8")
            data = json.loads(raw_settings)
            changed = False
            if not data.get("useQuickCss"):
                data["useQuickCss"] = True
                changed = True
            links = data.get("themeLinks")
            if isinstance(links, list) and any("catppuccin-mocha" in str(item) for item in links):
                data["themeLinks"] = [item for item in links if "catppuccin-mocha" not in str(item)]
                changed = True
            client_theme = data.get("plugins", {}).get("ClientTheme")
            if isinstance(client_theme, dict) and client_theme.get("enabled"):
                client_theme["enabled"] = False
                changed = True
            if changed:
                _write_in_place(settings_json, json.dumps(data, indent=4, ensure_ascii=False) + "\n")
    except (OSError, ValueError) as error:
        errors.append(f"{settings_json}: {error}")

    try:
        existing = quick_css.read_text(encoding="utf-8") if quick_css.is_file() else ""
        stripped = MANAGED.sub("", existing).replace(REMOTE_CATPPUCCIN_IMPORT, "").strip()
        if CATPPUCCIN_IMPORT not in stripped:
            stripped = f"{CATPPUCCIN_IMPORT}\n{stripped}".strip()
        block = build_discord_css(palette, theme_name=theme_name)
        updated = f"{stripped}\n\n{block}"
        if updated != existing:
            _write_in_place(quick_css, updated)
    except OSError as error:
        errors.append(f"{quick_css}: {error}")

    return errors
