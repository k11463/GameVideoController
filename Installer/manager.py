
import os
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
    """Copy missing payload files only; never overwrite existing files."""
    files = payload_files()
    registered = get_registered_install_path()
    if get_registry_info()[0] and (registered is None or normalize_path(registered) != normalize_path(ROOT_PATH)):
        raise ValueError("其他位置已有安裝，無法釋放檔案。")
    owned = owned_files()
    pending = []
    for source, relative in files:
        destination = ROOT_PATH / relative
        if not destination.resolve().is_relative_to(ROOT_PATH):
            raise ValueError(f"檔案路徑超出安裝目錄：{destination}")
        if destination.exists():
            if not destination.is_file() or not filecmp.cmp(source, destination, shallow=False):
                raise FileExistsError(f"已有不同內容的檔案，不會覆蓋：{destination}")
        else:
            pending.append((source, destination))
    created = []
    def report_components():
        if on_component is None:
            return
        for key, group in (("exe", [pair for pair in files if pair[1] == Path("Build/native_host.exe")]),
                           ("worker", [pair for pair in files if pair[1] == Path("Build/hotkey_worker.exe")]),
                           ("extension", [pair for pair in files if pair[1].parts[0] == "ChromeExtension"])):
            if group and all((ROOT_PATH / rel).is_file() and filecmp.cmp(src, ROOT_PATH / rel, shallow=False) for src, rel in group):
                on_component(key)
    try:
        report_components()
        for source, destination in pending:
            destination.parent.mkdir(parents=True, exist_ok=True)
            with source.open("rb") as src, destination.open("xb") as dst:
                created.append(destination)
                shutil.copyfileobj(src, dst)
            owned[destination.relative_to(ROOT_PATH).as_posix()] = file_digest(destination)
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

