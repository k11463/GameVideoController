// ========================================
// 影片控制
// ========================================

const tabSelect = document.getElementById("tabSelect");
const selectButton = document.getElementById("selectButton");


const targetTitle = document.getElementById("targetTitle");
const targetUrl = document.getElementById("targetUrl");
const videoStatus = document.getElementById("videoStatus");
const videoIndicator = document.getElementById("videoIndicator");

const playButton = document.getElementById("playButton");
const backwardButton = document.getElementById("backwardButton");
const forwardButton = document.getElementById("forwardButton");
const muteButton = document.getElementById("muteButton");

const backwardLabel = document.getElementById("backwardLabel");
const forwardLabel = document.getElementById("forwardLabel");

const mediaButtons = [playButton, backwardButton, forwardButton, muteButton];

// 目前指定的分頁
let selectedTargetTabId = null;

// 是否正在執行影片操作
let videoBusy = false;

// 已儲存的跳轉秒數
let activeSeekDuration = {
  backward: 10,
  forward: 10,
};

// ========================================
// 影片狀態介面
// ========================================

function showVideoStatus(message, type = "") {
  videoStatus.textContent = message;
  videoStatus.className = "status" + (type ? " " + type : "");
}

function updateVideoIndicator(text, type = "") {
  videoIndicator.textContent = text;
  videoIndicator.className = "video-indicator" + (type ? " " + type : "");
}

function updateMediaButtons() {
  const hasTarget = selectedTargetTabId !== null;

  mediaButtons.forEach((button) => {
    button.disabled = videoBusy || !hasTarget;
  });



  selectButton.disabled = videoBusy || tabSelect.options.length === 0;

  tabSelect.disabled = videoBusy;
}

function setVideoBusy(busy) {
  videoBusy = busy;

  updateMediaButtons();
}

// ========================================
// 同步跳轉秒數
// ========================================

function updateMediaSeekLabels(settings) {
  activeSeekDuration = {
    backward: settings.backward,
    forward: settings.forward,
  };

  backwardLabel.textContent = activeSeekDuration.backward + " 秒";

  forwardLabel.textContent = activeSeekDuration.forward + " 秒";

  backwardButton.title = "倒退 " + activeSeekDuration.backward + " 秒";

  forwardButton.title = "快進 " + activeSeekDuration.forward + " 秒";
}

// ========================================
// 清除目標分頁介面
// ========================================

function clearTargetUI() {
  selectedTargetTabId = null;

  targetTitle.textContent = "尚未指定";
  targetTitle.title = "";

  targetUrl.textContent = "";
  targetUrl.title = "";

  muteButton.classList.remove("muted");

  updateVideoIndicator("尚未偵測");

  showVideoStatus("請先指定影片分頁");

  updateMediaButtons();
}

// ========================================
// 載入 Chrome 分頁
// ========================================

async function loadTabs() {
  setVideoBusy(true);

  try {
    const tabs = await chrome.tabs.query({});

    tabSelect.innerHTML = "";

    tabs.forEach((tab) => {
      if (!tab.url || tab.id === undefined) return;

      const option = document.createElement("option");

      option.value = tab.id;
      option.textContent = tab.title || tab.url;

      tabSelect.appendChild(option);
    });

    const data = await chrome.storage.local.get("targetTabId");

    if (data.targetTabId !== undefined) {
      const targetExists = tabs.some(
        (tab) => tab.id === data.targetTabId && tab.url,
      );

      if (targetExists) {
        tabSelect.value = String(data.targetTabId);

        await showTarget(data.targetTabId);
      } else {
        await chrome.storage.local.remove("targetTabId");

        clearTargetUI();
      }
    } else {
      clearTargetUI();
    }
  } catch (error) {
    clearTargetUI();

    showVideoStatus("載入分頁失敗：" + error.message, "error");
  } finally {
    setVideoBusy(false);
  }
}

// ========================================
// 顯示目前指定分頁
// ========================================

async function showTarget(tabId) {
  const tab = await chrome.tabs.get(tabId);

  selectedTargetTabId = tabId;

  targetTitle.textContent = tab.title || "未知標題";
  targetTitle.title = tab.title || "";

  targetUrl.textContent = tab.url || "";
  targetUrl.title = tab.url || "";

  muteButton.classList.remove("muted");

  updateVideoIndicator("尚未偵測");

  showVideoStatus("已指定分頁，正在偵測影片");
  await autoDetectVideo(tabId);

  updateMediaButtons();
}

// ========================================
// 手動指定分頁
// ========================================

selectButton.addEventListener("click", async () => {
  if (videoBusy) return;

  if (!tabSelect.value) {
    showVideoStatus("請先選擇分頁", "error");
    return;
  }

  const tabId = Number(tabSelect.value);

  setVideoBusy(true);

  try {
    await chrome.tabs.get(tabId);

    await chrome.storage.local.set({
      targetTabId: tabId,
    });

    await showTarget(tabId);
  } catch (error) {
    showVideoStatus("指定分頁失敗：" + error.message, "error");
  } finally {
    setVideoBusy(false);
  }
});

// ========================================
// 偵測所有影片播放器
// ========================================

async function scanVideos(tabId) {
  const results = await chrome.scripting.executeScript({
    target: {
      tabId,
      allFrames: true,
    },

    func: () => {
      return Array.from(document.querySelectorAll("video")).map(
        (video, index) => ({
          index,
          paused: video.paused,
          ended: video.ended,
          muted: video.muted,
          currentTime: video.currentTime,
          duration: Number.isFinite(video.duration) ? video.duration : null,
          readyState: video.readyState,
          area: video.clientWidth * video.clientHeight,
        }),
      );
    },
  });

  return results.flatMap((frame) =>
    (frame.result || []).map((video) => ({
      ...video,
      frameId: frame.frameId,
    })),
  );
}

// ========================================
// 選擇主要影片
// ========================================

function selectMainVideo(videos) {
  if (videos.length === 0) return null;

  return [...videos].sort((a, b) => {
    const aPlaying = !a.paused && !a.ended;
    const bPlaying = !b.paused && !b.ended;

    // 優先選擇正在播放的影片
    if (aPlaying !== bPlaying) {
      return Number(bPlaying) - Number(aPlaying);
    }

    // 優先選擇較大的影片
    return b.area - a.area;
  })[0];
}

// ========================================
// 同步靜音狀態
// ========================================

