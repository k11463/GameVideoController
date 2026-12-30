
import os
import csv
import ntpath
import stat
import ctypes
from ctypes import wintypes
import sys
import json
import winreg
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk, filedialog
import subprocess
import threading
import queue
import re
import shutil
import filecmp
import hashlib
import base64
import tempfile
import time
import secrets
from pathlib import Path


# ==================================================
# 基本設定
# ==================================================

APP_NAME = "Game Video Controller"
APP_VERSION = "2.2.0"

HOST_NAME = "com.gamevideocontroller.host"

REGISTRY_PATH = (
    r"Software\Google\Chrome\NativeMessagingHosts"
    + "\\"
    + HOST_NAME
)

IS_FROZEN = getattr(sys, "frozen", False)

# 程式所在位置
APP_PATH = (
    Path(sys.executable).resolve().parent
    if IS_FROZEN
    else Path(__file__).resolve().parent.parent
)

# 內嵌資源位置
RESOURCE_PATH = Path(
    getattr(sys, "_MEIPASS", APP_PATH)
)

ASSETS_PATH = RESOURCE_PATH / "Assets"

# 預設安裝位置
DEFAULT_INSTALL_PATH = (
    Path(os.environ["LOCALAPPDATA"])
    / "GameVideoController"
)

# 初始化路徑
ROOT_PATH = APP_PATH

EXE_PATH = ROOT_PATH / "Build" / "native_host.exe"

MANIFEST_PATH = (
    ROOT_PATH / "NativeHost" / f"{HOST_NAME}.json"
)

EXTENSION_PATH = ROOT_PATH / "ChromeExtension"


def set_install_path(path):

    global ROOT_PATH
    global EXE_PATH
    global MANIFEST_PATH
    global EXTENSION_PATH

    ROOT_PATH = Path(path).expanduser().resolve()

    EXE_PATH = (
        ROOT_PATH / "Build" / "native_host.exe"
    )

    MANIFEST_PATH = (
        ROOT_PATH / "NativeHost" / f"{HOST_NAME}.json"
    )

    EXTENSION_PATH = (
        ROOT_PATH / "ChromeExtension"
    )


# ==================================================
# 介面配色
# ==================================================

BG = "#fffaf5"
PANEL = "#ffffff"
PANEL_DARK = "#fff0df"
TEXT = "#34302c"
TEXT_SECONDARY = "#82766c"
PRIMARY = "#e98625"
PRIMARY_HOVER = "#d87416"
DANGER = "#b94b38"
DANGER_HOVER = "#a13c2c"
SUCCESS = "#32845d"
WARNING = "#a66b24"

FONT = "Microsoft JhengHei UI"


# ==================================================
# 安裝狀態偵測
# ==================================================

def normalize_path(path):
    return os.path.normcase(
        os.path.abspath(str(path))
    )


def readable_destination(raw):
    """Validate a Windows target; a not-yet-created folder is allowed."""
    value = os.path.expanduser(os.path.expandvars(raw.strip()))
    if not value or "\x00" in value:
        raise ValueError("請輸入完整的絕對安裝路徑。")
    if value.startswith(("\\\\?\\", "\\\\.\\")):
        raise ValueError("不支援裝置或特殊路徑。")
    drive, tail = ntpath.splitdrive(value)
    if not drive or not tail.startswith(("\\", "/")) and not (
        drive.startswith(("\\\\", "//")) and not tail
    ):
        raise ValueError("請輸入完整的絕對安裝路徑。")
    # Reject invalid Windows components before probing the filesystem.
    parts = [part for part in re.split(r"[\\/]+", tail) if part]
    for part in parts:
        if part in (".", "..") or part.endswith((" ", ".")) or re.search(r'[<>:"|?*\x00-\x1f]', part) or Path(part).is_reserved():
            raise ValueError("安裝路徑含有無效的資料夾名稱。")
    path = Path(value)
    if not path.is_absolute():
        raise ValueError("請輸入完整的絕對安裝路徑。")
    candidate = path
    while True:
        try:
            info = candidate.stat()
        except FileNotFoundError:
            if candidate == candidate.parent:
                raise ValueError("找不到可讀取的磁碟或資料夾。")
            candidate = candidate.parent
            continue
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("指定位置不是資料夾。")
        # An existing directory (or its nearest existing ancestor) must be readable.
        with os.scandir(candidate) as entries:
            next(entries, None)
        return path



# Chrome's settings are an independent, read-only confirmation channel.
# Never edit Preferences/Secure Preferences or inspect cookies/credentials.
def chrome_extension_snapshot(user_data, extension_id, selected_profiles=None):
    """Return profile/files/registration sets, or None if a scan is incomplete."""
    try:
        def read_object(path):
            # Chrome writes preferences using atomic replacement. Reject a read
            # if replacement or modification is detected during the read.
            before = path.stat()
            if not stat.S_ISREG(before.st_mode):
                raise ValueError("Not a preference file")
            data = json.loads(path.read_text(encoding="utf-8-sig"))
            after = path.stat()
            if (before.st_ino, before.st_size, before.st_mtime_ns) != (
                after.st_ino, after.st_size, after.st_mtime_ns
            ) or not isinstance(data, dict):
                raise ValueError("Preference file is changing")
            return data

        def preference_exists(path):
            try:
                return stat.S_ISREG(path.stat().st_mode)
            except FileNotFoundError:
                return False

        # Local State enumerates known Chrome profiles. Also check actual
        # preference-bearing directories in case a profile is not listed.
        local_state = read_object(user_data / "Local State")
        profile_info = local_state.get("profile", {})
        if not isinstance(profile_info, dict):
            return None
        cache = profile_info.get("info_cache", {})
        if not isinstance(cache, dict):
            return None

        profiles = set()
        for name in cache:
            if (not isinstance(name, str) or name in ("", ".", "..")
                    or "/" in name or "\\" in name or ":" in name):
                return None
            profiles.add(name)

        pref_names = ("Preferences", "Secure Preferences")
        for child in user_data.iterdir():
            if child.is_dir() and any(
                preference_exists(child / name) for name in pref_names
            ):
                
                if child.name not in ("System Profile", "Guest Profile"):
                    profiles.add(child.name)
        profiles.difference_update({"System Profile", "Guest Profile"})
        if selected_profiles is not None:
            profiles = set(selected_profiles)
        if not profiles:
            return None

        files = set()
        settings_files = set()
        registered = set()
        for profile in profiles:
            found = False
            for name in pref_names:
                path = user_data / profile / name
                if not preference_exists(path):
                    continue
                data = read_object(path)
                files.add((profile, name))
                found = True
                extensions = data.get("extensions", {})
                if not isinstance(extensions, dict):
                    return None
                settings = extensions.get("settings", {})
                if not isinstance(settings, dict):
                    return None
                if "settings" in extensions:
                    settings_files.add((profile, name))
                entry = settings.get(extension_id)
                # Chrome can retain an empty dictionary after self-uninstall.
                # It is not an active extension registration.
                if entry is not None and not isinstance(entry, dict):
                    return None
                if entry:
                    registered.add((profile, name))
            if not found:
                return None

        return (frozenset(profiles), frozenset(files),
                frozenset(settings_files), frozenset(registered))
    except (OSError, ValueError, RecursionError):
        # Missing, temporarily locked, malformed or replaced files are not
        # evidence that an extension was removed.
        return None


PROFILE_REGISTRY = r"Software\GameVideoController"
CHROME_DATA = Path(os.environ["LOCALAPPDATA"]) / "Google" / "Chrome" / "User Data"
FIXED_EXTENSION_ID = "abdamnlmiojjinkiahoplonedihhldla"


def matching_profiles():
    snapshot = chrome_extension_snapshot(CHROME_DATA, FIXED_EXTENSION_ID)
    if snapshot is None:
        return None
    matches = set()
    for profile, name in snapshot[3]:
        try:
            entry = json.loads((CHROME_DATA / profile / name).read_text(encoding="utf-8-sig"))["extensions"]["settings"][FIXED_EXTENSION_ID]
            path = entry.get("path")
            if isinstance(path, str) and os.path.isabs(path) and normalize_path(path) == normalize_path(EXTENSION_PATH):
                matches.add(profile)
        except (OSError, ValueError, KeyError, AttributeError, TypeError):
            return None
    return matches


def local_chrome_status():
    """Inspect registration only. No Chrome launch or preference writes."""
    try:
        profiles = matching_profiles()
        if profiles is None:
            return "暫時無法核對 Chrome 設定檔，可稍後重新檢查。"
        if not profiles:
            return "未找到符合此安裝路徑的擴充功能。首次使用請點「載入 Chrome 擴充功能」。"
        names = "、".join(sorted(profiles))
        try:
            save_profile_binding(profiles)
        except OSError:
            return f"找到擴充功能登記（{names}），但未能儲存設定檔對應。"
        return f"已找到相同 ID 與路徑的登記（{names}）。請在擴充功能內確認連線。"
    except (OSError, ValueError, TypeError, RuntimeError):
        return "暫時無法確認 Chrome 登記狀態。"


def load_profile_binding():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PROFILE_REGISTRY) as key:
            values = {n: winreg.QueryValueEx(key, n)[0] for n in ("InstallPath", "ChromeUserDataPath", "ExtensionId", "ExtensionPath", "ChromeProfiles")}
        profiles = values["ChromeProfiles"]
        if (normalize_path(values["InstallPath"]) != normalize_path(ROOT_PATH)
                or normalize_path(values["ExtensionPath"]) != normalize_path(EXTENSION_PATH)
                or normalize_path(values["ChromeUserDataPath"]) != normalize_path(CHROME_DATA)
                or values["ExtensionId"] != FIXED_EXTENSION_ID
                or not isinstance(profiles, list) or not profiles
                or any(not isinstance(n, str) or n in ("", ".", "..") or any(c in n for c in "/\\:") for n in profiles)):
            return None
        return set(profiles)
    except (OSError, ValueError, TypeError):
        return None


def save_profile_binding(profiles):
    if not profiles:
        return False
    profiles = set(profiles) | (load_profile_binding() or set())
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, PROFILE_REGISTRY) as key:
        for name, value in (("InstallPath", str(ROOT_PATH)), ("ChromeUserDataPath", str(CHROME_DATA)), ("ExtensionId", FIXED_EXTENSION_ID), ("ExtensionPath", str(EXTENSION_PATH))):
            winreg.SetValueEx(key, name, 0, winreg.REG_SZ, value)
        winreg.SetValueEx(key, "ChromeProfiles", 0, winreg.REG_MULTI_SZ, sorted(profiles))
    return True


