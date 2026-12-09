/* Settings > Devices > Data sync: the user's assets (memory, skills, rules,
   knowledge) kept the same across devices.
   - Off: a switch. Turning it on asks which device keeps the data (this
     one, one the console connects to, or a git repository) and which
     devices sync with it.
   - On: the devices around where the data lives, what went between them
     lately, adding a device, syncing now.
   - The change history: every version with its diff, undoing one, putting
     a file back as it was.
   A device this console can already drive (core/instances.js) joins in one
   step: the console asks the device keeping the data for a pairing code and
   hands it to the joining device. Any other device enters a pairing code,
   and then shows among the devices that connect to the one keeping the data.
   Classic script sharing the global scope. */

let assetsSync = null;          // /api/assets/status .sync
let assetsHistory = { versions: [], more: false, path: '', selected: '', loading: false, detail: null };
let syncSetup = null;           // the turn-on dialog: { hub, members, url, token, link, code, busy, error }
let syncDialog = null;          // the add-device dialog: { token, error }
let syncProgress = {};          // instance item id (or 'self') -> 'busy' | 'ok' | error text
let syncRecent = [];            // latest versions, where no transfers are known
let syncRendered = '';          // what the card last drew, to skip identical redraws
let syncModel = null;

const SYNC_LIVE_SECONDS = 180;
const SYNC_MAX_NODES = 6;

const ASSETS_BTN = 'px-3 py-1.5 rounded-lg border border-slate-200 dark:border-white/10 text-xs font-medium text-slate-600 dark:text-slate-300 cursor-pointer transition-colors hover:bg-slate-50 dark:hover:bg-white/5';
const ASSETS_KIND_ICONS = {
    edit: 'fa-pen', merge: 'fa-code-merge', revert: 'fa-rotate-left', restore: 'fa-clock-rotate-left', resolve: 'fa-check',
    dream: 'fa-moon', evolve: 'fa-seedling',
};

function _assetsPost(url, body) {
    return fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body || {}),
    }).then(r => r.json());
}

function _assetsAgo(ts) {
    if (!ts) return '';
    const mins = Math.floor((Date.now() / 1000 - ts) / 60);
    if (mins < 1) return t('assets_just_now');
    if (mins < 60) return t('assets_minutes_ago').replace('{n}', mins);
    if (mins < 60 * 24) return t('assets_hours_ago').replace('{n}', Math.floor(mins / 60));
    return _assetsTime(ts);
}

function _assetsTime(ts) {
    const d = new Date(ts * 1000);
    const pad = (n) => String(n).padStart(2, '0');
    const today = new Date();
    const time = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    if (d.toDateString() === today.toDateString()) return time;
    return `${d.getFullYear() === today.getFullYear() ? '' : d.getFullYear() + '-'}${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${time}`;
}

function _syncIcon(platform) {
    return (typeof DEVICE_ICONS !== 'undefined' && DEVICE_ICONS[platform]) || 'fas fa-desktop';
}

function _syncOn() {
    return !!(assetsSync && assetsSync.enabled && assetsSync.mode !== 'local');
}

// ---------------------------------------------------------------------------
// Loading
// ---------------------------------------------------------------------------

function loadAssetsSync() {
    return fetch('/api/assets/status').then(r => r.json()).then(data => {
        if (data.status === 'success') assetsSync = data.sync;
    }).catch(() => {}).finally(() => {
        renderSyncCard();
        const sync = assetsSync || {};
        if (sync.mode === 'git' || (sync.mode === 'kernel' && !sync.group)) _loadSyncRecent();
    });
}

function _loadSyncRecent() {
    fetch('/api/assets/log?limit=5').then(r => r.json()).then(data => {
        if (data.status !== 'success') return;
        syncRecent = data.versions || [];
        renderSyncCard();
    }).catch(() => {});
}

/** The console's saved devices changed or answered: redraw what lists them. */
function _syncInstancesChanged() {
    if (syncSetup) _renderSyncSetupLists();
    if (syncDialog) _renderSyncDialogList();
}

// ---------------------------------------------------------------------------
// The card
// ---------------------------------------------------------------------------

function renderSyncCard() {
    const sw = document.getElementById('sync-switch');
    const sub = document.getElementById('sync-sub');
    const actions = document.getElementById('sync-actions');
    const body = document.getElementById('sync-body');
    if (!sw || !sub || !actions || !body) return;
    const sync = assetsSync;
    sw.disabled = !sync || !sync.enabled || !!(syncSetup && syncSetup.busy);
    sw.checked = _syncOn();
    sub.classList.remove('text-amber-600', 'dark:text-amber-400');
    if (!sync || !sync.enabled || sync.mode === 'local') {
        sub.textContent = sync && !sync.enabled ? t('assets_unavailable') : t('sync_desc');
        actions.innerHTML = sync && sync.enabled
            ? `<button class="dev-icon-btn" onclick="openAssetsHistory()" data-tooltip="${escapeHtml(t('assets_history'))}" data-tip-float><i class="fas fa-clock-rotate-left"></i></button>`
            : '';
        body.innerHTML = '';
        syncRendered = '';
        syncModel = null;
        return;
    }
    const minute = Math.floor(Date.now() / 60000);
    const key = JSON.stringify([sync, syncRecent.map(v => v.id), minute]);
    if (key === syncRendered) return;
    syncRendered = key;
    syncModel = _syncBuildModel(sync);
    const error = _syncError(sync);
    sub.textContent = _syncSubText(sync, syncModel, error);
    if (error) sub.classList.add('text-amber-600', 'dark:text-amber-400');
    actions.innerHTML = `
        <button class="dev-icon-btn" onclick="assetsSyncNow()" ${sync.syncing ? 'disabled' : ''} data-tooltip="${escapeHtml(t('assets_sync_now'))}" data-tip-float>
            <i class="fas fa-arrows-rotate${sync.syncing ? ' fa-spin' : ''}"></i></button>
        <button class="sync-btn" onclick="openSyncAdd()"><i class="fas fa-plus"></i>${escapeHtml(t('sync_add'))}</button>`;
    const conflicts = sync.conflicts
        ? `<button onclick="toggleApprovalInbox(event)" class="sync-conflicts">
               <i class="fas fa-code-compare"></i><span class="flex-1">${escapeHtml(t('assets_conflicts').replace('{n}', sync.conflicts))}</span>
               <i class="fas fa-chevron-right text-[10px]"></i></button>`
        : '';
    body.innerHTML = `
        <div class="sync-main">
            <div id="sync-topo" class="sync-topo"></div>
            <div class="sync-feed">${_syncFeedHtml(syncModel)}</div>
        </div>
        ${conflicts}`;
    _drawSyncTopo();
}

function _syncSubText(sync, model, error) {
    const when = sync.syncing ? t('assets_syncing')
        : error || (sync.last_sync_at ? t('assets_synced_at').replace('{t}', _assetsAgo(sync.last_sync_at)) : t('assets_waiting'));
    if (sync.mode === 'hub') {
        return model.nodes.length
            ? t('sync_sub_hub').replace('{n}', model.nodes.length + 1)
            : t('sync_sub_hub_alone');
    }
    if (sync.mode === 'kernel') return `${t('sync_sub_member').replace('{name}', model.hubName)} · ${when}`;
    return `${t('sync_sub_git').replace('{name}', (sync.remote || {}).name || '')} · ${when}`;
}

function _syncError(sync) {
    if (!sync.reason) return '';
    const key = {
        auth: sync.mode === 'git' ? 'assets_err_git_auth' : 'assets_err_removed',
        not_found: sync.mode === 'git' ? 'assets_err_git_missing' : 'assets_err_upgrade',
        unreachable: 'assets_err_unreachable',
        busy: 'assets_err_unreachable',
    }[sync.reason] || 'assets_err_generic';
    return t(key);
}

function onSyncSwitch(el) {
    const on = el.checked;
    el.checked = !on;
    if (on) openSyncSetup();
    else confirmAssetsLeave();
}

// ---------------------------------------------------------------------------
// Turning sync on: which device keeps the data, and who syncs with it
// ---------------------------------------------------------------------------

