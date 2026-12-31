/* Integrations view: chat apps, guest pages and the Chat API in one list, the
   dialogs that add and open them, and the users tab.
   Split out of console.js. These are classic scripts sharing one global
   scope; see channel/web/README.md before changing the load order. */

// =====================================================================
// Integrations View
// =====================================================================
let channelsData = [];
// Multi-Agent mode: the multi-instance-ready types (feishu) render one row per
// channel_instances record. These mirror the extra fields the API returns.
let channelInstancesView = [];
let multiInstanceTypes = [];
let channelsMultiAgent = false;
let _intgLoaded = false;

const CHANNELS_TABS = ['channels', 'users', 'settings'];

// Brand marks where Font Awesome has one; the rest keep the API's generic icon.
const CHANNEL_BRAND_ICONS = {
    weixin: 'fab fa-weixin', qq: 'fab fa-qq', telegram: 'fab fa-telegram',
    slack: 'fab fa-slack', discord: 'fab fa-discord',
};

function channelIconClass(ch) {
    return CHANNEL_BRAND_ICONS[ch.name] || `fas ${ch.icon || 'fa-comment'}`;
}

function channelLabel(ch) {
    if (!ch) return '';
    return (typeof ch.label === 'object') ? (ch.label[currentLang] || ch.label.en) : ch.label;
}

