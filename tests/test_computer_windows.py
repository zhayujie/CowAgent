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
    wechat = AppRef("shell:AppsFolder\\Tencent.WeChat", exe=r"C:\Program Files\Tencent\WeChat\WeChat.exe")
    notes = AppRef("shell:AppsFolder\\Microsoft.WindowsNotepad_8wekyb3d8bbwe!App",
                   family="Microsoft.WindowsNotepad_8wekyb3d8bbwe")
    apps = [("Google Chrome", chrome), ("微信", wechat), ("记事本", notes), ("Chrome Remote Desktop", AppRef("x"))]
    assert windows.pick_app("微信", apps) == (wechat, "微信")
    assert windows.pick_app("chrome", apps) == (chrome, "Google Chrome")
    assert windows.pick_app("wechat.exe", apps) == (wechat, "微信")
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
    by_id = windows.start_app_ref("Tencent.WeChat", folders.get, {"微信": r"C:\WeChat\WeChat.exe"}, "微信")
    assert by_id.exe == r"C:\WeChat\WeChat.exe" and not by_id.family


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
    weixin = AppRef("Weixin.exe", exe="Weixin.exe", name="微信")
    monkeypatch.setattr(windows, "_tray_window", lambda ref: 2949690)
    monkeypatch.setattr(windows, "running_app", lambda ref: None)
    assert windows.in_tray(weixin)
    monkeypatch.setattr(windows, "running_app", lambda ref: 30712)
    assert not windows.in_tray(weixin)
    monkeypatch.setattr(windows, "running_app", lambda ref: None)
    monkeypatch.setattr(windows, "_tray_window", lambda ref: None)
    assert not windows.in_tray(weixin)


def test_only_a_hidden_window_titled_with_the_apps_name_is_taken_for_its_main_window(monkeypatch):
    import types

    windows_ = {  # hwnd: (title, visible, size, pid, cloaked)
        1: ("WxTrayIconMessageWindow", False, (1280, 960), 30712, False),
        2: ("微信", False, (1342, 902), 30712, True),
        3: ("微信", False, (1342, 902), 4242, False),
        4: ("微信", True, (900, 600), 30712, False),
        5: ("微信", True, (800, 500), 30712, True),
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
    monkeypatch.setattr(windows, "app_matches", lambda pid, ref: pid == 30712)

    assert windows._tray_window(AppRef("Weixin.exe", exe="Weixin.exe", name="微信")) == 2
    assert windows._tray_window(AppRef("Weixin.exe", exe="Weixin.exe")) is None
    del windows_[2]
    # Shown from outside but still cloaked: the app has not brought it back.
    assert windows._tray_window(AppRef("Weixin.exe", exe="Weixin.exe", name="微信")) == 5
    del windows_[5]
    assert windows._tray_window(AppRef("Weixin.exe", exe="Weixin.exe", name="微信")) is None
