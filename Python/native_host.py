
import ctypes
import settings_store
import json
import struct
import sys
import threading
import queue
import time
import re
from pathlib import Path

from ctypes import wintypes
from hotkey_worker import WorkerBridge, validate_settings as validate_worker_settings


user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# Windows 快捷鍵修飾鍵
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

# Windows 訊息
WM_HOTKEY = 0x0312
WM_TIMER = 0x0113
WM_QUIT = 0x0012
WM_UPDATE_HOTKEYS = 0x8001
WM_WORKER_EVENT = 0x8002
PM_NOREMOVE = 0x0000

# Windows API 回傳型別
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
user32.GetMessageW.restype = ctypes.c_int
user32.SetTimer.argtypes = (wintypes.HWND, ctypes.c_size_t, wintypes.UINT, ctypes.c_void_p)
user32.SetTimer.restype = ctypes.c_size_t
user32.KillTimer.argtypes = (wintypes.HWND, ctypes.c_size_t)
user32.KillTimer.restype = wintypes.BOOL

# 預設快捷鍵
DEFAULT_HOTKEYS = {
    "toggle": {
        "modifiers": MOD_CONTROL | MOD_ALT,
        "key": 0x77
    },
    "backward": {
        "modifiers": MOD_CONTROL | MOD_ALT,
        "key": 0x76
    },
    "forward": {
        "modifiers": MOD_CONTROL | MOD_ALT,
        "key": 0x78
    },
    "mute": {
        "modifiers": MOD_CONTROL | MOD_ALT,
        "key": 0x79
    }
}

# 跨執行緒訊息佇列
message_queue = queue.Queue()
worker_queue = queue.Queue()

# 防止多執行緒同時寫入 stdout
write_lock = threading.Lock()


def send_message(data):
    """使用 Chrome Native Messaging 格式傳送資料"""

    payload = json.dumps(data).encode("utf-8")
    header = struct.pack("<I", len(payload))

    with write_lock:
        sys.stdout.buffer.write(header + payload)
        sys.stdout.buffer.flush()


def read_message():
    """讀取 Chrome 傳來的訊息"""

    header = sys.stdin.buffer.read(4)

    if len(header) != 4:
        return None

    length = struct.unpack("<I", header)[0]

    if length > 1024 * 1024:
        return None

    payload = sys.stdin.buffer.read(length)

    if len(payload) != length:
        return None

    return json.loads(payload.decode("utf-8"))