// escapeHtml leaves quotes alone, which attribute values need escaped.
function _attr(s) {
    return escapeHtml(String(s ?? '')).replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

// A question mark after a field label; its explanation shows on hover.
function _tipIcon(key) {
    return `<span class="cfg-tip" data-tip-float data-tip-wrap data-tooltip="${_attr(t(key))}"><i class="fas fa-circle-question"></i></span>`;
}

function isMultiInstanceType(name) {
    return channelsMultiAgent && multiInstanceTypes.indexOf(name) !== -1;
}

function loadChannelsView() {
    const container = document.getElementById('channels-content');
    if (!container) return Promise.resolve();
    _bindIntegrationList(container);
    if (!_intgLoaded) {
        container.innerHTML = `<div class="flex items-center gap-2 py-8 justify-center text-slate-400 dark:text-slate-500 text-sm">
            <i class="fas fa-spinner fa-spin text-xs"></i><span>Loading...</span></div>`;
    }

    const roster = agentCatalog.length ? Promise.resolve() : loadAgentCatalog();
    const channels = fetch('/api/channels').then(r => r.json()).then(data => {
        if (data.status !== 'success') throw new Error(data.message || '');
        channelsData = data.channels || [];
        channelsMultiAgent = !!data.multi_agent;
        multiInstanceTypes = data.multi_instance_types || [];
        channelInstancesView = data.instances || [];
    });
    // Best effort: an entry kind that fails to load is left out of the list.
    const others = Promise.all([loadIntegrationsAddress(), loadExternalApi(), loadSharesView()]);
    return Promise.all([roster, channels, others]).then(() => {
        _intgLoaded = true;
        renderIntegrations();
        refreshChannelDetail();
    }).catch(() => {
        if (!_intgLoaded) container.innerHTML = `<p class="text-sm text-red-400 py-8 text-center">${escapeHtml(t('channels_load_failed'))}</p>`;
    });
}

function setChannelsTab(tab) {
    if (CHANNELS_TABS.indexOf(tab) === -1) tab = 'channels';
    document.querySelectorAll('#channels-tabs .board-seg-btn').forEach(b => b.classList.toggle('is-active', b.dataset.tab === tab));
    document.getElementById('channels-pane').classList.toggle('hidden', tab !== 'channels');
    document.getElementById('contacts-pane').classList.toggle('hidden', tab !== 'users');
    document.getElementById('settings-pane').classList.toggle('hidden', tab !== 'settings');
    document.getElementById('add-channel-btn').classList.toggle('invisible', tab !== 'channels');
    if (tab === 'users') loadContactsView();
    routeNoteTab('channels', tab);
}

// Build the list of channel rows. In multi-Agent mode the multi-instance
// types (feishu) contribute one row per channel_instances record (from
// data.instances); everything else contributes its single per-type row. Each
// item carries an `iid` (instance id) that keys its DOM and actions: for legacy
// per-type rows it is just the channel name.
function channelRenderList() {
    const list = [];
    channelsData.forEach(ch => {
        if (isMultiInstanceType(ch.name)) return;  // rendered from instances
        if (ch.active) list.push(Object.assign({}, ch, { iid: ch.name }));
    });
    if (channelsMultiAgent) {
        channelInstancesView.forEach(inst => {
            list.push(Object.assign({}, inst, { iid: inst.instance_id }));
        });
    }
    // Show WeChat first; keep every other row in its existing relative order
    // (stable sort: weixin -> 0, everything else -> 1).
    list.sort((a, b) => (a.name === 'weixin' ? 0 : 1) - (b.name === 'weixin' ? 0 : 1));
    return list;
}

function _findChannelRow(iid) {
    return channelRenderList().find(c => c.iid === iid) || null;
}

function _isChannelInstance(ch) {
    return isMultiInstanceType(ch.name) && !!ch.instance_id;
}

function _weixinWaiting(ch) {
    return ch.name === 'weixin' && !!ch.login_status && ch.login_status !== 'logged_in';
}

function _channelTitle(ch) {
    return _isChannelInstance(ch) ? (ch.instance_name || channelLabel(ch)) : channelLabel(ch);
}

// The directory lives on a channel_instances record, which only multi-instance
// types have (a per-type row maps to the one named after it).
function _channelProjectEditable(ch) {
    return multiInstanceTypes.indexOf(ch.name) !== -1 && (!channelsMultiAgent || !!ch.instance_id);
}

// Owner first, then its members. A legacy per-type row has no instance fields,
// so it falls back to its channel-type binding.
function _channelTeamIds(ch) {
    const owner = ch.instance_id ? (ch.agent_id || '') : (channelBoundAgentId(ch.name) || '');
    const members = Array.isArray(ch.members) ? ch.members : [];
    return [owner, ...members].filter((id, i, arr) => id && arr.indexOf(id) === i);
}

function renderIntegrations() {
    const container = document.getElementById('channels-content');
    if (!container || !_intgLoaded) return;
    stopWeixinStatusPoll();
    stopWeixinLoginWatch();

    const channels = channelRenderList();
    const groups = [];
    if (channels.length) {
        groups.push(_intgGroup(t('channels_group_im'), channels.length, channels.map(channelRowHtml).join('')));
    }
    if (sharesList.length) {
        groups.push(_intgGroup(t('channels_group_web'), sharesList.length, sharesList.map(shareRowHtml).join(''), shareFeatureNotice()));
    }
    if (externalApiState.enabled) {
        groups.push(_intgGroup(t('channels_group_api'), 0, apiRowHtml()));
    }
    container.innerHTML = groups.length ? groups.join('') : `
        <div class="intg-list intg-empty">
            <p>${escapeHtml(t('channels_empty'))}</p>
            <p class="text-xs text-slate-400 dark:text-slate-500 mt-1">${escapeHtml(t('channels_empty_desc'))}</p>
        </div>`;

    channels.forEach(ch => { if (_weixinWaiting(ch)) startWeixinActiveStatusPoll(ch.iid); });
    startWeixinLoginWatch(channels
        .filter(ch => ch.name === 'weixin' && ch.login_status === 'logged_in')
        .map(ch => ch.iid));
}

function _intgGroup(title, count, rows, before) {
    return `<section class="intg-group">
        <div class="intg-group-head">
            <span class="cap-section-title">${escapeHtml(title)}</span>
            ${count > 1 ? `<span class="cap-count">${count}</span>` : ''}
        </div>
        ${before || ''}
        <div class="intg-list">${rows}</div>
    </section>`;
}

function _intgState(kind, text) {
    return `<span class="intg-state${kind ? ' is-' + kind : ''}"><i></i>${escapeHtml(text)}</span>`;
}

function _channelAccessSummary(ch) {
    if (ch.personal) return t('channel_access_sum_owner');
    if (ch.access_others === 'blocked') return t('channel_access_sum_admins');
    if (ch.access_others === 'guest') return t('channel_access_sum_guest');
    return t('channel_access_sum_all');
}

const _UNCLAIMED_NOTES = {
    '': 'channels_unclaimed_note_all',
    blocked: 'channels_unclaimed_note_admins',
    guest: 'channels_unclaimed_note_guest',
};

function channelRowHtml(ch) {
    const iid = _attr(ch.iid);
    const waiting = _weixinWaiting(ch);
    const sub = [_isChannelInstance(ch) ? channelLabel(ch) : '', _channelAccessSummary(ch)].filter(Boolean).join(' · ');

    const aside = [];
    if (ch.project_dir) {
        const base = ch.project_dir.replace(/[\\/]+$/, '').split(/[\\/]/).pop() || ch.project_dir;
        aside.push(`<span class="intg-chip" title="${_attr(ch.project_dir)}"><i class="fas fa-folder"></i>${escapeHtml(base)}</span>`);
    }
    if (multiAgentMode()) {
        const team = _channelTeamIds(ch).map(id => findAgent(id)).filter(Boolean);
        const shown = team.length ? team : [findAgent(defaultAgentId)].filter(Boolean);
        if (shown.length) {
            aside.push(`<span class="intg-faces${team.length ? '' : ' opacity-50'}" data-tip-float data-tooltip-pos="bottom"
                data-tooltip="${_attr(shown.map(a => a.name || a.id).join(', '))}">${shown.slice(0, 3).map(a => agentAvatarHTML(a, 20)).join('')}</span>`);
        }
    }
    const state = waiting
        ? _intgState('wait', t(ch.login_status === 'scanned' ? 'channels_state_scanned' : 'channels_state_login'))
        : _intgState('on', t('channels_state_on'));

    return `<div class="intg-row" id="intg-row-${iid}" data-open="channel" data-id="${iid}">
            <span class="intg-icon"><i class="${channelIconClass(ch)}"></i></span>
            <div class="intg-main">
                <div class="intg-name"><span>${escapeHtml(_channelTitle(ch))}</span></div>
                <span class="intg-sub">${escapeHtml(sub)}</span>
            </div>
            <div class="intg-aside">${aside.join('')}${state}</div>
        </div>${waiting ? `<div class="intg-note">
            <span>${escapeHtml(t('channels_weixin_note'))}</span>
            <button type="button" data-act="weixin-login" data-id="${iid}">${escapeHtml(t('channels_weixin_login'))}</button>
        </div>` : ch.access_unclaimed ? `<div class="intg-note">
            <span>${escapeHtml(t(_UNCLAIMED_NOTES[ch.access_others || ''] || _UNCLAIMED_NOTES['']))}</span>
            <button type="button" data-act="bind-admin" data-id="${iid}">${escapeHtml(t('channels_unclaimed_action'))}</button>
        </div>` : ''}`;
}

function apiRowHtml() {
    return `<div class="intg-row" data-open="api">
            <span class="intg-icon"><i class="fas fa-code"></i></span>
            <div class="intg-main">
                <div class="intg-name"><span>${escapeHtml(t('config_api'))}</span></div>
                <span class="intg-sub"><span class="mono">${escapeHtml(integrationBaseUrl())}/v1</span></span>
            </div>
            <div class="intg-aside">${_intgState('on', t('channels_state_on'))}</div>
        </div>`;
}

function _bindIntegrationList(container) {
    if (container._bound) return;
    container._bound = true;
    container.addEventListener('click', e => {
        const act = e.target.closest('[data-act]');
        if (act) {
            e.stopPropagation();
            _integrationAction(act.dataset.act, act.dataset.id || '', e);
            return;
        }
        if (e.target.closest('a, .share-menu')) return;
        const row = e.target.closest('[data-open]');
        if (!row) return;
        const id = row.dataset.id || '';
        if (row.dataset.open === 'channel') openChannelDetail(id);
        else if (row.dataset.open === 'share') openShareEditor(id);
        else if (row.dataset.open === 'api') openExternalApi();
    });
}

const _SHARE_ROW_ACTIONS = ['confirm', 'reset-link', 'enable', 'disable', 'delete'];

function _integrationAction(act, id, e) {
    if (act === 'weixin-login') return openChannelDetail(id, 'conn');
    if (act === 'bind-admin') return openChannelDetail(id, 'access');
    if (act === 'settings') return setChannelsTab('settings');
    if (act === 'console-password') return goToConsolePassword();
    if (act === 'share-menu') return toggleShareMenu(e, id);
    closeShareMenus();
    if (act === 'share-copy') copyShareLink(id);
    else if (act === 'share-edit') openShareEditor(id);
    else if (act === 'share-password') openShareEditor(id, 'password');
    else if (act === 'share-embed') openShareEmbed(id);
    else if (act === 'share-logs') openShareLogs(id);
    else if (act.startsWith('share-') && _SHARE_ROW_ACTIONS.indexOf(act.slice(6)) !== -1) shareAction(id, act.slice(6));
}

// =====================================================================
// Add dialog: pick a kind, then fill it in or scan
// =====================================================================
let _addChannelType = '';

function openAddIntegration() {
    const overlay = document.getElementById('intg-add-overlay');
    if (!overlay._bound) {
        overlay._bound = true;
        overlay.addEventListener('click', e => { if (e.target === overlay) closeAddIntegration(); });
    }
    showAddIntegrationTypes();
    overlay.classList.remove('hidden');
}

function closeAddIntegration() {
    stopWeixinQrPoll();
    stopFeishuRegisterPoll();
    _addChannelType = '';
    const overlay = document.getElementById('intg-add-overlay');
    if (!overlay) return;
    overlay.classList.add('hidden');
    document.getElementById('intg-add-body').innerHTML = '';
}

function _setAddHeader(title, canGoBack) {
    document.getElementById('intg-add-title').textContent = title;
    document.getElementById('intg-add-back').classList.toggle('hidden', !canGoBack);
}

function _addTypeHtml(icon, label, onclick, disabledHint) {
    return `<button type="button" class="intg-type" onclick="${onclick}"${disabledHint
            ? ` disabled data-tip-float data-tooltip="${_attr(disabledHint)}"` : ''}>
        <span class="intg-icon"><i class="${icon}"></i></span><span>${escapeHtml(label)}</span>
    </button>`;
}

function showAddIntegrationTypes() {
    stopWeixinQrPoll();
    stopFeishuRegisterPoll();
    _addChannelType = '';
    _setAddHeader(t('channels_add_title'), false);
    document.getElementById('add-channel-actions').classList.add('hidden');

    // A multi-instance-ready type (feishu) can always be added again; each add
    // creates a new instance. Other types are added once.
    const added = new Set(channelsData.filter(c => c.active && !isMultiInstanceType(c.name)).map(c => c.name));
    const im = channelsData.map(ch => _addTypeHtml(channelIconClass(ch), channelLabel(ch),
        `pickAddChannel('${ch.name}')`, added.has(ch.name) ? t('channels_type_added') : ''));
    const web = [_addTypeHtml('fas fa-window-maximize', t('shares_title'), 'pickAddGuestPage()')];
    const api = [_addTypeHtml('fas fa-code', t('config_api'), 'pickAddChatApi()',
        externalApiState.enabled ? t('channels_type_added') : '')];
    const group = (title, items) => `<div class="intg-type-group">
        <div class="intg-type-title">${escapeHtml(title)}</div>
        <div class="intg-types">${items.join('')}</div>
    </div>`;
    document.getElementById('intg-add-body').innerHTML = group(t('channels_group_im'), im)
        + `<div class="intg-types-split">${group(t('channels_group_web'), web)}${group(t('channels_group_api'), api)}</div>`;
}

// A channel type for a new instance: its field values come from the global
// config (the first instance's credentials), so a new one starts from defaults.
function channelTypeForAdd(chName) {
    const ch = channelsData.find(c => c.name === chName);
    if (!ch) return null;
    const fields = (ch.fields || []).map(f => Object.assign({}, f, {value: f.default ?? ''}));
    return Object.assign({}, ch, {fields});
}

function pickAddChannel(chName) {
    const ch = channelTypeForAdd(chName);
    if (!ch) return;
    _addChannelType = chName;
    _setAddHeader(channelLabel(ch), true);
    const actions = document.getElementById('add-channel-actions');
    const submit = document.getElementById('add-channel-submit');
    actions.classList.add('hidden');
    submit.disabled = false;
    submit.textContent = t('channels_connect_btn');

    document.getElementById('intg-add-body').innerHTML = '<div id="add-channel-fields" class="space-y-4"></div>';
    const fields = document.getElementById('add-channel-fields');
    if (chName === 'weixin') {
        fields.innerHTML = `
            <div id="weixin-qr-panel" class="flex flex-col items-center py-4">
                <p class="text-sm text-slate-500 dark:text-slate-400 mb-4">${t('weixin_scan_loading')}</p>
            </div>`;
        startWeixinQrLogin();
        return;
    }
    if (chName === 'wecom_bot') { fields.innerHTML = buildWecomBotPanel(ch); return; }
    if (chName === 'feishu') { fields.innerHTML = buildFeishuPanel(ch); return; }

    fields.innerHTML = buildChannelFieldsHtml(chName, ch.fields || []);
    bindSecretFieldEvents(fields);
    actions.classList.remove('hidden');
    const first = fields.querySelector('input:not([type=checkbox])');
    if (first) setTimeout(() => first.focus(), 30);
}

function submitAddChannel() {
    const chName = _addChannelType;
    if (!chName) return;

    const updates = {};
    document.querySelectorAll(`#add-channel-fields input[data-ch="${chName}"]`).forEach(inp => {
        const key = inp.dataset.field;
        if (inp.type === 'checkbox') {
            updates[key] = inp.checked;
        } else {
            if (inp.dataset.masked === '1') return;
            updates[key] = inp.value;
        }
    });

    const btn = document.getElementById('add-channel-submit');
    const restore = () => { btn.disabled = false; btn.textContent = t('channels_connect_btn'); };
    btn.disabled = true;
    btn.textContent = t('channels_connecting');

    fetch('/api/channels', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'connect', channel: chName, config: updates })
    })
    .then(r => r.json())
    .then(data => {
        if (data.status !== 'success') throw new Error(data.message || t('channels_connect_error'));
        onChannelConnected(chName, 0, data);
    })
    .catch(e => { restore(); _wsToast(e.message || t('channels_connect_error')); });
}

