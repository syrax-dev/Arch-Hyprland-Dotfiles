"""Track metadata and album artwork for the island's media panel."""

from bisect import bisect_right
from collections import OrderedDict
from dataclasses import dataclass
import json
import re
from time import monotonic

from gi.repository import Gio, GLib, GdkPixbuf

import spotify_lyrics

FIELD = "\x1f"
RECORD = "\x1e"
FIELDS = ("playerInstance", "status", "position", "mpris:length", "mpris:artUrl",
          "mpris:trackid", "title", "artist", "shuffle", "loop", "album")
PLAYER_FORMAT = FIELD.join("{{" + value + "}}" for value in FIELDS) + RECORD
ARTWORK_SIZE = 174


def seconds(value):
    try:
        return max(0, int(value) / 1_000_000)
    except ValueError:
        return 0


def duration_text(value):
    whole = int(value)
    minutes, secs = divmod(whole, 60)
    hours, mins = divmod(minutes, 60)
    return f"{hours}:{mins:02}:{secs:02}" if hours else f"{mins}:{secs:02}"


BROWSER_NAMES = {
    "brave": "Brave",
    "chrome": "Chrome",
    "chromium": "Chromium",
    "edge": "Edge",
    "firefox": "Firefox",
    "google-chrome": "Chrome",
    "librewolf": "LibreWolf",
    "microsoft-edge": "Edge",
    "opera": "Opera",
    "vivaldi": "Vivaldi",
    "waterfox": "Waterfox",
    "zen": "Zen",
    "zen-browser": "Zen",
}


def media_source(player):
    app = player.split(".instance", 1)[0].casefold()
    if app in {"spotify", "spotifyd"}:
        return 0, "Spotify", "spotify-client"
    if app in BROWSER_NAMES:
        return 1, BROWSER_NAMES[app], "web-browser-symbolic"
    return 2, app.replace("-", " ").capitalize(), "multimedia-player-symbolic"


@dataclass(frozen=True)
class Track:
    player: str
    status: str
    position: float
    duration: float
    artwork: str
    ident: str
    title: str
    artist: str
    shuffle: str
    loop: str
    album: str = ""

    @property
    def key(self):
        return self.player, self.ident, self.title, self.artist


def available_tracks(output):
    tracks = []
    for record in output.split(RECORD):
        fields = record.strip("\n").split(FIELD)
        if (len(fields) != len(FIELDS) or not fields[0]
                or fields[1] not in {"Playing", "Paused"}):
            continue
        fields[2] = seconds(fields[2])
        fields[3] = seconds(fields[3])
        fields[6] = fields[6] or fields[0].split(".", 1)[0]
        tracks.append(Track(*fields))
    return sorted(tracks, key=lambda track: (*media_source(track.player)[:2], track.player))


LRC_TIMESTAMP = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
LRC_OFFSET = re.compile(r"^\[offset:([+-]?\d+)\]$", re.IGNORECASE | re.MULTILINE)


def synced_lines(record):
    lrc = record.get("syncedLyrics") if isinstance(record, dict) else None
    if not isinstance(lrc, str):
        return ()
    offset_tag = LRC_OFFSET.search(lrc)
    offset = int(offset_tag[1]) / 1000 if offset_tag else 0
    lines = {}
    for row in lrc.splitlines():
        end = 0
        timestamps = []
        while stamp := LRC_TIMESTAMP.match(row, end):
            minutes, secs, fraction = stamp.groups()
            seconds = int(minutes) * 60 + int(secs) + float("0." + (fraction or "0"))
            timestamps.append(max(0, seconds - offset))
            end = stamp.end()
        for timestamp in timestamps:
            lines[timestamp] = row[end:].strip()
    return tuple(sorted(lines.items())) if any(lines.values()) else ()


def soundtrack_title(title):
    return re.sub(r"\s*\(from\s+[^)]+\)\s*$", "", title, flags=re.IGNORECASE).strip()


def matching_synced_lines(records, track_key):
    title, artist, album, duration = track_key

    def normalize(value):
        return " ".join(str(value or "").casefold().split())

    def credits(value):
        return {name for part in str(value or "").split(",") if (name := normalize(part))}

    track_title = normalize(soundtrack_title(title))
    track_artists = credits(artist)
    matches = []
    for record in records:
        if not isinstance(record, dict):
            continue
        record_title = normalize(soundtrack_title(str(record.get("trackName") or "")))
        record_artists = credits(record.get("artistName"))
        if (record_title != track_title or not track_artists or not record_artists
                or not (track_artists <= record_artists or record_artists <= track_artists)):
            continue
        length = record.get("duration")
        if not isinstance(length, (int, float)) or not 1 <= length <= 3600:
            continue
        difference = abs(length - duration)
        if difference > min(8, duration * 0.04):
            continue
        lines = synced_lines(record)
        if lines:
            same_album = bool(album) and normalize(record.get("albumName")) == normalize(album)
            matches.append(((not same_album, difference, record_artists != track_artists), lines))
    match = min(matches, key=lambda entry: entry[0], default=None)
    return match[1] if match else ()


