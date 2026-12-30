import sys
import os
import time
import ctypes
import threading
import subprocess

from pathlib import Path
from ctypes import wintypes

sys.coinit_flags = 2

import comtypes
import comtypes.client

from comtypes.automation import VARIANT
from pywinauto import Desktop
from pywinauto.keyboard import send_keys


# ==================================================
# 基本設定
# ==================================================

ROOT = Path(__file__).resolve().parent.parent
EXTENSION_PATH = ROOT / "ChromeExtension"

EXTENSION_ID = "abdamnlmiojjinkiahoplonedihhldla"

OBJID_CLIENT = 0xFFFFFFFC

ROLE_BUTTON = 43
ROLE_CHECKBOX = 44
STATE_CHECKED = 0x10

LOAD_NAMES = {
    "載入未封裝項目",
    "加载已解压的扩展程序",
    "Load unpacked"
}

DEVELOPER_NAMES = {
    "開發人員模式",
    "开发者模式",
    "Developer mode"
}

CHROME_TITLES = (
    "擴充功能 - Google Chrome",
    "扩展程序 - Google Chrome",
    "Extensions - Google Chrome"
)

DIALOG_TITLES = {
    "選取擴充功能目錄",
    "选择扩展程序目录",
    "Select the extension directory"
}

user32 = ctypes.windll.user32

user32.GetForegroundWindow.restype = wintypes.HWND

user32.IsWindow.argtypes = [wintypes.HWND]
user32.IsWindow.restype = wintypes.BOOL


# ==================================================
# MSAA 初始化
# ==================================================

comtypes.client.GetModule("oleacc.dll")

from comtypes.gen.Accessibility import IAccessible

oleacc = ctypes.OleDLL("oleacc.dll")

oleacc.AccessibleObjectFromWindow.argtypes = [
    wintypes.HWND,
    wintypes.DWORD,
    ctypes.POINTER(comtypes.GUID),
    ctypes.POINTER(ctypes.POINTER(IAccessible))
]

oleacc.AccessibleObjectFromWindow.restype = ctypes.HRESULT

oleacc.AccessibleChildren.argtypes = [
    ctypes.POINTER(IAccessible),
    ctypes.c_long,
    ctypes.c_long,
    ctypes.POINTER(VARIANT),
    ctypes.POINTER(ctypes.c_long)
]

oleacc.AccessibleChildren.restype = ctypes.HRESULT


# ==================================================
# Chrome 視窗與導航
# ==================================================

def find_chrome_exe():

    for key in (
        "PROGRAMFILES",
        "PROGRAMFILES(X86)",
        "LOCALAPPDATA"
    ):

        base = os.environ.get(key)

        if not base:
            continue

        path = (
            Path(base)
            / "Google"
            / "Chrome"
            / "Application"
            / "chrome.exe"
        )

        if path.is_file():
            return path

    raise FileNotFoundError("找不到 Chrome")


def get_chrome_windows():

    desktop = Desktop(backend="win32")

    return [
        window
        for window in desktop.windows(
            class_name="Chrome_WidgetWin_1",
            visible_only=True
        )
        if "Google Chrome" in window.window_text()
    ]


def check_foreground(hwnd):

    if user32.GetForegroundWindow() != hwnd:

        raise RuntimeError(
            "Chrome 已失去焦點，停止自動輸入"
        )


def tab_snapshot(hwnd):
    """Return browser tab identities, not webpage controls; fail closed."""
    window = Desktop(backend="uia").window(handle=hwnd)
    groups = []
    for strip in window.descendants(control_type="Tab"):
        tabs = strip.children(control_type="TabItem")
        if not tabs:
            continue
        identities = [tuple(tab.element_info.runtime_id) for tab in tabs]
        selected = [identity for tab, identity in zip(tabs, identities)
                    if tab.iface_selection_item.CurrentIsSelected]
        if len(selected) == 1 and len(set(identities)) == len(identities):
            groups.append((set(identities), selected[0]))
    if len(groups) != 1:
        raise RuntimeError("無法唯一辨識 Chrome 分頁列")
    return groups[0]