/** Devices the console can drive that could join: not the one it drives, not one syncing here. */
function _syncCandidates() {
    const active = instanceActive();
    const taken = new Set();
    const sync = assetsSync || {};
    if (sync.self && sync.self.id) taken.add(sync.self.id);
    if (sync.remote && sync.remote.id) taken.add(sync.remote.id);
    const group = sync.mode === 'git' ? null : sync.group;
    if (group) {
        if (group.hub && group.hub.id) taken.add(group.hub.id);
        (group.devices || []).forEach(d => d.instance_id && taken.add(d.instance_id));
    }
    return instanceList().filter(item => item.token && (!active || item.id !== active.id)
        && !(item.instance_id && taken.has(item.instance_id)));
}

function _syncOffline(item) {
    return ['offline', 'other'].includes(instanceStatus[item.id]);
}

function openSyncSetup() {
    syncSetup = { hub: 'self', members: {}, url: '', token: '', link: '', code: '', busy: false, error: '' };
    syncDialog = null;
    syncProgress = {};
    _renderSyncSetup();
    _showSyncDialog(true);
    refreshInstanceStatus();
}

function _showSyncDialog(wide) {
    const box = document.getElementById('sync-dialog');
    box.classList.toggle('max-w-xl', wide);
    box.classList.toggle('max-w-md', !wide);
    document.getElementById('sync-dialog-overlay').classList.remove('hidden');
}

function _closeSyncDialogs() {
    syncSetup = null;
    syncDialog = null;
    syncProgress = {};
    document.getElementById('sync-dialog-overlay').classList.add('hidden');
}

function closeSyncDialog() {
    if (syncSetup && syncSetup.busy) return;
    const added = !!syncDialog;
    _closeSyncDialogs();
    if (added) loadAssetsSync();
}

function _renderSyncSetup() {
    const box = document.getElementById('sync-dialog');
    const s = syncSetup;
    if (!box || !s) return;
    box.innerHTML = `
        <div class="sync-dialog-head">
            <div class="min-w-0">
                <h3 class="sync-title">${escapeHtml(t('sync_setup_title'))}</h3>
                <p class="sync-sub">${escapeHtml(t('sync_setup_desc'))}</p>
            </div>
            <button class="dev-icon-btn" onclick="closeSyncDialog()"><i class="fas fa-xmark"></i></button>
        </div>
        <div class="sync-dialog-body">
            <div class="sync-label">${escapeHtml(t('sync_hub_label'))}</div>
            <div id="sync-setup-hubs"></div>
            <div id="sync-setup-extra">${_syncSetupExtra()}</div>
            <div id="sync-setup-members"></div>
        </div>
        <div class="sync-dialog-foot">
            <span id="sync-setup-error" class="sync-error">${escapeHtml(s.error)}</span>
            <button class="sync-btn" onclick="closeSyncDialog()" ${s.busy ? 'disabled' : ''}>${escapeHtml(t('channels_cancel'))}</button>
            <button class="sync-btn is-primary" onclick="startSync()" ${s.busy ? 'disabled' : ''}>
                ${s.busy ? '<i class="fas fa-spinner fa-spin"></i>' : ''}${escapeHtml(t('sync_turn_on'))}</button>
        </div>`;
    _renderSyncSetupLists();
}

function _renderSyncSetupLists() {
    const s = syncSetup;
    const hubs = document.getElementById('sync-setup-hubs');
    const members = document.getElementById('sync-setup-members');
    if (!s || !hubs || !members) return;
    const items = _syncCandidates();
    const self = (assetsSync && assetsSync.self) || {};
    const radio = (id, cell, disabled) => `
        <label class="sync-pick-row${s.hub === id ? ' is-on' : ''}${disabled ? ' is-disabled' : ''}">
            <input type="radio" name="sync-hub" ${s.hub === id ? 'checked' : ''} ${s.busy || disabled ? 'disabled' : ''} onchange="pickSyncHub('${id}')">
            ${cell}
            <span class="sync-pick-state">${_syncProgressHtml(id)}</span>
        </label>`;
    const selfCell = `<span class="dev-row-icon"><i class="${_syncIcon(self.platform)}"></i><span class="instance-dot is-online"></span></span>
        <span class="min-w-0 flex-1 flex items-center gap-2">
            <span class="text-sm font-medium text-slate-700 dark:text-slate-200 truncate">${escapeHtml(self.name || _devicesName())}</span>
            <span class="dev-chip is-primary">${escapeHtml(t('devices_this_device'))}</span>
        </span>`;
    const gitCell = `<span class="dev-row-icon"><i class="fab fa-git-alt"></i></span>
        <span class="min-w-0 flex-1">
            <span class="block text-sm font-medium text-slate-700 dark:text-slate-200">${escapeHtml(t('sync_git'))}</span>
            <span class="block text-xs text-slate-400 dark:text-slate-500">${escapeHtml(t('sync_git_desc'))}</span>
        </span>`;
    hubs.innerHTML = `<div class="sync-pick">
            ${radio('self', selfCell)}
            ${items.map(item => radio(item.id, _syncItemCell(item), _syncOffline(item))).join('')}
            ${radio('git', gitCell)}
        </div>
        ${s.hub === 'code' ? '' : `<button type="button" class="sync-link" onclick="pickSyncHub('code')" ${s.busy ? 'disabled' : ''}>
            <i class="fas fa-key"></i>${escapeHtml(t('sync_use_code'))}</button>`}`;

    const optional = s.hub === 'code' ? [] : items.filter(item => item.id !== s.hub);
    if (s.hub === 'code' || (s.hub === 'self' && !optional.length)) {
        members.innerHTML = '';
        return;
    }
    const check = (id, cell, locked) => `
        <label class="sync-pick-row${locked ? ' is-disabled' : ''}">
            <input type="checkbox" ${locked || s.members[id] ? 'checked' : ''} ${s.busy || locked ? 'disabled' : ''}
                   onchange="pickSyncMember('${id}', this.checked)">
            ${cell}
            <span class="sync-pick-state">${_syncProgressHtml(id)}</span>
        </label>`;
    const rows = (s.hub === 'self' ? '' : check('self', selfCell, true))
        + optional.map(item => check(item.id, _syncItemCell(item), false)).join('');
    members.innerHTML = `<div class="sync-label">${escapeHtml(t('sync_members_label'))}</div><div class="sync-pick">${rows}</div>`;
}

/** Fields for keeping the data in git, or joining a device by pairing code. */
function _syncSetupExtra() {
    const s = syncSetup;
    if (s.hub === 'git') {
        return `<div class="sync-fields">
            ${_syncField('sync-git-url', t('assets_git_url'), s.url, 'https://github.com/you/cow-memory.git', 'syncSetup.url=this.value')}
            ${_syncField('sync-git-token', t('assets_git_token'), s.token, '', 'syncSetup.token=this.value', 'password', t('sync_git_token_hint'))}
        </div>`;
    }
    if (s.hub === 'code') {
        const link = s.link.trim().startsWith('cowagent://');
        return `<div class="sync-fields">
            ${_syncField('sync-join-link', t('assets_join_addr'), s.link, 'http://192.168.1.10:9899', 'onSyncLinkInput(this.value)')}
            <div id="sync-join-code-row" class="${link ? 'hidden' : ''}">
                ${_syncField('sync-join-code', t('devices_code'), s.code, 'XXXX-XXXX', 'syncSetup.code=this.value', 'text', t('sync_code_where'), 'font-mono tracking-widest')}
            </div>
        </div>`;
    }
    return '';
}

function _syncField(id, label, value, placeholder, onInput, type, hint, extra) {
    const busy = syncSetup && syncSetup.busy;
    return `<label class="sync-field" for="${id}">
            <span class="sync-field-label">${escapeHtml(label)}</span>
            <input id="${id}" type="${type || 'text'}" value="${escapeHtml(value || '')}" placeholder="${escapeHtml(placeholder || '')}"
                   autocomplete="off" spellcheck="false" oninput="${onInput}" ${busy ? 'disabled' : ''}
                   class="sync-input ${extra || ''}">
            ${hint ? `<span class="sync-field-hint">${escapeHtml(hint)}</span>` : ''}
        </label>`;
}

