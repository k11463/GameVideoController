
import os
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
APP_VERSION = "2.1.0"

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

BG = "#101521"
PANEL = "#1b2231"
PANEL_DARK = "#0b101a"

TEXT = "#f1f5f9"
TEXT_SECONDARY = "#94a3b8"

PRIMARY = "#5751c9"
PRIMARY_HOVER = "#6d67df"

DANGER = "#a32e40"
DANGER_HOVER = "#c43b50"

SUCCESS = "#4ade80"
WARNING = "#fbbf24"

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
    if not native.is_file() or not all((extension / name).is_file() for name in required):
        raise FileNotFoundError("找不到完整的內嵌安裝資源，請確認 Build 與 ChromeExtension。")
    files = [(native, Path("Build") / native.name)]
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
        if not (relative.parts[0] == "ChromeExtension" or relative == Path("Build/native_host.exe")):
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


def prepare_install_files():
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
    try:
        for source, destination in pending:
            destination.parent.mkdir(parents=True, exist_ok=True)
            with source.open("rb") as src, destination.open("xb") as dst:
                created.append(destination)
                shutil.copyfileobj(src, dst)
            owned[destination.relative_to(ROOT_PATH).as_posix()] = file_digest(destination)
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
        "extension": extension_exists
    }


# ==================================================
# GUI
# ==================================================

