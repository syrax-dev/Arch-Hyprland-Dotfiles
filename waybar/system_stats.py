"""System hardware usage and temperature readers for the Dynamic Island."""

import os
import re
from pathlib import Path
from typing import NamedTuple

HWMON_ROOT = Path("/sys/class/hwmon")
THERMAL_ROOT = Path("/sys/class/thermal")
DRM_ROOT = Path("/sys/class/drm")

CPU_HWMON_DRIVERS = ("k10temp", "zenpower", "coretemp")
CPU_HWMON_LABELS = {"k10temp": ("tctl", "tdie"), "zenpower": ("tdie", "tctl"), "coretemp": ("package id 0",)}
MEMORY_HWMON_DRIVERS = {"jc42", "spd5118"}
STORAGE_HWMON_DRIVERS = {"nvme", "drivetemp"}


def _read_text(path):
    try:
        return path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def _read_millidegrees(path):
    text = _read_text(path)
    if not text:
        return None
    try:
        value = int(text) / 1000.0
    except ValueError:
        return None
    return value if -40.0 < value < 150.0 else None


def _hwmon_temps(hwmon_dir):
    entries = []
    for input_path in sorted(hwmon_dir.glob("temp*_input")):
        temp = _read_millidegrees(input_path)
        if temp is None:
            continue
        stem = input_path.name[:-6]
        label = _read_text(hwmon_dir / f"{stem}_label")
        entries.append((label.casefold(), temp))
    return entries


def read_cpu_times():
    """Return (total_jiffies, idle_jiffies) from /proc/stat, or None."""
    first = _read_text(Path("/proc/stat")).splitlines()
    if not first:
        return None
    parts = first[0].split()
    if len(parts) < 5 or parts[0] != "cpu":
        return None
    try:
        values = [int(item) for item in parts[1:]]
    except ValueError:
        return None
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    return sum(values), idle


def cpu_usage(previous, current):
    """Compute CPU utilization percentage between two /proc/stat snapshots."""
    if not previous or not current:
        return None
    total_delta = current[0] - previous[0]
    idle_delta = current[1] - previous[1]
    if total_delta <= 0:
        return None
    busy = max(0.0, min(100.0, (total_delta - idle_delta) * 100.0 / total_delta))
    return busy


def cpu_temperature():
    """Return CPU temperature in Celsius from hwmon or thermal zones."""
    candidates = {}
    fallback_ec = None
    if HWMON_ROOT.is_dir():
        for hwmon in sorted(HWMON_ROOT.iterdir()):
            name = _read_text(hwmon / "name").casefold()
            temps = _hwmon_temps(hwmon)
            if not temps:
                continue
            if name in CPU_HWMON_DRIVERS:
                preferred = CPU_HWMON_LABELS.get(name, ())
                chosen = next((t for lbl, t in temps if lbl in preferred), temps[0][1])
                candidates[name] = chosen
            elif fallback_ec is None:
                for lbl, temp in temps:
                    if any(token in lbl for token in ("cpu", "tctl", "tdie", "package")):
                        fallback_ec = temp
                        break
    for driver in CPU_HWMON_DRIVERS:
        if driver in candidates:
            return candidates[driver]
    if fallback_ec is not None:
        return fallback_ec
    if THERMAL_ROOT.is_dir():
        zones = []
        for zone in sorted(THERMAL_ROOT.glob("thermal_zone*")):
            zone_type = _read_text(zone / "type").casefold()
            temp = _read_millidegrees(zone / "temp")
            if temp is not None:
                zones.append((zone_type, temp))
        for target in ("x86_pkg_temp", "k10temp", "tcpu", "acpitz"):
            match = next((t for ztype, t in zones if target in ztype), None)
            if match is not None:
                return match
    return None


