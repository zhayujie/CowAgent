/* Dashboard: conversations, tokens and tool calls over a period, against the
   same span just before it, with a trend and where the conversations came from.
   These are classic scripts sharing one global scope; see
   channel/web/README.md before changing the load order. Uses records.js
   (recSourceLabel, recFmtNum) at call time. */

let dashState = { range: '7d', metric: 'turns', data: null, seq: 0 };

function loadDashboardView() {
    recEnsureChannels(() => { if (dashState.data) _dashRenderSources(); });
    const seq = ++dashState.seq;
    if (!dashState.data) document.getElementById('dash-cards').innerHTML = `<div class="rec-empty"><i class="fas fa-spinner fa-spin"></i></div>`;
    fetch(`/api/records/stats?range=${encodeURIComponent(dashState.range)}`).then(r => r.json()).then(data => {
        if (seq !== dashState.seq) return;
        if (data.status !== 'success') throw new Error(data.message || '');
        dashState.data = data;
        renderDashboard();
    }).catch(err => {
        document.getElementById('dash-cards').innerHTML = `<div class="rec-empty text-red-400">${escapeHtml(err.message || 'Error')}</div>`;
    });
}

function dashSetRange(range) {
    dashState.range = range;
    document.querySelectorAll('#dash-range .board-seg-btn').forEach(b => b.classList.toggle('is-active', b.dataset.range === range));
    loadDashboardView();
}

function dashSetMetric(metric) {
    dashState.metric = metric;
    document.querySelectorAll('#dash-metric .board-seg-btn').forEach(b => b.classList.toggle('is-active', b.dataset.metric === metric));
    if (dashState.data) _dashRenderChart();
}

function _dashDelta(cur, prev) {
    if (!prev) return cur ? '<span class="dash-delta">—</span>' : '';
    const pct = Math.round((cur - prev) / prev * 100);
    if (!pct) return `<span class="dash-delta">0%</span>`;
    const up = pct > 0;
    return `<span class="dash-delta ${up ? 'is-up' : 'is-down'}"><i class="fas fa-arrow-${up ? 'up' : 'down'}"></i>${Math.abs(pct)}%</span>`;
}

// Each card's sparkline reads this field of the trend buckets.
const DASH_CARD_SERIES = { turns: 'turns', sessions: 'sessions', tokens: 'tokens', tools: 'tool_calls' };
const DASH_CHART_HEIGHT = 240;

function _dashCard(key, value, cur, prev, extra) {
    const series = (dashState.data.trend || []).map(b => b[DASH_CARD_SERIES[key]] || 0);
    return `<div class="dash-card">
        <div class="dash-card-label">${escapeHtml(t('dash_' + key))}${_tipIcon('dash_' + key + '_tip')}</div>
        <div class="dash-card-body">
            <div class="dash-card-value">${escapeHtml(value)}</div>
            ${_dashSparkline(series)}
        </div>
        <div class="dash-card-foot">${_dashDelta(cur, prev)}<span>${escapeHtml(extra || t('dash_vs_prev'))}</span></div>
    </div>`;
}

function renderDashboard() {
    const d = dashState.data;
    const c = d.current, p = d.previous;
    const failRate = c.tool_calls ? `${(c.tool_errors / c.tool_calls * 100).toFixed(1)}%` : '0%';
    document.getElementById('dash-cards').innerHTML = [
        _dashCard('turns', recFmtNum(c.turns), c.turns, p.turns),
        _dashCard('sessions', recFmtNum(c.sessions), c.sessions, p.sessions),
        _dashCard('tokens', recFmtNum(c.tokens), c.tokens, p.tokens),
        _dashCard('tools', recFmtNum(c.tool_calls), c.tool_calls, p.tool_calls,
            t('dash_tool_fail').replace('{p}', failRate)),
    ].join('');
    _dashRenderChart();
    _dashRenderSources();
}

function _dashBucketLabel(ts) {
    const d = new Date(ts * 1000);
    if (dashState.data.range === 'today') return `${String(d.getHours()).padStart(2, '0')}:00`;
    return `${d.getMonth() + 1}/${d.getDate()}`;
}

