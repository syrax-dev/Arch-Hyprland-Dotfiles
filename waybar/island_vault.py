"""A persistent local file shelf with Wayland-compatible URI drag and drop."""

import json
from pathlib import Path

from gi.repository import Gdk, Gio, GLib, GObject, Gtk, Pango


FILE_TARGET = Gtk.TargetEntry.new("text/uri-list", 0, 0)
VAULT_STATE = Path(GLib.get_user_state_dir()) / "waybar/file-vault.json"


class FileVault(GObject.Object):
    __gsignals__ = {"changed": (GObject.SignalFlags.RUN_LAST, None, ())}

    def __init__(self, state_path=VAULT_STATE):
        super().__init__()
        self.state_path = state_path
        try:
            saved = json.loads(state_path.read_text())
        except (OSError, ValueError):
            saved = []
        self.paths = list(dict.fromkeys(
            Path(value) for value in saved if isinstance(value, str) and Path(value).is_absolute()
        )) if isinstance(saved, list) else []

    @staticmethod
    def available(path):
        try:
            return path.is_file() or path.is_dir()
        except OSError:
            return False

    def save(self, paths):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        GLib.file_set_contents(str(self.state_path), json.dumps([str(path) for path in paths]).encode())
        self.paths = paths
        self.emit("changed")

    def add_uris(self, uris):
        accepted = []
        for uri in uris:
            if GLib.uri_parse_scheme(uri) != "file":
                continue
            raw_path = Gio.File.new_for_uri(uri).get_path()
            if raw_path is None:
                continue
            path = Path(raw_path)
            if self.available(path):
                accepted.append(path)
        paths = list(dict.fromkeys([*self.paths, *accepted]))
        if paths != self.paths:
            self.save(paths)
        return bool(accepted)

    def remove(self, path):
        if path in self.paths:
            self.save([item for item in self.paths if item != path])

    def enable_drop(self, widget, failed, on_hover=None):
        widget.drag_dest_set(Gtk.DestDefaults.ALL, [FILE_TARGET], Gdk.DragAction.COPY)

        if on_hover is not None:
            def hover(target, context, _x, _y, _time):
                offered = target.drag_dest_find_target(context, None)
                if (offered is not None and offered.name() == FILE_TARGET.target
                        and context.get_actions() & Gdk.DragAction.COPY):
                    on_hover()
                return False

            widget.connect("drag-motion", hover)

        def receive(target, context, _x, _y, selection, _info, time):
            target.drag_unhighlight()
            try:
                accepted = self.add_uris(selection.get_uris() or ())
            except (OSError, GLib.Error):
                accepted = False
                failed("Could not save files to the vault")
            else:
                if not accepted:
                    failed("Drop an available local file or folder")
            Gtk.drag_finish(context, accepted, False, time)

        widget.connect("drag-data-received", receive)