def refresh_profile_binding(before=None, wait=0):
    deadline = time.monotonic() + wait
    while True:
        matches = matching_profiles()
        if matches:
            # Preserve existing verified bindings; newly registered profiles
            # must point to this exact unpacked extension directory.
            return save_profile_binding(matches)
        if time.monotonic() >= deadline:
            return False
        time.sleep(.2)


def clear_profile_binding():
    if load_profile_binding() is None:
        return
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PROFILE_REGISTRY, 0, winreg.KEY_SET_VALUE) as key:
        for name in ("InstallPath", "ChromeUserDataPath", "ExtensionId", "ExtensionPath", "ChromeProfiles"):
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass


def chrome_removal_observed(before, after):
    """Require a known registration to disappear from the same profile files."""
    if before is None or after is None:
        return False
    before_profiles, before_files, _, before_registered = before
    after_profiles, after_files, after_settings, after_registered = after
    return (
        before_profiles == after_profiles
        and before_files <= after_files
        and not after_registered
    )


def get_registry_info():
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            REGISTRY_PATH
        ) as key:

            try:
                value, value_type = winreg.QueryValueEx(key, "")
            except FileNotFoundError:
                return True, None, None

            return True, value, value_type

    except FileNotFoundError:
        return False, None, None

def get_registered_install_path():

    registry_exists, registry_value, registry_type = (
        get_registry_info()
    )

    if not registry_exists:
        return None

    if registry_type != winreg.REG_SZ:
        return None

    if not isinstance(registry_value, str):
        return None

    if not registry_value.strip():
        return None

    manifest_path = Path(registry_value)

    # 確認是絕對路徑
    if not manifest_path.is_absolute():
        return None

    # 確認是本程式的 Native Host JSON
    if manifest_path.name.lower() != f"{HOST_NAME}.json".lower():
        return None

    # 確認資料夾結構正確
    if manifest_path.parent.name.lower() != "nativehost":
        return None

    # 回傳安裝根目錄
    return manifest_path.parent.parent.resolve()

def initialize_install_path():

    registered_path = get_registered_install_path()

    if registered_path is not None:

        # 已有安裝紀錄，使用原本的位置
        set_install_path(registered_path)

    else:

        # 尚未安裝，使用預設位置
        set_install_path(DEFAULT_INSTALL_PATH)

def payload_files():
    """Return the bundled files and their relative destination paths."""
    extension = RESOURCE_PATH / "ChromeExtension"
    native = RESOURCE_PATH / "Build" / "native_host.exe"
    required = ("manifest.json", "background.js", "popup.html", "popup.css", "popup.js")
    worker = RESOURCE_PATH / "Build" / "hotkey_worker.exe"
    if not native.is_file() or not worker.is_file() or not all((extension / name).is_file() for name in required):
        raise FileNotFoundError("找不到完整的內嵌安裝資源，請確認 Build 與 ChromeExtension。")
    files = [(native, Path("Build") / native.name), (worker, Path("Build") / worker.name)]
    for source in sorted(extension.rglob("*")):
        if source.is_file():
            files.append((source, Path("ChromeExtension") / source.relative_to(extension)))
    return files


def ownership_path():
    return ROOT_PATH / ".gvc-owned-files.json"


def file_digest(path):
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
        return digest.hexdigest()


def owned_files():
    marker = ownership_path()
    if not marker.exists():
        return {}
    if marker.is_symlink() or not marker.is_file():
        raise ValueError("安裝檔案紀錄異常。")
    data = json.loads(marker.read_text(encoding="utf-8"))
    if data.get("host") != HOST_NAME or data.get("root") != normalize_path(ROOT_PATH):
        raise ValueError("安裝檔案紀錄不符。")
    files = data.get("files")
    if not isinstance(files, dict):
        raise ValueError("安裝檔案紀錄格式異常。")
    return files


def save_owned_files(files):
    marker = ownership_path()
    temp = marker.with_name(marker.name + ".tmp")
    with temp.open("x", encoding="utf-8") as stream:
        json.dump({"host": HOST_NAME, "root": normalize_path(ROOT_PATH), "files": files}, stream)
    try:
        temp.replace(marker)
    finally:
        if temp.exists():
            temp.unlink()


def cleanup_owned_files():
    if get_registry_info()[0]:
        raise ValueError("仍有 Native Host 註冊，停止清理。")
    files = owned_files()
    remaining = dict(files)
    removed = 0
    directories = set()
    for name, digest in files.items():
        relative = Path(name)
        if relative.is_absolute() or ".." in relative.parts or not relative.parts:
            continue
        if not (relative.parts[0] == "ChromeExtension" or relative in (Path("Build/native_host.exe"), Path("Build/hotkey_worker.exe"))):
            continue
        target = ROOT_PATH / relative
        if target.resolve() != target or not target.resolve().is_relative_to(ROOT_PATH):
            continue
        try:
            if target.exists():
                if not target.is_file() or file_digest(target) != digest:
                    continue
                target.unlink()
                removed += 1
            remaining.pop(name)
            directories.update(parent for parent in target.parents if parent != ROOT_PATH and parent.is_relative_to(ROOT_PATH))
        except OSError:
            continue
    if ownership_path().exists():
        if remaining:
            save_owned_files(remaining)
        else:
            ownership_path().unlink()
    for directory in sorted(directories, key=lambda p: len(p.parts), reverse=True):
        try:
            directory.rmdir()
        except OSError:
            pass
    return removed, len(remaining)


def prepare_install_files(on_component=None):
    """Copy missing files only, verify each file, report each component once."""
    files = payload_files()
    registered = get_registered_install_path()
    if get_registry_info()[0] and (registered is None or normalize_path(registered) != normalize_path(ROOT_PATH)):
        raise ValueError("其他位置已有安裝，無法釋放檔案。")
    owned = owned_files()
    pending = []
    groups = {
        "exe": {rel for _, rel in files if rel == Path("Build/native_host.exe")},
        "worker": {rel for _, rel in files if rel == Path("Build/hotkey_worker.exe")},
        "extension": {rel for _, rel in files if rel.parts[0] == "ChromeExtension"},
    }
    verified = set()
    reported = set()

    def report_components():
        if on_component is not None:
            for key, group in groups.items():
                if key not in reported and group and group <= verified:
                    on_component(key)
                    reported.add(key)

    # Preflight every destination before creating any file.
    for source, relative in files:
        destination = ROOT_PATH / relative
        if not destination.resolve().is_relative_to(ROOT_PATH):
            raise ValueError(f"檔案路徑超出安裝目錄：{destination}")
        if destination.exists():
            if not destination.is_file() or not filecmp.cmp(source, destination, shallow=False):
                raise FileExistsError(f"已有不同內容的檔案，不會覆蓋：{destination}")
            verified.add(relative)
        else:
            pending.append((source, destination, relative))
    created = []
    try:
        report_components()
        for source, destination, relative in pending:
            destination.parent.mkdir(parents=True, exist_ok=True)
            with source.open("rb") as src, destination.open("xb") as dst:
                created.append(destination)
                shutil.copyfileobj(src, dst, length=1024 * 1024)
            if not filecmp.cmp(source, destination, shallow=False):
                raise OSError(f"安裝檔案驗證失敗：{destination}")
            owned[relative.as_posix()] = file_digest(destination)
            verified.add(relative)
            report_components()
        if created:
            save_owned_files(owned)
    except Exception:
        for destination in reversed(created):
            try:
                destination.unlink()
            except OSError:
                pass
        raise
    return len(created)


def install_timing(label, started=None, reset=False):
    """Best-effort performance diagnostics; never affect installation outcome."""
    try:
        elapsed = "" if started is None else f" | {time.perf_counter() - started:.3f}s"
        with (Path(tempfile.gettempdir()) / "GVC-install-timing.log").open(
                "w" if reset else "a", encoding="utf-8") as stream:
            stream.write(time.strftime("%H:%M:%S ") + label + elapsed + "\n")
    except OSError:
        pass


def update_plan():
    if get_installation_status()["status"] != "installed":
        raise ValueError("必須先完成安裝。")
    owned = owned_files()
    if not ownership_path().is_file():
        raise ValueError("舊版沒有檔案歸屬紀錄，為保護原始檔案，不允許覆蓋更新。")
    changes = []
    for source, relative in payload_files():
        target = ROOT_PATH / relative
        if target.resolve() != target:
            raise ValueError(f"不安全的路徑：{target}")
        key = relative.as_posix()
        digest = file_digest(source)
        if target.exists():
            if not target.is_file():
                raise ValueError(f"不是一般檔案：{target}")
            old = file_digest(target)
            if old == digest:
                continue
            if owned.get(key) != old:
                raise ValueError(f"檔案未受管理或已被修改，不允許覆蓋：{target}")
        else:
            old = None
        changes.append((source, target, key, old, digest))
    return changes, owned


def apply_update():
    changes, owned = update_plan()
    if not changes:
        return 0
    # Keep backups on the same volume for atomic replacement of each file.
    with tempfile.TemporaryDirectory(prefix=".gvc-update-", dir=ROOT_PATH) as folder:
        stage = Path(folder)
        applied = []
        for i, (source, target, key, old, digest) in enumerate(changes):
            shutil.copyfile(source, stage / f"new-{i}")
            if file_digest(stage / f"new-{i}") != digest:
                raise ValueError("更新資源驗證失敗。")
            if old is not None:
                shutil.copyfile(target, stage / f"old-{i}")
                if file_digest(stage / f"old-{i}") != old:
                    raise ValueError("備份驗證失敗。")
        try:
            for i, (_, target, key, old, digest) in enumerate(changes):
                if target.resolve() != target or (file_digest(target) if target.exists() else None) != old:
                    raise ValueError(f"更新期間檔案已變動：{target}")
                target.parent.mkdir(parents=True, exist_ok=True)
                if old is None:
                    with target.open("xb") as dst:
                        applied.append((i, target, old))
                        with (stage / f"new-{i}").open("rb") as src:
                            shutil.copyfileobj(src, dst)
                else:
                    (stage / f"new-{i}").replace(target)
                    applied.append((i, target, old))
                owned[key] = digest
            save_owned_files(owned)
        except Exception as error:
            failures = []
            for i, target, old in reversed(applied):
                try:
                    if old is None:
                        target.unlink()
                    else:
                        shutil.copyfile(stage / f"old-{i}", target)
                except OSError:
                    failures.append(str(target))
            if failures:
                recovery = Path(tempfile.mkdtemp(prefix=".gvc-recovery-", dir=ROOT_PATH))
                shutil.copytree(stage, recovery, dirs_exist_ok=True)
                raise RuntimeError(f"更新回復不完整，備份保留於 {recovery}：{failures}") from error
            raise
    return len(changes)


