const HOST_NAME = "com.gamevideocontroller.host";

// 預設快捷鍵
const DEFAULT_HOTKEYS = {
  toggle: { modifiers: 3, key: 0x77 },
  backward: { modifiers: 3, key: 0x76 },
  forward: { modifiers: 3, key: 0x78 },
  mute: { modifiers: 3, key: 0x79 },
};

// 預設跳轉秒數
const DEFAULT_SEEK_DURATION = {
  backward: 10,
  forward: 10,
};

// 跳轉秒數限制
const MIN_SEEK_DURATION = 1;
const MAX_SEEK_DURATION = 3600;

// 驗證跳轉秒數
function isValidSeekDuration(value) {
  return (
    Number.isInteger(value) &&
    value >= MIN_SEEK_DURATION &&
    value <= MAX_SEEK_DURATION
  );
}

// 讀取已儲存的跳轉秒數
async function getSeekDuration() {
  const data = await chrome.storage.local.get("seekDuration");

  const settings = data.seekDuration || {};

  return {
    backward: isValidSeekDuration(settings.backward)
      ? settings.backward
      : DEFAULT_SEEK_DURATION.backward,

    forward: isValidSeekDuration(settings.forward)
      ? settings.forward
      : DEFAULT_SEEK_DURATION.forward,
  };
}

let nativePort = null;
let nativeReady = false;
let reconnectTimer = null;

// 自動重連參數（毫秒）
const RECONNECT_MIN_DELAY = 3000;
const RECONNECT_MAX_DELAY = 30000;
const CONNECTION_TIMEOUT = 10000;
const HEARTBEAT_INTERVAL = 30000;

// 連線計時器
let connectionTimeoutTimer = null;
let heartbeatTimer = null;

// 下次重新連線的等待時間
let reconnectDelay = RECONNECT_MIN_DELAY;

let currentHotkeys = null;
let updatingHotkeys = false;
let recordingOwner = null;
let recordingQueue = Promise.resolve();
let nativeSuspended = false;
let restoringHotkeys = Promise.resolve();

// Python 實際的快捷鍵啟用狀態
let nativeHotkeysEnabled = false;

// 快捷鍵偵測模式：只在 Popup 手動要求時啟動管理員 Worker。
let nativeModeSupported = false;
let nativeMode = "standard";
let nativeModeState = "standard";
let nativeModeError = "";

// 快捷鍵初始化是否完成
let hotkeysInitialized = false;

// 快捷鍵初始化或切換錯誤
let hotkeysError = "";

// ========================================
// Python 連線狀態管理
// ========================================

let nativeConnectionStatus = "disconnected";
let nativeConnectionMessage = "Python 尚未連線";

// 取得目前連線狀態
function getNativeConnectionStatus() {
  return {
    status: nativeConnectionStatus,
    message: nativeConnectionMessage,
    connected: nativeReady,
  };
}

// 更新連線狀態並通知 Popup
function setNativeConnectionStatus(status, message) {
  // 狀態沒有改變時，不重複發送通知
  if (
    nativeConnectionStatus === status &&
    nativeConnectionMessage === message
  ) {
    return;
  }

  nativeConnectionStatus = status;
  nativeConnectionMessage = message;

  chrome.runtime
    .sendMessage({
      type: "NATIVE_CONNECTION_CHANGED",
      ...getNativeConnectionStatus(),
    })
    .catch(() => {
      // Popup 未開啟時，不需要處理
    });
}

function enqueueRecording(task) {
  const result = recordingQueue.then(task);
  recordingQueue = result.catch(() => {});
  return result;
}

async function setRecordingSuspended(suspended) {
  await restoringHotkeys;

  const port = nativePort;

  try {
    const result = await sendNativeRequest(
      suspended ? "SUSPEND_HOTKEYS" : "RESUME_HOTKEYS",
    );

    if (nativePort !== port) {
      throw new Error("Python 連線已變更");
    }

    syncNativeHotkeyState(result);

    notifyHotkeysEnabledStatus();

    if (!result.success || nativeSuspended !== suspended) {
      throw new Error(result.message || "快捷鍵狀態切換失敗");
    }
  } catch (error) {
    // 狀態不確定時重建 Native Host，避免永久停用
    if (port && nativePort === port) {
      port.disconnect();
      resetNativeConnection(port, "快捷鍵狀態切換失敗");
    }

    throw error;
  }
}

