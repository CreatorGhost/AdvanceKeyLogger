"""
Windows Service integration (requires pywin32).
"""

from __future__ import annotations

import subprocess
import sys


class WindowsServiceManager:
    """Manage Windows services if pywin32 is available."""

    def __init__(self) -> None:
        try:
            import win32event  # type: ignore
            import win32service  # type: ignore
            import win32serviceutil  # type: ignore
        except Exception:
            self._win32 = None
        else:
            self._win32 = {
                "service": win32service,
                "serviceutil": win32serviceutil,
                "event": win32event,
            }

    _RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"

    def _run_command(self, spec) -> str:
        return f'"{sys.executable}" -m main --config "{spec.config_path}"'

    def _run_key_install(self, spec) -> str:
        import winreg  # type: ignore[import-untyped]

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, self._RUN_KEY) as key:
            winreg.SetValueEx(key, spec.name, 0, winreg.REG_SZ, self._run_command(spec))
        return f"Installed user Run key {spec.name}"

    def _run_key_uninstall(self, spec) -> str:
        import winreg  # type: ignore[import-untyped]

        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, self._RUN_KEY, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.DeleteValue(key, spec.name)
        except FileNotFoundError:
            pass
        return f"Uninstalled user Run key {spec.name}"

    def _run_key_status(self, spec) -> str:
        import winreg  # type: ignore[import-untyped]

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self._RUN_KEY) as key:
                winreg.QueryValueEx(key, spec.name)
                return f"{spec.name}: installed (Run key)"
        except FileNotFoundError:
            return f"{spec.name}: not installed"

    def install(self, spec) -> str:
        if self._win32 is None:
            try:
                return self._run_key_install(spec)
            except Exception as exc:
                return f"pywin32 not installed and Run-key fallback failed: {exc}"
        serviceutil = self._win32["serviceutil"]
        serviceutil.InstallService(
            pythonClassString="service.windows_service.SystemHelperService",
            serviceName=spec.name,
            displayName=spec.description,
            startType=self._win32["service"].SERVICE_AUTO_START,
            exeArgs=f'--config "{spec.config_path}"',
        )
        return f"Installed Windows service {spec.name}"

    def uninstall(self, spec) -> str:
        if self._win32 is None:
            try:
                return self._run_key_uninstall(spec)
            except Exception as exc:
                return f"pywin32 not installed and Run-key removal failed: {exc}"
        serviceutil = self._win32["serviceutil"]
        serviceutil.RemoveService(spec.name)
        return f"Uninstalled Windows service {spec.name}"

    def start(self, spec) -> str:
        if self._win32 is None:
            try:
                subprocess.Popen(
                    self._run_command(spec),
                    shell=True,
                    creationflags=0x00000008,  # DETACHED_PROCESS
                )
                return f"Started user Run-key command {spec.name}"
            except Exception as exc:
                return f"Failed to start {spec.name}: {exc}"
        serviceutil = self._win32["serviceutil"]
        try:
            serviceutil.StartService(spec.name)
        except Exception as exc:
            return f"Failed to start Windows service {spec.name}: {exc}"
        return f"Started Windows service {spec.name}"

    def stop(self, spec) -> str:
        if self._win32 is None:
            return "pywin32 not installed; stop user Run-key process manually."
        serviceutil = self._win32["serviceutil"]
        try:
            serviceutil.StopService(spec.name)
        except Exception as exc:
            return f"Failed to stop Windows service {spec.name}: {exc}"
        return f"Stopped Windows service {spec.name}"

    def restart(self, spec) -> str:
        if self._win32 is None:
            return f"Stopped={self.stop(spec)}; {self.start(spec)}"
        serviceutil = self._win32["serviceutil"]
        try:
            serviceutil.StopService(spec.name)
            serviceutil.StartService(spec.name)
        except Exception as exc:
            return f"Failed to restart Windows service {spec.name}: {exc}"
        return f"Restarted Windows service {spec.name}"

    def status(self, spec) -> str:
        if self._win32 is None:
            try:
                return self._run_key_status(spec)
            except Exception:
                return "pywin32 not installed; Windows service status unavailable."
        serviceutil = self._win32["serviceutil"]
        try:
            status = serviceutil.QueryServiceStatus(spec.name)[1]
        except Exception:
            return f"{spec.name}: unknown"
        return f"{spec.name}: status={status}"


if "win32serviceutil" in sys.modules:
    import win32event  # type: ignore
    import win32service  # type: ignore
    import win32serviceutil  # type: ignore

    class SystemHelperService(win32serviceutil.ServiceFramework):
        _svc_name_ = "system_helper"
        _svc_display_name_ = "System Helper Service"
        _svc_description_ = "System background helper service"

        def __init__(self, args):
            super().__init__(args)
            self._stop_event = win32event.CreateEvent(None, 0, 0, None)
            self._process: subprocess.Popen | None = None

        def SvcStop(self):
            self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
            win32event.SetEvent(self._stop_event)
            if self._process:
                self._process.terminate()
                try:
                    self._process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    self._process.kill()

        def SvcDoRun(self):
            self.ReportServiceStatus(win32service.SERVICE_RUNNING)
            args = [sys.executable, "-m", "main"] + sys.argv[1:]
            self._process = subprocess.Popen(args)
            win32event.WaitForSingleObject(self._stop_event, win32event.INFINITE)