def memory_stats():
    """Return (used_gib, total_gib, percent) from /proc/meminfo."""
    info = {}
    for line in _read_text(Path("/proc/meminfo")).splitlines():
        key, _, rest = line.partition(":")
        if not rest:
            continue
        fields = rest.split()
        if fields:
            try:
                info[key] = int(fields[0])
            except ValueError:
                continue
    total_kb = info.get("MemTotal")
    if not total_kb or total_kb <= 0:
        return None
    avail_kb = info.get("MemAvailable")
    if avail_kb is None:
        avail_kb = info.get("MemFree", 0) + info.get("Buffers", 0) + info.get("Cached", 0)
    used_kb = max(0, total_kb - avail_kb)
    gib = 1024.0 * 1024.0
    return used_kb / gib, total_kb / gib, (used_kb * 100.0) / total_kb


def memory_temperature():
    """Return maximum DIMM/memory temperature in Celsius if exposed by hwmon."""
    if not HWMON_ROOT.is_dir():
        return None
    readings = []
    for hwmon in sorted(HWMON_ROOT.iterdir()):
        name = _read_text(hwmon / "name").casefold()
        temps = _hwmon_temps(hwmon)
        if name in MEMORY_HWMON_DRIVERS:
            readings.extend(temp for _, temp in temps)
        else:
            for lbl, temp in temps:
                if any(token in lbl for token in ("dimm", "dram", "sodimm", "ddr", "mem")):
                    readings.append(temp)
    return max(readings) if readings else None


def cpu_model():
    for line in _read_text(Path("/proc/cpuinfo")).splitlines():
        key, _, value = line.partition(":")
        if key.strip() == "model name":
            return value.strip()
    return ""


def compact_cpu_model(model):
    return re.sub(r"\s+(?:\d+-Core )?Processor$", "", model, flags=re.IGNORECASE)


def parse_nvidia_smi(output):
    """Parse one line from nvidia-smi CSV output into (name, usage_pct, temp_c)."""
    line = next((row.strip() for row in output.splitlines() if row.strip()), "")
    if not line:
        return None, None, None
    parts = [part.strip() for part in line.split(",")]
    if len(parts) < 3:
        return None, None, None
    name = parts[0] or None
    if name:
        for prefix in ("NVIDIA GeForce ", "NVIDIA "):
            if name.startswith(prefix):
                name = name[len(prefix):]
                break
    try:
        usage = max(0.0, min(100.0, float(parts[1])))
    except ValueError:
        usage = None
    try:
        temp = float(parts[2])
    except ValueError:
        temp = None
    if name and len(parts) >= 4:
        try:
            vram_mib = float(parts[3])
        except ValueError:
            vram_mib = 0
        if vram_mib > 0:
            name = f"{name} · {vram_mib / 1024:g} GiB VRAM"
    return name, usage, temp


def sysfs_gpu_stats():
    """Fallback GPU usage and temperature reader via DRM sysfs for AMD/Intel."""
    if not DRM_ROOT.is_dir():
        return None, None, None
    for card in sorted(DRM_ROOT.glob("card[0-9]*")):
        if "-" in card.name:
            continue
        device = card / "device"
        if not device.is_dir():
            continue
        vendor = _read_text(device / "vendor").casefold()
        usage = None
        busy_text = _read_text(device / "gpu_busy_percent")
        if busy_text:
            try:
                usage = max(0.0, min(100.0, float(busy_text)))
            except ValueError:
                usage = None
        temp = None
        hwmon_root = device / "hwmon"
        if hwmon_root.is_dir():
            for hwmon in sorted(hwmon_root.iterdir()):
                temps = _hwmon_temps(hwmon)
                if temps:
                    temp = next((t for lbl, t in temps if lbl in {"edge", "junction"}), temps[0][1])
                    break
        if usage is not None or temp is not None:
            label = {"0x1002": "AMD GPU", "0x8086": "Intel GPU"}.get(vendor, "GPU")
            vram = _read_text(device / "mem_info_vram_total")
            if vram.isdecimal() and int(vram) > 0:
                label = f"{label} · {int(vram) / (1024 ** 3):g} GiB VRAM"
            return label, usage, temp
    return None, None, None


def storage_temperatures():
    """Return [(drive_model, temp_c), ...] for NVMe and SATA/drivetemp hwmon sensors."""
    if not HWMON_ROOT.is_dir():
        return []
    drives = []
    for hwmon in sorted(HWMON_ROOT.iterdir()):
        name = _read_text(hwmon / "name").casefold()
        if name not in STORAGE_HWMON_DRIVERS:
            continue
        temps = _hwmon_temps(hwmon)
        if not temps:
            continue
        temp = next((t for lbl, t in temps if lbl == "composite"), temps[0][1])
        model = _read_text(hwmon / "device/model") or name.upper()
        drives.append((model, temp))
    return drives