def close_install_tab(window, identity, report):
    """Close only the newly created, still-selected extension tab."""
    try:
        if identity is None:
            raise RuntimeError("未能取得新分頁的識別資訊")
        hwnd = window.handle
        check_foreground(hwnd)
        if not window.window_text().startswith(CHROME_TITLES):
            raise RuntimeError("目前不是擴充功能頁面")
        tabs, selected = tab_snapshot(hwnd)
        if selected != identity or len(tabs) < 2:
            raise RuntimeError("分頁已切換或只剩最後一個分頁")
        check_foreground(hwnd)
        if not window.window_text().startswith(CHROME_TITLES):
            raise RuntimeError("頁面已變更")
        send_keys("^w")
        report("已送出關閉安裝分頁指令。")
    except Exception as error:
        report(f"為避免誤關分頁，保留 Chrome 頁面：{error}")


def navigate_internal_page(hwnd, url):
    """Set the focused Chrome address bar in one operation when supported.

    Fall back to fast keyboard input without changing the system clipboard.
    """
    check_foreground(hwnd)
    send_keys("^l", pause=0)
    time.sleep(0.12)
    check_foreground(hwnd)
    try:
        from pywinauto.uia_defines import IUIA
        from pywinauto.uia_element_info import UIAElementInfo
        from pywinauto.controls.uiawrapper import UIAWrapper
        focused = UIAWrapper(UIAElementInfo(IUIA().iuia.GetFocusedElement()))
        if (focused.element_info.control_type != "Edit"
                or focused.top_level_parent().handle != hwnd):
            raise RuntimeError("無法確認網址列焦點")
        check_foreground(hwnd)
        focused.iface_value.SetValue(url)
        if focused.iface_value.CurrentValue != url:
            raise RuntimeError("網址列內容驗證失敗")
    except Exception:
        check_foreground(hwnd)
        send_keys("^l", pause=0)
        check_foreground(hwnd)
        send_keys(url, pause=0.001)
    check_foreground(hwnd)
    send_keys("{ENTER}", pause=0)


def open_extensions_page():

    windows = get_chrome_windows()

    if not windows:

        print("[等待] 啟動 Chrome")

        subprocess.Popen([
            str(find_chrome_exe())
        ])

        deadline = time.monotonic() + 20

        while time.monotonic() < deadline:

            windows = get_chrome_windows()

            if windows:
                break

            time.sleep(0.5)

    if not windows:
        raise RuntimeError("找不到 Chrome 視窗")

    # Never choose an arbitrary profile when multiple windows exist.
    foreground = user32.GetForegroundWindow()
    window = next((w for w in windows if w.handle == foreground), None)
    if window is None:
        if len(windows) != 1:
            raise RuntimeError("有多個 Chrome 視窗，請使用手動安裝以選擇正確的個人資料。")
        window = windows[0]
    hwnd = window.handle
    if window.is_minimized():
        window.restore()
    print(f"[OK] 找到 Chrome：{window.window_text()}")

    window.set_focus()

    check_foreground(hwnd)

    # 開啟新分頁，記錄原有分頁以避免誤關。
    try:
        before, _ = tab_snapshot(hwnd)
    except Exception:
        before = None
    send_keys("^t")
    time.sleep(1)

    check_foreground(hwnd)

    navigate_internal_page(hwnd, "chrome://extensions/")

    print("[OK] 已送出導航指令")

    deadline = time.monotonic() + 20

    while time.monotonic() < deadline:

        if window.window_text().startswith(
            CHROME_TITLES
        ):

            print("[OK] 已開啟擴充功能頁面")
            identity = None
            if before is not None:
                try:
                    after, selected = tab_snapshot(hwnd)
                    if before.issubset(after) and after - before == {selected}:
                        identity = selected
                except Exception:
                    pass
            return window, identity

        time.sleep(0.5)

    raise RuntimeError(
        "無法確認擴充功能頁面已開啟"
    )


# ==================================================
# MSAA 元件搜尋
# ==================================================

def get_accessible(hwnd):

    accessible = ctypes.POINTER(IAccessible)()

    oleacc.AccessibleObjectFromWindow(
        hwnd,
        OBJID_CLIENT,
        ctypes.byref(IAccessible._iid_),
        ctypes.byref(accessible)
    )

    return accessible


def find_control(obj, names, role=None, depth=0):

    if depth > 40:
        return None

    def matches(target, child_id):

        try:

            name = target.accName(child_id)
            actual_role = target.accRole(child_id)

            return (
                name in names
                and (
                    role is None
                    or actual_role == role
                )
            )

        except Exception:
            return False

    if matches(obj, 0):
        return obj, 0

    try:

        total = obj.accChildCount

        if total <= 0:
            return None

        children = (VARIANT * total)()
        obtained = ctypes.c_long()

        oleacc.AccessibleChildren(
            obj,
            0,
            total,
            children,
            ctypes.byref(obtained)
        )

        for i in range(obtained.value):

            child = children[i].value

            if isinstance(child, int):

                if matches(obj, child):
                    return obj, child

            elif child is not None:

                try:

                    accessible = child.QueryInterface(
                        IAccessible
                    )

                    result = find_control(
                        accessible,
                        names,
                        role,
                        depth + 1
                    )

                    if result is not None:
                        return result

                except Exception:
                    continue

    except Exception:
        pass

    return None