class HotkeyManager:
    """管理 Windows 全域快捷鍵"""

    
    def __init__(self):
        self.registered = {}
        self.mouse_bindings = {}
        self.mouse_previous = {}
        self.current_settings = {
            action: config.copy()
            for action, config in DEFAULT_HOTKEYS.items()
        }
        self.next_id = 1

        # 手動啟用狀態
        self.enabled = False

        # 錄製時暫停狀態
        self.suspended = False


    def validate(self, settings):
        """驗證快捷鍵設定"""

        if not isinstance(settings, dict):
            raise ValueError("快捷鍵設定格式錯誤")

        if set(settings) != set(DEFAULT_HOTKEYS):
            raise ValueError("快捷鍵功能不完整或包含未知功能")

        used = set()

        for action, config in settings.items():

            if not isinstance(config, dict):
                raise ValueError(f"設定格式錯誤：{action}")

            modifiers = config.get("modifiers")
            key = config.get("key")

            if type(modifiers) is not int:
                raise ValueError(f"修飾鍵格式錯誤：{action}")

            if modifiers < 0 or modifiers > 0x000F:
                raise ValueError(f"無效的修飾鍵：{action}")

            if type(key) is not int or not 1 <= key <= 254:
                raise ValueError(f"無效的按鍵：{action}")

            # 不允許單獨使用修飾鍵
            if key in (
                0x10, 0x11, 0x12,
                0x5B, 0x5C,
                0xA0, 0xA1, 0xA2,
                0xA3, 0xA4, 0xA5
            ):
                raise ValueError(f"不能單獨使用修飾鍵：{action}")

            combination = (modifiers, key)

            if combination in used:
                raise ValueError(f"快捷鍵重複：{action}")

            used.add(combination)

    def unregister_all(self):
        """解除所有已註冊的快捷鍵"""

        self.mouse_bindings.clear()
        self.mouse_previous.clear()
        for hotkey_id in list(self.registered):

            if user32.UnregisterHotKey(None, hotkey_id):
                del self.registered[hotkey_id]

        if self.registered:
            raise RuntimeError("部分快捷鍵解除註冊失敗")


    def register_all(self, settings):
        """註冊指定的快捷鍵設定"""

        self.validate(settings)

        for action, config in settings.items():

            hotkey_id = self.next_id

            self.next_id += 1

            if self.next_id > 0xBFFF:
                self.next_id = 1

            modifiers = config["modifiers"]
            key = config["key"]

            if key in (5, 6):
                self.mouse_bindings[(modifiers, key)] = action
                self.mouse_previous[key] = bool(user32.GetAsyncKeyState(key) & 0x8000)
                continue

            success = user32.RegisterHotKey(
                None,
                hotkey_id,
                modifiers | MOD_NOREPEAT,
                key
            )

            if not success:
                error_code = ctypes.get_last_error()

                raise RuntimeError(
                    f"快捷鍵註冊失敗：{action} "
                    f"(Windows Error {error_code})"
                )

            self.registered[hotkey_id] = action

        self.current_settings = {
            action: config.copy()
            for action, config in settings.items()
        }

    
    def update(self, settings):
        """更新快捷鍵，失敗時嘗試恢復原本設定"""

        self.validate(settings)

        if self.suspended:
            raise RuntimeError("請先結束快捷鍵錄製再儲存設定")

        # 停用時只更新設定，不註冊快捷鍵
        if not self.enabled:
            self.unregister_all()

            self.current_settings = {
                action: config.copy()
                for action, config in settings.items()
            }
            return

        if (
            settings == self.current_settings
            and len(self.registered) + len(self.mouse_bindings) == len(settings)
        ):
            return

        previous_settings = {
            action: config.copy()
            for action, config in self.current_settings.items()
        }

        try:
            self.unregister_all()
            self.register_all(settings)

        except Exception as error:

            try:
                self.unregister_all()
                self.register_all(previous_settings)

            except Exception as restore_error:

                self.enabled = False
                self.current_settings = previous_settings

                try:
                    self.unregister_all()
                except Exception:
                    pass

                raise RuntimeError(
                    f"{error}；原快捷鍵恢復失敗："
                    f"{restore_error}"
                ) from restore_error

            raise RuntimeError(
                f"{error}；已恢復原本快捷鍵"
            ) from error


    def set_enabled(self, enabled):
        """手動啟用或停用全域快捷鍵"""

        if type(enabled) is not bool:
            raise ValueError("快捷鍵啟用狀態格式錯誤")

        # 停用快捷鍵
        if not enabled:
            self.enabled = False
            self.unregister_all()
            return

        # 錄製期間只更新啟用狀態
        if self.suspended:
            self.enabled = True
            self.unregister_all()
            return

        # 已正常啟用，不重複註冊
        if (
            self.enabled
            and len(self.registered) + len(self.mouse_bindings) == len(self.current_settings)
        ):
            return

        self.enabled = False

        try:
            self.unregister_all()
            self.register_all(self.current_settings)

        except Exception:
            self.unregister_all()
            raise

        self.enabled = True


    
    def suspend(self):
        """錄製期間暫停全域快捷鍵"""

        self.suspended = True
        self.unregister_all()

    def resume(self):
        """結束錄製，依照啟用狀態恢復快捷鍵"""

        # 手動停用時，不重新註冊
        if not self.enabled:
            self.unregister_all()
            self.suspended = False
            return

        if (
            not self.suspended
            and len(self.registered) + len(self.mouse_bindings) == len(self.current_settings)
        ):
            return

        self.suspended = True

        try:
            self.unregister_all()
            self.register_all(self.current_settings)

        except Exception:
            self.unregister_all()
            raise

        self.suspended = False

    def poll_mouse(self):
        if not self.enabled or self.suspended or not self.mouse_bindings:
            return
        down = lambda vk: bool(user32.GetAsyncKeyState(vk) & 0x8000)
        mods = sum(flag for flag, keys in ((1,(0x12,)),(2,(0x11,)),(4,(0x10,)),(8,(0x5B,0x5C))) if any(down(k) for k in keys))
        for key in self.mouse_previous:
            pressed = down(key)
            if pressed and not self.mouse_previous[key]:
                action = self.mouse_bindings.get((mods,key))
                if action:
                    send_message({"type":"HOTKEY", "action":action})
            self.mouse_previous[key] = pressed

    def get_action(self, hotkey_id):
        """取得快捷鍵對應功能"""

        if not self.enabled or self.suspended:
            return None

        return self.registered.get(hotkey_id)



