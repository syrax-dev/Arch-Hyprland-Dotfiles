"""Apply the Island palette through the installed editors' native settings."""

import json
from pathlib import Path
import re

BEGIN = "  // BEGIN Island palette"
END = "  // END Island palette"
MANAGED = re.compile(r"(?m)^" + re.escape(BEGIN) + r"\n.*?^" + re.escape(END) + r"\n", re.S)
TRIVIA = r"(?:\s+|//[^\n]*(?:\n|$)|/\*.*?\*/)*"
LEADING_OBJECT = re.compile(r"\A" + TRIVIA + r"\{", re.S)

VS_CODE_ROLES = {
    "base": (
        "editor.background", "editorGutter.background", "editorGroup.emptyBackground",
        "breadcrumb.background", "editorStickyScroll.background", "editorStickyScrollGutter.background",
        "tab.activeBackground", "tab.unfocusedActiveBackground", "editorWidget.background",
        "editorSuggestWidget.background", "editorHoverWidget.background", "terminal.background",
        "quickInput.background", "menu.background", "sideBarSectionHeader.background",
        "settings.textInputBackground", "settings.dropdownBackground", "panel.background",
    ),
    "mantle": (
        "sideBar.background", "activityBar.background", "editorGroupHeader.tabsBackground",
        "editorGroupHeader.noTabsBackground", "tab.inactiveBackground",
        "tab.unfocusedInactiveBackground", "tab.border", "breadcrumbPicker.background",
        "input.background", "dropdown.background",
        "notificationCenterHeader.background", "notifications.background", "debugToolBar.background",
    ),
    "crust": (
        "titleBar.activeBackground", "titleBar.inactiveBackground", "statusBar.background",
        "statusBar.noFolderBackground", "statusBar.debuggingBackground",
        "statusBarItem.remoteBackground",
    ),
    "text": (
        "foreground", "editor.foreground", "sideBar.foreground", "activityBar.foreground",
        "statusBar.foreground", "statusBar.noFolderForeground", "statusBar.debuggingForeground",
        "statusBarItem.remoteForeground", "titleBar.activeForeground", "tab.activeForeground",
        "terminal.foreground", "input.foreground", "dropdown.foreground",
        "quickInput.foreground", "menu.foreground", "list.activeSelectionForeground",
        "list.inactiveSelectionForeground", "editorSuggestWidget.selectedForeground",
    ),
    "sub": (
        "descriptionForeground", "icon.foreground", "editorLineNumber.foreground",
        "breadcrumb.foreground", "tab.inactiveForeground", "titleBar.inactiveForeground",
        "activityBar.inactiveForeground", "input.placeholderForeground", "terminalCursor.background",
    ),
    "surface1": (
        "editorGroup.border", "panel.border", "sideBar.border", "activityBar.border",
        "menu.separatorBackground", "editorWidget.border", "dropdown.border",
        "input.border", "menu.border", "quickInputList.focusBackground",
        "editorSuggestWidget.selectedBackground", "button.secondaryBackground",
    ),
    "mauve": (
        "focusBorder", "activityBar.activeBorder", "tab.activeBorderTop",
        "panelTitle.activeBorder", "button.background", "editorCursor.foreground",
        "terminalCursor.foreground", "textLink.foreground", "list.highlightForeground",
        "progressBar.background", "badge.background",
    ),
    "lavender": ("button.hoverBackground", "textLink.activeForeground", "editorLineNumber.activeForeground"),
    "red": ("errorForeground", "editorError.foreground", "gitDecoration.deletedResourceForeground"),
    "peach": ("editorWarning.foreground", "gitDecoration.modifiedResourceForeground"),
    "green": ("gitDecoration.addedResourceForeground", "gitDecoration.untrackedResourceForeground"),
}

SYNTAX_ROLES = {
    "comment": "sub", "string": "green", "number": "peach", "boolean": "peach",
    "constant": "peach", "keyword": "mauve", "operator": "teal", "function": "blue",
    "type": "lavender", "property": "pink", "variable": "text", "parameter": "peach",
    "tag": "mauve", "attribute": "blue", "namespace": "lavender",
}

TERMINAL_ROLES = {
    "Black": "crust", "Red": "red", "Green": "green", "Yellow": "peach",
    "Blue": "blue", "Magenta": "mauve", "Cyan": "teal", "White": "text",
}

ZED_ROLES = {
    "base": ("background", "surface.background", "editor.background", "editor.gutter.background",
             "terminal.background", "tab.active_background", "scrollbar.track.background"),
    "mantle": ("panel.background", "tab.inactive_background", "tab_bar.background",
               "toolbar.background", "editor.subheader.background"),
    "crust": ("title_bar.background", "title_bar.inactive_background", "status_bar.background"),
    "surface1": ("border", "border.variant", "pane_group.border", "elevated_surface.background",
                 "element.background", "element.selected", "ghost_element.selected",
                 "scrollbar.thumb.background"),
    "text": ("text", "icon", "editor.foreground", "terminal.foreground"),
    "sub": ("text.muted", "text.placeholder", "text.disabled", "icon.muted", "editor.line_number"),
    "mauve": ("border.focused", "border.selected", "text.accent", "icon.accent",
              "panel.focused_border", "pane.focused_border", "editor.active_line_number"),
    "red": ("error", "deleted", "version_control.deleted"),
    "green": ("success", "created", "version_control.added"),
    "peach": ("warning", "modified", "version_control.modified"),
    "blue": ("info", "hint", "renamed", "version_control.renamed"),
    "lavender": ("link_text.hover",),
}


