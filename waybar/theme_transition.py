"""Smooth GTK3 CSS palette transitions for theme switching."""

from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk


def _mix_hex(first, second, ratio):
    channels = (
        round(int(first[i:i + 2], 16) * (1.0 - ratio) + int(second[i:i + 2], 16) * ratio)
        for i in (0, 2, 4)
    )
    return "".join(f"{max(0, min(255, channel)):02x}" for channel in channels)


def _ease_out_cubic(t):
    return 1.0 - (1.0 - t) ** 3


class CssPaletteAnimator:
    """Smoothly interpolate @define-color tokens inside a GTK3 CSS provider."""

    def __init__(self, provider, css_path, screen=None, override_priority=Gtk.STYLE_PROVIDER_PRIORITY_USER + 2):
        self.provider = provider
        self.css_path = Path(css_path)
        self.override_provider = Gtk.CssProvider()
        target_screen = screen or Gdk.Screen.get_default()
        if target_screen is not None:
            Gtk.StyleContext.add_provider_for_screen(
                target_screen, self.override_provider, override_priority,
            )
        self.timer_id = 0
        self.current_palette = None
        self.start_palette = None
        self.target_palette = None
        self.start_us = 0
        self.duration_us = 420_000

    def animate(self, old_palette, new_palette, on_frame=None, duration_ms=420):
        """Interpolate from the current/old palette to new_palette over duration_ms."""
        if self.timer_id:
            GLib.source_remove(self.timer_id)
            self.timer_id = 0

        self.start_palette = dict(self.current_palette or old_palette)
        self.target_palette = dict(new_palette)
        self.current_palette = dict(self.start_palette)
        self.duration_us = max(120_000, int(duration_ms) * 1000)
        self.start_us = GLib.get_monotonic_time()

        def step():
            elapsed = max(0, GLib.get_monotonic_time() - self.start_us)
            raw = min(1.0, elapsed / self.duration_us)
            t = _ease_out_cubic(raw)
            if raw >= 1.0:
                self.timer_id = 0
                self.current_palette = dict(self.target_palette)
                self.provider.load_from_path(str(self.css_path))
                self.override_provider.load_from_data(b"")
                if on_frame is not None:
                    on_frame()
                return GLib.SOURCE_REMOVE

            interpolated = {
                role: _mix_hex(self.start_palette[role], self.target_palette[role], t)
                for role in self.target_palette
            }
            self.current_palette = interpolated
            header = "\n".join(
                f"@define-color {role} #{value};" for role, value in interpolated.items()
            )
            try:
                self.override_provider.load_from_data(header.encode("utf-8"))
            except GLib.Error:
                self.timer_id = 0
                self.provider.load_from_path(str(self.css_path))
                self.override_provider.load_from_data(b"")
                return GLib.SOURCE_REMOVE

            if on_frame is not None:
                on_frame()
            return GLib.SOURCE_CONTINUE

        self.timer_id = GLib.timeout_add(16, step)