/** A saved device as a row cell: icon with its reachability, name, address. */
function _syncItemCell(item) {
    const status = instanceStatus[item.id] || 'checking';
    return `<span class="dev-row-icon"><i class="fas fa-server"></i><span class="instance-dot is-${status === 'other' ? 'offline' : status}"></span></span>
        <span class="min-w-0 flex-1">
            <span class="block text-sm font-medium text-slate-700 dark:text-slate-200 truncate">${escapeHtml(item.name || _instanceHost(item.url))}</span>
            <span class="block text-xs text-slate-400 dark:text-slate-500 truncate">${escapeHtml(_instanceHost(item.url))}</span>
        </span>`;
}

function _syncProgressHtml(id) {
    const state = syncProgress[id];
    if (!state) return '';
    if (state === 'busy') return '<i class="fas fa-spinner fa-spin text-xs text-slate-400"></i>';
    if (state === 'ok') return '<i class="fas fa-check text-xs text-primary-500"></i>';
    return `<span class="sync-row-error" title="${escapeHtml(state)}">${escapeHtml(state)}</span>`;
}

function pickSyncHub(id) {
    const s = syncSetup;
    if (!s || s.busy) return;
    const fieldsChange = s.hub !== id && [s.hub, id].some(h => h === 'git' || h === 'code');
    s.hub = id;
    delete s.members[id];
    if (fieldsChange) {
        document.getElementById('sync-setup-extra').innerHTML = _syncSetupExtra();
        const focus = id === 'git' ? 'sync-git-url' : id === 'code' ? 'sync-join-link' : '';
        if (focus) setTimeout(() => document.getElementById(focus)?.focus(), 30);
    }
    _syncSetupError('');
    _renderSyncSetupLists();
}

function pickSyncMember(id, on) {
    if (syncSetup) syncSetup.members[id] = on;
}

function onSyncLinkInput(value) {
    syncSetup.link = value;
    document.getElementById('sync-join-code-row')?.classList.toggle('hidden', value.trim().startsWith('cowagent://'));
}

function _syncSetupError(message) {
    if (syncSetup) syncSetup.error = message;
    const el = document.getElementById('sync-setup-error');
    if (el) el.textContent = message;
}

async function startSync() {
    const s = syncSetup;
    if (!s || s.busy) return;
    const items = _syncCandidates();
    const hub = items.find(item => item.id === s.hub) || null;
    const members = items.filter(item => item.id !== s.hub && s.members[item.id]);
    const link = s.link.trim();
    if (s.hub === 'git' && !s.url.trim()) return _syncSetupError(t('assets_err_fill'));
    if (s.hub === 'code' && (!link || (!link.startsWith('cowagent://') && !s.code.trim()))) return _syncSetupError(t('assets_err_fill'));
    if (!['self', 'git', 'code'].includes(s.hub) && !hub) return _syncSetupError(t('sync_pick_required'));

    s.busy = true;
    s.error = '';
    syncProgress = {};
    _renderSyncSetup();
    renderSyncCard();
    const self = { id: 'self', name: _devicesName() };
    const failed = [];
    try {
        if (s.hub === 'self') {
            await _syncCall(null, { action: 'host' });
            for (const item of members) {
                if (!await _syncAddOne(item, null)) failed.push(item.name);
            }
        } else if (s.hub === 'code') {
            await _syncCall(null, { action: 'join', link, code: s.code.trim() });
        } else if (s.hub === 'git') {
            const body = { action: 'git', url: s.url.trim(), token: s.token.trim() };
            await _syncCall(null, body);
            for (const item of members) {
                if (!await _syncTrack(item, () => _syncCall(item, body))) failed.push(item.name);
            }
        } else {
            await _syncTrack(hub, () => _syncCall(hub, { action: 'host' }), true);
            await _syncTrack(self, async () => {
                const invite = await _syncInvite(hub);
                await _syncCall(null, { action: 'join', link: invite.link });
            }, true);
            for (const item of members) {
                if (!await _syncAddOne(item, hub)) failed.push(item.name);
            }
        }
    } catch (err) {
        s.busy = false;
        s.error = err.message || t('assets_err_generic');
        _renderSyncSetup();
        renderSyncCard();
        return;
    }
    _closeSyncDialogs();
    _shareToast(failed.length ? t('sync_some_failed').replace('{names}', failed.join('、')) : t('assets_joined'));
    await loadAssetsSync();
    if (typeof _loadDevices === 'function') _loadDevices();
    setTimeout(loadAssetsSync, 5000);
}

// ---------------------------------------------------------------------------
// Talking to devices
// ---------------------------------------------------------------------------

/** POST /api/assets/sync on this device (item null) or on a saved device. */
async function _syncCall(item, body) {
    const data = await _syncRequest(item, '/api/assets/sync', body, 30000);
    if (data.status !== 'success') throw new Error(_syncFailure(data, item));
    return data;
}

/** A pairing code from the device keeping the data: this one (item null) or a saved one. */
async function _syncInvite(item) {
    const base = item ? item.url : (_isLoopback(_devicesHost()) ? '' : instanceOrigin());
    const data = await _syncRequest(item, '/api/pairing', { base_url: base }, 10000);
    if (data.status !== 'success') {
        throw new Error(data.reason === 'local_only'
            ? t('sync_err_local_only').replace('{name}', item ? item.name : _devicesName())
            : (data.message || t('devices_pair_failed')));
    }
    return data;
}

