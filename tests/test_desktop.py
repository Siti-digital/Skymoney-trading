"""Closing the window hides it, Quit ends the program, and starting with Windows is your choice."""

import subprocess
import sys
import time
import types

import pytest

from skymoney import desktop


class Form:
    def __init__(self):
        self.hidden, self.closed = False, False

    def Hide(self):
        self.hidden = True


@pytest.fixture
def tray(monkeypatch):
    t = desktop.Tray.__new__(desktop.Tray)
    t._forms = types.SimpleNamespace(CloseReason=types.SimpleNamespace(UserClosing="user"), ToolTipIcon=types.SimpleNamespace(Info=1))
    t._form, t._leaving, t._sent, t.said = Form(), False, [], []
    t.icon = types.SimpleNamespace(Visible=True, Dispose=lambda: None, ShowBalloonTip=lambda *a: t.said.append(a[1]))
    return t


def close(tray, reason="user"):
    event = types.SimpleNamespace(CloseReason=reason, Cancel=False)
    tray._closing(None, event)
    return event.Cancel


def test_the_cross_only_hides_the_window_and_says_so_once(tray):
    assert close(tray) and tray._form.hidden and tray.icon
    close(tray)
    assert len(tray.said) == 1


def test_quit_and_a_windows_shutdown_really_end_it(tray):
    assert not close(tray, "shutdown") and tray.icon is None
    tray.icon, tray._leaving = types.SimpleNamespace(Visible=True, Dispose=lambda: None), True
    assert not close(tray) and tray.icon is None


def test_without_an_icon_closing_ends_the_program(tray):
    tray.icon = None
    assert not close(tray) and not tray._form.hidden


class Registry:
    """A pretend registry, so that no test touches the real one."""
    HKEY_CURRENT_USER, REG_SZ = "HKCU", 1

    def __init__(self):
        self.values = {}

    def OpenKey(self, *a):
        return self
    CreateKey = OpenKey

    def __enter__(self):
        return self

    def __exit__(self, *a):
        pass

    def QueryValueEx(self, key, name):
        if name not in self.values:
            raise FileNotFoundError
        return self.values[name], 1

    def SetValueEx(self, key, name, _, kind, value):
        self.values[name] = value

    def DeleteValue(self, key, name):
        if self.values.pop(name, None) is None:
            raise FileNotFoundError


def test_starting_with_windows_is_only_for_the_finished_program(monkeypatch):
    reg = Registry()
    monkeypatch.setitem(sys.modules, "winreg", reg)
    monkeypatch.setattr(desktop, "WINDOWS", True)
    monkeypatch.setattr(sys, "frozen", False, raising=False)
    with pytest.raises(ValueError):
        desktop.start_with_windows(True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", r"C:\My Apps\Skymoney.exe")
    assert not desktop.starts_with_windows()
    desktop.start_with_windows(True)
    assert reg.values == {"Skymoney": r'"C:\My Apps\Skymoney.exe" --hidden'} and desktop.starts_with_windows()
    desktop.start_with_windows(False)
    desktop.start_with_windows(False)
    assert not reg.values and not desktop.starts_with_windows()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows only")
def test_quitting_ends_the_program_at_once_and_keeps_the_log(tmp_path):
    code = """if True:
        import logging, sys, threading, time
        from skymoney import desktop
        logging.basicConfig(filename=sys.argv[1])
        threading.Thread(target=time.sleep, args=(60,)).start()  # work that would hold up a normal end
        logging.warning("last words"); print("done")
        desktop.end(3)"""
    began = time.monotonic()
    p = subprocess.run([sys.executable, "-c", code, str(tmp_path / "log")], capture_output=True, text=True, timeout=30)
    assert p.returncode == 3 and p.stdout.strip() == "done" and time.monotonic() - began < 20
    assert "last words" in (tmp_path / "log").read_text()