def wait_control(hwnd, names, role=None, timeout=20):

    deadline = time.monotonic() + timeout

    while time.monotonic() < deadline:

        try:

            result = find_control(
                get_accessible(hwnd),
                names,
                role
            )

            if result is not None:
                return result

        except Exception:
            pass

        time.sleep(0.5)

    return None


# ==================================================
# 開發人員模式
# ==================================================

def check_developer_mode(hwnd, report, request):

    result = wait_control(
        hwnd,
        DEVELOPER_NAMES,
        ROLE_CHECKBOX
    )

    if result is None:

        raise RuntimeError(
            "找不到開發人員模式開關"
        )

    obj, child_id = result

    state = int(obj.accState(child_id))

    if state & STATE_CHECKED:

        print("[OK] 開發人員模式已開啟")
        return True

    if request("auto"):
        try:
            Desktop(backend="win32").window(handle=hwnd).set_focus()
            check_foreground(hwnd)
            obj, child_id = wait_control(hwnd, DEVELOPER_NAMES, ROLE_CHECKBOX, timeout=5)
            if not int(obj.accState(child_id)) & STATE_CHECKED:
                obj.accDoDefaultAction(child_id)
            for _ in range(10):
                time.sleep(0.5)
                found = find_control(get_accessible(hwnd), DEVELOPER_NAMES, ROLE_CHECKBOX)
                if found and int(found[0].accState(found[1])) & STATE_CHECKED:
                    return True
        except Exception as error:
            report(f"自動開啟失敗：{error}")
    while request("manual"):
        found = wait_control(hwnd, DEVELOPER_NAMES, ROLE_CHECKBOX, timeout=5)
        if found and int(found[0].accState(found[1])) & STATE_CHECKED:
            Desktop(backend="win32").window(handle=hwnd).set_focus()
            check_foreground(hwnd)
            return True
        report("尚未偵測到開發人員模式已開啟。")
    return False


# ==================================================
# 資料夾選擇視窗
# ==================================================

def monitor_dialog(
    result,
    stop_event,
    ready_event,
    old_handles,
    report
):

    initialized = False
    try:
        comtypes.CoInitialize()
        initialized = True

        desktop = Desktop(backend="win32")

        deadline = time.monotonic() + 30

        report("等待 Chrome 資料夾選擇視窗…")

        ready_event.set()

        while (
            time.monotonic() < deadline
            and not stop_event.is_set()
        ):

            hwnd = user32.GetForegroundWindow()

            if not hwnd or hwnd in old_handles:

                time.sleep(0.3)
                continue

            try:

                window = desktop.window(
                    handle=hwnd
                )

                title = window.window_text().rstrip(
                    "。 ."
                )

                class_name = window.class_name()

            except Exception:

                time.sleep(0.3)
                continue

            if (
                class_name != "#32770"
                or title not in DIALOG_TITLES
            ):

                time.sleep(0.3)
                continue

            report("已找到資料夾選擇視窗，正在填入路徑…")

            dialog = Desktop(
                backend="uia"
            ).window(handle=hwnd)

            edit = dialog.child_window(
                auto_id="1152",
                control_type="Edit"
            )

            edit.wait(
                "exists visible enabled",
                timeout=5
            )

            if stop_event.is_set():
                return

            if user32.GetForegroundWindow() != hwnd:

                raise RuntimeError(
                    "資料夾視窗已失去焦點"
                )

            edit.set_edit_text(
                str(EXTENSION_PATH)
            )

            actual = edit.get_value()

            if actual != str(EXTENSION_PATH):

                raise RuntimeError(
                    "填入的路徑與目標路徑不一致"
                )

            button = dialog.child_window(auto_id="1", control_type="Button")
            button.wait("exists visible enabled", timeout=5)
            if stop_event.is_set() or user32.GetForegroundWindow() != hwnd or edit.get_value() != str(EXTENSION_PATH):
                raise RuntimeError("資料夾或焦點已變更，停止自動確認")
            result["hwnd"] = hwnd
            report("路徑驗證成功，正在選取資料夾…")
            button.invoke()
            result["success"] = True

            return

        result["error"] = "等待資料夾視窗逾時；若選擇視窗仍開著，請取消後重試。"
        report(result["error"])

    except Exception as error:

        result["error"] = str(error)

        report(f"無法自動填入路徑：{error}。若選擇視窗仍開著，請取消後重試。")

    finally:

        ready_event.set()
        if initialized:
            comtypes.CoUninitialize()


