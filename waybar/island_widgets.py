"""Clock-page utilities and the microphone activity check."""

from math import ceil, pi, trunc
from time import monotonic

import cairo
from gi.repository import Gdk, GLib, Gtk


class TimeRuler(Gtk.EventBox):
    TICK_SPACING = 9

    def __init__(self, change):
        super().__init__(visible_window=False, above_child=True,
                         halign=Gtk.Align.FILL, can_focus=True)
        self.change = change
        self.value = self.maximum = 0
        self.scroll_delta = 0
        self.position = 0.0
        self.animation = 0
        self.get_style_context().add_class("timer-wheel")
        self.scale = Gtk.DrawingArea(width_request=134, height_request=146)
        self.scale.set_has_window(False)
        self.scale.connect("draw", self.draw_ticks)
        self.add(self.scale)
        self.add_events(Gdk.EventMask.SCROLL_MASK | Gdk.EventMask.SMOOTH_SCROLL_MASK |
                        Gdk.EventMask.BUTTON_PRESS_MASK | Gdk.EventMask.BUTTON_RELEASE_MASK |
                        Gdk.EventMask.POINTER_MOTION_MASK)
        self.connect("scroll-event", self.scroll)
        self.connect("key-press-event", self.key_press)
        self.drag = Gtk.GestureDrag.new(self)
        self.drag.set_button(Gdk.BUTTON_PRIMARY)
        self.drag.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        self.drag.connect("drag-begin", self.begin_drag)
        self.drag.connect("drag-update", self.drag_ticks)
        self.drag.connect("drag-end", self.finish_drag)

    def display(self, value, maximum, immediate=False):
        if self.animation:
            self.remove_tick_callback(self.animation)
            self.animation = 0
        if immediate or not self.get_mapped() or value == self.position:
            self.position = float(value)
        else:
            start = self.position
            started = monotonic()

            def advance(_widget, _clock):
                progress = min(1.0, (monotonic() - started) / 0.15)
                self.position = start + (value - start) * (1 - (1 - progress) ** 3)
                self.scale.queue_draw()
                if progress == 1.0:
                    self.animation = 0
                    return GLib.SOURCE_REMOVE
                return GLib.SOURCE_CONTINUE

            self.animation = self.add_tick_callback(advance)
        self.value, self.maximum = value, maximum
        self.get_accessible().set_name(f"{'Hours' if maximum == 23 else 'Minutes'}, {value}")
        self.scale.queue_draw()

    def draw_ticks(self, widget, context):
        style = widget.get_style_context()
        _, accent = style.lookup_color("mauve")
        _, foreground = style.lookup_color("text")
        center = widget.get_allocated_height() / 2
        context.translate((widget.get_allocated_width() - 134) / 2, 0)
        reach = int(center // self.TICK_SPACING)
        context.select_font_face("sans-serif")
        context.set_font_size(10)
        context.set_line_width(2)
        context.set_line_cap(cairo.LINE_CAP_ROUND)
        base = int(self.position)
        for value in range(base - reach, base + reach + 2):
            offset = value - self.position
            if not 0 <= value <= self.maximum:
                continue
            y = center + offset * self.TICK_SPACING
            fade = max(0.12, 1 - (abs(offset) / (reach + 0.5)) ** 2)
            color = accent if offset <= 0 else foreground
            context.set_source_rgba(color.red, color.green, color.blue,
                                    fade * (1 if offset <= 0 else 0.34))
            major = value % 5 == 0
            context.move_to(77 if major or value == self.value else 67, y)
            context.line_to(52, y)
            context.stroke()
            if major:
                label = str(value)
                context.move_to(43 - context.text_extents(label).width, y + 3)
                context.show_text(label)
        Gdk.cairo_set_source_rgba(context, accent)
        context.move_to(83, center)
        context.line_to(90, center - 4)
        context.line_to(90, center + 4)
        context.close_path()
        context.fill()
        context.set_font_size(16)
        context.move_to(99, center + 5)
        context.show_text(f"{self.value:02d}")
        return False

    def step(self, delta):
        value = max(0, min(self.maximum, self.value + delta))
        if value != self.value:
            self.change(value)

    def scroll(self, _widget, event):
        if event.direction == Gdk.ScrollDirection.SMOOTH:
            if event.is_scroll_stop_event():
                self.scroll_delta = 0
                return True
            _, _, dy = event.get_scroll_deltas()
            self.scroll_delta += dy
            steps = trunc(self.scroll_delta)
            self.scroll_delta -= steps
        elif event.direction in (Gdk.ScrollDirection.UP, Gdk.ScrollDirection.DOWN):
            steps = 1 if event.direction == Gdk.ScrollDirection.DOWN else -1
        else:
            return False
        self.step(steps)
        return True

    def key_press(self, _widget, event):
        step = {Gdk.KEY_Up: -1, Gdk.KEY_Down: 1}.get(event.keyval)
        if step is None:
            return False
        self.step(step)
        return True

    def begin_drag(self, _gesture, _x, y):
        self.grab_focus()
        self.drag_origin_y = y
        self.drag_origin_value = self.value
        self.dragging = False

    def drag_ticks(self, gesture, _dx, dy):
        if not self.dragging and abs(dy) >= 5:
            self.dragging = gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        if self.dragging:
            target = self.drag_origin_value - round(dy / self.TICK_SPACING)
            self.step(target - self.value)

    def finish_drag(self, _gesture, dx, dy):
        if not self.dragging and max(abs(dx), abs(dy)) < 5:
            self.step(round((self.drag_origin_y - self.scale.get_allocated_height() / 2)
                            / self.TICK_SPACING))


class Countdown(Gtk.Box):
    RING_TRANSITION_SECONDS = 0.7

    def __init__(self, notify, on_readout, notch_ring):
        super().__init__(orientation=Gtk.Orientation.VERTICAL)
        self.notify = notify
        self.on_readout = on_readout
        self.running_readout = None
        self.notch_ring = notch_ring
        notch_ring.connect("draw", self.draw_ring, 2.2)
        self.deadline = None
        self.remaining = None
        self.tick_id = 0
        self.values = {"hours": 0, "minutes": 5}
        self.fields = {}
        self.picking = None
        self.fraction = self.ring_target = 0.0
        self.ring_animation = 0

        face = Gtk.Box(spacing=28, margin_end=16, halign=Gtk.Align.CENTER)
        ring = Gtk.Overlay(valign=Gtk.Align.CENTER)
        self.arc = Gtk.DrawingArea(width_request=84, height_request=84)
        self.arc.connect("draw", self.draw_ring)
        ring.add(self.arc)
        self.display = Gtk.Label(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
        self.display.get_style_context().add_class("timer-readout")
        ring.add_overlay(self.display)
        face.pack_start(ring, False, False, 0)

        controls = Gtk.Grid(column_spacing=6, row_spacing=6, column_homogeneous=True,
                            valign=Gtk.Align.CENTER)
        for col, unit in enumerate(self.values):
            field = Gtk.Button()
            field.set_size_request(76, -1)
            field.get_accessible().set_name(f"Choose {unit}")
            field.connect("clicked", lambda _, name=unit: self.open_picker(name))
            controls.attach(field, col, 0, 1, 1)
            self.fields[unit] = field
        self.start = Gtk.Button(label="Start")
        self.start.get_style_context().add_class("timer-start")
        self.start.get_style_context().add_class("timer-action")
        self.start.connect("clicked", self.toggle)
        reset = Gtk.Button(label="Reset")
        reset.get_style_context().add_class("timer-action")
        reset.connect("clicked", self.reset)
        controls.attach(self.start, 0, 1, 1, 1)
        controls.attach(reset, 1, 1, 1, 1)
        face.pack_start(controls, False, False, 0)
        self.pack_start(face, False, False, 0)

        self.picker = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN,
                                  transition_duration=150)
        picker_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4,
                                 margin_top=7, halign=Gtk.Align.FILL)
        self.wheel = TimeRuler(self.select_value)
        picker_content.pack_start(self.wheel, False, False, 0)
        done = Gtk.Button(label="Done", halign=Gtk.Align.CENTER)
        done.connect("clicked", lambda _: self.close_picker())
        picker_content.pack_start(done, False, False, 0)
        self.picker.add(picker_content)
        self.pack_start(self.picker, False, False, 0)
        self.connect("destroy", self.stop_animations)
        self.update()

    def draw_ring(self, widget, context, stroke=3):
        style = widget.get_style_context()
        x, y = widget.get_allocated_width() / 2, widget.get_allocated_height() / 2
        radius = min(x, y) - stroke
        context.set_line_width(stroke)
        context.set_line_cap(cairo.LINE_CAP_ROUND)
        _, track = style.lookup_color("island_track")
        Gdk.cairo_set_source_rgba(context, track)
        context.arc(x, y, radius, 0, 2 * pi)
        context.stroke()
        if self.fraction > 0:
            _, accent = style.lookup_color("mauve")
            Gdk.cairo_set_source_rgba(context, accent)
            top = -pi / 2
            context.arc_negative(x, y, radius, top, top - 2 * pi * self.fraction)
            context.stroke()
        return False

    def redraw_ring(self):
        self.arc.queue_draw()
        if self.notch_ring.get_visible():
            self.notch_ring.queue_draw()

    def stop_ring_animation(self):
        if self.ring_animation:
            GLib.source_remove(self.ring_animation)
            self.ring_animation = 0

    def stop_animations(self, _widget):
        self.stop_tick()
        self.stop_ring_animation()

    def animate_ring(self, target):
        if target == self.ring_target:
            return
        self.stop_ring_animation()
        self.ring_target = target
        if not self.get_settings().get_property("gtk-enable-animations"):
            self.fraction = target
            self.redraw_ring()
            return
        start = self.fraction
        started = monotonic()

        def advance():
            progress = min(1, (monotonic() - started) / self.RING_TRANSITION_SECONDS)
            blend = 4 * progress ** 3 if progress < 0.5 else 1 - (-2 * progress + 2) ** 3 / 2
            self.fraction = start + (target - start) * blend
            self.redraw_ring()
            if progress >= 1:
                self.ring_animation = 0
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE

        self.ring_animation = GLib.timeout_add(16, advance)

    def open_picker(self, unit):
        if unit == self.picking:
            self.close_picker()
            return
        self.picking = unit
        self.wheel.scroll_delta = 0
        self.wheel.display(self.values[unit], 23 if unit == "hours" else 59, immediate=True)
        self.wheel.grab_focus()
        self.picker.set_reveal_child(True)

    def close_picker(self):
        self.picking = None
        self.picker.set_reveal_child(False)

    def select_value(self, value):
        if self.picking:
            self.values[self.picking] = value
            self.wheel.display(value, self.wheel.maximum)
            self.reset(None)

    def stop_tick(self):
        if self.tick_id:
            GLib.source_remove(self.tick_id)
            self.tick_id = 0

    def reset(self, _widget):
        self.stop_tick()
        self.deadline = self.remaining = None
        self.update()

    def toggle(self, _button):
        self.close_picker()
        if self.deadline is not None:
            self.remaining = max(0, self.deadline - monotonic())
            self.deadline = None
            self.stop_tick()
        elif self.remaining:
            self.begin_countdown(self.remaining)
        elif self.duration():
            self.remaining = None
            self.begin_countdown(self.duration())
        self.update()

    def begin_countdown(self, duration):
        self.deadline = monotonic() + duration
        self.tick_id = GLib.timeout_add(100, self.tick)

    def duration(self):
        return 3600 * self.values["hours"] + 60 * self.values["minutes"]

    def tick(self):
        if self.deadline <= monotonic():
            self.deadline = None
            self.remaining = 0
            self.tick_id = 0
            self.update()
            self.notify()
            return GLib.SOURCE_REMOVE
        self.update()
        return GLib.SOURCE_CONTINUE

    def update(self):
        running = self.deadline is not None
        seconds = (max(0, ceil(self.deadline - monotonic())) if running else
                   self.duration() if self.remaining is None else ceil(self.remaining))
        duration = self.duration()
        self.animate_ring(seconds / duration if duration and (running or self.remaining) else 0)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        text = f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes:02d}:{seconds:02d}"
        if self.display.get_text() != text:
            self.display.set_text(text)
        readout = text if running else None
        if self.running_readout != readout:
            self.running_readout = readout
            self.on_readout(readout)
        self.start.set_label("Pause" if running else "Resume" if self.remaining else "Start")
        for unit, field in self.fields.items():
            field.set_label(f"{self.values[unit]:02d} {'hr' if unit == 'hours' else 'min'}")
            field.set_sensitive(not running)


def microphone_in_use(sources, streams):
    inputs = {
        str(source["index"]) for source in sources
        if not source["name"].endswith(".monitor")
        and source.get("monitor_source") in (None, "", "n/a", 4294967295, "4294967295")
        and source.get("state") == "RUNNING"
    }
    for stream in streams:
        properties = stream.get("properties", {})
        application = properties.get("application.id", "") + properties.get("application.name", "")
        if (str(stream.get("source")) in inputs and not stream.get("corked")
                and "easyeffects" not in application.casefold()):
            return True
    return False