class InstallationManager:

    def __init__(self, root):

        self.root = root

        self.root.title(APP_NAME)
        self.root.geometry("600x750")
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

        width = 600
        height = 750

        x = (self.root.winfo_screenwidth() - width) // 2
        y = (self.root.winfo_screenheight() - height) // 2

        self.root.geometry(
            f"{width}x{height}+{x}+{y}"
        )

    def build_ui(self):

        container = tk.Frame(
            self.root,
            bg=BG
        )

        container.pack(
            fill="both",
            expand=True,
            padx=24,
            pady=24
        )

        # 標題

        tk.Label(
            container,
            text=APP_NAME,
            font=(FONT, 22, "bold"),
            bg=BG,
            fg=TEXT
        ).pack(anchor="w")

        tk.Label(
            container,
            text="Native Host 安裝管理工具",
            font=(FONT, 11),
            bg=BG,
            fg=TEXT_SECONDARY
        ).pack(anchor="w", pady=(2, 4))

        tk.Label(
            container,
            text=f"VERSION {APP_VERSION}",
            font=("Segoe UI", 9),
            bg=BG,
            fg=TEXT_SECONDARY
        ).pack(anchor="w")

        # 安裝狀態

        status_panel = tk.Frame(
            container,
            bg=PANEL
        )

        status_panel.pack(
            fill="x",
            pady=(20, 12)
        )

        tk.Label(
            status_panel,
            text="目前安裝狀態",
            font=(FONT, 10),
            bg=PANEL,
            fg=TEXT_SECONDARY
        ).pack(
            anchor="w",
            padx=16,
            pady=(12, 4)
        )

        self.status_label = tk.Label(
            status_panel,
            font=(FONT, 20, "bold"),
            bg=PANEL,
            fg=TEXT
        )

        self.status_label.pack(
            anchor="w",
            padx=16
        )

        self.description_label = tk.Label(
            status_panel,
            font=(FONT, 10),
            bg=PANEL,
            fg=TEXT_SECONDARY,
            wraplength=500,
            justify="left"
        )

        self.description_label.pack(
            anchor="w",
            padx=16,
            pady=(6, 14)
        )

        # 安裝位置
        path_panel = tk.Frame(container, bg=PANEL)
        path_panel.pack(fill="x", pady=(0, 12))
        tk.Label(path_panel, text="安裝位置", font=(FONT, 11, "bold"),
                 bg=PANEL, fg=TEXT).pack(anchor="w", padx=16, pady=(10, 4))
        path_row = tk.Frame(path_panel, bg=PANEL)
        path_row.pack(fill="x", padx=16)
        self.path_var = tk.StringVar(value=str(ROOT_PATH))
        self.path_entry = tk.Entry(path_row, textvariable=self.path_var,
                                   font=(FONT, 10), bg=PANEL_DARK, fg=TEXT,
                                   insertbackground=TEXT, disabledbackground=PANEL_DARK,
                                   disabledforeground=TEXT_SECONDARY, relief="flat")
        self.path_entry.pack(side="left", fill="x", expand=True, ipady=6)
        self.browse_button = tk.Button(path_row, text="瀏覽", command=self.browse_install_path,
                                       bg=PRIMARY, fg=TEXT, relief="flat")
        self.browse_button.pack(side="right", padx=(8, 0))
        self.default_button = tk.Button(path_panel, text="恢復預設路徑", command=self.reset_install_path,
                                        bg=PANEL, fg=TEXT_SECONDARY, relief="flat")
        self.default_button.pack(anchor="w", padx=16, pady=(2, 6))
        self.path_entry.bind("<Return>", lambda event: self.refresh_status())
        self.path_entry.bind("<FocusOut>", lambda event: self.refresh_status())

        # 系統檢查

        check_panel = tk.Frame(
            container,
            bg=PANEL_DARK
        )

        check_panel.pack(
            fill="x",
            pady=(0, 16)
        )

        tk.Label(
            check_panel,
            text="系統檢查",
            font=(FONT, 11, "bold"),
            bg=PANEL_DARK,
            fg=TEXT
        ).pack(
            anchor="w",
            padx=16,
            pady=(12, 6)
        )

        self.check_labels = {}

        checks = [
            ("extension", "Chrome 擴充功能檔案"),
            ("exe", "Native Host 執行檔"),
            ("manifest", "Native Host JSON"),
            ("registry", "Windows Registry")
        ]

        for key, name in checks:

            row = tk.Frame(
                check_panel,
                bg=PANEL_DARK
            )

            row.pack(
                fill="x",
                padx=16,
                pady=5
            )

            tk.Label(
                row,
                text=name,
                font=(FONT, 10),
                bg=PANEL_DARK,
                fg=TEXT
            ).pack(side="left")

            label = tk.Label(
                row,
                font=(FONT, 10),
                bg=PANEL_DARK
            )

            label.pack(side="right")

            self.check_labels[key] = label

        tk.Frame(
            check_panel,
            height=8,
            bg=PANEL_DARK
        ).pack()

        # 按鈕

        buttons = tk.Frame(
            container,
            bg=BG
        )

        buttons.pack(fill="x")

        self.action_button = tk.Button(
            buttons,
            font=(FONT, 12, "bold"),
            fg=TEXT,
            bg=PRIMARY,
            activeforeground=TEXT,
            activebackground=PRIMARY_HOVER,
            relief="flat",
            cursor="hand2",
            pady=10,
            command=self.handle_action
        )

        self.action_button.pack(
            side="left",
            fill="x",
            expand=True,
            padx=(0, 8)
        )

        tk.Button(
            buttons,
            text="關閉",
            font=(FONT, 11),
            bg="#303747",
            fg=TEXT,
            activebackground="#414b5e",
            activeforeground=TEXT,
            relief="flat",
            cursor="hand2",
            width=10,
            pady=10,
            command=self.close_window
        ).pack(side="right")

        self.update_button = tk.Button(
            container, text="檢查更新 / 覆蓋更新", font=(FONT, 10),
            bg=PRIMARY, fg=TEXT, relief="flat", command=self.handle_update,
            state="disabled"
        )
        self.update_button.pack(fill="x", pady=(8, 0))

        tk.Button(
            container,
            text="重新檢查",
            font=(FONT, 10),
            bg=BG,
            fg=TEXT_SECONDARY,
            activebackground=BG,
            activeforeground=TEXT,
            relief="flat",
            cursor="hand2",
            command=self.refresh_status
        ).pack(pady=(8, 0))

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
        self.update_button.configure(state="normal" if status == "installed" else "disabled")

        for key, label in self.check_labels.items():

            valid = self.info[key]

            label.configure(
                text="正常" if valid else "缺少或異常",
                fg=SUCCESS if valid else WARNING
            )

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
                text="Native Host 已正確註冊至 Windows。"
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
        if not messagebox.askyesno(APP_NAME, f"確定要{action}？\n\n{ROOT_PATH}", parent=self.root):
            return
        extension_id = None
        if not uninstall:
            try:
                prepare_install_files()
            except (OSError, ValueError, RuntimeError) as error:
                messagebox.showerror(APP_NAME, str(error), parent=self.root)
                self.refresh_status()
                return
            if not self.guide_extension_install():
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
        self.progress = ttk.Progressbar(self.log_window, mode="indeterminate")
        self.progress.pack(fill="x", padx=12)
        self.progress.start(12)
        self.log_close = tk.Button(self.log_window, text="關閉", command=self.close_log, state="disabled")
        self.log_close.pack(pady=10)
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
        tk.Button(buttons, text="開啟 Chrome 擴充功能管理頁面", command=lambda: self.open_chrome_extensions(window), bg=PRIMARY, fg=TEXT, relief="flat", padx=12, pady=8).pack(side="left", fill="x", expand=True)
        tk.Button(buttons, text="關閉", command=window.destroy, bg=PANEL, fg=TEXT, relief="flat", padx=16, pady=8).pack(side="right", padx=(8, 0))
        window.update_idletasks()
        x = (window.winfo_screenwidth() - window.winfo_reqwidth()) // 2
        y = (window.winfo_screenheight() - window.winfo_reqheight()) // 2
        window.geometry(f"+{x}+{y}")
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
        tk.Button(footer, text="已載入，繼續安裝", command=lambda: finish(True), bg=PRIMARY, fg=TEXT, relief="flat", pady=8).pack(side="left", fill="x", expand=True)
        tk.Button(footer, text="取消", command=finish, bg=PANEL, fg=TEXT, relief="flat", pady=8, padx=15).pack(side="right", padx=(8, 0))
        window.protocol("WM_DELETE_WINDOW", finish)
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
            else:
                self.busy = False
                self.progress.stop()
                self.log_close.configure(state="normal")
                self.refresh_status()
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
