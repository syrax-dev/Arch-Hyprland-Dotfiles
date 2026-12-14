#!/usr/bin/python
"""Cycle through occupied Hyprland workspaces on the focused monitor."""

from bisect import bisect_left, bisect_right
from fcntl import LOCK_EX, flock
import json
import os
from pathlib import Path
import subprocess
import sys


def destination(current, workspaces, direction):
    occupied = sorted({
        workspace["id"] for workspace in workspaces
        if workspace.get("id", 0) > 0
        and workspace.get("monitor") == current.get("monitor")
        and workspace.get("windows", 0) > 0
    })
    if not occupied:
        return None
    workspace_id = current["id"]
    index = (bisect_right(occupied, workspace_id) if direction == "next"
             else bisect_left(occupied, workspace_id) - 1)
    return occupied[index % len(occupied)]


def hyprland_json(command):
    return json.loads(subprocess.check_output(["hyprctl", "-j", command], timeout=1))


def main(direction):
    runtime = Path(os.environ["XDG_RUNTIME_DIR"]) / "waybar"
    runtime.mkdir(exist_ok=True)
    with (runtime / "workspace-scroll.lock").open("a") as lock:
        flock(lock, LOCK_EX)
        current = hyprland_json("activeworkspace")
        if not current.get("id") or not current.get("monitor"):
            return
        target = destination(current, hyprland_json("workspaces"), direction)
        if target is not None and target != current["id"]:
            subprocess.run(["hyprctl", "dispatch", f'hl.dsp.focus({{ workspace = "{target}" }})'],
                           stdout=subprocess.DEVNULL, check=True, timeout=1)


if __name__ == "__main__":
    if sys.argv[1:] in (["next"], ["previous"]):
        try:
            main(sys.argv[1])
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
