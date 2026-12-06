/* Conversation records: every session of the instance, whichever Agent,
   channel or guest page it came through, read back as a chat or as the trace
   of what the Agent did, and deleted one by one, in bulk or by idle time.
   These are classic scripts sharing one global scope; see
   channel/web/README.md before changing the load order. Uses channels.js
   (channelsData, channelLabel, contactAvatarHTML, CHANNEL_BRAND_ICONS) and
   agents.js (agentAvatarHTML) at call time. */

const REC_PAGE = 50;
const REC_TURNS_PAGE = 20;
// Dropdown values for "every Agent" and the default Agent, whose rows carry "".
// An empty agent_id asks for every Agent; leaving it out would make the
// console's fetch wrapper fill in the selected one.
const REC_AGENT_ALL = '';

let recState = {
    source: '', agent: REC_AGENT_ALL, query: '', limit: REC_PAGE,
    rows: [], total: 0, hasMore: false, sources: [], agents: [],
    selected: new Set(), current: null, tab: 'chat',
    turns: [], page: 1, turnsMore: false, summary: null,
    timer: null, metaLoaded: false, seq: 0,
};

function recKey(item) {
    return [item.store, item.store === 'guest' ? item.slug : item.agent_id, item.session_id].join('|');
}

function recSourceLabel(source) {
    if (source === 'console') return t('rec_source_console');
    if (source === 'api') return t('rec_source_api');
    if (source === 'guest') return t('rec_source_guest');
    const ch = (typeof channelsData !== 'undefined' ? channelsData : []).find(c => c.name === source);
    return ch ? channelLabel(ch) : source;
}

function recSourceIcon(source) {
    if (source === 'console') return 'fas fa-desktop';
    if (source === 'api') return 'fas fa-code';
    if (source === 'guest') return 'fas fa-globe';
    const ch = (typeof channelsData !== 'undefined' ? channelsData : []).find(c => c.name === source);
    return ch ? channelIconClass(ch) : 'fas fa-comment';
}

function recFmtMs(ms) {
    if (ms == null) return '';
    if (ms < 1000) return `${Math.round(ms)}ms`;
    if (ms < 60000) return `${(ms / 1000).toFixed(1)}s`;
    const m = Math.floor(ms / 60000);
    return `${m}m${Math.round((ms % 60000) / 1000)}s`;
}

function recFmtNum(n) {
    n = Number(n) || 0;
    if (n >= 1e6) return `${(n / 1e6).toFixed(n >= 1e7 ? 0 : 1)}M`;
    if (n >= 1e4) return `${(n / 1e3).toFixed(n >= 1e5 ? 0 : 1)}k`;
    return n.toLocaleString();
}

function recTime(sec) {
    return sec ? formatTime(new Date(sec * 1000)) : '';
}

// =====================================================================
// List
// =====================================================================
function loadRecordsView() {
    const input = document.getElementById('rec-search-input');
    if (!input._bound) {
        input._bound = true;
        input.addEventListener('input', () => {
            clearTimeout(recState.timer);
            recState.timer = setTimeout(() => {
                recState.query = input.value.trim();
                recState.limit = REC_PAGE;
                fetchRecords();
            }, 300);
        });
        document.getElementById('rec-list').addEventListener('click', _recListClick);
    }
    input.value = recState.query;
    recEnsureChannels(() => { renderRecordsFilters(); renderRecordsList(); });
    fetchRecords();
}

/** Channel names come with the integrations list; fetch it once if that
    view has not, and redraw with ``onLoad``. The views work without them. */
function recEnsureChannels(onLoad) {
    if (typeof channelsData === 'undefined' || channelsData.length) return;
    fetch('/api/channels').then(r => r.json()).then(data => {
        if (data.status !== 'success' || channelsData.length) return;
        channelsData = data.channels || [];
        onLoad();
    }).catch(() => {});
}

/** Open the records view filtered to one person, from the users list. */
function openRecordsFor(query) {
    recState.query = query || '';
    recState.source = '';
    recState.limit = REC_PAGE;
    navigateTo('monitor', 'records');
}

