"""GameVideoController: dedicated, read-only hotkey polling core.

The hotkey settings use the same integer modifiers/key format as native_host.py.
Import HotkeyPoller for integration, or run --test for a visible Windows-only test.
No elevation is requested automatically; no keyboard messages are intercepted,
suppressed, injected or logged. The test prints only matched media action names.
"""

import argparse
import ctypes
import sys
import time

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_MASK = 0x000F

ACTIONS = ("toggle", "backward", "forward", "mute")

MODIFIER_KEYS = {
    MOD_ALT: (0x12,),
    MOD_CONTROL: (0x11,),
    MOD_SHIFT: (0x10,),
    MOD_WIN: (0x5B, 0x5C),
}
MODIFIER_VKS = frozenset(
    (0x10, 0x11, 0x12, 0x5B, 0x5C, *range(0xA0, 0xA6))
)

DEFAULT_HOTKEYS = {
    "toggle": {"modifiers": MOD_CONTROL | MOD_ALT, "key": 0x77},
    "backward": {"modifiers": MOD_CONTROL | MOD_ALT, "key": 0x76},
    "forward": {"modifiers": MOD_CONTROL | MOD_ALT, "key": 0x78},
    "mute": {"modifiers": MOD_CONTROL | MOD_ALT, "key": 0x79},
}

# Only used by the opt-in, standalone manual test.
TEST_HOTKEYS = {
    "toggle": {"modifiers": 0, "key": 0x77},
    "backward": {"modifiers": MOD_SHIFT, "key": 0x77},
    "forward": {"modifiers": 0, "key": 0xC0},
    "mute": {"modifiers": MOD_SHIFT, "key": 0xC0},
}


def validate_settings(settings):
    """Return an independent, validated copy of the four configured shortcuts."""
    if not isinstance(settings, dict) or set(settings) != set(ACTIONS):
        raise ValueError("Expected exactly four media actions.")

    result = {}
    used = set()
    for action in ACTIONS:
        config = settings[action]
        if not isinstance(config, dict):
            raise ValueError(f"Invalid setting: {action}")
        modifiers = config.get("modifiers")
        key = config.get("key")
        if type(modifiers) is not int or not 0 <= modifiers <= MOD_MASK:
            raise ValueError(f"Invalid modifiers: {action}")
        if (
            type(key) is not int
            or not (key in (5, 6) or 0x08 <= key <= 0xFE)
            or key in MODIFIER_VKS
        ):
            raise ValueError(f"Invalid keyboard virtual key: {action}")
        pair = (modifiers, key)
        if pair in used:
            raise ValueError(f"Duplicate shortcut: {action}")
        used.add(pair)
        result[action] = {"modifiers": modifiers, "key": key}
    return result


class WindowsKeyState:
    """Read the current pressed state of a requested Windows virtual key."""

    def __init__(self):
        if sys.platform != "win32":
            raise RuntimeError("Windows is required for live hotkey polling.")
        self._get_key_state = ctypes.WinDLL(
            "user32", use_last_error=True
        ).GetAsyncKeyState
        self._get_key_state.argtypes = (ctypes.c_int,)
        self._get_key_state.restype = ctypes.c_short

    def __call__(self, vk):
        # The high bit indicates DOWN. The low bit is not reliable.
        return bool(self._get_key_state(vk) & 0x8000)


class HotkeyPoller:
    """Single-threaded poller; returns action names only on fresh key presses.

    Configure/poll from the same worker thread. On disable/suspend, use
    set_enabled(False); on resume, use set_enabled(True). A main key that
    was already down when resumed is ignored until it is released.
    """

    def __init__(self, key_state, settings=None):
        self._key_state = key_state
        self._settings = validate_settings(
            DEFAULT_HOTKEYS if settings is None else settings
        )
        self._enabled = False
        self._previous = {}
        self._bindings = {}
        self._rebuild_bindings()

    def _rebuild_bindings(self):
        self._bindings = {
            (config["modifiers"], config["key"]): action
            for action, config in self._settings.items()
        }
        self._main_keys = sorted({key for _, key in self._bindings})

    def _prime(self):
        self._previous = {
            key: bool(self._key_state(key)) for key in self._main_keys
        } if self._enabled else {}

    def configure(self, settings):
        new_settings = validate_settings(settings)
        if new_settings != self._settings:
            self._settings = new_settings
            self._rebuild_bindings()
            self._prime()

    def set_enabled(self, enabled):
        if type(enabled) is not bool:
            raise ValueError("Enabled must be a boolean.")
        if self._enabled != enabled:
            self._enabled = enabled
            self._prime()

    def poll(self):
        if not self._enabled:
            return []

        modifiers = 0
        for flag, keys in MODIFIER_KEYS.items():
            if any(self._key_state(vk) for vk in keys):
                modifiers |= flag

        actions = []
        for key in self._main_keys:
            pressed = bool(self._key_state(key))
            was_pressed = self._previous.get(key, pressed)
            self._previous[key] = pressed
            if pressed and not was_pressed:
                action = self._bindings.get((modifiers, key))
                if action is not None:
                    actions.append(action)
        return actions