class NotchLyrics:
    def __init__(self, update_label, run_command):
        self.update_label = update_label
        self.run_command = run_command
        self.track = None
        self.sample_time = 0.0
        self.text = "No media"
        self.show_instrumental = False
        self.timer = 0
        self.cache = OrderedDict()
        self.lookup = None
        self.retry_after = 0.0

    def update(self, track):
        self.track = track
        self.sample_time = monotonic()
        key = self.lyrics_key()
        if (key and key not in self.cache and self.lookup is None
                and not spotify_lyrics.lookup(track) and monotonic() >= self.retry_after):
            self.fetch(key)
        self.refresh()

    def lyrics_key(self):
        track = self.track
        if track and track.title and track.artist and 1 <= track.duration <= 3600:
            return track.title, track.artist, track.album, round(track.duration)
        return None

    def fetch(self, key):
        self.lookup = key
        title, artist, album, duration = key

        def request(endpoint):
            exact = endpoint == "get"
            search_title = title if exact else soundtrack_title(title)
            parameters = ["--data-urlencode", f"track_name={search_title}",
                          "--data-urlencode", f"artist_name={artist}"]
            if exact:
                parameters += ["--data-urlencode", f"album_name={album}",
                               "--data-urlencode", f"duration={duration}"]

            def received(output):
                body, _, status = output.rpartition("\n")
                record = None
                if status == "200":
                    try:
                        record = json.loads(body)
                    except ValueError:
                        pass
                lines = (synced_lines(record) if exact else
                         matching_synced_lines(record, key) if isinstance(record, list) else ())
                instrumental = bool(exact and isinstance(record, dict)
                                    and record.get("instrumental") is True and not lines)
                if (exact and not lines and not instrumental and status in {"200", "404"}
                        and self.lyrics_key() == key):
                    request("search")
                    return

                self.lookup = None
                if status == "429":
                    self.retry_after = monotonic() + 120
                    return
                self.cache[key] = lines, instrumental
                if len(self.cache) > 32:
                    self.cache.popitem(last=False)
                if self.lyrics_key() == key:
                    self.refresh()

            self.run_command(
                "curl", "--silent", "--show-error", "--compressed", "--max-time", "6",
                "--max-filesize", "262144" if exact else "2097152",
                "--user-agent", "Dynamic-Island/1.0 (Hyprland desktop widget)",
                "--write-out", "\n%{http_code}", "--get", *parameters,
                f"https://lrclib.net/api/{endpoint}", done=received,
            )

        request("get")

    def refresh(self):
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0
        track = self.track
        text = track.title if track else "No media"
        lines, instrumental = self.cache.get(self.lyrics_key(), ((), False))
        lines = spotify_lyrics.lookup(track) or lines
        if track and not lines:
            instrumental = instrumental or bool(re.search(
                r"(?:[\[(]| - )instrumental(?: version| mix)?(?:[\])]|$)", track.title,
                re.IGNORECASE,
            ))
        show_instrumental = bool(track and instrumental and track.status == "Playing")
        lyric = ""
        if lines:
            playing = track.status == "Playing"
            position = track.position + (monotonic() - self.sample_time if playing else 0)
            next_line = bisect_right(lines, position, key=lambda line: line[0])
            if next_line:
                lyric = lines[next_line - 1][1]
                text = lyric or text
            if playing and next_line < len(lines):
                delay = max(1, round((lines[next_line][0] - position) * 1000))
                self.timer = GLib.timeout_add(delay, self.advance)
        if self.text != text or self.show_instrumental != show_instrumental:
            self.text = text
            self.show_instrumental = show_instrumental
            self.update_label(text, bool(lyric), show_instrumental)

    def advance(self):
        self.timer = 0
        self.refresh()
        return GLib.SOURCE_REMOVE

    def close(self):
        self.track = None
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = 0


class Artwork:
    def __init__(self):
        self.cache = OrderedDict()
        self.pending = {}

    def load(self, url, done):
        if not url:
            done(None)
        elif url in self.cache:
            self.cache.move_to_end(url)
            done(self.cache[url])
        elif url in self.pending:
            self.pending[url].append(done)
        elif url.startswith("file://"):
            path = Gio.File.new_for_uri(url).get_path()
            try:
                pixbuf = (GdkPixbuf.Pixbuf.new_from_file_at_scale(path, ARTWORK_SIZE, ARTWORK_SIZE, True)
                          if path else None)
            except GLib.Error:
                pixbuf = None
            self.pending[url] = [done]
            self.finish(url, pixbuf)
        elif url.startswith("https://"):
            self.pending[url] = [done]
            self.fetch(url)
        else:
            done(None)

    def fetch(self, url):
        options = ["curl", "--silent", "--fail", "--location", "--max-time", "5",
                   "--max-filesize", "5242880", "--proto", "=https", "--proto-redir", "=https", "--", url]
        flags = Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE
        try:
            process = Gio.Subprocess.new(options, flags)
        except GLib.Error:
            self.finish(url, None)
            return

        def completed(proc, result):
            pixbuf = None
            try:
                _, data, _ = proc.communicate_finish(result)
                if proc.get_successful() and data.get_size() <= 5_242_880:
                    stream = Gio.MemoryInputStream.new_from_bytes(data)
                    pixbuf = GdkPixbuf.Pixbuf.new_from_stream_at_scale(stream, ARTWORK_SIZE, ARTWORK_SIZE, True, None)
            except GLib.Error:
                pass
            self.finish(url, pixbuf)

        process.communicate_async(None, None, completed)

    def finish(self, url, pixbuf):
        self.cache[url] = pixbuf
        if len(self.cache) > 16:
            self.cache.popitem(last=False)
        for callback in self.pending.pop(url):
            callback(pixbuf)