class ModeManager:
    """Keep standard mode until a user-approved Worker is connected.

    All mutations are made by the native host's Windows message thread.
    The bridge thread only queues status and action events.
    """

    def __init__(self, thread_id):
        self.standard = HotkeyManager()
        self.thread_id = thread_id
        self.mode = "standard"
        self.worker = None
        self.revision = 0
        self.mode_error = ""

    @property
    def enabled(self):
        return self.standard.enabled

    @property
    def suspended(self):
        return self.standard.suspended

    @property
    def current_settings(self):
        return self.standard.current_settings

    @property
    def mode_state(self):
        if self.mode == "compatibility":
            return "active"
        if self.worker is not None:
            return "starting"
        return "standard"

    def status(self):
        return {
            "enabled": self.enabled,
            "suspended": self.suspended,
            "hotkeys": self.current_settings,
            "mode": self.mode,
            "modeState": self.mode_state,
            "modeError": self.mode_error,
        }

    def _notify(self):
        send_message({"type": "HOTKEY_MODE_STATUS", **self.status()})

    def _callback(self, bridge, kind, data):
        worker_queue.put((bridge, kind, data))
        user32.PostThreadMessageW(self.thread_id, WM_WORKER_EVENT, 0, 0)

    def _push(self):
        self.revision += 1
        try:
            self.worker.configure(self.current_settings,
                                  self.enabled and not self.suspended,
                                  self.revision)
        except Exception as exc:
            self._restore_standard("管理員 Worker 設定傳送失敗：" + str(exc))
            self._notify()
            raise RuntimeError(self.mode_error) from exc

    def _restore_standard(self, error=""):
        worker, self.worker = self.worker, None
        if worker:
            worker.close()
        was_compatibility = self.mode == "compatibility"
        self.mode = "standard"
        self.mode_error = error
        if was_compatibility:
            try:
                if self.enabled and not self.suspended:
                    self.standard.set_enabled(True)
            except Exception as exc:
                self.standard.enabled = False
                self.mode_error = (error + "；" if error else "") + "標準模式恢復失敗：" + str(exc)

    def set_mode(self, mode):
        if mode not in ("standard", "compatibility"):
            raise ValueError("無效的快捷鍵模式")
        if mode == "standard":
            self._restore_standard()
            if self.mode_error:
                raise RuntimeError(self.mode_error)
            return
        if self.worker is not None:
            return
        validate_worker_settings(self.current_settings)
        self.mode_error = ""
        self.worker = WorkerBridge(self._callback)
        try:
            self.worker.start()
        except Exception:
            self._restore_standard("無法啟動管理員 Worker")
            raise

    def process_worker_event(self, bridge, kind, data):
        if bridge is not self.worker:
            return  # Ignore stale callbacks from stopped sessions.
        if kind == "ready":
            try:
                self.standard.unregister_all()
                self.mode = "compatibility"
                self._push()
            except Exception as exc:
                if self.worker is not None:
                    # Even a partial unregister is repaired by re-registering.
                    self.mode = "compatibility"
                    self._restore_standard("相容模式切換失敗：" + str(exc))
            self._notify()
        elif kind == "lost":
            self._restore_standard(data.get("message", "管理員 Worker 連線中斷"))
            self._notify()
        elif kind == "action":
            if (
                self.mode == "compatibility"
                and self.enabled
                and not self.suspended
                and data.get("revision") == self.revision
                and data.get("action") in DEFAULT_HOTKEYS
            ):
                send_message({"type": "HOTKEY", "action": data["action"]})

    def update(self, settings):
        if self.mode == "standard":
            return self.standard.update(settings)
        if self.suspended:
            raise RuntimeError("請先結束快捷鍵錄製再儲存設定")
        self.standard.validate(settings)
        new_settings = validate_worker_settings(settings)
        previous = self.standard.current_settings
        self.standard.current_settings = new_settings
        try:
            self._push()
        except Exception:
            # The requested settings were not confirmed. Restore the old ones
            # in whichever mode remains active.
            try:
                self.standard.update(previous)
            except Exception:
                self.standard.current_settings = previous
                self.standard.enabled = False
                try:
                    self.standard.unregister_all()
                except Exception:
                    pass
            raise

    def set_enabled(self, enabled):
        if self.mode == "standard":
            return self.standard.set_enabled(enabled)
        if type(enabled) is not bool:
            raise ValueError("快捷鍵啟用狀態格式錯誤")
        self.standard.enabled = enabled
        self._push()

    def suspend(self):
        if self.mode == "standard":
            return self.standard.suspend()
        self.standard.suspended = True
        self._push()

    def resume(self):
        if self.mode == "standard":
            return self.standard.resume()
        self.standard.suspended = False
        self._push()

    def get_action(self, hotkey_id):
        if self.mode == "standard":
            return self.standard.get_action(hotkey_id)
        return None

    def heartbeat(self):
        if self.mode == "compatibility" and self.worker:
            try:
                self.worker.heartbeat()
            except Exception:
                self._restore_standard("管理員 Worker 心跳傳送失敗")
                self._notify()

    def unregister_all(self):
        if self.worker:
            self.worker.close()
            self.worker = None
        self.standard.unregister_all()