def self_test():
    """Deterministic tests without accessing any physical input."""
    down = set()
    poller = HotkeyPoller(lambda vk: vk in down, TEST_HOTKEYS)

    def check(keys, expected):
        down.clear()
        down.update(keys)
        actual = poller.poll()
        assert actual == expected, (actual, expected)

    # Disabled means no action.
    check({0x77}, [])
    # Enabling while the key is held must not fire.
    poller.set_enabled(True)
    check({0x77}, [])
    check(set(), [])
    check({0x77}, ["toggle"])
    check({0x77}, [])
    # Changing modifiers while F8 is held must not fire another action.
    check({0x77, 0x10}, [])
    check({0x10}, [])
    check({0x77, 0x10}, ["backward"])
    check({0x77, 0x10}, [])
    check(set(), [])
    # Extra modifiers must not match.
    check({0x77, 0x10, 0x11}, [])
    check({0x77, 0x10}, [])
    check(set(), [])
    check({0xC0}, ["forward"])
    check(set(), [])
    check({0xC0, 0x10}, ["mute"])
    # Suspending / resuming while a key is held.
    poller.set_enabled(False)
    check({0xC0, 0x10}, [])
    poller.set_enabled(True)
    check({0xC0, 0x10}, [])
    check(set(), [])
    check({0xC0, 0x10}, ["mute"])
    # Reconfiguring while a new main key is held must not fire.
    updated = {a: cfg.copy() for a, cfg in TEST_HOTKEYS.items()}
    updated["toggle"] = {"modifiers": 0, "key": 0x78}
    check({0x78}, [])
    poller.configure(updated)
    check({0x78}, [])
    check(set(), [])
    check({0x78}, ["toggle"])
    # Duplicate settings rejected without changing current configuration.
    updated["backward"] = updated["toggle"].copy()
    try:
        poller.configure(updated)
    except ValueError:
        pass
    else:
        raise AssertionError("Duplicate shortcut was accepted")
    check(set(), [])
    check({0x78}, ["toggle"])
    # Default settings retain the same native_host modifier semantics.
    down.clear()
    poller.configure(DEFAULT_HOTKEYS)
    check({0x11, 0x12, 0x77}, ["toggle"])
    check(set(), [])
    check({0x11, 0x12, 0x10, 0x77}, [])
    print("SELF-TEST: ALL PASS")


def manual_test(seconds):
    if sys.platform != "win32":
        raise SystemExit("This test must run on Windows.")
    is_admin = ctypes.WinDLL("shell32").IsUserAnAdmin
    is_admin.argtypes = ()
    is_admin.restype = ctypes.c_int
    if not is_admin():
        raise SystemExit("Please open PowerShell as administrator and retry.")

    poller = HotkeyPoller(WindowsKeyState(), TEST_HOTKEYS)
    print("GameVideoController - Hotkey Worker (test only)", flush=True)
    print("F8: toggle | Shift+F8: backward", flush=True)
    print("Backtick: forward | Shift+Backtick (~ on US layout): mute", flush=True)
    print(f"Test running for {seconds}s. No video control. Ctrl+C to stop.",
          flush=True)
    poller.set_enabled(True)
    deadline = time.monotonic() + seconds
    try:
        while time.monotonic() < deadline:
            for action in poller.poll():
                print(f"PASS: {action}", flush=True)
            time.sleep(0.010)
    except KeyboardInterrupt:
        pass
    finally:
        poller.set_enabled(False)
    print("Test ended.", flush=True)


# The bridge uses a private, ephemeral loopback connection. No remote address,
# arbitrary executable command, raw keystroke stream or file operation is accepted.
import json
import hmac
import hashlib
import secrets
import select
import socket
import subprocess
import threading
from pathlib import Path

MAX_FRAME = 8192


def send_frame(sock, message):
    data = json.dumps(message, separators=(",", ":"), ensure_ascii=True).encode("ascii")
    if len(data) > MAX_FRAME:
        raise ValueError("IPC message too large")
    sock.sendall(data + b"\n")


class FrameReader:
    def __init__(self):
        self.buffer = b""

    def read_available(self, sock):
        data = sock.recv(4096)
        if not data:
            raise EOFError("Connection closed")
        self.buffer += data
        frames = []
        while b"\n" in self.buffer:
            line, self.buffer = self.buffer.split(b"\n", 1)
            if not line or len(line) > MAX_FRAME:
                raise ValueError("Invalid IPC frame")
            frame = json.loads(line)
            if not isinstance(frame, dict):
                raise ValueError("Invalid IPC message")
            frames.append(frame)
        if len(self.buffer) > MAX_FRAME:
            raise ValueError("IPC message too large")
        return frames