function isPopupSender(sender) {
  return sender?.id === chrome.runtime.id &&
    sender.url === chrome.runtime.getURL("popup.html") && !sender.tab;
}

// Popup 專用連線
chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== "hotkey-recording") return;
  if (!isPopupSender(port.sender)) { port.disconnect(); return; }

  let closed = false;

  port.onMessage.addListener((message) => {
    if (!["BEGIN_RECORDING", "END_RECORDING"].includes(message.type)) {
      return;
    }

    enqueueRecording(async () => {
      await restoringHotkeys;

      if (closed) return;

      if (message.type === "BEGIN_RECORDING") {
        if (recordingOwner && recordingOwner !== port) {
          throw new Error("另一個視窗正在錄製快捷鍵");
        }

        if (updatingHotkeys) {
          throw new Error("正在更新快捷鍵，請稍後再試");
        }

        recordingOwner = port;

        try {
          await setRecordingSuspended(true);
        } catch (error) {
          if (recordingOwner === port) {
            recordingOwner = null;
          }

          throw error;
        }
      } else if (recordingOwner === port) {
        try {
          await setRecordingSuspended(false);
        } finally {
          if (recordingOwner === port) {
            recordingOwner = null;
          }
        }
      }
    })
      .then(() => {
        if (!closed) {
          port.postMessage({
            requestId: message.requestId,
            success: true,
          });
        }
      })
      .catch((error) => {
        if (!closed) {
          try {
            port.postMessage({
              requestId: message.requestId,
              success: false,
              message: error.message,
            });
          } catch (_) {}
        }
      });
  });

  // Popup 關閉時自動恢復快捷鍵
  port.onDisconnect.addListener(() => {
    closed = true;

    enqueueRecording(async () => {
      if (recordingOwner !== port) return;

      try {
        if (nativeReady) {
          await setRecordingSuspended(false);
        }
      } finally {
        if (recordingOwner === port) {
          recordingOwner = null;
        }
      }
    }).catch((error) => {
      console.error("恢復快捷鍵失敗：", error);
    });
  });
});

// 等待 Python 回覆的請求
const pendingRequests = new Map();

// 傳送指令並等待 Python 回覆
function sendNativeRequest(type, data = {}) {
  return new Promise((resolve, reject) => {
    if (!nativePort || !nativeReady) {
      reject(new Error("Python 尚未完成連線"));
      return;
    }

    const requestId = crypto.randomUUID();

    const timer = setTimeout(() => {
      pendingRequests.delete(requestId);
      reject(new Error("Python 回應逾時"));
    }, 5000);

    pendingRequests.set(requestId, {
      resolve,
      reject,
      timer,
    });

    try {
      nativePort.postMessage({
        type,
        requestId,
        ...data,
      });
    } catch (error) {
      clearTimeout(timer);
      pendingRequests.delete(requestId);
      reject(error);
    }
  });
}

// ========================================
// 快捷鍵啟用／停用管理
// ========================================

// 取得已儲存的開關設定
async function getHotkeysEnabled() {
  const data = await chrome.storage.local.get("hotkeysEnabled");

  // 第一次使用時預設啟用
  return data.hotkeysEnabled !== false;
}

// 同步 Python 實際狀態
function syncNativeHotkeyState(result) {
  nativeHotkeysEnabled = result.enabled === true;
  nativeSuspended = result.suspended === true;
  currentHotkeys = result.hotkeys ?? currentHotkeys;

  // 舊版 Native Host 沒有模式欄位，維持原有功能。
  if (result.mode === "standard" || result.mode === "compatibility") {
    nativeModeSupported = true;
    nativeMode = result.mode;
    nativeModeState = ["standard", "starting", "active"].includes(result.modeState)
      ? result.modeState
      : "standard";
    nativeModeError = typeof result.modeError === "string" ? result.modeError : "";
  }
}

