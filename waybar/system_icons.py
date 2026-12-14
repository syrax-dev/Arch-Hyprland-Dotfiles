"""Small outline icons for the Dynamic Island."""

from math import tau

import cairo
from gi.repository import Gdk, Gtk

# Paths use a 16×16 drawing area. Repeated endpoints close an outline.
PATHS = {
    "dynamic-island": (
        ((4.6, 4.8), (11.4, 4.8), (13.4, 5.5), (14.4, 7), (14.4, 9),
         (13.4, 10.5), (11.4, 11.2), (4.6, 11.2), (2.6, 10.5),
         (1.6, 9), (1.6, 7), (2.6, 5.5), (4.6, 4.8)),
        ((4.7, 8), (5.5, 8)), ((10.5, 8), (11.3, 8)),
    ),
    "sparkles": (
        ((6, 2.5), (7.5, 6.5), (11.5, 8), (7.5, 9.5), (6, 13.5),
         (4.5, 9.5), (0.5, 8), (4.5, 6.5), (6, 2.5)),
        ((12.8, 1.6), (12.8, 5.4)), ((10.9, 3.5), (14.7, 3.5)),
        ((12.8, 10.6), (12.8, 14.4)), ((10.9, 12.5), (14.7, 12.5)),
    ),
    "media-previous": (
        ((3.2, 4.2), (3.2, 11.8)),
        ((12.5, 4), (5.8, 8), (12.5, 12), (12.5, 4)),
    ),
    "media-next": (
        ((12.8, 4.2), (12.8, 11.8)),
        ((3.5, 4), (10.2, 8), (3.5, 12), (3.5, 4)),
    ),
    "media-pause": (
        ((3.9, 2.6), (6.6, 2.6), (6.6, 13.4), (3.9, 13.4), (3.9, 2.6)),
        ((9.4, 2.6), (12.1, 2.6), (12.1, 13.4), (9.4, 13.4), (9.4, 2.6)),
    ),
    "speaker-muted": (
        ((1.5, 6), (4, 6), (7.5, 3), (7.5, 13), (4, 10), (1.5, 10), (1.5, 6)),
        ((10, 6), (14.5, 10)), ((14.5, 6), (10, 10)),
    ),
    "mic-muted": (
        ((5.8, 4.1), (5.8, 6.8), (6.7, 8.4), (9.3, 8.4), (10.2, 6.8),
         (10.2, 4.1), (9.3, 2.5), (6.7, 2.5), (5.8, 4.1)),
        ((3.5, 7), (3.5, 8), (4.8, 10.3), (8, 11.4), (11.2, 10.3), (12.5, 8), (12.5, 7)),
        ((8, 11.4), (8, 13.8)), ((5.5, 13.8), (10.5, 13.8)),
        ((1.7, 2), (14.3, 14)),
    ),
    "wifi": (
        ((1.3, 5.8), (3.2, 4.4), (5.5, 3.5), (8, 3.2), (10.5, 3.5), (12.8, 4.4), (14.7, 5.8)),
        ((3.4, 8.2), (5.5, 6.9), (8, 6.5), (10.5, 6.9), (12.6, 8.2)),
        ((5.5, 10.6), (6.7, 9.9), (8, 9.7), (9.3, 9.9), (10.5, 10.6)),
    ),
    "bluetooth": (
        ((4.4, 4.5), (11.9, 11.1), (8, 14.5), (8, 1.5),
         (11.9, 4.9), (4.4, 11.5)),
    ),
    "coffee": (
        ((2.5, 6), (11.5, 6), (11.5, 9), (10.4, 11.7), (8.7, 12.8),
         (5.3, 12.8), (3.6, 11.7), (2.5, 9), (2.5, 6)),
        ((11.5, 7), (13.5, 7), (14.5, 8), (14.5, 9.4), (13.5, 10.4), (11.2, 10.4)),
        ((1.7, 14.7), (12.5, 14.7)),
        ((6, 4), (5.5, 2.9), (6.4, 1.7)),
        ((9, 4), (8.5, 2.9), (9.4, 1.7)),
    ),
    "gear": (
        ((6.6, 1.6), (9.4, 1.6), (9.7, 3.4), (11, 4.1), (12.8, 3.5),
         (14.1, 5.8), (12.7, 7), (12.7, 9), (14.1, 10.2), (12.8, 12.5), (11, 11.9),
         (9.7, 12.6), (9.4, 14.4), (6.6, 14.4), (6.3, 12.6), (5, 11.9), (3.2, 12.5),
         (1.9, 10.2), (3.3, 9), (3.3, 7), (1.9, 5.8), (3.2, 3.5), (5, 4.1),
         (6.3, 3.4), (6.6, 1.6)),
    ),
    "trash": (
        ((2.5, 4), (13.5, 4)),
        ((6, 4), (6, 2), (10, 2), (10, 4)),
        ((4, 4), (4.7, 13.7), (5.1, 14), (10.9, 14), (11.3, 13.7), (12, 4)),
        ((6.7, 6.5), (6.7, 11.2)),
        ((9.3, 6.5), (9.3, 11.2)),
    ),
    "bell": (
        ((2, 11.7), (3.4, 10.2), (3.8, 6.1), (4.5, 4.2), (6, 3), (8, 2.6),
         (10, 3), (11.5, 4.2), (12.2, 6.1), (12.6, 10.2), (14, 11.7), (2, 11.7)),
        ((8, 2.6), (8, 1.4)),
        ((6.4, 13.2), (7.2, 14.3), (8.8, 14.3), (9.6, 13.2)),
    ),
    "image": (
        ((3, 2), (13, 2), (14, 3), (14, 13), (13, 14), (3, 14), (2, 13), (2, 3), (3, 2)),
        ((2.5, 11.5), (6, 8), (8.2, 10.1), (11.3, 7.3), (13.9, 10)),
    ),
    "shuffle": (
        ((1.5, 12), (4, 12), (11, 4), (14, 4)),
        ((11.6, 1.7), (14, 4), (11.6, 6.3)),
        ((1.5, 4), (4, 4), (6.1, 6.4)),
        ((9, 9.7), (11, 12), (14, 12)),
        ((11.6, 9.7), (14, 12), (11.6, 14.3)),
    ),
    "repeat": (
        ((2.5, 7), (2.5, 5), (3.8, 3.8), (13.5, 3.8)),
        ((11.1, 1.4), (13.5, 3.8), (11.1, 6.2)),
        ((13.5, 9), (13.5, 11), (12.2, 12.2), (2.5, 12.2)),
        ((4.9, 9.8), (2.5, 12.2), (4.9, 14.6)),
    ),
    "music-circle": (
        ((8.4, 10.7), (8.4, 4.9), (11, 5.8)),
    ),
    "music": (
        ((5.5, 12), (5.5, 3.1), (14, 1.8), (14, 10)),
        ((5.5, 5.7), (14, 4.4)),
    ),
    "activity": (
        ((1, 8), (4.4, 8), (6, 2.6), (9.2, 13.4), (11, 8), (15, 8)),
    ),
    "settings": (
        ((2, 4), (6, 4)), ((9, 4), (14, 4)), ((6, 2.5), (6, 5.5)), ((9, 2.5), (9, 5.5)),
        ((2, 8), (8, 8)), ((11, 8), (14, 8)), ((8, 6.5), (8, 9.5)), ((11, 6.5), (11, 9.5)),
        ((2, 12), (5, 12)), ((8, 12), (14, 12)), ((5, 10.5), (5, 13.5)), ((8, 10.5), (8, 13.5)),
    ),
    "audio": (
        ((2, 10), (2, 7.5), (2.6, 4.8), (4.7, 2.8), (7, 2), (9, 2),
         (11.3, 2.8), (13.4, 4.8), (14, 7.5), (14, 10)),
        ((2, 8.5), (4, 8.5), (5, 9.5), (5, 12.5), (4, 13.4), (2, 13.4), (2, 8.5)),
        ((14, 8.5), (12, 8.5), (11, 9.5), (11, 12.5), (12, 13.4), (14, 13.4), (14, 8.5)),
    ),
    "calendar": (
        ((3, 3.5), (13, 3.5), (14, 4.5), (14, 13), (13, 14), (3, 14),
         (2, 13), (2, 4.5), (3, 3.5)),
        ((5, 2), (5, 5)), ((11, 2), (11, 5)), ((2, 7), (14, 7)),
    ),
    "cpu": (
        ((4, 4), (12, 4), (12, 12), (4, 12), (4, 4)),
        ((6, 6), (10, 6), (10, 10), (6, 10), (6, 6)),
        ((6, 2), (6, 4)), ((10, 2), (10, 4)), ((6, 12), (6, 14)), ((10, 12), (10, 14)),
        ((2, 6), (4, 6)), ((2, 10), (4, 10)), ((12, 6), (14, 6)), ((12, 10), (14, 10)),
    ),
    "memory": (
        ((2, 5.2), (2.7, 4.4), (13.3, 4.4), (14, 5.2), (14, 8.4),
         (13.3, 8.9), (14, 9.4), (14, 10.8), (13.3, 11.6), (2.7, 11.6),
         (2, 10.8), (2, 9.4), (2.7, 8.9), (2, 8.4), (2, 5.2)),
        ((3.6, 2.8), (3.6, 4.4)), ((6.5, 2.8), (6.5, 4.4)),
        ((9.5, 2.8), (9.5, 4.4)), ((12.4, 2.8), (12.4, 4.4)),
        ((3.6, 11.6), (3.6, 13.2)), ((6.5, 11.6), (6.5, 13.2)),
        ((9.5, 11.6), (9.5, 13.2)), ((12.4, 11.6), (12.4, 13.2)),
    ),
    "gpu": (
        ((2.3, 5.1), (3.4, 4), (14, 4), (15.1, 5.1), (15.1, 11),
         (14, 12), (3.4, 12), (2.3, 11), (2.3, 5.1)),
        ((0.8, 3.8), (2.3, 3.8), (2.3, 13.3)),
        ((5, 12), (5, 13.2), (9.5, 13.2), (9.5, 12)),
    ),
    "temperature": (
        ((6.3, 10), (6.3, 3.2), (7.1, 2), (8.9, 2), (9.7, 3.2), (9.7, 10)),
        ((8, 6), (8, 10.8)),
    ),
    "storage": (
        ((4, 1.3), (12, 1.3), (13.3, 2.6), (13.3, 13.4), (12, 14.7),
         (4, 14.7), (2.7, 13.4), (2.7, 2.6), (4, 1.3)),
        ((3, 8.6), (4.7, 8.6)), ((11.3, 8.6), (13, 8.6)),
    ),
    "power": (
        ((8, 1.8), (8, 7.5)),
    ),
}