function updateMuteUI(muted) {
  muteButton.classList.toggle("muted", muted);

  muteButton.querySelector("span").textContent = muted ? "已靜音" : "靜音";

  muteButton.title = muted ? "取消靜音" : "靜音";
}

// ========================================
// 手動偵測影片
// ========================================

let detectionGeneration = 0;
async function autoDetectVideo(tabId) {
  const generation = ++detectionGeneration;
  updateVideoIndicator("偵測中", "detecting");
  for (let attempt = 0; attempt < 6; attempt++) {
    if (generation !== detectionGeneration || selectedTargetTabId !== tabId) return;
    try {
      const videos = await scanVideos(tabId);
      if (generation !== detectionGeneration || selectedTargetTabId !== tabId) return;
      const main = selectMainVideo(videos);
      if (main) {
        updateMuteUI(main.muted);
        updateVideoIndicator("已偵測", "detected");
        showVideoStatus("影片已就緒", "success");
        return;
      }
    } catch (error) {
      if (generation !== detectionGeneration || selectedTargetTabId !== tabId) return;
      if (attempt === 5) { updateVideoIndicator("偵測失敗", "error"); showVideoStatus(error.message, "error"); return; }
    }
    if (attempt === 0) {
      setTimeout(() => retryVideoDetection(tabId, generation), 1000);
      return;
    }
  }
}
async function retryVideoDetection(tabId, generation) {
  for (let i = 0; i < 10; i++) {
    if (generation !== detectionGeneration || selectedTargetTabId !== tabId) return;
    if (!videoBusy) {
      try {
        const main = selectMainVideo(await scanVideos(tabId));
        if (generation !== detectionGeneration || selectedTargetTabId !== tabId) return;
        if (main) { updateMuteUI(main.muted); updateVideoIndicator("已偵測", "detected"); showVideoStatus("影片已就緒", "success"); return; }
      } catch (_) {}
    }
    await new Promise(resolve => setTimeout(resolve, 1000));
  }
  if (generation === detectionGeneration && selectedTargetTabId === tabId) { updateVideoIndicator("未找到影片", "error"); showVideoStatus("尚未找到影片，播放影片後重新開啟此視窗即可再次偵測。"); }
}
chrome.tabs.onUpdated.addListener((id, change) => {
  if (id === selectedTargetTabId && change.status === "complete" && !videoBusy) autoDetectVideo(id);
});

// ========================================
// 統一手動影片控制
// ========================================

async function controlVideoFromPopup(action) {
  if (videoBusy || selectedTargetTabId === null) {
    return;
  }

  setVideoBusy(true);

  showVideoStatus("正在控制影片...", "pending");

  try {
    const videos = await scanVideos(selectedTargetTabId);

    const mainVideo = selectMainVideo(videos);

    if (!mainVideo) {
      updateVideoIndicator("未找到影片", "error");

      throw new Error("找不到影片播放器");
    }

    const results = await chrome.scripting.executeScript({
      target: {
        tabId: selectedTargetTabId,
        frameIds: [mainVideo.frameId],
      },

      func: async (action, index, seekDuration) => {
        const videos = document.querySelectorAll("video");

        const video = videos[index];

        if (!video) {
          return {
            success: false,
            message: "影片播放器已不存在",
          };
        }

        let message = "";

        try {
          switch (action) {
            case "toggle":
              if (video.paused || video.ended) {
                await video.play();

                message = "已播放影片";
              } else {
                video.pause();

                message = "已暫停影片";
              }

              break;

            case "backward":
              video.currentTime = Math.max(
                0,
                video.currentTime - seekDuration.backward,
              );

              message = "已倒退 " + seekDuration.backward + " 秒";

              break;

            case "forward":
              video.currentTime = Math.min(
                Number.isFinite(video.duration) ? video.duration : Infinity,

                video.currentTime + seekDuration.forward,
              );

              message = "已快進 " + seekDuration.forward + " 秒";

              break;

            case "mute":
              video.muted = !video.muted;

              message = video.muted ? "已靜音" : "已取消靜音";

              break;

            default:
              throw new Error("未知的影片控制指令");
          }

          return {
            success: true,
            message,
            paused: video.paused,
            muted: video.muted,
          };
        } catch (error) {
          return {
            success: false,
            message: error.message,
          };
        }
      },

      args: [action, mainVideo.index, activeSeekDuration],
    });

    const result = results[0]?.result;

    if (!result?.success) {
      throw new Error(result?.message || "沒有取得影片控制結果");
    }

    updateMuteUI(result.muted);

    updateVideoIndicator("已偵測", "detected");

    showVideoStatus(result.message, "success");
  } catch (error) {
    showVideoStatus("控制失敗：" + error.message, "error");
  } finally {
    setVideoBusy(false);
  }
}

// ========================================
// 綁定影片控制按鈕
// ========================================

playButton.addEventListener("click", () => {
  controlVideoFromPopup("toggle");
});

backwardButton.addEventListener("click", () => {
  controlVideoFromPopup("backward");
});

forwardButton.addEventListener("click", () => {
  controlVideoFromPopup("forward");
});

muteButton.addEventListener("click", () => {
  controlVideoFromPopup("mute");
});

// ========================================
// 初始化影片控制
// ========================================

updateMediaButtons();

loadTabs();

// ========================================
// 快捷鍵設定
// ========================================

const hotkeyInputs = document.querySelectorAll(".hotkey-input");

const saveHotkeysButton = document.getElementById("saveHotkeysButton");

const resetHotkeysButton = document.getElementById("resetHotkeysButton");

const hotkeyStatus = document.getElementById("hotkeyStatus");

// Windows 修飾鍵
const MOD_ALT = 0x0001;
const MOD_CONTROL = 0x0002;
const MOD_SHIFT = 0x0004;
const MOD_WIN = 0x0008;

// 快捷鍵功能名稱
const HOTKEY_NAMES = {
  toggle: "播放 / 暫停",
  backward: "倒退",
  forward: "快進",
  mute: "靜音 / 取消靜音",
};