function fetchRecords() {
    const seq = ++recState.seq;
    const qs = new URLSearchParams({ source: recState.source, q: recState.query, limit: recState.limit });
    qs.set('agent_id', recState.agent);
    if (!recState.metaLoaded) qs.set('meta', '1');
    const list = document.getElementById('rec-list');
    if (!recState.rows.length) list.innerHTML = `<div class="rec-empty"><i class="fas fa-spinner fa-spin"></i></div>`;
    return fetch(`/api/records?${qs}`).then(r => r.json()).then(data => {
        if (seq !== recState.seq) return;
        if (data.status !== 'success') throw new Error(data.message || '');
        recState.rows = data.records || [];
        recState.total = data.total || 0;
        recState.hasMore = !!data.has_more;
        if (data.sources) {
            recState.sources = data.sources;
            recState.agents = data.agents || [];
            recState.metaLoaded = true;
        }
        const keys = new Set(recState.rows.map(recKey));
        recState.selected.forEach(k => { if (!keys.has(k)) recState.selected.delete(k); });
        renderRecordsFilters();
        renderRecordsList();
    }).catch(err => {
        if (seq === recState.seq) list.innerHTML = `<div class="rec-empty text-red-400">${escapeHtml(err.message || 'Error')}</div>`;
    });
}

function renderRecordsFilters() {
    const sources = recState.sources.slice();
    if (recState.source && !sources.includes(recState.source)) sources.push(recState.source);
    initDropdown(document.getElementById('rec-source'),
        [{ value: '', label: t('rec_source_all') }].concat(sources.map(s => ({ value: s, label: recSourceLabel(s) }))),
        recState.source, v => { recState.source = v; recState.limit = REC_PAGE; fetchRecords(); });

    const agentEl = document.getElementById('rec-agent');
    const multi = recState.agents.length > 1;
    agentEl.classList.toggle('hidden', !multi);
    if (!multi) return;
    initDropdown(agentEl,
        [{ value: REC_AGENT_ALL, label: t('rec_agent_all') }].concat(recState.agents.map(a => ({
            value: a.id, label: a.name || a.id, agent: a,
        }))),
        recState.agent, v => { recState.agent = v; recState.limit = REC_PAGE; fetchRecords(); },
        { withAvatar: true });
}

function _recTitle(item) {
    const person = item.person;
    return item.title || (person && person.name) || t('rec_untitled');
}

function _recRowHTML(item) {
    const key = recKey(item);
    const person = item.person;
    const active = recState.current && recKey(recState.current) === key;
    const checked = recState.selected.has(key);
    const face = person
        ? contactAvatarHTML(Object.assign({}, person, { name: person.name || person.id }), 32)
        : `<span class="rec-src-face"><i class="${recSourceIcon(item.source)}"></i></span>`;
    const sub = [recSourceLabel(item.source)];
    if (item.instance && item.instance.name && item.instance.name !== recSourceLabel(item.source)) sub.push(item.instance.name);
    if (person && item.title && person.name) sub.push(person.name);
    if (recState.agents.length > 1 && item.agent) sub.push(item.agent.name);
    const tags = [];
    if (item.guest) tags.push(`<span class="rec-tag">${escapeHtml(t('rec_guest'))}</span>`);
    if (item.deleted) tags.push(`<span class="rec-tag">${escapeHtml(t('rec_visitor_deleted'))}</span>`);
    if (item.pinned) tags.push('<i class="fas fa-thumbtack rec-pin"></i>');
    return `<div class="rec-row${active ? ' is-active' : ''}${checked ? ' is-checked' : ''}" data-key="${escapeHtml(key)}">
        <label class="rec-row-check" data-check><input type="checkbox"${checked ? ' checked' : ''}></label>
        ${face}
        <div class="rec-row-main">
            <div class="rec-row-top">
                <span class="rec-row-title">${escapeHtml(_recTitle(item))}</span>
                <span class="rec-row-time">${escapeHtml(boardRelTime(item.last_active))}</span>
            </div>
            <div class="rec-row-sub"><span class="truncate">${escapeHtml(sub.join(' · '))}</span>${tags.join('')}</div>
        </div>
    </div>`;
}