// A connect finished, from the add dialog or a re-scan in the detail dialog.
// `delay` leaves a scan's success mark on screen for a moment.
// A bot that answers only its admins opens straight on adding the first one.
function onChannelConnected(chName, delay, res) {
    setTimeout(() => {
        const ch = channelsData.find(c => c.name === chName);
        closeAddIntegration();
        if (res && res.needs_admin) {
            const iid = res.instance_id || chName;
            loadChannelsView().then(() => {
                const row = _findChannelRow(iid);
                if (!row) return;
                openChannelDetail(iid, 'access');
                openChannelAdminDialog(row.access_others === 'guest' ? 'new_guest' : 'new');
            });
        } else if (_chDetail) closeChannelDetail(); else loadChannelsView();
        if (ch) _wsToast(t('channels_connected_toast').replace('{name}', channelLabel(ch)));
    }, delay || 0);
}

// =====================================================================
// Detail dialog: connection, access, Agent
// =====================================================================
let _chDetail = null;  // {iid, tab}

function openChannelDetail(iid, tab) {
    const ch = _findChannelRow(iid);
    if (!ch) return;
    const overlay = document.getElementById('intg-detail-overlay');
    _bindChannelDetail(overlay);
    _chDetail = { iid, tab: 'conn' };
    _chAccess = { chName: ch.name, iid, data: null, poll: null, pending: null };
    document.getElementById('channel-access-modes').innerHTML = '';
    document.getElementById('channel-access-admin-block').classList.add('hidden');
    renderChannelDetail(ch, true);
    setChannelDetailTab(tab || 'conn');
    overlay.classList.remove('hidden');
    if (_weixinWaiting(ch)) showWeixinActiveQr(iid);
    if (!ch.personal) _channelAccessCall('access_get').then(renderChannelAccess).catch(e => _wsToast(e.message));
}

function _bindChannelDetail(overlay) {
    if (overlay._bound) return;
    overlay._bound = true;
    overlay.addEventListener('click', e => { if (e.target === overlay) closeChannelDetail(); });
    document.getElementById('channel-access-add').onclick = () => openChannelAdminDialog(false);
    document.getElementById('channel-access-modes').addEventListener('click', _onChannelAccessMode);
    document.getElementById('channel-access-admins').addEventListener('click', e => {
        const btn = e.target.closest('[data-remove]');
        if (btn) removeChannelAdmin(Number(btn.dataset.remove));
    });
    document.getElementById('intg-detail-rename').onclick = () => {
        const ch = _chDetail && _findChannelRow(_chDetail.iid);
        if (ch) renameChannelInstance(ch.name, ch.iid);
    };
    document.getElementById('intg-detail-disconnect').onclick = () => {
        const ch = _chDetail && _findChannelRow(_chDetail.iid);
        if (ch) disconnectChannel(ch.name, _isChannelInstance(ch) ? ch.iid : '');
    };
}

function closeChannelDetail() {
    const overlay = document.getElementById('intg-detail-overlay');
    if (!overlay || overlay.classList.contains('hidden')) return;
    overlay.classList.add('hidden');
    closeChannelAdminDialog();
    _chAccess = null;
    _chDetail = null;
    stopFeishuRegisterPoll();
    document.getElementById('intg-detail-conn').innerHTML = '';
    document.getElementById('intg-detail-agent').innerHTML = '';
    loadChannelsView();
}

// Re-read the open dialog after the list reloaded. The connection pane keeps
// its unsaved input unless `connIid` names this channel (its login changed).
function refreshChannelDetail(connIid) {
    if (!_chDetail) return;
    const ch = _findChannelRow(_chDetail.iid);
    if (!ch) {
        closeChannelDetail();
        return;
    }
    renderChannelDetail(ch, connIid === ch.iid);
    setChannelDetailTab(_chDetail.tab);
}

function renderChannelDetail(ch, withConn) {
    document.getElementById('intg-detail-icon').innerHTML = `<i class="${channelIconClass(ch)}"></i>`;
    document.getElementById('intg-detail-title').textContent = _channelTitle(ch);
    document.getElementById('intg-detail-rename').classList.toggle('hidden', !_isChannelInstance(ch));
    const sub = document.getElementById('intg-detail-sub');
    sub.textContent = _isChannelInstance(ch) ? `${channelLabel(ch)} · ${ch.iid}` : '';
    sub.classList.toggle('hidden', !_isChannelInstance(ch));
    if (withConn) {
        const conn = document.getElementById('intg-detail-conn');
        conn.innerHTML = `<div id="channel-card-${_attr(ch.iid)}">${_channelConnHtml(ch)}</div>`;
        bindSecretFieldEvents(conn);
    }
    // Only the account's owner can message a personal channel, so there is no one to grant access to.
    document.querySelector('#intg-detail-tabs [data-tab="access"]').classList.toggle('hidden', !!ch.personal);
    _renderChannelAgent(ch);
}

function _channelConnHtml(ch) {
    if (ch.name === 'feishu') return buildFeishuPanel(ch, true);
    if (ch.name === 'wecom_bot') return buildWecomBotPanel(ch, true);
    const iid = ch.iid;
    let head = '';
    if (ch.name === 'weixin') {
        head = _weixinWaiting(ch) ? weixinScanPromptHtml(iid) : `
            <div class="share-callout is-info items-center">
                <i class="fas fa-circle-check text-primary-500" style="margin-top:0"></i>
                <span>${escapeHtml(t('channels_weixin_logged_in'))}</span>
            </div>`;
    }
    const fields = ch.fields || [];
    if (!fields.length) {
        return head || `<p class="text-sm text-slate-400 dark:text-slate-500">${escapeHtml(t('channels_no_fields'))}</p>`;
    }
    const instanceArg = _isChannelInstance(ch) ? iid : '';
    return `${head}<div class="space-y-4${head ? ' mt-5' : ''}">
        ${buildChannelFieldsHtml(iid, fields)}
        <div class="flex items-center justify-end gap-3 pt-1">
            <span id="ch-status-${iid}" class="text-xs text-primary-500 opacity-0 transition-opacity duration-300"></span>
            <button onclick="saveChannelConfig('${ch.name}', '${instanceArg}')" id="ch-save-${iid}"
                class="px-4 py-2 rounded-lg bg-primary-500 hover:bg-primary-600 text-white text-sm font-medium
                       cursor-pointer transition-colors duration-150 disabled:opacity-50 disabled:cursor-not-allowed">${t('channels_save')}</button>
        </div>
    </div>`;
}