// 鍵盤按鍵對應 Windows Virtual Key
const KEY_MAP = {
  Backspace: 0x08,
  Tab: 0x09,
  Enter: 0x0d,
  Pause: 0x13,
  CapsLock: 0x14,
  Space: 0x20,
  PageUp: 0x21,
  PageDown: 0x22,
  End: 0x23,
  Home: 0x24,
  ArrowLeft: 0x25,
  ArrowUp: 0x26,
  ArrowRight: 0x27,
  ArrowDown: 0x28,
  Insert: 0x2d,
  Delete: 0x2e,

  NumpadMultiply: 0x6a,
  NumpadAdd: 0x6b,
  NumpadSubtract: 0x6d,
  NumpadDecimal: 0x6e,
  NumpadDivide: 0x6f,

  NumLock: 0x90,
  ScrollLock: 0x91,

  Semicolon: 0xba,
  Equal: 0xbb,
  Comma: 0xbc,
  Minus: 0xbd,
  Period: 0xbe,
  Slash: 0xbf,
  Backquote: 0xc0,
  BracketLeft: 0xdb,
  Backslash: 0xdc,
  BracketRight: 0xdd,
  Quote: 0xde,
};

// 英文字母 A-Z
for (let i = 0; i < 26; i++) {
  const letter = String.fromCharCode(65 + i);
  KEY_MAP["Key" + letter] = 0x41 + i;
}

// 數字鍵 0-9
for (let i = 0; i <= 9; i++) {
  KEY_MAP["Digit" + i] = 0x30 + i;
  KEY_MAP["Numpad" + i] = 0x60 + i;
}

// 功能鍵 F1-F24
for (let i = 1; i <= 24; i++) {
  KEY_MAP["F" + i] = 0x70 + i - 1;
}

// 按鍵顯示名稱
const KEY_LABELS = {
  0x08: "Backspace",
  0x09: "Tab",
  0x0d: "Enter",
  0x13: "Pause",
  0x14: "Caps Lock",
  0x20: "Space",
  0x21: "Page Up",
  0x22: "Page Down",
  0x23: "End",
  0x24: "Home",
  0x25: "Left",
  0x26: "Up",
  0x27: "Right",
  0x28: "Down",
  0x2d: "Insert",
  0x2e: "Delete",

  0x6a: "Num *",
  0x6b: "Num +",
  0x6d: "Num -",
  0x6e: "Num .",
  0x6f: "Num /",

  0x90: "Num Lock",
  0x91: "Scroll Lock",

  0xba: ";",
  0xbb: "=",
  0xbc: ",",
  0xbd: "-",
  0xbe: ".",
  0xbf: "/",
  0xc0: "`",
  0xdb: "[",
  0xdc: "\\",
  0xdd: "]",
  0xde: "'",
};

// 目前編輯中的快捷鍵
let draftHotkeys = {};

// 已儲存的快捷鍵
let savedHotkeys = {};

// 預設快捷鍵
let defaultHotkeys = {};

// 目前正在錄製的輸入框
let recordingInput = null;

// 是否正在處理設定
let hotkeyBusy = false;

// ========================================
// 快捷鍵顯示
// ========================================

function cloneHotkeys(hotkeys) {
  return JSON.parse(JSON.stringify(hotkeys));
}

function getKeyName(key) {
  // 英文字母與數字
  if ((key >= 0x41 && key <= 0x5a) || (key >= 0x30 && key <= 0x39)) {
    return String.fromCharCode(key);
  }

  // 功能鍵
  if (key >= 0x70 && key <= 0x87) {
    return "F" + (key - 0x70 + 1);
  }

  // 數字鍵盤
  if (key >= 0x60 && key <= 0x69) {
    return "Num " + (key - 0x60);
  }

  return KEY_LABELS[key] || "VK " + key;
}

function formatHotkey(config) {
  if (!config) return "尚未設定";

  const parts = [];

  if (config.modifiers & MOD_CONTROL) {
    parts.push("Ctrl");
  }

  if (config.modifiers & MOD_ALT) {
    parts.push("Alt");
  }

  if (config.modifiers & MOD_SHIFT) {
    parts.push("Shift");
  }

  if (config.modifiers & MOD_WIN) {
    parts.push("Win");
  }

  parts.push(getKeyName(config.key));

  return parts.join(" + ");
}

function renderHotkeys() {
  hotkeyInputs.forEach((input) => {
    const action = input.dataset.action;

    input.value = formatHotkey(draftHotkeys[action]);

    input.classList.remove("invalid");
  });
}

function showHotkeyStatus(message, type = "info") {
  hotkeyStatus.textContent = message;
  hotkeyStatus.className = "hotkey-status " + type;
}

function setHotkeyBusy(busy) {
  hotkeyBusy = busy;

  saveHotkeysButton.disabled = busy;
  resetHotkeysButton.disabled = busy;

  hotkeyInputs.forEach((input) => {
    input.disabled = busy;
  });

  // 等待目前 JavaScript 初始化完成後更新開關
  queueMicrotask(updateHotkeysEnabledUI);
}

// ========================================
// 快捷鍵錄製
// ========================================

let recordingPort = null;
let recordingReady = false;
let recordingVersion = 0;
let recordingTransition = Promise.resolve();

const recordingRequests = new Map();

// 建立 Popup 專用錄製連線
function connectRecordingPort() {
  if (recordingPort) return recordingPort;

  const port = chrome.runtime.connect({
    name: "hotkey-recording",
  });

  recordingPort = port;

  port.onMessage.addListener((message) => {
    if (recordingPort !== port) return;

    if (message.type === "RECORDING_INTERRUPTED") {
      interruptRecording(message.message || "快捷鍵錄製已中斷");

      return;
    }

    const request = recordingRequests.get(message.requestId);

    if (!request) return;

    clearTimeout(request.timer);

    recordingRequests.delete(message.requestId);

    if (message.success) {
      request.resolve(message);
    } else {
      request.reject(new Error(message.message || "快捷鍵狀態切換失敗"));
    }
  });

  port.onDisconnect.addListener(() => {
    const errorMessage = chrome.runtime.lastError?.message;

    if (recordingPort !== port) return;

    recordingPort = null;

    interruptRecording(errorMessage || "錄製連線已中斷");
  });

  return port;
}

// 中斷錄製並清除等待中的請求
function interruptRecording(message) {
  recordingVersion++;

  recordingReady = false;

  for (const request of recordingRequests.values()) {
    clearTimeout(request.timer);

    request.reject(new Error(message));
  }

  recordingRequests.clear();

  const input = recordingInput;

  recordingInput = null;

  if (input) {
    input.classList.remove("recording");

    input.value = formatHotkey(draftHotkeys[input.dataset.action]);

    input.blur();
  }

  renderHotkeys();
  validateHotkeys();

  showHotkeyStatus(message, "error");

  updateHotkeysEnabledUI();
}

