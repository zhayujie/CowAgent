# encoding:utf-8
"""What the Windows platform module decides on its own: roles, keys and which app is which.
The calls into Windows themselves only run there."""

from agent.tools.computer import windows
from agent.tools.computer.windows import AppRef


def test_control_types_map_to_the_roles_the_element_list_uses():
    assert windows.role_of(50000, None) == ("AXButton", "")
    assert windows.role_of(50004, None, is_password=True) == ("AXTextField", "AXSecureTextField")
    assert windows.role_of(50007, None) == ("AXRow", "")
    assert windows.role_of(50011, 50010) == ("AXMenuBarItem", "")
    # Panes and groups are walked, never listed, so they keep no text for themselves.
    assert windows.role_of(50033, None) == ("AXPane", "")
    assert windows.role_of(50026, None) == ("AXPane", "")
    # A web page is a document; only a text editor's document is a field.
    assert windows.role_of(50030, None) == ("AXPane", "")
    assert windows.role_of(50030, None, text_editor=True) == ("AXTextArea", "")


def test_title_bar_buttons_are_window_buttons():
    assert windows.role_of(50000, 50037, automation_id="Close") == ("AXButton", "AXCloseButton")
    assert windows.role_of(50000, 50037, name="Minimize") == ("AXButton", "AXMinimizeButton")
    assert windows.role_of(50000, 50037, name="关闭") == ("AXButton", "")
    assert windows.role_of(50000, None, automation_id="Close") == ("AXButton", "")
    assert windows.role_of(50010, 50037)[0] == "AXUnknown"


def test_keys_take_windows_names_and_mac_shortcuts_mean_ctrl():
    assert windows.parse_keys("enter") == (0x0D, 0)
    assert windows.parse_keys("ctrl+shift+t") == (0x54, windows.CTRL | windows.SHIFT)
    assert windows.parse_keys("cmd+a") == windows.parse_keys("ctrl+a")
    assert windows.parse_keys("alt+f4") == (0x73, windows.ALT)
    assert windows.parse_keys("win+d") == (0x44, windows.WIN)
    assert windows.parse_keys("delete") == (0x2E, 0)
    assert windows.parse_keys("hyper+a") is None
    assert windows.parse_keys("ctrl+nope") is None


def test_apps_are_found_by_name_then_executable_then_part_of_the_name():
    chrome = AppRef("chrome.lnk", exe=r"C:\Program Files\Google\Chrome\Application\chrome.exe")
    chatter = AppRef("shell:AppsFolder\\Example.Chatter", exe=r"C:\Program Files\Example\Chatter\Chatter.exe")
    notes = AppRef("shell:AppsFolder\\Microsoft.WindowsNotepad_8wekyb3d8bbwe!App",
                   family="Microsoft.WindowsNotepad_8wekyb3d8bbwe")
    apps = [("Google Chrome", chrome), ("畅聊", chatter), ("记事本", notes), ("Chrome Remote Desktop", AppRef("x"))]
    assert windows.pick_app("畅聊", apps) == (chatter, "畅聊")
    assert windows.pick_app("chrome", apps) == (chrome, "Google Chrome")
    assert windows.pick_app("chatter.exe", apps) == (chatter, "畅聊")
    assert windows.pick_app("Remote", apps)[1] == "Chrome Remote Desktop"
    assert windows.pick_app("nothing", apps) is None
    assert windows.pick_app("", apps) is None


