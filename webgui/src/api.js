const BASE = '';

async function get(path) {
  const r = await fetch(`${BASE}${path}`);
  if (!r.ok) {
    const err = await r.json().catch(() => ({ error: r.statusText }));
    throw new Error(err.error || err.message || r.statusText);
  }
  return r.json();
}

async function post(path, body) {
  const r = await fetch(`${BASE}${path}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: body !== undefined ? JSON.stringify(body) : undefined,
  });
  if (!r.ok) {
    const err = await r.json().catch(() => ({ error: r.statusText }));
    const error = new Error(err.error || err.message || r.statusText);
    // Plain-text explanation of the API (e.g. which hotkey is assigned twice).
    error.detail = err.message || null;
    throw error;
  }
  return r.json();
}

async function del(path) {
  // The API refuses changing requests without the JSON type (no simple
  // cross-site requests), so DELETE sends it like post() does.
  const r = await fetch(`${BASE}${path}`, {
    method: 'DELETE',
    headers: { 'Content-Type': 'application/json' },
  });
  if (!r.ok) {
    const err = await r.json().catch(() => ({ error: r.statusText }));
    throw new Error(err.error || err.message || r.statusText);
  }
  return r.json();
}

export function getStatus() {
  return get('/api/status');
}

export function getSettings() {
  return get('/api/settings');
}

export function saveSettings(settings) {
  return post('/api/settings', settings);
}

export function getUpdateStatus() {
  return get('/api/update/status');
}

export function checkForUpdates() {
  return post('/api/update/check', {});
}

export function downloadUpdate() {
  return post('/api/update/download', {});
}

export function installUpdate() {
  return post('/api/update/install', {});
}

export function saveUpdateSettings(settings) {
  return post('/api/update/settings', settings);
}

// ZIP of the installed version for a USB stick (development channel only).
export function getUsbPackage() {
  return get('/api/update/usb-package');
}

export function createUsbPackage(options = {}) {
  // { pythonInstaller: 'downloads' }: use the python.org file the user saved
  // with the browser in Downloads (the build checks its SHA-256 all the same).
  const body = options.pythonInstaller ? { python_installer: options.pythonInstaller } : {};
  return post('/api/update/usb-package', body);
}

// Updates from a connected FlowShift with a newer version (peer_update.py).
export function getPeerUpdate() {
  return get('/api/update/peer');
}

export function savePeerUpdateSettings(settings) {
  // Exactly { policy: 'notify' | 'download' | 'install', allow_development: boolean }.
  return post('/api/update/peer/settings', settings);
}

export function peerUpdateAction(action) {
  // 'download', 'install' or 'cancel'.
  return post(`/api/update/peer/${action}`, {});
}

// Receiver: "Always accept updates from <PC>" (trusted: true) or remove it.
export function trustPeerUpdates(deviceId, trusted, allowDevelopment = true) {
  return post('/api/update/peer/trust', { device_id: deviceId, trusted, allow_development: allowDevelopment });
}

// Sender: "Install update on <PC> now" (only when that PC allowed it once).
export function requestPeerInstall(identity) {
  return post('/api/update/peer/remote-install', { identity });
}

// Write-only: FlowShift keeps the Forgejo access in the Windows credential
// store and never sends it back. null removes it.
export function saveDevelopmentAccess(token) {
  return post('/api/update/development-access', { token });
}

export function getPeers() {
  return get('/api/peers');
}

export function getClipboardProfiles() {
  return get('/api/clipboard/profiles');
}

export function getClipboardItems(profile) {
  const q = profile ? `?profile=${encodeURIComponent(profile)}` : '';
  return get(`/api/clipboard/items${q}`);
}

export function getClipboardItem(profile, itemId) {
  return get(`/api/clipboard/item/${encodeURIComponent(itemId)}?profile=${encodeURIComponent(profile)}`);
}

export function pasteItem(profile, itemId) {
  return post(`/api/clipboard/item/${encodeURIComponent(itemId)}/paste?profile=${encodeURIComponent(profile)}`);
}

export function deleteItem(profile, itemId) {
  return del(`/api/clipboard/item/${encodeURIComponent(itemId)}?profile=${encodeURIComponent(profile)}`);
}

// Deletes the selected items at once; there is no confirmation step.
export function deleteItems(profile, itemIds) {
  return post(`/api/clipboard/delete?profile=${encodeURIComponent(profile)}`, { item_ids: itemIds });
}

// scope is 'pinned' or 'unpinned': only that area of the profile is emptied.
export function clearClipboard(profile, scope) {
  return post(`/api/clipboard/clear?profile=${encodeURIComponent(profile)}&scope=${encodeURIComponent(scope)}`);
}

export function pinItem(profile, itemId, pinned) {
  return post(`/api/clipboard/item/${encodeURIComponent(itemId)}/pin?profile=${encodeURIComponent(profile)}`, { pinned });
}

export function copyItemCardText(profile, itemId, field) {
  return post(`/api/clipboard/item/${encodeURIComponent(itemId)}/copy-text?profile=${encodeURIComponent(profile)}`, { field });
}

export function requestItem(profile, itemId) {
  return post(`/api/clipboard/item/${encodeURIComponent(itemId)}/request?profile=${encodeURIComponent(profile)}`);
}

export function syncClipboard(profile) {
  return post(`/api/clipboard/sync?profile=${encodeURIComponent(profile)}`);
}

export function activateForwarding(profile) {
  return post('/api/forwarding/activate', { profile });
}

export function deactivateForwarding() {
  return post('/api/forwarding/deactivate');
}

export function toggleForwarding(profile) {
  return post('/api/forwarding/toggle', { profile });
}

export function getClipboardProgress() {
  return get('/api/clipboard/progress');
}

export function getClipboardStatus(profile) {
  const q = profile ? `?profile=${encodeURIComponent(profile)}` : '';
  return get(`/api/clipboard/status${q}`);
}

export function getHotkeys() {
  return get('/api/hotkeys');
}

export function getDisplayLayout() {
  return get('/api/display/layout');
}

export function saveDisplayLayout(layout) {
  return post('/api/display/layout', { layout });
}

// Put a peer where its own Display Layout says this PC sits.
export function mirrorArrangement(peerIdentity) {
  return post('/api/display/mirror', { peer_identity: peerIdentity });
}

export function subscribeSSE(onEvent, onOpen) {
  const es = new EventSource(`${BASE}/api/events`);
  es.onmessage = (e) => {
    try {
      onEvent(JSON.parse(e.data));
    } catch { }
  };
  // Also after a reconnect: the Event Log reloads what it missed meanwhile.
  if (onOpen) es.onopen = () => onOpen();
  es.onerror = () => { };
  return () => es.close();
}

// Event Log page: the last 500 log lines from INFO upwards (with kind and
// device for the filters) and the log folder.
export function getLogs(after = 0) {
  return get(`/api/logs${after ? `?after=${encodeURIComponent(after)}` : ''}`);
}

export function openLogFolder() {
  return post('/api/logs/open-folder', {});
}

export function addPeer(peer) {
  return post('/api/peers/add', peer);
}

export function removePeer(index, name, host) {
  return post('/api/peers/remove', { index, name, host });
}

export function scanNetwork(timeout) {
  return post('/api/peers/scan', { timeout: timeout || 3.0 });
}

// Peers page: is port 45781 open in Windows Firewall on this PC; "Set up
// firewall" adds the rules (Windows asks for administrator rights).
export function checkFirewall() {
  return post('/api/firewall/check', {});
}

export function repairFirewall() {
  return post('/api/firewall/repair', {});
}

// Settings > Remote Preview: capture and show one picture of this PC's screen.
export function remotePreviewSelfTest(frames) {
  return post('/api/remote-preview/self-test', { frames: frames || 3 });
}

export function getAutoStart() {
  return get('/api/auto-start');
}

export function setAutoStart(enabled) {
  return post('/api/auto-start', { enabled });
}

export function shutdownApp() {
  return post('/api/shutdown');
}

export function editPeer(index, data) {
  return post('/api/peers/edit', { index, ...data });
}

export function pingPeer(peerRef) {
  return post('/api/peers/ping', { peer: peerRef });
}

// A PC that has this PC in its list dialed in; add it here too (or not).
export function acceptPairRequest(key) {
  return post('/api/peers/requests/accept', { key });
}

export function dismissPairRequest(key) {
  return post('/api/peers/requests/dismiss', { key });
}

export function getDiagnostics() {
  return post('/api/diagnostics');
}

export function showDiagnosticOverlay(mode) {
  return post('/api/overlay/show', { mode, payload: { diagnostic: true } });
}

export function hideDiagnosticOverlay() {
  return post('/api/overlay/hide');
}

export function pingOverlay() {
  return post('/api/overlay/ping');
}

export function getActions() {
  return get('/api/actions');
}

export function saveWheel(wheel) {
  return post('/api/actions/wheel', wheel);
}

export async function executeAction(actionId, context) {
  const r = await fetch(`${BASE}/api/actions/execute`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ action_id: actionId, context: context || {} }),
  });
  const data = await r.json().catch(() => ({}));
  if (r.ok || r.status === 409) return data;
  throw new Error(data.message || data.error || r.statusText);
}

export function injectType(text) {
  return post('/api/inject/type', { text });
}

export function injectKey(vk, action) {
  return post('/api/inject/key', { vk, action: action || 'tap' });
}

export function getWebguiConfig() {
  return get('/api/webgui/config');
}

export function setWebguiConfig(data) {
  return post('/api/webgui/config', data);
}

export function restartService() {
  return post('/api/restart');
}