class VaultPage(Gtk.EventBox):
    def __init__(self, vault, drag_active):
        super().__init__(visible_window=False)
        self.set_name("island-vault")
        self.vault = vault
        self.drag_active = drag_active
        self.pending_render = False
        self.dragging = False
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.add(body)

        self.pages = Gtk.Stack(height_request=92)
        body.pack_start(self.pages, True, True, 0)
        empty = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6,
                        halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        icon = Gtk.Image.new_from_icon_name("folder-open-symbolic", Gtk.IconSize.DIALOG)
        icon.set_pixel_size(30)
        empty.pack_start(icon, False, False, 0)
        empty.pack_start(Gtk.Label(label="No files"), False, False, 0)
        empty.get_style_context().add_class("vault-empty")
        self.pages.add_named(empty, "empty")

        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                    vscrollbar_policy=Gtk.PolicyType.NEVER)
        scroll.set_min_content_height(92)
        scroll.connect("scroll-event", self.scroll_files)
        self.files = Gtk.Box(spacing=8)
        scroll.add(self.files)
        self.pages.add_named(scroll, "files")
        self.feedback = Gtk.Label(wrap=True, no_show_all=True)
        self.feedback.get_style_context().add_class("vault-empty")
        body.pack_start(self.feedback, False, False, 0)
        vault.enable_drop(self, self.show_error)
        self.listener = vault.connect("changed", self.render)
        self.connect("destroy", lambda _: vault.disconnect(self.listener))
        body.show_all()
        self.render()

    @staticmethod
    def scroll_files(widget, event):
        if event.direction in (Gdk.ScrollDirection.UP, Gdk.ScrollDirection.DOWN):
            delta = -1 if event.direction == Gdk.ScrollDirection.UP else 1
        elif event.direction == Gdk.ScrollDirection.SMOOTH:
            _, dx, dy = event.get_scroll_deltas()
            if not dy or abs(dx) >= abs(dy):
                return False
            delta = dy
        else:
            return False
        adj = widget.get_hadjustment()
        adj.set_value(adj.get_value() + delta * 75)
        return True

    def show_error(self, message):
        self.feedback.set_text(message)
        self.feedback.show()

    def render(self, *_args):
        if self.dragging:
            self.pending_render = True
            return
        self.feedback.hide()
        for child in self.files.get_children():
            child.destroy()
        for path in self.vault.paths:
            self.files.pack_start(self.file_tile(path), False, False, 0)
        self.files.show_all()
        self.pages.set_visible_child_name("files" if self.vault.paths else "empty")

    def file_tile(self, path):
        card = Gtk.Overlay(width_request=76)
        card.get_style_context().add_class("vault-card")
        source = Gtk.EventBox(visible_window=False)
        source.get_style_context().add_class("vault-drag-source")
        card.add(source)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5,
                          valign=Gtk.Align.CENTER, margin=6)
        source.add(content)
        is_available = self.vault.available(path)
        content_type, _ = Gio.content_type_guess(path.name, None)
        icon = Gio.ThemedIcon.new("folder") if path.is_dir() else Gio.content_type_get_icon(content_type)
        image = Gtk.Image.new_from_gicon(icon, Gtk.IconSize.DIALOG)
        image.set_pixel_size(29)
        name = Gtk.Label(label=path.name or str(path), ellipsize=Pango.EllipsizeMode.MIDDLE,
                         width_chars=8, max_width_chars=8)
        content.pack_start(image, False, False, 0)
        content.pack_start(name, False, False, 0)
        source.set_tooltip_text(str(path) if is_available else f"Unavailable · {path}")
        source.get_accessible().set_name(path.name or str(path))
        if is_available:
            source.drag_source_set(Gdk.ModifierType.BUTTON1_MASK, [FILE_TARGET], Gdk.DragAction.COPY)
            source.drag_source_set_icon_gicon(icon)
            source.connect("drag-begin", self.begin_drag)
            source.connect("drag-data-get", self.export_file, path)
            source.connect("drag-end", self.end_drag)
        else:
            source.set_opacity(0.45)

        remove = Gtk.Button.new_from_icon_name("window-close-symbolic", Gtk.IconSize.MENU)
        remove.get_style_context().add_class("vault-remove")
        remove.set_halign(Gtk.Align.END)
        remove.set_valign(Gtk.Align.START)
        remove.set_tooltip_text("Remove from vault")
        remove.get_accessible().set_name(f"Remove {path.name or str(path)} from vault")
        remove.connect("clicked", lambda _: self.remove_file(path))
        card.add_overlay(remove)
        return card

    def remove_file(self, path):
        try:
            self.vault.remove(path)
        except (OSError, GLib.Error):
            self.show_error("Could not update the vault")

    def begin_drag(self, _widget, _context):
        self.dragging = True
        self.drag_active(True)

    def end_drag(self, _widget, _context):
        self.dragging = False
        self.drag_active(False)
        if self.pending_render:
            self.pending_render = False
            GLib.idle_add(self.render)

    def export_file(self, _widget, _context, selection, _info, _time, path):
        if self.vault.available(path):
            selection.set_uris([path.as_uri()])
        else:
            self.show_error("This file is no longer available")