def test_start_menu_entries_say_how_to_tell_their_process():
    folders = {"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}": r"C:\Windows\System32"}
    packaged = windows.start_app_ref("Microsoft.WindowsCalculator_8wekyb3d8bbwe!App", folders.get, {}, "Calculator")
    assert packaged.family == "Microsoft.WindowsCalculator_8wekyb3d8bbwe"
    assert packaged.target == "shell:AppsFolder\\Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"
    in_folder = windows.start_app_ref("{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\\notepad.exe", folders.get, {}, "Notepad")
    assert in_folder.exe == r"C:\Windows\System32\notepad.exe"
    lnk = r"C:\ProgramData\Microsoft\Windows\Start Menu\Programs\畅聊\畅聊.lnk"
    shortcuts = {"畅聊": (lnk, r"D:\Chatter\Chatter.exe")}
    by_id = windows.start_app_ref("Example.Chatter", folders.get, shortcuts, "畅聊")
    assert by_id.exe == r"D:\Chatter\Chatter.exe" and not by_id.family
    # Started from its shortcut, not its bare executable, so a running copy is brought up.
    assert by_id.target == lnk
    by_path = windows.start_app_ref(r"D:\Chatter\Chatter.exe", folders.get, shortcuts, "畅聊")
    assert by_path == AppRef(lnk, exe=r"D:\Chatter\Chatter.exe")
    assert windows.start_app_ref(r"D:\Tools\tool.exe", folders.get, shortcuts, "Tool").target == \
        "shell:AppsFolder\\D:\\Tools\\tool.exe"
    assert windows.start_app_ref("Microsoft.WindowsCalculator_8wekyb3d8bbwe!App", folders.get,
                                 {"calculator": (lnk, "x.exe")}, "Calculator").target.startswith("shell:")


def test_a_process_belongs_to_an_app_by_its_executable_or_the_apps_own_folder():
    system = r"C:\Windows"
    discord = r"C:\Users\me\AppData\Local\Discord\Update.exe"
    assert windows._same_app(r"C:\Users\me\AppData\Local\Discord\app-1.0\Discord.exe", discord, system)
    assert windows._same_app(r"c:\program files\chrome\CHROME.EXE", r"C:\Program Files\Chrome\chrome.exe", system)
    assert not windows._same_app(r"C:\Users\me\AppData\Local\Other\other.exe", discord, system)
    # Every system tool lives in the Windows folder: there only the same executable counts.
    notepad = r"C:\Windows\System32\notepad.exe"
    assert windows._same_app(notepad, notepad, system)
    assert not windows._same_app(r"C:\Windows\System32\cmd.exe", notepad, system)
    assert not windows._same_app("", notepad, system)



def test_the_first_open_waits_for_the_apps_and_later_ones_do_not(monkeypatch):
    import threading

    notepad = [("Notepad", AppRef("notepad.exe", exe="notepad.exe"))]
    paint = [("Paint", AppRef("mspaint.exe", exe="mspaint.exe"))]
    reads, release = [notepad, paint], threading.Event()
    calls = []

    def read():
        calls.append(1)
        if len(calls) > 1:
            release.wait(5)
        return reads[len(calls) - 1]

    monkeypatch.setattr(windows, "_APPS", {"at": 0.0, "list": [], "loading": None})
    monkeypatch.setattr(windows, "_read_apps", read)

    assert windows._installed_apps() == notepad and len(calls) == 1
    assert windows._installed_apps() == notepad and len(calls) == 1

    # Once stale, the list read before is answered while it is read again.
    windows._APPS["at"] -= windows._APPS_KEEP_S + 1
    assert windows._installed_apps() == notepad
    release.set()
    windows._APPS["loading"].join(5)
    assert windows._installed_apps() == paint and len(calls) == 2


def test_an_app_is_in_the_tray_only_while_it_has_no_window_up(monkeypatch):
    chatter = AppRef("Chatter.exe", exe="Chatter.exe", name="畅聊")
    monkeypatch.setattr(windows, "_tray_window", lambda ref: 2949690)
    monkeypatch.setattr(windows, "_window_pid", lambda hwnd: 5100 if hwnd == 2949690 else 0)
    monkeypatch.setattr(windows, "running_app", lambda ref: None)
    assert windows.in_tray(chatter) == 5100
    monkeypatch.setattr(windows, "running_app", lambda ref: 5100)
    assert windows.in_tray(chatter) is None
    monkeypatch.setattr(windows, "running_app", lambda ref: None)
    monkeypatch.setattr(windows, "_tray_window", lambda ref: None)
    assert windows.in_tray(chatter) is None