// 取得目前快捷鍵開關狀態
async function getHotkeysEnabledStatus() {
  const data = await chrome.storage.local.get(["hotkeysEnabled", "hotkeyMode"]);
  const enabled = data.hotkeysEnabled !== false;

  return {
    enabled,
    preferredMode: data.hotkeyMode === "compatibility" ? "compatibility" : "standard",
    modeSupported: nativeModeSupported,
    mode: nativeMode,
    modeState: nativeModeState,
    modeError: nativeModeError,
    active: nativeHotkeysEnabled && !nativeSuspended,
    suspended: nativeSuspended,
    connected: nativeReady,
    initialized: hotkeysInitialized,
    error: hotkeysError,
  };
}

// 通知 Popup 快捷鍵狀態已變更
function notifyHotkeysEnabledStatus() {
  getHotkeysEnabledStatus()
    .then((status) => {
      return chrome.runtime.sendMessage({
        type: "HOTKEYS_ENABLED_CHANGED",
        ...status,
      });
    })
    .catch(() => {});
}

// 切換偵測模式；Native Host 會立即回覆 starting，UAC 在背景等待。
// 儲存使用者選擇，但不在 Chrome 啟動或重新連線時自動請求管理員授權。
async function setHotkeyMode(mode) {
  if (!["standard", "compatibility"].includes(mode)) {
    throw new Error("無效的快捷鍵模式");
  }

  if (!nativeReady || !hotkeysInitialized) {
    throw new Error("快捷鍵尚未完成初始化");
  }

  if (!nativeModeSupported) {
    throw new Error("請先更新 Native Host");
  }

  if (recordingOwner || nativeSuspended || updatingHotkeys) {
    throw new Error("請先結束快捷鍵錄製或設定操作");
  }

  const port = nativePort;

  try {
    const result = await sendNativeRequest("SET_HOTKEY_MODE", { mode });

    if (nativePort !== port) {
      throw new Error("Python 連線已變更");
    }

    if (!result.success) {
      throw new Error(result.message || "快捷鍵模式切換失敗");
    }

    // 即使 UAC 隨後被取消，也保留使用者選擇。
    // 實際模式依 Native Host 回報顯示，不會誤標為已啟動。
    await writePreferences({ hotkeyMode: mode });
  } catch (error) {
    if (nativePort === port && error.message === "Python 回應逾時") {
      disconnectNativeHost(port, error.message);
    }
    throw error;
  } finally {
    notifyHotkeysEnabledStatus();
  }

  return getHotkeysEnabledStatus();
}

// 啟用或停用全域快捷鍵
async function setHotkeysEnabled(enabled, save = true) {
  if (typeof enabled !== "boolean") {
    throw new Error("快捷鍵啟用狀態格式錯誤");
  }

  if (!nativePort || !nativeReady) {
    throw new Error("Python 尚未完成連線");
  }

  if (save && (recordingOwner || nativeSuspended)) {
    throw new Error("請先結束快捷鍵錄製");
  }

  if (updatingHotkeys) {
    throw new Error("正在更新快捷鍵，請稍後再試");
  }

  const port = nativePort;

  updatingHotkeys = true;

  try {
    const result = await sendNativeRequest("SET_HOTKEYS_ENABLED", { enabled });

    if (nativePort !== port) {
      throw new Error("Python 連線已變更");
    }

    syncNativeHotkeyState(result);

    if (!result.success || nativeHotkeysEnabled !== enabled) {
      throw new Error(result.message || "快捷鍵開關切換失敗");
    }

    // Python 確認成功後才儲存
    if (save) {
      await writePreferences({
        hotkeysEnabled: enabled,
      });
    }

    hotkeysError = "";

    return enabled;
  } catch (error) {
    if (nativePort === port) {
      hotkeysError = error.message;

      // 回應逾時時，無法確定 Python 實際狀態
      if (error.message === "Python 回應逾時") {
        disconnectNativeHost(port, error.message);
      }
    }

    throw error;
  } finally {
    updatingHotkeys = false;

    notifyHotkeysEnabledStatus();
  }
}

