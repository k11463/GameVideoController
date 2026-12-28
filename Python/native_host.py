
import ctypes
import json
import struct
import sys
import threading

from ctypes import wintypes


user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

# Windows 快捷鍵設定
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000

VK_F7 = 0x76
VK_F8 = 0x77
VK_F9 = 0x78
VK_F10 = 0x79

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

HOTKEYS = {
    1: (MOD_CONTROL | MOD_ALT, VK_F8, "toggle"),
    2: (MOD_CONTROL | MOD_ALT, VK_F7, "backward"),
    3: (MOD_CONTROL | MOD_ALT, VK_F9, "forward"),
    4: (MOD_CONTROL | MOD_ALT, VK_F10, "mute"),
}

write_lock = threading.Lock()
running = True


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


def input_worker(thread_id):
    """監聽 Chrome 是否中斷連線"""

    while True:

        try:
            message = read_message()

            if message is None:
                break

        except Exception:
            break

    user32.PostThreadMessageW(
        thread_id,
        WM_QUIT,
        0,
        0
    )


def main():

    thread_id = kernel32.GetCurrentThreadId()

    # 啟動輸入監聽
    reader = threading.Thread(
        target=input_worker,
        args=(thread_id,),
        daemon=True
    )

    reader.start()

    registered = []

    try:

        # 註冊四組全域快捷鍵
        for hotkey_id, (modifiers, key, action) in HOTKEYS.items():

            success = user32.RegisterHotKey(
                None,
                hotkey_id,
                modifiers | MOD_NOREPEAT,
                key
            )

            if not success:
                raise RuntimeError(
                    f"快捷鍵註冊失敗：{action}"
                )

            registered.append(hotkey_id)

        send_message({
            "type": "READY",
            "message": "快捷鍵已全部註冊"
        })

        msg = wintypes.MSG()

        while running:

            result = user32.GetMessageW(
                ctypes.byref(msg),
                None,
                0,
                0
            )

            if result <= 0:
                break

            if msg.message == WM_HOTKEY:

                action = HOTKEYS.get(msg.wParam)

                if action:
                    send_message({
                        "type": "HOTKEY",
                        "action": action[2]
                    })

    except Exception as error:

        send_message({
            "type": "ERROR",
            "message": str(error)
        })

    finally:

        for hotkey_id in registered:
            user32.UnregisterHotKey(None, hotkey_id)


if __name__ == "__main__":
    main()