function _renderChannelAgent(ch) {
    const pane = document.getElementById('intg-detail-agent');
    const team = multiAgentMode();
    const project = _channelProjectEditable(ch);
    const tabBtn = document.querySelector('#intg-detail-tabs [data-tab="agent"]');
    tabBtn.classList.toggle('hidden', !team && !project);
    tabBtn.textContent = team ? t('channel_detail_agent') : t('channels_project_tab');

    const parts = [];
    if (team) {
        parts.push(`<div>
            <div class="intg-field-title">${escapeHtml(t('channel_bound_agent'))}${_tipIcon('channel_bound_agent_hint')}</div>
            <div id="ch-members-${_attr(ch.iid)}" class="cfg-dropdown cfg-dropdown-avatar cfg-dropdown-sm cfg-dropdown-multi" tabindex="0">
                <div class="cfg-dropdown-selected">
                    <span class="cfg-dropdown-faces"></span>
                    <span class="cfg-dropdown-text">--</span>
                    <i class="fas fa-chevron-down cfg-dropdown-arrow"></i>
                </div>
                <div class="cfg-dropdown-menu"></div>
            </div>
        </div>`);
    }
    if (project) {
        const dir = ch.project_dir || '';
        parts.push(`<div>
            <div class="intg-field-title">${escapeHtml(t('channels_project_label'))}${_tipIcon('channels_project_hint')}</div>
            <div class="intg-path">
                <span class="${dir ? '' : 'is-empty'}" title="${_attr(dir)}">${escapeHtml(dir || t('channels_project_none'))}</span>
                <button type="button" data-project-open>${escapeHtml(t(dir ? 'channels_project_change' : 'channels_project_choose'))}</button>
                ${dir ? `<button type="button" data-project-clear>${escapeHtml(t('channels_project_reset'))}</button>` : ''}
            </div>
        </div>`);
    }
    pane.innerHTML = parts.join('');
    if (team) initChannelTeam(ch);
    if (project) bindChannelProject(pane, ch);
}

function setChannelDetailTab(tab) {
    if (!_chDetail) return;
    const btns = Array.from(document.querySelectorAll('#intg-detail-tabs .board-seg-btn'));
    const shown = btns.filter(b => !b.classList.contains('hidden')).map(b => b.dataset.tab);
    if (shown.indexOf(tab) === -1) tab = 'conn';
    _chDetail.tab = tab;
    document.getElementById('intg-detail-tabs').parentElement.classList.toggle('hidden', shown.length < 2);
    btns.forEach(b => b.classList.toggle('is-active', b.dataset.tab === tab));
    ['conn', 'access', 'agent'].forEach(name => {
        document.getElementById(`intg-detail-${name}`).classList.toggle('hidden', name !== tab);
    });
}

function bindChannelProject(pane, ch) {
    pane.querySelector('[data-project-open]').onclick = () => openServerFolderPicker(
        path => saveChannelProject(ch, path),
        {
            title: t('channels_project_label'),
            description: t('channels_project_hint'),
            okText: t('channels_project_select_here'),
            start: ch.project_dir || '',
        });
    const clear = pane.querySelector('[data-project-clear]');
    if (clear) clear.onclick = () => saveChannelProject(ch, '');
}

async function saveChannelProject(ch, path) {
    try {
        // The first directory moves the channel onto fresh conversations.
        if (path && !ch.session_namespace && !await new Promise(resolve => showConfirmDialog({
            title: t('channels_project_isolate_title'), message: t('channels_project_isolate_message'),
            okText: t('channels_save'), cancelText: t('channels_cancel'),
            onConfirm: () => resolve(true), onCancel: () => resolve(false)
        }))) return;
        const res = await fetch('/api/channels', { method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({action: 'set_project', channel: ch.name,
                instance_id: ch.instance_id || '', project_dir: path}) });
        const data = await res.json();
        if (data.status !== 'success') throw new Error(data.message || t('channels_save_error'));
        loadChannelsView();
    } catch (e) {
        _wsToast(e.message || t('channels_save_error'));
    }
}

// Access: who the channel's bot answers. Everyone (the default), only its
// admins, or admins plus everyone else with limits: a sandboxed chat with the
// tools and daily allowance set here. Admins only matter once access is
// restricted, so their list shows only then.
let _chAccess = null;  // {chName, iid, data, poll, pending}

async function _channelAccessCall(action, extra) {
    const res = await fetch('/api/channels', { method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify(Object.assign({action, channel: _chAccess.chName, instance_id: _chAccess.iid}, extra || {})) });
    const data = await res.json();
    if (data.status !== 'success') throw new Error(data.message || t('channels_save_error'));
    return data;
}

// A contact's avatar, or the first letter of its name when the channel gave
// none. Not of its id: those all start with the same letter on some channels.
function contactAvatarHTML(c, size) {
    const px = `width:${size}px;height:${size}px`;
    const initial = escapeHtml(((c.name || '').trim()[0] || '?').toUpperCase());
    const fallback = `<span class="rounded-full bg-slate-100 dark:bg-white/10 text-slate-500 dark:text-slate-300 flex items-center justify-center flex-shrink-0 text-xs font-medium" style="${px}">${initial}</span>`;
    if (!c.avatar) return fallback;
    return `<img src="${escapeHtml(c.avatar)}" alt="" referrerpolicy="no-referrer" class="rounded-full object-cover flex-shrink-0" style="${px}"
        onerror="this.outerHTML=this.dataset.fallback" data-fallback="${escapeHtml(fallback)}">`;
}

function _channelGuestSettingsHTML(guest) {
    const tools = guest.tools || [];
    const chips = SHARE_TOOLS.map(tool =>
        `<button type="button" class="share-tool${tools.includes(tool.id) ? ' is-on' : ''}" data-guest-tool="${tool.id}">
            <i class="fas ${tool.icon}"></i>${escapeHtml(t('shares_tool_' + tool.id))}
        </button>`).join('');
    return `<div class="intg-guest-set">
        <div>
            <div class="intg-guest-label">${escapeHtml(t('channel_access_guest_tools'))}${_tipIcon('channel_access_guest_tools_tip')}</div>
            <div class="flex flex-wrap gap-2">${chips}</div>
        </div>
        <div>
            <div class="intg-guest-label">${escapeHtml(t('channel_access_guest_daily'))}${_tipIcon('channel_access_guest_daily_tip')}</div>
            <div class="share-input-unit w-40">
                <input id="channel-access-daily" type="number" min="1" max="100000" step="1" class="share-input"
                    value="${Number(guest.daily_messages) || ''}" placeholder="${_attr(t('channel_access_guest_daily_none'))}">
                <span>${escapeHtml(t('shares_quota_unit'))}</span>
            </div>
        </div>
    </div>`;
}