HEARTBEAT_TIMEOUT = 20


def proof(token, role, nonce):
    return hmac.digest(bytes.fromhex(token), (role + ":" + nonce).encode("ascii"), "sha256").hex()


def valid_nonce(value):
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def receive_one(sock, reader, deadline):
    while time.monotonic() < deadline:
        try:
            frames = reader.read_available(sock)
        except socket.timeout:
            continue
        if frames:
            if len(frames) != 1 or reader.buffer:
                raise ValueError("Invalid handshake frame")
            return frames[0]
    raise TimeoutError("Handshake timed out")


def authenticate_worker(sock, reader, token):
    nonce = secrets.token_hex(32)
    send_frame(sock, {"type": "challenge", "nonce": nonce})
    msg = receive_one(sock, reader, time.monotonic() + 5)
    peer = msg.get("nonce")
    signature = msg.get("proof")
    if (msg.get("type") != "host_proof" or not valid_nonce(peer)
            or not valid_nonce(signature)
            or not secrets.compare_digest(signature, proof(token, "host", nonce + peer))):
        raise ValueError("Host authentication failed")
    send_frame(sock, {"type": "worker_proof", "proof": proof(token, "worker", nonce + peer)})


def authenticate_host(sock, reader, token, deadline):
    msg = receive_one(sock, reader, deadline)
    nonce = msg.get("nonce")
    if msg.get("type") != "challenge" or not valid_nonce(nonce):
        raise ValueError("Invalid challenge")
    peer = secrets.token_hex(32)
    send_frame(sock, {"type": "host_proof", "nonce": peer,
                      "proof": proof(token, "host", nonce + peer)})
    msg = receive_one(sock, reader, deadline)
    signature = msg.get("proof")
    if (msg.get("type") != "worker_proof" or not valid_nonce(signature)
            or not secrets.compare_digest(signature, proof(token, "worker", nonce + peer))):
        raise ValueError("Worker authentication failed")


def is_admin():
    if sys.platform != "win32":
        return False
    fn = ctypes.WinDLL("shell32").IsUserAnAdmin
    fn.argtypes = ()
    fn.restype = ctypes.c_int
    return bool(fn())


def elevated_worker(port, token, key_state=None):
    """Worker connects to the requesting host, exits on disconnect."""
    if key_state is None:
        if not is_admin():
            raise RuntimeError("Worker requires explicit administrator approval.")
        key_state = WindowsKeyState()
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("Invalid port")
    if len(token) != 64 or any(c not in "0123456789abcdef" for c in token):
        raise ValueError("Invalid session token")

    with socket.create_connection(("127.0.0.1", port), timeout=5) as sock:
        sock.settimeout(1)
        reader = FrameReader()
        authenticate_worker(sock, reader, token)
        poller = HotkeyPoller(key_state)
        revision = -1
        initial_deadline = time.monotonic() + 8
        last_heartbeat = time.monotonic()

        try:
            while True:
                if time.monotonic() - last_heartbeat > HEARTBEAT_TIMEOUT:
                    return
                if revision == -1 and time.monotonic() > initial_deadline:
                    return
                readable, _, _ = select.select([sock], [], [], 0.010)
                if readable:
                    # Process settings before reading any keys.
                    for msg in reader.read_available(sock):
                        if msg.get("type") == "heartbeat":
                            last_heartbeat = time.monotonic()
                            continue
                        if msg.get("type") != "config":
                            raise ValueError("Unknown IPC message")
                        new_revision = msg.get("revision")
                        enabled = msg.get("enabled")
                        if (
                            type(new_revision) is not int
                            or new_revision <= revision
                            or type(enabled) is not bool
                        ):
                            raise ValueError("Invalid config revision/state")
                        poller.configure(msg.get("hotkeys"))
                        poller.set_enabled(enabled)
                        revision = new_revision
                for action in poller.poll():
                    send_frame(sock, {"type": "action", "action": action,
                                      "revision": revision})
        except (EOFError, OSError):
            return
        finally:
            poller.set_enabled(False)


def verify_worker_integrity(executable):
    # Generated at build time and embedded in the Native Host executable.
    try:
        from worker_build_hash import WORKER_SHA256
    except ImportError as exc:
        raise RuntimeError("缺少 Worker 完整性驗證資料，請重新打包") from exc
    if not valid_nonce(WORKER_SHA256):
        raise RuntimeError("Worker 完整性驗證資料無效")
    with executable.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if not secrets.compare_digest(digest.hexdigest(), WORKER_SHA256):
        raise RuntimeError("Worker 完整性驗證失敗，請重新安裝可信任的版本")


