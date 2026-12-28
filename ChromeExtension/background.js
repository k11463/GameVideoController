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
let currentHotkeys = null;
let updatingHotkeys = false;
let recordingOwner = null;
let recordingQueue = Promise.resolve();
let nativeSuspended = false;
let restoringHotkeys = Promise.resolve();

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

    nativeSuspended = result.suspended;
    currentHotkeys = result.hotkeys ?? currentHotkeys;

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

// Popup 專用連線
chrome.runtime.onConnect.addListener((port) => {
  if (port.name !== "hotkey-recording") return;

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

// 更新快捷鍵
async function updateHotkeys(hotkeys, save = true) {
  if (save && (recordingOwner || nativeSuspended)) {
    throw new Error("請先結束快捷鍵錄製");
  }

  if (updatingHotkeys) {
    throw new Error("正在更新快捷鍵，請稍後再試");
  }

  updatingHotkeys = true;

  try {
    const result = await sendNativeRequest("SET_HOTKEYS", {
      hotkeys,
    });

    currentHotkeys = result.hotkeys ?? null;

    if (!result.success) {
      throw new Error(result.message || "快捷鍵註冊失敗");
    }

    // Python 確認成功後才保存設定
    if (save) {
      await chrome.storage.local.set({
        hotkeys: result.hotkeys,
      });
    }

    return result.hotkeys;
  } finally {
    updatingHotkeys = false;
  }
}

// 載入已保存的快捷鍵
async function restoreHotkeys(port) {
  try {
    const data = await chrome.storage.local.get("hotkeys");

    if (nativePort !== port || !nativeReady) return;

    const hotkeys = data.hotkeys || DEFAULT_HOTKEYS;

    await updateHotkeys(hotkeys, false);

    console.log("快捷鍵設定已載入");
  } catch (error) {
    console.error("快捷鍵設定載入失敗：", error);
  }
}

// 統一處理主動及意外斷線
function resetNativeConnection(port, reason) {
  if (nativePort !== port) return;

  console.log("Python 連線中斷：", reason);

  nativePort = null;
  nativeReady = false;
  nativeSuspended = false;
  currentHotkeys = null;

  // 更新連線狀態
  setNativeConnectionStatus("disconnected", reason || "Python 連線已中斷");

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

  clearTimeout(reconnectTimer);

  reconnectTimer = setTimeout(connectNativeHost, 3000);
}

// 建立 Python 連線
function connectNativeHost() {
  if (nativePort) return;

  clearTimeout(reconnectTimer);

  // 更新為連線中
  setNativeConnectionStatus("connecting", "正在建立 Python 連線...");

  try {
    const port = chrome.runtime.connectNative(HOST_NAME);

    nativePort = port;
    nativeReady = false;

    port.onMessage.addListener((message) => {
      if (nativePort !== port) return;

      switch (message.type) {
        case "READY":
          nativeReady = true;
          currentHotkeys = message.hotkeys ?? null;

          console.log("Python 已完成連線");

          // 更新為已連線
          setNativeConnectionStatus("connected", "Python 已完成連線");

          restoringHotkeys = restoreHotkeys(port);

          break;

        case "HOTKEY":
          if (!recordingOwner && !nativeSuspended) {
            handleHotkey(message.action);
          }

          break;

        case "HOTKEYS_SUSPENDED":
        case "HOTKEYS_RESUMED":
        case "HOTKEYS_UPDATED":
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

          break;
      }
    });

    port.onDisconnect.addListener(() => {
      const errorMessage = chrome.runtime.lastError?.message;

      resetNativeConnection(port, errorMessage);
    });
  } catch (error) {
    nativePort = null;
    nativeReady = false;

    console.error("連線失敗：", error);

    // 更新為未連線
    setNativeConnectionStatus(
      "disconnected",
      error.message || "Python 連線失敗",
    );

    reconnectTimer = setTimeout(connectNativeHost, 3000);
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

// 接收 Popup 傳來的指令
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  switch (message.type) {
    // 取得 Python 連線狀態
    case "GET_CONNECTION_STATUS":
      sendResponse({
        success: true,
        ...getNativeConnectionStatus(),
      });

      return true;

    // 測試 Python 連線
    case "TEST_NATIVE":
      if (!nativePort) {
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

      chrome.storage.local
        .set({ seekDuration })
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
      recordingQueue
        .then(() => restoringHotkeys)
        .then(() => updateHotkeys(message.hotkeys))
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
      recordingQueue
        .then(() => restoringHotkeys)
        .then(() => updateHotkeys(DEFAULT_HOTKEYS))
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
connectNativeHost();