// 更新快捷鍵
async function updateHotkeys(hotkeys, save = true) {
  if (save && (recordingOwner || nativeSuspended)) {
    throw new Error("請先結束快捷鍵錄製");
  }

  if (updatingHotkeys) {
    throw new Error("正在更新快捷鍵，請稍後再試");
  }

  const port = nativePort;

  updatingHotkeys = true;

  try {
    const result = await sendNativeRequest("SET_HOTKEYS", { hotkeys });

    if (nativePort !== port) {
      throw new Error("Python 連線已變更");
    }

    syncNativeHotkeyState(result);

    if (!result.success) {
      throw new Error(result.message || "快捷鍵設定失敗");
    }

    // Python 確認成功後才保存設定
    if (save) {
      await writePreferences({
        hotkeys: result.hotkeys,
      });
    }

    hotkeysError = "";

    return result.hotkeys;
  } catch (error) {
    if (nativePort === port) {
      hotkeysError = error.message;

      if (error.message === "Python 回應逾時") {
        disconnectNativeHost(port, error.message);
      }
    }

    throw error;
  } finally {
    updatingHotkeys = false;

    notifyHotkeysEnabledStatus();
  }
}

// Only preferences are persisted; tab IDs and connection state stay local.
const preferenceKeys = ["hotkeys", "hotkeysEnabled", "hotkeyMode", "seekDuration"];
let preferenceQueue = Promise.resolve();
function queuePreferences(task) {
  const next = preferenceQueue.then(task);
  preferenceQueue = next.catch(() => {});
  return next;
}
async function writePreferences(patch) {
  return queuePreferences(async () => {
    const local = await chrome.storage.local.get("pendingPreferences");
    const pending = {...(local.pendingPreferences || {}), ...patch};
    await chrome.storage.local.set({...patch, pendingPreferences: pending});
    if (!nativeReady) return; // Retry on next connection.
    const result = await sendNativeRequest("SAVE_PREFERENCES", {settings: pending});
    if (!result.success) throw new Error(result.message || "設定備份失敗");
    await chrome.storage.local.remove("pendingPreferences");
  });
}
async function restorePreferences(port) {
  return queuePreferences(async () => {
    const local = await chrome.storage.local.get([...preferenceKeys, "pendingPreferences"]);
    const response = await sendNativeRequest("GET_PREFERENCES");
    if (!response.success) throw new Error(response.message || "設定讀取失敗");
    if (nativePort !== port) throw new Error("Python 連線已變更");
    const defaults = {hotkeys: DEFAULT_HOTKEYS, hotkeysEnabled: true, hotkeyMode: "compatibility", seekDuration: DEFAULT_SEEK_DURATION};
    const existing = Object.fromEntries(preferenceKeys.filter(k => local[k] !== undefined).map(k => [k, local[k]]));
    const settings = {...defaults, ...(response.settings === null ? existing : response.settings), ...(local.pendingPreferences || {}), hotkeyMode: "compatibility"};
    const saved = await sendNativeRequest("SAVE_PREFERENCES", {settings});
    if (!saved.success) throw new Error(saved.message || "設定備份失敗");
    if (nativePort !== port) throw new Error("Python 連線已變更");
    await chrome.storage.local.set(settings);
    await chrome.storage.local.remove("pendingPreferences");
  });
}

// 恢復已儲存的快捷鍵及開關狀態
async function restoreHotkeys(port) {
  hotkeysInitialized = false;
  hotkeysError = "";

  try {
    await restorePreferences(port);
    const data = await chrome.storage.local.get(["hotkeys", "hotkeysEnabled", "hotkeyMode"]);

    if (nativePort !== port || !nativeReady) return;

    const hotkeys = data.hotkeys || DEFAULT_HOTKEYS;

    const enabled = data.hotkeysEnabled !== false;

    // 先確保快捷鍵停用
    await setHotkeysEnabled(false, false);

    if (nativePort !== port) return;

    // 載入快捷鍵設定
    await updateHotkeys(hotkeys, false);

    if (nativePort !== port) return;

    // 恢復使用者的開關設定
    await setHotkeysEnabled(enabled, false);

    if (nativePort !== port) return;

    console.log("快捷鍵設定已恢復：", enabled ? "已啟用" : "已停用");
    if (enabled && nativeModeSupported) {
      const session = await chrome.storage.session.get("autoModeAttempted");
      if (nativePort !== port) return;
      if (!session.autoModeAttempted) {
        await chrome.storage.session.set({autoModeAttempted: true});
        if (nativePort !== port) return;
        try {
          const win = await chrome.windows.getLastFocused();
          if (win.focused && win.type === "normal") compatibilityPopupWindow = win.id;
        } catch (_) {}
        const result = await sendNativeRequest("SET_HOTKEY_MODE", {mode: "compatibility"});
        if (nativePort === port) syncNativeHotkeyState(result);
      }
    }
  } catch (error) {
    if (nativePort !== port) return;

    hotkeysError = error.message;

    console.error("快捷鍵設定恢復失敗：", error);
  } finally {
    if (nativePort === port) {
      hotkeysInitialized = true;

      notifyHotkeysEnabledStatus();
    }
  }
}