def launch_elevated_worker(port, token):
    """Request Windows UAC approval for the bundled worker only."""
    if sys.platform != "win32":
        raise RuntimeError("Windows is required")
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable).resolve().with_name("hotkey_worker.exe")
        args = ["--serve", str(port), token]
        if not executable.is_file():
            raise FileNotFoundError("找不到 Build/hotkey_worker.exe")
    else:
        executable = Path(sys.executable).resolve()
        args = [str(Path(__file__).resolve()), "--serve", str(port), token]

    if getattr(sys, "frozen", False):
        verify_worker_integrity(executable)

    shell = ctypes.WinDLL("shell32", use_last_error=True)
    execute = shell.ShellExecuteW
    execute.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p,
                        ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_int)
    execute.restype = ctypes.c_void_p
    result = execute(None, "runas", str(executable),
                     subprocess.list2cmdline(args), str(executable.parent), 0)
    if not result or result <= 32:
        raise RuntimeError("管理員 Worker 啟動失敗或已取消 UAC")


class WorkerBridge:
    """Host-side IPC. A reader thread reports only validated action/status events."""

    def __init__(self, callback, launcher=launch_elevated_worker):
        self.callback = callback
        self.launcher = launcher
        self.token = secrets.token_hex(32)
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.sock = None
        self.listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            if sys.platform == "win32":
                self.listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            self.listener.bind(("127.0.0.1", 0))
            self.listener.listen(1)
            self.listener.settimeout(0.25)
            self.port = self.listener.getsockname()[1]
        except Exception:
            self.listener.close()
            raise

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def emit(self, kind, **data):
        if not self.stop_event.is_set():
            self.callback(self, kind, data)

    def _run(self):
        candidate = None
        error = "管理員 Worker 連線中斷"
        try:
            self.launcher(self.port, self.token)
            deadline = time.monotonic() + 15
            while not self.stop_event.is_set() and time.monotonic() < deadline:
                try:
                    candidate, _ = self.listener.accept()
                except socket.timeout:
                    continue
                candidate.settimeout(0.25)
                reader = FrameReader()
                try:
                    authenticate_host(candidate, reader, self.token,
                                      min(deadline, time.monotonic() + 1.5))
                    break
                except (ValueError, OSError, EOFError):
                    candidate.close()
                    candidate = None
            if candidate is None:
                raise RuntimeError("管理員 Worker 連線或驗證逾時")

            with self.lock:
                if self.stop_event.is_set():
                    return
                self.sock = candidate

            self.listener.close()
            self.emit("ready")
            while not self.stop_event.is_set():
                try:
                    frames = reader.read_available(candidate)
                except socket.timeout:
                    continue
                for frame in frames:
                    action = frame.get("action")
                    revision = frame.get("revision")
                    if (
                        frame.get("type") != "action"
                        or action not in ACTIONS
                        or type(revision) is not int
                    ):
                        raise ValueError("Invalid action message")
                    self.emit("action", action=action, revision=revision)
        except Exception as exc:
            if not isinstance(exc, (EOFError, OSError)):
                error = str(exc)
        finally:
            if candidate is not None:
                candidate.close()
            self.listener.close()
            with self.lock:
                self.sock = None
            self.emit("lost", message=error)

    def configure(self, settings, enabled, revision):
        validated = validate_settings(settings)
        with self.lock:
            if self.sock is None or self.stop_event.is_set():
                raise RuntimeError("管理員 Worker 尚未連線")
            send_frame(self.sock, {"type": "config", "hotkeys": validated,
                                   "enabled": enabled, "revision": revision})

    def heartbeat(self):
        with self.lock:
            if self.sock is not None and not self.stop_event.is_set():
                send_frame(self.sock, {"type": "heartbeat"})

    def close(self):
        self.stop_event.set()
        self.listener.close()
        with self.lock:
            if self.sock is not None:
                try:
                    self.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                self.sock.close()
                self.sock = None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--test", action="store_true")
    mode.add_argument("--self-test", action="store_true")
    mode.add_argument("--serve", nargs=2, metavar=("PORT", "TOKEN"))
    parser.add_argument("--seconds", type=int, default=90)
    args = parser.parse_args()
    if args.self_test:
        self_test()
    elif args.serve is not None:
        try:
            elevated_worker(int(args.serve[0]), args.serve[1])
        except (OSError, ValueError, RuntimeError):
            return
    else:
        if not 5 <= args.seconds <= 300:
            parser.error("--seconds must be between 5 and 300")
        manual_test(args.seconds)


if __name__ == "__main__":
    main()
