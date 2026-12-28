const HOST_NAME = "com.gamevideocontroller.host";

let nativePort = null;
let reconnectTimer = null;

// 建立 Python 連線
function connectNativeHost() {
  if (nativePort) return;

  try {
    nativePort = chrome.runtime.connectNative(HOST_NAME);

    nativePort.onMessage.addListener((message) => {
      if (message.type === "HOTKEY") {
        handleHotkey(message.action);
      }
    });

    nativePort.onDisconnect.addListener(() => {
      console.log("Python 連線中斷：", chrome.runtime.lastError?.message);

      nativePort = null;

      clearTimeout(reconnectTimer);

      reconnectTimer = setTimeout(connectNativeHost, 3000);
    });
  } catch (error) {
    console.error("連線失敗：", error);
  }
}

// 控制指定分頁的影片
async function controlVideo(action) {
  const data = await chrome.storage.local.get("targetTabId");

  const tabId = data.targetTabId;

  if (tabId === undefined) {
    console.log("尚未指定影片分頁");
    return;
  }

  try {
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

      func: (action) => {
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
            video.currentTime = Math.max(0, video.currentTime - 10);
            break;

          case "forward":
            video.currentTime = Math.min(
              video.duration || Infinity,
              video.currentTime + 10,
            );
            break;

          case "mute":
            video.muted = !video.muted;
            break;
        }
      },

      args: [action],
    });
  } catch (error) {
    console.error("影片控制失敗：", error);
  }
}

// 接收快捷鍵命令
function handleHotkey(action) {
  controlVideo(action);
}

// Popup 可以透過這個入口測試連線
chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
  if (message.type === "TEST_NATIVE") {
    if (!nativePort) {
      connectNativeHost();
    }

    sendResponse({
      connected: nativePort !== null,
    });

    return true;
  }

  if (message.type === "CONTROL_VIDEO") {
    controlVideo(message.action);

    sendResponse({ success: true });

    return true;
  }
});

// 啟動連線
connectNativeHost();
