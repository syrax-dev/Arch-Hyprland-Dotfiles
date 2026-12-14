"""Session notification service for the Dynamic Island inbox."""

from html.parser import HTMLParser
import json
import os
from pathlib import Path
import signal
import tempfile
import time

from gi.repository import Gio, GLib, GLibUnix

BUS_NAME = "org.freedesktop.Notifications"
BUS_PATH = "/org/freedesktop/Notifications"
INBOX_INTERFACE = "io.github.DynamicIsland.Inbox"
HISTORY = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "waybar/inbox.json"
HISTORY_LIMIT = 100
INTERFACES = Gio.DBusNodeInfo.new_for_xml("""
<node>
  <interface name="org.freedesktop.Notifications">
    <method name="GetCapabilities"><arg type="as" direction="out"/></method>
    <method name="GetServerInformation">
      <arg type="s" direction="out"/><arg type="s" direction="out"/>
      <arg type="s" direction="out"/><arg type="s" direction="out"/>
    </method>
    <method name="Notify">
      <arg type="s" direction="in"/><arg type="u" direction="in"/>
      <arg type="s" direction="in"/><arg type="s" direction="in"/>
      <arg type="s" direction="in"/><arg type="as" direction="in"/>
      <arg type="a{sv}" direction="in"/><arg type="i" direction="in"/>
      <arg type="u" direction="out"/>
    </method>
    <method name="CloseNotification"><arg type="u" direction="in"/></method>
    <signal name="NotificationClosed"><arg type="u"/><arg type="u"/></signal>
    <signal name="ActionInvoked"><arg type="u"/><arg type="s"/></signal>
  </interface>
  <interface name="io.github.DynamicIsland.Inbox">
    <method name="GetState"><arg type="s" direction="out"/></method>
    <method name="ToggleDnd"/>
    <method name="Clear"/>
    <method name="MarkAllRead"/>
    <method name="Dismiss"><arg type="u" direction="in"/></method>
    <method name="Invoke"><arg type="u" direction="in"/><arg type="s" direction="in"/></method>
    <signal name="Changed"/>
  </interface>
</node>
""")


class PlainBody(HTMLParser):
    def __init__(self, text):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self.feed(text[:32000])
        self.close()

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, _attributes):
        if tag in {"br", "p"}:
            self.parts.append("\n")

    def handle_startendtag(self, tag, attributes):
        self.handle_starttag(tag, attributes)


class Inbox:
    def __init__(self, bus):
        self.bus = bus
        try:
            state = json.loads(HISTORY.read_text())
        except (OSError, ValueError):
            state = {}
        self.entries = {item["id"]: item for item in state.get("entries", [])}
        # New ownership invalidates action callbacks from the previous session.
        for item in self.entries.values():
            item["actions"] = []
        self.senders = {}
        self.dnd = state.get("dnd", False)
        self.next_id = max(self.entries, default=0) + 1
        for interface in INTERFACES.interfaces:
            bus.register_object(BUS_PATH, interface, self.call, None, None)

    def state(self):
        return {"dnd": self.dnd, "entries": list(reversed(self.entries.values()))}

    def changed(self):
        try:
            HISTORY.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="w", dir=HISTORY.parent, delete=False) as file:
                temporary = Path(file.name)
                try:
                    json.dump(self.state(), file)
                    file.close()
                    temporary.replace(HISTORY)
                finally:
                    temporary.unlink(missing_ok=True)
        except OSError as error:
            print(f"Could not save notification history: {error}", flush=True)
        self.bus.emit_signal(None, BUS_PATH, INBOX_INTERFACE, "Changed", None)

    def notify(self, sender, values):
        app, replaces, _icon, title, body, actions, hints, _timeout = values
        if replaces and self.senders.get(replaces) == sender:
            entry_id = replaces
        else:
            entry_id = self.next_id
            self.next_id = self.next_id % 0xFFFFFFFF + 1
        self.entries.pop(entry_id, None)
        body = "".join(PlainBody(body).parts).strip() if "<" in body else body[:32000]
        pairs = list(zip(actions[::2], actions[1::2]))[:12]
        self.entries[entry_id] = {
            "id": entry_id, "app": app[:120], "title": title[:500], "body": body,
            "time": int(time.time()), "actions": pairs, "resident": bool(hints.get("resident")),
            "read": False,
        }
        self.senders[entry_id] = sender
        if len(self.entries) > HISTORY_LIMIT:
            self.remove(next(iter(self.entries)), 2)
        self.changed()
        return entry_id

    def remove(self, entry_id, reason):
        if self.entries.pop(entry_id, None) is not None:
            self.senders.pop(entry_id, None)
            self.bus.emit_signal(None, BUS_PATH, BUS_NAME, "NotificationClosed",
                                 GLib.Variant("(uu)", (entry_id, reason)))

    def invoke(self, entry_id, action):
        item = self.entries.get(entry_id)
        if not item or action not in dict(item["actions"]):
            return
        self.bus.emit_signal(None, BUS_PATH, BUS_NAME, "ActionInvoked",
                             GLib.Variant("(us)", (entry_id, action)))
        if not item["resident"]:
            self.remove(entry_id, 2)
            self.changed()

    def call(self, _bus, sender, _path, interface, method, params, invocation):
        values = params.unpack()
        result = None
        if interface == BUS_NAME:
            if method == "Notify":
                result = GLib.Variant("(u)", (self.notify(sender, values),))
            elif method == "GetCapabilities":
                result = GLib.Variant("(as)", (["actions", "body", "persistence"],))
            elif method == "GetServerInformation":
                result = GLib.Variant("(ssss)", ("Dynamic Island", "Local", "1.0", "1.2"))
            elif method == "CloseNotification":
                self.remove(values[0], 3)
                self.changed()
        elif method == "GetState":
            result = GLib.Variant("(s)", (json.dumps(self.state()),))
        elif method == "ToggleDnd":
            self.dnd = not self.dnd
            self.changed()
        elif method == "Dismiss":
            self.remove(values[0], 2)
            self.changed()
        elif method == "MarkAllRead":
            for item in self.entries.values():
                item["read"] = True
            self.changed()
        elif method == "Clear":
            for entry_id in list(self.entries):
                self.remove(entry_id, 2)
            self.changed()
        elif method == "Invoke":
            self.invoke(*values)
        invocation.return_value(result)


def main():
    loop = GLib.MainLoop()
    inbox = None

    def register(bus, _name):
        nonlocal inbox
        inbox = Inbox(bus)

    def unavailable(_bus, _name):
        print(f"Could not claim {BUS_NAME}", flush=True)
        loop.quit()

    token = Gio.bus_own_name(Gio.BusType.SESSION, BUS_NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE,
                             register, None, unavailable)
    GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, loop.quit)
    loop.run()
    Gio.bus_unown_name(token)


if __name__ == "__main__":
    main()
