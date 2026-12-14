"""Local OBS WebSocket recording control for the Island."""

from base64 import b64encode
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

import gi
gi.require_version("Soup", "3.0")
from gi.repository import Gio, GLib, Soup


OBS_CONFIG = Path(GLib.get_user_config_dir()) / "obs-studio/plugin_config/obs-websocket/config.json"


class ObsRecording:
    def __init__(self, changed):
        self.changed = changed
        self.session = Soup.Session(timeout=2)
        self.cancellable = Gio.Cancellable()
        self.connection = None
        self.connecting = False
        self.next_poll = 0
        self.pending = None
        self.toggle_queued = False
        self.ready = False
        self.active = False
        self.duration = 0
        self.password = ""
        self.problem = None

    def poll(self):
        now = monotonic()
        if now < self.next_poll:
            return
        self.next_poll = now + (1 if self.connection else 4)
        if self.ready and self.pending is None:
            self.request("GetRecordStatus")
        elif self.connection is None and not self.connecting:
            self.connect()

    def connect(self):
        try:
            config = json.loads(OBS_CONFIG.read_text())
            if not config.get("server_enabled"):
                self.problem = "Enable WebSocket Server in OBS Tools"
                self.changed()
                return
            port = int(config.get("server_port", 4455))
            self.password = config.get("server_password", "")
        except (OSError, ValueError, TypeError):
            return
        message = Soup.Message.new("GET", f"ws://127.0.0.1:{port}")
        if message is None:
            return
        self.connecting = True
        self.session.websocket_connect_async(message, None, None, GLib.PRIORITY_DEFAULT,
                                             self.cancellable, self.connected, None)

    def connected(self, session, result, _data):
        self.connecting = False
        try:
            self.connection = session.websocket_connect_finish(result)
        except GLib.Error:
            return
        self.connection.connect("message", self.receive)
        self.connection.connect("closed", self.disconnected)

    def disconnected(self, _connection):
        self.connection = None
        self.ready = self.active = False
        self.pending = None
        self.toggle_queued = False
        self.duration = 0
        if not self.cancellable.is_cancelled():
            self.changed()

    def send(self, opcode, data):
        self.connection.send_text(json.dumps({"op": opcode, "d": data}))

    def receive(self, _connection, kind, message):
        if kind != Soup.WebsocketDataType.TEXT:
            return
        try:
            packet = json.loads(message.get_data())
        except (ValueError, UnicodeError):
            return
        opcode, data = packet["op"], packet["d"]
        if opcode == 0:
            identify = {"rpcVersion": 1, "eventSubscriptions": 64}
            if auth := data.get("authentication"):
                secret = b64encode(sha256((self.password + auth["salt"]).encode()).digest())
                identify["authentication"] = b64encode(
                    sha256(secret + auth["challenge"].encode()).digest()
                ).decode()
            self.send(1, identify)
        elif opcode == 2:
            self.request("GetRecordStatus")
        elif opcode == 5 and data.get("eventType") == "RecordStateChanged":
            if self.pending is None:
                self.request("GetRecordStatus")
        elif opcode == 7 and data.get("requestId") == self.pending:
            request = self.pending
            self.pending = None
            response = data["requestStatus"]
            if response["result"]:
                if request == "GetRecordStatus":
                    values = data["responseData"]
                    self.ready = True
                    self.active = values["outputActive"]
                    self.duration = values["outputDuration"] // 1000
                    if self.toggle_queued:
                        self.toggle_queued = False
                        self.toggle()
                else:
                    self.problem = None
                    self.request("GetRecordStatus")
            elif request != "GetRecordStatus":
                self.problem = response.get("comment") or "OBS could not change recording state"
                self.request("GetRecordStatus")
            self.changed()

    def request(self, name):
        self.pending = name
        self.send(6, {"requestType": name, "requestId": name})

    def toggle(self):
        if not self.ready:
            return False
        if self.pending == "GetRecordStatus":
            self.toggle_queued = True
        elif self.pending is None:
            self.request("StopRecord" if self.active else "StartRecord")
            self.changed()
        return True

    def close(self):
        self.cancellable.cancel()
        if self.connection is not None:
            self.connection.close(1000, None)
