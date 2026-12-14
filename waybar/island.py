"""A custom GTK layer surface for the Waybar Dynamic Island layout."""

from calendar import Calendar
from datetime import date, datetime, timedelta
import json
import os
from math import ceil, exp, floor, pi, sin
from pathlib import Path
from random import Random
import signal
import sys
from shutil import which
from threading import Thread
from time import monotonic
from subprocess import SubprocessError

import cairo
import gi

gi.require_foreign("cairo")
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gdk, GdkPixbuf, Gio, GioUnix, GLib, GLibUnix, Gtk, GtkLayerShell, Pango, PangoCairo

import spotify_lyrics
from desktop_themes import THEMES, apply_theme, current_theme, wallpaper_theme_folder
from theme_transition import CssPaletteAnimator
from island_obs import ObsRecording
from island_vault import FileVault, VaultPage
from island_tray import TrayView, TrayWatcher
from island_launcher import AppLauncher, ClipboardPicker, EmojiPicker
from island_widgets import Countdown, microphone_in_use
from media_library import Artwork, NotchLyrics, PLAYER_FORMAT, available_tracks, duration_text
from system_icons import MusicDisc, draw_icon, notch_gradient, system_icon
from system_stats import (
    compact_cpu_model, cpu_model, cpu_temperature, cpu_usage, memory_stats, memory_temperature,
    merge_storage_temperatures, parse_nvidia_smi, parse_udisks2_drives,
    read_cpu_times, storage_temperatures, sysfs_gpu_stats,
)

CONFIG = Path(__file__).resolve().parent
ISLAND_TRANSPARENCY_STATE = Path(GLib.get_user_config_dir()) / "hypr/island-transparency-enabled"
NOTIFICATION_VOLUME = Path(GLib.get_user_state_dir()) / "waybar" / "notification-volume"
HOME = Path.home()
WALLPAPER_DIR = HOME / "Pictures/Wallpapers"
CLOSED_WIDTH = 136
FULLSCREEN_HOVER_HEIGHT = 4
CLOSED_SIDE_PADDING = 6
SCROLL_GLIDE_US = 55_000
STATUS_BADGE_SIZE = 36
STATUS_BADGE_GAP = -4
UPOWER_CHARGING = 1
OPEN_TOP_OFFSET = 6
ISLAND_MOTION_MS = 150
ISLAND_OPEN_MS = 260
ISLAND_SWITCH_MS = 240
ISLAND_DOCK_MS = 65
NOTIFICATION_DISSOLVE_US = 950_000
OPEN_WIDTH = 470
MEDIA_WIDTH = 356
MEDIA_ART_SIZE = 54
MEDIA_WAVE_HEIGHT = 38
CONTROL_WIDTH = 388
SIDE_PANEL_WIDTH = round(CONTROL_WIDTH * 0.8)
SIDE_PANEL_GAP = 10
SIDE_PANEL_SIDES = {"wifi": "left", "bluetooth": "right", "sink": "left", "source": "right"}
# Each pair describes travel into the island and back toward its trigger.
PANEL_TRANSITIONS = {
    "presets": (Gtk.StackTransitionType.SLIDE_RIGHT, Gtk.StackTransitionType.SLIDE_LEFT),
    "stats": (Gtk.StackTransitionType.SLIDE_LEFT, Gtk.StackTransitionType.SLIDE_RIGHT),
    "tray": (Gtk.StackTransitionType.SLIDE_LEFT, Gtk.StackTransitionType.SLIDE_RIGHT),
    "notifications": (Gtk.StackTransitionType.SLIDE_LEFT, Gtk.StackTransitionType.SLIDE_RIGHT),
    "wallpapers": (Gtk.StackTransitionType.SLIDE_RIGHT, Gtk.StackTransitionType.SLIDE_LEFT),
}
VERTICAL_PANEL_TRANSITION = (Gtk.StackTransitionType.SLIDE_DOWN, Gtk.StackTransitionType.SLIDE_UP)
RUNTIME = Path(GLib.get_user_runtime_dir()) / "waybar"
GESTURES = RUNTIME / "island-gestures"
BOUNDS = RUNTIME / "island-bounds"
COLUMNS = (("vault",), ("media",), ("clock", "timer"), ("controls",))
NOTCH_PAGES = ("vault", "media", "clock", "network")
CLOCK_COLUMN = 2
VAULT_WIDTH = 356
LAUNCHER_BUS = "io.github.DynamicIsland.Launcher"
LAUNCHER_PATH = "/io/github/DynamicIsland/Launcher"
INBOX_BUS = "org.freedesktop.Notifications"
INBOX_PATH = "/org/freedesktop/Notifications"
INBOX_INTERFACE = "io.github.DynamicIsland.Inbox"
SHOULDER = 16
SURFACE_WIDTH = max(932, CONTROL_WIDTH + 2 * (SIDE_PANEL_WIDTH + SIDE_PANEL_GAP))
AUDIO_ICONS = {
    "@DEFAULT_AUDIO_SINK@": ("audio-volume-high-symbolic", "audio-volume-muted-symbolic"),
    "@DEFAULT_AUDIO_SOURCE@": ("audio-input-microphone-symbolic", "microphone-sensitivity-muted-symbolic"),
}


PRESET_ICONS = (
    ("bass", "audio-speakers-symbolic"),
    ("tutorial", "media-playback-start-symbolic"),
    ("youtube", "media-playback-start-symbolic"),
    ("cinema", "video-x-generic-symbolic"),
    ("movie", "video-x-generic-symbolic"),
    ("clean", "audio-headphones-symbolic"),
    ("music", "audio-x-generic-symbolic"),
)


def run(*args, done=None, preserve_output=False):
    flags = Gio.SubprocessFlags.STDERR_SILENCE
    flags |= Gio.SubprocessFlags.STDOUT_PIPE if done else Gio.SubprocessFlags.STDOUT_SILENCE
    try:
        process = Gio.Subprocess.new(args, flags)
    except GLib.Error:
        if done:
            done("")
        return
    if done:
        def finished(proc, result):
            try:
                _, output, _ = proc.communicate_utf8_finish(result)
                if not proc.get_successful():
                    output = ""
                done(output if preserve_output else output.strip())
            except GLib.Error:
                done("")
        process.communicate_utf8_async(None, None, finished)
    else:
        process.wait_async(None, None)


def fullscreen_monitor_origins(output):
    """Return the logical origins of monitors showing a real fullscreen client."""
    decoder = json.JSONDecoder()
    monitors, end = decoder.raw_decode(output)
    clients = json.loads(output[end:])
    fullscreen = {
        (client["monitor"], client["workspace"]["id"])
        for client in clients
        if client["mapped"] and not client["hidden"] and client["fullscreen"] & 2
    }
    return {
        (monitor["x"], monitor["y"])
        for monitor in monitors
        if any((monitor["id"], monitor[key].get("id")) in fullscreen
               for key in ("activeWorkspace", "specialWorkspace"))
    }


def watch_fullscreen(on_change):
    """Sample compositor state on IPC events so workspace changes stay per monitor."""
    cancellable = Gio.Cancellable()
    signature = os.environ.get("HYPRLAND_INSTANCE_SIGNATURE")
    if not signature:
        return cancellable
    path = Path(GLib.get_user_runtime_dir()) / "hypr" / signature / ".socket2.sock"
    client = Gio.SocketClient()
    pending = False
    dirty = False
    events = {"fullscreen", "workspace", "workspacev2", "focusedmon", "focusedmonv2",
              "activespecial", "activespecialv2", "moveworkspace", "moveworkspacev2",
              "openwindow", "closewindow", "movewindow", "movewindowv2",
              "monitoradded", "monitoraddedv2", "monitorremoved", "monitorremovedv2", "configreloaded"}

    def refresh():
        nonlocal pending, dirty
        if cancellable.is_cancelled():
            return
        if pending:
            dirty = True
            return
        pending = True
        dirty = False

        def updated(output):
            nonlocal pending
            pending = False
            if cancellable.is_cancelled():
                return
            if dirty:
                refresh()
                return
            try:
                origins = fullscreen_monitor_origins(output)
            except (ValueError, KeyError, TypeError):
                return
            on_change(origins)

        run("timeout", "2", "hyprctl", "-j", "--batch", "monitors ; clients", done=updated)

    def read_event(stream, result):
        try:
            line, _ = stream.read_line_finish(result)
        except GLib.Error:
            return
        if line is None or cancellable.is_cancelled():
            return
        if line.partition(b">>")[0].decode("ascii", "ignore") in events:
            refresh()
        stream.read_line_async(GLib.PRIORITY_DEFAULT, cancellable, read_event)

    def connected(socket_client, result):
        try:
            connection = socket_client.connect_finish(result)
        except GLib.Error:
            refresh()
            return
        stream = Gio.DataInputStream.new(connection.get_input_stream())
        # The connection owns the underlying socket for the lifetime of the subscription.
        stream.connection = connection
        stream.read_line_async(GLib.PRIORITY_DEFAULT, cancellable, read_event)
        refresh()

    client.connect_async(Gio.UnixSocketAddress.new(str(path)), cancellable, connected)
    return cancellable


def label(text, style=None):
    widget = Gtk.Label(label=text, xalign=0)
    widget.set_ellipsize(Pango.EllipsizeMode.END)
    if style:
        widget.get_style_context().add_class(style)
    return widget


def button(text, action):
    widget = Gtk.Button(label=text)
    widget.connect("clicked", lambda _: action())
    return widget


class MonthCalendar(Gtk.Box):
    def __init__(self):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.get_style_context().add_class("month-calendar")
        self.selected = date.today()
        self.month = self.selected.replace(day=1)

        header = Gtk.Box(spacing=8)
        previous = button("‹", lambda: self.move_month(-1))
        previous.set_tooltip_text("Previous month")
        following = button("›", lambda: self.move_month(1))
        following.set_tooltip_text("Next month")
        for arrow in (previous, following):
            arrow.get_style_context().add_class("month-arrow")
        self.caption = label("", "month-caption")
        self.caption.set_xalign(0.5)
        header.pack_start(previous, False, False, 0)
        header.pack_start(self.caption, True, True, 0)
        header.pack_start(following, False, False, 0)
        self.pack_start(header, False, False, 0)

        weekdays = Gtk.Box(homogeneous=True, spacing=4)
        for day in ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"):
            weekdays.pack_start(Gtk.Label(label=day), True, True, 0)
        weekdays.get_style_context().add_class("calendar-weekdays")
        self.pack_start(weekdays, False, False, 0)

        self.days = Gtk.Grid(column_homogeneous=True, row_homogeneous=True,
                             column_spacing=4, row_spacing=4)
        self.pack_start(self.days, True, True, 0)
        self.render_month()

    def move_month(self, direction):
        offset = self.month.year * 12 + self.month.month - 1 + direction
        year, month = divmod(offset, 12)
        if 1 <= year <= 9999:
            self.month = date(year, month + 1, 1)
            self.render_month()

    def select(self, day):
        self.selected = day
        self.month = day.replace(day=1)
        self.render_month()

    def render_month(self):
        for widget in self.days.get_children():
            widget.destroy()
        self.caption.set_text(self.month.strftime("%B %Y"))
        today = date.today()
        weeks = Calendar(firstweekday=6).monthdatescalendar(self.month.year, self.month.month)
        for row, week in enumerate(weeks):
            for col, day in enumerate(week):
                cell = button(str(day.day), lambda value=day: self.select(value))
                cell.set_halign(Gtk.Align.CENTER)
                cell.set_valign(Gtk.Align.CENTER)
                cell.set_tooltip_text(day.strftime("%A, %d %B %Y"))
                style = cell.get_style_context()
                style.add_class("calendar-day")
                if day.month != self.month.month:
                    style.add_class("outside-month")
                if day == today:
                    style.add_class("today")
                if day == self.selected:
                    style.add_class("selected")
                self.days.attach(cell, col, row, 1, 1)
        self.days.show_all()


class NotchViewport(Gtk.Viewport):
    """Center the full panel behind the animated notch size."""

    width = None
    height = None
    lyric_width = None
    clip_radius = 0
    clip_top_corners = True

    def do_get_preferred_width(self):
        width = self.width if self.width is not None else self.lyric_width
        if width is not None:
            return width, width
        return Gtk.Viewport.do_get_preferred_width(self)

    def do_get_preferred_width_for_height(self, height):
        width = self.width if self.width is not None else self.lyric_width
        if width is not None:
            return width, width
        return Gtk.Viewport.do_get_preferred_width_for_height(self, height)

    def do_get_preferred_height(self):
        if self.height is not None:
            return self.height, self.height
        return Gtk.Viewport.do_get_preferred_height(self)

    def do_get_preferred_height_for_width(self, width):
        if self.height is not None:
            return self.height, self.height
        return Gtk.Viewport.do_get_preferred_height_for_width(self, width)

    def do_draw(self, cr):
        if self.clip_radius:
            allocation = self.get_allocation()
            w, h = allocation.width, allocation.height
            r = min(self.clip_radius, w / 2, h / 2)
            top_r = r if self.clip_top_corners else 0
            cr.save()
            if top_r > 0:
                cr.move_to(top_r, 0)
                cr.arc(w - top_r, top_r, top_r, -pi / 2, 0)
            else:
                cr.move_to(0, 0)
                cr.line_to(w, 0)
            cr.arc(w - r, h - r, r, 0, pi / 2)
            cr.arc(r, h - r, r, pi / 2, pi)
            if top_r > 0:
                cr.arc(top_r, top_r, top_r, pi, 3 * pi / 2)
            else:
                cr.line_to(0, 0)
            cr.close_path()
            cr.clip()
            result = Gtk.Viewport.do_draw(self, cr)
            cr.restore()
            return result
        return Gtk.Viewport.do_draw(self, cr)

    def set_motion_width(self, width):
        self.set_motion_size(width, None)

    def set_motion_size(self, width, height=None, clip_radius=0, clip_top_corners=True):
        if (self.width != width or self.height != height or
                self.clip_radius != clip_radius or self.clip_top_corners != clip_top_corners):
            self.width = width
            self.height = height
            self.clip_radius = clip_radius
            self.clip_top_corners = clip_top_corners
            self.queue_resize()
            self.queue_draw()

    def set_lyric_width(self, width):
        if self.lyric_width != width:
            self.lyric_width = width
            self.queue_resize()


def theme_preview(name):
    palette = THEMES[name]
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 308, 208)
    cr = cairo.Context(surface)

    def set_color(role):
        color = Gdk.RGBA()
        color.parse("#" + palette[role])
        Gdk.cairo_set_source_rgba(cr, color)

    set_color("base")
    cr.paint()
    roles = ("red", "green", "peach", "blue", "mauve", "teal")
    for index, role in enumerate(roles):
        set_color(role)
        cr.arc(154 + (index - (len(roles) - 1) / 2) * 30, 81, 11, 0, 2 * pi)
        cr.fill()

    title = PangoCairo.create_layout(cr)
    title.set_font_description(Pango.FontDescription.from_string("Sans 18px"))
    title.set_text(name, -1)
    title_width, _ = title.get_pixel_size()
    set_color("text")
    cr.move_to((308 - title_width) / 2, 139)
    PangoCairo.show_layout(cr, title)
    return Gdk.pixbuf_get_from_surface(surface, 0, 0, 308, 208)


