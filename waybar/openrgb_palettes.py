"""Generate and apply OpenRGB profiles matching the active Island desktop theme."""

import copy
import fcntl
import ipaddress
import json
import os
import time
from pathlib import Path
from subprocess import DEVNULL, Popen, TimeoutExpired, run

OPENRGB_DIR = Path.home() / ".config/OpenRGB"
PROFILES_DIR = OPENRGB_DIR / "profiles"
OPENRGB_JSON = OPENRGB_DIR / "OpenRGB.json"
CONFIG_JSON = OPENRGB_DIR / "Configuration.json"
LIGHT_COLORS = {
    "Crimson": "FF0000",
    "Nord": "00FFFF",
    "Kanagawa Wave": "0000FF",
    "Gruvbox": "FFFF00",
    "Everforest": "00FF00",
    "Monochrome": "FFFFFF",
    "Syrax": "5900FF",
}
TEMPLATE_CANDIDATES = (
    PROFILES_DIR / "Syrax.json",
    PROFILES_DIR / "Everforest.json",
    PROFILES_DIR / "Catppucin.json",
    PROFILES_DIR / "Batman.json",
)


def hex_to_openrgb_int(hex_color):
    """Convert a 6-digit RGB hex string into OpenRGB's 0x00BBGGRR integer."""
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (b << 16) | (g << 8) | r


def _load_template():
    for candidate in TEMPLATE_CANDIDATES:
        if candidate.is_file():
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
                if len(data.get("controllers", [])) >= 3:
                    return data
            except (OSError, json.JSONDecodeError):
                continue
    return None


def _build_profile_data(template, hex_color, profile_name=None):
    """Build a Static-mode OpenRGB profile applying hex_color to all controllers."""
    data = copy.deepcopy(template)
    if profile_name:
        data["profile_name"] = profile_name
    color_int = hex_to_openrgb_int(hex_color)

    for ctrl in data.get("controllers", []):
        modes = ctrl.get("modes", [])
        static_idx = next(
            (i for i, m in enumerate(modes) if m.get("name", "").lower() == "static"),
            ctrl.get("active_mode", 0),
        )
        ctrl["active_mode"] = static_idx
        if 0 <= static_idx < len(modes):
            mode = modes[static_idx]
            bmax = mode.get("brightness_max", 0)
            bmin = mode.get("brightness_min", 0)
            if bmax > bmin:
                mode["brightness"] = bmax
        led_count = len(ctrl.get("colors", [])) or sum(
            z.get("leds_count", 0) for z in ctrl.get("zones", [])
        )
        ctrl["colors"] = [color_int] * led_count

    return data


def ensure_theme_profiles(themes):
    """Write or update OpenRGB profiles for every Island desktop theme."""
    template = _load_template()
    if template is None:
        return []

    PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    written = []
    for name, palette in themes.items():
        profile_path = PROFILES_DIR / f"{name}.json"
        color = LIGHT_COLORS.get(name, palette["mauve"])
        profile_data = _build_profile_data(template, color, profile_name=name)
        contents = json.dumps(profile_data, indent=4, ensure_ascii=False)
        existing = profile_path.read_text(encoding="utf-8") if profile_path.is_file() else None
        if existing != contents:
            profile_path.write_text(contents, encoding="utf-8")
        written.append(name)
    return written


def _sync_openrgb_configs(theme_name, hex_color):
    """Keep OpenRGB.json open_profile and Configuration.json colors aligned with theme_name."""
    if OPENRGB_JSON.is_file():
        try:
            cfg = json.loads(OPENRGB_JSON.read_text(encoding="utf-8"))
            pm = cfg.setdefault("ProfileManager", {})
            op = pm.get("open_profile")
            target_op = {"enabled": True, "name": theme_name}
            if op != target_op:
                pm["open_profile"] = target_op
                OPENRGB_JSON.write_text(json.dumps(cfg, indent=4, ensure_ascii=False), encoding="utf-8")
        except (OSError, json.JSONDecodeError):
            pass

    if CONFIG_JSON.is_file():
        try:
            cfg = json.loads(CONFIG_JSON.read_text(encoding="utf-8"))
            color_int = hex_to_openrgb_int(hex_color)
            changed = False
            for ctrl in cfg.get("controllers", []):
                modes = ctrl.get("modes", [])
                static_idx = next(
                    (i for i, m in enumerate(modes) if m.get("name", "").lower() == "static"),
                    ctrl.get("active_mode", 0),
                )
                if ctrl.get("active_mode") != static_idx:
                    ctrl["active_mode"] = static_idx
                    changed = True
                if 0 <= static_idx < len(modes):
                    mode = modes[static_idx]
                    bmax = mode.get("brightness_max", 0)
                    if bmax > mode.get("brightness_min", 0) and mode.get("brightness") != bmax:
                        mode["brightness"] = bmax
                        changed = True
                colors = ctrl.get("colors", [])
                if colors and any(c != color_int for c in colors):
                    ctrl["colors"] = [color_int] * len(colors)
                    changed = True
            if changed:
                CONFIG_JSON.write_text(json.dumps(cfg, indent=4, ensure_ascii=False), encoding="utf-8")
        except (OSError, json.JSONDecodeError):
            pass