async function _syncRequest(item, path, body, timeout) {
    const name = item ? (item.name || _instanceHost(item.url)) : _devicesName();
    let res;
    try {
        res = item
            ? await _instanceFetch(`${item.url}${path}`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${item.token}` },
                body: JSON.stringify(body),
            }, timeout)
            : await fetch(path, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
    } catch (_) {
        throw new Error(t('sync_err_unreachable').replace('{name}', name));
    }
    if (res.status === 404) throw new Error(t('sync_err_old').replace('{name}', name));
    try {
        return await res.json();
    } catch (_) {
        throw new Error(t('assets_err_generic'));
    }
}

function _syncFailure(data, item) {
    if (item && data.reason === 'already_syncing') return t('sync_err_busy').replace('{name}', item.name);
    const key = {
        invalid: 'assets_err_fill', invalid_code: 'devices_err_code_invalid', locked: 'assets_err_locked',
        unreachable: 'assets_err_join_unreachable', self: 'devices_err_self', is_hub: 'assets_err_is_hub',
        is_client: 'assets_err_is_client', already_syncing: 'assets_err_already',
        sync_unavailable: 'assets_err_upgrade', auth: 'assets_err_git_auth', not_found: 'assets_err_git_missing',
    }[data.reason];
    return key ? t(key) : (data.message || t('assets_err_generic'));
}

/** Join a saved device to the data on `hub` (null: this device). */
function _syncAddOne(item, hub) {
    return _syncTrack(item, async () => {
        const invite = await _syncInvite(hub);
        await _syncCall(item, { action: 'join', link: invite.link });
    });
}

/** Run one device's step, showing its progress on its row; `strict` lets a failure stop the whole run. */
async function _syncTrack(item, run, strict) {
    syncProgress[item.id] = 'busy';
    _syncInstancesChanged();
    try {
        await run();
        syncProgress[item.id] = 'ok';
        return true;
    } catch (err) {
        syncProgress[item.id] = err.message || t('assets_err_generic');
        if (strict) throw err;
        return false;
    } finally {
        _syncInstancesChanged();
    }
}

// ---------------------------------------------------------------------------
// Who sits where in the picture, whichever way the data is kept
// ---------------------------------------------------------------------------

function _syncBuildModel(sync) {
    const now = Date.now() / 1000;
    const self = sync.self || {};
    const thisDevice = t('devices_this_device');
    const selfNode = (sub) => ({ icon: _syncIcon(self.platform), name: self.name || _devicesName(), self: true, online: true, sub });
    if (sync.mode === 'hub') {
        const group = sync.group || { devices: [], events: [] };
        const name = self.name || _devicesName();
        return {
            center: { icon: _syncIcon(self.platform), name, sub: t('sync_main_device'), self: true },
            nodes: (group.devices || []).map(d => _syncMemberNode(d, now, false)),
            events: group.events || [], hubName: instanceActive() ? name : thisDevice, selfId: self.id, canAdd: true,
        };
    }
    if (sync.mode === 'kernel') {
        const group = sync.group;
        const remote = sync.remote || {};
        const hub = (group && group.hub) || {};
        const hubName = hub.name || remote.name || _instanceHost(remote.url);
        const nodes = group ? (group.devices || []).map(d => _syncMemberNode(d, now, d.instance_id === self.id)) : [];
        if (!nodes.some(n => n.self)) nodes.unshift(selfNode(`${thisDevice} · ${_assetsAgo(sync.last_sync_at) || '—'}`));
        nodes.sort((a, b) => (b.self ? 1 : 0) - (a.self ? 1 : 0));
        return {
            center: { icon: _syncIcon(hub.platform), name: hubName, sub: t('sync_main_device'), off: !!sync.reason },
            nodes, events: group ? group.events || [] : null, hubName, selfId: self.id,
        };
    }
    const url = (sync.remote || {}).url || '';
    const authors = (sync.authors || []).filter(a => a.id);
    const dreamer = authors.reduce((best, a) => (a.dream_at || 0) > (best ? best.dream_at || 0 : 0) ? a : best, null);
    const nodes = authors.map(a => {
        const mine = a.id === self.id;
        return {
            icon: mine ? _syncIcon(self.platform) : 'fas fa-desktop', name: mine ? (self.name || a.name) : a.name,
            self: mine, online: true, moon: !!dreamer && dreamer.id === a.id,
            sub: mine ? `${thisDevice} · ${_assetsAgo(a.last_at)}` : _assetsAgo(a.last_at),
            live: now - (a.last_at || 0) < SYNC_LIVE_SECONDS, dir: 'up', count: 0,
        };
    });
    if (!nodes.some(n => n.self)) nodes.unshift(selfNode(thisDevice));
    nodes.sort((a, b) => (b.self ? 1 : 0) - (a.self ? 1 : 0));
    const icon = /github\./i.test(url) ? 'fab fa-github' : /gitlab\./i.test(url) ? 'fab fa-gitlab' : 'fab fa-git-alt';
    return {
        center: { icon, name: (sync.remote || {}).name || 'Git', sub: t('sync_git'), off: !!sync.reason },
        nodes, events: null, git: true,
    };
}

function _syncMemberNode(d, now, self) {
    const up = d.up_at || 0;
    const down = d.down_at || 0;
    const towards = up >= down;
    const seen = Math.max(d.last_seen_at || 0, up, down);
    return {
        icon: _syncIcon(d.platform), name: d.name, self, online: !!d.online || self,
        sub: self ? `${t('devices_this_device')} · ${_assetsAgo(seen) || '—'}` : (_assetsAgo(seen) || t('assets_waiting')),
        live: now - Math.max(up, down) < SYNC_LIVE_SECONDS,
        dir: towards ? 'up' : 'down', count: towards ? d.up_files : d.down_files,
    };
}

// ---------------------------------------------------------------------------
// The picture: where the data lives on top, the devices below
// ---------------------------------------------------------------------------

function _drawSyncTopo() {
    const el = document.getElementById('sync-topo');
    const model = syncModel;
    if (!el || !model) return;
    const width = Math.max(el.clientWidth, 280);
    const shown = model.nodes.slice(0, SYNC_MAX_NODES);
    const more = model.nodes.length - shown.length;
    const slots = shown.map(n => ({ ...n }));
    if (more > 0) slots.push({ more });
    if (model.canAdd && !model.nodes.length) slots.push({ add: true });

    const hubX = width / 2;
    const hubY = 38;
    const rowY = 226;
    const top = hubY + 88;
    const bottom = rowY - 38;
    const gap = Math.min(132, (width - 40) / Math.max(slots.length, 1));
    const startX = hubX - (gap * (slots.length - 1)) / 2;
    slots.forEach((slot, i) => { slot.x = startX + i * gap; });

    const edges = slots.map(slot => {
        if (slot.more) return '';
        const mid = (top + bottom) / 2;
        const d = `M ${hubX} ${top} C ${hubX} ${mid}, ${slot.x} ${mid}, ${slot.x} ${bottom}`;
        if (slot.add) return `<path d="${d}" class="sync-topo-edge is-off"/>`;
        const back = `M ${slot.x} ${bottom} C ${slot.x} ${mid}, ${hubX} ${mid}, ${hubX} ${top}`;
        const cls = slot.live ? 'is-live' : (slot.online ? '' : 'is-off');
        const flow = slot.live
            ? [0, 1, 2].map(k => `<circle r="2.5" class="sync-topo-dot"><animateMotion dur="2.4s" repeatCount="indefinite" begin="-${k * 0.8}s" path="${slot.dir === 'up' ? back : d}"/></circle>`).join('')
            : '';
        return `<path d="${d}" class="sync-topo-edge ${cls}"/>${flow}`;
    }).join('');

    const tags = slots.map(slot => {
        if (!slot.live || !slot.count) return '';
        const x = (hubX + slot.x) / 2;
        const y = (top + bottom) / 2;
        return `<div class="sync-topo-tag" style="left:${x}px;top:${y}px"><i class="fas fa-arrow-${slot.dir === 'up' ? 'up' : 'down'}"></i>${escapeHtml(t('sync_edge_files').replace('{n}', slot.count))}</div>`;
    }).join('');

    const center = model.center;
    const hubHtml = `
        <div class="sync-topo-node is-hub${center.off ? ' is-off' : ''}" style="left:${hubX}px;top:${hubY}px">
            <div class="sync-topo-disc"><i class="${center.icon}"></i></div>
            <div class="sync-topo-name">${escapeHtml(center.name || '')}</div>
            <div class="sync-topo-sub">${escapeHtml(center.sub || '')}</div>
        </div>`;
    const nodesHtml = slots.map(slot => {
        if (slot.more) {
            return `<div class="sync-topo-node is-more" style="left:${slot.x}px;top:${rowY}px">
                <div class="sync-topo-disc">+${slot.more}</div></div>`;
        }
        if (slot.add) {
            return `<button class="sync-topo-node is-add" style="left:${slot.x}px;top:${rowY}px" onclick="openSyncAdd()">
                <div class="sync-topo-disc"><i class="fas fa-plus"></i></div>
                <div class="sync-topo-name">${escapeHtml(t('sync_add'))}</div></button>`;
        }
        const cls = `${slot.self ? ' is-self' : ''}${slot.online ? '' : ' is-off'}${slot.live ? ' is-live' : ''}`;
        return `<div class="sync-topo-node${cls}" style="left:${slot.x}px;top:${rowY}px">
                <div class="sync-topo-disc"><i class="${slot.icon}"></i>
                    ${slot.moon ? `<span class="sync-topo-moon" title="${escapeHtml(t('sync_consolidate'))}"><i class="fas fa-moon"></i></span>` : ''}</div>
                <div class="sync-topo-name">${escapeHtml(slot.name || '')}</div>
                <div class="sync-topo-sub">${escapeHtml(slot.sub || '')}</div>
            </div>`;
    }).join('');
    el.innerHTML = `<svg class="sync-topo-svg" width="${width}" height="280">${edges}</svg>${tags}${hubHtml}${nodesHtml}`;
}

window.addEventListener('resize', () => {
    if (syncModel && _syncOn()) _drawSyncTopo();
});

// ---------------------------------------------------------------------------
// What went where lately
// ---------------------------------------------------------------------------

function _syncFeedHtml(model) {
    const head = `<div class="sync-feed-head"><span>${escapeHtml(t('sync_feed'))}</span>
        <button class="sync-link" onclick="openAssetsHistory()">${escapeHtml(t('assets_history'))}<i class="fas fa-chevron-right"></i></button></div>`;
    if (!model.events) return head + _syncVersionsHtml(syncRecent);
    const events = model.events.slice(0, 5);
    if (!events.length) return `${head}<div class="sync-feed-empty">${escapeHtml(t('sync_feed_empty'))}</div>`;
    return head + events.map(e => {
        const who = e.instance_id && e.instance_id === model.selfId ? t('devices_this_device') : e.name;
        const [from, to] = e.dir === 'up' ? [who, model.hubName] : [model.hubName, who];
        const first = String((e.files || [])[0] || '').split('/').pop();
        const what = e.count > 1
            ? t('sync_files_more').replace('{name}', first).replace('{n}', e.count).replace('{m}', e.count - 1)
            : first;
        return `<div class="sync-event">
                <span class="sync-event-icon"><i class="fas fa-arrow-${e.dir === 'up' ? 'up' : 'down'}"></i></span>
                <div class="min-w-0 flex-1">
                    <div class="sync-event-route"><span class="truncate">${escapeHtml(from)}</span><i class="fas fa-arrow-right"></i><span class="truncate">${escapeHtml(to)}</span></div>
                    <div class="sync-event-what" title="${escapeHtml((e.files || []).join('\n'))}">${escapeHtml(what)}</div>
                </div>
                <span class="sync-event-time">${escapeHtml(_assetsAgo(e.at))}</span>
            </div>`;
    }).join('');
}

function _syncVersionsHtml(versions) {
    if (!versions.length) return `<div class="sync-feed-empty">${escapeHtml(t('assets_history_empty'))}</div>`;
    return versions.slice(0, 5).map(v => `
        <button class="sync-event is-version" onclick="openAssetsHistory()">
            <span class="sync-event-icon"><i class="fas ${_assetsIcon(v)}"></i></span>
            <div class="min-w-0 flex-1 text-left">
                <div class="sync-event-route"><span class="truncate">${escapeHtml(_assetsTitle(v))}</span></div>
                <div class="sync-event-what">${escapeHtml(v.device_name || '')}</div>
            </div>
            <span class="sync-event-time">${escapeHtml(_assetsAgo(v.time))}</span>
        </button>`).join('');
}

// ---------------------------------------------------------------------------
// Syncing now, turning sync off
// ---------------------------------------------------------------------------

function _syncApply(data) {
    if (data && data.status === 'success') assetsSync = data.sync;
}

function assetsSyncNow() {
    if (assetsSync) assetsSync.syncing = true;
    renderSyncCard();
    _assetsPost('/api/assets/sync', { action: 'now' }).then(_syncApply).catch(() => {})
        .finally(() => { renderSyncCard(); if (assetsSync && assetsSync.mode === 'git') _loadSyncRecent(); });
}

function confirmAssetsLeave() {
    const hub = assetsSync && assetsSync.mode === 'hub';
    showConfirmDialog({
        title: t('assets_leave'),
        message: t(hub ? 'sync_leave_hub_confirm' : 'assets_leave_confirm'),
        okText: t('assets_leave'),
        tone: 'danger',
        onConfirm: () => _assetsPost('/api/assets/sync', { action: 'leave' }).then(data => {
            _syncApply(data);
            renderSyncCard();
            if (typeof _loadDevices === 'function') _loadDevices();
        }).catch(() => {}),
    });
}

// ---------------------------------------------------------------------------
// Adding a device
// ---------------------------------------------------------------------------

/** Who hands out pairing codes: this device, the main device if the console drives it, or nobody (git). */
function _syncInviter() {
    const sync = assetsSync || {};
    if (sync.mode === 'hub') return { ok: true, item: null };
    if (sync.mode === 'kernel') {
        const id = (sync.remote || {}).id;
        const item = id ? instanceList().find(i => i.token && i.instance_id === id) : null;
        return { ok: !!item, item };
    }
    return { ok: false, item: null, git: true };
}

function openSyncAdd() {
    syncDialog = { token: '', error: '' };
    syncSetup = null;
    syncProgress = {};
    _renderSyncDialog();
    _showSyncDialog(false);
    refreshInstanceStatus();
}

function _renderSyncDialog() {
    const box = document.getElementById('sync-dialog');
    if (!box || !syncDialog) return;
    const sync = assetsSync || {};
    const inviter = _syncInviter();
    let body;
    if (sync.mode === 'kernel' && !inviter.ok) {
        body = `<p class="sync-sub mt-4">${escapeHtml(t('sync_add_on_hub').replace('{name}', (syncModel && syncModel.hubName) || ''))}</p>`;
    } else {
        const token = inviter.git
            ? `<div class="sync-fields">
                   ${_syncField('sync-add-token', t('assets_git_token'), syncDialog.token, '', 'syncDialog.token=this.value', 'password', t('sync_add_git_hint'))}
               </div>`
            : '';
        // Only the main device itself can let a new device in by pairing code.
        const incoming = sync.mode === 'hub'
            ? `<div class="sync-label">${escapeHtml(t('devices_in_title'))}</div>
               <div class="sync-pick"><div class="sync-pick-row is-static">
                   <span class="dev-row-icon"><i class="fas fa-qrcode"></i></span>
                   <span class="min-w-0 flex-1 text-xs text-slate-500 dark:text-slate-400">${escapeHtml(t('sync_add_incoming'))}</span>
                   <span class="sync-pick-state"><button class="sync-btn is-small" onclick="syncLetConnect()">${escapeHtml(t('devices_let_connect'))}</button></span>
               </div></div>`
            : '';
        body = `${token}
            <div class="sync-label">${escapeHtml(t('devices_out_title'))}</div>
            <div id="sync-dialog-list"></div>
            <button class="sync-link" onclick="syncConnectNew()"><i class="fas fa-plus"></i>${escapeHtml(t('devices_connect_other'))}</button>
            ${incoming}`;
    }
    box.innerHTML = `
        <div class="sync-dialog-head">
            <h3 class="sync-title">${escapeHtml(t('sync_add'))}</h3>
            <button class="dev-icon-btn" onclick="closeSyncDialog()"><i class="fas fa-xmark"></i></button>
        </div>
        <div class="sync-dialog-body">
            ${body}
            <div id="sync-dialog-error" class="sync-error mt-3">${escapeHtml(syncDialog.error)}</div>
        </div>`;
    _renderSyncDialogList();
}

function _renderSyncDialogList() {
    const el = document.getElementById('sync-dialog-list');
    if (!el || !syncDialog) return;
    const shown = new Set(_syncCandidates().map(item => item.id));
    const items = instanceList().filter(item => shown.has(item.id) || syncProgress[item.id]);
    if (!items.length) {
        el.innerHTML = `<div class="sync-pick"><div class="sync-pick-row is-static text-xs text-slate-400 dark:text-slate-500">${escapeHtml(t('sync_add_none'))}</div></div>`;
        return;
    }
    el.innerHTML = `<div class="sync-pick">${items.map(item => {
        const action = syncProgress[item.id]
            ? _syncProgressHtml(item.id)
            : `<button class="sync-btn is-small" onclick="addSyncDevice('${item.id}')" ${_syncOffline(item) ? 'disabled' : ''}>${escapeHtml(t('sync_join'))}</button>`;
        return `<div class="sync-pick-row is-static">${_syncItemCell(item)}<span class="sync-pick-state">${action}</span></div>`;
    }).join('')}</div>`;
}

/** Connect to one more device, then come back here to add it. */
function syncConnectNew() {
    document.getElementById('sync-dialog-overlay').classList.add('hidden');
    openInstanceAdd({
        onClose: () => {
            if (!syncDialog) return;
            document.getElementById('sync-dialog-overlay').classList.remove('hidden');
            _renderSyncDialogList();
        },
    });
}

/** Let a new device in with this device's pairing code; it then turns sync on and enters the code. */
function syncLetConnect() {
    _closeSyncDialogs();
    if (!devicePairing) startDevicePairing();
    setTimeout(() => document.getElementById('devices-in-title')?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 100);
}

async function addSyncDevice(id) {
    const item = instanceList().find(i => i.id === id);
    const sync = assetsSync || {};
    if (!item || !syncDialog) return;
    syncDialog.error = '';
    document.getElementById('sync-dialog-error').textContent = '';
    if (sync.mode === 'git') {
        const body = { action: 'git', url: (sync.remote || {}).url || '', token: syncDialog.token.trim() };
        await _syncTrack(item, () => _syncCall(item, body));
    } else {
        await _syncAddOne(item, _syncInviter().item);
    }
    if (typeof _loadDevices === 'function') _loadDevices();
    setTimeout(loadAssetsSync, 4000);
}

// ---------------------------------------------------------------------------
// History
// ---------------------------------------------------------------------------

function openAssetsHistory(path) {
    assetsHistory = { versions: [], more: false, path: path || '', selected: '', loading: false, detail: null };
    document.getElementById('assets-history-overlay').classList.remove('hidden');
    document.getElementById('assets-history-detail').innerHTML = '';
    _renderAssetsFilter();
    _loadAssetsHistory();
}

function closeAssetsHistory() {
    document.getElementById('assets-history-overlay').classList.add('hidden');
}

function filterAssetsHistory(path) {
    assetsHistory.path = path || '';
    assetsHistory.versions = [];
    assetsHistory.selected = '';
    _renderAssetsFilter();
    _loadAssetsHistory();
}

function _renderAssetsFilter() {
    const el = document.getElementById('assets-history-filter');
    if (!assetsHistory.path) {
        el.classList.add('hidden');
        el.innerHTML = '';
        return;
    }
    el.className = 'dev-chip is-primary';
    el.innerHTML = `<i class="far fa-file-lines text-[10px]"></i><span class="font-mono">${escapeHtml(assetsHistory.path)}</span>
        <button onclick="filterAssetsHistory('')" class="ml-1 cursor-pointer"><i class="fas fa-xmark text-[10px]"></i></button>`;
}

function _loadAssetsHistory() {
    if (assetsHistory.loading) return;
    assetsHistory.loading = true;
    const offset = assetsHistory.versions.length;
    const query = new URLSearchParams({ limit: '40', offset: String(offset) });
    if (assetsHistory.path) query.set('path', assetsHistory.path);
    const list = document.getElementById('assets-history-list');
    if (!offset) list.innerHTML = `<div class="py-10 text-center text-slate-400"><i class="fas fa-spinner fa-spin"></i></div>`;
    fetch(`/api/assets/log?${query}`).then(r => r.json()).then(data => {
        if (data.status !== 'success') throw new Error(data.message || '');
        assetsHistory.versions = assetsHistory.versions.concat(data.versions || []);
        assetsHistory.more = !!data.more;
        _renderAssetsList();
        if (!assetsHistory.selected && assetsHistory.versions.length) selectAssetsVersion(assetsHistory.versions[0].id);
        if (!assetsHistory.versions.length) {
            document.getElementById('assets-history-detail').innerHTML =
                `<div class="h-full flex items-center justify-center text-sm text-slate-400 dark:text-slate-500">${escapeHtml(t('assets_history_empty'))}</div>`;
        }
    }).catch(() => {
        list.innerHTML = `<div class="py-10 text-center text-sm text-slate-400">${escapeHtml(t('assets_history_failed'))}</div>`;
    }).finally(() => { assetsHistory.loading = false; });
}

/** A device's first version: everything it had when its history began. */
function _assetsIsFirst(v) {
    return !(v.parents || []).length;
}

function _assetsIcon(v) {
    return _assetsIsFirst(v) ? 'fa-flag' : (ASSETS_KIND_ICONS[v.kind] || 'fa-pen');
}

function _assetsTitle(v) {
    const files = v.files || [];
    if (_assetsIsFirst(v)) return t('assets_kind_first').replace('{n}', files.length);
    if (v.kind === 'merge') {
        if (!files.length) return t('assets_kind_merge');
        return v.merged_from
            ? t('assets_kind_merge_from').replace('{name}', v.merged_from).replace('{n}', files.length)
            : t('assets_kind_merge_n').replace('{n}', files.length);
    }
    const name = files.length ? files[0].path.split('/').pop() : '';
    const label = t(`assets_kind_${v.kind}`) || t('assets_kind_edit');
    if (!files.length) return label;
    return files.length > 1
        ? t('assets_title_many').replace('{kind}', label).replace('{name}', name).replace('{n}', files.length)
        : `${label} ${name}`;
}

// ---------------------------------------------------------------------------
// The devices' lines beside the list, as git draws branches: each device
// writes down its own line, a sync joins two lines, and from there on they
// are one.
// ---------------------------------------------------------------------------

const ASSETS_LANE = 12;
const ASSETS_NODE_Y = 17;
const ASSETS_COLORS = 6;

/** Where each version sits among the lines, or null where there is only one
    line (a single device, or a list narrowed to one file). */
function _assetsGraph(versions) {
    if (assetsHistory.path || !versions.some(v => (v.parents || []).length > 1)) return null;
    const byId = Object.fromEntries(versions.map(v => [v.id, v]));
    const colors = {};
    const devices = [];
    const colorOf = (id, name) => {
        if (!(id in colors)) {
            colors[id] = devices.length % ASSETS_COLORS;
            devices.push({ name, color: colors[id] });
        }
        return colors[id];
    };
    const self = (assetsSync && assetsSync.self) || {};
    if (self.id && versions.some(v => v.device_id === self.id)) colorOf(self.id, self.name);
    const free = lanes => { const i = lanes.indexOf(null); return i < 0 ? lanes.length : i; };
    const lanes = [];
    let span = 1;
    const rows = versions.map(v => {
        const above = lanes.slice();
        const color = colorOf(v.device_id, v.device_name);
        let col = lanes.findIndex(l => l && l.sha === v.id);
        if (col < 0) col = free(lanes);
        // Lines from above: each either ends at this version or runs past it.
        const through = [];
        const into = [];
        above.forEach((l, i) => { if (l) (l.sha === v.id ? into : through).push([i, l.color]); });
        lanes.forEach((l, i) => { if (l && l.sha === v.id) lanes[i] = null; });
        const parents = v.parents || [];
        lanes[col] = parents.length ? { sha: parents[0], color } : null;
        const joins = parents.slice(1).map(p => {
            let j = lanes.findIndex(l => l && l.sha === p);
            if (j < 0) {
                j = free(lanes);
                const from = byId[p];
                lanes[j] = { sha: p, color: from ? colorOf(from.device_id, from.device_name) : color };
            }
            return [j, lanes[j].color];
        });
        while (lanes.length && !lanes[lanes.length - 1]) lanes.pop();
        span = Math.max(span, above.length, lanes.length, col + 1);
        return { col, color, through, into, joins, down: parents.length > 0, merge: parents.length > 1,
                 after: lanes.slice() };
    });
    return { rows, devices, width: 8 + span * ASSETS_LANE };
}

function _assetsGraphCell(graph, row, between) {
    const x = i => 8 + i * ASSETS_LANE;
    const y = ASSETS_NODE_Y;
    const line = (x1, y1, x2, y2, c) => `<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" class="is-c${c}"/>`;
    let body = '';
    if (!row) {
        body = (between || []).map((l, i) => l ? line(x(i), 0, x(i), '100%', l.color) : '').join('');
    } else {
        body += row.through.map(([i, c]) => line(x(i), 0, x(i), '100%', c)).join('');
        body += row.into.map(([i, c]) => line(x(i), 0, x(row.col), y, c)).join('');
        if (row.down) body += line(x(row.col), y, x(row.col), '100%', row.color);
        body += row.joins.map(([j, c]) => line(x(row.col), y, x(j), '100%', c)).join('');
        body += `<circle cx="${x(row.col)}" cy="${y}" r="${row.merge ? 4 : 3.5}" class="assets-graph-node is-c${row.color}${row.merge ? ' is-merge' : ''}"/>`;
    }
    return `<svg class="assets-graph" width="${graph.width}" height="100%">${body}</svg>`;
}

function _assetsLegend(graph) {
    return `<div class="assets-graph-legend">${graph.devices.map(d =>
        `<span><i class="is-c${d.color}"></i>${escapeHtml(d.name || '')}</span>`).join('')}</div>`;
}

function _renderAssetsList() {
    const list = document.getElementById('assets-history-list');
    const graph = _assetsGraph(assetsHistory.versions);
    const pad = graph ? ` style="padding-left:${graph.width + 4}px"` : '';
    let lastDay = '';
    const items = assetsHistory.versions.map((v, n) => {
        const day = new Date(v.time * 1000).toLocaleDateString();
        const row = graph && graph.rows[n];
        const between = graph && n ? graph.rows[n - 1].after : [];
        const head = day !== lastDay
            ? `<div class="assets-day"${pad}>${graph ? _assetsGraphCell(graph, null, between) : ''}${escapeHtml(day)}</div>` : '';
        lastDay = day;
        const conflict = (v.conflicts || []).length
            ? `<span class="dev-chip is-warn">${escapeHtml(t('assets_conflict_chip'))}</span>` : '';
        return `${head}
            <button class="assets-item ${v.id === assetsHistory.selected ? 'is-active' : ''}"${pad} onclick="selectAssetsVersion('${v.id}')">
                ${row ? _assetsGraphCell(graph, row) : ''}
                <i class="fas ${_assetsIcon(v)} assets-item-icon is-${escapeHtml(v.kind)}"></i>
                <div class="min-w-0 flex-1">
                    <div class="assets-item-title"><span class="truncate">${escapeHtml(_assetsTitle(v))}</span>${conflict}</div>
                    <div class="assets-item-meta">${escapeHtml(v.device_name)} · ${escapeHtml(_assetsTime(v.time))}</div>
                </div>
            </button>`;
    }).join('');
    const more = assetsHistory.more
        ? `<button class="w-full py-3 text-xs text-primary-500 hover:underline cursor-pointer" onclick="_loadAssetsHistory()">${escapeHtml(t('assets_more'))}</button>` : '';
    list.innerHTML = (graph ? _assetsLegend(graph) : '') + items + more;
}

function selectAssetsVersion(id) {
    assetsHistory.selected = id;
    _renderAssetsList();
    const box = document.getElementById('assets-history-detail');
    box.innerHTML = `<div class="py-10 text-center text-slate-400"><i class="fas fa-spinner fa-spin"></i></div>`;
    fetch(`/api/assets/versions/${id}?diffs=0`).then(r => r.json()).then(data => {
        if (assetsHistory.selected !== id) return;
        if (data.status !== 'success') throw new Error(data.message || '');
        assetsHistory.detail = data.version;
        _renderAssetsDetail(data.version);
    }).catch(() => {
        box.innerHTML = `<div class="py-10 text-center text-sm text-slate-400">${escapeHtml(t('assets_history_failed'))}</div>`;
    });
}

function _assetsDiff(file) {
    if (file.binary) return `<div class="assets-diff-note">${escapeHtml(t('assets_diff_binary'))}</div>`;
    if (file.too_large) return `<div class="assets-diff-note">${escapeHtml(t('assets_diff_large'))}</div>`;
    if (!file.lines.length) return `<div class="assets-diff-note">${escapeHtml(t('assets_diff_empty'))}</div>`;
    let oldNo = 0, newNo = 0;
    const rows = file.lines.map(line => {
        const hunk = line.match(/^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/);
        if (hunk) {
            oldNo = +hunk[1]; newNo = +hunk[2];
            return `<tr class="is-hunk"><td></td><td></td><td>${escapeHtml(line)}</td></tr>`;
        }
        const sign = line[0];
        const text = escapeHtml(line.slice(1)) || '&nbsp;';
        if (sign === '+') return `<tr class="is-add"><td></td><td>${newNo++}</td><td>+${text}</td></tr>`;
        if (sign === '-') return `<tr class="is-del"><td>${oldNo++}</td><td></td><td>-${text}</td></tr>`;
        return `<tr><td>${oldNo++}</td><td>${newNo++}</td><td>&nbsp;${text}</td></tr>`;
    }).join('');
    const cut = file.truncated ? `<div class="assets-diff-note">${escapeHtml(t('assets_diff_truncated'))}</div>` : '';
    return `<div class="assets-diff-wrap"><table class="assets-diff">${rows}</table></div>${cut}`;
}

function _renderAssetsDetail(v) {
    const box = document.getElementById('assets-history-detail');
    const first = !v.parents.length;
    const when = new Date(v.time * 1000).toLocaleString();
    const files = v.files.map((f, i) => {
        const status = `<span class="assets-status is-${f.status}">${escapeHtml(t(`assets_status_${f.status}`))}</span>`;
        // A deleted file is put back as it was just before; anything else as this version left it.
        const restoreTo = f.status === 'deleted' ? (v.parents[0] || '') : v.id;
        const restoreKey = f.status === 'deleted' ? 'assets_restore_deleted' : 'assets_restore';
        const pathArg = escapeHtml(JSON.stringify(f.path)).replace(/"/g, '&quot;');
        return `
            <div class="assets-file" data-file="${i}">
                <div class="assets-file-head">
                    <button type="button" class="assets-file-toggle" onclick="toggleAssetsFile(${i})">
                        <i class="fas fa-chevron-right assets-file-chevron"></i>
                        ${status}
                        <span class="font-mono text-xs text-slate-700 dark:text-slate-200 truncate">${escapeHtml(f.path)}</span>
                    </button>
                    <span class="text-xs font-mono whitespace-nowrap" data-counts></span>
                    <button class="${ASSETS_BTN} !py-1" onclick="filterAssetsHistory(${pathArg})">${escapeHtml(t('assets_file_history'))}</button>
                    ${restoreTo ? `<button class="${ASSETS_BTN} !py-1" data-idx="${i}" data-tooltip="${escapeHtml(t(`${restoreKey}_tip`))}" data-tip-float onclick="confirmAssetsRestore(${pathArg}, '${restoreTo}', '${restoreKey}')">${escapeHtml(t(restoreKey))}</button>` : ''}
                </div>
                <div class="assets-file-body"></div>
            </div>`;
    }).join('');
    const conflicts = (v.conflicts || []).length
        ? `<div class="mt-3 text-xs text-amber-700 dark:text-amber-300 bg-amber-50 dark:bg-amber-900/20 rounded-lg px-3 py-2">${escapeHtml(t('assets_detail_conflicts').replace('{files}', v.conflicts.join(', ')))}</div>`
        : '';
    box.innerHTML = `
        <div class="assets-detail-head">
            <div class="min-w-0 flex-1">
                <div class="font-semibold text-slate-800 dark:text-slate-100 truncate">${escapeHtml(_assetsTitle(v))}</div>
                <div class="mt-0.5 text-xs text-slate-400 dark:text-slate-500">${escapeHtml(v.device_name)} · ${escapeHtml(when)} · <span class="font-mono">${v.id.slice(0, 8)}</span></div>
            </div>
            ${first || !v.files.length ? '' : `<button onclick="confirmAssetsRevert('${v.id}')" class="${ASSETS_BTN}"><i class="fas fa-rotate-left mr-1.5"></i>${escapeHtml(t('assets_revert'))}</button>`}
        </div>
        ${conflicts}
        ${first ? `<div class="mt-3 text-xs text-slate-500 dark:text-slate-400 bg-slate-50 dark:bg-white/5 rounded-lg px-3 py-2">${escapeHtml(t('assets_first_note').replace('{name}', v.device_name || ''))}</div>` : ''}
        <div id="assets-detail-error" class="hidden mt-3 text-xs text-red-500"></div>
        <div class="mt-4 grid gap-3">${files || `<div class="text-sm text-slate-400">${escapeHtml(t('assets_diff_empty'))}</div>`}</div>`;
    if (v.files.length <= ASSETS_OPEN_UP_TO) v.files.forEach((_, i) => toggleAssetsFile(i));
}

// A version changing this few files shows their diffs straight away; a larger one only when asked.
const ASSETS_OPEN_UP_TO = 3;

/** Opens or closes one changed file; its diff is fetched the first time it opens. */
function toggleAssetsFile(i) {
    const v = assetsHistory.detail;
    const card = document.querySelector(`#assets-history-detail [data-file="${i}"]`);
    if (!v || !card) return;
    const open = card.classList.toggle('is-open');
    if (open && !card.dataset.loaded) _loadAssetsFile(v, i, card);
}

function _loadAssetsFile(v, i, card) {
    const body = card.querySelector('.assets-file-body');
    card.dataset.loaded = 'loading';
    body.innerHTML = `<div class="py-6 text-center text-slate-400"><i class="fas fa-spinner fa-spin"></i></div>`;
    fetch(`/api/assets/versions/${v.id}?path=${encodeURIComponent(v.files[i].path)}`).then(r => r.json()).then(data => {
        if (assetsHistory.detail !== v) return;
        if (data.status !== 'success' || !data.file) throw new Error(data.message || '');
        const file = data.file;
        card.dataset.loaded = 'done';
        body.innerHTML = _assetsDiff(file);
        if (file.added || file.removed) {
            card.querySelector('[data-counts]').innerHTML =
                `<span class="text-emerald-600 dark:text-emerald-400">+${file.added}</span> <span class="text-red-500">−${file.removed}</span>`;
        }
    }).catch(() => {
        if (assetsHistory.detail !== v) return;
        delete card.dataset.loaded;
        body.innerHTML = `<div class="assets-diff-note">${escapeHtml(t('assets_history_failed'))}</div>`;
    });
}

function _assetsDetailError(message) {
    const el = document.getElementById('assets-detail-error');
    if (!el) return _shareToast(message);
    el.textContent = message;
    el.classList.toggle('hidden', !message);
}

function _assetsAfterChange() {
    _shareToast(t('assets_done'));
    filterAssetsHistory(assetsHistory.path);
    loadAssetsSync();
}

function confirmAssetsRevert(id) {
    showConfirmDialog({
        title: t('assets_revert'),
        message: t('assets_revert_confirm'),
        okText: t('assets_revert'),
        onConfirm: () => _assetsPost(`/api/assets/versions/${id}`, { action: 'revert' }).then(data => {
            if (data.status === 'success') return _assetsAfterChange();
            if (data.reason === 'changed_since') {
                return _assetsDetailError(t('assets_err_changed_since').replace('{files}', (data.paths || []).join(', ')));
            }
            _assetsDetailError(data.message || t('assets_err_generic'));
        }).catch(() => _assetsDetailError(t('assets_err_generic'))),
    });
}

function confirmAssetsRestore(path, version, key) {
    showConfirmDialog({
        title: t(key),
        message: t(key === 'assets_restore_deleted' ? 'assets_restore_deleted_confirm' : 'assets_restore_confirm').replace('{path}', path),
        okText: t(key),
        onConfirm: () => _assetsPost('/api/assets/restore', { path, version }).then(data => {
            if (data.status === 'success') return _assetsAfterChange();
            _assetsDetailError(data.message || t('assets_err_generic'));
        }).catch(() => _assetsDetailError(t('assets_err_generic'))),
    });
}

// ---------------------------------------------------------------------------
// A sync conflict from the inbox: every choice with what it does to the file,
// so the user picks from the diff rather than from the card's summary.
// ---------------------------------------------------------------------------

let assetsConflict = null;      // { appr, choices: [{ label, blob, view, failed }], selected, busy, error }

function openAssetsConflict(appr) {
    const payload = appr.payload || {};
    const blobs = Array.isArray(payload.versions) ? payload.versions.map(v => v.sha) : [payload.other_sha];
    const choices = (appr.options || []).map((label, i) => ({ label, blob: i ? blobs[i - 1] || '' : '', view: null }));
    assetsConflict = { appr, choices, selected: choices.length > 1 ? 1 : 0, busy: false, error: '' };
    document.getElementById('assets-conflict-path').textContent = payload.path || '';
    document.getElementById('assets-conflict-overlay').classList.remove('hidden');
    _renderAssetsConflict();
    choices.forEach(choice => {
        if (!choice.blob) return;
        const query = new URLSearchParams({ path: payload.path || '', blob: choice.blob });
        fetch(`/api/assets/compare?${query}`).then(r => r.json()).then(data => {
            if (data.status !== 'success') throw new Error(data.message || '');
            choice.view = data.compare;
        }).catch(() => { choice.failed = true; })
            .finally(() => { if (assetsConflict && assetsConflict.appr === appr) _renderAssetsConflict(); });
    });
}

function closeAssetsConflict() {
    document.getElementById('assets-conflict-overlay').classList.add('hidden');
    assetsConflict = null;
}

function selectAssetsConflict(i) {
    if (!assetsConflict) return;
    assetsConflict.selected = i;
    assetsConflict.error = '';
    _renderAssetsConflict();
}

function _assetsConflictNow(st) {
    const loaded = st.choices.find(c => c.view);
    if (!loaded) {
        return st.choices.some(c => c.blob && !c.failed)
            ? `<div class="py-10 text-center text-slate-400"><i class="fas fa-spinner fa-spin"></i></div>`
            : `<div class="assets-diff-note">${escapeHtml(t('assets_history_failed'))}</div>`;
    }
    const view = loaded.view;
    if (!view.exists) return `<div class="assets-diff-note">${escapeHtml(t('assets_conflict_missing'))}</div>`;
    if (typeof view.current !== 'string') {
        return `<div class="assets-diff-note">${escapeHtml(t(view.binary ? 'assets_diff_binary' : 'assets_diff_large'))}</div>`;
    }
    return `<pre class="assets-conflict-text">${escapeHtml(view.current)}</pre>`;
}

function _renderAssetsConflict() {
    const st = assetsConflict;
    if (!st) return;
    document.getElementById('assets-conflict-list').innerHTML = st.choices.map((c, i) => {
        const counts = c.view
            ? `<span class="text-emerald-600 dark:text-emerald-400">+${c.view.added || 0}</span> <span class="text-red-500">−${c.view.removed || 0}</span>`
            : escapeHtml(c.failed ? t('assets_history_failed') : '…');
        return `
            <button class="assets-item ${i === st.selected ? 'is-active' : ''}" onclick="selectAssetsConflict(${i})">
                <i class="fas ${i ? 'fa-code-compare' : 'fa-check'} assets-item-icon"></i>
                <div class="min-w-0 flex-1">
                    <div class="assets-item-title"><span class="truncate">${escapeHtml(c.label)}</span></div>
                    <div class="assets-item-meta">${i ? counts : escapeHtml(t('assets_conflict_keep'))}</div>
                </div>
            </button>`;
    }).join('');
    const choice = st.choices[st.selected];
    let body;
    if (!st.selected) body = _assetsConflictNow(st);
    else if (choice.view) body = _assetsDiff(choice.view);
    else if (choice.failed) body = `<div class="assets-diff-note">${escapeHtml(t('assets_history_failed'))}</div>`;
    else body = `<div class="py-10 text-center text-slate-400"><i class="fas fa-spinner fa-spin"></i></div>`;
    const summary = st.appr.summary
        ? `<div class="mt-3 text-xs text-slate-500 dark:text-slate-400 bg-slate-50 dark:bg-white/5 rounded-lg px-3 py-2 msg-content">${renderMarkdown(st.appr.summary)}</div>` : '';
    const error = st.error ? `<div class="mt-3 text-xs text-red-500">${escapeHtml(st.error)}</div>` : '';
    document.getElementById('assets-conflict-detail').innerHTML = `
        <div class="assets-detail-head">
            <div class="min-w-0 flex-1">
                <div class="font-semibold text-slate-800 dark:text-slate-100 truncate">${escapeHtml(choice.label)}</div>
                <div class="mt-0.5 text-xs text-slate-400 dark:text-slate-500">${escapeHtml(t(st.selected ? 'assets_conflict_change' : 'assets_conflict_keep'))}</div>
            </div>
            <button class="sync-btn" onclick="pickAssetsConflict()" ${st.busy ? 'disabled' : ''}>
                <i class="fas ${st.busy ? 'fa-spinner fa-spin' : 'fa-check'}"></i>${escapeHtml(t('assets_conflict_pick'))}</button>
        </div>
        ${summary}${error}
        <div class="mt-4 assets-file">${body}</div>`;
}

function pickAssetsConflict() {
    const st = assetsConflict;
    if (!st || st.busy) return;
    st.busy = true;
    _renderAssetsConflict();
    postApprovalDecision(st.appr, { decision: 'approve', choice: st.selected })
        .then(() => {
            closeAssetsConflict();
            loadAssetsSync();
        })
        .catch(err => {
            st.busy = false;
            st.error = err.message;
            _renderAssetsConflict();
        });
}
