#  Copyright (c) 2026 Diego.
#
#  SPDX-License-Identifier: GPL-3.0-or-later
#
#  This file is part of morgan.
#
#  This program is free software: you can redistribute it and/or
#  modify it under the terms of the GNU General Public License
#  as published by the Free Software Foundation, either version 3
#  of the License, or (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty
#  of MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.
#  See the GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program. If not, see <https://www.gnu.org/licenses/>.
"""Restarting the local Ollama server so a new context length applies."""
import os
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

import psutil

from .lang import tr
from src.platforms import current_platform

VERSION_URL = "http://127.0.0.1:11434/api/version"
SERVER_NAMES = {"ollama.exe", "ollama"}
APP_NAMES = {"ollama app.exe"}
PROCESS_NAMES = SERVER_NAMES | APP_NAMES
RUNNER_NAMES = {"llama-server.exe", "llama-server"}
SERVICE_DROPIN = "/etc/systemd/system/ollama.service.d/zz-context-length.conf"
GPU_GROUPS = ("render", "video")
SERVICE_TIMEOUT = 120
STOP_SECONDS = 10
START_SECONDS = 30


def _processes() -> list[psutil.Process]:
    found = []
    for process in psutil.process_iter(["name"]):
        try:
            name = (process.info["name"] or "").casefold()
            if name in PROCESS_NAMES or name in RUNNER_NAMES and "ollama" in process.exe().casefold():
                found.append(process)
        except psutil.Error:
            continue
    return found


def ollama_executable() -> Path | None:
    """The Ollama server program, taken from the running one, the PATH or the usual install folders."""
    for process in _processes():
        try:
            executable = Path(process.exe())
        except psutil.Error:
            continue
        if executable.name.casefold() in SERVER_NAMES:
            return executable
    found = shutil.which("ollama")
    if found:
        return Path(found)
    for base in (os.environ.get("LOCALAPPDATA"), os.environ.get("ProgramFiles")):
        if base:
            for candidate in (Path(base) / "Programs" / "Ollama" / "ollama.exe", Path(base) / "Ollama" / "ollama.exe"):
                if candidate.is_file():
                    return candidate
    return None


def ollama_ready() -> bool:
    try:
        with urllib.request.urlopen(VERSION_URL, timeout=1):
            return True
    except OSError:
        return False


def _service_context_length() -> int | None:
    """The OLLAMA_CONTEXT_LENGTH of the systemd service, whose process environment another user owns."""
    systemctl = shutil.which("systemctl")
    if systemctl is None:
        return None
    try:
        shown = subprocess.run([systemctl, "show", "ollama", "--property=Environment", "--value"],
                               capture_output=True, text=True, timeout=5).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    match = re.search(r"OLLAMA_CONTEXT_LENGTH=(\d+)", shown)
    return int(match[1]) if match else None


def server_context_length() -> int | None:
    """The OLLAMA_CONTEXT_LENGTH of the running server; None when it is unset or unreadable."""
    for process in _processes():
        try:
            if (process.info["name"] or "").casefold() not in SERVER_NAMES:
                continue
            value = process.environ().get("OLLAMA_CONTEXT_LENGTH")
        except psutil.Error:
            continue
        if value and value.isdigit():
            return int(value)
    return _service_context_length()


def missing_gpu_groups() -> list[str]:
    """GPU device groups the systemd service user belongs to neither by membership nor by SupplementaryGroups."""
    systemctl = shutil.which("systemctl")
    if systemctl is None or not (Path("/dev/kfd").exists() or Path("/dev/dri").exists()):
        return []
    try:
        shown = subprocess.run([systemctl, "show", "ollama", "--property=User,SupplementaryGroups"],
                               capture_output=True, text=True, timeout=5).stdout
        import grp
        import pwd
    except (OSError, subprocess.SubprocessError, ImportError):
        return []
    values = dict(line.split("=", 1) for line in shown.splitlines() if "=" in line)
    user = values.get("User", "").strip()
    if not user or user == "root":
        return []
    granted = values.get("SupplementaryGroups", "").split()
    try:
        primary = pwd.getpwnam(user).pw_gid
    except KeyError:
        return []
    missing = []
    for name in GPU_GROUPS:
        try:
            group = grp.getgrnam(name)
        except KeyError:
            continue
        if name not in granted and user not in group.gr_mem and group.gr_gid != primary:
            missing.append(name)
    return missing


def _restart_service(context_length: int) -> bool:
    """Persist OLLAMA_CONTEXT_LENGTH in the systemd service of another user and restart it, asking for authorization."""
    systemctl = shutil.which("systemctl")
    pkexec = shutil.which("pkexec")
    if systemctl is None or pkexec is None:
        return False
    try:
        if subprocess.run([systemctl, "is-active", "--quiet", "ollama"], timeout=5).returncode != 0:
            return False
        groups = missing_gpu_groups()
        extra = f"SupplementaryGroups={' '.join(groups)}\\n" if groups else ""
        script = (f'mkdir -p "$(dirname {SERVICE_DROPIN})" && '
                  f"printf '[Service]\\nEnvironment=OLLAMA_CONTEXT_LENGTH={context_length}\\n{extra}' > {SERVICE_DROPIN} && "
                  f"{systemctl} daemon-reload && {systemctl} restart ollama")
        return subprocess.run([pkexec, "sh", "-c", script], timeout=SERVICE_TIMEOUT).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _wait_ready() -> bool:
    deadline = time.monotonic() + START_SECONDS
    while time.monotonic() < deadline:
        if ollama_ready():
            return True
        time.sleep(0.5)
    return False


def _owned(process: psutil.Process) -> bool:
    try:
        return process.username() == psutil.Process().username()
    except psutil.Error:
        return False


def _stop(processes: list[psutil.Process]) -> None:
    processes = [process for process in processes if _owned(process)]
    for process in processes:
        try:
            process.terminate()
        except psutil.Error:
            continue
    _gone, alive = psutil.wait_procs(processes, timeout=STOP_SECONDS)
    for process in alive:
        try:
            process.kill()
        except psutil.Error:
            continue
    psutil.wait_procs(alive, timeout=STOP_SECONDS)


def restart_ollama(context_length: int) -> None:
    """Stop every Ollama process and start the server again with the given OLLAMA_CONTEXT_LENGTH."""
    executable = ollama_executable()
    if executable is None:
        raise FileNotFoundError(tr("ui.restart_ollama_missing"))
    processes = _processes()
    apps = [process for process in processes if (process.info["name"] or "").casefold() in APP_NAMES]
    _stop(apps)
    _stop([process for process in processes if process not in apps])
    if ollama_ready() and not (_restart_service(context_length) and _wait_ready()):
        raise PermissionError(
            f"Ollama is running under another user and keeps its own context length; set OLLAMA_CONTEXT_LENGTH={context_length} "
            "in its service environment (systemctl edit ollama) and restart it")
    subprocess.Popen(
        [str(executable), "serve"],
        env={"OLLAMA_MAX_LOADED_MODELS": "1", **os.environ, "OLLAMA_CONTEXT_LENGTH": str(context_length)},
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True,
        creationflags=current_platform().detached_flags)
    if not _wait_ready():
        raise TimeoutError(tr("ui.restart_ollama_timeout"))
