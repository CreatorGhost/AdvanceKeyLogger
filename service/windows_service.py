"""Windows service and per-user startup integration (requires pywin32)."""

from __future__ import annotations

import contextlib
import ctypes
import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

try:
    import pywintypes  # type: ignore
    import win32event  # type: ignore
    import win32service  # type: ignore
    import win32serviceutil  # type: ignore

    _WIN32_AVAILABLE = True
except Exception:  # pragma: no cover - non-Windows
    pywintypes = None  # type: ignore
    win32event = None  # type: ignore
    win32service = None  # type: ignore
    win32serviceutil = None  # type: ignore
    _WIN32_AVAILABLE = False

_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_DETACHED_PROCESS = 0x00000008
_CREATE_NEW_PROCESS_GROUP = 0x00000200
_CREATE_NO_WINDOW = 0x08000000
_SERVICE_CONFIG_KEY = r"SYSTEM\CurrentControlSet\Services\{name}\Parameters"


def _is_admin() -> bool:
    if sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
    except Exception:
        return False


def _app_dir() -> str:
    return str(Path(__file__).resolve().parent.parent)


def _resolve_python_exe() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() in {"pythonservice.exe", "pythonservice_d.exe"}:
        for candidate in (
            exe.parent / "Scripts" / "python.exe",
            exe.with_name("python.exe"),
            exe.parent / "python.exe",
        ):
            if candidate.exists():
                return str(candidate)
    return str(exe)


def _ps_quote(value: object) -> str:
    return str(value).replace("'", "''")


def startup_exists(name: str) -> bool:
    """Return True when a Windows service or HKCU Run entry exists for *name*."""
    if sys.platform != "win32":
        return False
    try:
        import winreg  # type: ignore[import-untyped]

        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            winreg.QueryValueEx(key, name)
            return True
    except Exception:
        pass
    if _WIN32_AVAILABLE:
        try:
            win32serviceutil.QueryServiceStatus(name)
            return True
        except Exception:
            pass
    return False


def _read_registry_config(name: str, args: list[str]) -> str:
    for source in (args, list(sys.argv)):
        for i, arg in enumerate(source):
            if arg in ("-c", "--config") and i + 1 < len(source):
                return source[i + 1]
            if arg.startswith("--config="):
                return arg.split("=", 1)[1]
    for candidate in (name, "system-helper", "system_helper"):
        try:
            import winreg  # type: ignore[import-untyped]

            with winreg.OpenKey(
                winreg.HKEY_LOCAL_MACHINE, _SERVICE_CONFIG_KEY.format(name=candidate)
            ) as key:
                value, _ = winreg.QueryValueEx(key, "ConfigPath")
                if value:
                    return str(value)
        except Exception:
            continue
    return os.environ.get("AKL_SERVICE_CONFIG") or os.path.expanduser(
        "~/.config/system-helper/config.yaml"
    )


