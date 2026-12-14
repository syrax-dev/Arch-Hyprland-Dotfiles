"""Searchable app and emoji strips embedded in the Island."""

from math import exp
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import cairo
from gi.repository import Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango


PINS = Path(GLib.get_user_state_dir()) / "waybar" / "launcher-pins"
PIN_DRAG_TARGET = Gtk.TargetEntry.new("application/x-island-launcher-pin", Gtk.TargetFlags.SAME_APP, 0)


class SearchStrip(Gtk.Box):
    def __init__(self, launched, search_name, empty_message):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.set_name("island-launcher")
        self.launched = launched
        self.selected = None
        self.scroll_tick = None
        self.scroll_target = 0.0

        self.search = Gtk.SearchEntry(width_chars=1, halign=Gtk.Align.CENTER, width_request=450)
        self.search.get_accessible().set_name(search_name)
        self.search.connect("changed", self.filter_apps)
        self.search.connect("activate", self.launch_selected)
        self.search.connect("key-press-event", self.move_selection)
        self.pack_start(self.search, False, False, 0)

        self.tiles = Gtk.Box(spacing=4)
        self.scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.EXTERNAL,
                                         vscrollbar_policy=Gtk.PolicyType.NEVER)
        self.scroll.add(self.tiles)
        self.scroll.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.scroll.connect("scroll-event", self.scroll_apps)
        self.scroll.connect("unmap", lambda _: self.stop_scroll_slide())
        self.empty = Gtk.Label(label=empty_message)
        self.empty.get_style_context().add_class("launcher-message")
        self.empty.set_no_show_all(True)
        results = Gtk.Overlay(height_request=98)
        self.results = results
        results.add(self.scroll)
        results.add_overlay(self.empty)
        self.pack_start(results, False, False, 0)

        self.error = Gtk.Label(xalign=0, wrap=True)
        self.error.get_style_context().add_class("launcher-message")
        self.error.set_no_show_all(True)
        self.pack_start(self.error, False, False, 0)

    def visible_tiles(self):
        return [tile for tile in self.tiles.get_children() if tile.get_visible()]

    def max_scroll(self):
        adj = self.scroll.get_hadjustment()
        return max(0.0, adj.get_upper() - adj.get_page_size())

    def stop_scroll_slide(self, value=None):
        if self.scroll_tick is not None:
            self.scroll.remove_tick_callback(self.scroll_tick)
            self.scroll_tick = None
        if value is not None:
            clamped = max(0.0, min(self.max_scroll(), float(value)))
            self.scroll_target = clamped
            self.scroll.get_hadjustment().set_value(clamped)

    def glide_to(self, target):
        adj = self.scroll.get_hadjustment()
        current = adj.get_value()
        self.scroll_target = max(0.0, min(self.max_scroll(), float(target)))
        if not self.scroll.get_settings().get_property("gtk-enable-animations"):
            adj.set_value(self.scroll_target)
            return
        if self.scroll_tick is not None:
            return
        if abs(self.scroll_target - current) < 0.5:
            adj.set_value(self.scroll_target)
            return
        last_frame = GLib.get_monotonic_time()

        def slide(_widget, clock):
            nonlocal last_frame
            frame = clock.get_frame_time()
            elapsed = max(0, frame - last_frame)
            last_frame = frame
            value = adj.get_value()
            target_value = max(0.0, min(self.max_scroll(), self.scroll_target))
            self.scroll_target = target_value
            remaining = target_value - value
            settled = abs(remaining) < 0.5
            next_value = target_value if settled else value + remaining * (1 - exp(-elapsed / 55_000))
            adj.set_value(next_value)
            if settled:
                self.scroll_tick = None
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE

        self.scroll_tick = self.scroll.add_tick_callback(slide)

    def glide_scroll(self, distance):
        current = self.scroll.get_hadjustment().get_value()
        base = current if self.scroll_tick is None else self.scroll_target
        self.glide_to(base + distance)

    def select_tile(self, tile):
        if self.selected is not None:
            self.selected.get_style_context().remove_class("launcher-selected")
        self.selected = tile
        if tile is not None:
            tile.get_style_context().add_class("launcher-selected")
            bounds = tile.get_allocation()
            if bounds.width > 0 and bounds.x >= 0:
                adj = self.scroll.get_hadjustment()
                view_left = adj.get_value() if self.scroll_tick is None else self.scroll_target
                page = adj.get_page_size()
                if bounds.x < view_left:
                    self.glide_to(bounds.x)
                elif page > 0 and bounds.x + bounds.width > view_left + page:
                    self.glide_to(bounds.x + bounds.width - page)

    def move_selection(self, _entry, event):
        direction = {Gdk.KEY_Left: -1, Gdk.KEY_Right: 1, Gdk.KEY_Up: -1, Gdk.KEY_Down: 1}
        step = direction.get(event.keyval)
        if step is None or self.selected is None:
            return False
        if event.keyval in (Gdk.KEY_Left, Gdk.KEY_Right) and self.search.get_text():
            return False
        tiles = self.visible_tiles()
        index = max(0, min(len(tiles) - 1, tiles.index(self.selected) + step))
        self.select_tile(tiles[index])
        return True

    def scroll_apps(self, _widget, event):
        if event.direction == Gdk.ScrollDirection.SMOOTH:
            if event.is_scroll_stop_event():
                return True
            _, dx, dy = event.get_scroll_deltas()
            self.glide_scroll(90 * (dx if abs(dx) >= abs(dy) else dy))
        elif event.direction in (Gdk.ScrollDirection.LEFT, Gdk.ScrollDirection.UP):
            self.glide_scroll(-88)
        elif event.direction in (Gdk.ScrollDirection.RIGHT, Gdk.ScrollDirection.DOWN):
            self.glide_scroll(88)
        return True

    def launch_selected(self, _entry):
        if self.selected is not None:
            self.launch_app(self.selected)