PATHS["repeat-one"] = PATHS["repeat"] + (((7.3, 7), (8.3, 6.1), (8.3, 9.8)),)

CIRCLES = {
    "wifi": ((8, 13.1, 0.55),),
    "music-circle": ((7.1, 10.6, 1.3),),
    "gear": ((8, 8, 2.1),),
    "image": ((5.6, 5.4, 0.9),),
    "music": ((3.8, 12.2, 1.7), (12.3, 10.2, 1.7)),
    "gpu": ((5.8, 8, 1.9), (11.7, 8, 1.9), (5.8, 8, 0.22), (11.7, 8, 0.22)),
    "storage": ((8, 7.6, 3.1), (8, 7.6, 0.75), (5.1, 12.3, 0.18), (10.9, 12.3, 0.18)),
}
TEMPERATURE_ARC = (8, 12, 2.6, -0.85, 4.0)
POWER_ARC = (8, 8.8, 5.2, -1.05, 4.19)


def system_icon(kind, size=16):
    icon = Gtk.DrawingArea(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
    icon.set_size_request(size, size)
    icon.get_style_context().add_class("system-icon")
    icon.connect("draw", draw_icon, kind, size)
    return icon


class MusicDisc(Gtk.DrawingArea):
    def __init__(self, size=16):
        super().__init__(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.size = size
        self.set_size_request(size, size)
        self.angle = 0.0
        self.tick = None
        self.last_frame = None
        self.connect("draw", self.draw_disc)

    def set_playing(self, playing):
        if playing and self.tick is None:
            self.last_frame = None
            self.tick = self.add_tick_callback(self.advance)
        elif not playing and self.tick is not None:
            self.remove_tick_callback(self.tick)
            self.tick = None

    def advance(self, _widget, clock):
        frame = clock.get_frame_time()
        if self.last_frame is not None:
            elapsed = max(0, frame - self.last_frame)
            self.angle = (self.angle + elapsed * tau / 4_000_000) % tau
            self.queue_draw()
        self.last_frame = frame
        return True

    def draw_disc(self, widget, context):
        return draw_icon(widget, context, "music-circle", self.size, self.angle)


def notch_gradient(style, start, width):
    gradient = cairo.LinearGradient(start, 0, start + max(1, width), 0)
    for position, name in ((0, "mauve"), (1, "lavender")):
        found, color = style.lookup_color(name)
        if not found:
            return None
        gradient.add_color_stop_rgba(position, color.red, color.green, color.blue, color.alpha)
    return gradient


def draw_icon(widget, context, kind, size, angle=0):
    style = widget.get_style_context()
    Gdk.cairo_set_source_rgba(context, style.get_color(style.get_state()))
    context.scale(size / 16, size / 16)
    if kind == "music-circle":
        gradient = notch_gradient(style, 0.9, 14.2)
        if gradient is not None:
            context.set_source(gradient)
        context.arc(8, 8, 7.1, 0, 6.283185)
        context.fill()
        found, ink = style.lookup_color("island_surface")
        if found:
            Gdk.cairo_set_source_rgba(context, ink)
        else:
            context.set_source_rgb(0.08, 0.08, 0.15)
        context.translate(8, 8)
        context.rotate(angle)
        context.translate(-8, -8)
    if kind == "media-play":
        context.move_to(4.9, 2.35)
        context.curve_to(4.15, 1.9, 3.5, 2.3, 3.5, 3.15)
        context.line_to(3.5, 12.85)
        context.curve_to(3.5, 13.7, 4.15, 14.1, 4.9, 13.65)
        context.line_to(13.15, 8.9)
        context.curve_to(13.95, 8.44, 13.95, 7.56, 13.15, 7.1)
        context.close_path()
        context.fill()
        return False
    context.set_line_width(1.1 if kind.startswith("media-") else 1.4)
    context.set_line_cap(cairo.LINE_CAP_ROUND)
    context.set_line_join(cairo.LINE_JOIN_ROUND)
    if kind == "paintbrush":
        # Bristles with a notch, rounded ferrule, and short loop-shaped handle.
        context.move_to(3, 8.5)
        context.line_to(3, 3.2)
        context.curve_to(3, 1.1, 6.6, 1.1, 6.6, 3.2)
        context.line_to(6.6, 4)
        context.line_to(6.6, 3.2)
        context.curve_to(6.6, 2, 7.4, 1.6, 8.4, 1.6)
        context.line_to(11.4, 1.6)
        context.curve_to(12.6, 1.6, 13, 2.2, 13, 3.2)
        context.line_to(13, 7.2)
        context.new_sub_path()
        context.arc(12.2, 9.9, 1.4, -tau / 4, tau / 4)
        context.arc(3.8, 9.9, 1.4, tau / 4, 3 * tau / 4)
        context.close_path()
        context.move_to(6.6, 11.3)
        context.line_to(6.6, 13.1)
        context.arc_negative(8, 13.1, 1.4, tau / 2, 0)
        context.line_to(9.4, 11.3)
        context.stroke()
        return False
    for start, *points in PATHS[kind]:
        context.move_to(*start)
        for point in points:
            context.line_to(*point)
    for x, y, radius in CIRCLES.get(kind, ()):
        context.new_sub_path()
        context.arc(x, y, radius, 0, 6.283185)
        context.close_path()
    if kind == "temperature":
        context.new_sub_path()
        context.arc(*TEMPERATURE_ARC)
    elif kind == "power":
        context.new_sub_path()
        context.arc(*POWER_ARC)
    context.stroke()
    return False
