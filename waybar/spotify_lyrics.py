"""Exchange timed lyrics and desktop colors with the local Spotify extension."""
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import re
from threading import Condition, Lock, Thread

from desktop_themes import THEMES, current_theme

PORT = 41739
TRACK_ID = re.compile(r"[A-Za-z0-9]{22}")
ORIGINS = {"https://xpui.app.spotify.com", "https://open.spotify.com",
           "https://spotify.localhost", "https://xpui.spotify.com"}
cache = OrderedDict()
cache_lock = Lock()
theme_condition = Condition()
theme_revision = 0


def notify_theme_change():
    """Wake long-polling Spotify clients immediately after a theme update."""
    global theme_revision
    with theme_condition:
        theme_revision += 1
        theme_condition.notify_all()


def lookup(track):
    if not track or track.player.split(".", 1)[0] != "spotify":
        return ()
    ident = track.ident.rsplit("/", 1)[-1].removeprefix("spotify:track:")
    with cache_lock:
        return cache.get(ident, ())


def theme_css():
    palette = THEMES[current_theme()]
    roles = {
        "text": "text", "subtext": "sub", "main": "base",
        "sidebar": "mantle", "player": "crust", "shadow": "crust",
        "card": "surface1", "main-elevated": "surface1",
        "highlight": "surface1", "highlight-elevated": "surface1",
        "tab-active": "surface1", "selected-row": "lavender",
        "button": "mauve", "button-active": "lavender", "button-disabled": "surface1",
        "notification": "blue", "notification-error": "red", "misc": "sub",
        # The installed Marketplace theme uses these Catppuccin aliases.
        "base": "base", "mantle": "mantle", "crust": "crust",
        "surface0": "surface1", "surface1": "surface1", "surface2": "sub",
        "overlay0": "sub", "overlay1": "sub", "overlay2": "lavender",
        "mauve": "mauve", "lavender": "lavender", "blue": "blue",
        "green": "green", "red": "red", "peach": "peach", "teal": "teal", "pink": "pink",
    }
    lines = [":root:root {"]
    for name, role in roles.items():
        value = palette[role]
        rgb = ",".join(str(int(value[i:i + 2], 16)) for i in (0, 2, 4))
        lines.extend((f"  --spice-{name}: #{value} !important;",
                      f"  --spice-rgb-{name}: {rgb} !important;"))
    lines.append("}")
    return "\n".join(lines).encode()


class Receiver(BaseHTTPRequestHandler):
    def log_message(self, *_args):
        pass

    def response(self, status, content=None, revision=None):
        self.send_response(status)
        origin = self.headers.get("Origin")
        if origin in ORIGINS:
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Access-Control-Expose-Headers", "X-Theme-Revision")
            self.send_header("Access-Control-Allow-Private-Network", "true")
        if revision is not None:
            self.send_header("X-Theme-Revision", str(revision))
        if content is not None:
            self.send_header("Content-Type", "text/css; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        if content is not None:
            self.wfile.write(content)

    def allowed(self, *paths):
        route = self.path.partition("?")[0]
        return route in paths and self.headers.get("Origin") in ORIGINS

    def do_OPTIONS(self):
        self.response(204 if self.allowed("/lyrics", "/theme.css") else 403)

    def do_GET(self):
        if self.allowed("/theme.css"):
            query = self.path.partition("?")[2]
            since = None
            for part in query.split("&"):
                if part.startswith("since="):
                    since = part.split("=", 1)[1]
                    break
            with theme_condition:
                if since is not None and since == str(theme_revision):
                    theme_condition.wait(timeout=1.4)
                rev = theme_revision
                if since is not None and since == str(rev):
                    self.response(204, revision=rev)
                    return
            self.response(200, theme_css(), revision=rev)
        else:
            self.response(403)

    def do_POST(self):
        if not self.allowed("/lyrics"):
            self.response(403)
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 131072:
                raise ValueError
            data = json.loads(self.rfile.read(length))
            ident = data["id"]
            if not TRACK_ID.fullmatch(ident):
                raise ValueError
            lines = {}
            for stamp, line in data["lines"]:
                if type(stamp) is not int or not 0 <= stamp <= 3600000 or not isinstance(line, str):
                    raise ValueError
                lines[stamp / 1000] = line[:500].strip()
        except (ValueError, TypeError, KeyError, OSError):
            self.response(400)
            return
        if any(lines.values()):
            with cache_lock:
                if not cache:
                    print(f"Spotify lyrics receiver connected ({len(lines)} timed lines)", flush=True)
                cache[ident] = tuple(sorted(lines.items()))
                if len(cache) > 32:
                    cache.popitem(last=False)
        self.response(204)


class Server(ThreadingHTTPServer):
    def get_request(self):
        connection, address = super().get_request()
        connection.settimeout(2)
        return connection, address


def start():
    try:
        server = Server(("127.0.0.1", PORT), Receiver)
    except OSError as error:
        print(f"Spotify lyrics receiver: {error}", flush=True)
        return None
    Thread(target=server.serve_forever, daemon=True).start()
    return server