def vs_code_settings(palette):
    colors = {key: "#" + palette[role] for role, keys in VS_CODE_ROLES.items() for key in keys}
    colors.update({key: "#" + palette["crust"] for key in ("button.foreground", "badge.foreground")})
    colors["button.secondaryForeground"] = "#" + palette["text"]
    for key, alpha in (("editor.selectionBackground", "55"), ("list.activeSelectionBackground", "44"),
                       ("list.inactiveSelectionBackground", "28"), ("list.hoverBackground", "20"),
                       ("editor.findMatchBackground", "55"), ("editor.lineHighlightBackground", "18")):
        colors[key] = "#" + palette["mauve"] + alpha
    for name, role in TERMINAL_ROLES.items():
        colors["terminal.ansi" + name] = "#" + palette[role]
        colors["terminal.ansiBright" + name] = "#" + palette["sub" if name == "Black" else role]
    tokens = {"comments": "sub", "strings": "green", "numbers": "peach",
              "keywords": "mauve", "functions": "blue", "types": "lavender",
              "variables": "text"}
    return {
        "workbench.colorCustomizations": colors,
        "editor.tokenColorCustomizations": {key: "#" + palette[role] for key, role in tokens.items()},
        "editor.semanticTokenColorCustomizations": {
            "rules": {key: "#" + palette[role] for key, role in SYNTAX_ROLES.items()},
        },
    }


def zed_settings(palette, theme):
    style = {key: "#" + palette[role] for role, keys in ZED_ROLES.items() for key in keys}
    for key, alpha in (("editor.active_line.background", "18"), ("element.hover", "20"),
                       ("ghost_element.hover", "20"), ("search.match_background", "55")):
        style[key] = "#" + palette["mauve"] + alpha
    style["players"] = [{"cursor": "#" + palette["mauve"], "background": "#" + palette["mauve"],
                         "selection": "#" + palette["mauve"] + "55"}]
    style["syntax"] = {key: {"color": "#" + palette[role]} for key, role in SYNTAX_ROLES.items()}
    for name, role in TERMINAL_ROLES.items():
        style["terminal.ansi." + name.lower()] = "#" + palette[role]
    return {"theme_overrides": {theme: style}}


def install_block(source, settings):
    original = MANAGED.sub("", source)
    opening = LEADING_OBJECT.match(original)
    if not opening:
        raise ValueError("settings are not a JSON object")
    for key in settings:
        if re.search(r'(?m)^\s*"' + re.escape(key) + r'"\s*:', original):
            raise ValueError(f"existing {key} must be preserved")
    body = json.dumps(settings, ensure_ascii=False, indent=2).splitlines()[1:-1]
    has_settings = not re.match(TRIVIA + r"}", original[opening.end():], re.S)
    separator = "," if has_settings else ""
    block = "\n".join((BEGIN, *body[:-1], body[-1] + separator, END, ""))
    offset = opening.end()
    gap = "" if original[offset:].startswith("\n") else "\n"
    return original[:offset] + "\n" + block + gap + original[offset:].lstrip("\n")


def write_in_place(path, contents):
    """Overwrite an existing file in place to preserve its inode for file watchers."""
    with path.open("r+", encoding="utf-8") as handle:
        handle.seek(0)
        handle.write(contents)
        handle.flush()
        handle.truncate()


def sync_editor_palettes(config, palette, write, install=False):
    files = [config / app / "User/settings.json" for app in ("Code", "VSCodium", "Cursor", "Antigravity IDE")]
    files.extend(sorted((config / "Code/User/profiles").glob("*/settings.json")))
    errors = []
    zed = config / "zed/settings.json"
    for path in [*files, zed]:
        if not path.is_file():
            continue
        try:
            source = path.read_text(encoding="utf-8")
            if not install and BEGIN not in source:
                continue
            if path == zed:
                match = re.search(r'(?m)^\s*"theme"\s*:\s*("(?:[^"\\]|\\.)*")', source)
                if not match:
                    raise ValueError("expected a named Zed theme")
                settings = zed_settings(palette, json.loads(match[1]))
            else:
                settings = vs_code_settings(palette)
            updated = install_block(source, settings)
            if updated != source:
                if path == zed:
                    # Zed watches settings.json by inode on Linux, so atomic rename detaches its watcher.
                    write_in_place(path, updated)
                else:
                    # Preserve the existing permissions for files shared with the editor.
                    mode = path.stat().st_mode & 0o777
                    write(path, updated)
                    path.chmod(mode)
        except (OSError, ValueError) as error:
            errors.append(f"{path}: {error}")
    return errors