function renderChannelAccess(data) {
    if (!_chAccess) return;
    _chAccess.data = data;
    const admins = data.admins || [];
    const mode = data.others || '';

    const option = (value, title, desc, extra) => `
        <div class="intg-mode${mode === value ? ' is-active' : ''}" data-mode="${value}">
            <span class="intg-mode-dot"></span>
            <div class="intg-mode-body">
                <div class="intg-mode-title">${escapeHtml(title)}</div>
                <div class="intg-mode-desc">${escapeHtml(desc)}</div>
                ${extra || ''}
            </div>
        </div>`;
    document.getElementById('channel-access-modes').innerHTML =
        option('', t('channel_access_mode_all'), t('channel_access_mode_all_desc'))
        + option('blocked', t('channel_access_mode_admins'), t('channel_access_mode_admins_desc'))
        + option('guest', t('channel_access_mode_guest'), t('channel_access_mode_guest_desc'),
            mode === 'guest' ? _channelGuestSettingsHTML(data.guest || {}) : '');
    const daily = document.getElementById('channel-access-daily');
    if (daily) {
        daily.addEventListener('change', () => {
            const text = daily.value.trim();
            const value = Number(text);
            if (text && (!Number.isInteger(value) || value < 1)) {
                _wsToast(t('channel_access_guest_daily_invalid'));
                daily.value = (data.guest || {}).daily_messages || '';
                return;
            }
            _saveChannelGuest({daily_messages: text ? value : null});
        });
        daily.addEventListener('keydown', e => { if (e.key === 'Enter') daily.blur(); });
    }

    document.getElementById('channel-access-admin-block').classList.toggle('hidden', !mode);
    document.getElementById('channel-access-admins').innerHTML = admins.length
        ? `<div class="intg-list">${admins.map((a, i) => `<div class="intg-row !cursor-default">
                ${contactAvatarHTML(a, 32)}
                <div class="intg-main">
                    <div class="intg-name"><span>${escapeHtml(a.name || a.id)}</span></div>
                    ${a.name ? `<span class="intg-sub"><span class="mono">${escapeHtml(a.id)}</span></span>` : ''}
                </div>
                <button type="button" class="share-icon-btn" data-remove="${i}" data-tip-float
                    data-tooltip="${_attr(t('channel_access_remove'))}"><i class="fas fa-xmark text-sm"></i></button>
            </div>`).join('')}</div>`
        : `<p class="intg-note-inline">${escapeHtml(t('channel_access_no_admin'))}</p>`;
}

function _onChannelAccessMode(e) {
    if (!_chAccess || !_chAccess.data) return;
    const tool = e.target.closest('[data-guest-tool]');
    if (tool) {
        const tools = ((_chAccess.data.guest || {}).tools || []).slice();
        const i = tools.indexOf(tool.dataset.guestTool);
        if (i >= 0) tools.splice(i, 1);
        else tools.push(tool.dataset.guestTool);
        return _saveChannelGuest({tools});
    }
    if (e.target.closest('.intg-guest-set')) return;
    const el = e.target.closest('[data-mode]');
    const data = _chAccess.data;
    if (!el || el.dataset.mode === (data.others || '')) return;
    const others = el.dataset.mode;
    // Restricting with no admin would lock everyone out, the owner included.
    if (others && !(data.admins || []).length) {
        _chAccess.pending = {others};
        return openChannelAdminDialog(true);
    }
    _applyChannelOthers(others);
}

// Saves run one after another and only the last one redraws, so quick edits
// in a row neither race on the server nor undo each other on screen.
function _applyChannelOthers(others, guest) {
    const access = _chAccess;
    const seq = access.saveSeq = (access.saveSeq || 0) + 1;
    const save = () => _channelAccessCall('access_set_others', guest ? {others, guest} : {others})
        .then(data => { if (seq === access.saveSeq) renderChannelAccess(data); })
        .catch(e => { _wsToast(e.message); _channelAccessCall('access_get').then(renderChannelAccess); });
    access.saving = (access.saving || Promise.resolve()).then(save);
    return access.saving;
}

// Applied locally first: leaving the count box for a tool chip saves both.
function _saveChannelGuest(change) {
    const data = _chAccess.data;
    data.guest = Object.assign({}, data.guest || {}, change);
    return _applyChannelOthers(data.others || '', data.guest);
}

function removeChannelAdmin(index) {
    const a = ((_chAccess && _chAccess.data && _chAccess.data.admins) || [])[index];
    if (!a) return;
    const remove = () => _channelAccessCall('access_set_admin', {id: a.id, admin: false})
        .then(renderChannelAccess).catch(e => _wsToast(e.message));
    if (_chAccess.data.admins.length > 1 || !_chAccess.data.others) return remove();
    showConfirmDialog({
        title: t('channel_access_remove'), message: t('channel_access_remove_last'),
        okText: t('channel_access_remove'), cancelText: t('channels_cancel'), tone: 'danger', onConfirm: remove,
    });
}

// Where to send the code, for the apps whose private chat is easy to miss.
function adminCodeTipKey(chName) {
    return chName === 'telegram' || chName === 'discord' ? `channel_admin_code_tip_${chName}` : 'channel_admin_code_tip';
}

// Add an admin: a one-time code the person sends the bot privately proves the
// account is theirs; someone who already messaged it can also be picked.
function openChannelAdminDialog(needed) {
    if (!_chAccess) return;
    const overlay = document.getElementById('channel-admin-overlay');
    if (!overlay._bound) {
        overlay._bound = true;
        overlay.addEventListener('click', e => { if (e.target === overlay) closeChannelAdminDialog(); });
        document.getElementById('channel-admin-copy').onclick = () => {
            const code = document.getElementById('channel-admin-code').textContent;
            copyToClipboard(code).then(() => _wsToast(t('channel_admin_copied'))).catch(() => {});
        };
        document.getElementById('channel-admin-pick').addEventListener('click', e => {
            const row = e.target.closest('[data-pick]');
            const c = row && (overlay._candidates || [])[Number(row.dataset.pick)];
            if (c) _addChannelAdmin(c.id, c.name || '');
        });
    }
    document.getElementById('channel-admin-code-tip').textContent = t(adminCodeTipKey(_chAccess.chName));
    const need = document.getElementById('channel-admin-need');
    need.textContent = t({ new: 'channel_access_new_bot', new_guest: 'channel_access_new_bot_guest' }[needed]
        || 'channel_access_need_admin');
    need.classList.toggle('hidden', !needed);

    const data = _chAccess.data || {};
    const suggested = data.suggested;
    const people = (data.contacts || []).filter(c => !suggested || c.id !== suggested.id);
    const candidates = (suggested ? [Object.assign({}, suggested, {owner: true})] : []).concat(people);
    overlay._candidates = candidates;
    const pick = document.getElementById('channel-admin-pick');
    pick.classList.toggle('hidden', !candidates.length);
    document.getElementById('channel-admin-pick-empty').classList.toggle('hidden', candidates.length > 0);
    pick.innerHTML = candidates.map((c, i) => {
        // An owner known only by id reads as "App owner", the id below.
        const name = c.name || (c.owner ? t('channel_access_owner_tag') : c.id);
        const chip = c.owner && c.name ? `<span class="intg-chip">${escapeHtml(t('channel_access_owner_tag'))}</span>` : '';
        const sub = name !== c.id ? `<span class="intg-sub"><span class="mono">${escapeHtml(c.id)}</span></span>` : '';
        return `<div class="intg-row" data-pick="${i}">
            ${contactAvatarHTML(c, 32)}
            <div class="intg-main">
                <div class="intg-name"><span>${escapeHtml(name)}</span>${chip}</div>
                ${sub}
            </div>
            <span class="text-xs text-primary-500 flex-shrink-0">${escapeHtml(t('channel_access_add'))}</span>
        </div>`;
    }).join('');

    overlay.classList.remove('hidden');
    _startChannelClaim();
}

function closeChannelAdminDialog() {
    const overlay = document.getElementById('channel-admin-overlay');
    if (_chAccess) {
        if (_chAccess.poll) clearInterval(_chAccess.poll);
        _chAccess.poll = null;
        _chAccess.pending = null;
    }
    if (!overlay || overlay.classList.contains('hidden')) return;
    overlay.classList.add('hidden');
}

async function _startChannelClaim() {
    const code = document.getElementById('channel-admin-code');
    const status = document.getElementById('channel-admin-status');
    code.textContent = '/claim ······';
    status.textContent = '';
    if (_chAccess.poll) clearInterval(_chAccess.poll);
    try {
        const claim = await _channelAccessCall('access_claim');
        if (document.getElementById('channel-admin-overlay').classList.contains('hidden')) return;
        code.textContent = `/claim ${claim.code}`;
        status.innerHTML = `<i class="fas fa-spinner fa-spin mr-1.5"></i>${escapeHtml(t('channel_admin_code_wait')
            .replace('{minutes}', String(Math.round(claim.expires_in / 60))))}`;
        _chAccess.poll = setInterval(async () => {
            if (!_chAccess || !_chAccess.poll) return;
            try {
                const s = await _channelAccessCall('access_claim_status');
                if (s.claimed_by) {
                    _onChannelAdminAdded(s.claimed_by.name || s.claimed_by.id, await _channelAccessCall('access_get'));
                } else if (!s.pending) {
                    clearInterval(_chAccess.poll);
                    _chAccess.poll = null;
                    status.innerHTML = `${escapeHtml(t('channel_access_claim_expired'))}
                        <button type="button" class="text-primary-500 hover:text-primary-600 ml-1 cursor-pointer">${escapeHtml(t('channel_admin_code_renew'))}</button>`;
                    status.querySelector('button').onclick = _startChannelClaim;
                }
            } catch (e) { /* keep polling */ }
        }, 2000);
    } catch (e) {
        status.textContent = e.message;
    }
}