function renderRecordsList() {
    const list = document.getElementById('rec-list');
    if (!recState.rows.length) {
        list.innerHTML = `<div class="rec-empty"><i class="fas fa-inbox"></i><span>${escapeHtml(t('rec_empty'))}</span></div>`;
    } else {
        list.innerHTML = recState.rows.map(_recRowHTML).join('')
            + (recState.hasMore ? `<button class="rec-more-btn" data-more>${escapeHtml(t('rec_load_more'))}</button>` : '');
    }
    _recSyncSelbar();
}

function _recListClick(e) {
    if (e.target.closest('[data-more]')) {
        recState.limit += REC_PAGE;
        fetchRecords();
        return;
    }
    const row = e.target.closest('.rec-row');
    if (!row) return;
    const key = row.dataset.key;
    if (e.target.closest('[data-check]')) {
        if (e.target.tagName !== 'INPUT') return;
        if (e.target.checked) recState.selected.add(key);
        else recState.selected.delete(key);
        row.classList.toggle('is-checked', e.target.checked);
        _recSyncSelbar();
        return;
    }
    const item = recState.rows.find(r => recKey(r) === key);
    if (item) openRecord(item);
}

function _recSyncSelbar() {
    const n = recState.selected.size;
    document.getElementById('rec-selbar').classList.toggle('hidden', !n);
    document.getElementById('rec-sel-count').textContent = t('rec_selected').replace('{n}', n);
    const all = document.getElementById('rec-select-all');
    all.checked = n > 0 && n === recState.rows.length;
    all.indeterminate = n > 0 && n < recState.rows.length;
}

function recSelectAll(on) {
    recState.selected = new Set(on ? recState.rows.map(recKey) : []);
    renderRecordsList();
}

// =====================================================================
// Detail
// =====================================================================
function openRecord(item) {
    recState.current = item;
    recState.page = 1;
    recState.turns = [];
    document.querySelectorAll('#rec-list .rec-row').forEach(el => el.classList.toggle('is-active', el.dataset.key === recKey(item)));
    document.getElementById('rec-detail-empty').classList.add('hidden');
    document.getElementById('rec-detail-body').classList.remove('hidden');
    document.querySelector('#monitor-pane-records .rec-shell').classList.add('is-reading');
    document.getElementById('rec-detail-title').textContent = _recTitle(item);
    const meta = [recSourceLabel(item.source)];
    if (item.instance && item.instance.name) meta.push(item.instance.name);
    if (item.person) meta.push(item.person.name || item.person.id);
    if (item.agent && recState.agents.length > 1) meta.push(item.agent.name);
    meta.push(recTime(item.created_at));
    document.getElementById('rec-detail-meta').textContent = meta.filter(Boolean).join(' · ');
    document.getElementById('rec-summary').innerHTML = '';
    document.getElementById('rec-turns').innerHTML = `<div class="rec-empty"><i class="fas fa-spinner fa-spin"></i></div>`;
    _recLoadTurns();
}

function recCloseDetail() {
    recState.current = null;
    document.querySelector('#monitor-pane-records .rec-shell').classList.remove('is-reading');
    document.getElementById('rec-detail-body').classList.add('hidden');
    document.getElementById('rec-detail-empty').classList.remove('hidden');
    document.querySelectorAll('#rec-list .rec-row.is-active').forEach(el => el.classList.remove('is-active'));
}

function _recLoadTurns(earlier) {
    const item = recState.current;
    if (!item) return Promise.resolve();
    const qs = new URLSearchParams({
        store: item.store, agent_id: item.agent_id || '', slug: item.slug || '',
        session_id: item.session_id, page: recState.page, page_size: REC_TURNS_PAGE,
    });
    return fetch(`/api/records/detail?${qs}`).then(r => r.json()).then(data => {
        if (recState.current !== item) return;
        if (data.status !== 'success') throw new Error(data.message || '');
        recState.turns = earlier ? (data.turns || []).concat(recState.turns) : (data.turns || []);
        recState.turnsMore = !!data.has_more;
        recState.summary = data.summary;
        _recRenderSummary();
        _recRenderTurns(!earlier);
    }).catch(err => {
        document.getElementById('rec-turns').innerHTML = `<div class="rec-empty text-red-400">${escapeHtml(err.message || 'Error')}</div>`;
    });
}

