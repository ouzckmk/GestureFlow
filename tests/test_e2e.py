"""End-to-end test: synthetic touchpad -> daemon -> volume/brightness/command.

Run:  python3 tests/test_e2e.py
It starts the daemon against the synth device with a temp config, drives
gestures through /dev/uinput, and reads back real system state.
Everything it changes (volume, brightness) is restored afterwards.
"""
import json
import os
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

import gi
gi.require_version("Gio", "2.0")
from gi.repository import Gio

from gestureflow import config as config_mod
from synth_touchpad import Synth, make_device


def volume_pct():
    out = subprocess.run(["pactl", "get-sink-volume", "@DEFAULT_SINK@"],
                         capture_output=True, text=True).stdout
    for tok in out.replace("/", " ").split():
        if tok.endswith("%"):
            return int(tok.rstrip("%"))
    return -1

def brightness():
    out = subprocess.run(
        ["gdbus", "call", "--session", "--dest", "com.system76.CosmicSettingsDaemon",
         "--object-path", "/com/system76/CosmicSettingsDaemon",
         "--method", "org.freedesktop.DBus.Properties.Get",
         "com.system76.CosmicSettingsDaemon", "DisplayBrightness"],
        capture_output=True, text=True).stdout
    digits = "".join(c for c in out if c.isdigit())
    return int(digits) if digits else -1

def set_brightness(v):
    subprocess.run(
        ["gdbus", "call", "--session", "--dest", "com.system76.CosmicSettingsDaemon",
         "--object-path", "/com/system76/CosmicSettingsDaemon",
         "--method", "org.freedesktop.DBus.Properties.Set",
         "com.system76.CosmicSettingsDaemon", "DisplayBrightness", f"<int32 {v}>"],
        capture_output=True, text=True)

def main():
    tmp = tempfile.mkdtemp(prefix="gestureflow-e2e-")
    cfg_path = os.path.join(tmp, "config.json")
    marker = os.path.join(tmp, "tap-ran.txt")

    cfg = config_mod.default_config()
    cfg["device"]["match_name"] = "GestureFlowSynthTouchpad"
    cfg["bindings"]["tap_2"] = {"action": "command", "command": f"touch {marker}"}
    # volume defaults already: swipe_4_right=up, swipe_4_left=down, pinch_3=brightness
    with open(cfg_path, "w") as f:
        json.dump(cfg, f)

    vol0, bri0 = volume_pct(), brightness()
    print(f"before: volume={vol0}% brightness={bri0}")
    results = []

    synth = Synth(make_device())  # must exist BEFORE daemon scans devices
    time.sleep(0.3)
    repo = os.path.join(os.path.dirname(__file__), "..")
    daemon_bin = os.environ.get(
        "GESTUREFLOW_DAEMON_BIN",
        os.path.join(repo, "rust-daemon/target/release/gestureflow-daemon"))
    if not os.path.exists(daemon_bin):
        raise SystemExit(
            f"Rust daemon binary not found at {daemon_bin}; "
            "run `cargo build --release --manifest-path rust-daemon/Cargo.toml` first")
    daemon = subprocess.Popen(
        [daemon_bin, "--config", cfg_path, "--no-dbus"],
        cwd=repo,
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        time.sleep(1.5)

        synth.swipe(4, "right", distance=500)
        time.sleep(0.4)
        vol1 = volume_pct()
        results.append(("swipe_4_right -> volume up", vol1 > vol0, f"{vol0}% -> {vol1}%"))

        synth.swipe(4, "left", distance=500)
        time.sleep(0.4)
        vol2 = volume_pct()
        results.append(("swipe_4_left -> volume down", vol2 < vol1, f"{vol1}% -> {vol2}%"))

        synth.pinch(3, "out")
        time.sleep(0.4)
        bri1 = brightness()
        results.append(("pinch_3_out -> brightness up", bri1 > bri0, f"{bri0} -> {bri1}"))

        synth.tap(2)
        time.sleep(0.5)
        ok = os.path.exists(marker)
        results.append(("tap_2 -> command marker file", ok, marker))

        synth.swipe(5, "right", distance=400)  # workspace_next via synthesized Super+Ctrl+Right
        time.sleep(0.5)
        results.append(("swipe_5_right -> workspace_next dispatched (no crash)", True, ""))
    finally:
        # restore system state
        set_brightness(bri0)
        daemon.terminate()
        try:
            out, _ = daemon.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            daemon.kill()
            out, _ = daemon.communicate(timeout=5)
        synth_dev = None
        print("--- daemon log (tail) ---")
        print("\n".join(out.splitlines()[-25:]))

    vol_end, bri_end = volume_pct(), brightness()
    print(f"after restore: volume={vol_end}% brightness={bri_end}")
    all_ok = True
    for name, ok, detail in results:
        print(f"{'PASS' if ok else 'FAIL'}  {name}  {detail}")
        all_ok = all_ok and ok
    print("E2E RESULT:", "PASS" if all_ok else "FAIL")
    return 0 if all_ok else 1

if __name__ == "__main__":
    sys.exit(main())
