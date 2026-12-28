
import os
import sys
import json
import winreg
import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
import subprocess
import threading
import queue
import re
from pathlib import Path


# ==================================================
# 基本設定
# ==================================================

APP_NAME = "Game Video Controller"
APP_VERSION = "2.0.0"

HOST_NAME = "com.gamevideocontroller.host"

REGISTRY_PATH = (
    r"Software\Google\Chrome\NativeMessagingHosts"
    + "\\"
    + HOST_NAME
)

if getattr(sys, "frozen", False):
    ROOT_PATH = Path(sys.executable).resolve().parent
else:
    ROOT_PATH = Path(__file__).resolve().parent.parent

RESOURCE_PATH = Path(getattr(sys, "_MEIPASS", ROOT_PATH))

ASSETS_PATH = RESOURCE_PATH / "Assets"

EXE_PATH = ROOT_PATH / "Build" / "native_host.exe"

MANIFEST_PATH = (
    ROOT_PATH / "NativeHost" / f"{HOST_NAME}.json"
)

EXTENSION_PATH = ROOT_PATH / "ChromeExtension"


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
        self.root.geometry("600x580")
        self.root.resizable(False, False)
        self.root.configure(bg=BG)

        self.busy = False
        self.events = queue.Queue()
        self.root.protocol("WM_DELETE_WINDOW", self.close_window)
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
        height = 580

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

    def refresh_status(self):
        if self.busy:
            return

        try:
            self.info = get_installation_status()

        except OSError as error:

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

            if not (
                self.info["exe"]
                and self.info["extension"]
            ):

                self.action_button.configure(
                    text="缺少必要檔案",
                    state="disabled"
                )

    def handle_action(self):

        if self.busy:
            return
        self.refresh_status()
        if str(self.action_button.cget("state")) == "disabled":
            return
        status = self.info["status"]
        uninstall = status == "installed"
        action = "解除安裝" if uninstall else ("修復安裝" if status == "broken" else "安裝")
        if not messagebox.askyesno(APP_NAME, f"確定要{action}？", parent=self.root):
            return
        extension_id = None if uninstall else self.choose_extension_id()
        if not uninstall and not extension_id:
            return
        script_dir = Path(getattr(sys, "_MEIPASS", ROOT_PATH)) / "Installer"
        script = script_dir / ("uninstall.ps1" if uninstall else "install.ps1")
        if not script.is_file():
            messagebox.showerror(APP_NAME, f"找不到腳本：{script}", parent=self.root)
            return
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

    def choose_extension_id(self):
        found = {}
        data = Path(os.environ.get("LOCALAPPDATA", "")) / "Google" / "Chrome" / "User Data"
        try:
            profiles = list(data.iterdir())
        except OSError:
            profiles = []
        for profile in profiles:
            if not profile.is_dir():
                continue
            for filename in ("Preferences", "Secure Preferences"):
                try:
                    settings = json.loads((profile / filename).read_text(encoding="utf-8-sig")).get("extensions", {}).get("settings", {})
                    for key, value in settings.items():
                        path = value.get("path", "")
                        if re.fullmatch(r"[a-p]{32}", key) and os.path.isabs(path) and normalize_path(path) == normalize_path(EXTENSION_PATH):
                            found.setdefault(key, set()).add(profile.name)
                except (OSError, ValueError, TypeError, AttributeError):
                    continue
        ids = sorted(found)
        if len(ids) == 1:
            return ids[0]
        if ids:
            choices = "\n".join(f"{i+1}. {key} ({', '.join(sorted(found[key]))})" for i, key in enumerate(ids))
            choice = simpledialog.askinteger(APP_NAME, "請選擇擴充功能編號：\n" + choices, minvalue=1, maxvalue=len(ids), parent=self.root)
            return ids[choice-1] if choice is not None else None
        while True:
            value = simpledialog.askstring(APP_NAME, "無法自動偵測 ID。請先在 chrome://extensions/ 載入 ChromeExtension，再輸入 32 碼擴充功能 ID。", parent=self.root)
            if value is None:
                return None
            if re.fullmatch(r"[a-p]{32}", value.strip()):
                return value.strip()
            messagebox.showwarning(APP_NAME, "ID 必須為 32 個 a-p 小寫字母。", parent=self.root)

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
                    messagebox.showinfo(APP_NAME, "操作完成，已重新檢查安裝狀態。", parent=self.log_window)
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