// 傳送錄製指令並等待 Background 回覆
function sendRecordingRequest(type) {
  return new Promise((resolve, reject) => {
    let port;

    try {
      port = connectRecordingPort();
    } catch (error) {
      reject(error);
      return;
    }

    const requestId = crypto.randomUUID();

    const timer = setTimeout(() => {
      recordingRequests.delete(requestId);

      reject(new Error("錄製指令回應逾時"));

      // 中斷連線，讓 Background 自動恢復快捷鍵
      if (recordingPort === port) {
        recordingPort = null;

        port.disconnect();

        interruptRecording("錄製指令回應逾時");
      }
    }, 12000);

    recordingRequests.set(requestId, {
      resolve,
      reject,
      timer,
    });

    try {
      port.postMessage({
        type,
        requestId,
      });
    } catch (error) {
      clearTimeout(timer);

      recordingRequests.delete(requestId);

      reject(error);

      if (recordingPort === port) {
        recordingPort = null;

        port.disconnect();

        interruptRecording(error.message);
      }
    }
  });
}

// 確保暫停及恢復指令依序執行
function queueRecordingRequest(type) {
  const task = recordingTransition.then(() => sendRecordingRequest(type));

  recordingTransition = task.catch(() => {});

  return task;
}

// 開始錄製快捷鍵
async function startRecording(input) {
  if (hotkeyBusy || hotkeysEnabledBusy) return;

  if (recordingInput === input) return;

  if (recordingInput) {
    stopRecording().catch(() => {});
  }

  const version = ++recordingVersion;

  recordingInput = input;

  recordingReady = false;

  updateHotkeysEnabledUI();

  input.classList.add("recording");

  input.value = "正在暫停快捷鍵...";

  showHotkeyStatus("正在暫停全域快捷鍵...");

  try {
    await queueRecordingRequest("BEGIN_RECORDING");

    // 避免非同步回覆影響其他輸入框
    if (recordingVersion !== version || recordingInput !== input) {
      return;
    }

    recordingReady = true;

    input.value = "請按下快捷鍵...";

    showHotkeyStatus("正在錄製快捷鍵，按 Esc 取消");
  } catch (error) {
    if (recordingVersion !== version) return;

    recordingReady = false;

    recordingInput = null;

    input.classList.remove("recording");

    input.value = formatHotkey(draftHotkeys[input.dataset.action]);

    input.blur();

    showHotkeyStatus("無法開始錄製：" + error.message, "error");

    updateHotkeysEnabledUI();
  }
}

// 結束錄製並恢復全域快捷鍵
function stopRecording() {
  if (!recordingInput) {
    return recordingTransition;
  }

  recordingVersion++;

  recordingReady = false;

  const input = recordingInput;

  const action = input.dataset.action;

  recordingInput = null;

  input.value = formatHotkey(draftHotkeys[action]);

  input.classList.remove("recording");

  return queueRecordingRequest("END_RECORDING").finally(() => {
    updateHotkeysEnabledUI();
  });
}

// 取得 Windows 修飾鍵
function getModifiers(event) {
  let modifiers = 0;

  if (event.ctrlKey) {
    modifiers |= MOD_CONTROL;
  }

  if (event.altKey) {
    modifiers |= MOD_ALT;
  }

  if (event.shiftKey) {
    modifiers |= MOD_SHIFT;
  }

  if (event.metaKey) {
    modifiers |= MOD_WIN;
  }

  return modifiers;
}

function isModifierKey(event) {
  return ["Control", "Alt", "Shift", "Meta", "AltGraph"].includes(event.key);
}

// 綁定快捷鍵輸入框
hotkeyInputs.forEach((input) => {
  input.addEventListener("focus", () => {
    startRecording(input);
  });

  input.addEventListener("click", () => {
    startRecording(input);
  });

  input.addEventListener("blur", () => {
    if (recordingInput !== input) return;

    stopRecording()
      .then(() => {
        if (recordingInput || hotkeyBusy) return;

        if (validateHotkeys()) {
          showHotkeyStatus("已結束快捷鍵錄製");
        }
      })
      .catch((error) => {
        showHotkeyStatus("恢復快捷鍵失敗：" + error.message, "error");
      });
  });
});

// 接收鍵盤按鍵
document.addEventListener(
  "keydown",
  async (event) => {
    if (!recordingInput || hotkeyBusy) return;

    event.preventDefault();

    event.stopPropagation();

    if (event.repeat) return;

    // Esc 取消錄製
    if (event.key === "Escape") {
      const input = recordingInput;

      const task = stopRecording();

      input.blur();

      try {
        await task;

        if (!recordingInput && !hotkeyBusy) {
          if (validateHotkeys()) {
            showHotkeyStatus("已取消錄製");
          }
        }
      } catch (error) {
        showHotkeyStatus("恢復快捷鍵失敗：" + error.message, "error");
      }

      return;
    }

    // 必須等 Python 確認暫停成功
    if (!recordingReady) return;

    // 修飾鍵不單獨儲存
    if (isModifierKey(event)) {
      const modifiers = getModifiers(event);

      const parts = [];

      if (modifiers & MOD_CONTROL) {
        parts.push("Ctrl");
      }

      if (modifiers & MOD_ALT) {
        parts.push("Alt");
      }

      if (modifiers & MOD_SHIFT) {
        parts.push("Shift");
      }

      if (modifiers & MOD_WIN) {
        parts.push("Win");
      }

      recordingInput.value =
        parts.length > 0 ? parts.join(" + ") + " + ..." : "請按下快捷鍵...";

      return;
    }

    const key = KEY_MAP[event.code];

    if (!key) {
      showHotkeyStatus("不支援此按鍵：" + event.code, "error");

      return;
    }

    const input = recordingInput;

    const action = input.dataset.action;

    draftHotkeys[action] = {
      modifiers: getModifiers(event),
      key: key,
    };

    const task = stopRecording();

    input.blur();

    renderHotkeys();

    // 即使快捷鍵重複，也先顯示設定結果
    validateHotkeys();

    try {
      await task;

      if (!recordingInput && !hotkeyBusy) {
        if (validateHotkeys()) {
          showHotkeyStatus("快捷鍵已修改，請點擊儲存設定");
        }
      }
    } catch (error) {
      showHotkeyStatus("恢復快捷鍵失敗：" + error.message, "error");
    }
  },
  true,
);

// ========================================
// 快捷鍵驗證
// ========================================