function _addChannelAdmin(id, name) {
    _channelAccessCall('access_set_admin', {id, admin: true, name})
        .then(data => _onChannelAdminAdded(name || id, data))
        .catch(e => _wsToast(e.message));
}

function _onChannelAdminAdded(name, data) {
    if (!_chAccess) return;
    const pending = _chAccess.pending;
    closeChannelAdminDialog();
    _wsToast(t('channel_access_claimed').replace('{name}', name));
    renderChannelAccess(data);
    if (pending) _applyChannelOthers(pending.others);
}

// =====================================================================
// Users: everyone the instance has met, across channels and guest pages
// =====================================================================
let _contactsState = {source: '', query: '', rows: [], sources: [], profiles: [], bots: {}, timer: null};

function _contactSourceLabel(source) {
    if (source === 'web') return t('contacts_source_web');
    const ch = channelsData.find(c => c.name === source);
    return ch ? channelLabel(ch) : source;
}

function loadContactsView() {
    const query = document.getElementById('contacts-query');
    if (!query._bound) {
        query._bound = true;
        query.addEventListener('input', () => {
            clearTimeout(_contactsState.timer);
            _contactsState.timer = setTimeout(() => { _contactsState.query = query.value; fetchContacts(); }, 300);
        });
    }
    fetchContacts();
}

async function fetchContacts() {
    try {
        const res = await fetch('/api/channels', { method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({action: 'contacts_list', source: _contactsState.source, query: _contactsState.query}) });
        const data = await res.json();
        if (data.status !== 'success') throw new Error(data.message);
        _contactsState.rows = data.contacts || [];
        _contactsState.sources = data.sources || [];
        _contactsState.profiles = data.profiles || [];
        _contactsState.bots = data.bots || {};
        renderContacts();
    } catch (e) {
        _wsToast(e.message || t('channels_save_error'));
    }
}

function renderContacts() {
    // Every source there is, not just those in the filtered rows.
    const sources = Array.from(new Set(channelRenderList().map(c => c.name).concat(
        _contactsState.sources, _contactsState.source ? [_contactsState.source] : [])));
    initDropdown(document.getElementById('contacts-source'),
        [{value: '', label: t('contacts_source_all')}].concat(sources.map(s => ({value: s, label: _contactSourceLabel(s)}))),
        _contactsState.source, v => { _contactsState.source = v; fetchContacts(); });

    const list = document.getElementById('contacts-list');
    const rows = _contactsState.rows;
    if (!rows.length) {
        list.innerHTML = `<p class="text-sm text-slate-400 dark:text-slate-500 py-10 text-center">${escapeHtml(t('contacts_empty'))}</p>`;
        return;
    }
    if (!list._bound) {
        list._bound = true;
        list.addEventListener('click', e => {
            const row = e.target.closest('[data-index]');
            if (row) openContactEditor(Number(row.dataset.index));
        });
    }
    list.innerHTML = rows.map((c, i) => {
        const name = c.name || _contactDefaultName(c);
        const tag = text => `<span class="flex-shrink-0 text-[11px] px-1.5 py-0.5 rounded bg-slate-100 dark:bg-white/10 text-slate-500 dark:text-slate-400">${escapeHtml(text)}</span>`;
        const badge = c.member ? tag(`${t('members_role_member')} · ${c.member.name}`) : c.role === 'admin' ? tag(t('contacts_admin')) : (c.kind === 'group' ? tag(t('contacts_group')) : '');
        // Under a name the owner gave, the one the channel reports.
        const reported = c.alias && c.channel_name && c.channel_name !== c.alias ? c.channel_name : '';
        return `<div class="flex items-center gap-3 px-4 py-3 cursor-pointer hover:bg-slate-50 dark:hover:bg-white/[.03] transition-colors" data-index="${i}">
            ${contactAvatarHTML(c, 32)}
            <div class="flex-1 min-w-0">
                <div class="flex items-center gap-2 min-w-0">
                    <span class="text-sm text-slate-700 dark:text-slate-200 truncate">${escapeHtml(name)}</span>${badge}
                </div>
                <div class="text-xs text-slate-400 dark:text-slate-500 truncate">${escapeHtml(_contactWhere(c, reported))}${_contactOneId(c) ? ` · <span class="font-mono">${escapeHtml(c.id)}</span>` : ''}</div>
            </div>
            <div class="text-xs text-slate-400 dark:text-slate-500 text-right whitespace-nowrap">
                <div>${c.messages ? escapeHtml(t('contacts_messages').replace('{n}', c.messages)) : ''}</div>
                <div>${escapeHtml(boardRelTime(c.last_seen))}</div>
            </div>
        </div>`;
    }).join('');
}

// The name a contact falls back to when neither the owner nor the channel named it.
function _contactDefaultName(c) {
    return c.channel_type === 'web' ? t('contacts_web_visitor').replace('{id}', c.id.slice(-6)) : c.id;
}

function _contactWhere(c, reported) {
    const web = c.channel_type === 'web';
    const parts = [web ? t('contacts_source_web') : _contactSourceLabel(c.channel_type)];
    if (reported) parts.push(reported);
    if (web) {
        const page = _contactsState.profiles.find(p => p.slug === c.instance_id);
        parts.push(page ? page.name : c.instance_id);
    } else {
        const bots = _contactAccounts(c).map(a => a.instance_id).filter(id => id && id !== c.channel_type);
        if (bots.length) parts.push(bots.map(_contactBotName).join(', '));
    }
    return parts.join(' · ');
}

// One person or group may have met several bots, under one id or one per bot.
function _contactAccounts(c) {
    return c.accounts && c.accounts.length ? c.accounts : [{ instance_id: c.instance_id, id: c.id }];
}

function _contactOneId(c) {
    return _contactAccounts(c).every(a => a.id === c.id);
}

function _contactBotName(instanceId) {
    return _contactsState.bots[instanceId] || instanceId;
}

// The owner's own name and avatar for a contact, shown instead of the channel's.
let _contactEdit = null;  // {c, avatar}

function openContactEditor(index) {
    const c = _contactsState.rows[index];
    if (!c) return;
    const overlay = document.getElementById('contact-edit-overlay');
    const input = document.getElementById('contact-edit-name');
    if (!overlay._bound) {
        overlay._bound = true;
        overlay.addEventListener('click', e => { if (e.target === overlay) closeContactEditor(); });
        const file = document.getElementById('contact-edit-file');
        document.getElementById('contact-edit-upload').onclick = () => file.click();
        file.onchange = () => {
            const picked = file.files[0];
            file.value = '';
            if (picked) _pickContactAvatar(picked);
        };
        document.getElementById('contact-edit-reset').onclick = () => {
            _contactEdit.avatar = '';
            _renderContactEditAvatar();
        };
        input.addEventListener('input', _renderContactEditAvatar);
        input.addEventListener('keydown', e => { if (e.key === 'Enter') saveContactEditor(); });
    }
    _contactEdit = { c, avatar: c.alias_avatar || '' };
    input.value = c.alias || '';
    input.placeholder = c.channel_name || _contactDefaultName(c);
    document.getElementById('contact-edit-meta').innerHTML = (_contactOneId(c)
        ? [`${_contactWhere(c)} · ${c.id}`]
        : _contactAccounts(c).map(a => `${_contactBotName(a.instance_id)} · ${a.id}`)
    ).map(line => `<span class="block break-all">${escapeHtml(line)}</span>`).join('');
    _renderContactEditAvatar();
    _initContactEditMember(c);
    overlay.classList.remove('hidden');
    setTimeout(() => input.focus(), 30);
}