// ========================================
// 自動重新連線與心跳檢測
// ========================================

// 清除所有連線計時器
function clearConnectionTimers() {
  clearTimeout(reconnectTimer);
  clearTimeout(connectionTimeoutTimer);
  clearTimeout(heartbeatTimer);

  reconnectTimer = null;
  connectionTimeoutTimer = null;
  heartbeatTimer = null;
}

// 安排下一次重新連線
function scheduleReconnect(reason = "Python 連線已中斷") {
  clearTimeout(reconnectTimer);

  const delay = reconnectDelay;

  setNativeConnectionStatus(
    "disconnected",
    `${reason}，${delay / 1000} 秒後重新連線`,
  );

  reconnectTimer = setTimeout(() => {
    reconnectTimer = null;
    connectNativeHost();
  }, delay);

  // 逐步增加重連間隔
  reconnectDelay = Math.min(reconnectDelay * 2, RECONNECT_MAX_DELAY);
}

// 主動中斷目前的 Python 連線
function disconnectNativeHost(port, reason) {
  if (!port || nativePort !== port) return;

  resetNativeConnection(port, reason);

  try {
    port.disconnect();
  } catch (_) {}
}

// 啟動心跳檢測
function startHeartbeat(port) {
  clearTimeout(heartbeatTimer);

  async function checkHeartbeat() {
    if (nativePort !== port || !nativeReady) return;

    try {
      const response = await sendNativeRequest("PING");

      if (nativePort !== port) return;

      if (response.type !== "PONG" || !response.success) {
        throw new Error("Python 心跳回應異常");
      }

      // 成功後安排下一次檢測
      heartbeatTimer = setTimeout(checkHeartbeat, HEARTBEAT_INTERVAL);
    } catch (error) {
      if (nativePort !== port) return;

      disconnectNativeHost(port, "Python 心跳檢測失敗：" + error.message);
    }
  }

  heartbeatTimer = setTimeout(checkHeartbeat, HEARTBEAT_INTERVAL);
}

// 手動重新連線
function reconnectNativeHost() {
  clearConnectionTimers();

  if (nativePort) {
    disconnectNativeHost(nativePort, "使用者要求重新連線");
  }

  clearConnectionTimers();

  // 手動重連時重置等待時間
  reconnectDelay = RECONNECT_MIN_DELAY;

  connectNativeHost();
}

// 統一處理主動及意外斷線
function resetNativeConnection(port, reason) {
  if (nativePort !== port) return;

  console.log("Python 連線中斷：", reason);

  // 清除所有連線計時器
  clearConnectionTimers();

  nativePort = null;
  nativeReady = false;
  nativeSuspended = false;
  nativeHotkeysEnabled = false;
  hotkeysInitialized = false;
  hotkeysError = "";
  currentHotkeys = null;
  nativeModeSupported = false;
  nativeMode = "standard";
  nativeModeState = "standard";
  nativeModeError = "";

  notifyHotkeysEnabledStatus();

  const owner = recordingOwner;

  recordingOwner = null;

  if (owner) {
    try {
      owner.postMessage({
        type: "RECORDING_INTERRUPTED",
        message: "Python 連線已中斷，請重新錄製",
      });
    } catch (_) {}
  }

  // 清除尚未完成的請求
  for (const request of pendingRequests.values()) {
    clearTimeout(request.timer);

    request.reject(new Error("Python 連線已中斷"));
  }

  pendingRequests.clear();

  // 安排自動重新連線
  scheduleReconnect(reason || "Python 連線已中斷");
}

