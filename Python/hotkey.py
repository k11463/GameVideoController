
import ctypes
import threading
from ctypes import wintypes

# Windows API
user32 = ctypes.windll.user32

# 快捷鍵識別碼
HOTKEY_PLAY_PAUSE = 1
HOTKEY_BACKWARD = 2
HOTKEY_FORWARD = 3
HOTKEY_MUTE = 4

# Windows 快捷鍵修飾鍵
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000

# 虛擬按鍵
VK_F7 = 0x76
VK_F8 = 0x77
VK_F9 = 0x78
VK_F10 = 0x79


class GlobalHotkey:

    def __init__(self):
        self.running = False
        self.thread = None
        self.callbacks = {}

    def register(self, hotkey_id, modifiers, key, callback):
        """註冊全域快捷鍵"""

        success = user32.RegisterHotKey(
            None,
            hotkey_id,
            modifiers | MOD_NOREPEAT,
            key
        )

        if success:
            self.callbacks[hotkey_id] = callback
            print(f"快捷鍵註冊成功：ID {hotkey_id}")
            return True

        print(f"快捷鍵註冊失敗：ID {hotkey_id}")
        return False

    def start(self):
        """開始監聽快捷鍵"""

        self.running = True

        msg = wintypes.MSG()

        while self.running:

            result = user32.GetMessageW(
                ctypes.byref(msg),
                None,
                0,
                0
            )

            if result <= 0:
                break

            if msg.message == 0x0312:  # WM_HOTKEY

                hotkey_id = msg.wParam

                callback = self.callbacks.get(hotkey_id)

                if callback:
                    threading.Thread(
                        target=callback,
                        daemon=True
                    ).start()

    def stop(self):
        """解除所有快捷鍵"""

        self.running = False

        for hotkey_id in self.callbacks:
            user32.UnregisterHotKey(None, hotkey_id)

        self.callbacks.clear()

        if self.thread_id:
            user32.PostThreadMessageW(
                self.thread_id,
                0x0012,  # WM_QUIT
                0,
                0
            )


def test():
    hotkey = GlobalHotkey()

    hotkey.thread_id = threading.get_native_id()

    hotkey.register(
        HOTKEY_PLAY_PAUSE,
        MOD_CONTROL | MOD_ALT,
        VK_F8,
        lambda: print("播放 / 暫停")
    )

    hotkey.register(
        HOTKEY_BACKWARD,
        MOD_CONTROL | MOD_ALT,
        VK_F7,
        lambda: print("倒退 10 秒")
    )

    hotkey.register(
        HOTKEY_FORWARD,
        MOD_CONTROL | MOD_ALT,
        VK_F9,
        lambda: print("快轉 10 秒")
    )

    hotkey.register(
        HOTKEY_MUTE,
        MOD_CONTROL | MOD_ALT,
        VK_F10,
        lambda: print("靜音")
    )

    print("\n全域快捷鍵測試中，按 ESC 結束。")

    hotkey.thread_id = threading.get_native_id()

    hotkey.start()


if __name__ == "__main__":
    test()