def input_worker(thread_id):
    """接收 Chrome 訊息並通知主執行緒"""

    while True:

        try:
            message = read_message()

            if message is None:
                break

            message_queue.put(message)

            success = user32.PostThreadMessageW(
                thread_id,
                WM_UPDATE_HOTKEYS,
                0,
                0
            )

            if not success:
                break

        except Exception:
            break

    user32.PostThreadMessageW(
        thread_id,
        WM_QUIT,
        0,
        0
    )



# Local, same-user installer request; never expose a network listener.
INSTALL_ROOT = (Path(sys.executable).resolve().parent.parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent)
UNINSTALL_REQUEST = INSTALL_ROOT / ".gvc-uninstall-request.json"
active_uninstall = None


def read_uninstall_request():
    try:
        data = json.loads(UNINSTALL_REQUEST.read_text(encoding="utf-8"))
        token = data.get("token")
        expires = data.get("expires")
        if isinstance(token, str) and re.fullmatch(r"[0-9a-f]{64}", token) and type(expires) in (int, float) and 0 < expires - time.time() <= 15:
            return token
    except (OSError, ValueError, AttributeError):
        pass
    return None


def uninstall_tick():
    global active_uninstall
    token = read_uninstall_request()
    if token and token != active_uninstall:
        active_uninstall = token
        send_message({"type": "INSTALLER_UNINSTALL", "token": token})


def uninstall_reply(message, manager):
    token = message.get("token")
    if not token or token != active_uninstall or token != read_uninstall_request():
        return
    state = message.get("state")
    if state not in ("accepted", "success", "error"):
        return
    if state == "accepted":
        manager.unregister_all()
        manager.standard.enabled = False
    target = INSTALL_ROOT / (".gvc-uninstall-" + token + ".json")
    # Atomic publication; unique temporary name per native process.
    import os
    temp = target.with_name(target.name + "." + str(os.getpid()) + ".tmp")
    try:
        temp.write_text(json.dumps({"token": token, "state": state, "message": str(message.get("message", ""))[:500]}), encoding="utf-8")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)
    if state == "accepted":
        send_message({"type": "INSTALLER_UNINSTALL_COMMIT", "token": token})