function recLoadEarlier() {
    recState.page += 1;
    const box = document.getElementById('rec-turns');
    const fromBottom = box.scrollHeight - box.scrollTop;
    _recLoadTurns(true).then(() => { box.scrollTop = box.scrollHeight - fromBottom; });
}

function recSetTab(tab) {
    recState.tab = tab;
    document.querySelectorAll('#rec-detail-tabs .board-seg-btn').forEach(b => b.classList.toggle('is-active', b.dataset.recTab === tab));
    _recRenderTurns(true);
}

function _recRenderSummary() {
    const s = recState.summary || {};
    const stat = (label, value) => `<div class="rec-stat">
        <span class="rec-stat-label">${escapeHtml(label)}</span><span class="rec-stat-value">${escapeHtml(value)}</span></div>`;
    const tools = String(s.tool_calls || 0) + (s.tool_errors ? ` · ${t('rec_failed_n').replace('{n}', s.tool_errors)}` : '');
    const parts = [
        stat(t('rec_sum_turns'), String(s.turns || 0)),
        stat('Token', recFmtNum(s.tokens)),
        stat(t('rec_sum_llm'), recFmtMs(s.llm_ms || 0)),
        stat(t('rec_sum_tools'), tools),
    ];
    if (s.models && s.models.length) parts.push(stat(t('rec_sum_models'), s.models.join(', ')));
    document.getElementById('rec-summary').innerHTML = parts.join('');
}

function _recRenderTurns(toBottom) {
    const box = document.getElementById('rec-turns');
    const turns = recState.turns;
    let html = recState.turnsMore
        ? `<button class="rec-more-btn" onclick="recLoadEarlier()">${escapeHtml(t('rec_load_earlier'))}</button>` : '';
    if (!turns.length) {
        html += `<div class="rec-empty"><i class="fas fa-inbox"></i><span>${escapeHtml(t('rec_no_turns'))}</span></div>`;
    } else if (recState.tab === 'trace') {
        if (turns.some(tu => !tu.event && tu.spans.length && tu.start == null)) {
            html += `<div class="rec-hint"><i class="fas fa-circle-info"></i>${escapeHtml(t('rec_no_timing'))}</div>`;
        }
        html += turns.map(_recTraceTurnHTML).join('');
    } else {
        html += turns.map(_recChatTurnHTML).join('');
    }
    box.innerHTML = html;
    if (!box._bound) {
        box._bound = true;
        box.addEventListener('click', _recTurnsClick);
    }
    if (recState.tab === 'chat') applyHighlighting(box);
    if (toBottom) box.scrollTop = box.scrollHeight;
}

function _recEventHTML(turn) {
    const key = turn.event === 'deleted' ? 'shares_logs_event_deleted' : 'shares_logs_event_clear';
    return `<div class="context-divider"><span>${escapeHtml(t(key))} · ${escapeHtml(recTime(turn.created_at))}</span></div>`;
}

function _recStatusHTML(turn) {
    if (!turn.status || turn.status === 'done' || turn.status === 'success') return '';
    const key = { failed: 'rec_status_failed', cancelled: 'rec_status_cancelled', running: 'rec_status_running',
        interrupted: 'rec_status_interrupted' }[turn.status];
    return `<span class="rec-status rec-status-${escapeHtml(turn.status)}">${escapeHtml(key ? t(key) : turn.status)}</span>`;
}

function _recTurnMeta(turn) {
    const meta = [];
    if (turn.ms != null) meta.push(`<span><i class="far fa-clock"></i>${escapeHtml(recFmtMs(turn.ms))}</span>`);
    const tokens = turn.usage && turn.usage.total_tokens;
    if (tokens) meta.push(`<span>${escapeHtml(recFmtNum(tokens))} tokens</span>`);
    return meta.join('');
}