def check_manifest():
    if not MANIFEST_PATH.is_file():
        return False

    try:
        with open(
            MANIFEST_PATH,
            "r",
            encoding="utf-8-sig"
        ) as file:

            data = json.load(file)

        origins = data.get("allowed_origins", [])

        return (
            data.get("name") == HOST_NAME
            and data.get("type") == "stdio"
            and normalize_path(
                data.get("path", "")
            ) == normalize_path(EXE_PATH)
            and isinstance(origins, list)
            and len(origins) > 0
        )

    except (OSError, ValueError, TypeError):
        return False


def get_installation_status():

    registry_exists, registry_value, registry_type = (
        get_registry_info()
    )

    exe_exists = EXE_PATH.is_file()

    extension_exists = (
        EXTENSION_PATH / "manifest.json"
    ).is_file()

    manifest_exists = MANIFEST_PATH.is_file()
    manifest_valid = check_manifest()

    registry_valid = (
        registry_exists
        and registry_type == winreg.REG_SZ
        and isinstance(registry_value, str)
        and normalize_path(registry_value)
        == normalize_path(MANIFEST_PATH)
    )

    if registry_exists and registry_value and not registry_valid:
        status = "other"

    elif (
        registry_valid
        and manifest_valid
        and exe_exists
        and extension_exists
    ):
        status = "installed"

    elif registry_exists or manifest_exists:
        status = "broken"

    else:
        status = "new"

    return {
        "status": status,
        "registry": registry_valid,
        "registry_path": registry_value,
        "manifest": manifest_valid,
        "exe": exe_exists,
        "worker": (ROOT_PATH / "Build" / "hotkey_worker.exe").is_file(),
        "extension": extension_exists
    }


# ==================================================
# GUI
# ==================================================

def worker_process_present():
    from process_snapshot import process_ids
    return bool(process_ids("hotkey_worker.exe"))


def verify_install_stage(extension_id):
    status = get_installation_status()
    if status["status"] != "installed" or not status["worker"]:
        raise RuntimeError("Native Host 或 Worker 註冊驗證失敗。")
    data = json.loads(MANIFEST_PATH.read_text(encoding="utf-8-sig"))
    if data.get("allowed_origins") != [f"chrome-extension://{extension_id}/"]:
        raise RuntimeError("Native Host 授權 ID 與擴充功能不符。")


def chrome_process_ids():
    from process_snapshot import process_ids
    return process_ids("chrome.exe")