function validateHotkeys() {
  hotkeyInputs.forEach((input) => {
    input.classList.remove("invalid");
  });

  const used = new Map();

  let valid = true;
  let errorMessage = "";

  for (const action of Object.keys(HOTKEY_NAMES)) {
    const config = draftHotkeys[action];

    if (!config) {
      valid = false;

      errorMessage = HOTKEY_NAMES[action] + " 尚未設定";

      continue;
    }

    const combination = config.modifiers + ":" + config.key;

    if (used.has(combination)) {
      const previousAction = used.get(combination);

      hotkeyInputs.forEach((input) => {
        if (
          input.dataset.action === action ||
          input.dataset.action === previousAction
        ) {
          input.classList.add("invalid");
        }
      });

      errorMessage =
        HOTKEY_NAMES[previousAction] +
        " 與 " +
        HOTKEY_NAMES[action] +
        " 的快捷鍵重複";

      valid = false;
    } else {
      used.set(combination, action);
    }
  }

  if (!valid) {
    showHotkeyStatus(errorMessage, "error");
  }

  return valid;
}

// ========================================
// 載入快捷鍵設定
// ========================================

async function loadHotkeySettings() {
  setHotkeyBusy(true);

  showHotkeyStatus("正在載入快捷鍵設定...");

  try {
    const response = await chrome.runtime.sendMessage({
      type: "GET_HOTKEYS",
    });

    if (!response?.success) {
      throw new Error(response?.message || "無法取得快捷鍵設定");
    }

    savedHotkeys = cloneHotkeys(response.hotkeys);

    draftHotkeys = cloneHotkeys(response.hotkeys);

    defaultHotkeys = cloneHotkeys(response.defaults);

    renderHotkeys();

    if (response.connected) {
      showHotkeyStatus("快捷鍵設定已載入", "success");
    } else {
      showHotkeyStatus("設定已載入，但 Python 尚未完成連線", "error");
    }
  } catch (error) {
    showHotkeyStatus("載入失敗：" + error.message, "error");
  } finally {
    setHotkeyBusy(false);
  }
}

// ========================================
// 儲存快捷鍵設定
// ========================================

saveHotkeysButton.addEventListener("click", async () => {
  if (hotkeyBusy || hotkeysEnabledBusy) return;

  const task = stopRecording();

  setHotkeyBusy(true);

  try {
    // 等待全域快捷鍵恢復完成
    await task;

    if (!validateHotkeys()) return;

    showHotkeyStatus(
      hotkeysEnabledState.enabled
        ? "正在註冊快捷鍵..."
        : "正在儲存快捷鍵設定...",
    );

    const response = await chrome.runtime.sendMessage({
      type: "SET_HOTKEYS",
      hotkeys: draftHotkeys,
    });

    if (!response?.success) {
      throw new Error(response?.message || "快捷鍵儲存失敗");
    }

    savedHotkeys = cloneHotkeys(response.hotkeys);

    draftHotkeys = cloneHotkeys(response.hotkeys);

    renderHotkeys();

    await loadHotkeysEnabledState();

    showHotkeyStatus(
      hotkeysEnabledState.active
        ? "快捷鍵已儲存並立即生效"
        : "快捷鍵已儲存，目前尚未啟用",
      "success",
    );
  } catch (error) {
    showHotkeyStatus("儲存失敗：" + error.message, "error");
  } finally {
    setHotkeyBusy(false);
  }
});

// ========================================
// 恢復預設快捷鍵
// ========================================

resetHotkeysButton.addEventListener("click", async () => {
  if (hotkeyBusy || hotkeysEnabledBusy) return;

  const task = stopRecording();

  setHotkeyBusy(true);

  try {
    await task;

    if (Object.keys(defaultHotkeys).length === 0) {
      showHotkeyStatus("尚未載入預設快捷鍵", "error");

      return;
    }

    draftHotkeys = cloneHotkeys(defaultHotkeys);

    renderHotkeys();

    showHotkeyStatus("已恢復預設值，請點擊儲存設定");
  } catch (error) {
    showHotkeyStatus("恢復預設失敗：" + error.message, "error");
  } finally {
    setHotkeyBusy(false);
  }
});

// ========================================
// 初始化快捷鍵設定
// ========================================

loadHotkeySettings();

// ========================================
// 跳轉秒數設定
// ========================================

const seekBackwardInput = document.getElementById("seekBackward");
const seekForwardInput = document.getElementById("seekForward");

const saveSeekButton = document.getElementById("saveSeekButton");
const resetSeekButton = document.getElementById("resetSeekButton");

const seekStatus = document.getElementById("seekStatus");

let defaultSeekDuration = {
  backward: 10,
  forward: 10,
};

let minSeekDuration = 1;
let maxSeekDuration = 3600;

let seekBusy = false;
let seekLoaded = false;

// 顯示狀態訊息
function showSeekStatus(message, type = "info") {
  seekStatus.textContent = message;
  seekStatus.className = "hotkey-status " + type;
}

// 控制介面啟用狀態
function setSeekBusy(busy) {
  seekBusy = busy;

  const disabled = busy || !seekLoaded;

  seekBackwardInput.disabled = disabled;
  seekForwardInput.disabled = disabled;

  saveSeekButton.disabled = disabled;
  resetSeekButton.disabled = disabled;
}

// 顯示跳轉秒數
function renderSeekDuration(settings) {
  seekBackwardInput.value = settings.backward;
  seekForwardInput.value = settings.forward;

  seekBackwardInput.classList.remove("invalid");
  seekForwardInput.classList.remove("invalid");
}

// 驗證單一秒數
function isValidSeekInput(input) {
  const value = input.valueAsNumber;

  return (
    Number.isInteger(value) &&
    value >= minSeekDuration &&
    value <= maxSeekDuration
  );
}

// 驗證所有秒數
function validateSeekDuration() {
  const backwardValid = isValidSeekInput(seekBackwardInput);
  const forwardValid = isValidSeekInput(seekForwardInput);

  seekBackwardInput.classList.toggle("invalid", !backwardValid);

  seekForwardInput.classList.toggle("invalid", !forwardValid);

  if (!backwardValid || !forwardValid) {
    showSeekStatus(
      `跳轉秒數必須為 ${minSeekDuration}～${maxSeekDuration} 的整數`,
      "error",
    );

    return false;
  }

  return true;
}

// ========================================
// 載入跳轉秒數設定
// ========================================

