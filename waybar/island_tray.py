"""StatusNotifier tray host and its Island view."""

import gi
gi.require_version("DbusmenuGtk3", "0.4")
from gi.repository import DbusmenuGtk3, Gdk, GdkPixbuf, Gio, GLib, Gtk, Pango

WATCHER = "org.kde.StatusNotifierWatcher"
WATCHER_PATH = "/StatusNotifierWatcher"
ITEM = "org.kde.StatusNotifierItem"
PROPERTIES = "org.freedesktop.DBus.Properties"
BUS = "org.freedesktop.DBus"
WATCHER_XML = f"""<node><interface name="{WATCHER}">
  <method name="RegisterStatusNotifierItem"><arg type="s" direction="in"/></method>
  <method name="RegisterStatusNotifierHost"><arg type="s" direction="in"/></method>
  <property name="RegisteredStatusNotifierItems" type="as" access="read"/>
  <property name="IsStatusNotifierHostRegistered" type="b" access="read"/>
  <property name="ProtocolVersion" type="i" access="read"/>
  <signal name="StatusNotifierItemRegistered"><arg type="s"/></signal>
  <signal name="StatusNotifierItemUnregistered"><arg type="s"/></signal>
  <signal name="StatusNotifierHostRegistered"/>
</interface></node>"""


class TrayWatcher:
    def __init__(self):
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.items = {}
        self.interface = Gio.DBusNodeInfo.new_for_xml(WATCHER_XML)
        self.registration = self.bus.register_object(
            WATCHER_PATH, self.interface.interfaces[0], self.register, self.property, None,
        )
        self.owner = Gio.bus_own_name_on_connection(
            self.bus, WATCHER, Gio.BusNameOwnerFlags.NONE, self.acquired, None,
        )
        self.names = self.bus.signal_subscribe(
            BUS, BUS, "NameOwnerChanged", "/org/freedesktop/DBus", None,
            Gio.DBusSignalFlags.NONE, self.name_changed,
        )

    def acquired(self, *_args):
        self.signal("StatusNotifierHostRegistered")

    def signal(self, name, args=None):
        self.bus.emit_signal(None, WATCHER_PATH, WATCHER, name, args)

    def register(self, _bus, sender, _path, _interface, method, params, invocation):
        service, = params.unpack()
        if method == "RegisterStatusNotifierItem":
            if service.startswith("/"):
                key = sender + service
            elif Gio.dbus_is_name(service):
                key = service + "/StatusNotifierItem"
            else:
                invocation.return_dbus_error(f"{WATCHER}.InvalidService", "Invalid tray item")
                return
            if key not in self.items:
                self.items[key] = sender
                self.signal("StatusNotifierItemRegistered", GLib.Variant("(s)", (key,)))
        else:
            self.signal("StatusNotifierHostRegistered")
        invocation.return_value(None)

    def property(self, _bus, _sender, _path, _interface, name):
        if name == "RegisteredStatusNotifierItems":
            return GLib.Variant("as", list(self.items))
        if name == "IsStatusNotifierHostRegistered":
            return GLib.Variant("b", True)
        return GLib.Variant("i", 0)

    def name_changed(self, _bus, _sender, _path, _interface, _signal, params):
        name, old, new = params.unpack()
        if old and old != new:
            for key, sender in tuple(self.items.items()):
                if sender == name or key.partition("/")[0] == name:
                    del self.items[key]
                    self.signal("StatusNotifierItemUnregistered", GLib.Variant("(s)", (key,)))

    def close(self):
        self.bus.signal_unsubscribe(self.names)
        Gio.bus_unown_name(self.owner)
        self.bus.unregister_object(self.registration)


