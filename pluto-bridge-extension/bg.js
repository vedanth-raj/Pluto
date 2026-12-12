// Pluto Bridge: relays Pluto's browser actions into a tab of YOUR Chrome (so your logins work).
// Connects only to Pluto on this laptop (ws://127.0.0.1) and proves itself with the secret token in config.js.
// Pluto only ever controls tabs it opened itself; your other tabs are never touched.
importScripts('config.js');  // defines PLUTO = { port, token }
let ws = null;
const attached = new Set();   // tabs Pluto opened and is controlling right now
const ours = new Set();       // every tab Pluto opened (it may only control these)

function connect() {
  if (ws && (ws.readyState === WebSocket.CONNECTING || ws.readyState === WebSocket.OPEN)) return;
  try { ws = new WebSocket(`ws://127.0.0.1:${PLUTO.port}/?token=${PLUTO.token}`); } catch (e) { ws = null; return; }
  ws.onmessage = async (ev) => {
    let m;
    try { m = JSON.parse(ev.data); } catch (e) { return; }
    const reply = { id: m.id };
    try { reply.result = await handle(m); } catch (e) { reply.error = String((e && e.message) || e); }
    if (ws && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(reply));
  };
  ws.onclose = () => { ws = null; };
  ws.onerror = () => {};
}

async function attach(tabId) {
  if (!ours.has(tabId)) throw new Error('Pluto may only control tabs it opened');
  if (!attached.has(tabId)) { await chrome.debugger.attach({ tabId }, '1.3'); attached.add(tabId); }
}

async function handle(m) {
  if (m.op === 'ping') return 'pong';
  if (m.op === 'open') {
    const win = await chrome.windows.getLastFocused({ windowTypes: ['normal'] }).catch(() => null);
    let tab;
    if (win) {
      tab = await chrome.tabs.create({ url: m.url || 'about:blank', active: true, windowId: win.id });
      await chrome.windows.update(win.id, { focused: true, state: win.state === 'minimized' ? 'normal' : win.state });   // in front of you
    } else {   // Chrome is running with no window open: open one
      const w = await chrome.windows.create({ url: m.url || 'about:blank', focused: true });
      tab = w.tabs[0];
    }
    ours.add(tab.id);
    await attach(tab.id);
    return { tabId: tab.id };
  }
  if (m.op === 'cdp') {
    await attach(m.tabId);
    return await chrome.debugger.sendCommand({ tabId: m.tabId }, m.method, m.params || {});
  }
  if (m.op === 'release') {   // task finished: stop controlling the tab (it stays open for you)
    if (attached.has(m.tabId)) { attached.delete(m.tabId); await chrome.debugger.detach({ tabId: m.tabId }).catch(() => {}); }
    return true;
  }
  throw new Error('unknown op ' + m.op);
}

chrome.debugger.onDetach.addListener((src, why) => {
  attached.delete(src.tabId);
  if (why === 'canceled_by_user') ours.delete(src.tabId);   // you clicked "Cancel" on the bar: Pluto lets go, for good
});
chrome.tabs.onRemoved.addListener((tabId) => { attached.delete(tabId); ours.delete(tabId); });
chrome.alarms.get('pluto', (a) => { if (!a) chrome.alarms.create('pluto', { periodInMinutes: 0.5 }); });
chrome.alarms.onAlarm.addListener(connect);   // wake up every 30 s and reconnect if Pluto restarted
chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
connect();
