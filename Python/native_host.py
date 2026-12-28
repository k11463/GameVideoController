
import ctypes
import json
import struct
import sys
import threading
import queue

from ctypes import wintypes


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
WM_QUIT = 0x0012
WM_UPDATE_HOTKEYS = 0x8001
PM_NOREMOVE = 0x0000

# Windows API 回傳型別
kernel32.GetCurrentThreadId.restype = wintypes.DWORD
user32.GetMessageW.restype = ctypes.c_int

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
            and len(self.registered) == len(settings)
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

        """更新快捷鍵，失敗時嘗試恢復原本設定"""

        self.validate(settings)

        if self.suspended:
            raise RuntimeError("請先結束快捷鍵錄製再儲存設定")

        if settings == self.current_settings and len(self.registered) == len(settings):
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

                if previous_settings:
                    self.register_all(previous_settings)

            except Exception as restore_error:

                self.suspended = True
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
            and len(self.registered) == len(self.current_settings)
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
            and len(self.registered) == len(self.current_settings)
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

    def get_action(self, hotkey_id):
        """取得快捷鍵對應功能"""

        if not self.enabled or self.suspended:
            return None

        return self.registered.get(hotkey_id)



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



def process_message(message, manager):
    """在主執行緒處理 Chrome 傳來的指令"""

    if not isinstance(message, dict):
        return

    message_type = message.get("type")
    request_id = message.get("requestId")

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
        "GET_HOTKEYS": "HOTKEYS_STATUS"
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

        response["success"] = True

    except Exception as error:

        response["success"] = False
        response["message"] = str(error)

    # 統一回傳目前快捷鍵狀態
    response["enabled"] = manager.enabled
    response["suspended"] = manager.suspended
    response["hotkeys"] = manager.current_settings

    send_message(response)

    """在主執行緒處理 Chrome 傳來的指令"""

    if not isinstance(message, dict):
        return

    
    message_type = message.get("type")
    request_id = message.get("requestId")

    # 心跳檢測
    if message_type == "PING":

        send_message({
            "type": "PONG",
            "requestId": request_id,
            "success": True
        })

    elif message_type == "SET_HOTKEYS":

        try:
            settings = message.get("hotkeys")

            manager.update(settings)

            send_message({
                "type": "HOTKEYS_UPDATED",
                "suspended": manager.suspended,
                "requestId": request_id,
                "success": True,
                "hotkeys": manager.current_settings
            })

        except Exception as error:

            send_message({
                "type": "HOTKEYS_UPDATED",
                "suspended": manager.suspended,
                "requestId": request_id,
                "success": False,
                "message": str(error),
                "hotkeys": manager.current_settings
            })

    elif message_type in ("SUSPEND_HOTKEYS", "RESUME_HOTKEYS"):
        response = {
            "type": "HOTKEYS_SUSPENDED" if message_type == "SUSPEND_HOTKEYS" else "HOTKEYS_RESUMED",
            "requestId": request_id
        }
        try:
            if message_type == "SUSPEND_HOTKEYS":
                manager.suspend()
            else:
                manager.resume()
            response["success"] = True
        except Exception as error:
            response["success"] = False
            response["message"] = str(error)
        response["suspended"] = manager.suspended
        response["hotkeys"] = manager.current_settings
        send_message(response)

    elif message_type == "GET_HOTKEYS":

        send_message({
            "type": "HOTKEYS_STATUS",
            "suspended": manager.suspended,
            "requestId": request_id,
            "hotkeys": manager.current_settings
        })


def main():

    manager = HotkeyManager()

    thread_id = kernel32.GetCurrentThreadId()

    msg = wintypes.MSG()

    # 提前建立 Windows 訊息佇列
    user32.PeekMessageW(
        ctypes.byref(msg),
        None,
        0,
        0,
        PM_NOREMOVE
    )

    try:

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
            "enabled": manager.enabled,
            "suspended": manager.suspended,
            "hotkeys": manager.current_settings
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

        try:
            manager.unregister_all()

        except Exception:
            pass


if __name__ == "__main__":
    main()