function _recDeleteTurnBtn(turn) {
    if (!recState.current || recState.current.store !== 'main' || turn.seq == null) return '';
    return `<button class="rec-turn-del" data-del-seq="${turn.seq}" data-tooltip="${escapeHtml(t('rec_delete_turn'))}" data-tip-float>
        <i class="fas fa-trash-can"></i></button>`;
}

function _recPre(value) {
    const text = typeof value === 'string' ? value : JSON.stringify(value, null, 2);
    return `<pre class="rec-pre">${escapeHtml(text || '')}</pre>`;
}

function _recChatTurnHTML(turn, index) {
    if (turn.event) return _recEventHTML(turn);
    const tools = turn.spans.filter(s => s.type === 'tool');
    const toolsHTML = tools.length ? `<div class="rec-tools">${tools.map(s => `
        <details class="rec-tool${s.is_error ? ' is-error' : ''}">
            <summary><i class="fas fa-${s.is_error ? 'xmark' : 'check'}"></i><span class="rec-tool-name">${escapeHtml(s.name || 'tool')}</span>
                ${s.ms != null ? `<span class="rec-tool-ms">${escapeHtml(recFmtMs(s.ms))}</span>` : ''}</summary>
            <div class="rec-tool-body">
                <div class="rec-io-label">${escapeHtml(t('rec_args'))}</div>${_recPre(s.args)}
                <div class="rec-io-label">${escapeHtml(t('rec_result'))}</div>${_recPre(s.result)}
            </div>
        </details>`).join('')}</div>` : '';
    const question = turn.display || turn.query;
    const attachments = (turn.attachments || []).map(a => `<span class="share-chip"><i class="fas fa-paperclip"></i>${escapeHtml(String(a))}</span>`).join('');
    const answer = turn.answer
        ? `<div class="rec-a-body markdown-content">${renderMarkdown(turn.answer)}</div>`
        : (turn.error ? `<div class="rec-a-error">${escapeHtml(turn.error)}</div>` : '');
    return `<div class="rec-turn" data-index="${index}">
        ${question ? `<div class="rec-q"><div class="rec-q-bubble">${escapeHtml(question)}</div>
            <div class="rec-q-meta">${escapeHtml(recTime(turn.created_at))}</div>${attachments ? `<div class="rec-q-files">${attachments}</div>` : ''}</div>` : ''}
        <div class="rec-a">
            ${toolsHTML}${answer}
            <div class="rec-a-meta">${_recStatusHTML(turn)}${_recTurnMeta(turn)}${_recDeleteTurnBtn(turn)}</div>
        </div>
    </div>`;
}

function _recSpanLabel(span) {
    if (span.type === 'tool') return `<i class="fas fa-wrench"></i><span>${escapeHtml(span.name || 'tool')}</span>`;
    return `<i class="fas fa-microchip"></i><span>${escapeHtml(span.model || t('rec_span_llm'))}</span>`;
}

function _recSpanBar(span, turn) {
    if (span.start == null || span.ms == null || turn.start == null || !turn.ms) return '';
    const left = Math.max(0, (span.start - turn.start) / turn.ms * 100);
    const width = Math.max(0.6, Math.min(100 - left, span.ms / turn.ms * 100));
    const cls = span.type === 'tool' ? (span.is_error ? 'is-tool is-error' : 'is-tool') : 'is-llm';
    const ttft = span.type === 'llm' && span.ttft_ms != null && span.ms
        ? `<span class="rec-bar-ttft" style="width:${Math.min(100, span.ttft_ms / span.ms * 100)}%"></span>` : '';
    return `<span class="rec-bar ${cls}" style="left:${left}%;width:${width}%">${ttft}</span>`;
}

