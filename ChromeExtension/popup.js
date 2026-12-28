const tabSelect = document.getElementById("tabSelect");
const selectButton = document.getElementById("selectButton");
const detectButton = document.getElementById("detectButton");

const targetTitle = document.getElementById("targetTitle");
const targetUrl = document.getElementById("targetUrl");
const videoStatus = document.getElementById("videoStatus");

// 載入 Chrome 分頁
async function loadTabs() {
  const tabs = await chrome.tabs.query({});

  tabSelect.innerHTML = "";

  tabs.forEach((tab) => {
    // 過濾沒有網址的分頁
    if (!tab.url) return;

    const option = document.createElement("option");

    option.value = tab.id;
    option.textContent = tab.title || tab.url;

    tabSelect.appendChild(option);
  });

  // 載入已儲存的目標
  const data = await chrome.storage.local.get("targetTabId");

  if (data.targetTabId !== undefined) {
    const targetExists = tabs.some((tab) => tab.id === data.targetTabId);

    if (targetExists) {
      tabSelect.value = String(data.targetTabId);
      await showTarget(data.targetTabId);
    } else {
      await chrome.storage.local.remove("targetTabId");
    }
  }
}

// 顯示目前指定分頁
async function showTarget(tabId) {
  const tabs = await chrome.tabs.get(tabId);

  targetTitle.textContent = tabs.title || "未知標題";
  targetUrl.textContent = tabs.url || "";
}

// 手動指定分頁
selectButton.addEventListener("click", async () => {
  const tabId = Number(tabSelect.value);

  if (!tabId) {
    alert("請先選擇分頁");
    return;
  }

  await chrome.storage.local.set({
    targetTabId: tabId,
  });

  await showTarget(tabId);

  videoStatus.textContent = "已指定分頁，尚未偵測影片";
});

// 偵測 HTML5 Video
detectButton.addEventListener("click", async () => {
  const data = await chrome.storage.local.get("targetTabId");

  if (data.targetTabId === undefined) {
    videoStatus.textContent = "請先指定分頁";
    return;
  }

  videoStatus.textContent = "正在偵測...";

  try {
    const results = await chrome.scripting.executeScript({
      target: {
        tabId: data.targetTabId,
        allFrames: true,
      },

      func: () => {
        const videos = Array.from(document.querySelectorAll("video"));

        return {
          title: document.title,
          url: location.href,
          videoCount: videos.length,
          videos: videos.map((video, index) => ({
            index: index,
            paused: video.paused,
            currentTime: Math.floor(video.currentTime),
            duration: Number.isFinite(video.duration)
              ? Math.floor(video.duration)
              : null,
            readyState: video.readyState,
          })),
        };
      },
    });

    const frames = results.map((result) => result.result).filter(Boolean);

    const total = frames.reduce((sum, frame) => sum + frame.videoCount, 0);

    if (total > 0) {
      const playing = frames.reduce(
        (sum, frame) => sum + frame.videos.filter((v) => !v.paused).length,
        0,
      );

      videoStatus.textContent =
        `找到 ${total} 個影片播放器，` + `${playing} 個正在播放。`;
    } else {
      videoStatus.textContent = "沒有找到 HTML5 Video 播放器。";
    }
  } catch (error) {
    videoStatus.textContent = "偵測失敗：" + error.message;
  }
});

// 播放 / 暫停指定分頁的影片
document.getElementById("playButton").addEventListener("click", async () => {
  const data = await chrome.storage.local.get("targetTabId");

  if (data.targetTabId === undefined) {
    videoStatus.textContent = "請先指定分頁";
    return;
  }

  try {
    const results = await chrome.scripting.executeScript({
      target: {
        tabId: data.targetTabId,
        allFrames: true,
      },

      func: () => {
        const videos = Array.from(document.querySelectorAll("video"));

        if (videos.length === 0) {
          return "找不到影片";
        }

        // 優先選擇正在播放的影片
        const video = videos.find((v) => !v.paused) || videos[0];

        if (video.paused) {
          video.play();
          return "已送出播放命令";
        } else {
          video.pause();
          return "已暫停影片";
        }
      },
    });

    const result = results.find((r) => r.result);

    videoStatus.textContent = result ? result.result : "沒有取得控制結果";
  } catch (error) {
    videoStatus.textContent = "控制失敗：" + error.message;
  }
});

loadTabs();