// 建立 Python 連線
function connectNativeHost() {
  if (nativePort) return;

  clearConnectionTimers();

  nativeReady = false;

  setNativeConnectionStatus("connecting", "正在建立 Python 連線...");

  try {
    const port = chrome.runtime.connectNative(HOST_NAME);

    nativePort = port;

    // 啟動連線逾時檢測
    connectionTimeoutTimer = setTimeout(() => {
      if (nativePort !== port || nativeReady) return;

      disconnectNativeHost(port, "Python 啟動連線逾時");
    }, CONNECTION_TIMEOUT);

    let uninstallToken = null;
    port.onMessage.addListener((message) => {
      if (nativePort !== port) return;

      switch (message.type) {
        case "INSTALLER_UNINSTALL": {
          if (!nativeReady || !/^[0-9a-f]{64}$/.test(message.token) || uninstallToken === message.token) break;
          uninstallToken = message.token;
          port.postMessage({type: "INSTALLER_UNINSTALL_RESULT", token: uninstallToken, state: "accepted"});
          break;
        }
        case "INSTALLER_UNINSTALL_COMMIT": {
          if (!uninstallToken || message.token !== uninstallToken) break;
          const token = uninstallToken;
          uninstallToken = null;
          chrome.management.uninstallSelf({showConfirmDialog: false}, () => {
            const error = chrome.runtime.lastError;
            try {
              port.postMessage({type: "INSTALLER_UNINSTALL_RESULT", token, state: error ? "error" : "success", message: error?.message || ""});
            } catch (_) { /* Self-removal can destroy this context before acknowledgment. */ }
          });
          break;
        }
        case "READY":
          // 防止重複處理 READY
          if (nativeReady) break;

          clearTimeout(connectionTimeoutTimer);
          connectionTimeoutTimer = null;

          nativeReady = true;
          hotkeysInitialized = false;
          hotkeysError = "";

          syncNativeHotkeyState(message);

          // 連線成功，重置重連間隔
          reconnectDelay = RECONNECT_MIN_DELAY;

          console.log("Python 已完成連線");

          setNativeConnectionStatus("connected", "Python 已完成連線");

          // 恢復自訂快捷鍵
          restoringHotkeys = restoreHotkeys(port);

          // 啟動心跳檢測
          startHeartbeat(port);

          break;

        case "HOTKEY":
          if (
            hotkeysInitialized &&
            nativeHotkeysEnabled &&
            !recordingOwner &&
            !nativeSuspended
          ) {
            handleHotkey(message.action);
          }

          break;

        case "HOTKEY_MODE_STATUS": {
          // 模式變更可能是回覆，也可能是 Worker 自行完成啟動或中斷。
          syncNativeHotkeyState(message);
          notifyHotkeysEnabledStatus();
          if (compatibilityPopupWindow !== null && nativeModeState !== "starting") {
            const windowId = compatibilityPopupWindow;
            compatibilityPopupWindow = null;
            setTimeout(() => { void openGvcPopup(windowId); }, 450);
          }
          const request = pendingRequests.get(message.requestId);
          if (request) {
            clearTimeout(request.timer);
            pendingRequests.delete(message.requestId);
            request.resolve(message);
          }
          break;
        }

        case "PREFERENCES_RESULT":
        case "PONG":
        case "HOTKEYS_SUSPENDED":
        case "HOTKEYS_RESUMED":
        case "HOTKEYS_UPDATED":
        case "HOTKEYS_ENABLED_UPDATED":
        case "HOTKEYS_STATUS": {
          const request = pendingRequests.get(message.requestId);

          if (request) {
            clearTimeout(request.timer);

            pendingRequests.delete(message.requestId);

            request.resolve(message);
          }

          break;
        }

        case "ERROR":
          console.error("Python 錯誤：", message.message);

          // Python 尚未完成啟動就發生錯誤
          if (!nativeReady) {
            disconnectNativeHost(port, message.message || "Python 啟動失敗");
          }

          break;
      }
    });

    port.onDisconnect.addListener(() => {
      const errorMessage = chrome.runtime.lastError?.message;

      resetNativeConnection(port, errorMessage);
    });
  } catch (error) {
    if (nativePort) {
      disconnectNativeHost(nativePort, error.message || "Python 連線失敗");
    } else {
      clearConnectionTimers();

      nativeReady = false;

      console.error("連線失敗：", error);

      scheduleReconnect(error.message || "Python 連線失敗");
    }
  }
}