class AppLauncher(SearchStrip):
    def __init__(self, launched):
        super().__init__(launched, "Search apps", "No matching apps")
        self.pins = []
        self.dragged_pin = None
        self.preview_pins = None
        self.catalog_dirty = True
        monitor = Gio.AppInfoMonitor.get()
        self.monitor_handler = monitor.connect("changed", self.invalidate_catalog)
        self.connect("destroy", lambda _: monitor.disconnect(self.monitor_handler))

    def invalidate_catalog(self, _monitor):
        self.catalog_dirty = True
        if self.get_mapped():
            self.refresh_catalog()

    def refresh_catalog(self):
        if not self.catalog_dirty or self.dragged_pin is not None:
            return
        self.catalog_dirty = False
        self.selected = None
        for tile in self.tiles.get_children():
            tile.destroy()
        apps = sorted((app for app in Gio.AppInfo.get_all() if app.should_show()),
                      key=lambda app: app.get_display_name().casefold())
        for app in apps:
            tile = self.app_tile(app)
            self.tiles.pack_start(tile, False, False, 0)
            tile.show_all()
        self.order_tiles()
        self.filter_apps(self.search)

    def app_tile(self, app):
        name = app.get_display_name()
        tile = Gtk.EventBox(width_request=84, visible_window=False)
        tile.get_style_context().add_class("launcher-app-tile")
        tile.star_hide_timer = 0
        artwork_layer = Gtk.Overlay()
        tile.add(artwork_layer)
        app_button = Gtk.Button(focus_on_click=False, tooltip_text=name)
        artwork_layer.add(app_button)
        tile.app_button = app_button
        app_button.launcher_tile = tile
        tile.app = app
        display = name.casefold()
        raw_name = (app.get_name() or "").casefold()
        exec_name = Path(app.get_executable() or "").name.casefold()
        keywords = tuple(
            kw.casefold() for kw in (app.get_keywords() if hasattr(app, "get_keywords") else ())
        )
        generic = (app.get_generic_name() or "" if hasattr(app, "get_generic_name") else "").casefold()
        description = (app.get_description() or "").casefold()
        tile.search_fields = {
            "display": display,
            "display_words": tuple(re.findall(r"\w+", display)),
            "raw_name": raw_name,
            "exec_name": exec_name,
            "exec_words": tuple(re.findall(r"\w+", exec_name)),
            "keywords": keywords,
            "generic": generic,
            "meta_words": tuple(re.findall(r"\w+", " ".join((*keywords, generic, description)))),
        }
        app_button.get_accessible().set_name(name)
        app_button.connect("clicked", lambda _: self.launch_app(tile))
        app_button.connect("drag-begin", self.show_drag_tile)
        app_button.connect("drag-end", self.finish_pin_drag)
        app_button.connect("drag-motion", self.preview_pin_drop)
        app_button.connect("drag-data-get", self.send_pin_drag)
        app_button.connect("drag-data-received", self.drop_pin)
        tile.pin_draggable = False

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7, valign=Gtk.Align.CENTER)
        artwork = Gtk.Overlay(halign=Gtk.Align.CENTER, width_request=66, height_request=54)
        icon = Gtk.Image.new_from_gicon(
            app.get_icon() or Gio.ThemedIcon.new("application-x-executable"), Gtk.IconSize.DIALOG,
        )
        icon.set_pixel_size(48)
        icon.set_halign(Gtk.Align.CENTER)
        artwork.add(icon)
        tile.star = Gtk.Button(halign=Gtk.Align.END, valign=Gtk.Align.START, margin_end=7, margin_top=3)
        tile.star.set_no_show_all(True)
        tile.star.get_style_context().add_class("launcher-star")
        tile.star.connect("clicked", lambda _: self.toggle_pin(tile))
        artwork_layer.add_overlay(tile.star)
        tile.number = Gtk.Label(halign=Gtk.Align.START, valign=Gtk.Align.START, margin_top=2)
        tile.number.set_no_show_all(True)
        artwork.add_overlay(tile.number)
        tile.number.get_style_context().add_class("launcher-pin")
        content.pack_start(artwork, False, False, 0)
        text = Gtk.Label(label=name, ellipsize=Pango.EllipsizeMode.END, max_width_chars=10)
        content.pack_start(text, False, False, 0)
        app_button.add(content)

        for control in (app_button, tile.star):
            control.connect("state-flags-changed", lambda *_: self.update_star_visibility(tile))
        tile.connect("destroy", lambda _: self.cancel_star_hide(tile))
        return tile

    @staticmethod
    def cancel_star_hide(tile):
        if tile.star_hide_timer:
            GLib.source_remove(tile.star_hide_timer)
            tile.star_hide_timer = 0

    def update_star_visibility(self, tile):
        self.cancel_star_hide(tile)
        active = Gtk.StateFlags.PRELIGHT | Gtk.StateFlags.FOCUSED
        hovered = (tile.app_button.get_state_flags() | tile.star.get_state_flags()) & active
        if tile.app.get_id() and (tile.pin_draggable or hovered):
            tile.star.show()
        elif tile.star.get_visible():
            # Crossing onto the overlaid star clears the app button's hover first.
            def hide():
                tile.star_hide_timer = 0
                tile.star.hide()
                return GLib.SOURCE_REMOVE

            tile.star_hide_timer = GLib.timeout_add(90, hide)

    @staticmethod
    def tile_snapshot(tile):
        width, height = tile.get_allocated_width(), tile.get_allocated_height()
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        tile.draw(cairo.Context(surface))
        return surface

    def show_drag_tile(self, app_button, context):
        tile = app_button.launcher_tile
        surface = self.tile_snapshot(tile)
        self.dragged_pin = tile
        self.preview_pins = list(self.pins)
        tile.get_style_context().add_class("launcher-drag-origin")
        tile.set_opacity(0.35)
        preview = Gdk.pixbuf_get_from_surface(surface, 0, 0, surface.get_width(), surface.get_height())
        if preview is not None:
            Gtk.drag_set_icon_pixbuf(context, preview, surface.get_width() // 2, surface.get_height() // 2)

    def arranged_tiles(self, pins):
        order = {ident: index for index, ident in enumerate(pins)}
        return sorted(self.tiles.get_children(), key=lambda tile: (
            order.get(tile.app.get_id(), len(order)), tile.app.get_display_name().casefold(),
        ))

    def order_tiles(self):
        order = {ident: index for index, ident in enumerate(self.pins)}
        for index, tile in enumerate(self.arranged_tiles(self.pins)):
            self.tiles.reorder_child(tile, index)
            priority = order.get(tile.app.get_id())
            tile.number.set_visible(priority is not None and priority < 9)
            tile.number.set_text(str(priority + 1) if priority is not None else "")
            pinned = priority is not None
            tile.star.set_label("★" if pinned else "☆")
            action = "Remove from favorites" if pinned else "Add to favorites"
            tile.star.get_accessible().set_name(action)
            tile.star.set_tooltip_text(action)
            if pinned != tile.pin_draggable:
                tile.pin_draggable = pinned
                if pinned:
                    tile.app_button.drag_source_set(Gdk.ModifierType.BUTTON1_MASK, [PIN_DRAG_TARGET],
                                         Gdk.DragAction.MOVE)
                    tile.app_button.drag_dest_set(Gtk.DestDefaults.DROP, [PIN_DRAG_TARGET], Gdk.DragAction.MOVE)
                else:
                    tile.app_button.drag_source_unset()
                    tile.app_button.drag_dest_unset()
            self.update_star_visibility(tile)
            name = tile.app.get_display_name()
            tile.app_button.set_tooltip_text(f"{name} · Drag to reorder" if pinned else name)

    def send_pin_drag(self, app_button, _context, data, _info, _time):
        data.set(data.get_target(), 8, app_button.launcher_tile.app.get_id().encode())

    @staticmethod
    def pin_order_at(pins, ident, target, after):
        if ident == target:
            return pins
        ordered = [pin for pin in pins if pin != ident]
        ordered.insert(ordered.index(target) + after, ident)
        return ordered

    def preview_pin_drop(self, app_button, context, x, _y, time):
        source = self.dragged_pin
        if source is None:
            return False
        Gdk.drag_status(context, Gdk.DragAction.MOVE, time)
        tile = app_button.launcher_tile
        if self.search.get_text() or tile is source:
            return True
        pins = self.pin_order_at(self.preview_pins, source.app.get_id(), tile.app.get_id(),
                                 x >= tile.get_allocated_width() / 2)
        if pins != self.preview_pins:
            self.preview_pins = pins
            for index, arranged in enumerate(self.arranged_tiles(pins)):
                self.tiles.reorder_child(arranged, index)
        return True

    def drop_pin(self, app_button, context, x, _y, data, _info, time):
        source = self.dragged_pin
        tile = app_button.launcher_tile
        success = False
        if source is not None and data.get_data() == source.app.get_id().encode():
            pins = self.pin_order_at(self.preview_pins, source.app.get_id(), tile.app.get_id(),
                                     x >= tile.get_allocated_width() / 2)
            success = pins == self.pins or self.save_pins(pins)
            if success:
                self.select_tile(source)
        Gtk.drag_finish(context, success, False, time)

    def finish_pin_drag(self, app_button, _context):
        tile = app_button.launcher_tile
        self.dragged_pin = None
        self.preview_pins = None
        tile.get_style_context().remove_class("launcher-drag-origin")
        tile.set_opacity(1)
        if not self.search.get_text():
            self.order_tiles()
        if self.catalog_dirty:
            self.refresh_catalog()

    def toggle_pin(self, tile):
        if self.dragged_pin is not None:
            return
        ident = tile.app.get_id()
        if ident in self.pins:
            self.save_pins([pin for pin in self.pins if pin != ident])
            return

        origin = tile.translate_coordinates(self.results, 0, 0)
        animate = origin is not None and self.get_settings().get_property("gtk-enable-animations")
        if animate:
            preview = self.tile_snapshot(tile)
        if not self.save_pins([*self.pins, ident]):
            tile.star.set_label("☆")
            return
        self.search.set_text("")
        self.search.grab_focus()
        if animate:
            self.animate_favorite(tile, origin, preview)
        else:
            self.select_tile(tile)

    def animate_favorite(self, tile, origin, preview):
        canvas = Gtk.DrawingArea()
        self.results.add_overlay(canvas)
        self.results.set_overlay_pass_through(canvas, True)
        tile.set_opacity(0)
        progress = 0.0
        started = None

        def draw(_canvas, cr):
            destination = tile.translate_coordinates(self.results, 0, 0)
            if destination is not None:
                eased = 1 - (1 - progress) ** 3
                x, y = (start + (end - start) * eased for start, end in zip(origin, destination))
                cr.set_source_surface(preview, x, y)
                cr.paint()
            return False

        def step(_canvas, clock):
            nonlocal progress, started
            if tile.get_parent() is None:
                canvas.destroy()
                return GLib.SOURCE_REMOVE
            now = clock.get_frame_time()
            if started is None:
                started = now
                self.select_tile(tile)
            progress = min(1.0, (now - started) / 300_000)
            if progress >= 1.0:
                canvas.destroy()
                return GLib.SOURCE_REMOVE
            canvas.queue_draw()
            return GLib.SOURCE_CONTINUE

        canvas.connect("draw", draw)
        canvas.connect("destroy", lambda _: tile.set_opacity(1) if tile.get_parent() is not None else None)
        def remove_unmapped(widget):
            if widget.get_parent() is not None:
                widget.destroy()
            return GLib.SOURCE_REMOVE

        canvas.connect("unmap", lambda widget: GLib.idle_add(remove_unmapped, widget))
        canvas.show()
        canvas.add_tick_callback(step)

    def save_pins(self, pins):
        try:
            PINS.parent.mkdir(parents=True, exist_ok=True)
            GLib.file_set_contents(str(PINS), "\n".join(pins).encode())
        except (OSError, GLib.Error):
            self.error.set_text("Could not save favourite apps")
            self.error.show()
            return False
        self.pins = pins
        self.order_tiles()
        self.filter_apps(self.search)
        return True

    def open(self):
        try:
            self.pins = list(dict.fromkeys(line for line in PINS.read_text().splitlines() if line))
        except OSError:
            self.pins = []
        self.search.set_text("")
        self.refresh_catalog()
        self.order_tiles()
        self.filter_apps(self.search)
        self.search.grab_focus()

    @staticmethod
    def _term_score(fields, term):
        display = fields["display"]
        if display == term:
            return 0
        if display.startswith(term):
            return 1
        if any(word.startswith(term) for word in fields["display_words"]):
            return 2
        exec_name = fields["exec_name"]
        raw_name = fields["raw_name"]
        if (exec_name.startswith(term) or raw_name.startswith(term)
                or any(word.startswith(term) for word in fields["exec_words"])):
            return 3
        if any(kw.startswith(term) for kw in fields["keywords"]) or fields["generic"].startswith(term):
            return 4
        if term in display or term in raw_name or term in exec_name:
            return 5
        if any(word.startswith(term) for word in fields["meta_words"]):
            return 6
        return None

    def _match_score(self, tile, query, terms, fav_order):
        fields = tile.search_fields
        scores = []
        for term in terms:
            score = self._term_score(fields, term)
            if score is None:
                return None
            scores.append(score)
        display = fields["display"]
        ident = tile.app.get_id()
        fav_rank = fav_order.get(ident)
        return (
            0 if display == query else (1 if display.startswith(query) else 2),
            max(scores),
            sum(scores),
            0 if fav_rank is not None else 1,
            fav_rank if fav_rank is not None else 0,
            len(display),
            display,
        )

    def filter_apps(self, entry):
        terms = entry.get_text().casefold().split()
        self.error.hide()
        if not terms:
            for tile in self.tiles.get_children():
                tile.set_visible(True)
            self.order_tiles()
            tiles = self.visible_tiles()
            self.empty.set_visible(not tiles)
            self.select_tile(tiles[0] if tiles else None)
            self.stop_scroll_slide(0)
            return

        query = " ".join(terms)
        fav_order = {ident: index for index, ident in enumerate(self.pins)}
        scored = []
        for tile in self.tiles.get_children():
            rank = self._match_score(tile, query, terms, fav_order)
            if rank is None:
                tile.set_visible(False)
            else:
                tile.set_visible(True)
                scored.append((rank, tile))
        scored.sort(key=lambda item: item[0])
        for index, (_, tile) in enumerate(scored):
            self.tiles.reorder_child(tile, index)
        tiles = [tile for _, tile in scored]
        self.empty.set_visible(not tiles)
        self.select_tile(tiles[0] if tiles else None)
        self.stop_scroll_slide(0)

    def move_selection(self, entry, event):
        if event.state & Gdk.ModifierType.MOD1_MASK and Gdk.KEY_1 <= event.keyval <= Gdk.KEY_9:
            index = event.keyval - Gdk.KEY_1
            if index < len(self.pins):
                tile = next((tile for tile in self.tiles.get_children()
                             if tile.app.get_id() == self.pins[index]), None)
                if tile is not None:
                    self.launch_app(tile)
            return True
        return super().move_selection(entry, event)

    def launch_app(self, tile):
        context = self.get_display().get_app_launch_context()
        context.set_timestamp(Gtk.get_current_event_time())
        try:
            if tile.app.launch([], context):
                self.launched()
                return
        except GLib.Error as error:
            print(f"Could not launch {tile.app.get_display_name()}: {error}", flush=True)
        self.error.set_text(f"Could not launch {tile.app.get_display_name()}")
        self.error.show()


class EmojiPicker(SearchStrip):
    CATALOG = Path("/usr/share/rofi-emoji/all_emojis.txt")
    BATCH_SIZE = 48

    def __init__(self, launched):
        super().__init__(launched, "Search emojis", "No matching emojis")
        self.get_style_context().add_class("emoji-picker")
        self.catalog = None
        self.matches = []
        self.loaded = 0
        self.scroll.get_hadjustment().connect("value-changed", self.load_more)

    def open(self):
        if self.catalog is None:
            try:
                self.catalog = []
                for line in self.CATALOG.read_text(encoding="utf-8").splitlines():
                    fields = line.split("\t", 4)
                    if len(fields) == 5:
                        glyph, group, subgroup, name, keywords = fields
                        search = " ".join((glyph, name, keywords, group, subgroup)).casefold()
                        self.catalog.append((glyph, name, search))
            except OSError:
                self.empty.set_text("Emoji catalog unavailable")
        self.search.set_text("")
        self.filter_apps(self.search)
        self.search.grab_focus()

    def filter_apps(self, entry):
        self.selected = None
        for tile in self.tiles.get_children():
            tile.destroy()
        terms = entry.get_text().casefold().split()
        self.matches = [item for item in (self.catalog or ()) if all(term in item[2] for term in terms)]
        self.loaded = 0
        self.add_batch()
        tiles = self.visible_tiles()
        self.empty.set_visible(not tiles)
        self.select_tile(tiles[0] if tiles else None)
        self.stop_scroll_slide(0)

    def add_batch(self):
        batch = self.matches[self.loaded:self.loaded + self.BATCH_SIZE]
        self.loaded += len(batch)
        for glyph, name, _ in batch:
            tile = Gtk.Button(width_request=84, focus_on_click=False, tooltip_text=name)
            tile.glyph = glyph
            tile.get_accessible().set_name(name)
            tile.connect("clicked", self.launch_app)
            content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7, valign=Gtk.Align.CENTER)
            icon = Gtk.Label(label=glyph, height_request=54)
            icon.get_style_context().add_class("emoji-glyph")
            text = Gtk.Label(label=name, ellipsize=Pango.EllipsizeMode.END, max_width_chars=10)
            content.pack_start(icon, False, False, 0)
            content.pack_start(text, False, False, 0)
            tile.add(content)
            self.tiles.pack_start(tile, False, False, 0)
            tile.show_all()

    def load_more(self, adjustment):
        if (self.loaded < len(self.matches) and
                adjustment.get_upper() - adjustment.get_value() < 2 * adjustment.get_page_size()):
            self.add_batch()

    def launch_app(self, tile):
        try:
            process = Gio.Subprocess.new(("wl-copy", "--", tile.glyph), Gio.SubprocessFlags.NONE)
        except GLib.Error:
            self.error.set_text("Could not copy emoji")
            self.error.show()
            return

        def copied(command, result):
            try:
                if command.wait_check_finish(result):
                    self.launched()
                    return
            except GLib.Error:
                pass
            self.error.set_text("Could not copy emoji")
            self.error.show()

        process.wait_check_async(None, copied)