def process_message(message, manager):
    """在主執行緒處理 Chrome 傳來的指令"""

    if not isinstance(message, dict):
        return

    message_type = message.get("type")
    request_id = message.get("requestId")

    if message_type == "INSTALLER_UNINSTALL_RESULT":
        uninstall_reply(message, manager)
        return

    if message_type in ("GET_PREFERENCES", "SAVE_PREFERENCES"):
        response = {"type": "PREFERENCES_RESULT", "requestId": request_id}
        try:
            if message_type == "GET_PREFERENCES":
                data = settings_store.load(validate_worker_settings)
            else:
                data = settings_store.save(message.get("settings"), validate_worker_settings)
            response.update(success=True, settings=data)
        except Exception as error:
            response.update(success=False, message=str(error))
        send_message(response)
        return

    # 心跳檢測
    if message_type == "PING":

        send_message({
            "type": "PONG",
            "requestId": request_id,
            "success": True
        })

        return

    # 指令對應的回覆類型
    response_types = {
        "SET_HOTKEYS": "HOTKEYS_UPDATED",
        "SET_HOTKEYS_ENABLED": "HOTKEYS_ENABLED_UPDATED",
        "SUSPEND_HOTKEYS": "HOTKEYS_SUSPENDED",
        "RESUME_HOTKEYS": "HOTKEYS_RESUMED",
        "GET_HOTKEYS": "HOTKEYS_STATUS",
        "SET_HOTKEY_MODE": "HOTKEY_MODE_STATUS",
        "GET_HOTKEY_MODE": "HOTKEY_MODE_STATUS"
    }

    if message_type not in response_types:
        return

    response = {
        "type": response_types[message_type],
        "requestId": request_id
    }

    try:

        if message_type == "SET_HOTKEYS":
            manager.update(message.get("hotkeys"))

        elif message_type == "SET_HOTKEYS_ENABLED":
            manager.set_enabled(message.get("enabled"))

        elif message_type == "SUSPEND_HOTKEYS":
            manager.suspend()

        elif message_type == "RESUME_HOTKEYS":
            manager.resume()

        elif message_type == "SET_HOTKEY_MODE":
            manager.set_mode(message.get("mode"))

        response["success"] = True

    except Exception as error:

        response["success"] = False
        response["message"] = str(error)

    # 統一回傳目前快捷鍵狀態
    response.update(manager.status())

    send_message(response)


def main():

    thread_id = kernel32.GetCurrentThreadId()
    manager = ModeManager(thread_id)

    msg = wintypes.MSG()

    # 提前建立 Windows 訊息佇列
    user32.PeekMessageW(
        ctypes.byref(msg),
        None,
        0,
        0,
        PM_NOREMOVE
    )

    timer_id = 0
    uninstall_timer = 0
    mouse_timer = 0
    try:
        timer_id = user32.SetTimer(None, 0, 5000, None)
        if not timer_id:
            raise RuntimeError("無法建立 Worker 心跳計時器")

        uninstall_timer = user32.SetTimer(None, 0, 250, None)
        if not uninstall_timer:
            raise RuntimeError("無法建立解除安裝計時器")

        mouse_timer = user32.SetTimer(None, 0, 10, None)
        if not mouse_timer:
            raise RuntimeError("無法建立滑鼠計時器")

        # 啟動 Chrome 訊息監聽執行緒
        reader = threading.Thread(
            target=input_worker,
            args=(thread_id,),
            daemon=True
        )

        reader.start()

        
        send_message({
            "type": "READY",
            "message": "Python 已啟動，等待快捷鍵設定",
            **manager.status()
        })


        while True:

            result = user32.GetMessageW(
                ctypes.byref(msg),
                None,
                0,
                0
            )

            if result == -1:
                raise RuntimeError("Windows 訊息讀取失敗")

            if result == 0:
                break

            # 處理全域快捷鍵
            if msg.message == WM_HOTKEY:

                action = manager.get_action(msg.wParam)

                if action:

                    send_message({
                        "type": "HOTKEY",
                        "action": action
                    })

            elif msg.message == WM_TIMER and msg.wParam == mouse_timer:
                if manager.mode == "standard":
                    manager.standard.poll_mouse()

            elif msg.message == WM_TIMER and msg.wParam == uninstall_timer:
                uninstall_tick()

            elif msg.message == WM_TIMER and msg.wParam == timer_id:
                manager.heartbeat()

            elif msg.message == WM_WORKER_EVENT:
                while True:
                    try:
                        bridge, kind, data = worker_queue.get_nowait()
                    except queue.Empty:
                        break
                    manager.process_worker_event(bridge, kind, data)

            # 處理 Chrome 傳來的設定
            elif msg.message == WM_UPDATE_HOTKEYS:

                while True:

                    try:
                        message = message_queue.get_nowait()

                    except queue.Empty:
                        break

                    process_message(message, manager)

    except Exception as error:

        send_message({
            "type": "ERROR",
            "message": str(error)
        })

    finally:
        if mouse_timer:
            user32.KillTimer(None, mouse_timer)
        if uninstall_timer:
            user32.KillTimer(None, uninstall_timer)
        if timer_id:
            user32.KillTimer(None, timer_id)

        try:
            manager.unregister_all()

        except Exception:
            pass


if __name__ == "__main__":
    main()