def close_chrome_windows():
    """Graceful WM_CLOSE only, to Chrome browser windows on this desktop."""
    pids = chrome_process_ids()
    if not pids:
        return 0
    user = ctypes.WinDLL("user32", use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = [callback_type, wintypes.LPARAM]
    user.EnumWindows.restype = wintypes.BOOL
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.GetWindowThreadProcessId.restype = wintypes.DWORD
    user.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user.GetClassNameW.restype = ctypes.c_int
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.IsWindowVisible.restype = wintypes.BOOL
    user.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user.PostMessageW.restype = wintypes.BOOL
    count = 0

    @callback_type
    def visit(hwnd, _):
        nonlocal count
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value not in pids or not user.IsWindowVisible(hwnd):
            return True
        name = ctypes.create_unicode_buffer(256)
        user.GetClassNameW(hwnd, name, len(name))
        if name.value == "Chrome_WidgetWin_1" and user.PostMessageW(hwnd, 0x0010, 0, 0):
            count += 1
        return True

    if not user.EnumWindows(visit, 0):
        raise ctypes.WinError(ctypes.get_last_error())
    return count


def await_chrome_closed(stop, timeout, report):
    deadline = time.monotonic() + timeout
    clear = False
    while not stop.is_set():
        running = bool(chrome_process_ids())
        if not running and clear:
            return True
        clear = not running
        remaining = max(0, int(deadline - time.monotonic() + .999))
        report(f"等待 Chrome 完全結束…（{remaining} 秒）")
        if time.monotonic() >= deadline or stop.wait(.2):
            return False
    return False


class InstallationManager:

    def __init__(self, root):

        self.root = root

        self.root.title(APP_NAME)
        self.root.geometry("760x560")
        self.root.resizable(False, False)
        self.root.configure(bg=BG)

        self.busy = False
        self.path_update_pending = None
        self.events = queue.Queue()
        self.root.protocol("WM_DELETE_WINDOW", self.close_window)

        initialize_install_path()

        self.dark_mode = False
        self.load_icon()
        self.center_window()
        self.build_ui()
        self.refresh_status()

    def load_icon(self):

        icon_path = ASSETS_PATH / "app.ico"

        if icon_path.is_file():
            self.root.iconbitmap(str(icon_path))

    def center_window(self):

        self.root.update_idletasks()

        width = 760
        height = 560

        x = (self.root.winfo_screenwidth() - width) // 2
        y = (self.root.winfo_screenheight() - height) // 2

        self.root.geometry(
            f"{width}x{height}+{x}+{y}"
        )

    def place_child(self, window, parent):
        parent.update_idletasks()
        window.update_idletasks()
        w = max(window.winfo_width(), window.winfo_reqwidth())
        h = max(window.winfo_height(), window.winfo_reqheight())
        px, py = parent.winfo_rootx(), parent.winfo_rooty()
        pw, ph = parent.winfo_width(), parent.winfo_height()
        class MonitorInfo(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT),
                        ("rcWork", wintypes.RECT), ("dwFlags", wintypes.DWORD)]
        user = ctypes.windll.user32
        user.MonitorFromWindow.argtypes = (wintypes.HWND, wintypes.DWORD)
        user.MonitorFromWindow.restype = wintypes.HANDLE
        user.GetMonitorInfoW.argtypes = (wintypes.HANDLE, ctypes.POINTER(MonitorInfo))
        info = MonitorInfo()
        info.cbSize = ctypes.sizeof(info)
        if user.GetMonitorInfoW(user.MonitorFromWindow(parent.winfo_id(), 2), ctypes.byref(info)):
            r = info.rcWork
            left, top, right, bottom = r.left, r.top, r.right, r.bottom
        else:
            left, top, right, bottom = 0, 0, parent.winfo_screenwidth(), parent.winfo_screenheight()
        x = px + pw + 12
        if x + w > right:
            x = px - w - 12
        if x < left:
            x = px + (pw - w) // 2
        x = max(left, min(x, right - w))
        y = max(top, min(py + (ph - h) // 2, bottom - h))
        # SetWindowPos uses absolute coordinates even on monitors left of primary.
        user.SetWindowPos.argtypes = (wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT)
        hwnd = int(window.wm_frame(), 0)
        user.SetWindowPos(hwnd, None, x, y, 0, 0, 0x0015)

    def build_ui(self):
        header = tk.Frame(self.root, bg=PRIMARY, height=72)
        header.pack(fill="x")
        header.pack_propagate(False)
        tk.Label(header, text=APP_NAME, font=("Segoe UI", 20, "bold"),
                 bg=PRIMARY, fg="white").pack(side="left", padx=28)
        tk.Label(header, text="V" + APP_VERSION, font=("Segoe UI", 11),
                 bg=PRIMARY, fg="white").pack(side="right", padx=28)
        self.steps = tk.Canvas(self.root, height=82, bg=BG, highlightthickness=0)
        self.steps.pack(fill="x", padx=28)
        self.steps.bind("<Configure>", lambda e: self.draw_steps())
        container = tk.Frame(self.root, bg=BG)
        container.pack(fill="both", expand=True, padx=32, pady=(0, 18))
        self.status_label = tk.Label(container, font=(FONT, 23, "bold"), bg=BG, fg=TEXT)
        self.status_label.pack(anchor="w")
        self.description_label = tk.Label(container, font=(FONT, 11), bg=BG, fg=TEXT_SECONDARY,
                                          wraplength=670, justify="left")
        self.description_label.pack(anchor="w", pady=(4, 18))
        self.path_panel = tk.Frame(container, bg=PANEL, highlightbackground=PANEL_DARK, highlightthickness=1)
        self.path_panel.pack(fill="x", pady=(0, 12))
        self.path_label = tk.Label(self.path_panel, text="安裝位置", font=(FONT, 11, "bold"), bg=PANEL, fg=TEXT)
        self.path_label.pack(anchor="w", padx=16, pady=(12, 6))
        path_row = tk.Frame(self.path_panel, bg=PANEL)
        path_row.pack(fill="x", padx=16)
        self.path_var = tk.StringVar(value=str(ROOT_PATH))
        self.path_row = path_row
        self.path_entry = tk.Entry(path_row, textvariable=self.path_var, font=(FONT, 10), bg=BG, fg=TEXT,
                                   insertbackground=TEXT, readonlybackground=BG, relief="flat", highlightthickness=1, highlightbackground=PANEL_DARK)
        self.path_entry.pack(side="left", fill="x", expand=True, ipady=7)
        self.browse_button = self.make_button(path_row, "選擇安裝位置", self.browse_install_path, secondary=True)
        self.browse_button.pack(side="right", padx=(10, 0))
        self.path_tools = tk.Frame(self.path_panel, bg=PANEL)
        self.path_tools.pack(fill="x", padx=16, pady=8)
        self.default_button = self.make_button(self.path_tools, "恢復預設路徑", self.reset_install_path, secondary=True)
        self.default_button.pack(side="left")
        self.open_folder_button = self.make_button(self.path_tools, "開啟資料夾", self.open_install_folder, secondary=True)
        self.chrome_button = self.make_button(self.path_tools, "載入 Chrome 擴充功能", self.retry_chrome_install)
        self.path_var.trace_add("write", self.schedule_path_refresh)
        self.path_entry.bind("<Return>", lambda e: self.refresh_status())
        self.path_entry.bind("<FocusOut>", lambda e: self.refresh_status())
        self.check_panel = tk.Frame(container, bg=PANEL, highlightbackground=PANEL_DARK, highlightthickness=1)
        self.check_panel.pack(fill="x", pady=(0, 12))
        tk.Label(self.check_panel, text="安裝元件", font=(FONT, 11, "bold"), bg=PANEL, fg=TEXT).grid(row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(12, 6))
        self.check_labels = {}
        checks = [("extension", "Chrome 擴充功能檔案"), ("exe", "Native Host"), ("worker", "相容模式 Worker"), ("manifest", "連線設定"), ("registry", "系統註冊")]
        for i, (key, name) in enumerate(checks):
            tile = tk.Frame(self.check_panel, bg=BG)
            tile.grid(row=1+i//2, column=i%2, sticky="ew", padx=12, pady=4)
            tk.Label(tile, text=name, font=(FONT, 10), bg=BG, fg=TEXT).pack(side="left", padx=9, pady=7)
            label = tk.Label(tile, font=(FONT, 9), bg=BG)
            label.pack(side="right", padx=9)
            self.check_labels[key] = label
        self.check_panel.columnconfigure((0,1), weight=1, uniform="tiles")
        tk.Frame(self.check_panel, bg=PANEL, height=8).grid(row=4, column=0)
        progress_row = tk.Frame(container, bg=BG)
        progress_row.pack(fill="x", pady=(2, 8))
        self.percent_label = tk.Label(progress_row, text="0%", bg=BG, fg=PRIMARY, font=("Segoe UI", 12, "bold"))
        self.percent_label.pack(side="right", padx=(12, 0))
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("GVC.Horizontal.TProgressbar", background=PRIMARY, troughcolor=PANEL_DARK, bordercolor=PANEL_DARK, lightcolor=PRIMARY, darkcolor=PRIMARY)
        self.main_progress = ttk.Progressbar(progress_row, maximum=100, mode="determinate", style="GVC.Horizontal.TProgressbar")
        self.main_progress.pack(side="left", fill="x", expand=True, ipady=3)
        self.completed_components = set()
        footer = tk.Frame(self.root, bg=PANEL, highlightbackground=PANEL_DARK, highlightthickness=1)
        footer.pack(side="bottom", fill="x", before=container)
        self.make_button(footer, "檢查更新", self.refresh_status, secondary=True).pack(side="left", padx=(16, 12), pady=14)
        theme_group = tk.Frame(footer, bg=PANEL_DARK, padx=3, pady=3)
        theme_group.pack(side="left", pady=14)
        self.theme_buttons = {}
        for mode, label in ((False, "一般"), (True, "深色")):
            button = tk.Button(theme_group, text=label, command=lambda m=mode: self.set_theme(m),
                               font=(FONT, 9, "bold"), relief="flat", bd=0, padx=10, pady=5,
                               cursor="hand2", highlightthickness=0)
            button.pack(side="left")
            self.theme_buttons[mode] = button
        self.update_theme_selector()
        self.action_button = self.make_button(footer, "開始安裝", self.handle_action)
        self.action_button.pack(side="right", padx=(8, 20), pady=14)
        self.update_button = self.make_button(footer, "更新 / 修復", self.handle_update)
        self.update_button.pack(side="right", padx=8, pady=14)
        self.root.option_add("*Button.font", (FONT, 10))

    def update_theme_selector(self):
        for mode, button in self.theme_buttons.items():
            selected = mode == self.dark_mode
            button.configure(bg=PRIMARY if selected else PANEL_DARK,
                             fg="white" if selected else TEXT_SECONDARY,
                             activebackground=PRIMARY_HOVER if selected else PANEL,
                             activeforeground="white" if selected else TEXT)

    def set_theme(self, dark_mode):
        if self.busy or self.dark_mode == dark_mode:
            return
        global BG, PANEL, PANEL_DARK, TEXT, TEXT_SECONDARY, PRIMARY, PRIMARY_HOVER, DANGER, DANGER_HOVER, SUCCESS, WARNING
        names = ("BG", "PANEL", "PANEL_DARK", "TEXT", "TEXT_SECONDARY", "PRIMARY", "PRIMARY_HOVER", "DANGER", "DANGER_HOVER", "SUCCESS", "WARNING")
        light = ("#fffaf5", "#ffffff", "#fff0df", "#34302c", "#82766c", "#e98625", "#d87416", "#b94b38", "#a13c2c", "#32845d", "#a66b24")
        dark = ("#171b24", "#222936", "#303a4a", "#edf1f7", "#aab6c8", "#2563eb", "#1d4ed8", "#a94439", "#91392f", "#73d5a0", "#f0c674")
        self.dark_mode = dark_mode
        old, new = (light, dark) if self.dark_mode else (dark, light)
        mapping = dict(zip(old, new))
        for name, value in zip(names, new):
            globals()[name] = value
        def recolor(widget):
            for option in ("background", "foreground", "activebackground", "activeforeground", "highlightbackground", "insertbackground", "readonlybackground", "disabledbackground", "disabledforeground", "highlightcolor", "selectbackground", "selectforeground"):
                if option in widget.keys():
                    value = str(widget.cget(option))
                    if value in mapping:
                        widget.configure(**{option: mapping[value]})
            for child in widget.winfo_children():
                recolor(child)
        recolor(self.root)
        self.update_theme_selector()
        ttk.Style(self.root).configure("GVC.Horizontal.TProgressbar", background=PRIMARY, troughcolor=PANEL_DARK, bordercolor=PANEL_DARK, lightcolor=PRIMARY, darkcolor=PRIMARY)
        self.refresh_status()
        self.draw_steps()

    def make_button(self, parent, text, command, secondary=False):
        return tk.Button(parent, text=text, command=command, font=(FONT, 10, "bold"),
                         bg=PANEL_DARK if secondary else PRIMARY,
                         fg=TEXT if secondary else "white", activebackground=PANEL_DARK if secondary else PRIMARY_HOVER,
                         activeforeground=TEXT if secondary else "white", relief="flat", bd=0,
                         cursor="hand2", padx=16, pady=8)

    def draw_steps(self, stage=None):
        c = self.steps
        c.delete("all")
        width = c.winfo_width()
        if width < 100:
            return
        installed = getattr(self, "info", {}).get("status") == "installed"
        names = ("安裝狀態", "維護管理", "完成") if installed else ("準備安裝", "Chrome 設定", "安裝完成")
        active = (1 if installed else 0) if stage is None else stage
        xs = [width * (i + .5) / 3 for i in range(3)]
        c.create_line(xs[0], 46, xs[-1], 46, fill=PANEL_DARK, width=3)
        if active:
            c.create_line(xs[0], 46, xs[active], 46, fill=PRIMARY, width=3)
        for i, (x, name) in enumerate(zip(xs, names)):
            c.create_text(x, 17, text=name, font=(FONT, 10), fill=TEXT if i <= active else TEXT_SECONDARY)
            c.create_oval(x-13, 33, x+13, 59, fill=PRIMARY if i <= active else PANEL, outline=PRIMARY if i <= active else PANEL_DARK, width=2)
            c.create_text(x, 46, text="✓" if i < active else str(i+1), fill="white" if i <= active else TEXT_SECONDARY, font=("Segoe UI", 11, "bold"))

    def browse_install_path(self):
        if self.busy or get_registry_info()[0]:
            return
        current = Path(self.path_var.get())
        initial = current if current.is_dir() else Path.home()
        selected = filedialog.askdirectory(parent=self.root, initialdir=str(initial), mustexist=False)
        if selected:
            selected_path = Path(selected)
            if selected_path.name.casefold() != "gamevideocontroller":
                selected_path = selected_path / "GameVideoController"
            self.path_var.set(str(selected_path))
            self.refresh_status()

    def reset_install_path(self):
        if not self.busy and not get_registry_info()[0]:
            self.path_var.set(str(DEFAULT_INSTALL_PATH))
            self.refresh_status()

    def schedule_path_refresh(self, *_):
        if self.path_update_pending is not None:
            self.root.after_cancel(self.path_update_pending)
        self.path_update_pending = self.root.after(180, self.on_path_changed)

    def on_path_changed(self):
        self.path_update_pending = None
        if not self.busy:
            self.refresh_status()

    def refresh_folder_button(self):
        try:
            readable_destination(self.path_var.get())
        except (OSError, ValueError, RuntimeError):
            self.open_folder_button.pack_forget()
        else:
            if not self.open_folder_button.winfo_manager():
                self.open_folder_button.pack(side="left", padx=(8, 0))
            self.open_folder_button.configure(state="normal")

    def open_install_folder(self):
        try:
            path = readable_destination(self.path_var.get())
            if not path.is_dir():
                if not messagebox.askyesno(APP_NAME, f"資料夾尚未建立，是否建立並開啟？\n\n{path}", parent=self.root, default="no"):
                    return
                path.mkdir(parents=True, exist_ok=True)
                path = readable_destination(str(path))
            os.startfile(str(path))
        except (OSError, ValueError, RuntimeError) as error:
            messagebox.showerror(APP_NAME, f"無法開啟資料夾：{error}", parent=self.root)
        finally:
            self.refresh_folder_button()

    def sync_install_path(self):
        registry_exists, _, _ = get_registry_info()
        registered = get_registered_install_path()
        self.path_label.configure(text="目前安裝位置" if registry_exists else "安裝位置")
        self.path_entry.configure(state="readonly" if registry_exists else "normal")
        if registry_exists:
            self.browse_button.pack_forget()
            self.default_button.pack_forget()
            if registered is None:
                if self.path_var.get():
                    self.path_var.set("")
                raise ValueError("無法辨識既有安裝紀錄，已鎖定安裝位置。")
            set_install_path(registered)
            if self.path_var.get() != str(ROOT_PATH):
                self.path_var.set(str(ROOT_PATH))
        else:
            if not self.browse_button.winfo_manager():
                self.browse_button.pack(side="right", padx=(10, 0))
            if not self.default_button.winfo_manager():
                self.default_button.pack(side="left", before=self.open_folder_button) if self.open_folder_button.winfo_manager() else self.default_button.pack(side="left")
            set_install_path(readable_destination(self.path_var.get()))

    def hide_action_buttons(self):
        for widget in (self.action_button, self.update_button, self.chrome_button):
            widget.pack_forget()
            widget.configure(state="disabled")

    def fit_window(self):
        self.root.update_idletasks()
        self.root.geometry(f"760x{max(480, self.root.winfo_reqheight())}")

    def show_components(self, completed):
        self.completed_components = set(completed)
        percent = len(self.completed_components) * 20
        self.main_progress.configure(value=percent)
        self.percent_label.configure(text=f"{percent}%")
        for key, label in self.check_labels.items():
            valid = key in self.completed_components
            label.configure(text="✓" if valid else "○", fg=SUCCESS if valid else TEXT_SECONDARY,
                            font=("Segoe UI Symbol", 15, "bold"))
        if getattr(self, "busy", False) and hasattr(self, "progress") and self.progress.winfo_exists():
            self.progress.configure(value=percent)
            self.log_percent.configure(text=f"{percent}%")
        self.root.update_idletasks()

    def mark_component(self, key):
        self.show_components(self.completed_components | {key})

    def refresh_status(self):
        if self.busy:
            return

        self.hide_action_buttons()
        try:
            self.sync_install_path()
            self.info = get_installation_status()
        except (OSError, ValueError, RuntimeError) as error:
            self.info = {}
            self.status_label.configure(text="無法檢查安裝狀態", fg=WARNING)
            self.description_label.configure(text=str(error))
            self.show_components(set())
            self.refresh_folder_button()
            self.draw_steps()
            self.fit_window()
            return

        self.refresh_folder_button()
        status = self.info["status"]
        self.show_components(key for key in self.check_labels if self.info[key])
        self.action_button.configure(bg=PRIMARY, activebackground=PRIMARY_HOVER)
        action_available = False
        if status == "installed":
            self.status_label.configure(text="Native Host 已安裝", fg=SUCCESS)
            desc = ("可載入 Chrome 擴充功能、更新或解除安裝。" if self.info["worker"]
                    else "已安裝舊版，請使用更新功能加入相容模式。")
            self.description_label.configure(text=desc)
            self.action_button.configure(text="解除安裝", bg=DANGER, activebackground=DANGER_HOVER)
            action_available = (RESOURCE_PATH / "Installer" / "uninstall.ps1").is_file()
            if not action_available:
                self.description_label.configure(text=desc + " 缺少解除安裝腳本。")
            # A registered host is not proof that Chrome has loaded the extension.
            self.chrome_button.configure(state="normal")
            self.chrome_button.pack(side="right")
            # Hide unavailable update action without hiding uninstall/Chrome actions.
            try:
                payload_files()
                if not ownership_path().is_file():
                    raise ValueError("既有安裝沒有檔案歸屬紀錄。")
                owned_files()
            except (OSError, ValueError, RuntimeError, TypeError, AttributeError):
                self.description_label.configure(text=self.description_label.cget("text") + " 目前無法安全更新。")
            else:
                self.update_button.configure(state="normal")
        elif status in ("new", "broken"):
            self.status_label.configure(text="尚未安裝" if status == "new" else "安裝不完整", fg=WARNING)
            self.description_label.configure(text="尚未建立 Native Host 連線環境。" if status == "new" else "偵測到安裝設定異常，請執行修復。")
            self.action_button.configure(text="開始安裝" if status == "new" else "修復安裝")
            try:
                payload_files()
                if not (RESOURCE_PATH / "Installer" / "install.ps1").is_file():
                    raise FileNotFoundError("缺少安裝腳本。")
            except OSError as error:
                self.description_label.configure(text=str(error))
            else:
                action_available = True
        else:
            self.status_label.configure(text="其他位置已有安裝", fg=WARNING)
            self.description_label.configure(text=str(self.info["registry_path"]))

        if action_available:
            self.action_button.configure(state="normal")
            self.action_button.pack(side="right", padx=(8, 20), pady=14)
        if str(self.update_button.cget("state")) == "normal":
            self.update_button.pack(side="right", padx=8, pady=14)
        self.draw_steps()
        self.fit_window()

    def handle_update(self):
        if self.busy:
            return
        self.refresh_status()
        if str(self.update_button.cget("state")) == "disabled":
            return
        try:
            changes, _ = update_plan()
            if not changes:
                messagebox.showinfo(APP_NAME, "目前檔案與此安裝程式內的版本相同。", parent=self.root)
                return
            if not messagebox.askyesno(APP_NAME, f"將更新 {len(changes)} 個檔案。請先完全關閉 Chrome（包含背景程序），再按是。\n\n{ROOT_PATH}", parent=self.root):
                return
            count = apply_update()
            refresh_profile_binding()
            messagebox.showinfo(APP_NAME, f"已更新 {count} 個檔案。請重新開啟 Chrome，並在擴充功能頁面重新載入擴充功能。", parent=self.root)
        except (OSError, ValueError, RuntimeError, TypeError, AttributeError) as error:
            messagebox.showerror(APP_NAME, str(error), parent=self.root)
        finally:
            self.refresh_status()

    def confirm_uninstall(self):
        window = tk.Toplevel(self.root)
        window.title("解除安裝 GameVideoController")
        window.configure(bg=BG)
        window.transient(self.root)
        window.resizable(False, False)
        keep = tk.BooleanVar(master=window, value=True)
        result = None

        def finish(confirmed=False):
            nonlocal result
            if confirmed:
                result = keep.get()
            window.destroy()

        tk.Label(window, text="解除安裝 GameVideoController", bg=BG, fg=TEXT,
                 font=(FONT, 16, "bold")).pack(anchor="w", padx=22, pady=(20, 10))
        tk.Label(window, text="將移除 Chrome 擴充功能及 Native Host。",
                 bg=BG, fg=TEXT, font=(FONT, 11)).pack(anchor="w", padx=22)
        panel = tk.Frame(window, bg=PANEL, padx=12, pady=12)
        panel.pack(fill="x", padx=22, pady=16)
        tk.Checkbutton(panel, text="保留個人設定", variable=keep, bg=PANEL,
                       fg=TEXT, activebackground=PANEL, activeforeground=TEXT,
                       selectcolor=PANEL_DARK, font=(FONT, 11, "bold"),
                       anchor="w", highlightthickness=0).pack(fill="x")
        tk.Label(panel, text="保留快捷鍵、跳轉秒數及其他偏好，供下次安裝使用。\n取消勾選將在解除安裝成功後刪除設定檔。",
                 bg=PANEL, fg=TEXT_SECONDARY, font=(FONT, 10),
                 justify="left", wraplength=390).pack(anchor="w", padx=4, pady=(6, 0))
        footer = tk.Frame(window, bg=BG)
        footer.pack(fill="x", padx=22, pady=(0, 20))
        tk.Button(footer, text="取消", command=finish, bg=PANEL, fg=TEXT,
                  relief="flat", padx=18, pady=8).pack(side="right")
        tk.Button(footer, text="解除安裝", command=lambda: finish(True),
                  bg=DANGER, fg="white", activebackground=DANGER_HOVER,
                  activeforeground="white", relief="flat", padx=18, pady=8).pack(side="right", padx=(0, 8))
        window.protocol("WM_DELETE_WINDOW", finish)
        window.bind("<Escape>", lambda event: finish())
        self.place_child(window, self.root)
        window.grab_set()
        self.root.wait_window(window)
        return result

    def handle_action(self):

        if self.busy:
            return

        self.refresh_status()
        if str(self.action_button.cget("state")) == "disabled":
            return

        # 再次確認是否已有其他安裝位置
        registry_exists, _, _ = get_registry_info()
        registered_path = get_registered_install_path()

        if registry_exists and registered_path is None:

            messagebox.showerror(
                APP_NAME,
                "偵測到無法辨識的安裝紀錄。\n"
                "請先處理既有安裝設定。",
                parent=self.root
            )

            return

        if registered_path is not None:

            if normalize_path(registered_path) != normalize_path(ROOT_PATH):

                messagebox.showwarning(
                    APP_NAME,
                    "偵測到其他位置已有安裝。\n\n"
                    f"既有安裝位置：\n{registered_path}\n\n"
                    "請先解除安裝，再選擇新的安裝位置。",
                    parent=self.root
                )

                return

        self.refresh_status()
        if str(self.action_button.cget("state")) == "disabled":
            return
        status = self.info["status"]
        uninstall = status == "installed"
        action = "解除安裝" if uninstall else ("修復安裝" if status == "broken" else "安裝")
        if uninstall:
            keep = self.confirm_uninstall()
            if keep is None:
                return
            self.keep_personal_settings = keep
        elif not messagebox.askyesno(APP_NAME, f"確定要{action}？\n\n{ROOT_PATH}", parent=self.root):
            return
        extension_id = None
        if not uninstall:
            try:
                self.show_components(set())
                install_timing("開始安裝", reset=True)
                started = time.perf_counter()
                try:
                    prepare_install_files(self.mark_component)
                finally:
                    install_timing("本機檔案複製及驗證", started)
            except (OSError, ValueError, RuntimeError) as error:
                messagebox.showerror(APP_NAME, str(error), parent=self.root)
                self.refresh_status()
                return
            extension_id = self.choose_extension_id()
            if not extension_id:
                return
            # Recheck ownership after the user has interacted with Chrome.
            exists, _, _ = get_registry_info()
            registered = get_registered_install_path()
            if exists and (registered is None or normalize_path(registered) != normalize_path(ROOT_PATH)):
                messagebox.showerror(APP_NAME, "其他位置已有安裝，已停止操作。", parent=self.root)
                self.refresh_status()
                return
        script_dir = RESOURCE_PATH / "Installer"
        script = script_dir / ("uninstall.ps1" if uninstall else "install.ps1")
        if not script.is_file():
            messagebox.showerror(APP_NAME, f"找不到腳本：{script}", parent=self.root)
            return
        self.uninstalling = uninstall
        self.busy = True
        self.hide_action_buttons()
        self.log_window = tk.Toplevel(self.root)
        self.log_window.title(action + "進度")
        self.log_window.geometry("640x460")
        self.log_window.minsize(480, 360)
        self.log_window.configure(bg=BG)
        self.log_window.transient(self.root)
        if not self.uninstalling:
            self.log_window.grab_set()
        self.log_window.protocol("WM_DELETE_WINDOW", self.close_log)
        self.log = tk.Text(self.log_window, bg=PANEL_DARK, fg=TEXT, wrap="word", font=(FONT, 10), state="disabled")
        style = ttk.Style(self.log_window)
        style.theme_use("clam")
        style.configure("GVC.Horizontal.TProgressbar", background=PRIMARY, troughcolor=PANEL_DARK, bordercolor=PANEL_DARK, lightcolor=PRIMARY, darkcolor=PRIMARY)
        self.progress = ttk.Progressbar(self.log_window, mode="indeterminate" if uninstall else "determinate", maximum=100, style="GVC.Horizontal.TProgressbar")
        self.progress.pack(side="bottom", fill="x", padx=12, pady=(4, 12))
        self.log_percent = tk.Label(self.log_window, bg=BG, fg=PRIMARY, font=("Segoe UI", 12, "bold"))
        self.log_percent.pack(side="bottom", pady=(4, 0))
        if uninstall:
            self.progress.start(12)
            self.log_percent.configure(text="處理中…")
        else:
            self.show_components(self.completed_components)
        self.log.pack(fill="both", expand=True, padx=12, pady=12)
        self.place_child(self.log_window, self.root)
        args = ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script), "-ProjectRoot", str(ROOT_PATH)]
        args += ["-GuiConfirmed"] if uninstall else ["-GuiExtensionId", extension_id]
        if uninstall:
            threading.Thread(target=self.remove_chrome_then_uninstall, args=(args,), daemon=True).start()
        else:
            threading.Thread(target=self.run_script, args=(args,), daemon=True).start()
        self.root.after(80, self.poll_events)

    def open_chrome_extensions(self, parent):
        candidates = [Path(os.environ.get(key, "")) / "Google" / "Chrome" / "Application" / "chrome.exe"
                      for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA") if os.environ.get(key)]
        try:
            chrome = next((p for p in candidates if p.is_file()), None)
            subprocess.Popen([str(chrome) if chrome else "chrome.exe", "chrome://extensions/"])
        except OSError:
            messagebox.showinfo(APP_NAME, "請手動開啟 Chrome，並輸入 chrome://extensions/", parent=parent)

    def confirm_chrome_shutdown(self, parent):
        # No modal grab or focus stealing while waiting for Chrome.
        if not chrome_process_ids():
            return True
        old_grab = self.root.grab_current()
        if old_grab is not None:
            old_grab.grab_release()
        window = tk.Toplevel(self.root)
        window.title("暫時關閉 Chrome")
        window.configure(bg=BG)
        window.transient(parent)
        window.resizable(False, False)
        body = tk.Frame(window, bg=BG, padx=22, pady=18)
        body.pack(fill="both", expand=True)
        heading = tk.Label(body, text="需要暫時關閉 Chrome", bg=BG, fg=TEXT,
                           font=(FONT, 16, "bold"))
        heading.pack(anchor="w")
        description = tk.Label(body, text="本機安裝已完成。新增擴充功能前需要完整關閉 Chrome。\n是否由安裝程式協助關閉？請先儲存尚未完成的工作。",
                               bg=BG, fg=TEXT, font=(FONT, 11), wraplength=430, justify="left")
        description.pack(anchor="w", pady=(12, 8))
        status = tk.Label(body, text="", bg=BG, fg=TEXT_SECONDARY,
                          font=(FONT, 10), wraplength=430, justify="left")
        status.pack(anchor="w", fill="x", pady=(0, 10))
        buttons = tk.Frame(body, bg=BG)
        buttons.pack(fill="x")
        stop = threading.Event()
        messages = queue.Queue()
        outcome = False
        pending = False

        def close(ok=False):
            nonlocal outcome
            outcome = ok
            stop.set()
            window.destroy()

        def set_buttons(items):
            for child in buttons.winfo_children():
                child.destroy()
            for label, callback, secondary in items:
                self.make_button(buttons, label, callback, secondary=secondary).pack(side="right", padx=(8, 0))

        def manual(reason=""):
            nonlocal pending
            pending = False
            heading.configure(text="等待 Chrome 關閉")
            description.configure(text="請切換到 Chrome 並從選單選擇「結束」，如有背景程序也請正常結束。\n全部關閉後回到這個視窗，按下「繼續」。")
            status.configure(text=reason)
            set_buttons([("繼續", lambda: begin(False), False), ("取消", close, True)])

        def begin(automatic):
            nonlocal pending
            if pending:
                return
            pending = True
            heading.configure(text="正在關閉 Chrome" if automatic else "正在檢查 Chrome")
            description.configure(text="等待所有 Chrome 程序結束後自動繼續。")
            status.configure(text="正在處理…")
            set_buttons([("取消", close, True)])

            def work():
                try:
                    if automatic and not stop.is_set():
                        close_chrome_windows()
                    ok = await_chrome_closed(stop, 18 if automatic else 3,
                                            lambda msg: messages.put(("progress", msg)))
                    messages.put(("done", (ok, "" if ok else "Chrome 尚有程序執行中，請手動關閉。")))
                except Exception as error:
                    messages.put(("done", (False, str(error))))
            threading.Thread(target=work, daemon=True).start()

        def poll():
            try:
                while True:
                    kind, data = messages.get_nowait()
                    if kind == "progress":
                        status.configure(text=data)
                    else:
                        ok, reason = data
                        if ok:
                            close(True)
                            return
                        manual(reason)
            except queue.Empty:
                pass
            window.after(100, poll)

        set_buttons([("是", lambda: begin(True), False), ("否", manual, True), ("取消", close, True)])
        window.protocol("WM_DELETE_WINDOW", close)
        self.place_child(window, parent)
        window.after(100, poll)
        try:
            self.root.wait_window(window)
        finally:
            stop.set()
            if old_grab is not None and old_grab.winfo_exists():
                old_grab.grab_set()
        return outcome

    def finish_local_setup(self):
        # The successful Native Host stage automatically enters Chrome setup.
        window = self.log_window
        self.progress.configure(mode="determinate", value=80)
        self.log_percent.configure(text="80% — 本機安裝完成，準備加入擴充功能")
        self.main_progress.configure(value=80)
        self.percent_label.configure(text="80%")
        if self.show_install_success(window):
            return
        if not window.winfo_exists():
            return
        self.progress.configure(value=80)
        self.log_percent.configure(text="80% — 擴充功能尚未完成")
        self.main_progress.configure(value=80)
        self.percent_label.configure(text="80%")
        panel = tk.Frame(window, bg=BG)
        panel.pack(side="bottom", fill="x", before=self.log, padx=12, pady=6)
        tk.Label(panel, text="Native Host 已完成註冊；可以重試 Chrome 階段，不需要重新安裝。",
                 bg=BG, fg=TEXT, font=(FONT, 10), wraplength=460, justify="left").pack(anchor="w", pady=6)
        def retry():
            panel.destroy()
            self.finish_local_setup()
        self.make_button(panel, "重試 Chrome 安裝", retry).pack(side="left", padx=3)
        self.make_button(panel, "稍後處理", self.root.destroy, secondary=True).pack(side="right", padx=3)

    def retry_chrome_install(self):
        if self.busy:
            return
        self.refresh_status()
        if self.info.get("status") == "installed":
            self.show_install_success(self.root)

    def show_install_success(self, parent=None):
        parent = parent if parent is not None else self.log_window
        extension_id = self.choose_extension_id()
        if not extension_id:
            return False
        # Explicit, visible permission remains required for the tested
        # Chrome helper, including developer mode. No silent installation.
        if not messagebox.askyesno(APP_NAME,
                "將把 Game Video Controller 載入 Chrome 的 Default 個人設定檔。\n"
                "若尚未啟用開發人員模式，將由安裝程式協助開啟。\n\n"
                f"擴充功能來源：\n{EXTENSION_PATH}\n\n"
                "是否允許上述操作？", parent=parent, default="no"):
            return False
        self.busy = True
        self.hide_action_buttons()
        shutdown_started = time.perf_counter()
        try:
            if not self.confirm_chrome_shutdown(parent):
                return False
        except Exception as error:
            messagebox.showwarning(APP_NAME, f"無法確認 Chrome 已關閉：{error}", parent=parent)
            return False
        finally:
            install_timing("Chrome 關閉階段（含使用者等待）", shutdown_started)
            self.busy = False
            self.refresh_status()

        target = EXTENSION_PATH
        window = tk.Toplevel(self.root)
        window.title("Chrome 擴充功能安裝")
        window.configure(bg=BG)
        window.transient(parent)
        window.resizable(False, False)
        tk.Label(window, text="正在加入 Chrome 擴充功能…", bg=BG, fg=TEXT,
                 font=(FONT, 16, "bold")).pack(padx=24, pady=(18, 10))
        status_label = tk.Label(window, text="正在確認個人設定檔與來源路徑…", bg=BG, fg=TEXT,
                                wraplength=430, justify="left", font=(FONT, 11))
        status_label.pack(padx=24, pady=(0, 12))
        progress = ttk.Progressbar(window, mode="indeterminate", length=360)
        progress.pack(padx=24, pady=(0, 20))
        progress.start(15)
        self.place_child(window, parent)
        self.busy = True
        self.hide_action_buttons()
        window.protocol("WM_DELETE_WINDOW", lambda: None)
        old_grab = self.root.grab_current()
        if old_grab is not None:
            old_grab.grab_release()
        results = queue.Queue()
        final_result = None
        chrome_started = time.perf_counter()
        install_timing("開始 Chrome 擴充功能安裝")

        def report(message):
            # Avoid surfacing low-level accessibility diagnostics in the UI.
            updates = {
                "正在載入已確認的 GVC 擴充功能…": "正在載入擴充功能…",
                "Independent desktop extensions controls: PASS": "已確認 Chrome 擴充功能頁面",
                "Developer mode: PASS": "開發人員模式已就緒",
                "Independent desktop folder selection: PASS": "已選擇擴充功能資料夾",
                "Profile registration: PASS": "Chrome 登記已完成，正在驗證…",
            }
            if message in updates:
                install_timing(updates[message], chrome_started)
                results.put(("progress", updates[message]))

        def worker():
            try:
                import chrome_setup
                verify_install_stage(extension_id)
                if chrome_process_ids():
                    raise RuntimeError("Chrome 已再次開啟，請先關閉再重試。")
                status = chrome_setup.install_extension(target, extension_id, approved=True, report=report)
                if status not in ("loaded", "existing"):
                    raise RuntimeError("未完成 Chrome 擴充功能安裝。")
                if not chrome_setup.check_extension(ROOT_PATH, CHROME_DATA / "Default", extension_id):
                    raise RuntimeError("未確認 Chrome 擴充功能 ID 與來源。")
                verify_install_stage(extension_id)
                save_profile_binding({"Default"})
                results.put(("done", (True, "")))
            except Exception as error:
                results.put(("done", (False, str(error))))

        def poll():
            nonlocal final_result
            try:
                while True:
                    kind, value = results.get_nowait()
                    if kind == "progress":
                        status_label.configure(text=value)
                    else:
                        final_result = value
                        progress.stop()
                        window.destroy()
                        return
            except queue.Empty:
                window.after(100, poll)

        threading.Thread(target=worker, daemon=True).start()
        window.after(100, poll)
        self.root.wait_window(window)
        self.busy = False
        if old_grab is not None and old_grab.winfo_exists():
            old_grab.grab_set()
        self.refresh_status()
        ok, detail = final_result or (False, "未收到 Chrome 安裝結果。")
        install_timing("Chrome 擴充功能及關閉驗證完成" if ok else "Chrome 安裝未完成", chrome_started)
        if ok:
            if hasattr(self, "progress") and self.progress.winfo_exists():
                self.progress.configure(value=100)
                self.log_percent.configure(text="100% — 安裝完成")
            self.main_progress.configure(value=100)
            self.percent_label.configure(text="100%")
            messagebox.showinfo(APP_NAME, "安裝完成！按下確定後將開啟 Chrome 與擴充功能控制面板。", parent=parent)
            try:
                candidates = [Path(os.environ[key]) / "Google/Chrome/Application/chrome.exe"
                              for key in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA") if os.environ.get(key)]
                chrome = next((p for p in candidates if p.is_file()), None)
                if chrome is None:
                    raise FileNotFoundError("找不到 Chrome")
                subprocess.Popen([str(chrome), "--profile-directory=Default", "--new-window",
                                  f"chrome-extension://{extension_id}/welcome.html"])
            except OSError as error:
                messagebox.showwarning(APP_NAME, f"安裝已完成，但無法自動開啟 Chrome：{error}", parent=parent)
            self.root.destroy()
            return True
        messagebox.showwarning(APP_NAME, "Native Host 已安裝，Chrome 擴充功能尚未完成。\n" + detail, parent=parent)
        return False

    def guide_extension_install(self, parent=None):
        parent = parent if parent is not None else self.root
        window = tk.Toplevel(self.root)
        window.title("Chrome 擴充功能安裝引導")
        window.geometry("600x420")
        window.configure(bg=BG)
        window.transient(parent)
        window.grab_set()
        result = False

        def finish(ok=False):
            nonlocal result
            result = ok
            window.destroy()

        def open_chrome():
            self.open_chrome_extensions(window)

        def copy_path():
            window.clipboard_clear()
            window.clipboard_append(str(EXTENSION_PATH))
            window.update_idletasks()

        def open_folder():
            try:
                os.startfile(str(EXTENSION_PATH))
            except OSError as error:
                messagebox.showerror(APP_NAME, str(error), parent=window)

        tk.Label(window, text="載入 Chrome 擴充功能", font=(FONT, 18, "bold"), bg=BG, fg=TEXT).pack(anchor="w", padx=20, pady=(18, 10))
        tk.Label(window, text="1. 開啟 Chrome 擴充功能頁面。\n2. 開啟右上角的開發人員模式。\n3. 點擊載入未封裝項目，選擇下方資料夾。\n4. 若已載入相同 ID，請確認來源路徑；不同時才移除舊版。", justify="left", bg=BG, fg=TEXT, font=(FONT, 11)).pack(anchor="w", padx=20)
        path = tk.Entry(window, font=(FONT, 10), readonlybackground=PANEL, fg=TEXT)
        path.insert(0, str(EXTENSION_PATH))
        path.configure(state="readonly")
        path.pack(fill="x", padx=20, pady=12)
        buttons = tk.Frame(window, bg=BG)
        buttons.pack(fill="x", padx=20)
        for label, command in (("開啟 Chrome", open_chrome), ("複製路徑", copy_path), ("開啟資料夾", open_folder)):
            tk.Button(buttons, text=label, command=command, bg=PANEL, fg=TEXT, relief="flat", padx=8, pady=6).pack(side="left", padx=(0, 8))
        tk.Label(window, text="Native Host 已完成註冊。載入後請確認連線。\n取消不會解除 Native Host 註冊。", justify="left", bg=BG, fg=TEXT_SECONDARY, font=(FONT, 10)).pack(anchor="w", padx=20, pady=14)
        footer = tk.Frame(window, bg=BG)
        footer.pack(fill="x", padx=20)
        tk.Button(footer, text="已載入，完成", command=lambda: finish(True), bg=PRIMARY, fg="white", relief="flat", pady=8).pack(side="left", fill="x", expand=True)
        tk.Button(footer, text="取消", command=finish, bg=PANEL, fg=TEXT, relief="flat", pady=8, padx=15).pack(side="right", padx=(8, 0))
        window.protocol("WM_DELETE_WINDOW", finish)
        self.place_child(window, parent)
        self.root.wait_window(window)
        if result:
            try:
                refresh_profile_binding(wait=3)
            except OSError as error:
                messagebox.showwarning(APP_NAME, str(error), parent=parent)
        return result

    def choose_extension_id(self):
        # Derive the stable Chrome ID from the public key, not the path.
        try:
            bundled = json.loads((RESOURCE_PATH / "ChromeExtension" / "manifest.json").read_text(encoding="utf-8-sig"))
            installed = json.loads((EXTENSION_PATH / "manifest.json").read_text(encoding="utf-8-sig"))
            key = bundled["key"]
            if installed.get("key") != key:
                raise ValueError("安裝資料夾的擴充功能金鑰與內嵌版本不同。")
            public_key = base64.b64decode(key, validate=True)
            if not public_key:
                raise ValueError("公開金鑰為空。")
            return hashlib.sha256(public_key).hexdigest()[:32].translate(
                str.maketrans("0123456789abcdef", "abcdefghijklmnop")
            )
        except (OSError, ValueError, KeyError, TypeError) as error:
            messagebox.showerror(APP_NAME, f"無法取得固定擴充功能 ID：{error}", parent=self.root)
            return None

    def verify_live_chrome(self, extension_id, user_data, before):
        import chrome_install as ci
        report = lambda text: self.events.put(("chrome_remove_log", text))
        ci.comtypes.CoInitialize()
        window = identity = None
        try:
            window, identity = ci.open_extensions_page()
            hwnd = window.handle
            def check_page(url, titles=None):
                ci.check_foreground(hwnd)
                if titles and not window.window_text().startswith(titles):
                    return False
                values = []
                for edit in ci.Desktop(backend="uia").window(handle=hwnd).descendants(control_type="Edit"):
                    try:
                        values.append(edit.get_value())
                    except Exception:
                        pass
                return any(v in (url, url.removeprefix("chrome://"), url.rstrip("/"), url.removeprefix("chrome://").rstrip("/")) for v in values)
            # Identify the actual profile before treating an empty list as proof.
            ci.navigate_internal_page(hwnd, "chrome://version/")
            profiles = set(before[0]) if before else set()
            profile = None
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                if check_page("chrome://version/"):
                    root = ci.get_accessible(hwnd)
                    matches = [name for name in profiles if ci.find_control(root, {str(user_data / name)})]
                    if len(matches) == 1:
                        profile = matches[0]
                        break
                time.sleep(.2)
            ci.navigate_internal_page(hwnd, "chrome://extensions/")
            if profile is None:
                raise RuntimeError("無法確認目前 Chrome 個人資料，請手動確認。")
            report("正在讀取即時擴充功能清單：" + profile)
            names = {extension_id, "ID: " + extension_id, "ID：" + extension_id, "Game Video Controller"}
            markers = {"我的擴充功能", "我的扩展程序", "My extensions", "所有擴充功能", "All extensions", "移除", "删除", "Remove", "你尚未安裝任何擴充功能", "You don't have any extensions installed", "找不到任何擴充功能", "No extensions found"}
            deadline = time.monotonic() + 8
            stable = 0
            while time.monotonic() < deadline:
                if check_page("chrome://extensions/", ci.CHROME_TITLES):
                    root = ci.get_accessible(hwnd)
                    ready = ci.find_control(root, ci.DEVELOPER_NAMES, ci.ROLE_CHECKBOX) and ci.find_control(root, markers)
                    if ready:
                        if ci.find_control(root, names):
                            stable = 0
                        else:
                            stable += 1
                            if stable >= 3:
                                after = chrome_extension_snapshot(user_data, extension_id)
                                if after is None or any(p != profile for p, _ in after[3]):
                                    raise RuntimeError("其他 Chrome 個人資料仍有登記或無法讀取，請手動確認。")
                                report("[OK] 即時清單未發現 Game Video Controller：" + profile)
                                return True
                    else:
                        stable = 0
                else:
                    stable = 0
                time.sleep(.35)
            raise RuntimeError("即時清單仍有目標擴充功能，或無法確認清單已完整載入。")
        finally:
            if window is not None:
                ci.close_install_tab(window, identity, report)
            ci.comtypes.CoUninitialize()

    def remove_chrome_then_uninstall(self, args):
        # Background removal followed by live list verification.
        try:
            manifest = json.loads((EXTENSION_PATH / "manifest.json").read_text(encoding="utf-8-sig"))
            key = base64.b64decode(manifest["key"], validate=True)
            extension_id = hashlib.sha256(key).hexdigest()[:32].translate(str.maketrans("0123456789abcdef", "abcdefghijklmnop"))
            if extension_id != "abdamnlmiojjinkiahoplonedihhldla":
                raise ValueError("擴充功能 ID 不符")
            user_data = Path(os.environ["LOCALAPPDATA"]) / "Google" / "Chrome" / "User Data"
            bound = load_profile_binding()
            if bound is None:
                refresh_profile_binding()
                bound = load_profile_binding()
            else:
                refresh_profile_binding()
                bound = load_profile_binding() or bound
            self.events.put(("chrome_remove_log", "已記錄個人設定檔：" + (", ".join(sorted(bound)) if bound else "無，使用完整掃描")))
            while True:
                # Capture the registration BEFORE asking the extension to
                # uninstall itself. An accepted message alone is not success.
                self.events.put(("chrome_remove_log", "正在唯讀檢查 Chrome 擴充功能登記資料…"))
                before = chrome_extension_snapshot(user_data, extension_id, bound)
                can_verify = before is not None
                diagnostic = Path(os.environ["LOCALAPPDATA"]) / "GameVideoController-uninstall.log"
                def report_snapshot(label, snapshot):
                    text = label + (": 無法完整讀取" if snapshot is None else
                        ": " + (", ".join(f"{profile}/{name}" for profile, name in sorted(snapshot[3])) or "無登記紀錄"))
                    self.events.put(("chrome_remove_log", text))
                    try:
                        with diagnostic.open("a", encoding="utf-8") as log:
                            log.write(time.strftime("%Y-%m-%d %H:%M:%S ") + text + "\n")
                    except OSError:
                        pass
                report_snapshot("移除前", before)
                if before is not None and not before[3]:
                    time.sleep(.2)
                    after = chrome_extension_snapshot(user_data, extension_id, bound)
                    if chrome_removal_observed(before, after):
                        report_snapshot("已無擴充功能登記，跳過重複移除", after)
                        break
                token = secrets.token_hex(32)
                request = ROOT_PATH / ".gvc-uninstall-request.json"
                response = ROOT_PATH / (".gvc-uninstall-" + token + ".json")
                created = False
                detail = "未收到背景移除回覆，且尚無法驗證登記消失。擴充功能可能已移除，請勿僅依此訊息判定失敗。"
                confirmed = False
                try:
                    with request.open("x", encoding="utf-8") as f:
                        created = True
                        json.dump({"token": token, "expires": time.time() + 12}, f)
                    self.events.put(("chrome_remove_log", "正在背景通知 Chrome 擴充功能移除…"))
                    deadline = time.monotonic() + 12
                    acknowledged = False
                    next_scan = 0.0
                    absent_count = 0
                    last_snapshot = before
                    while time.monotonic() < deadline:
                        try:
                            result = json.loads(response.read_text(encoding="utf-8"))
                            if isinstance(result, dict) and result.get("token") == token:
                                state = result.get("state")
                                if state == "error":
                                    detail = "背景移除失敗：" + str(result.get("message", "未知錯誤"))
                                    break
                                if state == "success" and not acknowledged:
                                    self.events.put(("chrome_remove_log", "Chrome API 已回報成功，繼續確認其他個人資料。"))
                                if state in ("accepted", "success") and not acknowledged:
                                    acknowledged = True
                                    if not can_verify:
                                        detail = "Chrome 已接收移除指令，但無法取得可比對的原始登記資料。請確認擴充功能已消失。"
                                        break
                                    # Verification is read-only and independent of
                                    # the request expiry. Never shorten the deadline.
                                    deadline = max(deadline, time.monotonic() + 30)
                                    detail = "Chrome 已接收移除指令，但未能確認所有已偵測的個人資料均已移除擴充功能。"
                                    self.events.put(("chrome_remove_log", "Chrome 已接收指令，正在確認實際移除結果…"))
                        except (OSError, ValueError):
                            pass

                        now = time.monotonic()
                        if can_verify and now >= next_scan:
                            after = chrome_extension_snapshot(user_data, extension_id, bound)
                            if after != last_snapshot:
                                report_snapshot("移除後", after)
                                last_snapshot = after
                            next_scan = time.monotonic() + .15
                            if chrome_removal_observed(before, after):
                                absent_count += 1
                                if absent_count >= 2:
                                    confirmed = True
                                    self.events.put(("chrome_remove_log", "[OK] 已確認擴充功能登記消失。"))
                                    break
                            else:
                                absent_count = 0
                        time.sleep(.1)
                finally:
                    if created:
                        request.unlink(missing_ok=True)
                    response.unlink(missing_ok=True)
                if not confirmed and can_verify:
                    # A final automatic recheck covers a preference write at
                    # the polling deadline, without issuing another request.
                    after = chrome_extension_snapshot(user_data, extension_id, bound)
                    if chrome_removal_observed(before, after):
                        time.sleep(.15)
                        confirmed = chrome_removal_observed(before, chrome_extension_snapshot(user_data, extension_id, bound))
                if not confirmed:
                    detail += "\n本機資料尚未確認移除，不會自動開啟 Chrome 頁面。"
                if confirmed:
                    break
                report_snapshot("最終驗證", chrome_extension_snapshot(user_data, extension_id, bound))
                # Record only extension-specific metadata, not unrelated profile data.
                try:
                    with diagnostic.open("a", encoding="utf-8") as log:
                        for profile, name in sorted((before or ((), (), (), ()))[3]):
                            try:
                                entry = json.loads((user_data / profile / name).read_text(encoding="utf-8-sig")).get("extensions", {}).get("settings", {}).get(extension_id)
                                fields = {k: entry.get(k) for k in ("state", "location", "disable_reasons", "path") if k in entry} if isinstance(entry, dict) else None
                                log.write(time.strftime("%Y-%m-%d %H:%M:%S ") + f"{profile}/{name}: {fields!r}\n")
                            except (OSError, ValueError, AttributeError):
                                log.write(f"{profile}/{name}: 無法讀取詳細狀態\n")
                except OSError:
                    pass
                detail += "\n\n診斷日誌：" + str(diagnostic)
                # Recheck without sending another destructive request. The user
                # can inspect Chrome or close it normally to flush preferences.
                while True:
                    reply = queue.Queue(maxsize=1)
                    self.events.put(("chrome_remove_confirm", (detail, reply)))
                    decision = reply.get()
                    if decision == "confirmed":
                        confirmed = True
                        break
                    if decision == "recheck":
                        try:
                            if chrome_removal_observed(before, chrome_extension_snapshot(user_data, extension_id, bound)):
                                confirmed = True
                                break
                        except Exception as error:
                            detail = "即時清單驗證：" + str(error)
                        continue
                    if decision == "retry":
                        break
                    self.events.put(("chrome_remove_cancel", None))
                    return
                if confirmed:
                    break
            self.events.put(("chrome_remove_log", "Chrome 移除已確認，開始解除 Native Host 註冊…"))
            self.run_script(args)
        except Exception as error:
            self.events.put(("chrome_remove_log", str(error)))
            self.events.put(("chrome_remove_cancel", None))

    def run_script(self, args):
        code = -1
        started = time.perf_counter()
        try:
            with subprocess.Popen(args, cwd=str(ROOT_PATH), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW) as process:
                for line in process.stdout:
                    self.events.put(("log", line))
                code = process.wait()
                if code == 0 and self.uninstalling:
                    self.events.put(("log", "等待相容模式 Worker 自動結束…\n"))
                    deadline = time.monotonic() + 22
                    last = None
                    while True:
                        try:
                            if not worker_process_present():
                                self.events.put(("log", "[OK] 未偵測到 Worker，立即繼續。\n"))
                                break
                        except OSError as error:
                            self.events.put(("log", f"無法檢查 Worker：{error}；停止自動清理。\n"))
                            code = -2
                            break
                        remaining = max(0, int(deadline - time.monotonic() + .999))
                        if remaining != last:
                            self.events.put(("countdown", remaining))
                            last = remaining
                        if remaining == 0:
                            self.events.put(("log", "Worker 尚未結束；不強制終止，停止自動清理。\n"))
                            code = -2
                            break
                        time.sleep(.1)
        except Exception as error:
            self.events.put(("log", str(error) + "\n"))
        finally:
            if not self.uninstalling:
                install_timing("Native Host 註冊腳本", started)
            self.events.put(("done", code))

    def poll_events(self):
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
            if kind == "chrome_remove_log":
                self.log.configure(state="normal")
                self.log.insert("end", value + "\n")
                self.log.see("end")
                self.log.configure(state="disabled")
                self.log_percent.configure(text="Chrome 移除 / 解除註冊處理中…")
                continue
            if kind == "chrome_remove_confirm":
                detail, reply = value
                self.progress.stop()
                self.log_percent.configure(text="等待確認 Chrome 移除")
                # Inline, non-modal controls: never lock the user out of Chrome
                # or PowerShell while waiting for verification.
                self.log_window.grab_release()
                self.log.configure(state="normal")
                self.log.insert("end", detail + "\n請切換至 Chrome 確認；也可正常關閉 Chrome 後重新驗證。\n")
                self.log.see("end")
                self.log.configure(state="disabled")
                panel = tk.Frame(self.log_window, bg=BG)
                panel.pack(side="bottom", fill="x", before=self.log, padx=12, pady=6)
                def choose(decision, panel=panel, reply=reply):
                    panel.destroy()
                    self.log_window.protocol("WM_DELETE_WINDOW", self.close_log)
                    reply.put_nowait(decision)
                    self.progress.start(12)
                for label, decision in (("重新驗證", "recheck"), ("已確認移除", "confirmed"), ("重試移除", "retry"), ("取消", "cancel")):
                    self.make_button(panel, label, lambda d=decision, cb=choose: cb(d), secondary=True).pack(side="left", padx=3)
                self.log_window.protocol("WM_DELETE_WINDOW", lambda cb=choose: cb("cancel"))
                continue
            if kind == "chrome_remove_cancel":
                self.busy = False
                self.progress.stop()
                self.log_percent.configure(text="解除安裝已停止")
                self.refresh_status()
                messagebox.showwarning(APP_NAME, "未完成 Chrome 移除確認，未解除 Native Host 註冊或清理檔案。", parent=self.log_window)
                return
            if kind == "countdown":
                self.progress.stop()
                self.progress.configure(mode="determinate", value=70 + (22-value)*25/22)
                self.log_percent.configure(text=f"等待 Worker 結束：剩餘 {value} 秒")
                continue
            if kind == "log":
                self.log.configure(state="normal")
                self.log.insert("end", value)
                self.log.see("end")
                self.log.configure(state="disabled")
                if not self.uninstalling:
                    if "Native Host JSON 已建立" in value and check_manifest():
                        self.mark_component("manifest")
                    # Reserve the final 20% for successful script completion and verification.
            else:
                self.busy = False
                self.progress.stop()
                if not self.uninstalling:
                    self.refresh_status()
                if not self.uninstalling:
                    percent = len(self.completed_components) * 20
                    self.progress.configure(value=percent)
                    self.log_percent.configure(text=f"{percent}%")
                if self.uninstalling:
                    self.progress.configure(mode="determinate", value=95 if value == 0 else 0)
                    self.log_percent.configure(text="解除註冊完成，等待清理確認" if value == 0 else "解除安裝失敗")
                if value == 0:
                    if self.uninstalling:
                        try:
                            clear_profile_binding()
                        except OSError as error:
                            messagebox.showwarning(APP_NAME, "個人設定檔紀錄清理失敗：" + str(error), parent=self.log_window)
                        if messagebox.askyesno(APP_NAME, "Chrome 移除已確認，Native Host 已解除註冊。\n\n是否清理本安裝程式建立且未修改的檔案？\n既有檔案及使用者資料將保留。", parent=self.log_window):
                            try:
                                removed, remaining = cleanup_owned_files()
                                messagebox.showinfo(APP_NAME, f"已清理 {removed} 個檔案，保留 {remaining} 個未能安全清理的紀錄檔案。", parent=self.log_window)
                            except (OSError, ValueError, RuntimeError, TypeError, AttributeError) as error:
                                messagebox.showwarning(APP_NAME, f"解除註冊成功，但檔案清理未完成：{error}", parent=self.log_window)
                        settings_file = Path(os.environ["LOCALAPPDATA"]) / "GameVideoControllerData" / "settings.json"
                        if settings_file.is_file() and not getattr(self, "keep_personal_settings", True):
                            try:
                                settings_file.unlink()
                            except OSError as error:
                                messagebox.showwarning(APP_NAME, "個人設定刪除失敗：" + str(error), parent=self.log_window)
                        self.path_var.set(str(DEFAULT_INSTALL_PATH))
                        self.refresh_status()
                    if self.uninstalling:
                        self.progress.configure(value=100)
                        self.log_percent.configure(text="100% — 解除註冊流程完成")
                        messagebox.showinfo(APP_NAME, "解除註冊流程完成。按下確定後關閉安裝程式。", parent=self.log_window)
                        self.root.destroy()
                        return
                    elif getattr(self, "info", {}).get("status") == "installed":
                        self.finish_local_setup()
                        return
                    else:
                        messagebox.showwarning(APP_NAME, "安裝腳本已完成，但安裝狀態尚未確認正常，請重新檢查。", parent=self.log_window)
                    self.close_log()
                else:
                    messagebox.showerror(APP_NAME, "Native Host 已解除註冊，但 Worker 尚未確認結束，未清理檔案。請關閉 Chrome 並確認 Worker 已結束。" if value == -2 else f"操作失敗（代碼 {value}），請查看執行訊息。", parent=self.log_window)
                return
        self.root.after(80, self.poll_events)

    def close_log(self):
        if not self.busy:
            self.log_window.destroy()

    def close_window(self):
        if self.busy:
            messagebox.showwarning(APP_NAME, "請等待目前操作完成。", parent=self.root)
        elif messagebox.askyesno(APP_NAME, "確定要關閉安裝程式嗎？", parent=self.root, default="no"):
            self.root.destroy()


# ==================================================
# 程式入口
# ==================================================

if __name__ == "__main__":

    root = tk.Tk()

    app = InstallationManager(root)

    root.mainloop()