async function loadSeekSettings() {
  setSeekBusy(true);

  showSeekStatus("正在載入跳轉秒數設定...");

  try {
    const response = await chrome.runtime.sendMessage({
      type: "GET_SEEK_DURATION",
    });

    if (!response?.success) {
      throw new Error(response?.message || "無法取得跳轉秒數設定");
    }

    defaultSeekDuration = {
      ...response.defaults,
    };

    minSeekDuration = response.min;
    maxSeekDuration = response.max;

    [seekBackwardInput, seekForwardInput].forEach((input) => {
      input.min = minSeekDuration;
      input.max = maxSeekDuration;
      input.step = 1;
    });

    renderSeekDuration(response.settings);

    updateMediaSeekLabels(response.settings);

    seekLoaded = true;

    showSeekStatus("跳轉秒數設定已載入", "success");
  } catch (error) {
    seekLoaded = false;

    showSeekStatus("載入失敗：" + error.message, "error");
  } finally {
    setSeekBusy(false);
  }
}

// ========================================
// 即時驗證輸入數值
// ========================================

[seekBackwardInput, seekForwardInput].forEach((input) => {
  input.addEventListener("input", () => {
    if (seekBusy || !seekLoaded) return;

    if (validateSeekDuration()) {
      showSeekStatus("跳轉秒數已修改，請點擊儲存設定");
    }
  });
});

// ========================================
// 儲存跳轉秒數設定
// ========================================

saveSeekButton.addEventListener("click", async () => {
  if (seekBusy || !seekLoaded) return;

  if (!validateSeekDuration()) return;

  const settings = {
    backward: seekBackwardInput.valueAsNumber,
    forward: seekForwardInput.valueAsNumber,
  };

  setSeekBusy(true);

  showSeekStatus("正在儲存跳轉秒數...");

  try {
    const response = await chrome.runtime.sendMessage({
      type: "SET_SEEK_DURATION",
      settings,
    });

    if (!response?.success) {
      throw new Error(response?.message || "跳轉秒數儲存失敗");
    }

    renderSeekDuration(response.settings);

    updateMediaSeekLabels(response.settings);

    showSeekStatus("跳轉秒數已儲存並立即生效", "success");
  } catch (error) {
    showSeekStatus("儲存失敗：" + error.message, "error");
  } finally {
    setSeekBusy(false);
  }
});

// ========================================
// 恢復預設跳轉秒數
// ========================================

resetSeekButton.addEventListener("click", () => {
  if (seekBusy || !seekLoaded) return;

  renderSeekDuration(defaultSeekDuration);

  showSeekStatus("已恢復預設值，請點擊儲存設定");
});

// ========================================
// 初始化跳轉秒數設定
// ========================================

loadSeekSettings();

// ========================================
// Python 連線狀態
// ========================================

const connectionPanel = document.getElementById("connectionPanel");
const connectionText = document.getElementById("connectionText");
const reconnectButton = document.getElementById("reconnectButton");

// 連線狀態顯示文字
const CONNECTION_LABELS = {
  connected: "Python 已連線",
  connecting: "Python 連線中...",
  disconnected: "Python 未連線",
};

// 目前連線狀態
let currentConnectionStatus = "connecting";

// 是否正在處理手動重連
let reconnectBusy = false;

// 防止舊的查詢結果覆蓋最新狀態
let connectionStatusVersion = 0;

// ========================================
// 連線狀態介面
// ========================================

// 更新重新連線按鈕
function updateReconnectButton() {
  reconnectButton.disabled =
    reconnectBusy || currentConnectionStatus === "connecting";

  reconnectButton.textContent =
    currentConnectionStatus === "connecting" || reconnectBusy
      ? "連線中..."
      : "重新連線";
}

// 更新連線狀態介面
function renderConnectionStatus(status, message = "") {
  if (!Object.hasOwn(CONNECTION_LABELS, status)) {
    status = "disconnected";
  }

  currentConnectionStatus = status;

  connectionPanel.classList.remove("connected", "connecting", "disconnected");

  connectionPanel.classList.add(status);

  connectionText.textContent = CONNECTION_LABELS[status];

  // 滑鼠移到狀態區塊時顯示詳細資訊
  connectionPanel.title = message || CONNECTION_LABELS[status];

  updateReconnectButton();

  queueMicrotask(updateHotkeysEnabledUI);
}

// ========================================
// 接收連線狀態通知
// ========================================

chrome.runtime.onMessage.addListener((message) => {
  if (message.type !== "NATIVE_CONNECTION_CHANGED") {
    return;
  }

  connectionStatusVersion++;

  renderConnectionStatus(message.status, message.message);
});

// ========================================
// 取得目前連線狀態
// ========================================

async function loadConnectionStatus() {
  const version = ++connectionStatusVersion;

  renderConnectionStatus("connecting", "正在確認 Python 連線...");

  try {
    const response = await chrome.runtime.sendMessage({
      type: "GET_CONNECTION_STATUS",
    });

    if (version !== connectionStatusVersion) return;

    if (!response?.success) {
      throw new Error(response?.message || "無法取得 Python 連線狀態");
    }

    renderConnectionStatus(response.status, response.message);
  } catch (error) {
    if (version !== connectionStatusVersion) return;

    renderConnectionStatus("disconnected", error.message);
  }
}

// ========================================
// 手動重新連線
// ========================================

reconnectButton.addEventListener("click", async () => {
  if (reconnectBusy || currentConnectionStatus === "connecting") {
    return;
  }

  reconnectBusy = true;

  const version = ++connectionStatusVersion;

  renderConnectionStatus("connecting", "正在重新建立 Python 連線...");

  try {
    const response = await chrome.runtime.sendMessage({
      type: "RECONNECT_NATIVE",
    });

    if (version !== connectionStatusVersion) return;

    if (!response?.success) {
      throw new Error(response?.message || "無法重新建立 Python 連線");
    }

    renderConnectionStatus(response.status, response.message);
  } catch (error) {
    if (version !== connectionStatusVersion) return;

    renderConnectionStatus("disconnected", "重新連線失敗：" + error.message);
  } finally {
    reconnectBusy = false;

    updateReconnectButton();

    updateHotkeysEnabledUI();
  }
});

// ========================================
// 初始化 Python 連線狀態
// ========================================

loadConnectionStatus();

// ========================================
// 快捷鍵啟用／停用
// ========================================

const hotkeysEnabledSwitch = document.getElementById("hotkeysEnabledSwitch");

const hotkeysEnabledText = document.getElementById("hotkeysEnabledText");

const hotkeysEnabledStatus = document.getElementById("hotkeysEnabledStatus");
const standardModeButton = document.getElementById("standardModeButton");
const compatibilityModeButton = document.getElementById("compatibilityModeButton");
const hotkeyModeStatus = document.getElementById("hotkeyModeStatus");