/** A smooth path through the points that never overshoots them (monotone cubic). */
function _dashCurve(pts) {
    const n = pts.length;
    if (n < 2) return n ? `M${pts[0][0]},${pts[0][1]}` : '';
    const slope = [], tangent = [];
    for (let i = 0; i < n - 1; i++) slope.push((pts[i + 1][1] - pts[i][1]) / (pts[i + 1][0] - pts[i][0]));
    tangent[0] = slope[0];
    tangent[n - 1] = slope[n - 2];
    for (let i = 1; i < n - 1; i++) tangent[i] = slope[i - 1] * slope[i] <= 0 ? 0 : (slope[i - 1] + slope[i]) / 2;
    for (let i = 0; i < n - 1; i++) {
        if (!slope[i]) { tangent[i] = tangent[i + 1] = 0; continue; }
        const a = tangent[i] / slope[i], b = tangent[i + 1] / slope[i], h = a * a + b * b;
        if (h > 9) { const k = 3 / Math.sqrt(h); tangent[i] = k * a * slope[i]; tangent[i + 1] = k * b * slope[i]; }
    }
    let d = `M${pts[0][0]},${pts[0][1]}`;
    for (let i = 0; i < n - 1; i++) {
        const dx = (pts[i + 1][0] - pts[i][0]) / 3;
        d += ` C${pts[i][0] + dx},${pts[i][1] + tangent[i] * dx} ${pts[i + 1][0] - dx},${pts[i + 1][1] - tangent[i + 1] * dx} ${pts[i + 1][0]},${pts[i + 1][1]}`;
    }
    return d;
}

function _dashSparkline(values) {
    const max = Math.max(0, ...values);
    if (values.length < 2 || !max) return '';
    const w = 96, h = 36;
    const pts = values.map((v, i) => [i * w / (values.length - 1), h - 2 - v / max * (h - 4)]);
    const line = _dashCurve(pts);
    return `<svg class="dash-spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">
        <path class="dash-spark-area" d="${line} L${w},${h} L0,${h} Z"></path>
        <path class="dash-spark-line" d="${line}" vector-effect="non-scaling-stroke"></path>
    </svg>`;
}