class PreviewCarousel(Gtk.Box):
    def __init__(self, title, load_preview, apply, empty_message="", *, show_caption=True):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=7)
        self.title = title
        self.load_preview = load_preview
        self.apply = apply
        self.empty_message = empty_message
        self.previews = []
        self.focused_tile = None
        self.tick = None
        self.snap_timer = 0
        self.blur = 0.0
        self.target = 0.0
        self.cycle_length = 0
        self.loop_ready = False
        self.thumbnails = {}
        self.preview_requests = Gio.Cancellable()
        self.gallery = Gtk.Box(spacing=9)
        self.gallery.set_margin_start(248)
        self.gallery.set_margin_end(248)
        self.view = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.EXTERNAL,
            vscrollbar_policy=Gtk.PolicyType.NEVER,
        )
        self.view.set_size_request(650, -1)
        self.view.connect("unmap", lambda _: self.stop_slide())
        self.view.add(self.gallery)
        self.view.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.view.connect("scroll-event", self.scroll)
        self.position = self.view.get_hadjustment()
        self.position.connect("value-changed", self.update_strip)
        self.view.connect_after("size-allocate", self.center_loop)
        self.gallery.connect_after("size-allocate", self.center_loop)

        self.view.set_halign(Gtk.Align.CENTER)
        self.caption = Gtk.Label()
        self.caption.set_ellipsize(Pango.EllipsizeMode.END)
        self.caption.get_style_context().add_class("carousel-caption")
        self.pack_start(self.view, False, False, 0)
        if show_caption:
            self.pack_start(self.caption, False, False, 0)

    def populate(self, items, selected=None):
        self.stop_slide()
        self.cycle_length = 0
        self.loop_ready = False
        self.focused_tile = None
        self.previews.clear()
        self.preview_requests.cancel()
        self.preview_requests = Gio.Cancellable()
        self.thumbnails.clear()
        for child in self.gallery.get_children():
            child.destroy()
        self.position.set_value(0)

        self.start_index = items.index(selected) if selected in items else 0
        if len(items) > 1:
            cycle = items * ((len(items) + 4) // len(items))
            self.cycle_length = len(cycle)
            items = cycle * 3
        for item in items:
            thumbnail = Gtk.DrawingArea(width_request=154, height_request=104)
            tile = Gtk.Button(focus_on_click=False)
            tile.get_style_context().add_class("carousel-tile")
            tile.add(thumbnail)
            thumbnail.connect("draw", self.draw_preview, item, tile)
            title = f"Apply {self.title(item)}"
            tile.set_tooltip_text(title)
            tile.get_accessible().set_name(title)
            tile.connect("clicked", lambda _button, value=item: self.apply(value))
            self.gallery.pack_start(tile, False, False, 0)
            self.previews.append((item, thumbnail, tile))
        if not self.previews:
            self.gallery.pack_start(label(self.empty_message, "detail"), True, True, 0)
        self.gallery.show_all()
        self.update_strip(self.position)

    def period(self):
        if not self.cycle_length:
            return 0
        first = self.previews[0][2].get_allocation().x
        next_cycle = self.previews[self.cycle_length][2].get_allocation().x
        return next_cycle - first

    def center_loop(self, _view, _allocation):
        period = self.period()
        if period and not self.loop_ready:
            self.loop_ready = True
            selected = self.previews[self.cycle_length + self.start_index][2].get_allocation()
            centered = selected.x + (selected.width - self.position.get_page_size()) / 2
            self.position.set_value(period / 2 + (centered - period / 2) % period)
        self.update_strip(self.position)

    def update_strip(self, position):
        current = position.get_value()
        page = position.get_page_size()
        center = current + page / 2
        focused = None
        if self.previews:
            first = self.previews[0][2].get_allocation()
            stride = first.width + self.gallery.get_spacing()
            first_center = first.x + first.width / 2
            nearest = (center - first_center) / stride
            last_index = len(self.previews) - 1
            focused = self.previews[max(0, min(last_index, round(nearest)))]
            if page > 1 and first.width > 1:
                # Tiles have one fixed stride. Visit only the viewport and its preload margin.
                margin = (page / 2 + 2 * first.width) / stride
                start = max(0, ceil(nearest - margin))
                end = min(last_index, floor(nearest + margin))
                for index in range(start, end + 1):
                    item, thumbnail, _ = self.previews[index]
                    if self.load_preview is None and item not in self.thumbnails:
                        self.load_wallpaper_preview(item)
                    if abs(index - nearest) * stride <= page / 2 + first.width:
                        thumbnail.queue_draw()
        self.focused_tile = focused[2] if focused else None
        caption = self.title(focused[0]) if focused else ""
        if self.caption.get_text() != caption:
            self.caption.set_text(caption)

    def load_wallpaper_preview(self, item):
        self.thumbnails[item] = None
        requests = self.preview_requests

        def preview_ready(source, result):
            if requests.is_cancelled():
                return
            try:
                pixbuf = GdkPixbuf.Pixbuf.new_from_stream_finish(result)
                self.thumbnails[item] = Gdk.cairo_surface_create_from_pixbuf(pixbuf, 1, None)
            except GLib.Error:
                return
            self.update_strip(self.position)

        def file_opened(file, result):
            if requests.is_cancelled():
                return
            try:
                stream = file.read_finish(result)
            except GLib.Error:
                return
            GdkPixbuf.Pixbuf.new_from_stream_at_scale_async(
                stream, 308, 208, True, requests, preview_ready,
            )

        Gio.File.new_for_path(str(item)).read_async(GLib.PRIORITY_DEFAULT, requests, file_opened)

    def draw_preview(self, widget, cr, item, tile):
        if item not in self.thumbnails:
            if self.load_preview is None:
                self.load_wallpaper_preview(item)
            else:
                pixbuf = self.load_preview(item)
                self.thumbnails[item] = Gdk.cairo_surface_create_from_pixbuf(pixbuf, 1, None)
        preview = self.thumbnails[item]
        position = self.position
        bounds = tile.get_allocation()
        center = position.get_value() + position.get_page_size() / 2
        distance = abs(bounds.x + bounds.width / 2 - center)
        emphasis = max(0, 1 - distance / (bounds.width + self.gallery.get_spacing()))
        scale = 0.76 + emphasis * 0.24
        width = (widget.get_allocated_width() - 2) * scale
        height = (widget.get_allocated_height() - 2) * scale
        x = (widget.get_allocated_width() - width) / 2
        y = (widget.get_allocated_height() - height) / 2
        radius = 8
        cr.new_sub_path()
        for cx, cy, angle in ((x + width - radius, y + radius, -pi / 2),
                              (x + width - radius, y + height - radius, 0),
                              (x + radius, y + height - radius, pi / 2),
                              (x + radius, y + radius, pi)):
            cr.arc(cx, cy, radius, angle, angle + pi / 2)
        cr.close_path()
        if preview is None:
            _, surface = widget.get_style_context().lookup_color("mantle")
            Gdk.cairo_set_source_rgba(cr, surface)
            cr.fill_preserve()
        else:
            cr.save()
            cr.clip_preserve()
            image_scale = max(width / preview.get_width(), height / preview.get_height())
            cr.translate(x + (width - preview.get_width() * image_scale) / 2,
                         y + (height - preview.get_height() * image_scale) / 2)
            cr.scale(image_scale, image_scale)
            cr.set_source_surface(preview, 0, 0)
            cr.paint_with_alpha(0.60 + emphasis * 0.40)
            if self.blur > 0.5:
                for shift in (-0.5, 0.5):
                    cr.set_source_surface(preview, shift * self.blur / image_scale, 0)
                    cr.paint_with_alpha(0.17 * (0.60 + emphasis * 0.40))
            cr.restore()
        if tile is self.focused_tile:
            _, accent = widget.get_style_context().lookup_color("mauve")
            Gdk.cairo_set_source_rgba(cr, accent)
            cr.set_line_width(2)
            cr.stroke()
        return False

    def snap_position(self, value):
        period = self.period()
        if not period:
            return value
        stride = period / self.cycle_length
        first = self.previews[0][2].get_allocation()
        origin = first.x + first.width / 2 - self.position.get_page_size() / 2
        return origin + round((value - origin) / stride) * stride

    def snap(self):
        self.snap_timer = 0
        base = self.position.get_value() if self.tick is None else self.target
        self.glide(self.snap_position(base) - base)
        return GLib.SOURCE_REMOVE

    def stop_slide(self):
        if self.snap_timer:
            GLib.source_remove(self.snap_timer)
            self.snap_timer = 0
        if self.tick is not None:
            self.view.remove_tick_callback(self.tick)
            self.tick = None
        self.blur = 0.0
        if self.loop_ready:
            position = self.position
            position.set_value(self.snap_position(position.get_value()))

    def move(self, step):
        period = self.period()
        if period:
            stride = period / self.cycle_length
            base = self.position.get_value() if self.tick is None else self.target
            target = self.snap_position(base) + step * stride
            self.glide(target - base)

    def glide(self, distance):
        position = self.position
        current = position.get_value()
        base = current if self.tick is None else self.target
        period = self.period()
        if not period:
            return
        self.target = base + distance
        if not self.view.get_settings().get_property("gtk-enable-animations"):
            position.set_value(period / 2 + (self.target - period / 2) % period)
            return
        if self.tick is not None or abs(self.target - current) < 0.5:
            return
        last_frame = GLib.get_monotonic_time()

        def slide(_widget, clock):
            nonlocal last_frame
            frame = clock.get_frame_time()
            elapsed = max(0, frame - last_frame)
            last_frame = frame
            value = position.get_value()
            remaining = self.target - value
            settled = abs(remaining) < 0.5
            next_value = self.target if settled else value + remaining * (1 - exp(-elapsed / SCROLL_GLIDE_US))
            offset = ((next_value + period / 2) // period - 1) * period
            self.target -= offset
            self.blur = 0 if settled else min(10, abs(next_value - value) * 0.48)
            position.set_value(next_value - offset)
            if settled:
                self.tick = None
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE

        self.tick = self.view.add_tick_callback(slide)

    def scroll(self, _widget, event):
        if self.snap_timer:
            GLib.source_remove(self.snap_timer)
            self.snap_timer = 0
        if event.direction == Gdk.ScrollDirection.SMOOTH:
            if event.is_scroll_stop_event():
                self.snap()
                return True
            _, dx, dy = event.get_scroll_deltas()
            self.glide(90 * (dx if abs(dx) > abs(dy) else dy))
            self.snap_timer = GLib.timeout_add(115, self.snap)
        elif event.direction in (Gdk.ScrollDirection.LEFT, Gdk.ScrollDirection.UP):
            self.move(-1)
        elif event.direction in (Gdk.ScrollDirection.RIGHT, Gdk.ScrollDirection.DOWN):
            self.move(1)
        return True

class Island:
    def __init__(self, monitor, switch_theme, activate=None, vault=None):
        self.switch_theme = switch_theme
        self.activate = activate
        self.monitor = monitor
        self.fullscreen = False
        self.fullscreen_hover = False
        self.column_index = CLOCK_COLUMN
        self.row_index = [0] * len(COLUMNS)
        self.vault = vault if vault is not None else FileVault()
        self.gesture_offset = 0
        self.gesture_timer = 0
        self.caffeine_cookie = None
        self.timer_readout = None
        self.closing = False
        self.notch_motion = None
        self._notch_opening = False
        self.window = Gtk.Window()
        self.window.set_name("island-window")
        self.update_glass()
        GtkLayerShell.init_for_window(self.window)
        GtkLayerShell.set_namespace(self.window, "waybar-island")
        GtkLayerShell.set_monitor(self.window, monitor)
        GtkLayerShell.set_layer(self.window, GtkLayerShell.Layer.OVERLAY)
        # A stable layer surface prevents the compositor from resizing it on close.
        GtkLayerShell.set_anchor(self.window, GtkLayerShell.Edge.TOP, True)
        GtkLayerShell.set_anchor(self.window, GtkLayerShell.Edge.BOTTOM, True)
        GtkLayerShell.set_exclusive_zone(self.window, -1)
        self.window.connect("key-press-event", self.on_key_press)
        self.window.add_events(Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK)
        self.window.connect("enter-notify-event", self.fullscreen_pointer, True)
        self.window.connect("leave-notify-event", self.fullscreen_pointer, False)
        self.drag = Gtk.GestureDrag.new(self.window)
        self.drag.set_button(Gdk.BUTTON_PRIMARY)
        self.drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.drag.connect("drag-begin", self.begin_swipe)
        self.drag.connect("drag-update", self.update_swipe)
        self.drag.connect("drag-end", self.finish_swipe)

        self.dismiss_surface = Gtk.Window(name="island-dismiss")
        GtkLayerShell.init_for_window(self.dismiss_surface)
        GtkLayerShell.set_namespace(self.dismiss_surface, "waybar-island-dismiss")
        GtkLayerShell.set_monitor(self.dismiss_surface, monitor)
        GtkLayerShell.set_layer(self.dismiss_surface, GtkLayerShell.Layer.TOP)
        GtkLayerShell.set_exclusive_zone(self.dismiss_surface, -1)
        for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.BOTTOM,
                     GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.RIGHT):
            GtkLayerShell.set_anchor(self.dismiss_surface, edge, True)
        self.dismiss_surface.add_events(Gdk.EventMask.BUTTON_RELEASE_MASK)
        self.dismiss_surface.connect("button-release-event", self.dismiss)

        self.media_wave_window = Gtk.Window(name="island-media-waves")
        GtkLayerShell.init_for_window(self.media_wave_window)
        GtkLayerShell.set_namespace(self.media_wave_window, "waybar-island-media-waves")
        GtkLayerShell.set_monitor(self.media_wave_window, monitor)
        GtkLayerShell.set_layer(self.media_wave_window, GtkLayerShell.Layer.TOP)
        GtkLayerShell.set_exclusive_zone(self.media_wave_window, -1)
        for edge in (GtkLayerShell.Edge.TOP, GtkLayerShell.Edge.LEFT, GtkLayerShell.Edge.RIGHT):
            GtkLayerShell.set_anchor(self.media_wave_window, edge, True)
        self.media_wave_window.connect(
            "realize", lambda window: window.get_window().input_shape_combine_region(cairo.Region(), 0, 0),
        )
        self.media_waves = Gtk.DrawingArea(height_request=MEDIA_WAVE_HEIGHT)
        self.media_waves.connect("draw", self.draw_top_media_waves)
        self.media_wave_window.add(self.media_waves)
        self.media_wave_tick = None

        panel = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        panel.set_name("island")
        panel.set_size_request(CLOSED_WIDTH, -1)
        self.notch_panel = panel
        self.notch_viewport = NotchViewport()
        self.notch_viewport.set_name("island-motion-surface")
        self.notch_viewport.set_shadow_type(Gtk.ShadowType.NONE)
        self.notch_viewport.add(panel)
        self.notch_viewport.connect_after("size-allocate", self.center_notch_viewport)
        # Keep the compositor surface the same width while the visible notch changes size.
        surface = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        surface.set_size_request(SURFACE_WIDTH, -1)
        self.frame = Gtk.Overlay()
        self.window.add(self.frame)
        self.frame.add(surface)
        self.frame.connect("get-child-position", self.position_overlay)
        self.side_panels = {}
        self.side_arrows = {}
        self.float_gap = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN, transition_duration=ISLAND_MOTION_MS,
        )
        self.float_spacer = Gtk.Box(height_request=OPEN_TOP_OFFSET)
        self.float_gap.add(self.float_spacer)
        surface.pack_start(self.float_gap, False, False, 0)
        self.notch = Gtk.Box(halign=Gtk.Align.CENTER)
        self.notch.connect("size-allocate", self.update_input_region)
        # Extra space from the outgoing page belongs below the card.
        surface.pack_start(self.notch, False, False, 0)
        self.shoulders = []
        for right in (False, True):
            shoulder = Gtk.DrawingArea()
            self.shoulders.append(shoulder)
            shoulder.set_size_request(SHOULDER, -1)
            shoulder.connect("draw", self.draw_shoulder, right)
            if not right:
                self.notch.pack_start(shoulder, False, False, 0)
                self.notch.pack_start(self.notch_viewport, True, True, 0)
            else:
                self.notch.pack_end(shoulder, False, False, 0)

        title_button = Gtk.Button(halign=Gtk.Align.CENTER)
        self.title_button = title_button
        title_button.set_name("island-header")
        title_button.set_size_request(CLOSED_WIDTH, 42)
        title_button.get_accessible().set_name("Open or close Dynamic Island")
        title_button.connect("clicked", self.toggle)
        title_button.connect("button-press-event", self.notch_menu)
        title_row = Gtk.Box(spacing=7, halign=Gtk.Align.CENTER)
        self.timer_ring = Gtk.DrawingArea(width_request=14, height_request=14,
                                         valign=Gtk.Align.CENTER)
        self.timer_ring.set_no_show_all(True)
        title_row.pack_start(self.timer_ring, False, False, 0)
        self.clock = Gtk.Label(valign=Gtk.Align.CENTER)
        self.clock.set_name("island-clock")
        self.clock.connect("draw", self.draw_notch_text)
        title_row.pack_start(self.clock, False, False, 0)
        self.notch_status_state = {"dnd": False, "caffeine": False, "muted": False, "mic_muted": False}
        self.bluetooth_batteries = {}
        self.wireless_battery_pending = False
        self.status_popup = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.SLIDE_RIGHT, transition_duration=ISLAND_MOTION_MS,
        )
        self.open_side_popup = None
        self.status_popup.set_no_show_all(True)
        self.frame.add_overlay(self.status_popup)
        self.status_popup.connect("size-allocate", lambda *_: self.refresh_side_input())
        self.notch_status_badge = Gtk.Button(width_request=STATUS_BADGE_SIZE,
                                             height_request=STATUS_BADGE_SIZE)
        self.notch_status_badge.set_name("notch-status-badge")
        self.notch_status_badge.get_accessible().set_name("Active statuses")
        self.notch_status_badge.set_no_show_all(True)
        self.notch_status_badge.connect("clicked", lambda _: self.toggle_side_popup(self.status_popup))
        self.notch_status_badge.connect("size-allocate", lambda *_: self.refresh_side_input())
        self.notch_status_row = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER,
                                       margin_start=10, margin_end=10)
        self.notch_status_badge.add(self.notch_status_row)
        self.notch_status_row.show()
        self.frame.add_overlay(self.notch_status_badge)
        status_card = Gtk.Box(spacing=4, homogeneous=True, height_request=STATUS_BADGE_SIZE)
        status_card.set_name("notch-status-popup")
        self.status_popup.add(status_card)
        status_card.show()
        self.status_tiles = {}
        self.notch_status_icons = {}
        self.notch_visible_status = ()
        for key, title, icon_name, action in (
            ("dnd", "Turn off Do Not Disturb", None, self.toggle_dnd),
            ("caffeine", "Turn off Caffeine", "coffee", self.toggle_caffeine),
            ("muted", "Unmute speaker", "speaker-muted",
             lambda: self.unmute_status("@DEFAULT_AUDIO_SINK@")),
            ("mic_muted", "Unmute microphone", "mic-muted",
             lambda: self.unmute_status("@DEFAULT_AUDIO_SOURCE@")),
        ):
            icon = (system_icon(icon_name, size=16) if icon_name else
                    Gtk.Image.new_from_icon_name("notifications-disabled-symbolic", Gtk.IconSize.BUTTON))
            tile = Gtk.Button(tooltip_text=title)
            tile.get_accessible().set_name(title)
            tile.connect("clicked", lambda _, activate=action: activate())
            tile.add(icon)
            icon.show()
            tile.set_no_show_all(True)
            status_card.pack_start(tile, True, True, 0)
            self.status_tiles[key] = tile

            if icon_name:
                badge_icon = system_icon(icon_name, size=14 if key == "caffeine" else 16)
            else:
                badge_icon = Gtk.Image.new_from_icon_name("notifications-disabled-symbolic", Gtk.IconSize.MENU)
                badge_icon.set_pixel_size(14)
            self.notch_status_icons[key] = badge_icon
        self.mic_dot = Gtk.DrawingArea(valign=Gtk.Align.CENTER, width_request=18, height_request=18)
        self.mic_dot.set_name("island-mic-dot")
        self.mic_dot.set_tooltip_text("Microphone in use")
        self.mic_dot.set_no_show_all(True)
        self.mic_dot.connect("draw", self.draw_mic_dot)
        self.mic_dot.connect("map", self.start_mic_waves)
        self.mic_dot.connect("unmap", self.stop_mic_waves)
        self.mic_wave_tick = None
        title_row.pack_start(self.mic_dot, False, False, 0)
        title_row.reorder_child(self.mic_dot, 1)
        self.recording_readout = Gtk.Label(valign=Gtk.Align.CENTER)
        self.recording_readout.get_style_context().add_class("recording-readout")
        self.recording_readout.set_no_show_all(True)
        title_row.pack_start(self.recording_readout, False, False, 0)
        title_button.add(title_row)
        self.notch_pages = Gtk.Stack(hhomogeneous=False, vhomogeneous=False,
                                     margin_start=CLOSED_SIDE_PADDING, margin_end=CLOSED_SIDE_PADDING)
        self.notch_vault = self.notch_shortcut("Open File Vault", "vault", 0)
        vault_line = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
        vault_line.pack_start(Gtk.Image.new_from_icon_name("folder-open-symbolic", Gtk.IconSize.MENU),
                              False, False, 0)
        self.vault_notch_label = label("No files")
        vault_line.pack_start(self.vault_notch_label, False, False, 0)
        self.notch_vault.add(vault_line)
        self.notch_media = self.notch_shortcut("Open Media", "media", 1)
        self.notch_media.get_style_context().add_class("notch-media")
        self.notch_media.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        self.notch_media.connect("scroll-event", self.scroll_notch_media)
        self.notch_network = self.notch_shortcut("Open Control Center", "controls", 3)
        self.notch_network.get_style_context().add_class("notch-stats")
        media_line = Gtk.Box(spacing=6, halign=Gtk.Align.CENTER)
        self.notch_disc = MusicDisc(18)
        self.notch_track = label("No media")
        self.notch_lyric_fade_tick = 0
        self.notch_lyric_fade_progress = 0.0
        self.notch_lyric_outgoing = ""
        self.notch_note_tick = 0
        self.notch_lyrics = NotchLyrics(self.update_notch_media_text, run)
        self.notch_geometry_handler = self.monitor.connect("notify::geometry", self.resize_notch_media)
        self.resize_notch_media()
        self.notch_track.connect("draw", self.draw_notch_text)
        media_line.pack_start(self.notch_disc, False, False, 0)
        media_line.pack_start(self.notch_track, False, False, 0)
        self.notch_media.add(media_line)
        network_line = Gtk.Box(spacing=10, halign=Gtk.Align.CENTER)
        self.notch_speed = label("↓ …")
        self.notch_speed.set_xalign(0.5)
        self.notch_speed.set_ellipsize(Pango.EllipsizeMode.NONE)
        self.notch_speed.connect("draw", self.draw_notch_text)
        network_line.pack_start(self.notch_speed, False, False, 0)

        self.notch_cpu = label("…")
        self.notch_gpu = label("…")
        self.notch_cpu_box = self._notch_stat_item("cpu", self.notch_cpu)
        self.notch_gpu_box = self._notch_stat_item("gpu", self.notch_gpu)
        network_line.pack_start(self.notch_cpu_box, False, False, 0)
        network_line.pack_start(self.notch_gpu_box, False, False, 0)
        self.notch_network.add(network_line)
        self.notch_pages.add_named(self.notch_vault, "vault")
        self.notch_pages.add_named(self.notch_media, "media")
        self.notch_pages.add_named(title_button, "clock")
        self.notch_pages.add_named(self.notch_network, "network")
        self.notification_banner_timer = 0
        banner = Gtk.Button(width_request=300, height_request=54, halign=Gtk.Align.CENTER)
        banner.set_name("island-notification-banner")
        banner.get_accessible().set_name("Open notifications")
        banner.connect("clicked", lambda _: self.show_notifications())
        banner_row = Gtk.Box(spacing=9)
        banner_row.pack_start(system_icon("bell", size=22), False, False, 0)
        banner_text = self.column(0)
        banner_text.set_valign(Gtk.Align.CENTER)
        self.banner_title = label("", "banner-title")
        self.banner_message = label("", "banner-message")
        for line in (self.banner_title, self.banner_message):
            line.set_max_width_chars(28)
            banner_text.pack_start(line, False, False, 0)
        banner_row.pack_start(banner_text, True, True, 0)
        banner.add(banner_row)
        self.notification_banner = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.CROSSFADE, transition_duration=180,
        )
        self.notification_banner.set_no_show_all(True)
        self.notification_banner.add(banner)
        banner.show_all()
        self.frame.add_overlay(self.notification_banner)
        self.notification_banner.connect("size-allocate", lambda *_: self.refresh_side_input())
        self.collapsed_notch_page = "clock"
        self.notch_pages.set_visible_child_name(self.collapsed_notch_page)
        self.header_revealer = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN,
            transition_duration=ISLAND_SWITCH_MS,
            reveal_child=True,
        )
        self.header_revealer.add(self.notch_pages)
        panel.pack_start(self.header_revealer, False, False, 0)

        self.revealer = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN,
                                     transition_duration=ISLAND_MOTION_MS)
        self.revealer.set_no_show_all(True)
        panel.pack_start(self.revealer, False, False, 0)
        body = self.column(8)
        self.body = body
        self.notifications_control_height = None
        self.notifications_return_page = "clock"
        body.set_name("island-body")
        self.revealer.add(body)

        self.stack = Gtk.Stack(hhomogeneous=False, vhomogeneous=False, interpolate_size=True,
                               transition_duration=ISLAND_SWITCH_MS)
        self.inbox_state = {}
        self.expanded_notifications = set()
        self._clearing_inbox = False
        self._dismissing_notification = False
        self._clear_tick = None
        self._clear_canvas = None
        self.inbox_bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.inbox_subscription = self.inbox_bus.signal_subscribe(
            INBOX_BUS, INBOX_INTERFACE, "Changed", INBOX_PATH, None,
            Gio.DBusSignalFlags.NONE, self.inbox_changed,
        )
        self.audio_sliders = {}
        self.audio_level_icons = {}
        self.volume_timers = {}
        self.volume_pending = {}
        self.volume_inflight = set()
        self.volume_revision = {}
        self.audio_scroll_delta = {}
        self.gallery_theme = None
        self.wallpaper_open_timer = 0
        self._cpu_prev = read_cpu_times()
        self._notch_cpu_prev = self._cpu_prev
        self._gpu_inflight = False
        self._storage_inflight = False
        self._udisks_drives = []
        self._nvidia_smi = which("nvidia-smi")
        try:
            self.system_bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        except GLib.Error:
            self.system_bus = None
        body.set_size_request(OPEN_WIDTH, -1)
        self.app_launcher = AppLauncher(lambda: self.dismiss(None, None))
        self.emoji_picker = EmojiPicker(lambda: self.dismiss(None, None))
        self.clipboard_picker = ClipboardPicker(lambda: self.dismiss(None, None))
        self.vault_page = VaultPage(self.vault, self.set_vault_drag_active)
        self.vault.enable_drop(
            self.notch, lambda message: run("notify-send", "File Vault", message),
            on_hover=self.open_vault_for_drop,
        )
        self.vault_listener = self.vault.connect("changed", self.update_vault_notch)
        pages = {
            "vault": self.vault_page,
            "clock": self.clock_page(),
            "timer": Countdown(
                lambda: run("notify-send", "Island timer", "Time is up"),
                self.update_timer_readout, self.timer_ring,
            ),
            "media": self.media(),
            "controls": self.minimal_controls(),
            "notifications": self.notifications(),
            "theme": self.theme_page(),
            "wallpapers": self.wallpapers(),
            "launcher": self.app_launcher,
            "emoji": self.emoji_picker,
            "clipboard": self.clipboard_picker,
        }
        for key, page in pages.items():
            if key not in {"vault", "notifications", "theme", "wallpapers", "launcher", "emoji", "clipboard"}:
                page.get_style_context().add_class("minimal-page")
            self.stack.add_named(page, key)
        body.pack_start(self.stack, False, False, 0)
        self.stack.set_visible_child_name("clock")
        self.obs_recording = ObsRecording(self.update_obs_recording)
        self.stack.connect("notify::visible-child-name", self.update_clock_view)
        self.stack.connect("notify::transition-running", self.update_stack_trail)
        self.revealer.connect("notify::reveal-child", self.update_clock_view)
        body.show_all()
        self.window.show_all()
        self.update_vault_notch()
        self.window.connect("destroy", self.stop_refresh)
        self.refresh_clock()
        self.clock_timer = GLib.timeout_add_seconds(1, self.refresh_clock)
        self.refresh_notch_network()
        self.refresh_notch_stats()
        self.refresh_settings()
        self.refresh_audio("@DEFAULT_AUDIO_SINK@")
        self.refresh_audio("@DEFAULT_AUDIO_SOURCE@")
        self.refresh_microphone()
        self.mic_timer = GLib.timeout_add_seconds(1, self.refresh_microphone)
        self.refresh_wireless_batteries()
        self.panel_timer = GLib.timeout_add_seconds(2, self.refresh_panel)
        self.media_subscription = self.inbox_bus.signal_subscribe(
            None, "org.freedesktop.DBus.Properties", "PropertiesChanged",
            "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player",
            Gio.DBusSignalFlags.NONE, self.media_changed,
        )
        self.media_seek_subscription = self.inbox_bus.signal_subscribe(
            None, "org.mpris.MediaPlayer2.Player", "Seeked",
            "/org/mpris/MediaPlayer2", None,
            Gio.DBusSignalFlags.NONE, lambda *_: self.refresh_media(),
        )
        self.refresh_media()

    def update_vault_notch(self, *_args):
        count = len(self.vault.paths)
        caption = f"{count} file" if count == 1 else f"{count} files" if count else "No files"
        self.vault_notch_label.set_text(caption)

    def open_vault_for_drop(self):
        if not self.closing and not self.revealer.get_reveal_child():
            self.toggle(None, open_page="vault", keyboard_mode=GtkLayerShell.KeyboardMode.ON_DEMAND)

    def set_vault_drag_active(self, dragging):
        # The outside-click layer must release input so destination apps can receive the drag.
        self.dismiss_surface.set_visible(not dragging and self.revealer.get_reveal_child()
                                         and not self.closing)

    def resize_notch_media(self, *_args):
        # Let GTK measure short titles at their natural width and ellipsize long ones.
        monitor_width = self.monitor.get_geometry().width
        self.notch_track.set_max_width_chars(min(64, max(18, monitor_width // 30)))

    def notch_shortcut(self, title, page, column):
        entry = Gtk.Button(width_request=CLOSED_WIDTH, height_request=42, halign=Gtk.Align.CENTER)
        entry.get_style_context().add_class("notch-shortcut")
        entry.get_accessible().set_name(title)

        def activate(_button):
            if self.closing:
                return
            already_open = self.revealer.get_reveal_child()
            if not already_open:
                if page == "vault":
                    self.notch_pages.set_visible_child_name("vault")
                self.toggle(None)
            self.column_index = column
            self.switch_island_page(page, Gtk.StackTransitionType.NONE, animate_size=already_open)
            self.refresh_panel()

        entry.connect("clicked", activate)
        return entry

    def refresh_notch_network(self):
        def update(output):
            try:
                data = json.loads(output)
                speed = data["text"].split(maxsplit=1)[1]
            except (ValueError, KeyError, IndexError):
                speed = "N/A"
            self.notch_speed.set_text(f"↓ {speed}")

        run(str(CONFIG / "scripts/network-speed.sh"), done=update)
        if self.notch_pages.get_visible_child_name() == "network":
            self.refresh_notch_stats()

    def _notch_stat_item(self, icon_kind, value_label):
        box = Gtk.Box(spacing=5, valign=Gtk.Align.CENTER)
        icon = system_icon(icon_kind, size=18)
        value_label.set_xalign(0.5)
        value_label.set_ellipsize(Pango.EllipsizeMode.NONE)
        value_label.connect("draw", self.draw_notch_text)
        box.pack_start(icon, False, False, 0)
        box.pack_start(value_label, False, False, 0)
        box.show_all()
        box.set_no_show_all(True)
        box.hide()
        return box

    @staticmethod
    def _format_notch_stat(usage, temp):
        parts = []
        if usage is not None:
            parts.append(f"{usage:.0f}%")
        if temp is not None:
            parts.append(f"{temp:.0f}°C")
        return " ".join(parts)

    def refresh_notch_stats(self):
        curr_cpu = read_cpu_times()
        cpu_pct = cpu_usage(self._notch_cpu_prev, curr_cpu)
        if curr_cpu is not None:
            self._notch_cpu_prev = curr_cpu
        cpu_text = self._format_notch_stat(cpu_pct, cpu_temperature())
        if cpu_text:
            self.notch_cpu.set_text(cpu_text)
            self.notch_cpu_box.show()
        else:
            self.notch_cpu_box.hide()
        self._query_gpu_stats(self._apply_notch_gpu)

    def _apply_notch_gpu(self, _name, usage, temp):
        gpu_text = self._format_notch_stat(usage, temp)
        if gpu_text:
            self.notch_gpu.set_text(gpu_text)
            self.notch_gpu_box.show()
        else:
            self.notch_gpu_box.hide()

    def fullscreen_pointer(self, _window, event, inside):
        if (self.fullscreen and event.mode == Gdk.CrossingMode.NORMAL
                and event.detail != Gdk.NotifyType.INFERIOR):
            self.fullscreen_hover = inside
            self.update_fullscreen_visibility()
        return False

    def set_fullscreen(self, fullscreen):
        if self.fullscreen == fullscreen:
            return
        self.fullscreen = fullscreen
        self.fullscreen_hover = False
        if fullscreen:
            self.hide_notification_banner()
            self.set_side_popup(None)
            if self.revealer.get_reveal_child():
                self.toggle(None)
        self.set_top_media_waves(any(track.status == "Playing" for track in self.media_tracks))
        self.update_fullscreen_visibility()

    def update_fullscreen_visibility(self):
        hidden = self.fullscreen and not (self.fullscreen_hover or self.revealer.get_reveal_child())
        self.frame.set_opacity(0 if hidden else 1)
        self.refresh_side_input()

    def update_input_region(self, notch, allocation):
        surface = self.window.get_window()
        if surface is not None:
            if self.fullscreen and self.frame.get_opacity() == 0:
                width = CLOSED_WIDTH + 2 * SHOULDER
                left = (self.window.get_allocated_width() - width) // 2
                region = cairo.Region(cairo.RectangleInt(left, 0, width, FULLSCREEN_HOVER_HEIGHT))
                surface.input_shape_combine_region(region, 0, 0)
                return
            location = notch.translate_coordinates(self.window, 0, 0)
            if location is None:
                return
            x, y = location
            bounds = cairo.RectangleInt(x, y, allocation.width, allocation.height)
            region = cairo.Region()
            if not self.notification_banner.get_visible():
                region.union(bounds)
            for key, popup in self.side_panels.items():
                if not popup.get_reveal_child():
                    continue
                popup_x = self.side_panel_x(key, x, allocation.width)
                height = popup.get_allocated_height()
                if height > 1:
                    region.union(cairo.RectangleInt(popup_x, y, SIDE_PANEL_WIDTH, height))
            for widget in (self.notch_status_badge, self.status_popup, self.notification_banner):
                if not widget.get_visible():
                    continue
                location = widget.translate_coordinates(self.window, 0, 0)
                if location is not None:
                    region.union(cairo.RectangleInt(*location, widget.get_allocated_width(),
                                                    widget.get_allocated_height()))
            surface.input_shape_combine_region(region, 0, 0)
            if self.revealer.get_reveal_child() and not self.closing:
                monitor = self.monitor.get_geometry()
                origin = monitor.x + (monitor.width - self.window.get_allocated_width()) // 2
                BOUNDS.write_text(f"{origin + x} {monitor.y + y} {allocation.width} {allocation.height}")

    def update_glass(self):
        style = self.window.get_style_context()
        if ISLAND_TRANSPARENCY_STATE.is_file():
            style.add_class("island-glass")
        else:
            style.remove_class("island-glass")
        self.window.queue_draw()

    def draw_shoulder(self, widget, cr, right):
        _, color = widget.get_style_context().lookup_color("island_notch")
        if right:
            cr.translate(SHOULDER, 0)
            cr.scale(-1, 1)
        size = SHOULDER
        cr.move_to(0, 0)
        cr.line_to(size, 0)
        cr.line_to(size, size)
        cr.curve_to(size, size * 0.42, size * 0.58, 0, 0, 0)
        cr.close_path()
        Gdk.cairo_set_source_rgba(cr, color)
        cr.fill()
        return False

    def notch_menu(self, widget, event):
        if event.button != Gdk.BUTTON_SECONDARY:
            return False
        menu = Gtk.Menu()
        for key, caption in (("theme", "Desktop theme"), ("wallpapers", "Wallpapers"),
                             ("notifications", "Notifications")):
            item = Gtk.MenuItem(label=caption)
            item.connect("activate", lambda _, page=key: self.open_auxiliary(page))
            menu.append(item)
        menu.show_all()
        menu.popup_at_widget(widget, Gdk.Gravity.SOUTH, Gdk.Gravity.NORTH, event)
        return True

    def open_auxiliary(self, key):
        if key == "wallpapers" and (not self.revealer.get_reveal_child() or
                                    self.stack.get_visible_child_name() != key):
            self.wallpaper_return_page = (
                self.stack.get_visible_child_name() if self.revealer.get_reveal_child() else "clock"
            )
        if key == "notifications":
            opened = self.revealer.get_reveal_child()
            current = self.stack.get_visible_child_name()
            if not opened or current != key:
                self.notifications_return_page = current if opened else "clock"
                self.notifications_control_height = (
                    self.body.get_allocated_height()
                    if self.notifications_return_page == "controls" else None
                )
        already_open = self.revealer.get_reveal_child()
        if not already_open:
            self.toggle(None)
        transition = PANEL_TRANSITIONS.get(key, VERTICAL_PANEL_TRANSITION)[0]
        if not already_open:
            # The whole notch animates when launching a page from the collapsed state.
            transition = Gtk.StackTransitionType.NONE
        self.switch_island_page(key, transition, animate_size=already_open)
        if key == "wallpapers" and not self.wallpaper_open_timer:
            self.wallpaper_open_timer = GLib.timeout_add(
                ISLAND_MOTION_MS + ISLAND_DOCK_MS, self.load_wallpapers_after_open,
            )
        if key == "notifications":
            self.refresh_inbox()

    @staticmethod
    def update_stack_trail(stack, _property):
        style = stack.get_style_context()
        if stack.get_transition_running():
            style.add_class("motion-trail")
        else:
            style.remove_class("motion-trail")

    def _stop_notch_motion(self):
        viewport = self.notch_viewport
        if self.notch_motion is not None:
            viewport.remove_tick_callback(self.notch_motion)
            self.notch_motion = None
        self._notch_opening = False
        viewport.get_style_context().remove_class("morphing")
        viewport.get_style_context().remove_class("switching")
        panel_style = self.notch_panel.get_style_context()
        panel_style.remove_class("morphing")
        panel_style.remove_class("switching")
        panel_style.remove_class("motion-trail")
        self.body.set_opacity(1)

    def _target_panel_size(self, key):
        body_width, body_height = self.body.get_size_request()
        body_style = self.body.get_style_context()
        padding = body_style.get_padding(body_style.get_state())
        child = self.stack.get_child_by_name(key)
        _, child_nat_w = child.get_preferred_width()
        target_w = max(CLOSED_WIDTH, body_width, child_nat_w + padding.left + padding.right)
        inner_w = max(1, target_w - padding.left - padding.right)
        _, child_h = child.get_preferred_height_for_width(inner_w)
        content_h = max(body_height, child_h + padding.top + padding.bottom)
        header_h = (
            self.notch_pages.get_preferred_height_for_width(target_w)[1]
            if self.header_revealer.get_reveal_child() else 0
        )
        return target_w, header_h + content_h

    def _animate_island_resize(self, start_width, start_height, target_size, duration=ISLAND_SWITCH_MS,
                               resize_height=True):
        viewport = self.notch_viewport
        viewport.set_motion_size(
            start_width, start_height if resize_height else None,
            clip_radius=24, clip_top_corners=True,
        )
        viewport.get_style_context().add_class("switching")
        self.notch_panel.get_style_context().add_class("switching")
        started = GLib.get_monotonic_time()

        def resize(_widget, clock):
            elapsed = max(0, (clock.get_frame_time() - started) / 1000)
            progress = max(0, min(1, elapsed / duration))
            stack_running = resize_height and self.stack.get_transition_running()
            if progress >= 1 and (not stack_running or elapsed >= duration + 40):
                self.notch_motion = None
                viewport.set_motion_size(None)
                viewport.get_style_context().remove_class("switching")
                self.notch_panel.get_style_context().remove_class("switching")
                if self.stack.get_visible_child_name() != "controls":
                    self.control_pages.set_visible_child_full("overview", Gtk.StackTransitionType.NONE)
                return GLib.SOURCE_REMOVE
            target_width, target_height = target_size()
            eased = 1 - (1 - progress) ** 3
            width = round(start_width + (target_width - start_width) * eased)
            height = (
                round(start_height + (target_height - start_height) * eased)
                if resize_height else None
            )
            viewport.set_motion_size(width, height, clip_radius=24, clip_top_corners=True)
            return GLib.SOURCE_CONTINUE

        self.notch_motion = viewport.add_tick_callback(resize)

    def switch_island_page(self, key, transition, animate_size=True):
        if self.closing or self.stack.get_visible_child_name() == key:
            return
        viewport = self.notch_viewport
        if not animate_size:
            self.stack.set_visible_child_full(key, transition)
            return

        start_width = viewport.get_allocated_width()
        start_height = viewport.get_allocated_height()
        self._stop_notch_motion()
        animate = (
            start_width > 1 and start_height > 1
            and viewport.get_settings().get_property("gtk-enable-animations")
        )
        if not animate:
            viewport.set_motion_size(None)
            self.header_revealer.set_transition_duration(0)
            self.stack.set_visible_child_full(key, Gtk.StackTransitionType.NONE)
            return

        viewport.set_motion_size(start_width, start_height, clip_radius=24, clip_top_corners=True)
        self.header_revealer.set_transition_duration(ISLAND_SWITCH_MS)
        self.stack.set_transition_duration(ISLAND_SWITCH_MS)
        self.stack.set_visible_child_full(key, transition)
        self._animate_island_resize(
            start_width, start_height, lambda: self._target_panel_size(key), ISLAND_SWITCH_MS,
        )

    def return_from_auxiliary(self, page, destination):
        self.switch_island_page(destination, PANEL_TRANSITIONS[page][1])
        self.refresh_panel()

    def open_app_launcher(self, page="launcher"):
        if self.closing:
            GLib.timeout_add(150, self.open_app_launcher, page)
            return GLib.SOURCE_REMOVE
        self.open_auxiliary(page)
        self.stack.get_visible_child().open()
        return GLib.SOURCE_REMOVE

    def begin_swipe(self, gesture, _x, _y):
        self.swiping = False
        event = gesture.get_last_event(gesture.get_current_sequence())
        widget = Gtk.get_event_widget(event) if event else None
        while widget is not None and widget is not self.window:
            if (isinstance(widget, (Gtk.Range, Gtk.Editable)) or
                    widget.get_style_context().has_class("timer-wheel") or
                    widget.get_style_context().has_class("vault-drag-source")):
                gesture.set_state(Gtk.EventSequenceState.DENIED)
                return
            widget = widget.get_parent()
        if self.closing or (self.revealer.get_reveal_child() and
                            self.stack.get_visible_child_name() in {"theme", "notifications", "wallpapers", "launcher", "emoji", "clipboard"}):
            gesture.set_state(Gtk.EventSequenceState.DENIED)

    def update_swipe(self, gesture, dx, dy):
        if not self.revealer.get_reveal_child() and abs(dy) > abs(dx):
            return
        if not self.swiping and max(abs(dx), abs(dy)) >= 24:
            self.swiping = gesture.set_state(Gtk.EventSequenceState.CLAIMED)

    def finish_swipe(self, _gesture, dx, dy):
        if not self.swiping or max(abs(dx), abs(dy)) < 24:
            return
        if not self.revealer.get_reveal_child():
            if abs(dx) >= abs(dy):
                self.swipe_notch(1 if dx < 0 else -1)
            return
        if abs(dx) >= abs(dy):
            self.navigate("right" if dx < 0 else "left")
        else:
            self.navigate("down" if dy < 0 else "up")

    def swipe_notch(self, step):
        self.hide_notification_banner()
        pages = NOTCH_PAGES
        current = self.notch_pages.get_visible_child_name()
        index = pages.index(current)
        target = pages[max(0, min(len(pages) - 1, index + step))]
        if target == current:
            return

        viewport = self.notch_viewport
        start_width = viewport.get_allocated_width()
        self._stop_notch_motion()
        animate = start_width > 1 and viewport.get_settings().get_property("gtk-enable-animations")
        duration = ISLAND_SWITCH_MS
        transition = Gtk.StackTransitionType.NONE
        if animate:
            viewport.set_motion_size(start_width, None, clip_radius=24, clip_top_corners=False)
            transition = Gtk.StackTransitionType.SLIDE_LEFT if step > 0 else Gtk.StackTransitionType.SLIDE_RIGHT
        else:
            viewport.set_motion_size(None)
        self.collapsed_notch_page = target
        self.notch_pages.set_transition_duration(duration)
        self.notch_pages.set_visible_child_full(target, transition)
        if target == "network":
            self.refresh_notch_network()
            self.refresh_notch_stats()
        if not animate:
            return

        shortcut = self.notch_pages.get_child_by_name(target)
        started = GLib.get_monotonic_time()

        def resize(_widget, clock):
            elapsed = max(0, (clock.get_frame_time() - started) / 1000)
            progress = max(0, min(1, elapsed / duration))
            if progress >= 1:
                self.notch_motion = None
                viewport.set_motion_size(None)
                return GLib.SOURCE_REMOVE
            destination = shortcut.get_preferred_width()[1] + 2 * CLOSED_SIDE_PADDING
            eased = 1 - (1 - progress) ** 3
            viewport.set_motion_size(
                round(start_width + (destination - start_width) * eased), None,
                clip_radius=24, clip_top_corners=False,
            )
            return GLib.SOURCE_CONTINUE

        self.notch_motion = viewport.add_tick_callback(resize)

    def navigate(self, direction):
        if self.closing:
            return
        if direction in {"left", "right"}:
            step = -1 if direction == "left" else 1
            self.column_index = max(0, min(len(COLUMNS) - 1, self.column_index + step))
        else:
            step = -1 if direction == "up" else 1
            index = self.column_index
            if self.stack.get_visible_child_name() == "media":
                self.cycle_media(-step)
                return
            if self.stack.get_visible_child_name() == "controls" and direction == "up":
                self.show_notifications()
                return
            if self.stack.get_visible_child_name() == "vault":
                return
            if len(COLUMNS[index]) == 1:
                self.navigate("right" if index == 0 else "left")
                return
            self.row_index[index] = (self.row_index[index] + step) % len(COLUMNS[index])
        key = COLUMNS[self.column_index][self.row_index[self.column_index]]
        if key == self.stack.get_visible_child_name():
            return
        transitions = {
            "left": Gtk.StackTransitionType.SLIDE_RIGHT,
            "right": Gtk.StackTransitionType.SLIDE_LEFT,
            "up": Gtk.StackTransitionType.SLIDE_DOWN,
            "down": Gtk.StackTransitionType.SLIDE_UP,
        }
        self.switch_island_page(key, transitions[direction])
        self.refresh_panel()
        if key == "controls":
            self.refresh_presets()

    def read_gestures(self):
        if not self.revealer.get_reveal_child():
            return GLib.SOURCE_CONTINUE
        if GESTURES.exists():
            with GESTURES.open() as events:
                events.seek(self.gesture_offset)
                for direction in events.read().splitlines():
                    if direction in {"left", "right", "up", "down"}:
                        self.navigate(direction)
                self.gesture_offset = events.tell()
        return GLib.SOURCE_CONTINUE

    def clock_page(self):
        page = self.column(6)
        page.get_style_context().add_class("clock-page")
        self.week = Gtk.Box(spacing=8, homogeneous=True, halign=Gtk.Align.CENTER)
        self.week_date = None
        strip = Gtk.ToggleButton(halign=Gtk.Align.CENTER)
        strip.get_style_context().add_class("date-strip")
        strip.get_accessible().set_name("Show or hide the full month calendar")
        strip.set_tooltip_text("Show or hide the full month calendar")
        strip.add(self.week)
        page.pack_start(strip, False, False, 0)
        self.calendar_revealer = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN, transition_duration=ISLAND_SWITCH_MS,
        )
        self.month_calendar = MonthCalendar()
        self.calendar_revealer.add(self.month_calendar)
        page.pack_start(self.calendar_revealer, False, False, 0)
        self.calendar_button = strip
        strip.connect("toggled", self.toggle_calendar)
        return page

    def toggle_calendar(self, button):
        opening = button.get_active()
        if opening:
            self.month_calendar.select(date.today())
        viewport = self.notch_viewport
        start_width = viewport.get_allocated_width()
        start_height = viewport.get_allocated_height()
        animate = (
            self.revealer.get_reveal_child() and not self._notch_opening and not self.closing
            and start_width > 1 and viewport.get_settings().get_property("gtk-enable-animations")
        )
        if animate:
            self._stop_notch_motion()
            viewport.set_motion_size(start_width, None, clip_radius=24, clip_top_corners=True)
        self.calendar_revealer.set_transition_duration(ISLAND_SWITCH_MS if animate else 0)
        self.calendar_revealer.set_reveal_child(opening)
        self.update_clock_view()
        if animate:
            self._animate_island_resize(
                start_width, start_height, lambda: self._target_panel_size("clock"),
                ISLAND_SWITCH_MS, resize_height=False,
            )

    def update_clock_view(self, *_args):
        if self.closing:
            return
        page = self.stack.get_visible_child_name()
        clock_page = page == "clock"
        expanded_clock = clock_page and self.revealer.get_reveal_child()
        control_notifications = page == "notifications" and self.notifications_control_height is not None
        show_header = not self.revealer.get_reveal_child() or (
            page not in {"vault", "timer", "media", "controls", "wallpapers", "launcher", "emoji", "clipboard"} and not control_notifications
        )
        self.title_button.show()
        self.notch_pages.show()
        instant_header = not self.revealer.get_reveal_child() or self._notch_opening
        self.header_revealer.set_transition_duration(0 if instant_header else ISLAND_SWITCH_MS)
        self.header_revealer.set_reveal_child(show_header)
        notch_padding = 0 if self.revealer.get_reveal_child() else CLOSED_SIDE_PADDING
        self.notch_pages.set_margin_start(notch_padding)
        self.notch_pages.set_margin_end(notch_padding)
        if show_header:
            header = "clock" if self.revealer.get_reveal_child() else self.collapsed_notch_page
            self.notch_pages.set_visible_child_full(header, Gtk.StackTransitionType.NONE)
        compact_clock = expanded_clock and not self.calendar_button.get_active()
        if show_header:
            self.title_button.set_margin_top(21 if compact_clock else 0)
        body_style = self.body.get_style_context()
        panel_style = self.notch_panel.get_style_context()
        if page == "controls" and self.revealer.get_reveal_child():
            panel_style.add_class("control-layout")
        else:
            panel_style.remove_class("control-layout")
            self.close_side_panels()
            if not self.stack.get_transition_running():
                self.control_pages.set_visible_child_full("overview", Gtk.StackTransitionType.NONE)
        if page == "media":
            body_style.add_class("compact-media")
        else:
            body_style.remove_class("compact-media")
        if show_header:
            body_style.remove_class("centered-page")
        else:
            body_style.add_class("centered-page")
        if compact_clock:
            body_style.add_class("compact-clock")
        else:
            body_style.remove_class("compact-clock")
        if show_header:
            style = self.clock.get_style_context()
            if expanded_clock:
                style.add_class("expanded-clock")
            else:
                style.remove_class("expanded-clock")
        if page != "timer":
            self.stack.get_child_by_name("timer").close_picker()
        width = OPEN_WIDTH
        if clock_page:
            width = 350 if self.calendar_button.get_active() else 304
        elif page == "timer":
            width = 338
        elif page == "media":
            width = MEDIA_WIDTH
        elif page == "vault":
            width = VAULT_WIDTH
        elif page in {"launcher", "emoji", "clipboard"}:
            width = min(760, self.monitor.get_geometry().width - 24)
        elif page == "controls" or control_notifications:
            width = CONTROL_WIDTH
        height = self.notifications_control_height if control_notifications else -1
        self.body.set_child_packing(self.stack, page == "notifications", True, 0, Gtk.PackType.START)
        self.body.set_size_request(width, height)
        self.refresh_clock()

    def start_mic_waves(self, dot):
        self.mic_wave_start = monotonic()
        if dot.get_settings().get_property("gtk-enable-animations"):
            def redraw(widget, _clock):
                widget.queue_draw()
                return GLib.SOURCE_CONTINUE

            self.mic_wave_tick = dot.add_tick_callback(redraw)

    def stop_mic_waves(self, dot):
        if self.mic_wave_tick is not None:
            dot.remove_tick_callback(self.mic_wave_tick)
            self.mic_wave_tick = None

    def draw_mic_dot(self, dot, cr):
        _, color = dot.get_style_context().lookup_color("mauve")
        x, y = dot.get_allocated_width() / 2, dot.get_allocated_height() / 2
        if self.mic_wave_tick is not None:
            elapsed = (monotonic() - self.mic_wave_start) / 1.4
            cr.set_line_width(1)
            for offset in (0, 0.5):
                phase = (elapsed + offset) % 1
                cr.set_source_rgba(color.red, color.green, color.blue, 0.78 * (1 - phase))
                cr.arc(x, y, 3.5 + 4.5 * phase, 0, 2 * pi)
                cr.stroke()
        Gdk.cairo_set_source_rgba(cr, color)
        cr.arc(x, y, 3.5, 0, 2 * pi)
        cr.fill()
        return False

    def refresh_microphone(self):
        def sources_ready(output):
            if output:
                run("pactl", "-f", "json", "list", "source-outputs",
                    done=lambda streams: self.update_microphone(output, streams))
            else:
                self.mic_dot.hide()

        run("pactl", "-f", "json", "list", "sources", done=sources_ready)
        return GLib.SOURCE_CONTINUE

    def update_microphone(self, sources, streams):
        try:
            active = microphone_in_use(json.loads(sources), json.loads(streams))
        except ValueError:
            active = False
        self.mic_dot.set_visible(active)

    def stop_refresh(self, _window):
        self.vault.disconnect(self.vault_listener)
        self.obs_recording.close()
        self.notch_lyrics.close()
        if self.notification_banner_timer:
            GLib.source_remove(self.notification_banner_timer)
        self._stop_notch_motion()
        self.monitor.disconnect(self.notch_geometry_handler)
        self.set_top_media_waves(False)
        self.media_wave_window.destroy()
        self.dismiss_surface.destroy()
        self.inbox_bus.signal_unsubscribe(self.inbox_subscription)
        self.inbox_bus.signal_unsubscribe(self.media_subscription)
        self.inbox_bus.signal_unsubscribe(self.media_seek_subscription)
        if self.media_seek_timer is not None:
            GLib.source_remove(self.media_seek_timer)
        GLib.source_remove(self.clock_timer)
        GLib.source_remove(self.mic_timer)
        if self.gesture_timer:
            GLib.source_remove(self.gesture_timer)
        if self.revealer.get_reveal_child():
            BOUNDS.unlink(missing_ok=True)
        if self.caffeine_cookie is not None:
            self.toggle_caffeine()
        GLib.source_remove(self.panel_timer)

    def on_key_press(self, window, event):
        if event.keyval == Gdk.KEY_Escape and self.open_side_popup is not None:
            return self.dismiss(window, event)
        if not self.revealer.get_reveal_child():
            return False
        if event.keyval == Gdk.KEY_Escape:
            if (self.stack.get_visible_child_name() == "controls" and
                    self.control_pages.get_visible_child_name() in {"presets", "stats", "tray"}):
                self.close_control_detail()
                return True
            return self.dismiss(window, event)
        if self.stack.get_visible_child_name() == "wallpapers":
            if event.keyval in (Gdk.KEY_Left, Gdk.KEY_Right):
                focus = window.get_focus()
                carousel = self.wallpaper_carousel
                if focus is not None and focus.is_ancestor(self.theme_carousel):
                    carousel = self.theme_carousel
                carousel.move(1 if event.keyval == Gdk.KEY_Right else -1)
                return True
        directions = {Gdk.KEY_Left: "left", Gdk.KEY_Right: "right",
                      Gdk.KEY_Up: "up", Gdk.KEY_Down: "down"}
        if event.state & Gdk.ModifierType.MOD1_MASK and event.keyval in directions:
            self.navigate(directions[event.keyval])
            return True
        return False

    def dismiss(self, _window, _event):
        if self.open_side_popup is not None:
            self.set_side_popup(None)
            self._update_notch_status()
        elif self.revealer.get_reveal_child():
            self.toggle(None)
        return True

    def toggle(self, _button, *, open_page="clock", keyboard_mode=GtkLayerShell.KeyboardMode.EXCLUSIVE):
        if self.closing:
            return
        opened = not self.revealer.get_reveal_child()
        start_width = self.notch_viewport.get_allocated_width()
        self._stop_notch_motion()
        self._notch_opening = opened
        self.closing = not opened
        self.revealer.set_transition_duration(ISLAND_OPEN_MS if opened else ISLAND_MOTION_MS)
        self.float_gap.set_transition_duration(ISLAND_OPEN_MS if opened else ISLAND_DOCK_MS)
        if opened:
            self.collapsed_notch_page = self.notch_pages.get_visible_child_name()
            self.set_side_popup(None)
            self.hide_notification_banner()
            if self.activate:
                self.activate(self)
            GESTURES.write_text("")
            self.gesture_offset = 0
            self.column_index = next(index for index, pages in enumerate(COLUMNS) if open_page in pages)
            self.row_index[CLOCK_COLUMN] = 0
            self.calendar_button.set_active(False)
            self.stack.set_visible_child_full(open_page, Gtk.StackTransitionType.NONE)
            GtkLayerShell.set_keyboard_mode(self.window, keyboard_mode)
            self.dismiss_surface.show()
            self.notch_panel.get_style_context().add_class("floating")
            for shoulder in self.shoulders:
                shoulder.hide()
            self.revealer.show()
        if opened:
            self.float_gap.show()
            self.float_gap.set_reveal_child(True)
            self.revealer.set_reveal_child(True)
            if self.fullscreen:
                self.update_fullscreen_visibility()
            self.gesture_timer = GLib.timeout_add(65, self.read_gestures)
            self.refresh_panel()
        else:
            if self.gesture_timer:
                GLib.source_remove(self.gesture_timer)
                self.gesture_timer = 0
            self.close_side_panels()
            BOUNDS.unlink(missing_ok=True)
            self.revealer.set_reveal_child(False)
        self.animate_notch_width(opened, start_width)

    @staticmethod
    def center_notch_viewport(viewport, _allocation):
        adjustment = viewport.get_hadjustment()
        adjustment.set_value(max(0, (adjustment.get_upper() - adjustment.get_page_size()) / 2))
        viewport.get_vadjustment().set_value(0)

    def animate_notch_width(self, opened, start_width):
        viewport = self.notch_viewport
        if start_width <= 1 or not viewport.get_settings().get_property("gtk-enable-animations"):
            self._notch_opening = False
            viewport.set_motion_size(None)
            if not opened:
                self.finish_notch_close()
            return

        viewport.set_motion_size(start_width, None)
        viewport.get_style_context().add_class("morphing")
        panel_style = self.notch_panel.get_style_context()
        panel_style.add_class("morphing")
        panel_style.add_class("motion-trail")
        started = GLib.get_monotonic_time()
        duration = ISLAND_OPEN_MS if opened else ISLAND_MOTION_MS
        closed_width = CLOSED_WIDTH + 2 * CLOSED_SIDE_PADDING
        if not opened and self.collapsed_notch_page != "clock":
            shortcut = self.notch_pages.get_child_by_name(self.collapsed_notch_page)
            closed_width = shortcut.get_preferred_width()[1] + 2 * CLOSED_SIDE_PADDING

        def step(_widget, clock):
            elapsed = max(0, (clock.get_frame_time() - started) / 1000)
            progress = min(1, elapsed / duration)
            blend = progress * progress * (3 - 2 * progress)
            if opened:
                # A small overshoot lets the expanding shell settle into place.
                remaining = progress - 1
                blend = 1 + 1.6 * remaining ** 3 + 0.6 * remaining ** 2
                if progress >= 0.72:
                    panel_style.remove_class("motion-trail")
            end_width = self.notch_panel.get_preferred_width()[1] if opened else closed_width
            viewport.set_motion_size(round(start_width + (end_width - start_width) * blend), None)
            if opened:
                content = max(0, min(1, (progress - 0.10) / 0.78))
                self.body.set_opacity(content * content * (3 - 2 * content))
            else:
                self.body.set_opacity(1 - min(1, 1.6 * blend))
                if elapsed >= duration - ISLAND_DOCK_MS and self.float_gap.get_reveal_child():
                    self.float_gap.set_reveal_child(False)
            if progress < 1:
                return GLib.SOURCE_CONTINUE
            self.notch_motion = None
            self._notch_opening = False
            viewport.set_motion_size(None)
            viewport.get_style_context().remove_class("morphing")
            panel_style.remove_class("morphing")
            panel_style.remove_class("motion-trail")
            self.body.set_opacity(1)
            if not opened:
                self.finish_notch_close()
            return GLib.SOURCE_REMOVE

        self.body.set_opacity(0 if opened else 1)
        self.notch_motion = viewport.add_tick_callback(step)

    def finish_notch_close(self):
        self.revealer.hide()
        self.float_gap.set_reveal_child(False)
        self.float_gap.hide()
        self.title_button.show()
        self.notch_panel.get_style_context().remove_class("floating")
        for shoulder in self.shoulders:
            shoulder.show()
        GtkLayerShell.set_keyboard_mode(self.window, GtkLayerShell.KeyboardMode.NONE)
        self.dismiss_surface.hide()
        self.closing = False
        self.update_clock_view()
        if self.fullscreen:
            self.update_fullscreen_visibility()

    def update_notch_media_text(self, text, animate, instrumental):
        label = self.notch_track
        if self.notch_note_tick and not instrumental:
            label.remove_tick_callback(self.notch_note_tick)
            self.notch_note_tick = 0
        if instrumental and not self.notch_note_tick:
            if label.get_settings().get_property("gtk-enable-animations"):
                self.notch_note_tick = label.add_tick_callback(self.animate_notch_notes)
        label.set_tooltip_text(text if instrumental else None)
        label.get_accessible().set_name(f"{text}, instrumental" if instrumental else text)
        self.update_notch_lyric("♪     ♫     ♪     ♬" if instrumental else text, animate)

    @staticmethod
    def animate_notch_notes(widget, _clock):
        widget.queue_draw()
        return GLib.SOURCE_CONTINUE

    @staticmethod
    def draw_notch_notes(widget, context):
        width = widget.get_allocated_width()
        height = widget.get_allocated_height()
        now = monotonic()
        for index in range(4):
            phase = (now / 1.9 + index * 0.24) % 1
            x = (index + 0.5) * width / 4 + 4 * sin(2 * pi * phase)
            y = height / 2 + (0.5 - phase) * min(18, height / 2)
            context.save()
            context.translate(x - 6, y - 6)
            context.push_group()
            draw_icon(widget, context, "music", 12)
            context.pop_group_to_source()
            context.paint_with_alpha(sin(pi * phase) ** 0.65)
            context.restore()
        return True

    def update_notch_lyric(self, text, animate):
        label = self.notch_track
        viewport = self.notch_viewport
        start_width = viewport.get_allocated_width()
        if self.notch_lyric_fade_tick:
            self.window.remove_tick_callback(self.notch_lyric_fade_tick)
            self.notch_lyric_fade_tick = 0
            viewport.set_lyric_width(None)
        self.notch_lyric_outgoing = ""
        old_text = label.get_text()
        label.set_text(text)
        if (not animate or not label.get_mapped() or old_text == text
                or not label.get_settings().get_property("gtk-enable-animations")):
            return

        self.notch_lyric_outgoing = old_text
        self.notch_lyric_fade_progress = 0.0
        viewport.set_lyric_width(start_width)
        started = GLib.get_monotonic_time()

        def fade(_widget, clock):
            progress = max(0, min(1, (clock.get_frame_time() - started) / 360_000))
            eased = 1 - (1 - progress) ** 3
            self.notch_lyric_fade_progress = eased
            if progress < 1 and label.get_mapped():
                target = self.notch_panel.get_preferred_width()[1]
                viewport.set_lyric_width(round(start_width + (target - start_width) * eased))
                label.queue_draw()
                return GLib.SOURCE_CONTINUE
            self.notch_lyric_fade_tick = 0
            self.notch_lyric_outgoing = ""
            viewport.set_lyric_width(None)
            label.queue_draw()
            return GLib.SOURCE_REMOVE

        self.notch_lyric_fade_tick = self.window.add_tick_callback(fade)

    def draw_notch_text(self, widget, context):
        style = widget.get_style_context()
        if style.has_class("expanded-clock"):
            return False
        if widget is self.notch_track and self.notch_note_tick:
            return self.draw_notch_notes(widget, context)
        layout = widget.get_layout()
        padding = style.get_padding(style.get_state())
        available_width = widget.get_allocated_width() - padding.left - padding.right
        available_height = widget.get_allocated_height() - padding.top - padding.bottom

        def draw(face, opacity=None, offset=0):
            _, bounds = face.get_pixel_extents()
            x = padding.left + (available_width - bounds.width) * widget.get_xalign()
            y = padding.top + (available_height - bounds.height) * widget.get_yalign()
            gradient = notch_gradient(style, x, bounds.width)
            if gradient is None and opacity is None:
                return False
            context.save()
            context.move_to(x - bounds.x, y - bounds.y + offset)
            PangoCairo.layout_path(context, face)
            if gradient is None:
                Gdk.cairo_set_source_rgba(context, style.get_color(style.get_state()))
            else:
                context.set_source(gradient)
            if opacity is None:
                context.fill()
            else:
                context.clip()
                context.paint_with_alpha(opacity)
            context.restore()
            return True

        if widget is self.notch_track and self.notch_lyric_fade_tick:
            progress = self.notch_lyric_fade_progress
            outgoing = layout.copy()
            outgoing.set_text(self.notch_lyric_outgoing, -1)
            draw(outgoing, 1 - progress, -5 * progress)
            return draw(layout, progress, 5 * (1 - progress))
        return draw(layout)

    def update_timer_readout(self, readout):
        self.timer_readout = readout
        self.refresh_clock()

    def refresh_clock(self):
        self.obs_recording.poll()
        self.update_obs_recording()
        now = datetime.now()
        control_time = now.strftime("%H:%M")
        if self.control_time.get_text() != control_time:
            self.control_time.set_text(control_time)
            self.control_date.set_text(f"{now:%a, %b} {now.day}")
        time = now.strftime("%I:%M").lstrip("0")
        period = now.strftime("%p")
        current = f"{time} {period}"
        show_timer = (bool(self.timer_readout) and not self.closing and
                      not self.revealer.get_reveal_child())
        self.timer_ring.set_visible(show_timer)
        self._update_notch_status()
        if show_timer:
            current = self.timer_readout
        if self.clock.get_style_context().has_class("expanded-clock"):
            markup = f'<span letter_spacing="1024">{time} {period}</span>'
            if self.clock.get_label() != markup:
                self.clock.set_markup(markup)
        elif self.clock.get_label() != current:
            self.clock.set_text(current)
        if now.date() != self.week_date:
            self.week_date = now.date()
            for child in self.week.get_children():
                child.destroy()
            for offset in range(-2, 3):
                day = self.week_date + timedelta(days=offset)
                cell = self.column(1)
                cell.pack_start(Gtk.Label(label=day.strftime("%a").upper() if offset == 0
                                          else day.strftime("%a")[0]), False, False, 0)
                number = Gtk.Label(label=str(day.day))
                number.get_style_context().add_class("date-number")
                cell.pack_start(number, False, False, 0)
                cell.get_style_context().add_class(
                    "date-today" if offset == 0 else "date-outer" if abs(offset) == 2 else "date-near"
                )
                self.week.pack_start(cell, False, False, 0)
            self.week.show_all()
        return GLib.SOURCE_CONTINUE

    def refresh_panel(self):
        if self.revealer.get_reveal_child():
            page = self.stack.get_visible_child_name()
            if page == "controls":
                if self.connection_drawers["bluetooth"].get_reveal_child():
                    self.refresh_wireless_batteries()
                self.refresh_settings()
                for target in self.audio_sliders:
                    self.refresh_audio(target)
                if self.control_pages.get_visible_child_name() == "stats":
                    self.refresh_system_stats()
            elif page == "notifications":
                self.refresh_inbox()
            elif page == "media":
                self.refresh_media()
        elif not self.closing:
            self.refresh_media()
            self.refresh_notch_network()
            self.refresh_wireless_batteries()
            self.refresh_audio("@DEFAULT_AUDIO_SINK@")
            self.refresh_audio("@DEFAULT_AUDIO_SOURCE@")
        return GLib.SOURCE_CONTINUE

    def refresh_wireless_batteries(self):
        if self.system_bus is not None and not self.wireless_battery_pending:
            self.wireless_battery_pending = True
            self.system_bus.call(
                "org.bluez", "/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects",
                None, None, Gio.DBusCallFlags.NONE, 1500, None, self.update_wireless_batteries,
            )

    def update_wireless_batteries(self, bus, result):
        try:
            objects = bus.call_finish(result).unpack()[0]
        except GLib.Error:
            objects = {}

        batteries = {}
        bluetooth_addresses = {}
        for path, interfaces in sorted(objects.items()):
            device = interfaces.get("org.bluez.Device1", {})
            if not device.get("Connected"):
                continue
            address = device.get("Address", "").casefold()
            if address:
                bluetooth_addresses[address] = path
            percent = interfaces.get("org.bluez.Battery1", {}).get("Percentage")
            if percent is not None and 0 <= percent <= 100:
                name = device.get("Alias") or device.get("Address") or path
                icon = device.get("Icon", "bluetooth")
                if icon == "audio-card":
                    icon = "audio-speakers"
                batteries[path] = (name, icon, percent, False)

        pending_paths = set()
        device_interface = "org.freedesktop.UPower.Device"

        def render():
            self.bluetooth_batteries = {
                address: batteries[path][2:] for address, path in bluetooth_addresses.items()
                if path in batteries
            }
            self.wireless_battery_pending = False

        def properties_read(bus, result, path):
            try:
                properties = bus.call_finish(result).unpack()[0]
            except GLib.Error:
                properties = {}
            native_path = properties.get("NativePath")
            serial = properties.get("Serial", "").casefold()
            key = bluetooth_addresses.get(serial) or native_path or path
            charging = properties.get("State") == UPOWER_CHARGING
            if key in batteries:
                name, icon, percent, was_charging = batteries[key]
                batteries[key] = (name, icon, percent, charging or was_charging)
            pending_paths.discard(path)
            if not pending_paths:
                render()

        def devices_listed(bus, result):
            try:
                paths = bus.call_finish(result).unpack()[0]
            except GLib.Error:
                paths = []
            pending_paths.update(paths)
            if not pending_paths:
                render()
                return
            for path in paths:
                bus.call(
                    "org.freedesktop.UPower", path, "org.freedesktop.DBus.Properties", "GetAll",
                    GLib.Variant("(s)", (device_interface,)), None, Gio.DBusCallFlags.NONE,
                    500, None, properties_read, path,
                )

        bus.call(
            "org.freedesktop.UPower", "/org/freedesktop/UPower", "org.freedesktop.UPower",
            "EnumerateDevices", None, None, Gio.DBusCallFlags.NONE, 500, None, devices_listed,
        )

    def wireless_battery_icon(self, percent, charging):
        battery = Gtk.DrawingArea(width_request=46 if charging else 35,
                                  height_request=16, valign=Gtk.Align.CENTER)
        battery.set_name("wireless-battery-icon")
        battery.get_accessible().set_name(f"Battery {percent}%" + (", charging" if charging else ""))
        battery.connect("draw", self.draw_wireless_battery, percent, charging)
        return battery

    @staticmethod
    def draw_wireless_battery(widget, cr, percent, charging):
        style = widget.get_style_context()
        battery_color = style.get_color(widget.get_state_flags())
        Gdk.cairo_set_source_rgba(cr, battery_color)
        cr.arc(27, 4.5, 3.5, -pi / 2, 0)
        cr.arc(27, 11.5, 3.5, 0, pi / 2)
        cr.arc(4, 11.5, 3.5, pi / 2, pi)
        cr.arc(4, 4.5, 3.5, pi, 3 * pi / 2)
        cr.close_path()
        cr.fill()

        layout = widget.create_pango_layout(f"{percent}%")
        layout.set_font_description(Pango.FontDescription.from_string("Adwaita Sans Bold 7.5"))
        width, height = layout.get_pixel_size()
        found_crust, crust = style.lookup_color("crust")
        if found_crust:
            Gdk.cairo_set_source_rgba(cr, crust)
        else:
            cr.set_source_rgb(0.06, 0.06, 0.06)
        cr.move_to((31 - width) / 2, (16 - height) / 2)
        PangoCairo.show_layout(cr, layout)

        battery_color.alpha *= 0.65
        Gdk.cairo_set_source_rgba(cr, battery_color)
        cr.rectangle(30, 6, 2.25, 4)
        cr.fill()
        if charging:
            found_text, bolt = style.lookup_color("text")
            if found_text:
                Gdk.cairo_set_source_rgba(cr, bolt)
            else:
                cr.set_source_rgb(1, 1, 1)
            cr.move_to(41, 2)
            cr.line_to(37, 9)
            cr.line_to(40, 9)
            cr.line_to(39, 14)
            cr.line_to(45, 6)
            cr.line_to(41, 6)
            cr.close_path()
            cr.fill()
        return False

    def inbox_call(self, method, signature=None, args=(), done=None):
        def completed(bus, result):
            try:
                response = bus.call_finish(result)
            except GLib.Error:
                if done:
                    done(None)
                return
            if done:
                done(response.unpack())

        parameters = GLib.Variant(signature, args) if signature else None
        self.inbox_bus.call(INBOX_BUS, INBOX_PATH, INBOX_INTERFACE, method, parameters,
                           None, Gio.DBusCallFlags.NONE, 2000, None, completed)

    def inbox_changed(self, *_signal):
        self.refresh_inbox()

    def refresh_inbox(self):
        self.inbox_call("GetState", done=self.update_inbox)

    def update_inbox(self, result):
        if self._clearing_inbox or self._dismissing_notification:
            return
        state = json.loads(result[0]) if result else None
        if state == self.inbox_state:
            return
        previous = self.inbox_state
        self.inbox_state = state
        entries = state["entries"] if state else []
        if state and state["dnd"]:
            self.hide_notification_banner()
        elif previous and state:
            known = {entry["id"] for entry in previous["entries"]}
            newest = next((entry for entry in entries if entry["id"] not in known), None)
            if newest is not None:
                self.announce_notification(newest)
        for row in self.inbox_rows.get_children():
            row.destroy()
        self.expanded_notifications.intersection_update(entry["id"] for entry in entries)
        self.update_dnd(str(state["dnd"]) if state else "")
        self.inbox_clear.set_sensitive(bool(entries))
        if not entries:
            self.inbox_empty.set_label("No notifications" if state else "Notification service unavailable")
            self.inbox_view.set_visible_child_name("empty")
            return

        for entry in entries:
            self.inbox_rows.pack_start(self.notification_row(entry), False, False, 0)
        self.inbox_rows.show_all()
        self.inbox_view.set_visible_child_name("list")

    def announce_notification(self, entry):
        display = self.window.get_display()
        if self.monitor != (display.get_primary_monitor() or display.get_monitor(0)):
            return
        volume = self.read_notification_volume()
        if volume:
            chime = str(CONFIG / "notification-chime.wav")
            if player := which("pw-play"):
                run(player, "--media-role=Notification", f"--volume={volume / 100}", chime)
            elif player := which("paplay"):
                run(player, f"--volume={round(volume * 65536 / 100)}", chime)
        if self.fullscreen or self.revealer.get_reveal_child() or self.closing or self.open_side_popup is not None:
            return
        if self.notification_banner_timer:
            GLib.source_remove(self.notification_banner_timer)
        app = entry["app"] or "Notification"
        self.banner_title.set_text(entry["title"] or app)
        self.banner_message.set_text(" ".join(entry["body"].split()) or app)
        self.notification_banner.show()
        self.notification_banner.set_reveal_child(True)
        self.notch.set_opacity(0)
        self._update_notch_status()
        self.refresh_side_input()
        self.notification_banner_timer = GLib.timeout_add(3800, self.expire_notification_banner)

    def expire_notification_banner(self):
        self.notification_banner_timer = 0
        self.hide_notification_banner()
        return GLib.SOURCE_REMOVE

    def hide_notification_banner(self):
        if self.notification_banner_timer:
            GLib.source_remove(self.notification_banner_timer)
            self.notification_banner_timer = 0
        if self.notification_banner.get_visible():
            self.notification_banner.hide()
            self.notification_banner.set_reveal_child(False)
            self.notch.set_opacity(1)
            self._update_notch_status()
            self.refresh_side_input()

    def notification_row(self, entry):
        row = self.column(3)
        row.get_style_context().add_class("notification-entry")
        if not entry.get("read", False):
            row.get_style_context().add_class("notification-unread")

        app = entry["app"]
        app_key = app.casefold()
        symbols = {
            "blueman": "bluetooth-active-symbolic",
            "networkmanager": "network-wired-symbolic",
            "spotify": "audio-x-generic-symbolic",
        }
        icon_name = symbols.get(app_key)
        icon = Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.BUTTON) if icon_name else system_icon("bell")
        badge = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        badge.get_style_context().add_class("notification-icon")
        badge.pack_start(icon, True, True, 0)
        summary = Gtk.Box(spacing=8)
        summary.pack_start(badge, False, False, 0)
        headline = label(entry["title"] or app or "Notification", "notification-title")
        headline.set_line_wrap(True)
        headline.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        summary.pack_start(headline, True, True, 0)
        timestamp = datetime.fromtimestamp(entry["time"]).strftime("%d %b · %I:%M %p")
        summary.pack_end(label(timestamp, "notification-meta"), False, False, 0)
        toggle = Gtk.ToggleButton()
        toggle.get_style_context().add_class("notification-summary")
        toggle.get_accessible().set_name(f"Expand or collapse {headline.get_text()}")
        toggle.add(summary)

        content = self.column(5)
        details = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN,
                               transition_duration=160)
        details.add(content)
        ident = entry["id"]

        def update_expansion(widget):
            opened = widget.get_active()
            if opened:
                self.expanded_notifications.add(ident)
            else:
                self.expanded_notifications.discard(ident)
            headline.set_ellipsize(Pango.EllipsizeMode.NONE if opened else Pango.EllipsizeMode.END)
            headline.set_line_wrap(opened)
            details.set_reveal_child(opened)

        toggle.set_active(ident in self.expanded_notifications)
        update_expansion(toggle)
        toggle.connect("toggled", update_expansion)
        if app and app != headline.get_text():
            content.pack_start(label(app, "notification-meta"), False, False, 0)
        if entry["body"]:
            body = Gtk.Label(label=entry["body"], xalign=0, wrap=True)
            body.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            body.get_style_context().add_class("notification-body")
            content.pack_start(body, False, False, 0)

        if entry["actions"]:
            actions = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE,
                                  column_spacing=6, row_spacing=4)
            for key, text in entry["actions"]:
                action = button(text or "Open", lambda ident=entry["id"], name=key:
                                self.inbox_call("Invoke", "(us)", (ident, name)))
                actions.add(action)
            content.pack_start(actions, False, False, 0)

        dismiss = Gtk.Button.new_from_icon_name("window-close-symbolic", Gtk.IconSize.MENU)
        dismiss.get_style_context().add_class("notification-dismiss")
        dismiss.set_valign(Gtk.Align.START)
        dismiss.set_tooltip_text("Dismiss notification")
        dismiss.get_accessible().set_name("Dismiss notification")
        slot = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_UP,
                            reveal_child=True)
        row.set_margin_bottom(8)
        slot.add(row)
        dismiss.connect("clicked", lambda _: self.dismiss_notification(row, slot, ident))
        top = Gtk.Box(spacing=4)
        top.pack_start(toggle, True, True, 0)
        top.pack_end(dismiss, False, False, 0)
        row.pack_start(top, False, False, 0)
        row.pack_start(details, False, False, 0)
        return slot

    def refresh_audio(self, target, show_indicator=False):
        if target in self.volume_pending or target in self.volume_inflight:
            return
        revision = self.volume_revision.get(target, 0)

        def updated(output):
            if revision == self.volume_revision.get(target, 0):
                self.update_volume(target, output, show_indicator)

        run("wpctl", "get-volume", target, done=updated)

    def update_volume(self, target, output, show_indicator=False):
        words = output.split()
        available = len(words) >= 2 and words[0] == "Volume:"
        muted = "[MUTED]" in words
        slider = self.audio_sliders[target]
        icon_name = AUDIO_ICONS[target][int(muted)]
        if available:
            volume = round(float(words[1]) * 100)
            if not slider.get_state_flags() & Gtk.StateFlags.ACTIVE:
                slider.set_value(volume)
            if show_indicator:
                self.show_volume_indicator(volume, icon_name)
        level_icon = self.audio_level_icons[target]
        if target == "@DEFAULT_AUDIO_SOURCE@":
            level_icon.set_opacity(0.36 if muted else 1)
            level_icon.queue_draw()
        else:
            level_icon.set_from_icon_name(icon_name, Gtk.IconSize.MENU)
        level_button = level_icon.get_parent()
        level_button.set_sensitive(available)
        style = level_button.get_style_context()
        if muted:
            style.add_class("muted")
        else:
            style.remove_class("muted")
        action = "Unmute" if muted else "Mute"
        title = slider.get_accessible().get_name()
        tooltip = f"{action} {title.lower()}" if available else f"{title} unavailable"
        level_button.set_tooltip_text(tooltip)
        level_button.get_accessible().set_name(tooltip)
        status = "muted" if target == "@DEFAULT_AUDIO_SINK@" else "mic_muted"
        self.notch_status_state[status] = available and muted
        self._update_notch_status()

    def column(self, spacing=12):
        return Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=spacing)

    def card(self, title, action=None, heading_icon=None, center_heading=True):
        card = self.column()
        card.get_style_context().add_class("dashboard-card")
        heading = label(title, "card-title")
        heading.set_xalign(0.5 if center_heading else 0)
        if heading_icon is not None:
            caption = Gtk.Box(spacing=7, halign=Gtk.Align.CENTER if center_heading else Gtk.Align.START)
            caption.pack_start(heading_icon, False, False, 0)
            caption.pack_start(heading, False, False, 0)
            heading = caption
        if action is not None:
            header = Gtk.Box(spacing=8)
            if center_heading:
                header.set_center_widget(heading)
            else:
                header.pack_start(heading, True, True, 0)
            header.pack_end(action, False, False, 0)
            heading = header
        card.pack_start(heading, False, False, 0)
        return card

    def actions(self, *actions):
        row = Gtk.Box(spacing=8, homogeneous=True)
        for text, action in actions:
            row.pack_start(button(text, action), True, True, 0)
        return row

    @staticmethod
    def read_notification_volume():
        try:
            return max(0, min(100, int(NOTIFICATION_VOLUME.read_text())))
        except (OSError, ValueError):
            return 100

    def show_notification_volume(self, _button, volume=None):
        if volume is None:
            volume = self.read_notification_volume()
        self.show_volume_indicator(volume, "waybar-notification-volume-symbolic")

    @staticmethod
    def show_volume_indicator(volume, icon_name):
        progress = max(0, min(100, volume)) / 100
        run("swayosd-client", "--custom-progress", str(progress),
            "--custom-progress-text", f"{volume}%", "--custom-icon", icon_name)

    def scroll_notification_volume(self, button, event):
        steps = self._scroll_steps(event, "notification-volume", vertical_only=True)
        if steps:
            volume = max(0, min(100, self.read_notification_volume() + 2 * steps))
            try:
                NOTIFICATION_VOLUME.parent.mkdir(parents=True, exist_ok=True)
                GLib.file_set_contents(str(NOTIFICATION_VOLUME), str(volume).encode())
            except (OSError, GLib.Error) as error:
                print(f"Could not save notification volume: {error}", flush=True)
                return True
            self.show_notification_volume(button, volume)
        return True

    def notifications(self):
        self.inbox_clear = Gtk.Button()
        self.inbox_clear.add(system_icon("trash", size=18))
        self.inbox_clear.set_tooltip_text("Clear all notifications")
        self.inbox_clear.get_accessible().set_name("Clear all notifications")
        self.inbox_clear.set_sensitive(False)
        self.inbox_clear.connect("clicked", lambda _: self.clear_notifications())
        card = self.column(8)
        card.set_name("island-notifications")
        toolbar = Gtk.Box()
        toolbar.get_style_context().add_class("auxiliary-toolbar")
        back = button("‹ Back", self.close_notifications)
        toolbar.pack_start(back, False, False, 0)
        toolbar.pack_end(self.inbox_clear, False, False, 0)
        volume = Gtk.Button()
        volume_icon = Gtk.Image.new_from_icon_name("waybar-notification-volume-symbolic", Gtk.IconSize.MENU)
        volume_icon.set_pixel_size(19)
        volume.set_image(volume_icon)
        volume.set_tooltip_text("Scroll to adjust notification volume")
        volume.get_accessible().set_name("Notification volume")
        volume.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        volume.connect("scroll-event", self.scroll_notification_volume)
        volume.connect("clicked", self.show_notification_volume)
        toolbar.pack_end(volume, False, False, 0)
        card.pack_start(toolbar, False, False, 0)
        self.inbox_view = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE,
                                    transition_duration=150)
        empty = self.column(10)
        empty.set_halign(Gtk.Align.CENTER)
        empty.set_valign(Gtk.Align.CENTER)
        self.inbox_empty = Gtk.Label(label="Loading notifications…")
        self.inbox_empty.get_style_context().add_class("notification-meta")
        empty.pack_start(self.inbox_empty, False, False, 0)
        self.inbox_view.add_named(empty, "empty")
        self.inbox_rows = self.column(0)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    overlay_scrolling=False)
        scroll.set_min_content_height(200)
        self.glide_vertical_scroll(scroll)
        scroll.connect("unmap", lambda _: self.finish_clear_notifications())
        self.inbox_scroll = scroll
        self.inbox_rows.set_margin_end(6)
        scroll.add(self.inbox_rows)
        self.inbox_overlay = Gtk.Overlay()
        self.inbox_overlay.add(scroll)
        self.inbox_view.add_named(self.inbox_overlay, "list")
        card.pack_start(self.inbox_view, True, True, 0)

        return card

    @staticmethod
    def notification_grains(row):
        width = row.get_allocated_width()
        height = row.get_allocated_height()
        snapshot = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        row.draw(cairo.Context(snapshot))
        pixbuf = Gdk.pixbuf_get_from_surface(snapshot, 0, 0, width, height)
        if pixbuf is None:
            return []

        pixels = pixbuf.get_pixels()
        stride = pixbuf.get_rowstride()
        channels = pixbuf.get_n_channels()
        rng = Random()
        spacing = max(4, ceil((width * height / 850) ** 0.5))
        grains = []
        for top in range(0, height, spacing):
            for left in range(0, width, spacing):
                x = rng.randrange(left, min(left + spacing, width))
                y = rng.randrange(top, min(top + spacing, height))
                offset = y * stride + x * channels
                red, green, blue = pixels[offset:offset + 3]
                color = tuple(0.35 + value / 255 * 0.65 for value in (red, green, blue))
                delay = 0.34 * (1 - x / width) + rng.uniform(0, 0.13)
                grains.append((x, y, color, delay, rng.uniform(24, 105),
                               rng.uniform(-42, 12), rng.uniform(0.7, 2.1)))
        return grains

    @staticmethod
    def draw_notification_grains(cr, origin, grains, progress):
        cr.save()
        cr.translate(*origin)
        for x, y, color, delay, dx, dy, size in grains:
            if progress <= delay:
                continue
            age = (progress - delay) / (1 - delay)
            cr.set_source_rgba(*color, min(1.0, age * 8) * (1 - age) ** 1.4)
            cr.rectangle(x + dx * age, y + dy * age - 12 * age * age, size, size)
            cr.fill()
        cr.restore()

    @staticmethod
    def fade_notification(row, progress):
        row.set_opacity(max(0.0, 1 - (progress / 0.64) ** 1.25))

    def dismiss_notification(self, row, slot, ident):
        if self._clearing_inbox or self._dismissing_notification:
            return

        def dismissed(result):
            if result is None and row.get_parent() is not None:
                row.set_opacity(1.0)
                row.set_sensitive(True)
                slot.set_reveal_child(True)
            self.refresh_inbox()

        def dismiss():
            self.inbox_call("Dismiss", "(u)", (ident,), done=dismissed)

        origin = row.translate_coordinates(self.inbox_overlay, 0, 0)
        if (not row.get_mapped() or origin is None or
                not row.get_settings().get_property("gtk-enable-animations")):
            dismiss()
            return

        grains = self.notification_grains(row)
        if not grains:
            dismiss()
            return

        canvas = Gtk.DrawingArea()
        self._dismissing_notification = True
        self.inbox_overlay.add_overlay(canvas)
        self.inbox_overlay.set_overlay_pass_through(canvas, True)
        row.set_sensitive(False)
        progress = 0.0

        def draw(_canvas, cr):
            self.draw_notification_grains(cr, origin, grains, progress)
            return False

        def finish():
            if not self._dismissing_notification:
                return
            self._dismissing_notification = False
            canvas.destroy()
            row.set_opacity(0.0)
            dismiss()

        started_us = GLib.get_monotonic_time()

        def step(_canvas, clock):
            nonlocal progress
            elapsed = max(0, clock.get_frame_time() - started_us)
            progress = min(1.0, elapsed / NOTIFICATION_DISSOLVE_US)
            if elapsed >= 330_000 and slot.get_reveal_child():
                slot.set_transition_duration(560)
                slot.set_reveal_child(False)
            if progress >= 1.0:
                finish()
                return GLib.SOURCE_REMOVE
            self.fade_notification(row, progress)
            canvas.queue_draw()
            return GLib.SOURCE_CONTINUE

        canvas.connect("draw", draw)
        canvas.connect("unmap", lambda _: finish())
        canvas.show()
        canvas.add_tick_callback(step)

    def finish_clear_notifications(self):
        if not self._clearing_inbox or self._clear_canvas is None:
            return
        if self._clear_tick is not None:
            self.inbox_rows.remove_tick_callback(self._clear_tick)
            self._clear_tick = None
        self._clear_canvas.destroy()
        self._clear_canvas = None

        def cleared(result):
            self._clearing_inbox = False
            if result is None:
                for slot in self.inbox_rows.get_children():
                    slot.get_child().set_opacity(1.0)
                    slot.get_child().set_sensitive(True)
                self.inbox_clear.set_sensitive(bool(self.inbox_rows.get_children()))
            self.refresh_inbox()

        self.inbox_call("Clear", done=cleared)

    def clear_notifications(self):
        if self._clearing_inbox or self._dismissing_notification:
            return
        slots = self.inbox_rows.get_children()
        if not slots or not self.inbox_clear.get_settings().get_property("gtk-enable-animations"):
            self.inbox_call("Clear")
            return

        adjustment = self.inbox_scroll.get_vadjustment()
        top = adjustment.get_value()
        bottom = top + adjustment.get_page_size()
        targets = []
        for slot in slots:
            bounds = slot.get_allocation()
            if bounds.y + bounds.height > top and bounds.y < bottom:
                row = slot.get_child()
                if row.get_mapped():
                    targets.append((row, self.notification_grains(row)))
        if not targets:
            self.inbox_call("Clear", done=lambda _: self.refresh_inbox())
            return

        self._clearing_inbox = True
        self.inbox_clear.set_sensitive(False)
        for slot in slots:
            slot.get_child().set_sensitive(False)

        canvas = Gtk.DrawingArea()
        self._clear_canvas = canvas
        self.inbox_overlay.add_overlay(canvas)
        self.inbox_overlay.set_overlay_pass_through(canvas, True)
        stagger = min(130_000, 520_000 // max(1, len(targets) - 1))
        total = NOTIFICATION_DISSOLVE_US + stagger * (len(targets) - 1)
        elapsed = 0
        started = GLib.get_monotonic_time()

        def progress(index):
            return min(1.0, max(0.0, (elapsed - stagger * index) / NOTIFICATION_DISSOLVE_US))

        def draw(_canvas, cr):
            for index, (row, grains) in enumerate(targets):
                fraction = progress(index)
                if 0 < fraction < 1:
                    origin = row.translate_coordinates(self.inbox_overlay, 0, 0)
                    if origin is not None:
                        self.draw_notification_grains(cr, origin, grains, fraction)
            return False

        def step(_widget, clock):
            nonlocal elapsed
            elapsed = clock.get_frame_time() - started
            for index, (row, _) in enumerate(targets):
                self.fade_notification(row, progress(index))
            if elapsed >= total:
                self._clear_tick = None
                self.finish_clear_notifications()
                return GLib.SOURCE_REMOVE
            canvas.queue_draw()
            return GLib.SOURCE_CONTINUE

        canvas.connect("draw", draw)
        canvas.show()
        self._clear_tick = self.inbox_rows.add_tick_callback(step)

    def glide_vertical_scroll(self, scroll):
        adjustment = scroll.get_vadjustment()
        tick = None
        target = last_frame = 0

        def cancel(*_args):
            nonlocal tick
            if tick is not None:
                scroll.remove_tick_callback(tick)
                tick = None
            return False

        def clamped(value):
            lower = adjustment.get_lower()
            upper = max(lower, adjustment.get_upper() - adjustment.get_page_size())
            return min(upper, max(lower, value))

        def animate(_widget, clock):
            nonlocal tick, target, last_frame
            frame = clock.get_frame_time()
            elapsed = max(0, frame - last_frame)
            last_frame = frame
            current = adjustment.get_value()
            target = clamped(target)
            remaining = target - current
            if abs(remaining) < 0.5:
                adjustment.set_value(target)
                tick = None
                return GLib.SOURCE_REMOVE
            adjustment.set_value(current + remaining * (1 - exp(-elapsed / SCROLL_GLIDE_US)))
            return GLib.SOURCE_CONTINUE

        def on_scroll(widget, event):
            nonlocal tick, target, last_frame
            if not widget.get_settings().get_property("gtk-enable-animations"):
                return cancel()
            if event.direction == Gdk.ScrollDirection.SMOOTH:
                if event.is_scroll_stop_event():
                    return True
                _, dx, dy = event.get_scroll_deltas()
                if not dy or abs(dx) > abs(dy):
                    return False
                distance = 90 * dy
            elif event.direction in (Gdk.ScrollDirection.UP, Gdk.ScrollDirection.DOWN):
                distance = 90 if event.direction == Gdk.ScrollDirection.DOWN else -90
            else:
                return False

            current = adjustment.get_value()
            target = clamped((current if tick is None else target) + distance)
            if tick is None and target != current:
                last_frame = GLib.get_monotonic_time()
                tick = widget.add_tick_callback(animate)
            return True

        scroll.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        scroll.connect("scroll-event", on_scroll)
        scroll.connect("unmap", cancel)
        scroll.get_vscrollbar().connect("button-press-event", cancel)

    def close_notifications(self):
        self.return_from_auxiliary("notifications", self.notifications_return_page)

    def show_notifications(self):
        self.open_auxiliary("notifications")

    def theme_page(self):
        page = self.column()
        page.set_margin_start(10)
        page.set_margin_end(10)
        card = self.card("Desktop theme", center_heading=False)
        row = Gtk.Box(spacing=8, homogeneous=True)
        self.theme_buttons = {}
        for name, palette in THEMES.items():
            tile = Gtk.Button()
            tile.get_accessible().set_name(name)
            tile.get_style_context().add_class("theme-tile")
            tile.connect("clicked", self.choose_theme, name)
            content = self.column(5)
            swatch = Gtk.Label()
            swatch.set_markup("".join(
                f'<span foreground="#{palette[role]}">●</span>'
                for role in ("base", "mauve", "lavender", "text")
            ))
            content.pack_start(swatch, False, False, 0)
            content.pack_start(Gtk.Label(label=name), False, False, 0)
            tile.add(content)
            self.theme_buttons[name] = tile
            row.pack_start(tile, True, True, 0)

        card.pack_start(row, False, False, 0)
        self.theme_error = label("", "detail")
        self.theme_error.set_no_show_all(True)
        card.pack_start(self.theme_error, False, False, 0)
        self.highlight_theme(current_theme())
        page.pack_start(card, False, False, 0)
        page.pack_start(button("Wallpapers", lambda: self.open_auxiliary("wallpapers")), False, False, 0)
        return page

    def highlight_theme(self, active):
        for name, tile in self.theme_buttons.items():
            style = tile.get_style_context()
            if active == name:
                style.add_class("theme-active")
            else:
                style.remove_class("theme-active")

    def choose_theme(self, _button, name):
        self.apply_selected_theme(name, self.theme_error)

    def apply_selected_theme(self, name, error_label):
        error_label.hide()
        if name == current_theme():
            return

        def show_error(error):
            print(f"Could not apply {name}: {error}", flush=True)
            error_label.set_text(f"Could not apply {name}")
            error_label.show()

        try:
            self.switch_theme(name, show_error)
        except (OSError, SubprocessError, GLib.Error) as error:
            show_error(error)

    def wallpapers(self):
        card = self.column(7)
        card.set_name("wallpaper-library")
        self.wallpaper_return_page = "clock"
        toolbar = Gtk.Box()
        toolbar.get_style_context().add_class("auxiliary-toolbar")
        toolbar.pack_start(button("‹ Back", self.close_wallpapers), False, False, 0)
        toolbar.set_center_widget(label("Themes", "card-title"))
        folder = Gtk.Button.new_from_icon_name("folder-open-symbolic", Gtk.IconSize.MENU)
        folder.set_tooltip_text("Open Wallpaper Folder")
        folder.get_accessible().set_name("Open Wallpaper Folder")
        folder.connect("clicked", lambda _: self.open_settings("xdg-open", str(WALLPAPER_DIR)))
        toolbar.pack_end(folder, False, False, 0)
        transparent = Gtk.Button()
        transparent.add(system_icon("sparkles"))
        transparent.set_tooltip_text("Toggle App Transparency")
        transparent.get_accessible().set_name("Toggle App Transparency")
        transparent.connect("clicked", lambda _: self.open_settings(
            str(CONFIG / "scripts/toggle-transparency.sh"),
        ))
        toolbar.pack_end(transparent, False, False, 0)
        island_glass = Gtk.Button()
        island_glass.add(system_icon("dynamic-island"))
        island_glass.set_tooltip_text("Toggle Island Transparency")
        island_glass.get_accessible().set_name("Toggle Island Transparency")
        island_glass.connect("clicked", lambda _: self.open_settings(
            str(CONFIG / "scripts/toggle-transparency.sh"), "island",
        ))
        toolbar.pack_end(island_glass, False, False, 0)
        card.pack_start(toolbar, False, False, 0)
        self.theme_carousel = PreviewCarousel(
            str, theme_preview, self.apply_library_theme, show_caption=False,
        )
        self.theme_carousel.populate(list(THEMES), current_theme())
        card.pack_start(self.theme_carousel, False, False, 0)
        self.library_theme_error = label("", "detail")
        self.library_theme_error.set_no_show_all(True)
        card.pack_start(self.library_theme_error, False, False, 0)

        wallpaper_heading = label("Wallpapers", "card-title")
        wallpaper_heading.set_margin_top(5)
        card.pack_start(wallpaper_heading, False, False, 0)
        self.wallpaper_carousel = PreviewCarousel(
            lambda path: path.stem,
            None,
            self.apply_wallpaper,
            "No wallpapers found",
        )
        self.wallpaper_carousel.view.set_min_content_height(104)
        card.pack_start(self.wallpaper_carousel, False, False, 0)
        return card

    def apply_library_theme(self, name):
        self.apply_selected_theme(name, self.library_theme_error)

    def close_wallpapers(self):
        self.return_from_auxiliary("wallpapers", self.wallpaper_return_page)

    def load_wallpapers_after_open(self):
        self.wallpaper_open_timer = 0
        if self.stack.get_visible_child_name() == "wallpapers" and self.revealer.get_reveal_child():
            self.load_wallpapers(current_theme())
        return GLib.SOURCE_REMOVE

    def load_wallpapers(self, theme):
        if self.gallery_theme == theme:
            return
        folder = WALLPAPER_DIR / wallpaper_theme_folder(theme)
        extensions = {".jpg", ".jpeg", ".png", ".webp", ".gif"}
        images = [image for image in sorted(folder.rglob("*"))
                  if image.suffix.lower() in extensions and image.is_file()]
        self.wallpaper_carousel.populate(images)
        self.gallery_theme = theme

    def apply_wallpaper(self, image):
        run(str(HOME / ".local/bin/wallpaper-switcher.sh"), str(image))

    def media(self):
        panel = self.column(4)
        panel.set_name("island-media")
        self.media_track = None
        self.media_tracks = []
        self.media_artwork = Artwork()
        self.media_art_url = None
        self.media_updating = False
        self.media_seek_timer = None
        self.media_meter_tick = None
        self.media_playing = False

        hero = Gtk.Box(spacing=9)
        art = Gtk.Box(valign=Gtk.Align.CENTER, width_request=MEDIA_ART_SIZE,
                      height_request=MEDIA_ART_SIZE)
        art.get_style_context().add_class("media-cover")
        self.media_cover = Gtk.Image.new_from_icon_name("audio-x-generic-symbolic", Gtk.IconSize.DIALOG)
        self.media_cover.set_pixel_size(20)
        art.pack_start(self.media_cover, True, True, 0)
        hero.pack_start(art, False, False, 0)
        detail = self.column(2)
        detail.set_valign(Gtk.Align.CENTER)
        self.media_title = label("Nothing playing", "media-title")
        self.media_artist = label("", "media-secondary")
        self.media_title.set_max_width_chars(24)
        self.media_artist.set_max_width_chars(30)
        detail.pack_start(self.media_title, False, False, 0)
        detail.pack_start(self.media_artist, False, False, 0)
        hero.pack_start(detail, True, True, 0)
        self.media_meter = Gtk.DrawingArea(width_request=26, height_request=16,
                                           valign=Gtk.Align.CENTER)
        self.media_meter.connect("draw", self.draw_media_meter)
        self.media_meter.connect("map", lambda _: self.update_media_meter())
        self.media_meter.connect("unmap", lambda _: self.update_media_meter())
        self.media_meter.set_tooltip_text("Swipe vertically to switch media sources")
        hero.pack_end(self.media_meter, False, False, 0)
        panel.pack_start(hero, False, False, 0)

        timeline = Gtk.Box(spacing=6)
        self.media_elapsed = label("0:00", "media-secondary")
        self.media_duration = label("0:00", "media-secondary")
        seek = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 1, 1)
        seek.get_accessible().set_name("Playback position")
        seek.get_style_context().add_class("media-seek")
        seek.set_draw_value(False)
        seek.connect("change-value", self.schedule_media_seek)
        self.media_seek = seek
        timeline.pack_start(self.media_elapsed, False, False, 0)
        timeline.pack_start(seek, True, True, 0)
        timeline.pack_end(self.media_duration, False, False, 0)
        panel.pack_start(timeline, False, False, 0)

        playback = Gtk.Box(spacing=18, halign=Gtk.Align.CENTER)
        self.media_previous = self.media_button(system_icon("media-previous", size=20), "Previous track",
                                                lambda: self.media_command("previous"))
        self.media_play_icon = Gtk.DrawingArea(width_request=20, height_request=20,
                                               halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.media_play_icon.connect("draw", self.draw_media_play_icon)
        self.media_play = self.media_button(self.media_play_icon, "Play or pause",
                                            lambda: self.media_command("play-pause"))
        self.media_next = self.media_button(system_icon("media-next", size=20), "Next track",
                                            lambda: self.media_command("next"))
        for control in (self.media_previous, self.media_play, self.media_next):
            playback.pack_start(control, False, False, 0)
        panel.pack_start(playback, False, False, 0)

        self.update_media("")
        return panel

    def update_media_meter(self):
        meter = self.media_meter
        if self.media_playing and meter.get_mapped():
            if self.media_meter_tick is None:
                def redraw(widget, _clock):
                    widget.queue_draw()
                    return GLib.SOURCE_CONTINUE

                self.media_meter_tick = meter.add_tick_callback(redraw)
        elif self.media_meter_tick is not None:
            meter.remove_tick_callback(self.media_meter_tick)
            self.media_meter_tick = None
        meter.queue_draw()

    def draw_media_meter(self, widget, context):
        style = widget.get_style_context()
        gradient = notch_gradient(style, 2, 22) if self.media_playing else None
        if gradient is not None:
            context.set_source(gradient)
        else:
            _, color = style.lookup_color("island_dim")
            Gdk.cairo_set_source_rgba(context, color)
        context.set_line_width(2)
        context.set_line_cap(cairo.LINE_CAP_ROUND)
        center = widget.get_allocated_height() / 2
        phase = monotonic() * 7
        for index in range(5):
            length = 6 + 4 * sin(phase + index * 1.6) if self.media_playing else (3, 5, 8, 5, 3)[index]
            x = 3 + index * 5
            context.move_to(x, center - length / 2)
            context.line_to(x, center + length / 2)
        context.stroke()
        return False

    def draw_media_play_icon(self, widget, context):
        return draw_icon(widget, context, "media-pause" if self.media_playing else "media-play", 20)

    def media_button(self, icon, title, action):
        control = Gtk.Button()
        control.set_image(icon)
        control.get_style_context().add_class("media-control")
        control.set_tooltip_text(title)
        control.get_accessible().set_name(title)
        control.connect("clicked", lambda _: action())
        return control

    def refresh_media(self):
        if self.media_updating:
            return
        self.media_updating = True

        def updated(output):
            self.media_updating = False
            self.update_media(output)

        def load_players(output):
            players = tuple(dict.fromkeys(player for player in output.splitlines()
                                          if player and player != "playerctld"))
            if not players:
                updated("")
                return
            remaining = len(players)
            results = []

            def received(metadata):
                nonlocal remaining
                if metadata:
                    results.append(metadata)
                remaining -= 1
                if not remaining:
                    updated("\n".join(results))

            for player in players:
                run("timeout", "2", "playerctl", "--player", player,
                    "metadata", "--format", PLAYER_FORMAT, done=received, preserve_output=True)

        run("timeout", "2", "playerctl", "--list-all", done=load_players)

    def media_changed(self, _bus, _sender, _path, _interface, _signal, params):
        _, changed, _ = params.unpack()
        if changed.keys() & {"Metadata", "PlaybackStatus", "Shuffle", "LoopStatus"}:
            self.refresh_media()

    def set_top_media_waves(self, playing):
        playing = playing and not self.fullscreen
        if playing == self.media_wave_window.get_visible():
            return
        if playing:
            self.media_wave_window.show_all()
            if self.media_waves.get_settings().get_property("gtk-enable-animations"):
                self.media_wave_tick = self.media_waves.add_tick_callback(self.redraw_top_media_waves)
        else:
            if self.media_wave_tick is not None:
                self.media_waves.remove_tick_callback(self.media_wave_tick)
                self.media_wave_tick = None
            self.media_wave_window.hide()

    @staticmethod
    def redraw_top_media_waves(widget, _clock):
        widget.queue_draw()
        return GLib.SOURCE_CONTINUE

    @staticmethod
    def draw_top_media_waves(widget, context):
        width = widget.get_allocated_width()
        _, color = widget.get_style_context().lookup_color("mauve")
        animated = widget.get_settings().get_property("gtk-enable-animations")
        time = monotonic() if animated else 0.0
        context.set_line_width(1.35)
        context.set_line_join(cairo.LINE_JOIN_ROUND)
        for index in range(3):
            phase = (time / 2 + index / 3) % 1
            depth = phase * (MEDIA_WAVE_HEIGHT + 8) - 4
            opacity = 0.76 * sin(pi * phase)
            context.new_path()
            for x in range(0, width + 8, 8):
                curve = 5 * sin(x / 46 - time * 3)
                curve += 2 * sin(x / 130 + time * 2)
                context.line_to(x, depth + curve)
            context.set_source_rgba(color.red, color.green, color.blue, opacity)
            context.stroke()
        return False

    def update_media(self, output):
        self.media_tracks = available_tracks(output)
        self.set_top_media_waves(any(track.status == "Playing" for track in self.media_tracks))
        current = next((item for item in self.media_tracks if item.status == "Playing"),
                       self.media_tracks[0] if self.media_tracks else None)
        self.notch_lyrics.update(current)
        self.notch_disc.set_playing(bool(current and current.status == "Playing"))
        selected = self.media_track.player if self.media_track else None
        track = next((track for track in self.media_tracks if track.player == selected), None)
        if track is None:
            track = next((track for track in self.media_tracks if track.status == "Playing"),
                         self.media_tracks[0] if self.media_tracks else None)
        self.show_media_track(track)

    def cycle_media(self, step):
        if self.media_track is None or len(self.media_tracks) < 2:
            return
        index = self.media_tracks.index(self.media_track)
        self.show_media_track(self.media_tracks[(index + step) % len(self.media_tracks)])

    def show_media_track(self, track):
        if self.media_track and (not track or track.key != self.media_track.key):
            if self.media_seek_timer is not None:
                GLib.source_remove(self.media_seek_timer)
                self.media_seek_timer = None
        self.media_track = track
        playing = bool(track and track.status == "Playing")
        if playing != self.media_playing:
            self.media_playing = playing
            self.media_play_icon.queue_draw()
            self.update_media_meter()
        self.media_title.set_text(track.title if track else "Nothing playing")
        self.media_artist.set_text(track.artist if track else "")
        for control in (self.media_play, self.media_previous, self.media_next):
            control.set_sensitive(track is not None)
        if track and track.duration:
            self.media_seek.set_range(0, track.duration)
            if self.media_seek_timer is None and not self.media_seek.get_state_flags() & Gtk.StateFlags.ACTIVE:
                self.media_seek.set_value(track.position)
        else:
            self.media_seek.set_range(0, 1)
            self.media_seek.set_value(0)
        self.media_seek.set_sensitive(bool(track and track.duration))
        self.media_elapsed.set_text(duration_text(self.media_seek.get_value()))
        self.media_duration.set_text(duration_text(track.duration if track else 0))
        art = track.artwork if track else ""
        if art != self.media_art_url:
            self.media_art_url = art
            self.set_media_art(self.media_cover, None, MEDIA_ART_SIZE)
            self.media_artwork.load(art, lambda pixbuf: self.set_media_art(self.media_cover, pixbuf, MEDIA_ART_SIZE)
                                    if art == self.media_art_url else None)

    def set_media_art(self, widget, pixbuf, size):
        if pixbuf is None:
            widget.set_from_icon_name("audio-x-generic-symbolic", Gtk.IconSize.DIALOG)
            widget.set_pixel_size(46 if size > 100 else 18)
            return
        ratio = max(size / pixbuf.get_width(), size / pixbuf.get_height())
        width = max(size, round(pixbuf.get_width() * ratio))
        height = max(size, round(pixbuf.get_height() * ratio))
        cover = pixbuf.scale_simple(width, height, GdkPixbuf.InterpType.BILINEAR)
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, size, size)
        context = cairo.Context(surface)
        radius = 9
        for x, y, angle in ((size - radius, radius, -pi / 2),
                            (size - radius, size - radius, 0),
                            (radius, size - radius, pi / 2),
                            (radius, radius, pi)):
            context.arc(x, y, radius, angle, angle + pi / 2)
        context.close_path()
        context.clip()
        Gdk.cairo_set_source_pixbuf(context, cover, (size - width) / 2, (size - height) / 2)
        context.paint()
        widget.set_from_surface(surface)

    def media_command(self, command, *args):
        if self.media_track:
            run("timeout", "1", "playerctl", "--player", self.media_track.player,
                command, *args, done=lambda _: self.refresh_media())

    def schedule_media_seek(self, _slider, _scroll, value):
        if not self.media_track or not self.media_track.duration:
            return True
        if self.media_seek_timer is not None:
            GLib.source_remove(self.media_seek_timer)
        track_key = self.media_track.key
        position = max(0, min(value, self.media_track.duration))
        self.media_elapsed.set_text(duration_text(position))

        def apply():
            self.media_seek_timer = None
            if self.media_track and self.media_track.key == track_key:
                self.media_command("position", f"{position:.3f}")
            return GLib.SOURCE_REMOVE

        self.media_seek_timer = GLib.timeout_add(90, apply)
        return False

    def draw_audio_mic_slash(self, icon, cr):
        if icon.get_parent().get_style_context().has_class("muted"):
            x, y = icon.get_allocated_width() / 2, icon.get_allocated_height() / 2
            style = icon.get_style_context()
            Gdk.cairo_set_source_rgba(cr, style.get_color(style.get_state()))
            cr.set_line_width(1.7)
            cr.set_line_cap(cairo.LINE_CAP_ROUND)
            cr.move_to(x - 6, y - 7)
            cr.line_to(x + 6, y + 7)
            cr.stroke()
        return False

    def audio_level(self, target, title, trailing=None):
        row = Gtk.Box(spacing=10, valign=Gtk.Align.CENTER)
        row.get_style_context().add_class("audio-level")
        icon = Gtk.Image.new_from_icon_name(AUDIO_ICONS[target][0], Gtk.IconSize.MENU)
        icon.set_pixel_size(24 if target == "@DEFAULT_AUDIO_SINK@" else 20)
        if target == "@DEFAULT_AUDIO_SOURCE@":
            icon.connect_after("draw", self.draw_audio_mic_slash)
        self.audio_level_icons[target] = icon
        mute = Gtk.Button()
        mute.get_style_context().add_class("audio-level-mute")
        mute.set_size_request(24, 24)
        mute.set_sensitive(False)
        mute.add(icon)
        mute.connect("clicked", lambda _: self.toggle_mute(target))
        row.pack_start(mute, False, False, 0)

        slider = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        slider.set_draw_value(False)
        slider.set_tooltip_text(title)
        slider.get_accessible().set_name(title)
        slider.connect("change-value", self.change_volume, target)
        slider.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK)
        slider.connect("scroll-event", self.scroll_audio, target)
        self.audio_sliders[target] = slider
        row.pack_start(slider, True, True, 0)

        if trailing is not None:
            row.pack_end(trailing, False, False, 0)
        return row

    def _scroll_steps(self, event, key, vertical_only=False):
        if event.direction == Gdk.ScrollDirection.SMOOTH:
            if event.is_scroll_stop_event():
                self.audio_scroll_delta.pop(key, None)
                return 0
            _, dx, dy = event.get_scroll_deltas()
            if vertical_only and abs(dx) > abs(dy):
                return 0
            movement = -dy if vertical_only else (dx if abs(dx) > abs(dy) else -dy)
            source = event.get_source_device()
            if source is not None and source.get_source() == Gdk.InputSource.MOUSE:
                self.audio_scroll_delta.pop(key, None)
                return (movement > 0) - (movement < 0)
            previous = self.audio_scroll_delta.get(key, 0)
            total = movement if previous * movement < 0 else previous + movement
            steps = int(total)
            self.audio_scroll_delta[key] = total - steps
            return steps
        self.audio_scroll_delta.pop(key, None)
        if vertical_only:
            if event.direction == Gdk.ScrollDirection.UP:
                return 1
            if event.direction == Gdk.ScrollDirection.DOWN:
                return -1
            return 0
        return 1 if event.direction in (Gdk.ScrollDirection.UP, Gdk.ScrollDirection.RIGHT) else -1

    def scroll_notch_media(self, _widget, event):
        steps = self._scroll_steps(event, "notch-media", vertical_only=True)
        if steps:
            change = f"{abs(steps)}%+" if steps > 0 else f"{abs(steps)}%-"
            run("wpctl", "set-volume", "--limit", "1.0", "@DEFAULT_AUDIO_SINK@", change,
                done=lambda _: self.refresh_audio("@DEFAULT_AUDIO_SINK@", show_indicator=True))
        return True

    def scroll_audio(self, slider, event, target):
        steps = self._scroll_steps(event, target)
        if steps:
            current = slider.get_value()
            slider.set_value(round(current) + steps)
            if slider.get_value() != current:
                self.change_volume(slider, None, slider.get_value(), target)
        return True

    def change_volume(self, _slider, _scroll, value, target):
        self.volume_revision[target] = self.volume_revision.get(target, 0) + 1
        self.volume_pending[target] = round(max(0, min(100, value)))
        if target in self.volume_timers:
            GLib.source_remove(self.volume_timers[target])
        self.volume_timers[target] = GLib.timeout_add(65, self.flush_volume, target)
        return False

    def flush_volume(self, target):
        self.volume_timers.pop(target, None)
        if target in self.volume_inflight:
            return GLib.SOURCE_REMOVE
        amount = self.volume_pending.pop(target)
        self.volume_inflight.add(target)

        def applied(_output):
            self.volume_inflight.remove(target)
            if target in self.volume_pending:
                if target not in self.volume_timers:
                    self.flush_volume(target)
            else:
                self.refresh_audio(target, show_indicator=True)

        run("wpctl", "set-volume", "--limit", "1.0", target, f"{amount}%", done=applied)
        return GLib.SOURCE_REMOVE

    def minimal_controls(self):
        layout = Gtk.Box(spacing=9)
        layout.get_style_context().add_class("control-center")
        self.connection_drawers = {}
        self.connection_lists = {}
        self.connection_feedback = {}
        self.connection_pending = set()
        self.connection_pages = {
            "wifi": ("Wi-Fi networks", "nm-connection-editor"),
            "bluetooth": ("Bluetooth devices", "blueman-manager"),
        }

        panel = self.column(12)
        panel.get_style_context().add_class("control-overview")
        panel.set_size_request(340, -1)
        panel.get_style_context().add_class("control-core")
        header = Gtk.Box(spacing=7)
        self.control_time = label("", "control-time")
        self.control_date = label("", "control-date")
        header.pack_start(self.control_time, False, False, 0)
        header.pack_start(self.control_date, False, False, 0)
        power = Gtk.Button(width_request=32, height_request=32, valign=Gtk.Align.CENTER,
                           tooltip_text="Open power menu")
        power.get_style_context().add_class("control-header-action")
        power.get_accessible().set_name("Open power menu")
        power.add(system_icon("power", size=18))
        power.connect("clicked", lambda _: self.open_power_menu())
        header.pack_end(power, False, False, 0)
        notifications = Gtk.Button(width_request=32, height_request=32, valign=Gtk.Align.CENTER,
                                   tooltip_text="Open notifications")
        notifications.get_style_context().add_class("control-header-action")
        notifications.get_accessible().set_name("Open notifications")
        notifications.add(system_icon("bell", size=18))
        notifications.connect("clicked", lambda _: self.show_notifications())
        header.pack_end(notifications, False, False, 0)
        wallpaper = Gtk.Button(width_request=32, height_request=32, valign=Gtk.Align.CENTER,
                                 tooltip_text="Open themes and wallpapers")
        wallpaper.get_style_context().add_class("control-header-action")
        wallpaper.get_accessible().set_name("Open themes and wallpapers")
        wallpaper.add(system_icon("paintbrush", size=18))
        wallpaper.connect("clicked", lambda _: self.open_auxiliary("wallpapers"))
        header.pack_end(wallpaper, False, False, 0)
        panel.pack_start(header, False, False, 0)
        panel.pack_start(self.quick_settings(), False, False, 0)
        self.audio_devices = {}
        panel.pack_start(self.audio_device_card("sink", "@DEFAULT_AUDIO_SINK@", "Sound"), False, False, 0)
        panel.pack_start(self.audio_device_card("source", "@DEFAULT_AUDIO_SOURCE@", "Microphone"), False, False, 0)
        self.connection_drawer("wifi")
        self.connection_drawer("bluetooth")
        self.control_pages = Gtk.Stack(vhomogeneous=False, interpolate_size=True,
                                       transition_duration=ISLAND_SWITCH_MS)
        self.control_pages.connect("notify::transition-running", self.update_stack_trail)
        self.control_pages.add_named(panel, "overview")
        self.control_pages.add_named(self.audio_presets(), "presets")
        self.control_pages.add_named(self.system_stats(), "stats")
        self.control_pages.add_named(TrayView(self.close_control_detail), "tray")
        layout.pack_start(self.control_pages, True, True, 0)
        return layout

    def open_power_menu(self):
        self.dismiss(None, None)
        GLib.timeout_add(
            130,
            lambda: (run(str(HOME / ".config/rofi/powermenu.sh")), GLib.SOURCE_REMOVE)[1],
        )

    def audio_device_card(self, kind, target, title):
        card = self.column(0)
        card.get_style_context().add_class("control-audio-card")
        toggle = Gtk.Button(valign=Gtk.Align.CENTER, tooltip_text=f"Show {title.lower()} devices")
        toggle.get_style_context().add_class("audio-device-toggle")
        toggle.get_accessible().set_name(f"Show {title.lower()} devices")
        arrow = Gtk.Image.new_from_icon_name("go-next-symbolic", Gtk.IconSize.MENU)
        toggle.add(arrow)
        card.pack_start(self.audio_level(target, title, trailing=toggle), False, False, 0)

        devices = self.column(4)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    min_content_height=218, max_content_height=218)
        scroll.add(devices)
        content = self.column(8)
        content.get_style_context().add_class("connection-panel")
        content.pack_start(label(f"{title} devices", "control-caption"), False, False, 0)
        content.pack_start(scroll, True, True, 0)
        drawer = self.add_side_panel(kind, content)
        self.audio_devices[kind] = (drawer, devices, target)
        self.side_arrows[kind] = arrow
        toggle.connect("clicked", lambda _: self.toggle_side_panel(kind))
        return card

    def refresh_audio_devices(self, kind):
        drawer, _, _ = self.audio_devices[kind]
        if not drawer.get_reveal_child():
            return

        def listed(output):
            run("pactl", f"get-default-{kind}",
                done=lambda default: self.render_audio_devices(kind, output, default))

        run("pactl", "-f", "json", "list", f"{kind}s", done=listed)

    def render_audio_devices(self, kind, output, default):
        drawer, rows, target = self.audio_devices[kind]
        if not drawer.get_reveal_child():
            return
        try:
            devices = json.loads(output)
        except ValueError:
            devices = []
        for child in rows.get_children():
            child.destroy()
        for device in devices:
            name = device["name"]
            if kind == "source" and name.endswith(".monitor"):
                continue
            caption = device.get("description") or name
            active = name == default
            row = Gtk.Button()
            row.get_style_context().add_class("connection-action")
            row.get_accessible().set_name(f"{caption}, current default" if active else caption)
            row.set_tooltip_text(caption)
            row.connect("clicked", lambda _, selected=name: self.select_audio_device(kind, target, selected))
            entry = Gtk.Box(spacing=7)
            entry.get_style_context().add_class("connection-entry")
            if active:
                entry.get_style_context().add_class("connection-active")
            icon_name = "audio-volume-high-symbolic" if kind == "sink" else "audio-input-microphone-symbolic"
            icon = Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.MENU)
            icon.set_pixel_size(13)
            icon.get_style_context().add_class("system-icon")
            entry.pack_start(icon, False, False, 0)
            labels = self.column(2)
            heading = label(caption, "connection-name")
            heading.set_line_wrap(True)
            heading.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
            heading.set_lines(2)
            labels.pack_start(heading, False, False, 0)
            labels.pack_start(label("Default device" if active else "Available", "control-hint"), False, False, 0)
            entry.pack_start(labels, True, True, 0)
            if active:
                marker = Gtk.Image.new_from_icon_name("object-select-symbolic", Gtk.IconSize.MENU)
                marker.get_style_context().add_class("connection-check")
                marker.set_pixel_size(13)
                entry.pack_end(marker, False, False, 0)
            row.add(entry)
            rows.pack_start(row, False, False, 0)
        if not rows.get_children():
            rows.pack_start(label("No audio devices found", "control-hint"), False, False, 0)
        rows.show_all()
        self.size_side_panel(kind)

    def select_audio_device(self, kind, target, device):
        def applied(_output):
            self.refresh_audio_devices(kind)
            self.refresh_audio(target)

        run("pactl", f"set-default-{kind}", device, done=applied)

    def side_panel_x(self, key, x, width):
        if SIDE_PANEL_SIDES[key] == "left":
            return x - SIDE_PANEL_GAP - SIDE_PANEL_WIDTH
        return x + width + SIDE_PANEL_GAP

    def position_overlay(self, _overlay, popup, rect):
        location = self.notch.translate_coordinates(self.window, 0, 0)
        if location is None:
            return False
        x, y = location
        if popup is self.notification_banner:
            rect.width = popup.get_preferred_width()[1]
            rect.height = popup.get_preferred_height()[1]
            rect.x = (self.frame.get_allocated_width() - rect.width) // 2
            rect.y = OPEN_TOP_OFFSET
            return True
        if popup in (self.notch_status_badge, self.status_popup):
            rect.width = max(STATUS_BADGE_SIZE, self.notch_status_row.get_preferred_width()[1])
            rect.x = x + self.notch.get_allocated_width() + STATUS_BADGE_GAP
            rect.y = y + (self.notch.get_allocated_height() - STATUS_BADGE_SIZE) // 2
            rect.height = max(STATUS_BADGE_SIZE, popup.get_preferred_height_for_width(rect.width)[1])
            return True
        rect.x = self.side_panel_x(popup.side_key, x, self.notch.get_allocated_width())
        rect.y = y
        rect.width = SIDE_PANEL_WIDTH
        rect.height = popup.get_preferred_height_for_width(SIDE_PANEL_WIDTH)[1]
        return True

    def add_side_panel(self, key, content):
        content.set_size_request(SIDE_PANEL_WIDTH, -1)
        content.get_style_context().add_class("control-drawer")
        transition = (Gtk.RevealerTransitionType.SLIDE_LEFT if SIDE_PANEL_SIDES[key] == "left"
                      else Gtk.RevealerTransitionType.SLIDE_RIGHT)
        drawer = Gtk.Revealer(transition_type=transition, transition_duration=ISLAND_MOTION_MS)
        drawer.add(content)
        drawer.connect("size-allocate", lambda *_: self.refresh_side_input())
        self.side_panels[key] = drawer
        drawer.side_key = key
        self.frame.add_overlay(drawer)
        content.show_all()
        drawer.set_no_show_all(True)
        return drawer

    def size_side_panel(self, key):
        popup = self.side_panels[key]
        _, height = popup.get_child().get_preferred_height_for_width(SIDE_PANEL_WIDTH)
        popup.set_size_request(SIDE_PANEL_WIDTH, height)

    def refresh_side_input(self):
        self.update_input_region(self.notch, self.notch.get_allocation())

    def toggle_side_panel(self, key):
        opening = not self.side_panels[key].get_reveal_child()
        for other in self.side_panels:
            if SIDE_PANEL_SIDES[other] == SIDE_PANEL_SIDES[key]:
                self.set_side_panel(other, opening and other == key)
        self.refresh_side_input()
        if opening:
            if key in self.audio_devices:
                self.refresh_audio_devices(key)
            else:
                self.refresh_settings()

    def set_side_panel(self, key, opened):
        popup = self.side_panels[key]
        self.animate_revealed_panel(popup, opened)
        if opened:
            self.size_side_panel(key)
        if key in self.side_arrows:
            arrow = "go-previous-symbolic" if SIDE_PANEL_SIDES[key] == "left" else "go-next-symbolic"
            self.side_arrows[key].set_from_icon_name(arrow if opened else "go-next-symbolic",
                                                     Gtk.IconSize.MENU)

    @staticmethod
    def animate_revealed_panel(panel, opened):
        if panel.get_reveal_child() == opened:
            return
        if timeout := getattr(panel, "motion_timeout", 0):
            GLib.source_remove(timeout)
            panel.motion_timeout = 0
        animated = panel.get_settings().get_property("gtk-enable-animations")
        style = panel.get_style_context()
        if animated:
            style.add_class("motion-trail")
        if opened:
            panel.show()
        panel.set_reveal_child(opened)

        def finish():
            panel.motion_timeout = 0
            style.remove_class("motion-trail")
            if not panel.get_reveal_child():
                panel.hide()
            return GLib.SOURCE_REMOVE

        if animated:
            panel.motion_timeout = GLib.timeout_add(panel.get_transition_duration() + 16, finish)
        else:
            finish()

    def close_side_panels(self):
        if any(panel.get_reveal_child() for panel in self.side_panels.values()):
            for key in self.side_panels:
                self.set_side_panel(key, False)
            self.refresh_side_input()

    def connection_drawer(self, key):
        title, manager = self.connection_pages[key]
        content = self.column(8)
        content.get_style_context().add_class("connection-panel")
        heading = Gtk.Box(spacing=5)
        heading.pack_start(label(title.removesuffix(" networks").removesuffix(" devices"),
                                 "control-caption"), True, True, 0)
        if which(manager):
            settings = Gtk.Button.new_from_icon_name("emblem-system-symbolic", Gtk.IconSize.MENU)
            settings.set_tooltip_text(f"Open {title} settings")
            settings.get_accessible().set_name(f"Open {title} settings")
            settings.connect("clicked", lambda _: self.open_settings(manager))
            heading.pack_end(settings, False, False, 0)
        content.pack_start(heading, False, False, 0)
        self.connection_lists[key] = self.column(2)
        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                    min_content_height=218, max_content_height=218)
        scroll.add(self.connection_lists[key])
        content.pack_start(scroll, True, True, 0)
        feedback = label("", "control-hint")
        feedback.set_ellipsize(Pango.EllipsizeMode.NONE)
        feedback.set_line_wrap(True)
        feedback.set_no_show_all(True)
        self.connection_feedback[key] = feedback
        content.pack_start(feedback, False, False, 0)
        self.connection_drawers[key] = self.add_side_panel(key, content)

    def update_connection_list(self, key, entries, empty, battery_levels=None):
        drawer = self.connection_drawers[key]
        if not drawer.get_reveal_child():
            return
        rows = self.connection_lists[key]
        for child in rows.get_children():
            child.destroy()
        for name, detail, connected, signal, secured, command in entries:
            row = Gtk.Box(spacing=7)
            row.get_style_context().add_class("connection-entry")
            if connected:
                row.get_style_context().add_class("connection-active")
            icon = system_icon(key, size=13)
            row.pack_start(icon, False, False, 0)
            caption = self.column(2)
            caption.pack_start(label(name, "connection-name"), False, False, 0)
            caption.pack_start(label(detail, "control-hint"), False, False, 0)
            row.pack_start(caption, True, True, 0)
            if connected:
                marker = Gtk.Image.new_from_icon_name("object-select-symbolic", Gtk.IconSize.MENU)
                marker.get_style_context().add_class("connection-check")
                marker.set_pixel_size(13)
                row.pack_end(marker, False, False, 0)
                if battery_levels and command in battery_levels:
                    battery = self.wireless_battery_icon(*battery_levels[command])
                    row.pack_end(battery, False, False, 0)
            elif signal:
                value = Gtk.Box(spacing=3, valign=Gtk.Align.CENTER)
                value.pack_start(label(signal, "control-hint"), False, False, 0)
                if secured:
                    lock = Gtk.Image.new_from_icon_name("system-lock-screen-symbolic", Gtk.IconSize.MENU)
                    lock.set_pixel_size(9)
                    value.pack_start(lock, False, False, 0)
                row.pack_end(value, False, False, 0)
            if command:
                action = "Disconnect" if connected else "Connect"
                tile = Gtk.Button()
                tile.get_style_context().add_class("connection-action")
                tile.get_accessible().set_name(f"{action} {name}")
                tile.set_tooltip_text(f"{action} {name}")
                tile.add(row)
                tile.connect("clicked", lambda _, args=command, verb=action, locked=secured:
                             self.run_connection_action(key, args, verb, locked))
                rows.pack_start(tile, False, False, 0)
            else:
                rows.pack_start(row, False, False, 0)
        if not entries:
            rows.pack_start(label(empty, "control-hint"), False, False, 4)
        rows.show_all()
        self.size_side_panel(key)

    def run_connection_action(self, key, command, verb, secured):
        if key in self.connection_pending:
            return
        feedback = self.connection_feedback[key]
        self.connection_pending.add(key)
        feedback.set_text("Connecting…" if verb == "Connect" else "Disconnecting…")
        feedback.show()
        self.size_side_panel(key)

        def finish(success):
            self.connection_pending.discard(key)
            if success:
                feedback.hide()
            else:
                message = f"Could not {verb.lower()}."
                if key == "wifi" and secured and verb == "Connect":
                    message += " Open Wi-Fi settings to enter credentials if required."
                feedback.set_text(message)
            self.size_side_panel(key)
            self.refresh_settings()

        try:
            process = Gio.Subprocess.new(("timeout", "20", *command),
                                         Gio.SubprocessFlags.STDOUT_SILENCE |
                                         Gio.SubprocessFlags.STDERR_SILENCE)
        except GLib.Error:
            finish(False)
            return

        def completed(proc, result):
            try:
                finish(proc.wait_check_finish(result))
            except GLib.Error:
                finish(False)

        process.wait_check_async(None, completed)

    def toggle_caffeine(self):
        on = self.caffeine_cookie is None
        method = "Inhibit" if on else "UnInhibit"
        args = (GLib.Variant("(ss)", ("Syrax Island", "Caffeine")) if on
                else GLib.Variant("(u)", (self.caffeine_cookie,)))
        try:
            reply = self.inbox_bus.call_sync(
                "org.freedesktop.ScreenSaver", "/org/freedesktop/ScreenSaver",
                "org.freedesktop.ScreenSaver", method, args, None,
                Gio.DBusCallFlags.NONE, 1000, None,
            )
        except GLib.Error:
            self.set_setting_state("caffeine", "Unavailable", "cafe", not on)
            return
        self.caffeine_cookie = reply.unpack()[0] if on else None
        self.set_setting_state("caffeine", "On" if on else "Off", "cafe", on)
        self.notch_status_state["caffeine"] = self.caffeine_cookie is not None
        self._update_notch_status()

    def quick_settings(self):
        settings = self.column(12)
        self.settings_status = {}
        self.settings_icons = {}
        self.settings_tiles = {}
        self.radio_switches = {}
        self.wifi_enabled = None
        self.bluetooth_enabled = None
        self.radio_pending = set()
        self.radio_revision = {"wifi": 0, "bluetooth": 0}
        radios = Gtk.Box(spacing=12, homogeneous=True)
        shortcuts = Gtk.Box()
        actions = []
        custom_icons = {"wifi": "wifi", "bluetooth": "bluetooth", "caffeine": "coffee"}
        for key, title, action in (
            ("wifi", "Wi-Fi", self.toggle_wifi),
            ("bluetooth", "Bluetooth", self.toggle_bluetooth),
            ("dnd", "Do Not Disturb", self.toggle_dnd),
            ("caffeine", "Caffeine", self.toggle_caffeine),
        ):
            icon = system_icon(custom_icons[key], size=19) if key in custom_icons else Gtk.Image()
            if isinstance(icon, Gtk.Image):
                icon.set_pixel_size(19)
            self.settings_icons[key] = icon
            icon.get_style_context().add_class("setting-icon")
            status = label("Checking…", "control-hint")
            self.settings_status[key] = status
            content = self.column(2)
            content.pack_start(label(title, "control-caption"), False, False, 0)
            content.pack_start(status, False, False, 0)
            if key in self.connection_pages:
                tile = self.column(4)
                tile.get_style_context().add_class("control-radio")
                top = Gtk.Box()
                top.pack_start(icon, False, False, 0)
                switch = Gtk.Switch(valign=Gtk.Align.CENTER)
                switch.get_accessible().set_name(f"Toggle {title}")
                signal_id = switch.connect("state-set", self.on_radio_switch, key, action)
                self.radio_switches[key] = (switch, signal_id)
                top.pack_end(switch, False, False, 0)
                tile.pack_start(top, False, False, 0)
                details = Gtk.Button()
                details.get_style_context().add_class("control-radio-details")
                details.get_accessible().set_name(f"Show {self.connection_pages[key][0]}")
                details.connect("clicked", lambda _, selected=key: self.toggle_side_panel(selected))
                row = Gtk.Box(spacing=5)
                row.pack_start(content, True, True, 0)
                row.pack_end(Gtk.Image.new_from_icon_name("go-next-symbolic", Gtk.IconSize.MENU),
                             False, False, 0)
                details.add(row)
                tile.pack_start(details, False, False, 0)
                radios.pack_start(tile, True, True, 0)
            else:
                tile = self.quick_action(title, icon, action)
                if key == "dnd":
                    tile.connect("button-release-event", self.on_dnd_release)
                actions.append(tile)
            self.settings_tiles[key] = tile
            self.set_setting_state(key, "Off" if key == "caffeine" else "Checking…",
                                   "cafe" if key == "caffeine" else "content-loading")
        self.record_icon = Gtk.Image.new_from_icon_name("media-record-symbolic", Gtk.IconSize.BUTTON)
        self.record_icon.set_pixel_size(19)
        self.record_button = self.quick_action("Open OBS Studio", self.record_icon, self.toggle_obs_recording)
        actions.append(self.record_button)
        for title, icon_kind, action in (
            ("Easy Effects", "settings", self.open_audio_presets),
            ("System Stats", "activity", self.open_system_stats),
        ):
            actions.append(self.quick_action(title, system_icon(icon_kind, size=19), action))
        tray_icon = Gtk.Image.new_from_icon_name("view-app-grid-symbolic", Gtk.IconSize.BUTTON)
        tray_icon.set_pixel_size(19)
        actions.append(self.quick_action("System Tray", tray_icon, self.open_system_tray))
        for index, action in enumerate(actions):
            if index:
                shortcuts.pack_start(Gtk.Box(width_request=4), True, True, 0)
            shortcuts.pack_start(action, False, False, 0)
        settings.pack_start(radios, False, False, 0)
        settings.pack_start(shortcuts, False, False, 0)
        return settings

    def quick_action(self, title, icon, action):
        button = Gtk.Button(width_request=49, height_request=49, tooltip_text=title)
        button.get_accessible().set_name(title)
        button.get_style_context().add_class("control-quick-action")
        button.add(icon)
        button.connect("clicked", lambda _: action())
        return button

    def toggle_obs_recording(self):
        if not self.obs_recording.toggle():
            run("pgrep", "-x", "obs", done=lambda output: self.open_obs_if_closed(output))

    def open_obs_if_closed(self, output):
        if not output:
            self.dismiss(None, None)
            run("obs")
        else:
            self.record_button.set_tooltip_text(
                self.obs_recording.problem or "Waiting for OBS WebSocket. Check Tools → WebSocket Server Settings."
            )

    def update_obs_recording(self):
        recording = self.obs_recording
        style = self.record_button.get_style_context()
        if recording.active:
            style.add_class("recording-active")
        else:
            style.remove_class("recording-active")
        action = ("Stop OBS recording" if recording.active else "Start OBS recording") if recording.ready else "Open OBS Studio"
        self.record_button.get_accessible().set_name(action)
        self.record_button.set_tooltip_text(recording.problem or action)
        self.record_icon.set_from_icon_name(
            "media-playback-stop-symbolic" if recording.active else "media-record-symbolic", Gtk.IconSize.BUTTON,
        )
        self.recording_readout.set_text(f"● {duration_text(recording.duration)}" if recording.active else "")
        self.recording_readout.set_visible(recording.active and not self.revealer.get_reveal_child())

    def on_radio_switch(self, switch, state, key, action):
        if key not in self.radio_pending:
            self.radio_pending.add(key)
            self.radio_revision[key] += 1
            switch.set_sensitive(False)
            self.settings_status[key].set_text("Enabling…" if state else "Disabling…")
            action(state, lambda _: self.finish_radio_change(key))
        return True

    def finish_radio_change(self, key):
        self.radio_pending.discard(key)
        self.radio_switches[key][0].set_sensitive(True)
        self.refresh_radio(key)

    def open_audio_presets(self):
        self.close_side_panels()
        self.refresh_presets()
        self.control_pages.set_visible_child_full("presets", PANEL_TRANSITIONS["presets"][0])

    def close_control_detail(self):
        page = self.control_pages.get_visible_child_name()
        if page in {"presets", "stats", "tray"}:
            self.control_pages.set_visible_child_full("overview", PANEL_TRANSITIONS[page][1])

    def audio_presets(self):
        group = self.column(8)
        group.set_name("audio-presets")
        group.get_style_context().add_class("control-core")
        header = Gtk.Box(spacing=9)
        header.get_style_context().add_class("auxiliary-toolbar")
        back = button("‹ Back", self.close_control_detail)
        back.get_accessible().set_name("Back to Control Center")
        header.pack_start(back, False, False, 0)
        header.set_center_widget(label("Easy Effects", "preset-heading"))
        group.pack_start(header, False, False, 0)
        self.easyeffects = which("easyeffects")
        self.preset_names = ()
        self.preset_buttons = {}
        self.preset_empty = label("EasyEffects presets are unavailable", "detail")
        self.preset_empty.set_no_show_all(True)
        self.preset_empty.show()
        group.pack_start(self.preset_empty, False, False, 0)
        self.preset_row = self.column(5)
        self.preset_view = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER,
                                             vscrollbar_policy=Gtk.PolicyType.AUTOMATIC,
                                             max_content_height=330, propagate_natural_height=True)
        self.preset_view.set_no_show_all(True)
        self.preset_view.add(self.preset_row)
        group.pack_start(self.preset_view, False, False, 0)
        return group

    def refresh_presets(self):
        if not self.easyeffects:
            return
        folders = (Path(GLib.get_user_data_dir()), Path(GLib.get_user_config_dir()))
        names = {file.stem for base in folders for file in (base / "easyeffects/output").glob("*.json")
                 if file.is_file()}
        ordered = tuple(sorted(names, key=str.casefold))
        if ordered != self.preset_names:
            self.preset_names = ordered
            for child in self.preset_row.get_children():
                child.destroy()
            self.preset_buttons.clear()
            for name in ordered:
                tile = Gtk.Button(focus_on_click=False)
                tile.set_tooltip_text(name)
                tile.get_accessible().set_name(name)
                tile.connect("clicked", lambda _tile, preset=name: self.apply_preset(preset))
                content = Gtk.Box(spacing=9)
                normalized = name.casefold()
                icon_name = next((symbol for keyword, symbol in PRESET_ICONS if keyword in normalized),
                                 "multimedia-volume-control-symbolic")
                icon = Gtk.Image.new_from_icon_name(icon_name, Gtk.IconSize.MENU)
                caption = label(name)
                caption.set_max_width_chars(34)
                content.pack_start(icon, False, False, 0)
                content.pack_start(caption, True, True, 0)
                tile.add(content)
                tile.get_style_context().add_class("preset-tile")
                self.preset_row.pack_start(tile, False, False, 0)
                self.preset_buttons[name] = tile
        self.preset_empty.set_text("No EasyEffects output presets found")
        self.preset_empty.set_visible(not ordered)
        self.preset_view.set_visible(bool(ordered))
        if ordered:
            self.preset_row.show_all()
            self.refresh_active_preset()

    def refresh_active_preset(self):
        run("timeout", "2", self.easyeffects, "--last-loaded-preset", "output", done=self.show_active_preset)

    def show_active_preset(self, active):
        for name, tile in self.preset_buttons.items():
            style = tile.get_style_context()
            if name == active:
                style.add_class("active-preset")
            else:
                style.remove_class("active-preset")

    def apply_preset(self, name):
        run("timeout", "3", self.easyeffects, f"--load-preset={name}",
            done=lambda _: self.refresh_active_preset())

    def open_system_tray(self):
        self.close_side_panels()
        self.control_pages.set_visible_child_full("tray", PANEL_TRANSITIONS["tray"][0])

    def open_system_stats(self):
        self.close_side_panels()
        self.refresh_system_stats()
        self.control_pages.set_visible_child_full("stats", PANEL_TRANSITIONS["stats"][0])

    def system_stats(self):
        group = self.column(8)
        group.set_name("system-stats")
        group.get_style_context().add_class("control-core")
        header = Gtk.Box(spacing=9)
        header.get_style_context().add_class("auxiliary-toolbar")
        back = button("‹ Back", self.close_control_detail)
        back.get_accessible().set_name("Back to Control Center")
        header.pack_start(back, False, False, 0)
        header.set_center_widget(label("System Stats", "preset-heading"))
        group.pack_start(header, False, False, 0)

        tiles = Gtk.Grid(column_spacing=8, row_spacing=8,
                         column_homogeneous=True, row_homogeneous=True)
        self.stat_rows = {}
        for index, (key, title) in enumerate((
            ("cpu", "CPU"), ("gpu", "GPU"), ("memory", "Memory"), ("storage", "Storage"),
        )):
            card, detail, usage, temp, gauge = self._stat_card(key, title)
            self.stat_rows[key] = detail, usage, temp, gauge
            if key in {"cpu", "gpu"}:
                attributes = Pango.AttrList()
                attributes.insert(Pango.attr_letter_spacing_new(Pango.SCALE // 2))
                detail.set_attributes(attributes)
            tiles.attach(card, index % 2, index // 2, 1, 1)
        model = cpu_model()
        if model:
            detail = self.stat_rows["cpu"][0]
            detail.set_text(compact_cpu_model(model))
            detail.set_tooltip_text(model)
            detail.show()
        group.pack_start(tiles, False, False, 0)
        return group

    def _stat_card(self, icon_kind, title):
        card = self.column(4)
        card.get_style_context().add_class("stat-card")

        overlay = Gtk.Overlay(halign=Gtk.Align.CENTER)
        gauge = Gtk.DrawingArea(width_request=91, height_request=76)
        gauge.stat_fraction = 0.0
        gauge.connect("draw", self.draw_stat_gauge)
        overlay.add(gauge)
        metrics = self.column(1)
        metrics.set_halign(Gtk.Align.CENTER)
        metrics.set_valign(Gtk.Align.CENTER)
        metrics.set_margin_top(8)
        usage = Gtk.Label(label="—")
        usage.get_style_context().add_class("stat-value")
        icon = system_icon(icon_kind, size=18)
        icon.get_style_context().add_class("stat-icon")
        icon.get_accessible().set_name(title)
        icon.set_tooltip_text(title)
        metrics.pack_start(icon, False, False, 0)
        metrics.pack_start(usage, False, False, 0)
        overlay.add_overlay(metrics)
        card.pack_start(overlay, False, False, 0)

        footer = self.column(2)
        detail = Gtk.Label(ellipsize=Pango.EllipsizeMode.END)
        detail.get_style_context().add_class("control-hint")
        detail.set_no_show_all(True)
        footer.pack_start(detail, False, False, 0)
        temp = Gtk.Label()
        temp.get_style_context().add_class("stat-temp")
        temp.set_no_show_all(True)
        footer.pack_start(temp, False, False, 0)
        card.pack_start(footer, False, False, 0)
        return card, detail, usage, temp, gauge

    @staticmethod
    def draw_stat_gauge(widget, context):
        x = widget.get_allocated_width() / 2
        y = widget.get_allocated_height() / 2 + 4
        radius = min(x - 4, y - 7)
        start = 3 * pi / 4
        sweep = 3 * pi / 2
        style = widget.get_style_context()
        context.set_line_width(8)
        context.set_line_cap(cairo.LINE_CAP_ROUND)
        _, track = style.lookup_color("island_track")
        Gdk.cairo_set_source_rgba(context, track)
        context.arc(x, y, radius, start, start + sweep)
        context.stroke()
        if widget.stat_fraction > 0:
            _, accent = style.lookup_color("mauve")
            Gdk.cairo_set_source_rgba(context, accent)
            context.arc(x, y, radius, start, start + sweep * widget.stat_fraction)
            context.stroke()
        return False

    @staticmethod
    def _set_stat_temp(widget, temp_c):
        if temp_c is None:
            widget.hide()
        else:
            widget.set_text(f"{temp_c:.0f}°C")
            widget.show()

    @staticmethod
    def _set_stat_usage(widget, gauge, percent):
        widget.set_text("—" if percent is None else f"{percent:.0f}%")
        gauge.stat_fraction = 0.0 if percent is None else max(0.0, min(1.0, percent / 100.0))
        gauge.queue_draw()

    def refresh_system_stats(self):
        curr_cpu = read_cpu_times()
        cpu_pct = cpu_usage(self._cpu_prev, curr_cpu)
        if curr_cpu is not None:
            self._cpu_prev = curr_cpu
        _, cpu_u, cpu_t, cpu_bar = self.stat_rows["cpu"]
        self._set_stat_usage(cpu_u, cpu_bar, cpu_pct)
        self._set_stat_temp(cpu_t, cpu_temperature())

        mem_detail, mem_u, mem_t, mem_bar = self.stat_rows["memory"]
        mem = memory_stats()
        if mem is not None:
            used_gib, total_gib, mem_pct = mem
            mem_detail.set_text(f"{used_gib:.1f} / {total_gib:.1f} GiB")
            mem_detail.show()
            self._set_stat_usage(mem_u, mem_bar, mem_pct)
        else:
            mem_detail.hide()
            self._set_stat_usage(mem_u, mem_bar, None)
        self._set_stat_temp(mem_t, memory_temperature())

        self._apply_storage_stats(merge_storage_temperatures(storage_temperatures(), self._udisks_drives))
        if self.system_bus is not None and not self._storage_inflight:
            self._storage_inflight = True
            self.system_bus.call(
                "org.freedesktop.UDisks2", "/org/freedesktop/UDisks2",
                "org.freedesktop.DBus.ObjectManager", "GetManagedObjects",
                None, None, Gio.DBusCallFlags.NONE, 2000, None, self._on_udisks_stats,
            )

        self._query_gpu_stats(self._apply_gpu_stats)

    def _on_udisks_stats(self, bus, result):
        self._storage_inflight = False
        try:
            response = bus.call_finish(result)
            self._udisks_drives = parse_udisks2_drives(response.unpack()[0])
        except GLib.Error:
            return
        self._apply_storage_stats(merge_storage_temperatures(storage_temperatures(), self._udisks_drives))

    def _apply_storage_stats(self, drives):
        detail, usage, temp, gauge = self.stat_rows["storage"]
        used = sum(drive.used_gib for drive in drives if drive.used_gib is not None)
        total = sum(drive.total_gib for drive in drives if drive.total_gib is not None)
        self._set_stat_usage(usage, gauge, 100 * used / total if total else None)
        self._set_stat_temp(temp, max((d.temp_c for d in drives if d.temp_c is not None), default=None))
        detail.set_text(f"{used:.1f} / {total:.1f} GiB" if total else "No mounted drives")
        detail.show()

        lines = []
        for drive in drives:
            info = [drive.model]
            if drive.used_gib is not None and drive.total_gib is not None:
                info.append(f"{drive.used_gib:.1f} / {drive.total_gib:.1f} GiB")
            elif drive.capacity_gib is not None:
                info.append(f"{drive.capacity_gib:.0f} GiB · Unmounted")
            if drive.temp_c is not None:
                info.append(f"{drive.temp_c:.0f}°C")
            lines.append(" · ".join(info))
        gauge.get_parent().set_tooltip_text("\n".join(lines) or None)

    def _query_gpu_stats(self, callback):
        if self._nvidia_smi:
            if not self._gpu_inflight:
                self._gpu_inflight = True

                def completed(output):
                    self._gpu_inflight = False
                    name, usage, temp = parse_nvidia_smi(output)
                    if name is None and usage is None and temp is None:
                        name, usage, temp = sysfs_gpu_stats()
                    callback(name, usage, temp)

                run("timeout", "2", self._nvidia_smi,
                    "--query-gpu=name,utilization.gpu,temperature.gpu,memory.total",
                    "--format=csv,noheader,nounits",
                    done=completed)
        else:
            callback(*sysfs_gpu_stats())

    def _apply_gpu_stats(self, name, usage, temp):
        gpu_detail, gpu_u, gpu_t, gpu_bar = self.stat_rows["gpu"]
        if name:
            gpu_detail.set_text(name)
            gpu_detail.set_tooltip_text(name)
            gpu_detail.show()
        else:
            gpu_detail.hide()
        self._set_stat_usage(gpu_u, gpu_bar, usage)
        self._set_stat_temp(gpu_t, temp)

    def toggle_mute(self, target):
        run("wpctl", "set-mute", target, "toggle", done=lambda _: self.refresh_audio(target))

    def set_setting_state(self, key, text, icon_name, enabled=False):
        self.settings_status[key].set_text(text)
        if key in {"dnd", "caffeine"}:
            title = "Do Not Disturb" if key == "dnd" else "Caffeine"
            self.settings_tiles[key].set_tooltip_text(f"{title} · {text}")
        icon = self.settings_icons[key]
        if isinstance(icon, Gtk.Image):
            icon.set_from_icon_name(f"{icon_name}-symbolic", Gtk.IconSize.BUTTON)
        if key in self.radio_switches:
            switch, handler = self.radio_switches[key]
            with switch.handler_block(handler):
                switch.set_active(bool(enabled))
                switch.set_state(bool(enabled))
        style = self.settings_tiles[key].get_style_context()
        if enabled:
            style.add_class("setting-enabled")
        else:
            style.remove_class("setting-enabled")

    def on_dnd_release(self, _tile, event):
        if event.button == Gdk.BUTTON_SECONDARY:
            self.show_notifications()
            return True
        return False

    def open_settings(self, command, *args):
        if which(command):
            self.dismiss(None, None)
            run(command, *args)

    def refresh_settings(self):
        self.refresh_radio("wifi")
        self.refresh_radio("bluetooth")
        self.refresh_inbox()

    def refresh_radio(self, key):
        if key in self.radio_pending:
            return
        revision = self.radio_revision[key]
        if key == "wifi":
            command, update = ("nmcli", "radio", "wifi"), self.update_wifi
        else:
            command, update = ("bluetoothctl", "show"), self.update_bluetooth

        def apply(output):
            if revision == self.radio_revision[key]:
                update(output)

        run("timeout", "3", *command, done=apply)

    def update_wifi(self, output):
        self.wifi_enabled = {"enabled": True, "disabled": False}.get(output)
        text = {"enabled": "Enabled", "disabled": "Disabled"}.get(output, "Unavailable")
        icon = "network-wireless" if self.wifi_enabled else "network-wireless-disabled"
        self.set_setting_state("wifi", text, icon, enabled=self.wifi_enabled)
        if self.wifi_enabled:
            run("timeout", "2", "nmcli", "-t", "--escape", "no", "-f", "IN-USE,SIGNAL,SECURITY,DEVICE,SSID",
                "device", "wifi", "list", "--rescan", "no", done=self.update_wifi_networks)
        else:
            self.update_connection_list("wifi", [], "Wi-Fi is off")

    def update_wifi_networks(self, output):
        entries = []
        for line in output.splitlines():
            fields = line.split(":", 4)
            if len(fields) != 5:
                continue
            active, signal, security, device, name = fields
            connected = active == "*"
            secured = security.strip() not in {"", "--"}
            if connected and self.wifi_enabled:
                self.settings_status["wifi"].set_text(name or "Hidden network")
            detail = "Connected" if connected else "Secured network" if secured else "Open network"
            command = ()
            if connected and device:
                command = ("nmcli", "--wait", "15", "device", "disconnect", device)
            elif name:
                command = ("nmcli", "--wait", "15", "device", "wifi", "connect", name)
                if device:
                    command += ("ifname", device)
            entries.append((name or "Hidden network", detail, connected, f"{signal}%", secured, command))
        entries.sort(key=lambda entry: not entry[2])
        self.update_connection_list("wifi", entries, "No networks found")

    def toggle_wifi(self, enabled, done):
        run("timeout", "5", "nmcli", "radio", "wifi", "on" if enabled else "off", done=done)

    def update_bluetooth(self, output):
        powered = next((line.partition(":")[2].strip() for line in output.splitlines()
                        if line.strip().startswith("Powered:")), "")
        self.bluetooth_enabled = {"yes": True, "no": False}.get(powered)
        text = {"yes": "Enabled", "no": "Disabled"}.get(powered, "Unavailable")
        icon = "bluetooth-active" if self.bluetooth_enabled else "bluetooth-disabled"
        self.set_setting_state("bluetooth", text, icon, enabled=self.bluetooth_enabled)
        if self.bluetooth_enabled:
            run("timeout", "2", "bluetoothctl", "devices", "Connected", done=self.update_bluetooth_devices)
        else:
            self.update_connection_list("bluetooth", [], "Bluetooth is off")

    def update_bluetooth_devices(self, output):
        connected = self.bluetooth_device_names(output)
        if connected and self.bluetooth_enabled:
            self.settings_status["bluetooth"].set_text(next(iter(connected.values())))
        if self.connection_drawers["bluetooth"].get_reveal_child():
            run("timeout", "2", "bluetoothctl", "devices", "Paired",
                done=lambda paired: self.show_bluetooth_devices(connected, paired))

    def bluetooth_device_names(self, output):
        return {fields[1]: fields[2] for line in output.splitlines()
                if len(fields := line.split(maxsplit=2)) == 3 and fields[0] == "Device"}

    def show_bluetooth_devices(self, connected, paired):
        if not self.bluetooth_enabled:
            return
        entries = []
        battery_levels = {}
        for address, name in (connected | self.bluetooth_device_names(paired)).items():
            active = address in connected
            command = ("bluetoothctl", "--timeout", "15", "disconnect" if active else "connect", address)
            reading = self.bluetooth_batteries.get(address.casefold())
            if active and reading is not None:
                battery_levels[command] = reading
            entries.append((name, "Connected" if active else "Paired", active, "", False, command))
        self.update_connection_list("bluetooth", entries, "No paired devices", battery_levels)

    def toggle_bluetooth(self, enabled, done):
        def set_power(attempts=5):
            def completed(output):
                if output or not enabled or attempts <= 1:
                    done(output)
                else:
                    GLib.timeout_add(150, lambda: (set_power(attempts - 1), GLib.SOURCE_REMOVE)[1])

            run("timeout", "5", "bluetoothctl", "power", "on" if enabled else "off", done=completed)

        if enabled and which("rfkill"):
            run("timeout", "5", "rfkill", "unblock", "bluetooth", done=lambda _: set_power())
        else:
            set_power(1)

    def toggle_dnd(self):
        self.inbox_call("ToggleDnd", done=lambda _: self.refresh_inbox())

    def unmute_status(self, target):
        run("wpctl", "set-mute", target, "0", done=lambda _: self.refresh_audio(target))

    def toggle_side_popup(self, popup):
        self.set_side_popup(None if self.open_side_popup is popup else popup)
        self._update_notch_status()

    def set_side_popup(self, popup):
        previous = self.open_side_popup
        if previous is popup:
            return
        if previous is not None:
            self.animate_revealed_panel(previous, False)
        self.open_side_popup = popup
        if popup is not None:
            self.animate_revealed_panel(popup, True)
        if not self.revealer.get_reveal_child():
            GtkLayerShell.set_keyboard_mode(
                self.window, GtkLayerShell.KeyboardMode.EXCLUSIVE if popup is not None
                else GtkLayerShell.KeyboardMode.NONE,
            )
            self.dismiss_surface.set_visible(popup is not None)

    def _update_notch_status(self):
        collapsed = (not self.closing and not self.revealer.get_reveal_child()
                     and not self.notification_banner.get_visible())
        active = tuple(key for key, enabled in self.notch_status_state.items() if collapsed and enabled)
        if active != self.notch_visible_status:
            for key in self.notch_visible_status:
                self.notch_status_row.remove(self.notch_status_icons[key])
            for key in active:
                icon = self.notch_status_icons[key]
                self.notch_status_row.pack_start(icon, False, False, 0)
                icon.show()
            for key, tile in self.status_tiles.items():
                tile.set_visible(key in active)
            self.notch_visible_status = active
            self.frame.queue_resize()
        if not active:
            self.set_side_popup(None)
        visible = bool(active) and self.open_side_popup is None
        self.notch_status_badge.set_visible(visible)
        self.refresh_side_input()

    def update_dnd(self, output):
        state = output.casefold()
        enabled = state == "true"
        text = {"true": "On", "false": "Off"}.get(state, "Unavailable")
        icon = "notifications-disabled" if enabled else "weather-clear-night"
        self.set_setting_state("dnd", text, icon, enabled=enabled)
        self.notch_status_state["dnd"] = enabled
        self._update_notch_status()


def main():
    standalone = sys.argv[1:] in (["--launcher"], ["--emoji"], ["--clipboard"])
    RUNTIME.mkdir(exist_ok=True)
    BOUNDS.unlink(missing_ok=True)
    display = Gdk.Display.get_default()
    provider = Gtk.CssProvider()
    provider.load_from_path(str(CONFIG / "island.css"))
    Gtk.StyleContext.add_provider_for_screen(
        display.get_default_screen(), provider, Gtk.STYLE_PROVIDER_PRIORITY_USER + 1
    )
    islands = {}
    vault = FileVault()
    tray_watcher = TrayWatcher() if not standalone else None
    lyrics_receiver = spotify_lyrics.start() if not standalone else None
    theme_animator = CssPaletteAnimator(provider, CONFIG / "island.css", display.get_default_screen())
    theme_switching = False
    active_theme = current_theme()

    def redraw_islands():
        for isl in islands.values():
            isl.window.queue_draw()
            if isl.media_wave_window.get_visible():
                isl.media_wave_window.queue_draw()

    def sync_external_theme():
        nonlocal active_theme
        if theme_switching:
            return
        new_theme = current_theme()
        if new_theme == active_theme:
            return
        previous_name = active_theme
        active_theme = new_theme
        spotify_lyrics.notify_theme_change()
        for isl in islands.values():
            isl.highlight_theme(new_theme)
            if isl.stack.get_visible_child_name() == "wallpapers" and isl.revealer.get_reveal_child():
                isl.load_wallpapers(new_theme)
        theme_animator.animate(
            THEMES[previous_name],
            THEMES[new_theme],
            on_frame=redraw_islands,
        )
        redraw_islands()

    def switch_theme(name, on_error=None):
        nonlocal theme_switching, active_theme
        if theme_switching:
            return
        previous_name = current_theme()
        if name == previous_name:
            return
        theme_switching = True
        for island in islands.values():
            island.highlight_theme(name)

        def finish_switching():
            nonlocal theme_switching
            theme_switching = False

        def on_applied():
            nonlocal active_theme
            active_theme = name
            spotify_lyrics.notify_theme_change()
            theme_animator.animate(
                THEMES[previous_name],
                THEMES[name],
                on_frame=redraw_islands,
                duration_ms=420,
            )
            for island in islands.values():
                if island.stack.get_visible_child_name() == "wallpapers" and island.revealer.get_reveal_child():
                    island.load_wallpapers(name)
            redraw_islands()
            finish_switching()
            return GLib.SOURCE_REMOVE

        def on_failed(error):
            for island in islands.values():
                island.highlight_theme(previous_name)
            finish_switching()
            if on_error is not None:
                on_error(error)
            return GLib.SOURCE_REMOVE

        def apply_worker():
            try:
                apply_theme(name)
            except Exception as error:
                GLib.idle_add(on_failed, error)
            else:
                GLib.idle_add(on_applied)

        Thread(target=apply_worker, daemon=True).start()

    def activate(selected):
        for island in islands.values():
            if island is not selected and island.revealer.get_reveal_child():
                island.toggle(None)

    fullscreen_origins = set()

    def sync_fullscreen(origins):
        nonlocal fullscreen_origins
        fullscreen_origins = origins
        for monitor, island in islands.items():
            geometry = monitor.get_geometry()
            island.set_fullscreen((geometry.x, geometry.y) in origins)

    def add_monitor(_display, monitor):
        islands[monitor] = Island(monitor, switch_theme, activate, vault)
        sync_fullscreen(fullscreen_origins)

    def remove_monitor(_display, monitor):
        islands.pop(monitor).window.destroy()

    def launcher_monitor():
        pointer = display.get_default_seat().get_pointer()
        _, x, y = pointer.get_position()
        return display.get_monitor_at_point(x, y) or display.get_primary_monitor() or display.get_monitor(0)

    bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    interface = Gio.DBusNodeInfo.new_for_xml(
        f'<node><interface name="{LAUNCHER_BUS}"><method name="Open"/><method name="OpenEmoji"/><method name="OpenClipboard"/></interface></node>'
    ).interfaces[0]

    method_pages = {"Open": "launcher", "OpenEmoji": "emoji", "OpenClipboard": "clipboard"}
    flag_pages = {"--launcher": "launcher", "--emoji": "emoji", "--clipboard": "clipboard"}

    def open_launcher(_bus, _sender, _path, _interface, method, _args, invocation):
        island = islands.get(launcher_monitor()) or next(iter(islands.values()))
        island.open_app_launcher(method_pages.get(method, "launcher"))
        invocation.return_value(GLib.Variant("()", ()))

    registration = bus.register_object(LAUNCHER_PATH, interface, open_launcher, None, None)
    owner = Gio.bus_own_name_on_connection(bus, LAUNCHER_BUS, Gio.BusNameOwnerFlags.NONE, None, None)
    if standalone:
        monitor = launcher_monitor()
        add_monitor(display, monitor)
        island = islands[monitor]
        island.open_app_launcher(flag_pages.get(sys.argv[1], "launcher"))
        island.revealer.connect("notify::reveal-child",
                                lambda widget, _: Gtk.main_quit() if not widget.get_reveal_child() else None)
    else:
        for index in range(display.get_n_monitors()):
            add_monitor(display, display.get_monitor(index))
        display.connect("monitor-added", add_monitor)
        display.connect("monitor-removed", remove_monitor)
    def transparency_changed(_monitor, file, other_file, _event):
        paths = (file.get_path(), other_file.get_path() if other_file else None)
        if str(ISLAND_TRANSPARENCY_STATE) in paths:
            for island in islands.values():
                island.update_glass()

    transparency_monitor = Gio.File.new_for_path(str(ISLAND_TRANSPARENCY_STATE.parent)).monitor_directory(
        Gio.FileMonitorFlags.WATCH_MOVES, None,
    )
    transparency_monitor.connect("changed", transparency_changed)
    fullscreen_watch = watch_fullscreen(sync_fullscreen) if not standalone else None

    active_css_path = str(CONFIG / "colors" / "active.css")

    def theme_file_changed(_monitor, file, other_file, _event):
        paths = (file.get_path(), other_file.get_path() if other_file else None)
        if active_css_path in paths:
            sync_external_theme()

    theme_monitor = Gio.File.new_for_path(str(CONFIG / "colors")).monitor_directory(
        Gio.FileMonitorFlags.WATCH_MOVES, None,
    )
    theme_monitor.connect("changed", theme_file_changed)
    GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, Gtk.main_quit)
    try:
        Gtk.main()
    finally:
        if fullscreen_watch is not None:
            fullscreen_watch.cancel()
        transparency_monitor.cancel()
        theme_monitor.cancel()
        if lyrics_receiver:
            lyrics_receiver.shutdown()
            lyrics_receiver.server_close()
        if tray_watcher is not None:
            tray_watcher.close()
        Gio.bus_unown_name(owner)
        bus.unregister_object(registration)
        BOUNDS.unlink(missing_ok=True)
        for island in tuple(islands.values()):
            island.window.destroy()


if __name__ == "__main__":
    main()