if _WIN32_AVAILABLE:

    class SystemHelperService(win32serviceutil.ServiceFramework):  # type: ignore[misc]
        _svc_name_ = "system-helper"
        _svc_display_name_ = "System Helper Service"
        _svc_description_ = "System background helper service"

        def __init__(self, args):
            self._service_args = list(args or [])
            super().__init__(args)
            self._stop_event = win32event.CreateEvent(None, 1, 0, None)
            self._process: subprocess.Popen | None = None

        def _stop_requested(self) -> bool:
            return bool(win32event.WaitForSingleObject(self._stop_event, 0) == 0)

        def _terminate_child(self) -> None:
            proc = self._process
            if proc is None or proc.poll() is not None:
                return
            with contextlib.suppress(Exception):
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    capture_output=True,
                    timeout=10,
                    check=False,
                )
            if proc.poll() is None:
                with contextlib.suppress(Exception):
                    proc.kill()

        def SvcStop(self) -> None:
            self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
            win32event.SetEvent(self._stop_event)

        def SvcDoRun(self) -> None:
            app_dir = _app_dir()
            python_exe = _resolve_python_exe()
            while not self._stop_requested():
                config_path = _read_registry_config(self._svc_name_, self._service_args)
                env = os.environ.copy()
                env["AKL_SERVICE_MODE"] = "1"
                env["AKL_SERVICE_CONFIG"] = config_path
                pythonpath = env.get("PYTHONPATH", "")
                env["PYTHONPATH"] = app_dir + (os.pathsep + pythonpath if pythonpath else "")
                args = [
                    python_exe,
                    "-m",
                    "main",
                    "--no-persist",
                    "--config",
                    config_path,
                ]
                try:
                    self._process = subprocess.Popen(
                        args,
                        cwd=app_dir,
                        env=env,
                        close_fds=True,
                    )
                except Exception as exc:
                    logger.error("Service child launch failed: %s", exc)
                else:
                    while self._process.poll() is None:
                        wait_rc = win32event.WaitForSingleObject(self._stop_event, 250)
                        if wait_rc == 0:
                            self._terminate_child()
                            break
                    if self._stop_requested() and self._process.poll() is None:
                        self._terminate_child()
                    if self._process.poll() != 0 and not self._stop_requested():
                        logger.warning(
                            "Service child exited with code %s; restarting",
                            self._process.returncode,
                        )
                if self._stop_requested():
                    break
                if win32event.WaitForSingleObject(self._stop_event, 5000) == 0:
                    break


