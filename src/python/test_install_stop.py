"""How install_flowshift.ps1 stops a running FlowShift (Viktor 30.11.), without Windows.

LAPTOP-K85O4NIN (``0.7.1-dev.6`` from a USB package) needed four runs of the
installer for ``0.7.8``. Cause found in the old code: the installer counted
every TCP entry on 45781/45782, also the TIME_WAIT entries that Windows keeps
for about two minutes after FlowShift closed its links to BOOK-Viktor (owner
PID 0), gave up after 20 s with "ports still used by another program", and the
failed run started the old FlowShift again (which linked to the other PC
again). These checks pin the new stop sequence in the script text; running it
needs Windows (MANUAL_TEST_CHECKLIST.md "Install over a running FlowShift").
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
INSTALLER = (ROOT / "install_flowshift.ps1").read_text(encoding="utf-8")
UNINSTALLER = (ROOT / "uninstall_flowshift.ps1").read_text(encoding="utf-8")
SETUP = (ROOT / "packaging" / "FlowShift.iss").read_text(encoding="utf-8")


def function(text, name):
    start = text.index(f"function {name} {{")
    end = text.find("\nfunction ", start + 10)
    return text[start:end if end > 0 else len(text)]


class StopRunningFlowShiftTests(unittest.TestCase):
    def test_time_wait_leftovers_do_not_count_as_a_running_flowshift(self):
        body = function(INSTALLER, "Get-FlowShiftPortUsers")
        self.assertIn("'TimeWait'", body)
        self.assertIn("$owner -le 4", body)
        self.assertIn("$leftovers++", body)
        # UDP 45781 (discovery) is checked as well.
        self.assertIn("Get-NetUDPEndpoint", body)
        # The old wait that counted every entry is gone from the installer.
        self.assertNotIn("function Wait-FlowShiftPortsClosed", INSTALLER)
        wait = function(UNINSTALLER, "Wait-FlowShiftPortsClosed")
        self.assertIn("'TimeWait'", wait)
        self.assertIn("OwningProcess -gt 4", wait)

    def test_task_is_stopped_before_processes_are_killed_and_one_deadline_applies(self):
        body = function(INSTALLER, "Stop-RunningFlowShift")
        shutdown = body.index("Invoke-FlowShiftShutdown")
        task = body.index("autostart task '$TaskName' stopped")
        kill = body.index("Stop-FlowShiftProcessSet -Set $state.Processes")
        self.assertLess(shutdown, task)
        self.assertLess(task, kill)
        self.assertIn("$deadline = (Get-Date).AddSeconds($StopTimeoutSec)", body)
        self.assertIn("$graceUntil", body)
        self.assertRegex(INSTALLER, r"\$StopTimeoutSec = \d+")
        # The error names what still runs; install.log gets the full list.
        self.assertIn("still running: ", body)
        self.assertIn("Write-FlowShiftRunState -State $state -When \"still running after", body)
        self.assertIn("Write-FlowShiftRunState -State $state -When 'before stopping'", body)

    def test_child_processes_webview_and_usb_starts_are_found_but_not_the_installer(self):
        body = function(INSTALLER, "Get-FlowShiftProcessSet")
        self.assertIn("ParentProcessId", body)
        self.assertIn("child process of PID", body)
        self.assertIn("FlowShift started from another folder", body)
        self.assertIn("Get-OwnAncestorIds", body)
        self.assertIn("$InstallerCommandPattern", body)
        pattern = re.search(r"\$FlowShiftScriptPattern = '([^']+)'", INSTALLER).group(1)
        python_pattern = pattern.replace("(?i)", "")
        for command in (r'"C:\Python315\pythonw.exe" "C:\Program Files\FlowShift\src\python\tray.py" --tray',
                        r'pythonw.exe E:\FlowShift-0.7.1-dev.6-usb\src\python\tray.py --tray',
                        r'python.exe "C:\Program Files\FlowShift\src\python\overlay_host.py"'):
            self.assertRegex(command, re.compile(python_pattern, re.I))
        self.assertNotRegex(r"python.exe C:\tools\mytray.py", re.compile(python_pattern, re.I))
        installer = re.search(r"\$InstallerCommandPattern = '([^']+)'", INSTALLER).group(1)
        self.assertRegex(r'powershell -File "C:\Users\v\AppData\Local\Temp\is-1\FlowShift\install_flowshift.ps1"',
                         re.compile(installer.replace("(?i)", ""), re.I))

    def test_folder_move_waits_names_lockers_and_stops_only_flowshift(self):
        body = function(INSTALLER, "Move-InstallDirAside")
        self.assertIn("$FolderReleaseTimeoutSec", body)
        self.assertIn("Get-InstallDirLockers", body)
        self.assertIn("files held by:", body)
        self.assertIn("msedgewebview2.exe", body)
        self.assertIn("still held by:", body)
        lockers = function(INSTALLER, "Get-InstallDirLockers")
        self.assertIn("RmGetList", lockers)
        self.assertIn("Select-Object -First 4000", lockers)

    def test_failure_logs_what_still_runs_and_repeat_runs_stay_safe(self):
        fail = function(INSTALLER, "Fail")
        self.assertIn("Write-FlowShiftRunState -State (Get-FlowShiftRunState) -When 'at the failure'", fail)
        self.assertIn("Get-Command Get-FlowShiftRunState", fail)
        # Nothing running: the run goes on without waiting.
        body = function(INSTALLER, "Stop-RunningFlowShift")
        self.assertIn("'no FlowShift is running'", body)

    def test_marker_says_how_the_manual_install_was_started(self):
        self.assertIn("[ValidateSet('script', 'setup')][string]$InstalledBy = 'script'", INSTALLER)
        self.assertIn("installed_by = $(if ($script:UsbPackage) { 'usb' } else { $InstalledBy })", INSTALLER)
        self.assertIn("UpdateArgument := '-InstalledBy setup';", SETUP)
        self.assertIn("UpdateArgument := '-FlowUpdate';", SETUP)


if __name__ == "__main__":
    unittest.main()