// Which member this person is: nobody, an existing one, or a new account made
// after saving.
async function _initContactEditMember(c) {
    const field = document.getElementById('contact-edit-member-field');
    // Linking someone's account without their code is the owner's to do.
    const linkable = c.kind === 'user' && c.channel_type !== 'web' && (!account || account.role === 'owner');
    field.classList.toggle('hidden', !linkable);
    if (!linkable) return;
    const edit = _contactEdit;
    edit.member = c.member ? c.member.id : '';
    await loadMembers();
    if (_contactEdit !== edit) return;
    const people = membersList.filter(m => !m.disabled || m.id === edit.member);
    initDropdown(document.getElementById('contact-edit-member'), [
        { value: '', label: t('contacts_member_none') },
        { value: 'new', label: t('contacts_member_new') },
        ...people.map(m => ({ value: m.id, label: m.name })),
    ], edit.member, v => { edit.member = v; });
}

async function _saveContactMember({ c, member }) {
    const now = c.member ? c.member.id : '';
    if (member === undefined || member === now || member === 'new') return;
    if (member) await _membersFetch(`/${member}/identities`, 'POST', { instance_id: c.instance_id, id: c.id });
    else await _membersFetch(`/${now}/identities/${c.member.identity_id}`, 'DELETE');
}

function closeContactEditor() {
    document.getElementById('contact-edit-overlay').classList.add('hidden');
    _contactEdit = null;
}

function _renderContactEditAvatar() {
    if (!_contactEdit) return;
    const { c, avatar } = _contactEdit;
    const name = document.getElementById('contact-edit-name').value.trim() || c.channel_name || '';
    document.getElementById('contact-edit-avatar').innerHTML = contactAvatarHTML({ name, avatar: avatar || c.channel_avatar }, 56);
    document.getElementById('contact-edit-reset').classList.toggle('hidden', !avatar);
}

// Crop to a square and shrink to 128px, small enough to keep in the database.
function squareAvatar(file) {
    return new Promise((resolve, reject) => {
        const fail = () => reject(new Error(t('contacts_avatar_type')));
        if (!/^image\/(png|jpeg|webp)$/.test(file.type)) return fail();
        const url = URL.createObjectURL(file);
        const img = new Image();
        img.onload = () => {
            URL.revokeObjectURL(url);
            const size = 128;
            const side = Math.min(img.naturalWidth, img.naturalHeight);
            const canvas = document.createElement('canvas');
            canvas.width = canvas.height = size;
            const ctx = canvas.getContext('2d');
            ctx.fillStyle = '#fff';
            ctx.fillRect(0, 0, size, size);
            ctx.drawImage(img, (img.naturalWidth - side) / 2, (img.naturalHeight - side) / 2, side, side, 0, 0, size, size);
            resolve(canvas.toDataURL('image/jpeg', 0.86));
        };
        img.onerror = () => {
            URL.revokeObjectURL(url);
            fail();
        };
        img.src = url;
    });
}

function _pickContactAvatar(file) {
    squareAvatar(file).then(avatar => {
        if (!_contactEdit) return;
        _contactEdit.avatar = avatar;
        _renderContactEditAvatar();
    }).catch(err => _wsToast(err.message));
}

async function saveContactEditor() {
    const edit = _contactEdit;
    if (!edit) return;
    const btn = document.getElementById('contact-edit-save');
    btn.disabled = true;
    try {
        const res = await fetch('/api/channels', { method: 'POST', headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({action: 'contacts_set_alias', instance_id: edit.c.instance_id, id: edit.c.id, kind: edit.c.kind,
                name: document.getElementById('contact-edit-name').value.trim(), avatar: edit.avatar}) });
        const data = await res.json();
        if (data.status !== 'success') throw new Error(data.message || t('channels_save_error'));
        await _saveContactMember(edit);
        const name = document.getElementById('contact-edit-name').value.trim() || edit.c.channel_name;
        closeContactEditor();
        fetchContacts();
        if (edit.member === 'new') {
            openMemberCreateForm({ ...edit.c, name, avatar: edit.avatar || edit.c.channel_avatar });
        }
    } catch (e) {
        _wsToast(e.message || t('channels_save_error'));
    } finally {
        btn.disabled = false;
    }
}

// One multi-select per channel, same idea as creating a team in the chat
// history: pick a set of Agents; the first pick is the owner (receives every
// message and can delegate), the rest are teammates. An ordered list, so the
// first checked stays the owner. Empty = follow the default Agent, solo.
let _channelTeam = {};  // iid -> ordered [ownerId, ...memberIds]

function initChannelTeam(ch) {
    const iid = ch.iid || ch.name;
    if (!multiAgentMode()) return;
    const box = document.getElementById(`ch-members-${iid}`);
    if (!box) return;
    _channelTeam[iid] = _channelTeamIds(ch);
    box.dataset.channelName = ch.name;
    renderChannelTeam(iid);
    if (!box._ddBound) {
        box.querySelector('.cfg-dropdown-selected').addEventListener('click', (e) => {
            e.stopPropagation();
            document.querySelectorAll('.cfg-dropdown.open').forEach(d => { if (d !== box) d.classList.remove('open'); });
            box.classList.toggle('open');
        });
        box._ddBound = true;
    }
}

function renderChannelTeam(iid) {
    const box = document.getElementById(`ch-members-${iid}`);
    if (!box) return;
    const team = _channelTeam[iid] || [];
    const ownerId = team.find(id => !(findAgent(id) || {}).engine) || '';
    const agents = enabledAgents();
    const chosen = team.map(id => findAgent(id)).filter(Boolean);

    const faces = box.querySelector('.cfg-dropdown-faces');
    const textEl = box.querySelector('.cfg-dropdown-text');
    const MAX_FACES = 3;
    if (chosen.length) {
        // Trigger: up to MAX_FACES avatars; any beyond that become a "+N" pill
        // so the count always matches how many are hidden, never the total.
        const shown = chosen.slice(0, MAX_FACES);
        const extra = chosen.length - shown.length;
        faces.innerHTML = shown.map(a => agentAvatarHTML(a, 18)).join('')
            + (extra > 0 ? `<span class="cfg-dropdown-more">+${extra}</span>` : '');
        textEl.textContent = chosen[0].name || chosen[0].id;
        textEl.classList.remove('text-slate-400', 'dark:text-slate-500');
    } else {
        // Nothing picked: this channel follows the default Agent. Show it
        // (dim) rather than an empty "none", so the receiver is always clear.
        const def = findAgent(defaultAgentId);
        faces.innerHTML = def ? agentAvatarHTML(def, 18) : '';
        textEl.textContent = def ? (def.name || def.id) : t('channel_team_none');
        textEl.classList.add('text-slate-400', 'dark:text-slate-500');
    }

    // Menu: a checklist. The first-picked carries a small "default" badge so it
    // is clear which Agent receives and delegates. The selected tick is the
    // dropdown's global .active::after, so no per-row tick element is needed.
    const menu = box.querySelector('.cfg-dropdown-menu');
    if (!agents.length) {
        menu.innerHTML = `<div class="cfg-dropdown-item cfg-dropdown-empty">${escapeHtml(t('channel_team_no_candidates'))}</div>`;
        return;
    }
    menu.innerHTML = agents.map(a => {
        const on = team.includes(a.id);
        const isOwner = a.id === ownerId;
        return `<div class="cfg-dropdown-item cfg-dropdown-check${on ? ' active' : ''}"
            onclick="event.stopPropagation(); toggleChannelTeam('${iid}','${a.id}')">
            <span class="cfg-dropdown-item-face">${agentAvatarHTML(a, 20)}</span>
            <span class="cfg-dropdown-label">${escapeHtml(a.name || a.id)}</span>
            ${isOwner ? `<span class="cfg-dropdown-badge">${escapeHtml(t('channel_bound_default'))}</span>` : ''}
        </div>`;
    }).join('');
}

