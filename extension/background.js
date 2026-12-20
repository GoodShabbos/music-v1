// The conversion page runs in its own tab: reading a PDF takes 1-2 minutes, longer than a popup stays open.
chrome.action.onClicked.addListener(() => chrome.tabs.create({ url: chrome.runtime.getURL('convert.html') }));