function _recSpanDetail(span) {
    const kv = (label, value) => value == null || value === '' ? '' :
        `<div class="rec-kv"><span>${escapeHtml(label)}</span><span>${escapeHtml(String(value))}</span></div>`;
    if (span.type === 'tool') {
        return `<div class="rec-kvs">${kv(t('rec_duration'), recFmtMs(span.ms))}${kv(t('rec_status'), t(span.is_error ? 'rec_status_error' : 'rec_status_ok'))}</div>
            <div class="rec-io-label">${escapeHtml(t('rec_args'))}</div>${_recPre(span.args)}
            <div class="rec-io-label">${escapeHtml(t('rec_result'))}</div>${_recPre(span.result)}`;
    }
    const u = span.usage || {};
    let html = `<div class="rec-kvs">${kv(t('rec_model'), span.model)}${kv(t('rec_duration'), span.ms != null ? recFmtMs(span.ms) : '')}
        ${kv(t('rec_ttft'), span.ttft_ms != null ? recFmtMs(span.ttft_ms) : '')}
        ${kv(t('rec_tokens_in'), u.prompt_tokens != null ? recFmtNum(u.prompt_tokens) : '')}
        ${kv(t('rec_tokens_out'), u.completion_tokens != null ? recFmtNum(u.completion_tokens) : '')}
        ${kv(t('rec_tokens_cached'), u.prompt_cache_hit_tokens ? recFmtNum(u.prompt_cache_hit_tokens) : '')}</div>`;
    if (span.thinking) html += `<div class="rec-io-label">${escapeHtml(t('rec_thinking'))}</div>${_recPre(span.thinking)}`;
    if (span.text) html += `<div class="rec-io-label">${escapeHtml(t('rec_output'))}</div>${_recPre(span.text)}`;
    return html;
}

function _recTraceTurnHTML(turn, index) {
    if (turn.event) return _recEventHTML(turn);
    const rows = turn.spans.map((span, i) => `
        <div class="rec-span${span.is_error ? ' is-error' : ''}" data-span="${index}:${i}">
            <div class="rec-span-label">${_recSpanLabel(span)}</div>
            <div class="rec-span-track">${_recSpanBar(span, turn)}</div>
            <div class="rec-span-ms">${escapeHtml(recFmtMs(span.ms))}</div>
        </div>
        <div class="rec-span-detail hidden" data-span-detail="${index}:${i}"></div>`).join('');
    const question = turn.display || turn.query || t('rec_untitled');
    return `<div class="rec-trace-turn">
        <div class="rec-trace-head">
            <span class="rec-trace-q">${escapeHtml(question)}</span>
            ${_recStatusHTML(turn)}
            <span class="rec-trace-meta">${escapeHtml(recTime(turn.created_at))}${_recTurnMeta(turn)}</span>
            ${_recDeleteTurnBtn(turn)}
        </div>
        ${rows || `<div class="rec-span-none">${escapeHtml(t('rec_no_steps'))}</div>`}
        ${turn.error ? `<div class="rec-a-error">${escapeHtml(turn.error)}</div>` : ''}
    </div>`;
}

function _recTurnsClick(e) {
    const del = e.target.closest('[data-del-seq]');
    if (del) {
        recDeleteTurn(Number(del.dataset.delSeq));
        return;
    }
    const row = e.target.closest('.rec-span');
    if (!row) return;
    const detail = row.nextElementSibling;
    if (!detail || !detail.hasAttribute('data-span-detail')) return;
    const open = detail.classList.toggle('hidden') === false;
    row.classList.toggle('is-open', open);
    if (open && !detail.innerHTML) {
        const [ti, si] = row.dataset.span.split(':').map(Number);
        detail.innerHTML = _recSpanDetail(recState.turns[ti].spans[si]);
    }
}

// =====================================================================
// Delete and clean up
// =====================================================================
function _recItemsPayload(items) {
    return items.map(i => ({ store: i.store, agent_id: i.agent_id || '', slug: i.slug || '', session_id: i.session_id }));
}