function toggleChannelTeam(iid, agentId) {
    const box = document.getElementById(`ch-members-${iid}`);
    const chName = box ? (box.dataset.channelName || '') : '';
    const team = _channelTeam[iid] || [];
    const i = team.indexOf(agentId);
    if (i === -1) team.push(agentId);       // append: order = pick order
    else team.splice(i, 1);                 // remove; if it was owner, next becomes owner
    // An Agent on an external engine can answer in the team but not own the
    // channel: the first CowAgent pick leads, or the default Agent when none.
    const lead = team.findIndex(id => !(findAgent(id) || {}).engine);
    if (lead > 0) team.unshift(team.splice(lead, 1)[0]);
    _channelTeam[iid] = team;
    renderChannelTeam(iid);
    // Persist: first pick is the owner (empty -> default Agent), rest members.
    const ownerId = lead === -1 ? '' : (team[0] || '');
    const members = ownerId ? team.slice(1) : team.slice();
    bindChannelAgent(chName, ownerId, iid, members);
}

function buildChannelFieldsHtml(chName, fields) {
    let html = '';
    fields.forEach(f => {
        const inputId = `ch-${chName}-${f.key}`;
        let inputHtml = '';
        if (f.type === 'bool') {
            const checked = f.value ? 'checked' : '';
            inputHtml = `<label class="relative inline-flex items-center cursor-pointer">
                <input id="${inputId}" type="checkbox" ${checked} class="sr-only peer" data-field="${f.key}" data-ch="${chName}">
                <div class="w-9 h-5 bg-slate-200 dark:bg-slate-700 peer-checked:bg-primary-400 rounded-full
                            after:content-[''] after:absolute after:top-[2px] after:left-[2px] after:bg-white
                            after:rounded-full after:h-4 after:w-4 after:transition-all peer-checked:after:translate-x-full"></div>
            </label>`;
        } else if (f.type === 'secret') {
            inputHtml = `<input id="${inputId}" type="text" value="${escapeHtml(String(f.value || ''))}"
                data-field="${f.key}" data-ch="${chName}" data-masked="${f.value ? '1' : ''}"
                class="w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-600
                       bg-slate-50 dark:bg-white/5 text-sm text-slate-800 dark:text-slate-100
                       focus:outline-none focus:border-primary-500 font-mono transition-colors
                       ${f.value ? 'cfg-key-masked' : ''}"
                placeholder="${escapeHtml(f.label)}">`;
        } else {
            const inputType = f.type === 'number' ? 'number' : 'text';
            inputHtml = `<input id="${inputId}" type="${inputType}" value="${escapeHtml(String(f.value ?? f.default ?? ''))}"
                data-field="${f.key}" data-ch="${chName}"
                class="w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-slate-600
                       bg-slate-50 dark:bg-white/5 text-sm text-slate-800 dark:text-slate-100
                       focus:outline-none focus:border-primary-500 font-mono transition-colors"
                placeholder="${escapeHtml(f.label)}">`;
        }
        html += `<div>
            <label class="block text-sm font-medium text-slate-600 dark:text-slate-400 mb-1.5">${escapeHtml(f.label)}</label>
            ${inputHtml}
        </div>`;
    });
    return html;
}

function bindSecretFieldEvents(container) {
    container.querySelectorAll('input[data-masked="1"]').forEach(inp => {
        inp.addEventListener('focus', function() {
            if (this.dataset.masked === '1') {
                this.value = '';
                this.dataset.masked = '';
                this.classList.remove('cfg-key-masked');
            }
        });
    });
}

function showChannelStatus(chName, msgKey, isError) {
    const el = document.getElementById(`ch-status-${chName}`);
    if (!el) return;
    el.textContent = t(msgKey);
    el.classList.toggle('text-red-500', !!isError);
    el.classList.toggle('text-primary-500', !isError);
    el.classList.remove('opacity-0');
    setTimeout(() => el.classList.add('opacity-0'), 2500);
}

function saveChannelConfig(chName, instanceId) {
    // instanceId keys the DOM (per-instance channels); falls back to the
    // channel name for legacy single-instance ones.
    const iid = instanceId || chName;
    const card = document.getElementById(`channel-card-${iid}`);
    if (!card) return;

    const updates = {};
    card.querySelectorAll('input[data-ch="' + iid + '"]').forEach(inp => {
        const key = inp.dataset.field;
        if (inp.type === 'checkbox') {
            updates[key] = inp.checked;
        } else {
            if (inp.dataset.masked === '1') return;
            updates[key] = inp.value;
        }
    });

    const btn = document.getElementById(`ch-save-${iid}`);
    if (btn) btn.disabled = true;

    fetch('/api/channels', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action: 'save', channel: chName, instance_id: instanceId || '', config: updates })
    })
    .then(r => r.json())
    .then(data => {
        if (data.status === 'success') {
            showChannelStatus(iid, data.restarted ? 'channels_restarted' : 'channels_saved', false);
        } else {
            showChannelStatus(iid, 'channels_save_error', true);
        }
    })
    .catch(() => showChannelStatus(iid, 'channels_save_error', true))
    .finally(() => { if (btn) btn.disabled = false; });
}

// A minimal single-input dialog, used for renaming a channel instance. Mirrors
// showConfirmDialog's lifecycle so it themes and closes the same way.
function showRenameDialog({ title, value, okText, cancelText, onConfirm, maxLength = 40 }) {
    const overlay = document.getElementById('rename-dialog-overlay');
    if (!overlay) return;
    const titleEl = overlay.querySelector('h3');
    const input = document.getElementById('rename-dialog-input');
    const okBtn = document.getElementById('rename-dialog-ok');
    const cancelBtn = document.getElementById('rename-dialog-cancel');
    if (titleEl && title) titleEl.textContent = title;
    if (okText) okBtn.textContent = okText;
    if (cancelText) cancelBtn.textContent = cancelText;
    input.maxLength = maxLength;
    input.value = value || '';

    function cleanup() {
        overlay.classList.add('hidden');
        okBtn.removeEventListener('click', onOk);
        cancelBtn.removeEventListener('click', onCancel);
        overlay.removeEventListener('click', onOverlayClick);
        input.removeEventListener('keydown', onKey);
    }
    function onOk() { const v = input.value.trim(); cleanup(); if (onConfirm) onConfirm(v); }
    function onCancel() { cleanup(); }
    function onOverlayClick(e) { if (e.target === overlay) cleanup(); }
    function onKey(e) {
        // Ignore Enter while an IME is composing (e.g. picking a Chinese
        // candidate), otherwise confirming a candidate would submit the dialog.
        // keyCode 229 is the legacy signal for "still composing".
        if (e.isComposing || e.keyCode === 229) return;
        if (e.key === 'Enter') onOk();
        else if (e.key === 'Escape') onCancel();
    }

    okBtn.addEventListener('click', onOk);
    cancelBtn.addEventListener('click', onCancel);
    overlay.addEventListener('click', onOverlayClick);
    input.addEventListener('keydown', onKey);
    overlay.classList.remove('hidden');
    setTimeout(() => { input.focus(); input.select(); }, 30);
}

function renameChannelInstance(chName, instanceId) {
    const inst = (channelInstancesView || []).find(i => i.instance_id === instanceId);
    const current = inst ? (inst.instance_name || '') : '';
    showRenameDialog({
        title: t('channel_rename'),
        value: current,
        okText: t('channels_save'),
        cancelText: t('channels_cancel'),
        onConfirm: (newName) => {
            fetch('/api/channels', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ action: 'rename', channel: chName, instance_id: instanceId, name: newName })
            })
            .then(r => r.json())
            .then(data => { if (data.status === 'success') loadChannelsView(); })
            .catch(() => {});
        }
    });
}

function disconnectChannel(chName, instanceId) {
    showConfirmDialog({
        title: t('channels_disconnect'),
        message: t('channels_disconnect_confirm'),
        okText: t('channels_disconnect'),
        cancelText: t('channels_cancel'),
        tone: 'danger',
        onConfirm: () => {
            fetch('/api/channels', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ action: 'disconnect', channel: chName, instance_id: instanceId || '' })
            })
            .then(r => r.json())
            .then(data => {
                // Surface a rejected disconnect instead of leaving the dialog
                // as if nothing happened.
                if (data.status !== 'success') return _wsToast(data.message || t('channels_disconnect_error'));
                if (_chDetail) closeChannelDetail(); else loadChannelsView();
            })
            .catch(() => _wsToast(t('channels_disconnect_error')));
        }
    });
}