// 控制指定分頁的影片
async function controlVideo(action) {
  try {
    const data = await chrome.storage.local.get("targetTabId");

    const tabId = data.targetTabId;

    if (tabId === undefined) {
      console.log("尚未指定影片分頁");
      return;
    }

    // 讀取目前設定的跳轉秒數
    const seekDuration = await getSeekDuration();

    // 先找出有影片的 frame
    const frames = await chrome.scripting.executeScript({
      target: {
        tabId: tabId,
        allFrames: true,
      },

      func: () => {
        const videos = [...document.querySelectorAll("video")];

        return {
          count: videos.length,
          playing: videos.some((v) => !v.paused),
        };
      },
    });

    // 優先選擇正在播放的影片
    const targetFrame =
      frames.find((f) => f.result?.playing) ||
      frames.find((f) => f.result?.count > 0);

    if (!targetFrame) {
      console.log("找不到影片");
      return;
    }

    await chrome.scripting.executeScript({
      target: {
        tabId: tabId,
        frameIds: [targetFrame.frameId],
      },

      func: (action, seekDuration) => {
        const videos = [...document.querySelectorAll("video")];

        const video = videos.find((v) => !v.paused) || videos[0];

        if (!video) return;

        switch (action) {
          case "toggle":
            if (video.paused) {
              video.play();
            } else {
              video.pause();
            }

            break;

          case "backward":
            video.currentTime = Math.max(
              0,
              video.currentTime - seekDuration.backward,
            );

            break;

          case "forward":
            video.currentTime = Math.min(
              Number.isFinite(video.duration) ? video.duration : Infinity,
              video.currentTime + seekDuration.forward,
            );

            break;

          case "mute":
            video.muted = !video.muted;

            break;
        }
      },

      args: [action, seekDuration],
    });
  } catch (error) {
    console.error("影片控制失敗：", error);
  }
}

// 接收快捷鍵命令
function handleHotkey(action) {
  controlVideo(action);
}

// Only the installer welcome page may request the initial toolbar popup.
async function openGvcPopup(windowId) {
  for (let i = 0; i < 8; i++) {
    try {
      const win = await chrome.windows.get(windowId);
      if (win.focused && win.type === "normal") {
        await chrome.action.openPopup({windowId});
        return true;
      }
    } catch (_) {}
    await new Promise(resolve => setTimeout(resolve, 350));
  }
  return false;
}
let compatibilityPopupWindow = null;