class TrayView(Gtk.Box):
    def __init__(self, back):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self.get_style_context().add_class("control-core")
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.pending = Gio.Cancellable()
        self.revision = 0
        toolbar = Gtk.Box()
        toolbar.get_style_context().add_class("auxiliary-toolbar")
        button = Gtk.Button(label="‹ Back")
        button.connect("clicked", lambda _: back())
        toolbar.pack_start(button, False, False, 0)
        self.pack_start(toolbar, False, False, 0)
        self.icons = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.pack_start(self.icons, False, False, 0)
        self.empty = Gtk.Label(label="No tray icons")
        self.empty.get_style_context().add_class("control-hint")
        self.empty.set_no_show_all(True)
        self.pack_start(self.empty, False, False, 0)
        self.connect("map", self.refresh)
        self.subscriptions = [
            self.bus.signal_subscribe(WATCHER, WATCHER, None, WATCHER_PATH, None,
                                      Gio.DBusSignalFlags.NONE, self.refresh),
            self.bus.signal_subscribe(None, ITEM, None, None, None,
                                      Gio.DBusSignalFlags.NONE, self.refresh),
            self.bus.signal_subscribe(None, PROPERTIES, "PropertiesChanged", None, ITEM,
                                      Gio.DBusSignalFlags.NONE, self.refresh),
        ]
        self.connect("destroy", self.destroy_view)

    def destroy_view(self, _view):
        self.pending.cancel()
        for ident in self.subscriptions:
            self.bus.signal_unsubscribe(ident)

    def call(self, service, path, interface, method, params, ready=None):
        def received(bus, result, _data):
            try:
                reply = bus.call_finish(result).unpack()
            except GLib.Error:
                reply = ()
            if ready and not self.pending.is_cancelled():
                ready(reply)
        self.bus.call(service, path, interface, method, params, None,
                      Gio.DBusCallFlags.NO_AUTO_START, 1200, self.pending, received, None)

    def refresh(self, *_args):
        if not self.get_mapped():
            return
        self.revision += 1
        revision = self.revision

        def registered(reply):
            if revision != self.revision:
                return
            items = list(dict.fromkeys(reply[0])) if reply else []
            if not items:
                install([])
                return
            properties = {}

            def received(key, response):
                properties[key] = response[0] if response else {}
                if len(properties) == len(items):
                    install([(key, properties[key]) for key in items])

            for key in items:
                service, sep, path = key.partition("/")
                if Gio.dbus_is_name(service):
                    self.call(service, sep + path if sep else "/StatusNotifierItem",
                              PROPERTIES, "GetAll", GLib.Variant("(s)", (ITEM,)),
                              lambda result, selected=key: received(selected, result))
                else:
                    received(key, ())

        def install(entries):
            if revision != self.revision:
                return
            for child in self.icons.get_children():
                child.destroy()
            for key, properties in entries:
                if properties and properties.get("Status") != "Passive":
                    self.icons.pack_start(self.item_row(key, properties), False, False, 0)
            self.icons.show_all()
            self.empty.set_visible(not self.icons.get_children())

        self.call(WATCHER, WATCHER_PATH, PROPERTIES, "Get",
                  GLib.Variant("(ss)", (WATCHER, "RegisteredStatusNotifierItems")), registered)

    def item_row(self, key, properties):
        name = properties.get("Title") or properties.get("Id") or key.partition("/")[0]
        button = Gtk.Button(width_request=39, height_request=39, tooltip_text=name)
        button.get_accessible().set_name(name)
        button.get_style_context().add_class("control-quick-action")
        button.add(self.item_icon(properties))
        bus_name, sep, path = key.partition("/")
        object_path = sep + path if sep else "/StatusNotifierItem"
        menu_path = properties.get("Menu")
        menu = DbusmenuGtk3.Menu.new(bus_name, menu_path) if menu_path and menu_path != "/" else None
        if menu is not None:
            menu.attach_to_widget(button, None)
            button.connect("destroy", lambda _: menu.destroy())

        def activate(widget, action, event=None):
            if menu is not None and (action == "ContextMenu" or properties.get("ItemIsMenu")):
                menu.popup_at_widget(widget, Gdk.Gravity.SOUTH_WEST, Gdk.Gravity.NORTH_WEST, event)
            else:
                self.call(bus_name, object_path, ITEM, action, GLib.Variant("(ii)", (0, 0)))

        def context(widget, event):
            if event.button == Gdk.BUTTON_SECONDARY:
                activate(widget, "ContextMenu", event)
                return True
            return False

        button.connect("clicked", lambda widget: activate(widget, "Activate"))
        button.connect("button-press-event", context)

        row = Gtk.Box(spacing=8)
        row.get_style_context().add_class("tray-item-row")
        row.pack_start(button, False, False, 0)
        row.set_center_widget(Gtk.Label(label=name, ellipsize=Pango.EllipsizeMode.END))
        stop = Gtk.Button(label="Stop")
        stop.get_accessible().set_name(f"Stop {name}")
        stop.set_tooltip_text("This app has no tray quit action")
        stop.set_sensitive(False)
        row.pack_end(stop, False, False, 0)
        if menu is not None:
            client = menu.get_client()

            def update_stop(*_args):
                quit_item = self.find_quit_item(client.get_root())
                stop.set_sensitive(quit_item is not None)
                stop.set_tooltip_text(f"Quit {name}" if quit_item else "This app has no tray quit action")

            def quit_app(_button):
                item = self.find_quit_item(client.get_root())
                if item is not None:
                    item.handle_event("clicked", GLib.Variant("i", 0), Gtk.get_current_event_time())

            stop.connect("clicked", quit_app)
            client.connect("layout-updated", update_stop)
            client.connect("root-changed", update_stop)
            update_stop()
        return row

    @staticmethod
    def find_quit_item(root):
        if root is None:
            return None
        pending = list(root.get_children())
        while pending:
            item = pending.pop(0)
            label = (item.property_get("label") or "").replace("_", "").replace("&", "").casefold()
            if label.split()[:1] in (["quit"], ["exit"]):
                flags = (item.property_get_variant(name) for name in ("visible", "enabled"))
                if all(flag is None or flag.get_boolean() for flag in flags):
                    return item
            pending.extend(item.get_children())
        return None

    def item_icon(self, properties):
        prefix = "AttentionIcon" if properties.get("Status") == "NeedsAttention" else "Icon"
        name = properties.get(prefix + "Name") or properties.get("IconName")
        if name and Gtk.IconTheme.get_default().has_icon(name):
            icon = Gtk.Image.new_from_icon_name(name, Gtk.IconSize.BUTTON)
            icon.set_pixel_size(21)
            return icon
        pixmaps = properties.get(prefix + "Pixmap") or properties.get("IconPixmap") or []
        for width, height, raw in sorted(pixmaps, key=lambda p: abs(p[0] - 24)):
            if not (0 < width <= 512 and 0 < height <= 512 and len(raw) == width * height * 4):
                continue
            argb = bytes(raw)
            rgba = bytearray(len(argb))
            rgba[0::4], rgba[1::4], rgba[2::4], rgba[3::4] = argb[1::4], argb[2::4], argb[3::4], argb[0::4]
            image = GdkPixbuf.Pixbuf.new_from_bytes(GLib.Bytes.new(bytes(rgba)),
                                                    GdkPixbuf.Colorspace.RGB, True, 8,
                                                    width, height, width * 4)
            return Gtk.Image.new_from_pixbuf(image.scale_simple(21, 21, GdkPixbuf.InterpType.BILINEAR))
        return Gtk.Image.new_from_icon_name(name or "application-x-executable-symbolic", Gtk.IconSize.BUTTON)
