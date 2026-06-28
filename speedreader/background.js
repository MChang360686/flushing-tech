chrome.runtime.onInstalled.addListener(() => {
  chrome.contextMenus.create({
    id: "speedRead",
    title: "⚡ Speed Read Selection",
    contexts: ["selection"]
  });
});

chrome.contextMenus.onClicked.addListener((info, tab) => {
  if (info.menuItemId === "speedRead" && info.selectionText) {
    chrome.tabs.sendMessage(tab.id, {
      action: "openReader",
      text: info.selectionText.trim()
    });
  }
});
