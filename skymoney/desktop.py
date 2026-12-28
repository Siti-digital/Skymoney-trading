"""How Skymoney lives on the desktop: the icon beside the Windows clock, Windows
notifications, opening a running copy again, and starting with Windows.

Closing the window only hides it, so prices, stop losses and the automation keep
working. Quit in the icon's menu is what really stops the program.
"""

from __future__ import annotations

import hashlib
import logging
import subprocess
import sys
import threading
from contextlib import contextmanager
from xml.sax.saxutils import escape

from . import APP_NAME, db
from .paths import data_dir

log = logging.getLogger("skymoney")
WINDOWS = sys.platform == "win32"
RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
HIDDEN = "--hidden"  # start as an icon only, as Windows does after sign-in
APP_ID = "Skymoney.Desktop"  # the name Windows files our notifications under


class Tray:
    """The icon, its menu, and what closing the window means while it is there."""

    def __init__(self, window, status, risk):
        """`status()` is one line for the menu. `risk()` names what would be left unguarded by quitting."""
        self.window, self._status, self._risk = window, status, risk
        self.icon = self._form = None
        self._leaving, self._sent = False, []
        window.events.before_show += self._attach  # runs on the window's own thread, once the window exists

    def _attach(self) -> None:
        import System.Windows.Forms as Forms
        try:
            self._forms, self._form = Forms, self.window.native
            menu = Forms.ContextMenuStrip()
            head, status, leave = Forms.ToolStripMenuItem(f"Open {APP_NAME}"), Forms.ToolStripMenuItem(""), Forms.ToolStripMenuItem(f"Quit {APP_NAME}")
            status.Enabled = False
            head.Click += lambda *_: self.show()
            leave.Click += lambda *_: self.leave()
            for item in (head, status, Forms.ToolStripSeparator(), leave):
                menu.Items.Add(item)

            def opening(*_):
                try:
                    status.Text = self._status()
                except Exception:
                    status.Text = "Running"
            menu.Opening += opening
            icon = Forms.NotifyIcon()
            icon.Icon, icon.Text, icon.ContextMenuStrip = self._form.Icon, APP_NAME, menu
            icon.MouseClick += lambda _, e: self.show() if e.Button == Forms.MouseButtons.Left else None
            icon.BalloonTipClicked += lambda *_: self.show("automation")
            icon.Visible = True
            self.icon = icon
            self._form.FormClosing += self._closing
        except Exception as exc:  # without the icon, closing the window must go on ending the program
            log.warning("No icon beside the clock: %s", type(exc).__name__)
            self.icon = None

    def _closing(self, _, event) -> None:
        """Hide instead of ending, but never stand in the way of Windows shutting down."""
        if self.icon is None or self._leaving or event.CloseReason != self._forms.CloseReason.UserClosing:
            self._remove()
            return
        event.Cancel = True
        self._form.Hide()
        if not db.cache_get("tray_told", float("inf")):
            db.cache_put("tray_told", True)
            self._balloon(f"{APP_NAME} is still running", "It keeps working from this icon. To stop it completely, right-click the icon and choose Quit.")

    def _remove(self) -> None:
        icon, self.icon = self.icon, None
        if icon is not None:
            icon.Visible = False
            icon.Dispose()

    def _run(self, work) -> None:
        """Do something on the window's thread, without waiting for it."""
        if self._form is None or self.icon is None:
            return
        import System
        try:
            self._form.BeginInvoke(System.Action(work))
        except Exception as exc:  # the window is just closing
            log.warning("Desktop: %s", type(exc).__name__)

    def show(self, page: str = "") -> None:
        def work():
            if self._form.WindowState == self._forms.FormWindowState.Minimized:
                self._form.WindowState = self._forms.FormWindowState.Normal
            self._form.Show()
            self._form.Activate()
        self._run(work)
        if page:
            threading.Thread(target=lambda: self.window.run_js(f"go({page!r})"), daemon=True).start()

    def notify(self, title: str, text: str) -> None:
        """A Windows notification that stays in the notification centre. A click opens the automation page."""
        def work():
            try:
                self._sent = [*self._sent[-20:], toast(title, text, lambda: self.show("automation"))]  # kept, or its click is forgotten
            except Exception as exc:
                log.warning("Windows notification: %s", type(exc).__name__)
                self._balloon(title, text)
        self._run(work)

    def _balloon(self, title: str, text: str) -> None:
        if self.icon is not None:
            self.icon.ShowBalloonTip(10_000, title[:63], text[:250] or " ", self._forms.ToolTipIcon.Info)

    def leave(self) -> None:
        """Quit: the only way to end the program while the icon is there."""
        def work():
            risk = self._risk()
            if risk:
                box = self._forms.MessageBox
                answer = box.Show(f"{risk}\n\nQuit anyway?", APP_NAME, self._forms.MessageBoxButtons.YesNo, self._forms.MessageBoxIcon.Warning, self._forms.MessageBoxDefaultButton.Button2)
                if answer != self._forms.DialogResult.Yes:
                    return
            self._leaving = True
            self._form.Close()
        self._run(work)