function _recDelete(items) {
    return fetch('/api/records/delete', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ items: _recItemsPayload(items) }),
    }).then(r => r.json()).then(data => {
        if (data.status !== 'success') throw new Error(data.message || '');
        const gone = new Set(items.map(recKey));
        if (recState.current && gone.has(recKey(recState.current))) recCloseDetail();
        gone.forEach(k => recState.selected.delete(k));
        return fetchRecords();
    }).catch(err => _wsToast(err.message || 'Error'));
}

function _recConfirmDelete(items) {
    if (!items.length) return;
    const channel = items.some(i => i.source !== 'console' && i.source !== 'api');
    showConfirmDialog({
        title: t('rec_delete_title'),
        message: t('rec_delete_msg').replace('{n}', items.length) + (channel ? ' ' + t('rec_delete_msg_channel') : ''),
        okText: t('rec_delete'),
        cancelText: t('cancel'),
        onConfirm: () => _recDelete(items),
    });
}

function recDeleteSelected() {
    _recConfirmDelete(recState.rows.filter(r => recState.selected.has(recKey(r))));
}

function recDeleteCurrent() {
    if (recState.current) _recConfirmDelete([recState.current]);
}

function recDeleteTurn(seq) {
    const item = recState.current;
    if (!item) return;
    showConfirmDialog({
        title: t('rec_delete_turn'),
        message: t('rec_delete_turn_msg'),
        okText: t('rec_delete'),
        cancelText: t('cancel'),
        onConfirm: () => fetch('/api/records/delete-turn', {
            method: 'POST', headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ item: { agent_id: item.agent_id || '', session_id: item.session_id }, seq }),
        }).then(r => r.json()).then(data => {
            if (data.status !== 'success') throw new Error(data.message || '');
            recState.page = 1;
            return _recLoadTurns();
        }).catch(err => _wsToast(err.message || 'Error')),
    });
}

let _recCleanupTimer = null;

function recOpenCleanup() {
    document.getElementById('rec-cleanup-overlay').classList.remove('hidden');
    const scope = recState.source ? recSourceLabel(recState.source) : t('rec_source_all');
    document.getElementById('rec-cleanup-scope').textContent = t('rec_cleanup_scope').replace('{source}', scope);
    const input = document.getElementById('rec-cleanup-days');
    if (!input._bound) {
        input._bound = true;
        input.addEventListener('input', () => {
            clearTimeout(_recCleanupTimer);
            _recCleanupTimer = setTimeout(_recPreviewCleanup, 300);
        });
    }
    _recPreviewCleanup();
}

function recCloseCleanup() {
    document.getElementById('rec-cleanup-overlay').classList.add('hidden');
}

function _recCleanupDays() {
    const days = parseInt(document.getElementById('rec-cleanup-days').value, 10);
    return days >= 1 ? days : 0;
}

function _recPreviewCleanup() {
    const preview = document.getElementById('rec-cleanup-preview');
    const ok = document.getElementById('rec-cleanup-ok');
    ok.disabled = true;
    const days = _recCleanupDays();
    if (!days) { preview.textContent = ''; return; }
    preview.textContent = '…';
    fetch(`/api/records/cleanup?${new URLSearchParams({ days, source: recState.source })}`)
        .then(r => r.json()).then(data => {
            if (data.status !== 'success') throw new Error(data.message || '');
            preview.textContent = data.count
                ? t('rec_cleanup_preview').replace('{n}', data.count)
                : t('rec_cleanup_none');
            ok.disabled = !data.count;
        }).catch(err => { preview.textContent = err.message || 'Error'; });
}

function recRunCleanup() {
    const days = _recCleanupDays();
    if (!days) return;
    const ok = document.getElementById('rec-cleanup-ok');
    ok.disabled = true;
    fetch('/api/records/cleanup', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ days, source: recState.source }),
    }).then(r => r.json()).then(data => {
        if (data.status !== 'success') throw new Error(data.message || '');
        recCloseCleanup();
        _wsToast(t('rec_cleanup_done').replace('{n}', data.deleted || 0));
        recCloseDetail();
        recState.selected.clear();
        return fetchRecords();
    }).catch(err => { ok.disabled = false; _wsToast(err.message || 'Error'); });
}