def test_a_shortcut_is_started_by_the_shell_and_anything_else_directly(monkeypatch):
    import types

    started = []
    monkeypatch.setattr(windows, "running_app", lambda ref: None)
    monkeypatch.setattr(windows.subprocess, "Popen", lambda args, **kw: started.append(("shell", args[1])))
    monkeypatch.setattr(windows, "os", types.SimpleNamespace(startfile=lambda target: started.append(("direct", target))),
                        raising=False)
    assert windows.launch(AppRef(r"C:\Start Menu\畅聊.lnk"))
    assert windows.launch(AppRef("shell:AppsFolder\\Example.Chatter"))
    assert started == [("shell", r"C:\Start Menu\畅聊.lnk"), ("direct", "shell:AppsFolder\\Example.Chatter")]


def test_only_other_processes_of_the_same_executable_are_asked_to_close(monkeypatch):
    import types

    exe = r"D:\Chatter\Chatter.exe"
    paths = {5100: exe, 6200: exe, 7300: r"D:\Chatter\ChatterHelper.exe"}
    shown = [types.SimpleNamespace(hwnd=pid * 10, pid=pid, main=True) for pid in paths]
    shown.append(types.SimpleNamespace(hwnd=1, pid=6200, main=False))
    closed = []
    monkeypatch.setattr(windows, "_windows", lambda minimized=False: shown)
    monkeypatch.setattr(windows, "process_path", lambda pid: paths.get(pid, ""))
    monkeypatch.setattr(windows, "user32", types.SimpleNamespace(
        PostMessageW=lambda hwnd, msg, w, l: closed.append((hwnd, msg))), raising=False)
    assert windows.close_other_copies(5100) == 1
    assert closed == [(62000, windows._WM_CLOSE)]


def test_an_app_started_from_its_shortcut_can_be_asked_back_from_the_tray():
    assert windows.starts_from_shortcut(AppRef(r"C:\ProgramData\Start Menu\Programs\畅聊.LNK"))
    assert not windows.starts_from_shortcut(AppRef("shell:AppsFolder\\D:\\Chatter\\Chatter.exe"))
    assert not windows.starts_from_shortcut(AppRef(r"D:\Chatter\Chatter.exe"))


def test_only_a_hidden_window_titled_with_the_apps_name_is_taken_for_its_main_window(monkeypatch):
    import types

    windows_ = {  # hwnd: (title, visible, size, pid, cloaked)
        1: ("TrayIconMessageWindow", False, (1280, 960), 5100, False),
        2: ("畅聊", False, (1342, 902), 5100, True),
        3: ("畅聊", False, (1342, 902), 4242, False),
        4: ("畅聊", True, (900, 600), 5100, False),
        5: ("畅聊", True, (800, 500), 5100, True),
    }
    monkeypatch.setattr(windows, "_WNDENUMPROC", lambda visit: visit, raising=False)
    monkeypatch.setattr(windows, "user32", types.SimpleNamespace(
        EnumWindows=lambda visit, _: [visit(hwnd, 0) for hwnd in windows_],
        IsWindowVisible=lambda hwnd: windows_[hwnd][1],
        GetWindow=lambda hwnd, cmd: 0,
        GetWindowLongW=lambda hwnd, index: 0), raising=False)
    monkeypatch.setattr(windows, "_window_text", lambda hwnd: windows_[hwnd][0])
    monkeypatch.setattr(windows, "_frame", lambda hwnd: (0.0, 0.0) + tuple(float(v) for v in windows_[hwnd][2]))
    monkeypatch.setattr(windows, "_window_pid", lambda hwnd: windows_[hwnd][3])
    monkeypatch.setattr(windows, "_cloaked", lambda hwnd: windows_[hwnd][4])
    monkeypatch.setattr(windows, "app_matches", lambda pid, ref: pid == 5100)

    assert windows._tray_window(AppRef("Chatter.exe", exe="Chatter.exe", name="畅聊")) == 2
    assert windows._tray_window(AppRef("Chatter.exe", exe="Chatter.exe")) is None
    del windows_[2]
    # Shown from outside but still cloaked: the app has not brought it back.
    assert windows._tray_window(AppRef("Chatter.exe", exe="Chatter.exe", name="畅聊")) == 5
    del windows_[5]
    assert windows._tray_window(AppRef("Chatter.exe", exe="Chatter.exe", name="畅聊")) is None