class ClipboardPicker(SearchStrip):
    BATCH_SIZE = 12
    CACHE_LIMIT = 300
    DISK_CACHE_LIMIT = 400
    THUMB_WIDTH = 66
    THUMB_HEIGHT = 54
    THUMB_DIR = Path(GLib.get_user_cache_dir()) / "waybar" / "clipboard-thumbs"
    BINARY_PATTERN = re.compile(r"^\[\[ binary data (.+?) \]\]$")
    IMAGE_MIMES = {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
        "gif": "image/gif",
        "bmp": "image/bmp",
        "tiff": "image/tiff",
        "avif": "image/avif",
        "svg": "image/svg+xml",
    }

    def __init__(self, launched):
        super().__init__(launched, "Search clipboard history", "Clipboard history is empty")
        self.get_style_context().add_class("clipboard-picker")
        self.entries = []
        self.matches = []
        self.loaded = 0
        self.thumb_cache = {}
        self._generation = 0
        self._load_pending = False
        self._executor = ThreadPoolExecutor(max_workers=2, thread_name_prefix="clip-thumb")
        self.scroll.get_hadjustment().connect("value-changed", self.load_more)
        self.connect("unmap", self.on_unmap)
        self.connect("destroy", self.on_destroy)

    def on_unmap(self, _widget):
        self._generation += 1
        self._load_pending = False

    def on_destroy(self, _widget):
        self._generation += 1
        self._executor.shutdown(wait=False, cancel_futures=True)

    def parse_entry(self, line):
        clip_id, sep, preview = line.partition("\t")
        if not sep or not clip_id:
            return None
        match = self.BINARY_PATTERN.match(preview)
        if not match:
            label = preview.strip() or "Empty"
            if preview.startswith(("http://", "https://")):
                host = urlparse(preview.strip()).netloc
                if host:
                    label = host.removeprefix("www.")
            search = preview.casefold()
            return {
                "id": clip_id,
                "raw_line": line,
                "preview": preview,
                "is_binary": False,
                "is_image": False,
                "mime": None,
                "label": label,
                "tooltip": preview,
                "search": search,
            }
        meta = match.group(1)
        tokens = meta.split()
        fmt = next((t.lower() for t in tokens if t.lower() in self.IMAGE_MIMES), None)
        dims = next((t for t in tokens if re.fullmatch(r"\d+x\d+", t)), None)
        label = dims or (fmt.upper() if fmt else "Binary")
        return {
            "id": clip_id,
            "raw_line": line,
            "preview": preview,
            "is_binary": True,
            "is_image": fmt is not None,
            "mime": self.IMAGE_MIMES.get(fmt),
            "label": label,
            "tooltip": f"Image ({meta})" if fmt else f"Binary ({meta})",
            "search": f"{meta} image clipboard".casefold(),
        }

    def open(self):
        self._generation += 1
        self._load_pending = False
        self.entries = []
        self.empty.set_text("Clipboard history is empty")
        try:
            result = subprocess.run(
                ("cliphist", "list"), capture_output=True, text=True, timeout=2, check=True,
            )
            for line in result.stdout.splitlines():
                entry = self.parse_entry(line)
                if entry is not None:
                    self.entries.append(entry)
        except (OSError, subprocess.SubprocessError):
            self.empty.set_text("Clipboard history unavailable")
        if self.entries:
            active_ids = {entry["id"] for entry in self.entries}
            self._executor.submit(self.prune_disk_cache, active_ids)
        self.search.set_text("")
        self.filter_apps(self.search)
        self.search.grab_focus()

    def prune_disk_cache(self, active_ids):
        if not self.THUMB_DIR.is_dir():
            return
        try:
            files = list(self.THUMB_DIR.glob("*.png"))
            if len(files) <= self.DISK_CACHE_LIMIT:
                return
            for path in files:
                if path.stem not in active_ids:
                    path.unlink(missing_ok=True)
        except OSError:
            pass

    def filter_apps(self, entry):
        self._generation += 1
        self._load_pending = False
        self.selected = None
        for tile in self.tiles.get_children():
            tile.destroy()
        terms = entry.get_text().casefold().split()
        if terms and self.entries:
            self.empty.set_text("No matching clipboard entries")
        elif not self.entries and self.empty.get_text() != "Clipboard history unavailable":
            self.empty.set_text("Clipboard history is empty")
        self.matches = [item for item in self.entries if all(term in item["search"] for term in terms)]
        self.loaded = 0
        self.add_batch()
        tiles = self.visible_tiles()
        self.empty.set_visible(not tiles)
        self.select_tile(tiles[0] if tiles else None)
        self.stop_scroll_slide(0)

    def add_batch(self):
        batch = self.matches[self.loaded:self.loaded + self.BATCH_SIZE]
        self.loaded += len(batch)
        for item in batch:
            tile = self.clipboard_tile(item)
            self.tiles.pack_start(tile, False, False, 0)
            tile.show_all()

    def clipboard_tile(self, item):
        tile = Gtk.Button(width_request=84, focus_on_click=False, tooltip_text=item["tooltip"])
        tile.entry = item
        tile.get_accessible().set_name(item["label"])
        tile.connect("clicked", self.launch_app)
        tile.connect("button-press-event", self.item_menu)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=7, valign=Gtk.Align.CENTER)
        if item["is_image"]:
            artwork = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                              width_request=self.THUMB_WIDTH, height_request=self.THUMB_HEIGHT)
            artwork.get_style_context().add_class("clipboard-thumb-box")
            image = Gtk.Image(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
            cached = self.thumb_cache.get(item["id"])
            if cached is not None:
                image.set_from_pixbuf(cached)
            else:
                image.set_from_icon_name("image-x-generic", Gtk.IconSize.LARGE_TOOLBAR)
                image.set_pixel_size(30)
                self.load_thumbnail(item, image)
            artwork.add(image)
        elif item["is_binary"]:
            artwork = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                              width_request=self.THUMB_WIDTH, height_request=self.THUMB_HEIGHT)
            artwork.get_style_context().add_class("clipboard-thumb-box")
            icon = Gtk.Image.new_from_icon_name("application-octet-stream", Gtk.IconSize.LARGE_TOOLBAR)
            icon.set_pixel_size(30)
            artwork.add(icon)
        else:
            artwork = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER,
                              width_request=self.THUMB_WIDTH, height_request=self.THUMB_HEIGHT)
            artwork.get_style_context().add_class("clipboard-preview-box")
            snippet = Gtk.Label(
                label=item["preview"].strip(),
                xalign=0,
                yalign=0.5,
                wrap=True,
                wrap_mode=Pango.WrapMode.WORD_CHAR,
                lines=3,
                ellipsize=Pango.EllipsizeMode.END,
                max_width_chars=11,
                halign=Gtk.Align.FILL,
                valign=Gtk.Align.CENTER,
            )
            snippet.get_style_context().add_class("clipboard-preview")
            artwork.add(snippet)

        content.pack_start(artwork, False, False, 0)
        text = Gtk.Label(label=item["label"], ellipsize=Pango.EllipsizeMode.END, max_width_chars=10)
        content.pack_start(text, False, False, 0)
        tile.add(content)
        return tile

    def cache_thumbnail(self, clip_id, pixbuf):
        if len(self.thumb_cache) >= self.CACHE_LIMIT:
            self.thumb_cache.pop(next(iter(self.thumb_cache)))
        self.thumb_cache[clip_id] = pixbuf

    def decode_thumbnail_worker(self, item, image, generation):
        if self._generation != generation:
            return
        cache_path = self.THUMB_DIR / f"{item['id']}.png"
        pixbuf = None
        if cache_path.is_file():
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_file(str(cache_path))
            except GLib.Error:
                pixbuf = None
        if pixbuf is None:
            if self._generation != generation:
                return
            try:
                proc = subprocess.run(
                    ("cliphist", "decode", item["id"]),
                    capture_output=True,
                    timeout=3,
                    check=True,
                )
            except (OSError, subprocess.SubprocessError):
                return
            if not proc.stdout or self._generation != generation:
                return
            loader = GdkPixbuf.PixbufLoader()
            loader.connect(
                "size-prepared",
                lambda l, w, h: l.set_size(
                    max(1, round(w * min(self.THUMB_WIDTH / w, self.THUMB_HEIGHT / h, 1.0))),
                    max(1, round(h * min(self.THUMB_WIDTH / w, self.THUMB_HEIGHT / h, 1.0))),
                ) if w > 0 and h > 0 else None,
            )
            try:
                loader.write(proc.stdout)
                loader.close()
                pixbuf = loader.get_pixbuf()
            except GLib.Error:
                try:
                    loader.close()
                except GLib.Error:
                    pass
                return
            if pixbuf is None:
                return
            try:
                self.THUMB_DIR.mkdir(parents=True, exist_ok=True)
                pixbuf.savev(str(cache_path), "png", [], [])
            except (OSError, GLib.Error):
                pass

        if self._generation != generation:
            return

        def apply_thumbnail():
            self.cache_thumbnail(item["id"], pixbuf)
            if (self._generation == generation and
                    image.get_parent() is not None and not image.in_destruction()):
                image.set_from_pixbuf(pixbuf)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(apply_thumbnail)

    def load_thumbnail(self, item, image):
        self._executor.submit(self.decode_thumbnail_worker, item, image, self._generation)

    def load_more(self, adjustment):
        if (not self._load_pending and self.loaded < len(self.matches) and
                adjustment.get_upper() - adjustment.get_value() < 2 * adjustment.get_page_size()):
            self._load_pending = True
            generation = self._generation

            def append_next():
                self._load_pending = False
                if self._generation == generation and self.loaded < len(self.matches):
                    self.add_batch()
                return GLib.SOURCE_REMOVE

            GLib.idle_add(append_next)

    def move_selection(self, entry, event):
        if (event.state & Gdk.ModifierType.SHIFT_MASK) and event.keyval == Gdk.KEY_Delete:
            if self.selected is not None:
                self.delete_entry(self.selected)
            return True
        handled = super().move_selection(entry, event)
        if handled and self.selected is not None and self.loaded < len(self.matches):
            tiles = self.visible_tiles()
            if tiles and tiles.index(self.selected) >= len(tiles) - 4:
                self.add_batch()
        return handled

    def item_menu(self, tile, event):
        if event.button != Gdk.BUTTON_SECONDARY:
            return False
        menu = Gtk.Menu()
        copy_item = Gtk.MenuItem(label="Copy")
        copy_item.connect("activate", lambda _: self.launch_app(tile))
        delete_item = Gtk.MenuItem(label="Delete item")
        delete_item.connect("activate", lambda _: self.delete_entry(tile))
        wipe_item = Gtk.MenuItem(label="Clear history")
        wipe_item.connect("activate", lambda _: self.wipe_history())
        for menu_item in (copy_item, delete_item, wipe_item):
            menu.append(menu_item)
        menu.show_all()
        menu.popup_at_pointer(event)
        return True

    def delete_entry(self, tile):
        item = tile.entry
        try:
            subprocess.run(
                ("cliphist", "delete"),
                input=f"{item['raw_line']}\n".encode("utf-8"),
                capture_output=True,
                timeout=2,
                check=True,
            )
        except (OSError, subprocess.SubprocessError):
            self.error.set_text("Could not delete clipboard entry")
            self.error.show()
            return
        self.thumb_cache.pop(item["id"], None)
        (self.THUMB_DIR / f"{item['id']}.png").unlink(missing_ok=True)
        self.entries = [e for e in self.entries if e["id"] != item["id"]]
        self.filter_apps(self.search)

    def wipe_history(self):
        try:
            subprocess.run(("cliphist", "wipe"), capture_output=True, timeout=2, check=True)
        except (OSError, subprocess.SubprocessError):
            self.error.set_text("Could not clear clipboard history")
            self.error.show()
            return
        self.thumb_cache.clear()
        if self.THUMB_DIR.is_dir():
            for path in self.THUMB_DIR.glob("*.png"):
                path.unlink(missing_ok=True)
        self.entries = []
        self.filter_apps(self.search)

    def launch_app(self, tile):
        item = tile.entry
        try:
            decoder = Gio.Subprocess.new(
                ("cliphist", "decode", item["id"]),
                Gio.SubprocessFlags.STDOUT_PIPE,
            )
        except GLib.Error:
            self.error.set_text("Could not decode clipboard entry")
            self.error.show()
            return

        def decoded(command, result):
            try:
                ok, stdout, _ = command.communicate_finish(result)
            except GLib.Error:
                ok, stdout = False, None
            if not ok or stdout is None:
                self.error.set_text("Could not decode clipboard entry")
                self.error.show()
                return
            cmd = ("wl-copy", "--type", item["mime"]) if item["mime"] else ("wl-copy",)
            try:
                copier = Gio.Subprocess.new(cmd, Gio.SubprocessFlags.STDIN_PIPE)
            except GLib.Error:
                self.error.set_text("Could not copy clipboard entry")
                self.error.show()
                return

            def copied(copy_proc, copy_result):
                try:
                    ok_copy, _, _ = copy_proc.communicate_finish(copy_result)
                    if ok_copy and copy_proc.get_successful():
                        self.launched()
                        return
                except GLib.Error:
                    pass
                self.error.set_text("Could not copy clipboard entry")
                self.error.show()

            copier.communicate_async(stdout, None, copied)

        decoder.communicate_async(None, None, decoded)