# ==================================================
# 擴充功能存在檢查
# ==================================================

def extension_exists(hwnd):

    names = {
        EXTENSION_ID,
        f"ID：{EXTENSION_ID}",
        f"ID: {EXTENSION_ID}"
    }

    return find_control(
        get_accessible(hwnd),
        names
    ) is not None


# ==================================================
# 主程式
# ==================================================

def assist(path, extension_id, report=None, request=None):
    """Assist an explicitly authorized unpacked installation."""
    global EXTENSION_PATH, EXTENSION_ID
    report = report or (lambda message: print(message))
    EXTENSION_PATH = Path(path).resolve()
    EXTENSION_ID = extension_id
    if not (EXTENSION_PATH / "manifest.json").is_file():
        raise FileNotFoundError("找不到擴充功能 manifest.json")

    # Each background thread requires its own COM apartment, including retries.
    comtypes.CoInitialize()
    try:
        report("正在開啟 Chrome 擴充功能頁面…")
        window, install_tab = open_extensions_page()
        hwnd = window.handle
        report("正在檢查開發人員模式…")
        if not check_developer_mode(hwnd, report, request or (lambda mode: False)):
            raise RuntimeError("開發人員模式尚未開啟。")
        if extension_exists(hwnd):
            return "existing"
        report("正在尋找「載入未封裝項目」…")
        button = wait_control(hwnd, LOAD_NAMES, ROLE_BUTTON)
        if button is None:
            raise RuntimeError("找不到「載入未封裝項目」按鈕。")

        old_handles = {
            w.handle for w in Desktop(backend="win32").windows(
                class_name="#32770", visible_only=False
            )
        }
        result = {"success": False, "error": None, "hwnd": None}
        stop, ready = threading.Event(), threading.Event()
        monitor = threading.Thread(
            target=monitor_dialog,
            args=(result, stop, ready, old_handles, report),
            daemon=True
        )
        monitor.start()
        try:
            if not ready.wait(5):
                raise RuntimeError("資料夾視窗監聽器未能啟動。")
            if result["error"]:
                raise RuntimeError(result["error"])
            check_foreground(hwnd)
            if not window.window_text().startswith(CHROME_TITLES):
                raise RuntimeError("Chrome 已離開擴充功能頁面。")
            obj, child_id = button
            # MSAA may wait until the modal folder picker closes.
            obj.accDoDefaultAction(child_id)
            monitor.join(36)
        finally:
            stop.set()
            monitor.join(6)
        if not result["success"]:
            raise RuntimeError(result["error"] or "未能確認資料夾路徑已填入。")

        # Verify Chrome loaded the extension after the authorized selection.
        deadline = time.monotonic() + 90
        closed_at = None
        while time.monotonic() < deadline:
            if not user32.IsWindow(result["hwnd"]):
                if closed_at is None:
                    closed_at = time.monotonic()
                    report("資料夾視窗已關閉，正在確認 Chrome 是否載入成功…")
                if window.window_text().startswith(CHROME_TITLES) and extension_exists(hwnd):
                    close_install_tab(window, install_tab, report)
                    return "loaded"
                if time.monotonic() - closed_at >= 15:
                    raise RuntimeError("未偵測到擴充功能；可能已取消選取，或 Chrome 顯示載入錯誤。")
            time.sleep(1)
        raise RuntimeError("等待資料夾確認逾時；請檢查 Chrome。")
    finally:
        comtypes.CoUninitialize()


REMOVE_NAMES = {"移除", "删除", "移除擴充功能", "Remove", "Remove extension"}
EXTENSION_NAMES = {"Game Video Controller"}