// 接收 Popup 傳來的指令
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message?.type === "GVC_INSTALL_WELCOME" && sender?.id === chrome.runtime.id &&
      sender.url === chrome.runtime.getURL("welcome.html") && sender.tab?.id != null) {
    const tab = sender.tab;
    (async () => {
      // A dedicated installer tab becomes a normal new tab before opening the toolbar popup.
      await chrome.tabs.update(tab.id, {url: "chrome://newtab/"});
      await new Promise(resolve => setTimeout(resolve, 600));
      await openGvcPopup(tab.windowId);
    })().catch(error => console.warn("GVC welcome:", error));
    sendResponse({success: true});
    return false;
  }
  if (!isPopupSender(sender) || !message || typeof message !== "object") {
    sendResponse({ success: false, message: "不允許的訊息來源" });
    return false;
  }
  switch (message.type) {
    // 手動重新連線
    case "RECONNECT_NATIVE":
      reconnectNativeHost();

      sendResponse({
        success: true,
        ...getNativeConnectionStatus(),
      });

      return true;

    // 取得 Python 連線狀態
    case "GET_CONNECTION_STATUS":
      sendResponse({
        success: true,
        ...getNativeConnectionStatus(),
      });

      return true;

    // 測試 Python 連線
    case "TEST_NATIVE":
      if (!nativePort && reconnectTimer === null) {
        connectNativeHost();
      }

      sendResponse({
        connected: nativeReady,
      });

      return true;

    // 控制影片
    case "CONTROL_VIDEO":
      controlVideo(message.action);

      sendResponse({
        success: true,
      });

      return true;

    // 取得跳轉秒數設定
    case "GET_SEEK_DURATION":
      getSeekDuration()
        .then((settings) => {
          sendResponse({
            success: true,
            settings,
            defaults: DEFAULT_SEEK_DURATION,
            min: MIN_SEEK_DURATION,
            max: MAX_SEEK_DURATION,
          });
        })
        .catch((error) => {
          sendResponse({
            success: false,
            message: error.message,
          });
        });

      return true;

    // 儲存跳轉秒數設定
    case "SET_SEEK_DURATION": {
      const settings = message.settings;

      if (
        !settings ||
        !isValidSeekDuration(settings.backward) ||
        !isValidSeekDuration(settings.forward)
      ) {
        sendResponse({
          success: false,
          message: "跳轉秒數必須為 1～3600 的整數",
        });

        return true;
      }

      const seekDuration = {
        backward: settings.backward,
        forward: settings.forward,
      };

      writePreferences({ seekDuration })
        .then(() => {
          sendResponse({
            success: true,
            settings: seekDuration,
          });
        })
        .catch((error) => {
          sendResponse({
            success: false,
            message: error.message,
          });
        });

      return true;
    }

    // 由 Popup 手動切換快捷鍵模式，與錄製／設定操作序列化。
    case "SET_HOTKEY_MODE":
      enqueueRecording(async () => {
        await restoringHotkeys;
        if (message.mode === "compatibility") {
          const win = await chrome.windows.getLastFocused({windowTypes: ["normal"]});
          compatibilityPopupWindow = win.id;
        } else {
          compatibilityPopupWindow = null;
        }
        try {
          return await setHotkeyMode(message.mode);
        } catch (error) {
          compatibilityPopupWindow = null;
          throw error;
        }
      })
        .then((status) => {
          sendResponse({ success: true, ...status });
        })
        .catch((error) => {
          sendResponse({ success: false, message: error.message });
        });
      return true;

    // 取得快捷鍵開關狀態
    case "GET_HOTKEYS_ENABLED":
      getHotkeysEnabledStatus()
        .then((status) => {
          sendResponse({
            success: true,
            ...status,
          });
        })
        .catch((error) => {
          sendResponse({
            success: false,
            message: error.message,
          });
        });

      return true;

    // 設定快捷鍵啟用／停用
    case "SET_HOTKEYS_ENABLED":
      enqueueRecording(async () => {
        await restoringHotkeys;

        if (!nativeReady || !hotkeysInitialized) {
          throw new Error("快捷鍵尚未完成初始化");
        }

        await setHotkeysEnabled(message.enabled);

        return getHotkeysEnabledStatus();
      })
        .then((status) => {
          sendResponse({
            success: true,
            ...status,
          });
        })
        .catch((error) => {
          sendResponse({
            success: false,
            message: error.message,
          });
        });

      return true;

    // 取得快捷鍵設定
    case "GET_HOTKEYS":
      chrome.storage.local
        .get("hotkeys")
        .then((data) => {
          sendResponse({
            success: true,
            connected: nativeReady,
            hotkeys: data.hotkeys || DEFAULT_HOTKEYS,
            activeHotkeys: currentHotkeys,
            defaults: DEFAULT_HOTKEYS,
          });
        })
        .catch((error) => {
          sendResponse({
            success: false,
            message: error.message,
          });
        });

      return true;

    // 更新快捷鍵設定
    case "SET_HOTKEYS":
      enqueueRecording(async () => {
        await restoringHotkeys;
        return updateHotkeys(message.hotkeys);
      })
        .then((hotkeys) => {
          sendResponse({
            success: true,
            hotkeys,
          });
        })
        .catch((error) => {
          sendResponse({
            success: false,
            message: error.message,
          });
        });

      return true;

    // 恢復預設快捷鍵
    case "RESET_HOTKEYS":
      enqueueRecording(async () => {
        await restoringHotkeys;
        return updateHotkeys(DEFAULT_HOTKEYS);
      })
        .then((hotkeys) => {
          sendResponse({
            success: true,
            hotkeys,
          });
        })
        .catch((error) => {
          sendResponse({
            success: false,
            message: error.message,
          });
        });

      return true;
  }
});

// 啟動連線
chrome.runtime.onStartup.addListener(connectNativeHost);
chrome.runtime.onInstalled.addListener(connectNativeHost);
connectNativeHost();