/** A round step for about four gridlines; counts never get fractional ticks. */
function _dashStep(max) {
    const raw = max / 4;
    const exp = Math.pow(10, Math.floor(Math.log10(raw)));
    const f = raw / exp;
    return Math.max(1, (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * exp);
}

function _dashRenderChart() {
    const box = document.getElementById('dash-chart');
    const metric = dashState.metric;
    const trend = dashState.data.trend || [];
    const values = trend.map(b => b[metric] || 0);
    const max = Math.max(0, ...values);
    if (!max) {
        box.innerHTML = `<div class="rec-empty"><span>${escapeHtml(t('dash_empty'))}</span></div>`;
        return;
    }
    if (!box._dashResize && typeof ResizeObserver !== 'undefined') {
        let width = box.clientWidth;
        box._dashResize = new ResizeObserver(() => {
            if (box.clientWidth && box.clientWidth !== width && dashState.data) { width = box.clientWidth; _dashRenderChart(); }
        });
        box._dashResize.observe(box);
    }

    const W = box.clientWidth || 600, H = DASH_CHART_HEIGHT;
    const pad = { l: 44, r: 12, t: 10, b: 26 };
    const iw = W - pad.l - pad.r, ih = H - pad.t - pad.b;
    const step = _dashStep(max);
    const top = Math.ceil(max / step) * step;
    const x = i => pad.l + (trend.length === 1 ? iw / 2 : i * iw / (trend.length - 1));
    const y = v => pad.t + ih - v / top * ih;

    let grid = '';
    for (let v = 0; v <= top; v += step) {
        grid += `<line class="dash-grid" x1="${pad.l}" x2="${W - pad.r}" y1="${y(v)}" y2="${y(v)}"></line>
            <text class="dash-axis" x="${pad.l - 10}" y="${y(v) + 4}" text-anchor="end">${escapeHtml(recFmtNum(v))}</text>`;
    }
    // Every label would crowd a 30-day or 24-hour axis; keep about seven.
    const every = Math.max(1, Math.ceil(trend.length / 7));
    const labels = trend.map((b, i) => i % every ? '' :
        `<text class="dash-axis" x="${x(i)}" y="${H - 6}" text-anchor="middle">${escapeHtml(_dashBucketLabel(b.t))}</text>`).join('');

    const pts = values.map((v, i) => [x(i), y(v)]);
    const line = _dashCurve(pts);
    const base = y(0);
    const dots = trend.length <= 14 ? pts.map(p => `<circle class="dash-dot" cx="${p[0]}" cy="${p[1]}" r="3"></circle>`).join('') : '';

    box.innerHTML = `<svg class="dash-svg" width="${W}" height="${H}">
            <defs><linearGradient id="dash-area-fill" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" class="dash-fill-top"></stop><stop offset="100%" class="dash-fill-bottom"></stop>
            </linearGradient></defs>
            ${grid}${labels}
            <path d="${line} L${pts[pts.length - 1][0]},${base} L${pts[0][0]},${base} Z" fill="url(#dash-area-fill)"></path>
            <path class="dash-line" d="${line}"></path>
            ${dots}
            <line class="dash-guide hidden" y1="${pad.t}" y2="${base}"></line>
            <circle class="dash-focus hidden" r="4.5"></circle>
        </svg>
        <div class="dash-tip hidden"></div>`;

    const svg = box.querySelector('svg');
    const guide = svg.querySelector('.dash-guide'), focus = svg.querySelector('.dash-focus');
    const tip = box.querySelector('.dash-tip');
    const hide = () => [guide, focus, tip].forEach(el => el.classList.add('hidden'));
    svg.addEventListener('mouseleave', hide);
    svg.addEventListener('mousemove', e => {
        const mx = e.clientX - svg.getBoundingClientRect().left;
        if (mx < pad.l - 8 || mx > W - pad.r + 8) return hide();
        const i = trend.length === 1 ? 0 : Math.max(0, Math.min(trend.length - 1, Math.round((mx - pad.l) / iw * (trend.length - 1))));
        const [px, py] = pts[i];
        guide.setAttribute('x1', px); guide.setAttribute('x2', px);
        focus.setAttribute('cx', px); focus.setAttribute('cy', py);
        const b = trend[i];
        tip.innerHTML = `<div class="dash-tip-title">${escapeHtml(_dashBucketLabel(b.t))}</div>
            ${['turns', 'tokens'].map(m => `<div class="dash-tip-row${m === metric ? ' is-active' : ''}">
                <span>${escapeHtml(t('dash_metric_' + m))}</span><b>${escapeHtml(recFmtNum(b[m]))}</b></div>`).join('')}`;
        [guide, focus, tip].forEach(el => el.classList.remove('hidden'));
        const left = px + 12 + tip.offsetWidth > W ? px - 12 - tip.offsetWidth : px + 12;
        tip.style.left = `${left}px`;
        tip.style.top = `${Math.max(0, Math.min(py - tip.offsetHeight / 2, H - pad.b - tip.offsetHeight))}px`;
    });
}

function _dashRenderSources() {
    const box = document.getElementById('dash-sources');
    const sources = dashState.data.sources || [];
    if (!sources.length) {
        box.innerHTML = `<div class="rec-empty"><span>${escapeHtml(t('dash_empty'))}</span></div>`;
        return;
    }
    const total = sources.reduce((sum, s) => sum + s.turns, 0) || 1;
    box.innerHTML = sources.map(s => {
        const pct = s.turns / total * 100;
        return `<div class="dash-src">
            <div class="dash-src-top">
                <span class="dash-src-name"><i class="${escapeHtml(recSourceIcon(s.source))}"></i>${escapeHtml(recSourceLabel(s.source))}</span>
                <span class="dash-src-value">${escapeHtml(recFmtNum(s.turns))}<span>${Math.round(pct)}%</span></span>
            </div>
            <div class="dash-src-track"><div class="dash-src-bar" style="width:${pct}%"></div></div>
            <div class="dash-src-sub">${escapeHtml(recFmtNum(s.tokens))} tokens</div>
        </div>`;
    }).join('');
}