class InstallationManager:

    def __init__(self, root):

        self.root = root

        self.root.title(APP_NAME)
        self.root.geometry("760x560")
        self.root.resizable(False, False)
        self.root.configure(bg=BG)

        self.busy = False
        self.events = queue.Queue()
        self.root.protocol("WM_DELETE_WINDOW", self.close_window)

        initialize_install_path()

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
        self.path_panel = tk.Frame(container, bg=PANEL, highlightbackground="#efdfcf", highlightthickness=1)
        self.path_panel.pack(fill="x", pady=(0, 12))
        tk.Label(self.path_panel, text="安裝位置", font=(FONT, 11, "bold"), bg=PANEL, fg=TEXT).pack(anchor="w", padx=16, pady=(12, 6))
        path_row = tk.Frame(self.path_panel, bg=PANEL)
        path_row.pack(fill="x", padx=16)
        self.path_var = tk.StringVar(value=str(ROOT_PATH))
        self.path_entry = tk.Entry(path_row, textvariable=self.path_var, font=(FONT, 10), bg=BG, fg=TEXT,
                                   insertbackground=TEXT, relief="flat", highlightthickness=1, highlightbackground="#e6d9cc")
        self.path_entry.pack(side="left", fill="x", expand=True, ipady=7)
        self.browse_button = self.make_button(path_row, "瀏覽", self.browse_install_path, secondary=True)
        self.browse_button.pack(side="right", padx=(10, 0))
        self.default_button = self.make_button(self.path_panel, "恢復預設路徑", self.reset_install_path, secondary=True)
        self.default_button.pack(anchor="w", padx=16, pady=8)
        self.path_entry.bind("<Return>", lambda e: self.refresh_status())
        self.path_entry.bind("<FocusOut>", lambda e: self.refresh_status())
        self.check_panel = tk.Frame(container, bg=PANEL, highlightbackground="#efdfcf", highlightthickness=1)
        self.check_panel.pack(fill="x", pady=(0, 12))
        tk.Label(self.check_panel, text="安裝元件", font=(FONT, 11, "bold"), bg=PANEL, fg=TEXT).grid(row=0, column=0, columnspan=2, sticky="w", padx=16, pady=(12, 6))
        self.check_labels = {}
        checks = [("extension", "Chrome 擴充功能"), ("exe", "Native Host"), ("worker", "相容模式 Worker"), ("manifest", "連線設定"), ("registry", "系統註冊")]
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
        style.configure("GVC.Horizontal.TProgressbar", background=PRIMARY, troughcolor="#eadbcb", bordercolor="#eadbcb", lightcolor=PRIMARY, darkcolor=PRIMARY)
        self.main_progress = ttk.Progressbar(progress_row, maximum=100, mode="determinate", style="GVC.Horizontal.TProgressbar")
        self.main_progress.pack(side="left", fill="x", expand=True, ipady=3)
        self.completed_components = set()
        footer = tk.Frame(self.root, bg=PANEL, highlightbackground="#efdfcf", highlightthickness=1)
        footer.pack(side="bottom", fill="x", before=container)
        self.make_button(footer, "重新檢查", self.refresh_status, secondary=True).pack(side="left", padx=20, pady=14)
        self.action_button = self.make_button(footer, "開始安裝", self.handle_action)
        self.action_button.pack(side="right", padx=(8, 20), pady=14)
        self.update_button = self.make_button(footer, "更新 / 修復", self.handle_update)
        self.update_button.pack(side="right", padx=8, pady=14)
        self.make_button(footer, "關閉", self.close_window, secondary=True).pack(side="right", pady=14)
        self.root.option_add("*Button.font", (FONT, 10))

    def make_button(self, parent, text, command, secondary=False):
        return tk.Button(parent, text=text, command=command, font=(FONT, 10, "bold"),
                         bg=PANEL_DARK if secondary else PRIMARY,
                         fg=TEXT if secondary else "white", activebackground="#f5dfc8" if secondary else PRIMARY_HOVER,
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
        c.create_line(xs[0], 46, xs[-1], 46, fill="#eadbcb", width=3)
        if active:
            c.create_line(xs[0], 46, xs[active], 46, fill=PRIMARY, width=3)
        for i, (x, name) in enumerate(zip(xs, names)):
            c.create_text(x, 17, text=name, font=(FONT, 10), fill=TEXT if i <= active else TEXT_SECONDARY)
            c.create_oval(x-13, 33, x+13, 59, fill=PRIMARY if i <= active else PANEL, outline=PRIMARY if i <= active else "#e3d4c5", width=2)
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

    def sync_install_path(self):
        registry_exists, _, _ = get_registry_info()
        registered = get_registered_install_path()
        if registry_exists:
            self.path_panel.pack_forget()
        elif not self.path_panel.winfo_manager():
            self.path_panel.pack(fill="x", pady=(0, 12), before=self.check_panel)
        state = "disabled" if registry_exists else "normal"
        for widget in (self.path_entry, self.browse_button, self.default_button):
            widget.configure(state=state)
        if registry_exists:
            if registered is None:
                raise ValueError("無法辨識既有安裝紀錄，已鎖定安裝位置。")
            set_install_path(registered)
            self.path_var.set(str(ROOT_PATH))
        else:
            raw = os.path.expandvars(self.path_var.get().strip())
            if not raw or not Path(raw).is_absolute():
                raise ValueError("請輸入完整的絕對安裝路徑。")
            set_install_path(raw)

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

        self.update_button.configure(state="disabled")
        try:
            self.sync_install_path()
            self.info = get_installation_status()

        except (OSError, ValueError, RuntimeError) as error:

            self.status_label.configure(
                text="無法檢查安裝狀態",
                fg=WARNING
            )

            self.description_label.configure(
                text=str(error)
            )

            self.action_button.configure(
                text="無法操作",
                state="disabled"
            )

            return

        status = self.info["status"]
        self.root.update_idletasks()
        self.root.geometry(f"760x{max(480, self.root.winfo_reqheight())}")
        self.draw_steps()
        if status == "installed":
            if not self.update_button.winfo_manager():
                self.update_button.pack(side="right", padx=8, pady=14)
        else:
            self.update_button.pack_forget()
        self.update_button.configure(state="normal" if status == "installed" else "disabled")

        self.show_components(key for key in self.check_labels if self.info[key])

        self.action_button.configure(
            state="normal",
            bg=PRIMARY,
            activebackground=PRIMARY_HOVER
        )

        if status == "installed":

            self.status_label.configure(
                text="已正常安裝",
                fg=SUCCESS
            )

            self.description_label.configure(
                text=("程式已就緒，可更新或解除安裝。" if self.info["worker"] else "已安裝舊版，請使用更新功能加入相容模式。")
            )

            self.action_button.configure(
                text="解除安裝",
                bg=DANGER,
                activebackground=DANGER_HOVER
            )

        elif status == "new":

            self.status_label.configure(
                text="尚未安裝",
                fg=WARNING
            )

            self.description_label.configure(
                text="尚未建立 Native Host 連線環境。"
            )

            self.action_button.configure(
                text="開始安裝"
            )

        elif status == "broken":

            self.status_label.configure(
                text="安裝不完整",
                fg=WARNING
            )

            self.description_label.configure(
                text="偵測到安裝設定異常，請執行修復。"
            )

            self.action_button.configure(
                text="修復安裝"
            )

        else:

            self.status_label.configure(
                text="其他位置已有安裝",
                fg=WARNING
            )

            self.description_label.configure(
                text=str(self.info["registry_path"])
            )

            self.action_button.configure(
                text="無法操作",
                state="disabled"
            )

        if status in ("new", "broken"):
            try:
                payload_files()
            except OSError:
                self.action_button.configure(text="缺少安裝資源", state="disabled")
            else:
                self.action_button.configure(text="修復安裝" if status == "broken" else "開始安裝")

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
            messagebox.showinfo(APP_NAME, f"已更新 {count} 個檔案。請重新開啟 Chrome，並在擴充功能頁面重新載入擴充功能。", parent=self.root)
        except (OSError, ValueError, RuntimeError, TypeError, AttributeError) as error:
            messagebox.showerror(APP_NAME, str(error), parent=self.root)
        finally:
            self.refresh_status()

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
        if not messagebox.askyesno(APP_NAME, (f"確定要{action}？" if uninstall else f"確定要{action}？\n\n{ROOT_PATH}"), parent=self.root):
            return
        extension_id = None
        if not uninstall:
            try:
                self.show_components(set())
                prepare_install_files(self.mark_component)
            except (OSError, ValueError, RuntimeError) as error:
                messagebox.showerror(APP_NAME, str(error), parent=self.root)
                self.refresh_status()
                return
            if status == "new" and not self.guide_extension_install():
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
        self.action_button.configure(state="disabled")
        self.log_window = tk.Toplevel(self.root)
        self.log_window.title(action + "進度")
        self.log_window.geometry("640x400")
        self.log_window.configure(bg=BG)
        self.log_window.transient(self.root)
        self.log_window.grab_set()
        self.log_window.protocol("WM_DELETE_WINDOW", self.close_log)
        self.log = tk.Text(self.log_window, bg=PANEL_DARK, fg=TEXT, wrap="word", font=(FONT, 10), state="disabled")
        self.log.pack(fill="both", expand=True, padx=12, pady=12)
        style = ttk.Style(self.log_window)
        style.theme_use("clam")
        style.configure("GVC.Horizontal.TProgressbar", background=PRIMARY, troughcolor=PANEL_DARK, bordercolor=PANEL_DARK, lightcolor=PRIMARY, darkcolor=PRIMARY)
        self.progress = ttk.Progressbar(self.log_window, mode="indeterminate" if uninstall else "determinate", maximum=100, style="GVC.Horizontal.TProgressbar")
        self.progress.pack(fill="x", padx=12)
        self.log_percent = tk.Label(self.log_window, bg=BG, fg=PRIMARY, font=("Segoe UI", 12, "bold"))
        self.log_percent.pack(pady=(4, 0))
        if uninstall:
            self.progress.start(12)
            self.log_percent.configure(text="處理中…")
        else:
            self.show_components(self.completed_components)
        self.log_close = self.make_button(self.log_window, "關閉", self.close_log)
        self.log_close.configure(state="disabled")
        self.log_close.pack(pady=10)
        self.place_child(self.log_window, self.root)
        args = ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script), "-ProjectRoot", str(ROOT_PATH)]
        args += ["-GuiConfirmed"] if uninstall else ["-GuiExtensionId", extension_id]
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

    def show_install_success(self):
        window = tk.Toplevel(self.root)
        window.title("安裝完成")
        window.configure(bg=BG)
        window.resizable(False, False)
        window.transient(self.log_window)
        window.grab_set()
        tk.Label(window, text="安裝成功！", font=(FONT, 20, "bold"), bg=BG, fg=SUCCESS).pack(anchor="w", padx=24, pady=(24, 12))
        tk.Label(window, text="Native Host 已完成註冊。\n請前往 Chrome 擴充功能管理頁面，\n點擊 Game Video Controller 的重新載入（↻）按鈕，\n再開啟擴充功能確認連線狀態。", font=(FONT, 11), bg=BG, fg=TEXT, justify="left", wraplength=440).pack(anchor="w", padx=24, pady=(0, 20))
        buttons = tk.Frame(window, bg=BG)
        buttons.pack(fill="x", padx=24, pady=(0, 24))
        tk.Button(buttons, text="開啟 Chrome 擴充功能管理頁面", command=lambda: self.open_chrome_extensions(window), bg=PRIMARY, fg="white", relief="flat", padx=12, pady=8).pack(side="left", fill="x", expand=True)
        tk.Button(buttons, text="關閉", command=window.destroy, bg=PANEL, fg=TEXT, relief="flat", padx=16, pady=8).pack(side="right", padx=(8, 0))
        self.place_child(window, self.log_window)
        self.root.wait_window(window)

    def guide_extension_install(self):
        window = tk.Toplevel(self.root)
        window.title("Chrome 擴充功能安裝引導")
        window.geometry("600x420")
        window.configure(bg=BG)
        window.transient(self.root)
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
        tk.Label(window, text="1. 開啟 Chrome 擴充功能頁面。\n2. 開啟右上角的開發人員模式。\n3. 點擊載入未封裝項目，選擇下方資料夾。\n4. 請移除舊版擴充功能，再載入此資料夾。", justify="left", bg=BG, fg=TEXT, font=(FONT, 11)).pack(anchor="w", padx=20)
        path = tk.Entry(window, font=(FONT, 10), readonlybackground=PANEL, fg=TEXT)
        path.insert(0, str(EXTENSION_PATH))
        path.configure(state="readonly")
        path.pack(fill="x", padx=20, pady=12)
        buttons = tk.Frame(window, bg=BG)
        buttons.pack(fill="x", padx=20)
        for label, command in (("開啟 Chrome", open_chrome), ("複製路徑", copy_path), ("開啟資料夾", open_folder)):
            tk.Button(buttons, text=label, command=command, bg=PANEL, fg=TEXT, relief="flat", padx=8, pady=6).pack(side="left", padx=(0, 8))
        tk.Label(window, text="載入完成後，按下繼續以註冊固定擴充功能 ID。\n取消時會保留已準備的檔案，下次可繼續安裝。", justify="left", bg=BG, fg=TEXT_SECONDARY, font=(FONT, 10)).pack(anchor="w", padx=20, pady=14)
        footer = tk.Frame(window, bg=BG)
        footer.pack(fill="x", padx=20)
        tk.Button(footer, text="已載入，繼續安裝", command=lambda: finish(True), bg=PRIMARY, fg="white", relief="flat", pady=8).pack(side="left", fill="x", expand=True)
        tk.Button(footer, text="取消", command=finish, bg=PANEL, fg=TEXT, relief="flat", pady=8, padx=15).pack(side="right", padx=(8, 0))
        window.protocol("WM_DELETE_WINDOW", finish)
        self.place_child(window, self.root)
        self.root.wait_window(window)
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

    def run_script(self, args):
        code = -1
        try:
            with subprocess.Popen(args, cwd=str(ROOT_PATH), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace", creationflags=subprocess.CREATE_NO_WINDOW) as process:
                for line in process.stdout:
                    self.events.put(("log", line))
                code = process.wait()
                if code == 0 and self.uninstalling:
                    self.events.put(("log", "等待相容模式 Worker 自動結束…\n"))
                    time.sleep(22)
        except Exception as error:
            self.events.put(("log", str(error) + "\n"))
        finally:
            self.events.put(("done", code))

    def poll_events(self):
        while True:
            try:
                kind, value = self.events.get_nowait()
            except queue.Empty:
                break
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
                self.log_close.configure(state="normal")
                self.refresh_status()
                if not self.uninstalling:
                    percent = len(self.completed_components) * 20
                    self.progress.configure(value=percent)
                    self.log_percent.configure(text=f"{percent}%")
                if value == 0:
                    if self.uninstalling:
                        if messagebox.askyesno(APP_NAME, "Native Host 已解除註冊。請先在 Chrome 移除舊擴充功能。\n\n是否清理本安裝程式建立且未修改的檔案？\n既有檔案及使用者資料將保留。", parent=self.log_window):
                            try:
                                removed, remaining = cleanup_owned_files()
                                messagebox.showinfo(APP_NAME, f"已清理 {removed} 個檔案，保留 {remaining} 個未能安全清理的紀錄檔案。", parent=self.log_window)
                            except (OSError, ValueError, RuntimeError, TypeError, AttributeError) as error:
                                messagebox.showwarning(APP_NAME, f"解除註冊成功，但檔案清理未完成：{error}", parent=self.log_window)
                        self.path_var.set(str(DEFAULT_INSTALL_PATH))
                        self.refresh_status()
                    if self.uninstalling:
                        messagebox.showinfo(APP_NAME, "操作完成，已重新檢查安裝狀態。", parent=self.log_window)
                    elif getattr(self, "info", {}).get("status") == "installed":
                        self.show_install_success()
                    else:
                        messagebox.showwarning(APP_NAME, "安裝腳本已完成，但安裝狀態尚未確認正常，請重新檢查。", parent=self.log_window)
                    self.close_log()
                else:
                    messagebox.showerror(APP_NAME, f"操作失敗（代碼 {value}），請查看執行訊息。", parent=self.log_window)
                return
        self.root.after(80, self.poll_events)

    def close_log(self):
        if not self.busy:
            self.log_window.destroy()

    def close_window(self):
        if self.busy:
            messagebox.showwarning(APP_NAME, "請等待目前操作完成。", parent=self.root)
        else:
            self.root.destroy()


# ==================================================
# 程式入口
# ==================================================

if __name__ == "__main__":

    root = tk.Tk()

    app = InstallationManager(root)

    root.mainloop()