let hotkeyModeBusy = false;
let hotkeyModeLocalError = "";

// 快捷鍵目前狀態
let hotkeysEnabledState = {
  enabled: true,
  active: false,
  suspended: false,
  connected: false,
  initialized: false,
  error: "",
  preferredMode: "standard",
  modeSupported: false,
  mode: "standard",
  modeState: "standard",
  modeError: "",
};

let hotkeysEnabledLoaded = false;
let hotkeysEnabledBusy = false;
let hotkeysEnabledVersion = 0;

// ========================================
// 更新開關介面
// ========================================

function updateHotkeysEnabledUI() {
  const state = hotkeysEnabledState;

  hotkeysEnabledSwitch.checked = state.enabled;

  hotkeysEnabledSwitch.disabled =
    !hotkeysEnabledLoaded ||
    hotkeysEnabledBusy ||
    hotkeyBusy ||
    reconnectBusy ||
    currentConnectionStatus !== "connected" ||
    !state.connected ||
    !state.initialized ||
    state.suspended ||
    recordingInput !== null;

  let text = "";
  let message = "";
  let style = "";

  if (hotkeysEnabledBusy) {
    text = "切換中";
    message = "正在切換全域快捷鍵狀態...";
    style = "pending";
  } else if (!hotkeysEnabledLoaded) {
    text = "讀取中";
    message = state.error || "正在讀取快捷鍵啟用狀態...";
    style = state.error ? "error" : "pending";
  } else if (!state.connected || currentConnectionStatus !== "connected") {
    text = "未連線";
    message = "Python 尚未連線，等待重新連線";
    style = "pending";
  } else if (!state.initialized) {
    text = "初始化中";
    message = "正在恢復快捷鍵設定...";
    style = "pending";
  } else if (state.suspended || recordingInput) {
    text = "錄製中";
    message = "正在錄製快捷鍵，暫時禁止切換開關";
    style = "pending";
  } else if (state.error) {
    text = state.enabled && !state.active ? "啟用失敗" : "操作失敗";

    message = state.error;
    style = "error";
  } else if (state.enabled && state.active) {
    text = "已啟用";
    message = "全域快捷鍵已啟用";
    style = "enabled";
  } else if (!state.enabled && !state.active) {
    text = "已停用";
    message = "全域快捷鍵已停用，仍可修改快捷鍵設定";
    style = "disabled";
  } else {
    text = "狀態異常";
    message = "快捷鍵實際狀態與儲存設定不一致";
    style = "error";
  }

  hotkeysEnabledText.textContent = text;

  hotkeysEnabledText.className = "hotkey-enabled-text " + style;

  hotkeysEnabledStatus.textContent = message;

  hotkeysEnabledStatus.className = "hotkey-enabled-status " + style;

  // 同步影片控制分頁的快捷鍵狀態
  const controlHotkeysStatus = document.getElementById("controlHotkeysStatus");

  controlHotkeysStatus.textContent = text;

  controlHotkeysStatus.className = "summary-value " + style;

  controlHotkeysStatus.title = message;
  updateHotkeyModeUI();
}

// ========================================
// 快捷鍵偵測模式
// ========================================

function updateHotkeyModeUI() {
  const state = hotkeysEnabledState;
  const connected = state.connected && currentConnectionStatus === "connected";
  const locked = !hotkeysEnabledLoaded || !connected || !state.initialized ||
    !state.modeSupported || hotkeyModeBusy || hotkeyBusy || hotkeysEnabledBusy ||
    reconnectBusy || state.suspended || recordingInput !== null;

  const compatibilityActive = connected && state.mode === "compatibility" &&
    state.modeState === "active";
  const modeStarting = connected && state.modeState === "starting";
  const standardActive = connected && !compatibilityActive;

  standardModeButton.disabled = locked ||
    (standardActive && !modeStarting && state.preferredMode === "standard" &&
      !state.modeError && !hotkeyModeLocalError);
  compatibilityModeButton.disabled = locked || modeStarting || compatibilityActive;

  standardModeButton.className = standardActive ? "primary-button" : "secondary-button";
  compatibilityModeButton.className = compatibilityActive ? "primary-button" : "secondary-button";
  standardModeButton.setAttribute("aria-pressed", String(standardActive));
  compatibilityModeButton.setAttribute("aria-pressed", String(compatibilityActive));

  let text = "";
  let style = "pending";
  if (!connected || !state.initialized || !hotkeysEnabledLoaded) {
    text = "等待 Python 連線及快捷鍵初始化";
  } else if (!state.modeSupported) {
    text = "目前 Native Host 未支援相容模式，請更新後重新連線";
    style = "error";
  } else if (hotkeyModeBusy || modeStarting) {
    text = "正在等待管理員授權及 Worker 連線（目前仍為標準模式）";
  } else if (hotkeyModeLocalError || state.modeError) {
    text = (compatibilityActive ? "相容模式：" : "目前標準模式：") +
      (hotkeyModeLocalError || state.modeError);
    style = "error";
  } else if (compatibilityActive) {
    text = "相容模式已啟動，管理員 Worker 已連線";
    style = "enabled";
  } else if (state.preferredMode === "compatibility") {
    text = "目前標準模式，已記憶相容模式；點擊相容模式重新授權啟動";
  } else {
    text = "標準模式已啟用";
    style = "enabled";
  }

  hotkeyModeStatus.textContent = text;
  hotkeyModeStatus.className = "hotkey-enabled-status " + style;
}

async function changeHotkeyMode(mode) {
  if (hotkeyModeBusy) return;

  hotkeyModeBusy = true;
  hotkeyModeLocalError = "";
  setHotkeyBusy(true);
  try {
    const response = await chrome.runtime.sendMessage({
      type: "SET_HOTKEY_MODE",
      mode,
    });
    if (!response?.success) {
      throw new Error(response?.message || "快捷鍵模式切換失敗");
    }
    // 重新查詢最新狀態，避免較晚返回的 starting 覆蓋 Worker 已連線狀態。
    await loadHotkeysEnabledState();
  } catch (error) {
    hotkeyModeLocalError = error.message;
    await loadHotkeysEnabledState();
  } finally {
    hotkeyModeBusy = false;
    setHotkeyBusy(false);
    updateHotkeysEnabledUI();
  }
}

standardModeButton.addEventListener("click", () => changeHotkeyMode("standard"));
compatibilityModeButton.addEventListener("click", () => changeHotkeyMode("compatibility"));

