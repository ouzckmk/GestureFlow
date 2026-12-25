"""Checks for the permissions GestureFlow needs, and commands to fix them."""

import grp
import os
import pwd
import shlex

UINPUT_PATH = "/dev/uinput"


def input_group_state():
    """'ok', 'relogin' (added, but this session predates it) or 'missing'."""
    try:
        group = grp.getgrnam("input")
    except KeyError:
        # Without the group, access is granted some other way or not at all.
        return "ok"
    if group.gr_gid in {*os.getgroups(), os.getgid()} or os.getuid() == 0:
        return "ok"
    try:
        user = pwd.getpwuid(os.getuid())
    except KeyError:
        return "missing"
    if user.pw_name in group.gr_mem or user.pw_gid == group.gr_gid:
        return "relogin"
    return "missing"


def uinput_state():
    """'ok', 'missing' (module not loaded) or 'denied' (no write access)."""
    if not os.path.exists(UINPUT_PATH):
        return "missing"
    return "ok" if os.access(UINPUT_PATH, os.W_OK) else "denied"


def input_group_command(user):
    return f"sudo usermod -aG input {shlex.quote(user)}"


def packaged_udev_rule():
    """Locate the bundled udev rule in source or package installs."""
    project_dir = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    candidates = (
        os.path.join(project_dir, "data", "99-gestureflow.rules"),
        "/usr/lib/udev/rules.d/99-gestureflow.rules",
        "/lib/udev/rules.d/99-gestureflow.rules",
    )
    for path in candidates:
        if os.path.exists(path):
            return path
    return None


def udev_fix_command(rule_path):
    """Shell command to install the udev rule and refresh the service."""
    steps = []
    if rule_path:
        steps.append(
            f"sudo install -m 644 {shlex.quote(rule_path)} "
            "/etc/udev/rules.d/99-gestureflow.rules")
    steps.extend([
        ("printf 'uinput\\n' | sudo tee "
         "/etc/modules-load.d/gestureflow.conf >/dev/null"),
        "sudo udevadm control --reload-rules",
        "(sudo modprobe uinput || true)",
        "sudo udevadm trigger",
        "systemctl --user restart gestureflow.service",
    ])
    return " && ".join(steps)