def toast(title: str, text: str, clicked=None):
    """Show one through Windows' own notification service."""
    import winreg

    import System
    from System.Linq import Expressions
    find = lambda name, home: System.Type.GetType(f"{name}, {home}, ContentType=WindowsRuntime", True)  # noqa: E731
    pack, home = System.Array[System.Object], "Windows.UI.Notifications"
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"Software\Classes\AppUserModelId\{APP_ID}") as key:
        winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, APP_NAME)
    page = find("Windows.Data.Xml.Dom.XmlDocument", "Windows.Data.Xml.Dom")
    doc = System.Activator.CreateInstance(page)
    page.GetMethod("LoadXml", System.Array[System.Type]([System.String])).Invoke(doc, pack([
        f"<toast><visual><binding template='ToastGeneric'><text>{escape(title[:100])}</text><text>{escape(text[:400])}</text></binding></visual></toast>"]))
    kind = find(f"{home}.ToastNotification", home)
    made = System.Activator.CreateInstance(kind, pack([doc]))
    if clicked:
        add = kind.GetMethod("add_Activated")
        shape = add.GetParameters()[0].ParameterType
        inputs = [Expressions.Expression.Parameter(p.ParameterType) for p in shape.GetMethod("Invoke").GetParameters()]
        call = Expressions.Expression.Invoke(Expressions.Expression.Constant(System.Action(clicked)))
        add.Invoke(made, pack([Expressions.Expression.Lambda(shape, call, inputs).Compile()]))
    sender = find(f"{home}.ToastNotificationManager", home).GetMethod("CreateToastNotifier", System.Array[System.Type]([System.String])).Invoke(None, pack([APP_ID]))
    sender.GetType().GetMethod("Show").Invoke(sender, pack([made]))
    return made


def tray(window, status, risk) -> Tray | None:
    return Tray(window, status, risk) if WINDOWS else None


# ---------- a second start opens the copy that is already running ----------

def _event_name() -> str:
    return "Local\\Skymoney-" + hashlib.sha256(str(data_dir()).lower().encode()).hexdigest()[:16]


def _kernel():
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateEventW.restype = k.OpenEventW.restype = ctypes.c_void_p
    k.CreateEventW.argtypes = (ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p)
    k.OpenEventW.argtypes = (ctypes.c_uint, ctypes.c_int, ctypes.c_wchar_p)
    k.SetEvent.argtypes = k.CloseHandle.argtypes = (ctypes.c_void_p,)
    k.WaitForSingleObject.argtypes = (ctypes.c_void_p, ctypes.c_uint)
    return k


def wake() -> bool:
    """Ask the running copy to show its window. False when none is listening."""
    if not WINDOWS:
        return False
    import ctypes
    k = _kernel()
    handle = k.OpenEventW(0x0002, 0, _event_name())  # the right to signal, nothing else
    if not handle:
        return False
    ctypes.windll.user32.AllowSetForegroundWindow(-1)  # only the program just started may hand over the front
    done = bool(k.SetEvent(handle))
    k.CloseHandle(handle)
    return done


def listen(stop: threading.Event, show) -> None:
    """Show the window whenever a second copy is started."""
    if not WINDOWS:
        return
    k = _kernel()
    handle = k.CreateEventW(None, 0, 0, _event_name())
    if not handle:
        return

    def loop():
        while not stop.is_set():
            if k.WaitForSingleObject(handle, 1000) == 0:
                show()
        k.CloseHandle(handle)
    threading.Thread(target=loop, daemon=True).start()


# ---------- starting with Windows ----------

def can_start_with_windows() -> bool:
    return WINDOWS and bool(getattr(sys, "frozen", False))  # only the finished program has a fixed place


def _command() -> str:
    return subprocess.list2cmdline([sys.executable, HIDDEN])


def starts_with_windows() -> bool:
    if not can_start_with_windows():
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN) as key:
            return winreg.QueryValueEx(key, APP_NAME)[0] == _command()
    except OSError:
        return False


def start_with_windows(on: bool) -> None:
    """An entry in your own Windows account, the same place Task Manager lists under Startup apps."""
    if not can_start_with_windows():
        raise ValueError("Only the Windows app can start with Windows")
    import winreg
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN) as key:
        if on:
            winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, _command())
        else:
            try:
                winreg.DeleteValue(key, APP_NAME)
            except FileNotFoundError:
                pass


@contextmanager
def awake():
    """Keep the computer from falling asleep during a long piece of work. The screen may still switch off."""
    if not WINDOWS:
        yield
        return
    import ctypes
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    try:
        yield
    finally:
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)


def end(code: int) -> None:
    """End the program now. Windows and .NET would take many seconds to unwind it, and until
    then a new start would find it "already running". Nothing is lost: the window has cleaned
    up after itself, and every record is on disk before the step it describes."""
    logging.shutdown()
    for out in (sys.stdout, sys.stderr):
        if out is not None:
            out.flush()
    if not WINDOWS:
        sys.exit(code)
    import ctypes
    k = ctypes.WinDLL("kernel32")
    k.GetCurrentProcess.restype, k.TerminateProcess.argtypes = ctypes.c_void_p, (ctypes.c_void_p, ctypes.c_uint)
    k.TerminateProcess(k.GetCurrentProcess(), code)