def remove_extension(extension_id, report):
    """Remove only the requested extension in the selected Chrome profile.

    Chrome's own confirmation remains available to the user. Never click a
    generic Remove button on the list of extensions.
    """
    global EXTENSION_ID
    EXTENSION_ID = extension_id
    if len(extension_id) != 32 or any(c not in 'abcdefghijklmnop' for c in extension_id):
        raise ValueError('擴充功能 ID 格式錯誤')
    comtypes.CoInitialize()
    try:
        report('正在開啟 Chrome 擴充功能頁面…')
        window, identity = open_extensions_page()
        hwnd = window.handle
        if not wait_control(hwnd, DEVELOPER_NAMES, ROLE_CHECKBOX):
            raise RuntimeError('無法確認 Chrome 擴充功能頁面已載入')
        # Allow the extension list to populate before checking absence.
        time.sleep(2)
        if not extension_exists(hwnd) and not find_control(get_accessible(hwnd), EXTENSION_NAMES):
            # Absence is not sufficient proof if accessibility is incomplete.
            # Ask the user to verify the selected profile rather than delete files.
            return 'verify_absent'
        check_foreground(hwnd)
        navigate_internal_page(hwnd, 'chrome://extensions/?id=' + extension_id)
        # Require the exact URL in the address bar, and the expected extension
        # name on the details page, before invoking any removal control.
        time.sleep(2)
        def verify_details():
            check_foreground(hwnd)
            if not window.window_text().startswith(CHROME_TITLES):
                raise RuntimeError('Chrome 已離開擴充功能頁面')
            edits = Desktop(backend='uia').window(handle=hwnd).descendants(control_type='Edit')
            expected = {'chrome://extensions/?id=' + extension_id, 'extensions/?id=' + extension_id}
            values = []
            for edit in edits:
                try:
                    values.append(edit.get_value())
                except Exception:
                    pass
            if not any(value in expected for value in values):
                raise RuntimeError('無法驗證擴充功能詳細頁面網址')
            if not find_control(get_accessible(hwnd), EXTENSION_NAMES):
                raise RuntimeError('無法驗證目標擴充功能名稱')
        verify_details()
        button = wait_control(hwnd, REMOVE_NAMES, ROLE_BUTTON, timeout=10)
        if button is None:
            raise RuntimeError('找不到目標擴充功能的移除按鈕')
        verify_details()
        report('請在 Chrome 原生確認視窗按下「移除」。')
        button[0].accDoDefaultAction(button[1])
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if window.window_text().startswith(CHROME_TITLES):
                try:
                    root = get_accessible(hwnd)
                    if (find_control(root, DEVELOPER_NAMES, ROLE_CHECKBOX)
                            and not extension_exists(hwnd)
                            and not find_control(root, EXTENSION_NAMES)):
                        time.sleep(1)
                        if (find_control(get_accessible(hwnd), DEVELOPER_NAMES, ROLE_CHECKBOX)
                                and not extension_exists(hwnd)
                                and not find_control(get_accessible(hwnd), EXTENSION_NAMES)):
                            close_install_tab(window, identity, report)
                            return 'removed'
                except Exception:
                    pass
            time.sleep(.5)
        raise RuntimeError('尚未確認擴充功能已移除，請檢查 Chrome')
    finally:
        comtypes.CoUninitialize()


# Dedicated-window installation; only owned dialogs are manipulated.
import json
u = user32
u.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
u.GetWindow.restype = wintypes.HWND
u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
u.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
def owned(h, root):
    seen = set()
    while h and h not in seen:
        if h == root: return True
        seen.add(h)
        h = u.GetWindow(h, 4)
    return False

def dialogs():
    return Desktop(backend='win32').windows(class_name='#32770', visible_only=False)