class StorageInfo(NamedTuple):
    model: str
    temp_c: float | None
    used_gib: float | None
    total_gib: float | None
    percent: float | None
    capacity_gib: float | None


def _mount_usage(mount_points):
    """Return (used_gib, total_gib, percent) across unique mounted filesystems."""
    seen_devs = set()
    used_bytes = 0
    total_bytes = 0
    for mount in mount_points:
        try:
            dev = os.stat(mount).st_dev
            if dev in seen_devs:
                continue
            seen_devs.add(dev)
            stat = os.statvfs(mount)
        except OSError:
            continue
        blocks_total = stat.f_blocks * stat.f_frsize
        blocks_used = (stat.f_blocks - stat.f_bfree) * stat.f_frsize
        if blocks_total > 0:
            total_bytes += blocks_total
            used_bytes += max(0, blocks_used)
    if total_bytes <= 0:
        return None, None, None
    gib = 1024.0 ** 3
    return used_bytes / gib, total_bytes / gib, (used_bytes * 100.0) / total_bytes


def parse_udisks2_drives(managed_objects):
    """Extract StorageInfo entries from UDisks2 GetManagedObjects output."""
    mounts_by_drive = {}
    for _path, ifaces in sorted(managed_objects.items()):
        blk = ifaces.get("org.freedesktop.UDisks2.Block")
        fs = ifaces.get("org.freedesktop.UDisks2.Filesystem")
        if not blk or not fs:
            continue
        drive_path = blk.get("Drive")
        if not drive_path:
            continue
        for raw_mount in fs.get("MountPoints", ()):
            mount = bytes(raw_mount).rstrip(b"\x00").decode("utf-8", "ignore")
            if mount:
                mounts_by_drive.setdefault(drive_path, []).append(mount)

    drives = []
    for path, ifaces in sorted(managed_objects.items()):
        drive = ifaces.get("org.freedesktop.UDisks2.Drive")
        if not drive:
            continue
        model = (drive.get("Model") or "").strip()
        if not model:
            continue
        ata = ifaces.get("org.freedesktop.UDisks2.Drive.Ata") or {}
        nvme = ifaces.get("org.freedesktop.UDisks2.NVMe.Controller") or {}
        kelvin = nvme.get("SmartTemperature") or ata.get("SmartTemperature")
        temp_c = None
        if kelvin is not None:
            try:
                value = float(kelvin) - 273.15
                if -40.0 < value < 150.0:
                    temp_c = value
            except (TypeError, ValueError):
                temp_c = None
        if drive.get("Removable") and temp_c is None and path not in mounts_by_drive:
            continue
        size_bytes = drive.get("Size") or 0
        capacity_gib = (size_bytes / (1024.0 ** 3)) if size_bytes > 0 else None
        used_gib, total_gib, percent = _mount_usage(mounts_by_drive.get(path, ()))
        drives.append(StorageInfo(model, temp_c, used_gib, total_gib, percent, capacity_gib))
    return drives


def merge_storage_temperatures(hwmon_drives, udisks_drives):
    """Combine live hwmon drive temps with UDisks2 drive info without duplicates."""
    hwmon_by_model = {model.casefold(): (model, temp_c) for model, temp_c in hwmon_drives}
    merged = []
    seen = set()
    for info in udisks_drives:
        key = info.model.casefold()
        seen.add(key)
        if key in hwmon_by_model and hwmon_by_model[key][1] is not None:
            info = info._replace(temp_c=hwmon_by_model[key][1])
        merged.append(info)
    for key, (model, temp_c) in hwmon_by_model.items():
        if key not in seen:
            merged.append(StorageInfo(model, temp_c, None, None, None, None))
    # Sort drives with mounted usage or NVMe sensors consistently (mounted/hwmon first).
    merged.sort(key=lambda item: (item.used_gib is None, item.model.casefold()))
    return merged