// ========================================
// 同步 Background 狀態
// ========================================

function applyHotkeysEnabledState(response) {
  hotkeysEnabledState = {
    enabled: response.enabled !== false,
    active: response.active === true,
    suspended: response.suspended === true,
    connected: response.connected === true,
    initialized: response.initialized === true,
    error: response.error || "",
    preferredMode: response.preferredMode === "compatibility" ? "compatibility" : "standard",
    modeSupported: response.modeSupported === true,
    mode: response.mode === "compatibility" ? "compatibility" : "standard",
    modeState: response.modeState || "standard",
    modeError: response.modeError || "",
  };

  hotkeysEnabledLoaded = true;

  updateHotkeysEnabledUI();
}

// ========================================
// 載入快捷鍵開關設定
// ========================================

async function loadHotkeysEnabledState() {
  const version = ++hotkeysEnabledVersion;

  try {
    const response = await chrome.runtime.sendMessage({
      type: "GET_HOTKEYS_ENABLED",
    });

    if (version !== hotkeysEnabledVersion) return;

    if (!response?.success) {
      throw new Error(response?.message || "無法取得快捷鍵啟用狀態");
    }

    applyHotkeysEnabledState(response);
  } catch (error) {
    if (version !== hotkeysEnabledVersion) return;

    hotkeysEnabledLoaded = false;

    hotkeysEnabledState.error = error.message;

    updateHotkeysEnabledUI();
  }
}

// ========================================
// 接收快捷鍵狀態通知
// ========================================

chrome.runtime.onMessage.addListener((message) => {
  if (message.type === "HOTKEYS_ENABLED_CHANGED") {
    hotkeysEnabledVersion++;

    applyHotkeysEnabledState(message);
  }

  if (message.type === "NATIVE_CONNECTION_CHANGED") {
    loadHotkeysEnabledState();
  }
});

// ========================================
// 切換快捷鍵開關
// ========================================

hotkeysEnabledSwitch.addEventListener("change", async () => {
  if (
    hotkeysEnabledBusy ||
    hotkeyBusy ||
    reconnectBusy ||
    !hotkeysEnabledLoaded ||
    currentConnectionStatus !== "connected" ||
    !hotkeysEnabledState.connected ||
    !hotkeysEnabledState.initialized ||
    hotkeysEnabledState.suspended ||
    recordingInput
  ) {
    updateHotkeysEnabledUI();
    return;
  }

  const enabled = hotkeysEnabledSwitch.checked;

  hotkeysEnabledBusy = true;

  const version = ++hotkeysEnabledVersion;

  updateHotkeysEnabledUI();

  try {
    const response = await chrome.runtime.sendMessage({
      type: "SET_HOTKEYS_ENABLED",
      enabled,
    });

    if (!response?.success) {
      throw new Error(response?.message || "快捷鍵開關切換失敗");
    }

    if (version === hotkeysEnabledVersion) {
      applyHotkeysEnabledState(response);
    }

    await loadHotkeysEnabledState();
  } catch (error) {
    await loadHotkeysEnabledState();

    hotkeysEnabledState.error = error.message;
  } finally {
    hotkeysEnabledBusy = false;

    updateHotkeysEnabledUI();
  }
});

// ========================================
// 初始化快捷鍵開關
// ========================================

updateHotkeysEnabledUI();

loadHotkeysEnabledState();

// ========================================
// UI 分頁導覽
// ========================================

const tabButtons = document.querySelectorAll(".tab-button");

const tabPanels = document.querySelectorAll(".tab-panel");

let currentUITab = "control";

let switchingUITab = false;

// ========================================
// 切換功能分頁
// ========================================

async function switchUITab(tabName) {
  if (switchingUITab) return;

  if (currentUITab === tabName) return;

  const targetPanel = Array.from(tabPanels).find(
    (panel) => panel.dataset.panel === tabName,
  );

  if (!targetPanel) return;

  switchingUITab = true;

  try {
    // 離開快捷鍵分頁時結束錄製
    if (currentUITab === "hotkeys") {
      const input = recordingInput;

      const task = stopRecording();

      if (input) {
        input.blur();
      }

      try {
        await task;
      } catch (error) {
        showHotkeyStatus("恢復快捷鍵失敗：" + error.message, "error");
      }
    }

    currentUITab = tabName;

    // 更新導覽按鈕
    tabButtons.forEach((button) => {
      const active = button.dataset.tab === tabName;

      button.classList.toggle("active", active);

      button.setAttribute("aria-pressed", String(active));
    });

    // 更新分頁內容
    tabPanels.forEach((panel) => {
      const active = panel.dataset.panel === tabName;

      panel.classList.toggle("active", active);

      panel.hidden = !active;
    });

    // 回到影片控制時同步快捷鍵狀態
    if (tabName === "control") {
      updateHotkeysEnabledUI();
    }
  } finally {
    switchingUITab = false;
  }
}

// ========================================
// 綁定分頁按鈕
// ========================================

tabButtons.forEach((button) => {
  button.addEventListener("click", () => {
    switchUITab(button.dataset.tab);
  });
});

// ========================================
// 顯示擴充功能版本
// ========================================

function loadAppVersion() {
  const appVersion = document.getElementById("appVersion");

  const manifest = chrome.runtime.getManifest();

  appVersion.textContent = "v" + manifest.version;
}

// ========================================
// 初始化新版 UI
// ========================================

loadAppVersion();

const themeLightButton = document.getElementById("themeLightButton");
const themeDarkButton = document.getElementById("themeDarkButton");
let themeChangedByUser = false;
let pendingThemeSave = Promise.resolve();

function applyTheme(dark) {
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  themeLightButton.setAttribute("aria-pressed", String(!dark));
  themeDarkButton.setAttribute("aria-pressed", String(dark));
}

function selectTheme(dark) {
  themeChangedByUser = true;
  applyTheme(dark);
  const uiTheme = dark ? "dark" : "light";
  // Save in click order, so a slow storage operation cannot overwrite the latest choice.
  pendingThemeSave = pendingThemeSave
    .then(() => chrome.storage.local.set({ uiTheme }))
    .catch(console.error);
}

chrome.storage.local.get("uiTheme")
  .then(data => {
    if (!themeChangedByUser) applyTheme(data.uiTheme === "dark");
  })
  .catch(console.error);

themeLightButton.addEventListener("click", () => selectTheme(false));
themeDarkButton.addEventListener("click", () => selectTheme(true));