def _dedicated_assist(path, extension_id, report, request):
    global EXTENSION_ID
    EXTENSION_ID = extension_id
    path = Path(path).resolve()
    if not (path / 'manifest.json').is_file(): raise FileNotFoundError('找不到 manifest.json')
    data = Path(os.environ['LOCALAPPDATA']) / 'Google' / 'Chrome' / 'User Data'
    profile = 'Default'
    try:
        candidate = json.loads((data / 'Local State').read_text(encoding='utf-8-sig')).get('profile', {}).get('last_used', 'Default')
        if candidate == 'Default' or (candidate.startswith('Profile ') and candidate[8:].isdigit()): profile = candidate
    except (OSError, ValueError, AttributeError, TypeError): pass
    report('使用 Chrome 個人設定檔：'+profile)
    def registered():
        for name in ('Preferences', 'Secure Preferences'):
            try:
                entry = json.loads((data / profile / name).read_text(encoding='utf-8-sig')).get('extensions', {}).get('settings', {}).get(extension_id)
                if isinstance(entry, dict) and entry.get('path') and os.path.normcase(os.path.abspath(entry['path'])) == os.path.normcase(str(path)): return True
            except (OSError, ValueError, TypeError, AttributeError): pass
        return False
    if registered(): return 'existing'
    old = {w.handle for w in Desktop(backend='win32').windows(class_name='Chrome_WidgetWin_1', visible_only=False)}
    subprocess.Popen([str(find_chrome_exe()), '--profile-directory='+profile, '--new-window', 'about:blank'])
    hwnd = None
    deadline = time.monotonic()+15
    while time.monotonic()<deadline:
        new = [w for w in get_chrome_windows() if w.handle not in old]
        if len(new)==1 and u.GetForegroundWindow()==new[0].handle:
            hwnd=new[0].handle; break
        time.sleep(.1)
    if not hwnd: raise RuntimeError('無法唯一辨識專用視窗')
    try:
        window, _ = open_extensions_page()
        if window.handle != hwnd: raise RuntimeError('導航視窗不一致')
        u.ShowWindow(hwnd,0)
        report('HIDDEN: 專用視窗已隱藏')
        obj, child = wait_control(hwnd,DEVELOPER_NAMES,ROLE_CHECKBOX,timeout=10)
        if not int(obj.accState(child)) & STATE_CHECKED:
            if not request("auto"): raise RuntimeError("未允許開啟開發人員模式")
            obj.accDoDefaultAction(child)
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            found=wait_control(hwnd,DEVELOPER_NAMES,ROLE_CHECKBOX,timeout=1)
            if found and int(found[0].accState(found[1])) & STATE_CHECKED: break
            time.sleep(.2)
        else: raise RuntimeError('HIDDEN developer mode: FAIL')
        report('HIDDEN developer mode: PASS')
        if extension_exists(hwnd):
            if registered(): return "existing"
            raise RuntimeError("已有相同 ID，來源路徑未確認")
        button=wait_control(hwnd,LOAD_NAMES,ROLE_BUTTON,timeout=10)
        if not button: raise RuntimeError('找不到載入按鈕')
        before={w.handle for w in dialogs()}; stop=threading.Event(); ready=threading.Event(); result={}
        def monitor():
            comtypes.CoInitialize()
            try:
                ready.set(); end=time.monotonic()+20
                while not stop.is_set() and time.monotonic()<end:
                    matches=[w for w in dialogs() if w.handle not in before and owned(w.handle,hwnd) and w.window_text().rstrip('。 .') in DIALOG_TITLES]
                    if len(matches)==1:
                        h=matches[0].handle; result['dialog']=h
                        u.ShowWindow(h,0)
                        d=Desktop(backend='uia').window(handle=h)
                        edit=d.child_window(auto_id='1152',control_type='Edit'); edit.wait('exists enabled',timeout=5)
                        edit.set_edit_text(str(path))
                        b=d.child_window(auto_id='1',control_type='Button'); b.wait('exists enabled',timeout=5)
                        if stop.is_set() or not owned(h,hwnd) or edit.get_value()!=str(path): raise RuntimeError('路徑或視窗驗證失敗')
                        b.invoke(); result['ok']=True; return
                    time.sleep(.02)
                result['error']='未找到專用視窗所擁有的資料夾對話框'
            except Exception as e: result['error']=str(e)
            finally:
                if not result.get('ok') and result.get('dialog') and owned(result['dialog'],hwnd): u.PostMessageW(result['dialog'],0x10,0,0)
                comtypes.CoUninitialize()
        t=threading.Thread(target=monitor,daemon=True); t.start(); ready.wait(5)
        try:
            button[0].accDoDefaultAction(button[1]); t.join(25)
        finally: stop.set(); t.join(3)
        if not result.get('ok'): raise RuntimeError(result.get('error','資料夾操作逾時'))
        report('HIDDEN folder selection: PASS')
        deadline=time.monotonic()+45
        while time.monotonic()<deadline:
            if registered(): return "loaded"
            time.sleep(.25)
        raise RuntimeError('未確認擴充功能載入')
    finally:
        if u.IsWindow(hwnd):
            u.PostMessageW(hwnd,0x10,0,0)
            report('已要求關閉專用視窗')



def assist(path, extension_id, report=None, request=None):
    comtypes.CoInitialize()
    try:
        return _dedicated_assist(path, extension_id, report or print, request or (lambda mode: False))
    finally:
        comtypes.CoUninitialize()