def _server_endpoint():
    """Return the configured OpenRGB SDK server (host, port)."""
    host, port = "127.0.0.1", 6742
    if OPENRGB_JSON.is_file():
        try:
            server = json.loads(OPENRGB_JSON.read_text(encoding="utf-8")).get("Server", {})
            host = server.get("default_host") or host
            port = int(server.get("default_port") or port)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass
    return host, port


def _is_tcp_listening(host, port):
    """Check /proc/net/tcp without opening a socket (avoids OpenRGB NetworkServer log errors)."""
    try:
        addr = ipaddress.IPv4Address(host)
    except ipaddress.AddressValueError:
        return False
    # /proc/net/tcp stores IPv4 addresses as little-endian 32-bit hex on x86_64.
    le_hex = int.from_bytes(addr.packed, "little")
    targets = {f"{le_hex:08X}:{port:04X}", f"00000000:{port:04X}"}
    try:
        lines = Path("/proc/net/tcp").read_text(encoding="utf-8").splitlines()[1:]
    except OSError:
        return False
    for line in lines:
        fields = line.split()
        if len(fields) >= 4 and fields[3] == "0A" and fields[1] in targets:
            return True
    return False


def _stop_existing_openrgb(timeout=6.0):
    """Terminate any running OpenRGB instance and wait for device/tray cleanup."""
    uid = str(os.getuid())
    killed = run(["pkill", "-u", uid, "-x", "openrgb"], check=False)
    if killed.returncode != 0:
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if run(["pgrep", "-u", uid, "-x", "openrgb"], stdout=DEVNULL, check=False).returncode != 0:
            return
        time.sleep(0.1)
    run(["pkill", "-KILL", "-u", uid, "-x", "openrgb"], check=False)
    time.sleep(0.1)


def _wait_for_server_ready(host, port, expected_controllers=1, timeout=12.0):
    """Wait until the OpenRGB SDK server is listening and finished device detection."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _is_tcp_listening(host, port):
            try:
                res = run(
                    ["openrgb", "--nodetect", "-l"],
                    capture_output=True,
                    text=True,
                    timeout=max(1.0, deadline - time.monotonic()),
                    check=False,
                )
                devices = [line for line in res.stdout.splitlines() if line.strip()]
                if res.returncode == 0 and len(devices) >= expected_controllers:
                    return True
            except TimeoutExpired:
                return False
        time.sleep(0.25)
    return False


def apply_openrgb_profile(theme_name, themes):
    """Apply the OpenRGB profile for theme_name via the running SDK server when available."""
    ensure_theme_profiles(themes)
    profile_path = PROFILES_DIR / f"{theme_name}.json"
    if not profile_path.is_file():
        return

    if theme_name in themes:
        color = LIGHT_COLORS.get(theme_name, themes[theme_name]["mauve"])
        _sync_openrgb_configs(theme_name, color)

    expected_controllers = 1
    try:
        expected_controllers = max(
            1, len(json.loads(profile_path.read_text(encoding="utf-8")).get("controllers", []))
        )
    except (OSError, json.JSONDecodeError):
        pass

    host, port = _server_endpoint()
    runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")
    lock_path = runtime_dir / "openrgb-sync.lock"
    with lock_path.open("w", encoding="utf-8") as lock_file:
        fcntl.flock(lock_file, fcntl.LOCK_EX)
        if _is_tcp_listening(host, port):
            res = run(
                ["openrgb", "--nodetect", "--profile", theme_name],
                stdout=DEVNULL,
                stderr=DEVNULL,
                timeout=10,
                check=False,
            )
            if res.returncode == 0:
                return

        # No SDK server is reachable (first boot or legacy instance): start one cleanly.
        _stop_existing_openrgb()
        cmd = ["openrgb", "--server", "--startminimized"]
        if not OPENRGB_JSON.is_file():
            cmd.extend(["--profile", theme_name])
        Popen(
            cmd,
            stdin=DEVNULL,
            stdout=DEVNULL,
            stderr=DEVNULL,
            start_new_session=True,
        )
        _wait_for_server_ready(host, port, expected_controllers=expected_controllers)


def sync_openrgb_async(script_path):
    """Trigger background OpenRGB profile sync without blocking the Island UI."""
    Popen(
        ["python3", str(script_path), "--sync-openrgb"],
        stdin=DEVNULL,
        stdout=DEVNULL,
        stderr=DEVNULL,
        start_new_session=True,
    )