class WindowsServiceManager:
    """Manage Windows services and the per-user Run-key watchdog fallback."""

    _RUN_KEY = _RUN_KEY

    def __init__(self) -> None:
        self._win32: dict[str, Any] | None = None
        if _WIN32_AVAILABLE:
            self._win32 = {
                "service": win32service,
                "serviceutil": win32serviceutil,
                "event": win32event,
            }
        self._last_install_mode = "service"

    def _watchdog_script_path(self, spec) -> Path:
        config_path = Path(spec.config_path).expanduser()
        return config_path.parent / f".{spec.name}.watchdog.ps1"

    def _watchdog_script(self, spec) -> str:
        config_path = _ps_quote(Path(spec.config_path).expanduser())
        python_exe = _ps_quote(_resolve_python_exe())
        app_dir = _ps_quote(_app_dir())
        run_key_name = _ps_quote(spec.name)
        return (
            "$ErrorActionPreference = 'SilentlyContinue'\n"
            f"Set-Location '{app_dir}'\n"
            "$runPath = 'HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run'\n"
            "while ($true) {\n"
            f"  $entry = Get-ItemProperty -Path $runPath -Name '{run_key_name}' "
            "-ErrorAction SilentlyContinue\n"
            "  if ($null -eq $entry) { break }\n"
            f"  & '{python_exe}' -m main --no-persist --config '{config_path}' *> $null\n"
            "  Start-Sleep -Seconds 5\n"
            "}\n"
        )

    def _run_key_command(self, spec) -> str:
        return (
            "powershell.exe -NoProfile -ExecutionPolicy Bypass "
            f'-WindowStyle Hidden -File "{self._watchdog_script_path(spec)}"'
        )

    def _run_key_install(self, spec) -> str:
        import winreg  # type: ignore[import-untyped]

        script_path = self._watchdog_script_path(spec)
        script_path.parent.mkdir(parents=True, exist_ok=True)
        script_path.write_text(self._watchdog_script(spec), encoding="utf-8")
        with contextlib.suppress(Exception):
            ctypes.windll.kernel32.SetFileAttributesW(  # type: ignore[attr-defined]
                str(script_path), 0x02
            )
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            winreg.SetValueEx(key, spec.name, 0, winreg.REG_SZ, self._run_key_command(spec))
        self._last_install_mode = "user"
        return f"Installed user Run key {spec.name}"

    def _run_key_uninstall(self, spec) -> str:
        import winreg  # type: ignore[import-untyped]

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, spec.name)
        except FileNotFoundError:
            pass
        with contextlib.suppress(OSError):
            self._watchdog_script_path(spec).unlink(missing_ok=True)
        self._last_install_mode = "service"
        return f"Uninstalled user Run key {spec.name}"

    def _run_key_status(self, spec) -> str:
        import winreg  # type: ignore[import-untyped]

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
                winreg.QueryValueEx(key, spec.name)
                return f"{spec.name}: installed (Run key)"
        except FileNotFoundError:
            return f"{spec.name}: not installed"

    def _service_pythonpath(self) -> str:
        python_exe = Path(_resolve_python_exe()).resolve()
        venv_root = python_exe.parent.parent
        site_packages = venv_root / "Lib" / "site-packages"
        paths = [
            str(site_packages / "win32"),
            str(site_packages / "win32" / "lib"),
            str(site_packages / "pythonwin"),
            _app_dir(),
        ]
        return os.pathsep.join(paths)

    def _write_service_config(self, spec) -> None:
        config_path = str(Path(spec.config_path).expanduser())
        with contextlib.suppress(Exception):
            import winreg  # type: ignore[import-untyped]

            service_key = rf"SYSTEM\CurrentControlSet\Services\{spec.name}"
            with winreg.CreateKey(winreg.HKEY_LOCAL_MACHINE, service_key) as key:
                winreg.SetValueEx(
                    key,
                    "Environment",
                    0,
                    winreg.REG_MULTI_SZ,
                    [
                        f"PYTHONPATH={self._service_pythonpath()}",
                        f"AKL_SERVICE_CONFIG={config_path}",
                    ],
                )
            with winreg.CreateKey(
                winreg.HKEY_LOCAL_MACHINE,
                _SERVICE_CONFIG_KEY.format(name=spec.name),
            ) as key:
                winreg.SetValueEx(
                    key,
                    "ConfigPath",
                    0,
                    winreg.REG_SZ,
                    config_path,
                )

    @staticmethod
    def _configure_recovery(name: str) -> None:
        for args in (
            [
                "sc.exe",
                "failure",
                name,
                "reset=",
                "86400",
                "actions=",
                "restart/5000/restart/5000/restart/5000",
            ],
            ["sc.exe", "failureflag", name, "1"],
        ):
            with contextlib.suppress(Exception):
                subprocess.run(
                    args,
                    capture_output=True,
                    text=True,
                    timeout=10,
                )

    def install_user_startup(self, spec) -> str:
        if self._win32 is None and sys.platform != "win32":
            return "user Run-key startup is Windows-only"
        try:
            return self._run_key_install(spec)
        except Exception as exc:
            return f"Failed to install user Run key {spec.name}: {exc}"

    def start_user_startup(self, spec) -> str:
        if sys.platform != "win32":
            return "user Run-key startup is Windows-only"
        try:
            script_path = str(self._watchdog_script_path(spec))
            arg_line = (
                f'-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{script_path}"'
            )
            ps_command = (
                "Start-Process -FilePath 'powershell.exe' "
                f"-ArgumentList '{_ps_quote(arg_line)}' -WindowStyle Hidden"
            )
            subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    ps_command,
                ],
                cwd=_app_dir(),
                creationflags=_CREATE_NO_WINDOW,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            return f"Started user Run-key watchdog {spec.name}"
        except Exception as exc:
            return f"Failed to start user Run-key watchdog {spec.name}: {exc}"

    def install(self, spec) -> str:
        mode = str(getattr(spec, "startup_mode", "auto")).lower()
        if mode == "user":
            return self.install_user_startup(spec)
        if self._win32 is None:
            return self.install_user_startup(spec)
        if not _is_admin():
            if mode == "service":
                return "Failed to install Windows service: administrator privileges required"
            return self.install_user_startup(spec)
        serviceutil = self._win32["serviceutil"]
        try:
            serviceutil.InstallService(
                pythonClassString="service.windows_service.SystemHelperService",
                serviceName=spec.name,
                displayName=spec.description,
                startType=self._win32["service"].SERVICE_AUTO_START,
                exeArgs=f'--config "{Path(spec.config_path).expanduser()}"',
                description=spec.description,
            )
            message = f"Installed Windows service {spec.name}"
        except Exception as exc:
            if getattr(exc, "winerror", None) == 1073:
                message = f"Windows service {spec.name} already installed"
            elif mode == "service":
                return f"Failed to install Windows service {spec.name}: {exc}"
            else:
                logger.warning(
                    "Windows service install failed; using user Run-key fallback: %s",
                    exc,
                )
                return self.install_user_startup(spec)
        self._last_install_mode = "service"
        self._write_service_config(spec)
        self._configure_recovery(spec.name)
        self._run_key_uninstall(spec)
        self._last_install_mode = "service"
        return message

    def uninstall(self, spec) -> str:
        results: list[str] = []
        if self._win32 is not None:
            serviceutil = self._win32["serviceutil"]
            service = self._win32["service"]
            with contextlib.suppress(Exception):
                serviceutil.StopService(spec.name)
                deadline = time.time() + 10
                while time.time() < deadline:
                    status = serviceutil.QueryServiceStatus(spec.name)[1]
                    if status == service.SERVICE_STOPPED:
                        break
                    time.sleep(0.25)
            with contextlib.suppress(Exception):
                serviceutil.RemoveService(spec.name)
                results.append(f"Uninstalled Windows service {spec.name}")
        try:
            results.append(self._run_key_uninstall(spec))
        except Exception as exc:
            logger.debug("Run-key removal failed: %s", exc)
        return "; ".join(results) or f"Uninstalled {spec.name}"

    def start(self, spec) -> str:
        mode = str(getattr(spec, "startup_mode", "auto")).lower()
        if mode == "user" or self._win32 is None or self._last_install_mode == "user":
            return self.start_user_startup(spec)
        serviceutil = self._win32["serviceutil"]
        service = self._win32["service"]
        try:
            serviceutil.StartService(spec.name)
        except Exception as exc:
            if getattr(exc, "winerror", None) != 1056:
                return f"Failed to start Windows service {spec.name}: {exc}"
        deadline = time.time() + 15
        status = None
        while time.time() < deadline:
            try:
                status = serviceutil.QueryServiceStatus(spec.name)[1]
            except Exception as exc:
                return f"Failed to query Windows service {spec.name}: {exc}"
            if status == service.SERVICE_RUNNING:
                return f"Started Windows service {spec.name}"
            time.sleep(0.25)
        return f"Failed to start Windows service {spec.name}: status={status}"

    def stop(self, spec) -> str:
        mode = str(getattr(spec, "startup_mode", "auto")).lower()
        if mode == "user" or self._win32 is None or self._last_install_mode == "user":
            try:
                return self._run_key_uninstall(spec)
            except Exception as exc:
                return f"Failed to stop user startup {spec.name}: {exc}"
        serviceutil = self._win32["serviceutil"]
        try:
            serviceutil.StopService(spec.name)
        except Exception as exc:
            return f"Failed to stop Windows service {spec.name}: {exc}"
        return f"Stopped Windows service {spec.name}"

    def restart(self, spec) -> str:
        stopped = self.stop(spec)
        started = self.start(spec)
        return f"{stopped}; {started}"

    def status(self, spec) -> str:
        if self._win32 is not None:
            serviceutil = self._win32["serviceutil"]
            try:
                status = serviceutil.QueryServiceStatus(spec.name)[1]
                return f"{spec.name}: status={status}"
            except Exception:
                pass
        try:
            return self._run_key_status(spec)
        except Exception:
            return f"{spec.name}: unknown"
