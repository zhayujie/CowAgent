/* Message DOM: user and bot bubbles, steps, voice pills, history.
   Split out of console.js. These are classic scripts sharing one global
   scope; see channel/web/README.md before changing the load order. */

// Attachment markers the backend appends to the prompt, keyed by the label it
// emitted (see the workspace_ref branch in web_channel.post_message). History
// only persists the prompt text, so this is the only way back to a chip.
const ATTACHMENT_MARKER_TYPES = {
    '工作空间文件': 'workspace_ref', '工作空间檔案': 'workspace_ref', 'Workspace file': 'workspace_ref',
    '工作空间目录': 'workspace_dir', '工作空间目錄': 'workspace_dir', 'Workspace directory': 'workspace_dir',
    '图片': 'image', '圖片': 'image', 'Image': 'image',
    '视频': 'video', '影片': 'video', 'Video': 'video',
    '目录': 'directory', '目錄': 'directory', 'Directory': 'directory',
    '文件': 'file', '檔案': 'file', 'File': 'file',
};

/**
 * Split trailing `[label: path]` lines off a persisted user message.
 * Returns the remaining text plus the attachments they describe.
 */
function parseAttachmentMarkers(content) {
    const lines = (content || '').split('\n');
    const found = [];
    while (lines.length) {
        const line = lines[lines.length - 1].trim();
        if (!line) { lines.pop(); continue; }
        const m = line.match(/^\[([^\]:]+):\s*(.+)\]$/);
        const type = m && ATTACHMENT_MARKER_TYPES[m[1].trim()];
        if (!type) break;
        found.unshift({ type, path: m[2].trim() });
        lines.pop();
    }
    if (!found.length) return { text: content, attachments: null };
    return {
        text: lines.join('\n').trimEnd(),
        attachments: found.map(f => ({
            file_path: f.path,
            file_name: f.path.split(/[\\/]/).filter(Boolean).pop() || f.path,
            file_type: f.type === 'workspace_dir' ? 'workspace_ref' : f.type,
            is_dir: f.type === 'workspace_dir' || f.type === 'directory',
        })),
    };
}

// `voiceUrl`: `content` is the transcript of that recording, shown under its player.
function createUserMessageEl(content, timestamp, attachments, voiceUrl) {
    const el = document.createElement('div');
    el.className = 'flex justify-end px-4 sm:px-6 py-3 user-message-group';

    // Replaying history: recover the chips from the markers left in the text.
    if (!attachments) {
        const parsed = parseAttachmentMarkers(content);
        if (parsed.attachments) {
            attachments = parsed.attachments;
            content = parsed.text;
        }
    }

    const attachHtml = userAttachmentsHtml(attachments);
    const textHtml = !content ? '' : (voiceUrl
        ? `<div class="text-xs mt-1.5 leading-snug text-slate-500 dark:text-slate-400 whitespace-pre-wrap break-words">${escapeHtml(content)}</div>`
        : renderMarkdown(content));
    const bubbleClass = voiceUrl
        ? 'bg-slate-100 dark:bg-white/10 text-slate-700 dark:text-slate-200 rounded-2xl px-3 py-2'
        : 'bg-primary-400 text-white rounded-2xl px-4 py-2.5 text-sm leading-relaxed';
    el.innerHTML = `
        <div class="max-w-[75%] sm:max-w-[60%]">
            <div class="${bubbleClass} msg-content user-bubble">
                ${voiceUrl ? '<div class="user-voice-slot"></div>' : ''}${attachHtml}${textHtml}
            </div>
            <div class="flex items-center justify-end gap-2 mt-1.5">
                <button class="edit-msg-btn text-xs text-slate-300 dark:text-slate-600 hover:text-primary-400 dark:hover:text-primary-400 transition-colors cursor-pointer" data-tip-float data-tooltip="${t('edit_message')}">
                    <i class="fas fa-pen-to-square"></i>
                </button>
                <button class="delete-msg-btn text-xs text-slate-300 dark:text-slate-600 hover:text-red-500 dark:hover:text-red-400 transition-colors cursor-pointer" data-tip-float data-tooltip="${t('delete_message_title')}">
                    <i class="fas fa-trash"></i>
                </button>
                <span class="text-xs text-slate-400 dark:text-slate-500">${formatTime(timestamp)}</span>
            </div>
        </div>
    `;
    // Store raw content and files for editing and regenerating. A file sent
    // before its upload finished has no path to send again.
    el.dataset.rawContent = content || '';
    const files = (attachments || []).filter(a => a.file_path);
    if (files.length) el.dataset.attachments = JSON.stringify(files);
    highlightMentions(el.querySelector('.msg-content'), content);
    if (voiceUrl) {
        el.dataset.voiceUrl = voiceUrl;
        const pill = renderVoicePill(voiceUrl);
        // Recordings are only kept for a while; the transcript stays.
        pill.querySelector('audio').addEventListener('error', () => pill.remove());
        el.querySelector('.user-voice-slot').appendChild(pill);
    }
    return el;
}

// History replay recovers attachments from prompt markers, which carry only
// the local file_path — route it through /api/file.
function attachmentImageSrc(a) {
    return (a.preview_url || _toWebUrl(a.file_path || '')).replace(/"/g, '&quot;');
}

function userAttachmentsHtml(attachments) {
    if (!attachments || !attachments.length) return '';
    const items = attachments.map(a => {
        if (a.file_type === 'image') {
            return `<img src="${attachmentImageSrc(a)}" alt="${escapeHtml(a.file_name)}" class="user-msg-image" onclick="_openImageLightbox(this.src)">`;
        }
        const icon = a.file_type === 'video'
            ? 'fa-film'
            : (a.file_type === 'directory' ? 'fa-folder-tree'
            : (a.is_dir ? 'fa-folder' : 'fa-file-alt'));
        const suffix = a.file_type === 'directory' && a.file_count
            ? ` (${a.file_count})`
            : '';
        // Workspace references stay openable in the preview panel.
        const openable = a.file_type === 'workspace_ref'
            ? ` data-ws-open="${escapeHtml(a.file_path)}" title="${escapeHtml(a.file_path)}"`
            : '';
        return `<div class="user-msg-file${openable ? ' is-openable' : ''}"${openable}>` +
            `<i class="fas ${icon}"></i> ${escapeHtml(a.file_name)}${suffix}</div>`;
    }).join('');
    return `<div class="user-msg-attachments">${items}</div>`;
}

// Folded step bodies of replayed history are built on first expand. A page of
// a tool-heavy session can carry hundreds of tool calls, and putting every
// hidden Input/Output into the DOM up front stalls opening the session.
const _lazyStepBodies = new Map();
let _lazyStepSeq = 0;

function lazyStepBodyAttr(build) {
    const id = String(++_lazyStepSeq);
    _lazyStepBodies.set(id, build);
    return `data-lazy-body="${id}"`;
}

// Drop builders whose step is no longer on screen (a session switch clears
// the message list without telling anyone). Steps render outside the chat too
// (the task detail), so the whole page counts.
function pruneLazyStepBodies() {
    if (!_lazyStepBodies.size) return;
    const live = new Set();
    document.querySelectorAll('[data-lazy-body]').forEach(el => live.add(el.dataset.lazyBody));
    for (const id of _lazyStepBodies.keys()) {
        if (!live.has(id)) _lazyStepBodies.delete(id);
    }
}

function toggleStepDetail(header) {
    const body = header.nextElementSibling;
    if (body && body.dataset.lazyBody) {
        const id = body.dataset.lazyBody;
        const build = _lazyStepBodies.get(id);
        _lazyStepBodies.delete(id);
        delete body.dataset.lazyBody;
        if (build) body.innerHTML = build();
    }
    header.parentElement.classList.toggle('expanded');
}

function toolDetailBodyHtml(argsStr, labelText, outputHtml) {
    return `
        <div class="tool-detail-section">
            <div class="tool-detail-label">Input</div>
            <pre class="tool-detail-content">${argsStr}</pre>
        </div>
        ${outputHtml ? `
        <div class="tool-detail-section tool-output-section">
            <div class="tool-detail-label">${labelText}</div>
            ${outputHtml}
        </div>` : ''}`;
}

function renderToolCallsHtml(toolCalls) {
    if (!toolCalls || toolCalls.length === 0) return '';
    return toolCalls.map(tc => {
        const body = lazyStepBodyAttr(() => toolDetailBodyHtml(
            formatToolArgs(tc.arguments || {}),
            'Output',
            tc.result ? `<pre class="tool-detail-content">${escapeHtml(String(tc.result))}</pre>` : ''
        ));
        return `
<div class="agent-step agent-tool-step">
    <div class="tool-header" onclick="toggleStepDetail(this)">
        <i class="fas fa-check text-primary-400 flex-shrink-0 tool-icon"></i>
        <span class="tool-name">${escapeHtml(tc.name || '')}</span>
        <i class="fas fa-chevron-right tool-chevron"></i>
    </div>
    <div class="tool-detail" ${body}></div>
</div>`;
    }).join('');
}

// Cap for rendering reasoning content in the bubble. Beyond this size,
// we skip markdown rendering entirely and show plain text head + tail to
// keep the page responsive (very long chains-of-thought can otherwise
// stall or crash the browser when re-parsed by marked.js).
// Keep this in sync with backend MAX_STORED_REASONING_CHARS and
// MAX_REASONING_STREAM_CHARS so storage / SSE / display stay aligned.
const REASONING_RENDER_CAP = 4 * 1024; // 4 KB

function _truncateReasoningForDisplay(text) {
    if (!text || text.length <= REASONING_RENDER_CAP) return { text, truncated: false, omitted: 0 };
    const half = Math.floor(REASONING_RENDER_CAP / 2);
    const head = text.slice(0, half);
    const tail = text.slice(-half);
    return {
        text: head + '\n\n... [' + (text.length - head.length - tail.length) + ' chars omitted] ...\n\n' + tail,
        truncated: true,
        omitted: text.length - head.length - tail.length,
    };
}

function _renderReasoningBody(text) {
    // For short reasoning, render as markdown. For long ones, fall back to
    // an escaped <pre> block to avoid expensive markdown parsing.
    const { text: shown, truncated } = _truncateReasoningForDisplay(text);
    if (truncated || shown.length > REASONING_RENDER_CAP) {
        return '<pre class="thinking-stream-pre">' + escapeHtml(shown) + '</pre>';
    }
    return renderMarkdown(shown);
}

function finalizeThinking(el, startTime, text) {
    const elapsed = ((Date.now() - startTime) / 1000).toFixed(1);
    el.querySelector('.thinking-summary').textContent = t('thinking_done');
    const fullDiv = el.querySelector('.thinking-full');
    fullDiv.innerHTML = `<div class="thinking-duration">${t('thinking_duration')} ${elapsed}s</div>` + _renderReasoningBody(text);
}

function renderThinkingHtml(text) {
    if (!text || !text.trim()) return '';
    const full = text.trim();
    const body = lazyStepBodyAttr(() => _renderReasoningBody(full));
    return `
<div class="agent-step agent-thinking-step">
    <div class="thinking-header" onclick="toggleStepDetail(this)">
        <i class="fas fa-lightbulb text-amber-400 flex-shrink-0"></i>
        <span class="thinking-summary">${t('thinking_done')}</span>
        <i class="fas fa-chevron-right thinking-chevron"></i>
    </div>
    <div class="thinking-full" ${body}></div>
</div>`;
}

/** The teammate's reply carried by an `agent_delegate` step, or null. */
function handoffPayload(step) {
    if (!step || step.type !== 'tool' || step.name !== 'agent_delegate') return null;
    let payload;
    try {
        payload = JSON.parse(step.result || '{}');
    } catch (e) {
        return null;
    }
    return (payload && payload.content) ? payload : null;
}

/**
 * The bubbles one persisted assistant turn was shown as while it streamed.
 *
 * A hand-off is stored as an `agent_delegate` step inside the delegating
 * Agent's turn, but it was shown as the teammate answering in a bubble of its
 * own. Replaying it as a card would tell a different story from the one the
 * user watched, so split the turn back apart: what the Agent did up to the
 * hand-off, then the teammate's reply, then whatever the Agent said next.
 * A turn without a hand-off comes back as one bubble, exactly as before.
 */
function splitAssistantTurn(msg) {
    const steps = (msg && msg.steps) || [];
    if (!steps.some(handoffPayload)) return [{ msg: msg, peer: null }];

    const bubbles = [];
    let pending = [];
    for (let i = 0; i < steps.length; i++) {
        pending.push(steps[i]);
        const payload = handoffPayload(steps[i]);
        if (!payload) continue;
        // Everything the Agent did up to and including asking for help. No
        // answer text and no seq: those belong to the turn's last bubble.
        bubbles.push({
            msg: Object.assign({}, msg, { steps: pending, content: '', artifacts: null, extras: null }),
            peer: null,
        });
        bubbles.push({
            msg: { content: payload.content || '', steps: [], created_at: msg.created_at },
            peer: {
                id: payload.agent_id || '',
                name: payload.agent_name || payload.agent_id || '',
            },
        });
        pending = [];
    }
    // The tail carries the answer, the artifacts and the seq — drop it only
    // when the hand-off was the last thing that happened and it is empty.
    if (pending.length || (msg.content || '').trim()) {
        bubbles.push({ msg: Object.assign({}, msg, { steps: pending }), peer: null });
    }
    return bubbles;
}

// With keepContent every text stays a step: a reply that never reached its
// answer has no text to promote. `carded` holds the paths the message already
// shows as file cards.
function renderStepsHtml(steps, keepContent, carded) {
    if (!steps || steps.length === 0) return { stepsHtml: '', finalContent: '' };

    // Find the index of the last content step — it becomes the main answer, not a step
    let lastContentIdx = -1;
    for (let i = steps.length - 1; i >= 0 && !keepContent; i--) {
        if (steps[i].type === 'content') { lastContentIdx = i; break; }
    }

    let html = '';
    let lastContentText = '';
    for (let i = 0; i < steps.length; i++) {
        const step = steps[i];
        if (step.type === 'thinking') {
            html += renderThinkingHtml(step.content);
        } else if (step.type === 'content') {
            if (i === lastContentIdx) {
                lastContentText = step.content;
            } else {
                html += `<div class="agent-step agent-content-step"><div class="agent-content-body">${renderMarkdown(step.content)}</div></div>`;
            }
        } else if (step.type === 'tool') {
            const isErr = step.is_error === true;
            // A hand-off is headed by who took the work, since its answer is
            // replayed as that teammate's own bubble just below. The card still
            // folds open onto the task it was handed, which lives nowhere else.
            const handoff = isErr ? null : handoffPayload(step);
            const iconClass = isErr
                ? 'fas fa-times text-red-400 flex-shrink-0 tool-icon'
                : `fas ${handoff ? 'fa-share' : 'fa-check'} text-primary-400 flex-shrink-0 tool-icon`;
            const toolLabel = handoff
                ? t('handoff_to').replace('{name}', handoff.agent_name || handoff.agent_id || '')
                : (step.name || '');
            // Same rule as the live stream: a tool that wrote its outcome for
            // a person shows that, not the form the model was handed. A
            // scheduler or started-task link becomes a card instead.
            const asCard = (step.name === 'scheduler' && scheduleCardLink(step.display))
                || (step.name === 'task' && !step.is_error && taskCardHtml(step.display));
            const display = asCard ? null : step.display;
            const body = lazyStepBodyAttr(() => {
                const outputHtml = display
                    ? `<div class="tool-display-output has-content">${renderMarkdown(String(display))}</div>`
                    : (step.result
                        ? `<pre class="tool-detail-content${isErr ? ' tool-error-text' : ''}">${escapeHtml(String(step.result))}</pre>`
                        : '');
                return toolDetailBodyHtml(
                    formatToolArgs(step.arguments || {}), isErr ? 'Error' : 'Output', outputHtml
                );
            });
            html += `
<div class="agent-step agent-tool-step${isErr ? ' tool-failed' : ''}${handoff ? ' agent-handoff-step' : ''}">
    <div class="tool-header" onclick="toggleStepDetail(this)">
        <i class="${iconClass}"></i>
        <span class="tool-name">${escapeHtml(toolLabel)}</span>
        <i class="fas fa-chevron-right tool-chevron"></i>
    </div>
    <div class="tool-detail" ${body}></div>
</div>`;
            // If this tool sent a file (send/read tool), render the media inline
            // so it persists across page refreshes (SSE-only file events are not stored).
            const mediaHtml = _renderSentFileFromToolResult(step, carded);
            if (mediaHtml) html += mediaHtml;
        }
    }
    return { stepsHtml: html, lastContentText };
}

// Extract file-to-send metadata from a tool's result and render an inline preview.
// Returns '' if the result isn't a file_to_send payload, or if `carded` shows
// the file as a card already.
function _renderSentFileFromToolResult(step, carded) {
    if (!step || !step.result) return '';
    let payload;
    try {
        payload = typeof step.result === 'string' ? JSON.parse(step.result) : step.result;
    } catch (_) { return ''; }
    if (!payload || payload.type !== 'file_to_send' || !payload.path) return '';
    const webUrl = _toWebUrl(payload.path);
    const fileType = payload.file_type || 'file';
    const fileName = payload.file_name || payload.path.split('/').pop();
    if (fileType === 'image') {
        return `<div class="agent-step agent-sent-file">${_buildImageHtml(webUrl)}</div>`;
    }
    if (fileType === 'video') {
        return `<div class="agent-step agent-sent-file">${_buildVideoHtml(webUrl)}</div>`;
    }
    // Without a card (file gone, hidden, or not indexed) the link stays the
    // only trace of the delivery.
    if (carded && carded.has(payload.path)) return '';
    // A local document gets the same card as the live stream shows, so it
    // still previews after a reload, even when it also has a public link;
    // remote URLs stay a download link.
    const isRemote = /^https?:\/\//i.test(payload.path);
    if (!isRemote && typeof renderFileCard === 'function') {
        const kind = payload.kind || wsKindOf(fileName);
        return `<div class="agent-step agent-sent-file"><div class="file-card-list" data-artifact-path="${escapeHtml(payload.path)}">` +
            renderFileCard({ file_name: fileName, rel_path: fileName, abs_path: payload.path, kind, raw_url: webUrl }) +
            `</div></div>`;
    }
    return `<div class="agent-step agent-sent-file"><a href="${webUrl}" download="${escapeHtml(fileName)}" target="_blank" ` +
        `style="display:inline-flex;align-items:center;gap:6px;padding:8px 14px;margin:8px 0;border-radius:8px;` +
        `background:var(--bg-secondary,#f3f4f6);color:var(--text-primary,#374151);text-decoration:none;font-size:14px;` +
        `border:1px solid var(--border-color,#e5e7eb);">` +
        `<i class="fas fa-file-download" style="color:#6b7280;"></i> ${escapeHtml(fileName)}</a></div>`;
}

// The stop marker a cancelled run stores as its closing message, when it is
// all that message says.
function isCancelMarker(text) {
    return /^\s*_\(Cancelled(?: by user)?\)_\s*$/.test(text || '');
}

// Status line for stopped, interrupted, running or output-limited replies.
function replyStatusHtml(kind) {
    const icon = { cancelled: 'fa-circle-stop', interrupted: 'fa-circle-exclamation', running: 'fa-hourglass-half', truncated: 'fa-circle-exclamation' }[kind];
    const label = t(`reply_${kind}`);
    return `<div class="agent-step agent-status-step" data-reply-status="${escapeHtml(kind)}"><i class="fas ${icon}"></i><span>${escapeHtml(label)}</span></div>`;
}

function showOutputTruncation(el) {
    if (!el.querySelector('[data-reply-status="truncated"]')) {
        el.querySelector('.answer-content').insertAdjacentHTML('afterend', replyStatusHtml('truncated'));
    }
}

// The provider's own reply for a failed model call, folded under the readable message.
function showErrorDetail(el, detail) {
    const answer = el.querySelector('.answer-content');
    if (!detail || !answer || el.querySelector('.error-detail')) return;
    answer.insertAdjacentHTML('afterend', `
        <details class="error-detail mt-2 text-xs text-slate-400">
            <summary class="cursor-pointer select-none hover:text-slate-600 dark:hover:text-slate-300">${escapeHtml(t('chat_error_detail'))}</summary>
            <pre class="mt-1.5 p-2 rounded-md bg-slate-100 dark:bg-white/5 text-slate-600 dark:text-slate-300 whitespace-pre-wrap break-all font-mono">${escapeHtml(detail)}</pre>
        </details>`);
}

// Cosmetic translator for cancel markers persisted in history.
// History keeps the English canonical form for the LLM; only display is localized.
function localizeCancelMarker(text) {
    if (!text) return text;
    if (currentLang !== 'zh') return text;
    return text
        .replace(/_\(Cancelled by user\)_/g, '_(用户已中止)_')
        .replace(/_\(Cancelled\)_/g, '_(已中止)_');
}

// Normalize an evolution bubble's text into a stable dedupe key. The live push
// and the persisted history copy carry the same cleaned summary, so comparing
// on whitespace-collapsed content reliably matches them.
function evolutionContentKey(text) {
    return (text || '').replace(/\s+/g, ' ').trim();
}

// Per-reply provider usage, shown on hover so it stays out of the way. The
// composer donut answers current-window usage; this answers "what did this
// reply cost?" even after a reload.
function renderMessageUsageHtml(usage) {
    if (!usage || typeof usage !== 'object') return '';
    const input = Math.max(0, Number(usage.prompt_tokens) || 0);
    const output = Math.max(0, Number(usage.completion_tokens) || 0);
    const total = Math.max(0, Number(usage.total_tokens) || (input + output));
    if (!total && !input && !output) return '';
    const cached = Math.max(0, Number(usage.prompt_cache_hit_tokens) || 0);
    const calls = Math.max(1, Number(usage.calls) || 1);
    const fmt = (n) => n.toLocaleString();
    const parts = [
        t('msg_usage_total') + ' ' + fmt(total),
        t('msg_usage_in') + ' ' + fmt(input),
        t('msg_usage_out') + ' ' + fmt(output),
    ];
    if (cached && input) parts.push(t('msg_usage_cached') + ' ' + Math.round(cached * 100 / input) + '%');
    if (calls > 1) parts.push(t('msg_usage_calls').replace('{n}', calls));
    return '<span class="message-usage text-xs text-slate-300 dark:text-slate-600 hover:text-slate-500 dark:hover:text-slate-400 transition-colors cursor-pointer"' +
        ' data-message-usage="1" data-tip-float data-tooltip="' + escapeHtml(parts.join(' · ')) + '">' +
        '<i class="fas fa-coins"></i></span>';
}

function attachMessageUsage(botEl, usage) {
    if (!botEl || !usage) return;
    const footer = botEl.querySelector('.bot-message-meta');
    if (!footer) return;
    const old = footer.querySelector('[data-message-usage]');
    if (old) old.remove();
    const html = renderMessageUsageHtml(usage);
    if (!html) return;
    const regen = footer.querySelector('.regenerate-msg-btn');
    if (regen) regen.insertAdjacentHTML('beforebegin', html);
    else footer.insertAdjacentHTML('beforeend', html);
}

// A reply that came from a background task links to it on the board: a
// scheduled run, or the result of a task started from this chat.
function msgTaskLinkHtml(taskId, fromChat) {
    const id = parseInt(taskId, 10);
    if (!id) return '';
    const icon = fromChat ? 'fa-list-check' : 'fa-clock';
    const label = t(fromChat ? 'msg_open_bg_task' : 'msg_open_task');
    return `<button class="msg-task-link" data-task-id="${id}" data-tip-float data-tooltip="${escapeHtml(t('msg_open_task_tip'))}">
                <i class="fas ${icon}"></i><span>${escapeHtml(label)} #${id}</span><i class="fas fa-chevron-right msg-task-link-arrow"></i>
            </button>`;
}

// The linked heading a chat-started task's result opens with (done_heading in
// agent/task/notify.py). The stored text keeps it, since a quoted reply names
// the task by it; the bubble shows it as the link above instead.
const TASK_DONE_HEADING = /^(?:【\[任务 #(\d+)\]\(#task-\1\) 已完成】|\[\[Task #(\d+)\]\(#task-\2\) done\])[^\n]*(?:\n+|$)/;

function splitTaskDoneHeading(text) {
    const m = TASK_DONE_HEADING.exec(text || '');
    if (!m) return null;
    return { taskId: m[1] || m[2], body: text.slice(m[0].length) };
}

// What the task tool shows once it started a background task (_create in
// agent/tools/task/task.py): the turn ends with a card for it, so it does not
// stay hidden in a folded step.
const TASK_CREATED_DISPLAY = /^(?:已转到后台执行：|Running in the background: )\[#(\d+) ?([^\]]*)\]\(#task-\1\)\s*$/;

function taskCardHtml(display) {
    const m = TASK_CREATED_DISPLAY.exec(String(display || ''));
    if (!m) return '';
    return `<div class="msg-task-card" data-task-id="${m[1]}" role="button" tabindex="0" data-tip-float data-tooltip="${escapeHtml(t('msg_task_card_tip'))}">
                <i class="fas fa-list-check msg-task-card-icon"></i>
                <span class="msg-task-card-name">${escapeHtml(m[2] || t('msg_open_bg_task'))}</span>
                <span class="msg-task-card-id">#${m[1]}</span>
                <i class="fas fa-chevron-right msg-task-card-arrow"></i>
            </div>`;
}

function stepTaskCardsHtml(steps) {
    const seen = new Set();
    return (steps || []).map(step => {
        if (step.type !== 'tool' || step.name !== 'task' || step.is_error) return '';
        const html = taskCardHtml(step.display);
        const id = html && TASK_CREATED_DISPLAY.exec(step.display)[1];
        if (!html || seen.has(id)) return '';
        seen.add(id);
        return html;
    }).join('');
}

function appendTaskCard(container, display) {
    const html = taskCardHtml(display);
    if (!container || !html) return;
    const id = TASK_CREATED_DISPLAY.exec(display)[1];
    if (container.querySelector(`.msg-task-card[data-task-id="${id}"]`)) return;
    container.insertAdjacentHTML('beforeend', html);
}

function attachMsgTaskLink(bubble, taskId) {
    const content = bubble && bubble.querySelector('.msg-content');
    if (!content || content.querySelector('.msg-task-link')) return;
    const html = msgTaskLinkHtml(taskId);
    if (html) content.insertAdjacentHTML('afterbegin', html);
}

document.addEventListener('click', (e) => {
    const link = e.target.closest && e.target.closest('.msg-task-link, .msg-task-card');
    if (!link || typeof openBoardDetail !== 'function') return;
    e.preventDefault();
    openBoardDetail(parseInt(link.dataset.taskId, 10));
});

document.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' && e.key !== ' ') return;
    const card = e.target.closest && e.target.closest('.msg-task-card');
    if (!card || typeof openBoardDetail !== 'function') return;
    e.preventDefault();
    openBoardDetail(parseInt(card.dataset.taskId, 10));
});

function createBotMessageEl(content, timestamp, requestId, msg, peer) {
    const el = document.createElement('div');
    el.className = 'flex gap-3 px-4 sm:px-6 py-3 bot-message-group';
    if (requestId) el.dataset.requestId = requestId;
    if (peer) el.dataset.peerBubble = '1';
    const standalone = msg && (msg.standalone || msg.schedule_task_id);
    if (standalone) el.dataset.standalone = '1';

    let stepsHtml = '';
    let displayContent = localizeCancelMarker(content);
    // A reply still running, cut off before its answer (a crash), or stopped
    // by the user: none has an answer, so every text stays a step.
    const runState = msg && msg.run_state;
    const status = runState || (isCancelMarker(content) ? 'cancelled' : null);

    // Files written this turn, as computed by the history API (workspace.js).
    const canCard = typeof renderArtifactCards === 'function';
    const artifacts = canCard && Array.isArray(msg && msg.artifacts) ? msg.artifacts : [];
    const artifactsHtml = canCard ? renderArtifactCards(artifacts) : '';
    // A sent file shown as a card here needs no download link as well.
    const carded = new Set(artifacts.map(a => a && a.abs_path).filter(Boolean));

    if (status) {
        const steps = ((msg && msg.steps) || []).filter(s => !(s.type === 'content' && isCancelMarker(s.content)));
        stepsHtml = renderStepsHtml(steps, true, carded).stepsHtml + replyStatusHtml(status);
        displayContent = '';
    } else if (msg && msg.steps && msg.steps.length > 0) {
        // New format: ordered steps with interleaved content
        const result = renderStepsHtml(msg.steps, false, carded);
        stepsHtml = result.stepsHtml;
        // The final content (last text after all steps) is the main answer
        displayContent = content || result.lastContentText;
    } else {
        // Legacy format: separate tool_calls + optional reasoning
        const toolCalls = msg && msg.tool_calls;
        const reasoning = msg && msg.reasoning;
        stepsHtml = renderThinkingHtml(reasoning) + renderToolCallsHtml(toolCalls);
    }

    let taskLinkHtml = msg && msg.task_id ? msgTaskLinkHtml(msg.task_id) : '';
    const taskHeading = splitTaskDoneHeading(displayContent);
    if (taskHeading) {
        displayContent = taskHeading.body;
        taskLinkHtml = msgTaskLinkHtml(taskHeading.taskId, true);
    }

    // Self-evolution bubbles get a small badge so the user can feel the agent
    // learned something on its own (text itself stays clean). History replay
    // carries msg.kind; live pushes are identified by the evolution_ request id.
    const isEvolution = (msg && msg.kind === 'evolution')
        || (typeof requestId === 'string' && requestId.startsWith('evolution_'));
    // Tag evolution bubbles with a content key so a later history reload can
    // detect that the persisted copy of this exact bubble is already on screen
    // (the live push uses a random `evolution_` request_id, so a request-id
    // dedupe alone can't match it against the history-loaded copy).
    if (isEvolution) el.dataset.evolutionKey = evolutionContentKey(displayContent);
    const evolutionBadge = isEvolution
        ? `<div class="flex items-center gap-1 mb-1.5 text-xs text-slate-400 dark:text-slate-500">
                <i class="fas fa-seedling text-[11px]"></i>
                <span>${t('evolution_badge')}</span>
           </div>`
        : '';

    // The reply's face is whichever Agent spoke: its uploaded image, or the
    // product logo by default. A shared conversation also labels the bubble,
    // since consecutive bubbles can come from different Agents; a solo chat
    // stays unlabelled but still reflects that Agent's own avatar.
    // A teammate's bubble names itself: the label is what makes it read as
    // someone else answering rather than the Agent changing voice mid-reply.
    const speaker = peer
        ? (findAgent(peer.id) || peer)
        : (botSpeakerAgent(msg, requestId) || findAgent(activeAgentId));
    // Remember who spoke, so a later avatar change can repaint this exact face
    // without re-rendering the whole bubble.
    if (speaker && speaker.id) el.dataset.speakerAgent = speaker.id;
    const faceHtml = `<span class="bot-face">${agentAvatarHTML(speaker, 32)}</span>`;
    const speakerName = ((peer || sharedConversation()) && speaker)
        ? `<div class="bot-speaker">${escapeHtml(speaker.name || speaker.id)}</div>`
        : '';

    el.innerHTML = `
        ${faceHtml}
        <div class="min-w-0 flex-1 max-w-[85%]">
            ${speakerName}
            <div class="bg-panel border border-slate-200 dark:border-white/10 rounded-2xl px-4 py-3 text-sm leading-relaxed msg-content text-slate-700 dark:text-slate-200">
                ${evolutionBadge}
                ${taskLinkHtml}
                ${stepsHtml ? `<div class="agent-steps">${stepsHtml}</div>` : ''}
                <div class="answer-content">${renderMarkdown(displayContent)}</div>
                <div class="media-content">${artifactsHtml}${stepTaskCardsHtml(msg && msg.steps)}${stepScheduleCardsHtml(msg && msg.steps)}${scheduleCardHtml(msg && msg.schedule_task_id, '', true)}</div>
                <div class="bot-audio-slot"></div>
            </div>
            <div class="bot-message-meta flex items-center gap-2 mt-1.5 flex-wrap">
                <span class="text-xs text-slate-400 dark:text-slate-500">${formatTime(timestamp)}</span>
                <button class="copy-msg-btn text-xs text-slate-300 dark:text-slate-600 hover:text-slate-500 dark:hover:text-slate-400 transition-colors cursor-pointer" data-tip-float data-tooltip="${currentLang === 'zh' ? '复制' : 'Copy'}">
                    <i class="fas fa-copy"></i>
                </button>
                <button class="speak-msg-btn text-xs text-slate-300 dark:text-slate-600 hover:text-slate-500 dark:hover:text-slate-400 transition-colors cursor-pointer" data-tip-float data-tooltip="${t('speak_msg')}" style="display:none;">
                    <i class="fas fa-volume-up"></i>
                </button>
                ${renderMessageUsageHtml(msg && msg.usage)}
                ${peer || standalone ? '' : `<button class="regenerate-msg-btn text-xs text-slate-300 dark:text-slate-600 hover:text-primary-400 dark:hover:text-primary-400 transition-colors cursor-pointer" data-tip-float data-tooltip="${t('regenerate_response')}">
                    <i class="fas fa-rotate-right"></i>
                </button>`}
            </div>
        </div>
    `;
    el.querySelector('.answer-content').dataset.rawMd = displayContent;
    if (msg?.extras?.output_truncated) showOutputTruncation(el);
    // Existing TTS attachment (history replay): wire it to the speak button.
    const existingAudio = msg && msg.extras && msg.extras.audio && msg.extras.audio.url;
    if (existingAudio) {
        attachAudioToBotBubble(el, existingAudio, { autoplay: false });
    }
    renderBotSpeakerButton(el, displayContent);
    applyHighlighting(el);
    hydrateScheduleCards(el);
    return el;
}

// A reply's speech shows as a voice pill under the answer. Its speak button
// plays the pill's audio and turns into a stop button while it plays. One
// reply speaks at a time.
let _speechAudio = null;
let _speechBotEl = null;

function _setSpeakState(botEl, state) {
    const btn = botEl && botEl.querySelector('.speak-msg-btn');
    if (!btn) return;
    btn.dataset.state = state;
    const icon = btn.querySelector('i');
    if (icon) {
        icon.className = state === 'loading' ? 'fas fa-spinner fa-spin'
            : state === 'playing' ? 'fas fa-stop' : 'fas fa-volume-up';
    }
    btn.dataset.tooltip = t(state === 'loading' ? 'speak_msg_loading'
        : state === 'playing' ? 'speak_msg_stop' : 'speak_msg');
}

function stopBotSpeech() {
    const audio = _speechAudio;
    const botEl = _speechBotEl;
    _speechAudio = null;
    _speechBotEl = null;
    if (audio) audio.pause();
    if (botEl) _setSpeakState(botEl, 'idle');
}

// Track a reply's pill audio, whether the pill or the speak button started it.
function _bindBotSpeech(botEl, audio) {
    audio.addEventListener('play', () => {
        if (_speechAudio === audio) return;
        stopBotSpeech();
        _speechAudio = audio;
        _speechBotEl = botEl;
        _setSpeakState(botEl, 'playing');
    });
    const settle = () => { if (_speechAudio === audio) stopBotSpeech(); };
    audio.addEventListener('ended', settle);
    audio.addEventListener('pause', settle);
    audio.addEventListener('error', settle);
}

function playBotSpeech(botEl) {
    const audio = botEl && botEl.querySelector('.bot-audio-slot audio');
    if (audio) audio.play().catch(() => {});
}

function _onSpeakClick(btn, botEl, text) {
    if (_speechBotEl === botEl) { stopBotSpeech(); return; }
    if (btn.dataset.state === 'loading') return;
    if (botEl.dataset.audioUrl) { playBotSpeech(botEl); return; }
    if (text) _triggerManualTts(botEl, text);
}

// Shown while the stream waits on the reply's speech after `done`.
function setBotSpeechLoading(botEl, on) {
    const btn = botEl && botEl.querySelector('.speak-msg-btn');
    if (!btn) return;
    if (on) {
        btn.style.display = '';
        _setSpeakState(botEl, 'loading');
    } else if (btn.dataset.state === 'loading') {
        _setSpeakState(botEl, 'idle');
    }
}

// Give a bot bubble its speech as a voice pill, from a live TTS push, a
// manual read-aloud or history replay. History replay never autoplays.
// Silent failures: never throws.
function attachAudioToBotBubble(botEl, audioUrl, opts) {
    try {
        if (!botEl || !audioUrl) return;
        const slot = botEl.querySelector('.bot-audio-slot');
        if (!slot) return;
        if (botEl.dataset.audioUrl !== audioUrl) {
            if (_speechBotEl === botEl) stopBotSpeech();
            botEl.dataset.audioUrl = audioUrl;
            slot.innerHTML = '';
            slot.style.marginTop = '6px';
            const pill = renderVoicePill(audioUrl);
            slot.appendChild(pill);
            _bindBotSpeech(botEl, pill.querySelector('audio'));
            // The pill makes the bubble taller; keep a reader at the bottom there.
            if (botEl.isConnected) refreshChatScrollControls();
        }
        const btn = botEl.querySelector('.speak-msg-btn');
        if (btn) {
            btn.style.display = '';
            if (!btn.onclick) btn.onclick = () => _onSpeakClick(btn, botEl, '');
        }
        setBotSpeechLoading(botEl, false);
        if (opts && opts.autoplay && botEl.isConnected) playBotSpeech(botEl);
    } catch (_) { /* silent */ }
}

function pendingVoiceAttachmentKey(sid, botSeq) {
    return `${sid}:${botSeq}`;
}

function rememberPendingVoiceAttachment(sid, botSeq, audioUrl) {
    if (!sid || botSeq === undefined || botSeq === null || !audioUrl) return;
    const key = pendingVoiceAttachmentKey(sid, botSeq);
    const pending = {
        sid,
        botSeq: String(botSeq),
        audioUrl,
        expiresAt: Date.now() + PENDING_VOICE_ATTACH_TTL_MS,
    };
    pendingVoiceAttachments.delete(key);
    pendingVoiceAttachments.set(key, pending);

    while (pendingVoiceAttachments.size > PENDING_VOICE_ATTACH_MAX) {
        pendingVoiceAttachments.delete(pendingVoiceAttachments.keys().next().value);
    }
    setTimeout(() => {
        if (pendingVoiceAttachments.get(key) === pending) {
            pendingVoiceAttachments.delete(key);
        }
    }, PENDING_VOICE_ATTACH_TTL_MS);
}

// A reply's speech plays by itself only while nothing has been asked since:
// speech that finishes after a newer question would cut into its answer.
function isLatestReply(botEl) {
    for (let el = botEl.nextElementSibling; el; el = el.nextElementSibling) {
        if (el.classList.contains('user-message-group')) return false;
    }
    return true;
}

function flushPendingVoiceAttachments(sid, autoplay) {
    if (!sid || sid !== sessionId) return 0;
    const now = Date.now();
    let attached = 0;
    pendingVoiceAttachments.forEach((pending, key) => {
        if (pending.expiresAt <= now) {
            pendingVoiceAttachments.delete(key);
            return;
        }
        if (pending.sid !== sid) return;
        const botEl = Array.from(
            messagesDiv.querySelectorAll('.bot-message-group[data-seq]')
        ).find(el => el.dataset.seq === pending.botSeq);
        if (!botEl) return;
        attachAudioToBotBubble(botEl, pending.audioUrl, { autoplay: !!autoplay && isLatestReply(botEl) });
        pendingVoiceAttachments.delete(key);
        attached++;
    });
    return attached;
}

// Build a compact play/pause + progress + duration pill that wraps a
// hidden <audio>. Returns the root element; safe to embed anywhere.
function renderVoicePill(audioUrl) {
    const wrap = document.createElement('div');
    wrap.className = 'voice-pill';
    wrap.innerHTML = `
        <button type="button" class="voice-pill-btn" data-state="play" aria-label="play">
            <i class="fas fa-play"></i>
        </button>
        <div class="voice-pill-track"><div class="voice-pill-fill"></div></div>
        <span class="voice-pill-time">0:00</span>
        <a class="voice-pill-dl" href="${audioUrl}" download="${escapeHtml(audioUrl.split('?')[0].split('/').pop() || 'voice')}" data-tip-float data-tooltip="${t('voice_download')}" aria-label="${t('voice_download')}">
            <i class="fas fa-download"></i>
        </a>
        <audio preload="metadata" src="${audioUrl}"></audio>
    `;
    const btn = wrap.querySelector('.voice-pill-btn');
    const fill = wrap.querySelector('.voice-pill-fill');
    const timeEl = wrap.querySelector('.voice-pill-time');
    const audio = wrap.querySelector('audio');

    const fmt = (s) => {
        if (!isFinite(s) || s < 0) s = 0;
        const m = Math.floor(s / 60);
        const r = Math.floor(s % 60);
        return `${m}:${r < 10 ? '0' : ''}${r}`;
    };
    const setIcon = (state) => {
        btn.dataset.state = state;
        btn.querySelector('i').className = state === 'stop' ? 'fas fa-stop' : 'fas fa-play';
        btn.setAttribute('aria-label', state === 'stop' ? 'stop' : 'play');
    };

    // Speech still being synthesized streams in with no duration yet
    // (Infinity): until it is known, the pill counts up the time played.
    const known = () => audio.duration > 0 && isFinite(audio.duration);
    audio.addEventListener('loadedmetadata', () => {
        if (known()) timeEl.textContent = fmt(audio.duration);
    });
    audio.addEventListener('durationchange', () => {
        if (known() && audio.paused) timeEl.textContent = fmt(audio.duration);
    });
    audio.addEventListener('timeupdate', () => {
        if (known()) {
            fill.style.width = `${Math.min(100, (audio.currentTime / audio.duration) * 100)}%`;
            timeEl.textContent = fmt(audio.duration - audio.currentTime);
        } else if (!audio.paused) {
            timeEl.textContent = fmt(audio.currentTime);
        }
    });
    audio.addEventListener('ended', () => {
        setIcon('play');
        fill.style.width = '0%';
        timeEl.textContent = fmt(known() ? audio.duration : 0);
    });
    audio.addEventListener('play', () => {
        setIcon('stop');
        // One voice plays at a time, a reply's or the user's own.
        document.querySelectorAll('.voice-pill audio').forEach(other => {
            if (other !== audio) other.pause();
        });
    });
    // Stopping, like the desktop's, starts it over next time.
    audio.addEventListener('pause', () => {
        setIcon('play');
        if (!audio.ended) audio.currentTime = 0;
        if (!known()) timeEl.textContent = fmt(0);
    });

    btn.addEventListener('click', (e) => {
        e.stopPropagation();
        if (audio.paused) {
            audio.play().catch(() => {});
        } else {
            audio.pause();
        }
    });
    return wrap;
}

// Wire the "read aloud" button. A bubble without audio only shows it when
// TTS is configured, probed lazily via /api/models so we don't expose the
// button when nothing can synthesize speech.
function renderBotSpeakerButton(botEl, text) {
    if (!botEl || !text || !text.trim()) return;
    const btn = botEl.querySelector('.speak-msg-btn');
    if (!btn) return;
    btn.onclick = () => _onSpeakClick(btn, botEl, text);
    if (botEl.dataset.audioUrl) return;
    _isTtsReady().then(ready => {
        if (ready) btn.style.display = '';
    });
}

let _ttsReadyPromise = null;
let _ttsReadyTs = 0;
function _isTtsReady() {
    if (!accountIsAdmin()) return Promise.resolve(false);  // the model setup is not theirs to read
    // Cache for 30s to avoid hammering /api/models on every bubble.
    if (_ttsReadyPromise && Date.now() - _ttsReadyTs < 30000) {
        return _ttsReadyPromise;
    }
    _ttsReadyTs = Date.now();
    _ttsReadyPromise = fetch('/api/models')
        .then(r => r.json())
        .then(data => {
            const tts = data && data.capabilities && data.capabilities.tts;
            if (!tts) return false;
            return Boolean(tts.current_provider || tts.suggested_provider);
        })
        .catch(() => false);
    return _ttsReadyPromise;
}

function _triggerManualTts(botEl, text) {
    _setSpeakState(botEl, 'loading');
    const payload = { text, session_id: sessionId };
    const rawSeq = botEl.dataset.seq;
    const messageSeq = rawSeq === undefined || rawSeq === '' ? null : Number(rawSeq);
    if (Number.isInteger(messageSeq) && messageSeq >= 0) payload.message_seq = messageSeq;
    fetch('/api/voice/tts', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
    })
        .then(r => r.json())
        .then(data => {
            if (data && data.status === 'success' && data.audio_url) {
                attachAudioToBotBubble(botEl, data.audio_url, { autoplay: true });
                return true;
            }
            return false;
        })
        .catch(() => false)
        .then(ok => {
            setBotSpeechLoading(botEl, false);
            if (!ok) _flashSpeakFailed(botEl);
        });
}

function _flashSpeakFailed(botEl) {
    const btn = botEl.querySelector('.speak-msg-btn');
    if (!btn) return;
    btn.dataset.tooltip = t('speak_msg_failed');
    setTimeout(() => {
        if (btn.dataset.state === 'idle') btn.dataset.tooltip = t('speak_msg');
    }, 2500);
}

function addUserMessage(content, timestamp, attachments) {
    cancelChatScrollForNavigation();
    const el = createUserMessageEl(content, timestamp, attachments);
    messagesDiv.appendChild(el);
    _autoScrollEnabled = true;
    scrollChatToBottom(true);
}

function addBotMessage(content, timestamp, requestId, msg) {
    const el = createBotMessageEl(content, timestamp, requestId, msg);
    messagesDiv.appendChild(el);
    refreshChatScrollControls();
    _updateScrollToBottomBtn();
}

// Bumped to call off the bottom re-pins of a first load that have not run yet,
// when the view is sent elsewhere in the conversation (chat/timeline.js).
let historyPinToken = 0;
let historyPinSession = '';

function cancelHistoryBottomPins() {
    historyPinToken++;
}

function cancelChatScrollForNavigation() {
    cancelHistoryBottomPins();
    if (typeof cancelQueuedChatScroll === 'function') cancelQueuedChatScroll();
    _autoScrollEnabled = false;
    _updateScrollToBottomBtn();
}

// The follow-the-bottom state belongs to the conversation on screen: a reader
// who scrolled up in one session must not leave the next one stuck mid-list.
function resetChatScrollForSession() {
    cancelHistoryBottomPins();
    if (typeof cancelQueuedChatScroll === 'function') cancelQueuedChatScroll();
    _autoScrollEnabled = true;
    _lastScrollTop = 0;
    _updateScrollToBottomBtn();
}

// Load conversation history from the server (page 1 = most recent messages).
// Subsequent pages prepend older messages when the user scrolls to the top.
// With untilSeq, every page from `page` back to the one holding that message
// arrives in a single request (the message navigator's long jumps).
function loadHistory(page, untilSeq) {
    if (historyLoading) return Promise.resolve();
    historyLoading = true;
    const historySessionId = sessionId;
    const historyKey = runtimeSessionKey(historySessionId);
    const requestAtLoad = page === 1 ? sessionActiveRequest[historyKey] : null;
    const epoch = historyEpoch;

    // A shared conversation labels each bubble with its author and paints the
    // right face. That resolution needs this session's team roster (_sessCfg),
    // which loads asynchronously; without it every replayed bubble falls back
    // to the owner's avatar and loses its name. Make sure the roster is in hand
    // before rendering so a reload looks exactly like the live conversation.
    const ready = _sessCfg ? Promise.resolve() : refreshSessionSettings().catch(() => {});

    const until = untilSeq != null ? `&until_seq=${encodeURIComponent(untilSeq)}` : '';
    return ready.then(() => fetch(`/api/history?session_id=${encodeURIComponent(historySessionId)}&page=${page}&page_size=20${until}`)
        .then(r => r.json())
        .then(data => {
            // A response from a session we have since left must never render
            // into the new session's message list.
            if (historySessionId !== sessionId || epoch !== historyEpoch) return;
            if (data.status !== 'success' || data.messages.length === 0) return;

            const prevScrollHeight = messagesDiv.scrollHeight;
            const prevScrollTop = messagesDiv.scrollTop;
            const isFirstLoad = page === 1;

            // On first load, remove the welcome screen if history exists
            if (isFirstLoad) {
                const ws = document.getElementById('welcome-screen');
                if (ws) ws.remove();
                pruneLazyStepBodies();
            }

            // Build a fragment of history message elements in chronological order
            const fragment = document.createDocumentFragment();

            if (data.has_more && page > 1) {
                // Keep the "load more" sentinel in place (inserted below)
            }

            const ctxStartSeq = data.context_start_seq || 0;
            let dividerInserted = false;

            // A reply this page already streams owns its unfinished turn, so the
            // stored copy stays out. Otherwise a reply still in flight on the
            // server (the page was reloaded mid-reply) is picked up once, and
            // continues in the bubble of its stored steps. So is one this page
            // streams without having all of it (see _reattachStream).
            const localRequest = isFirstLoad ? sessionActiveRequest[historyKey] : null;
            const partialHere = !!localRequest && !!streamBuffers[localRequest]?.partial;
            const streamedHere = !!localRequest && !partialHere;
            const active = isFirstLoad && !streamedHere ? data.active_request : null;
            const resume = active && active.request_id
                && expiredResumes.get(active.request_id) !== (active.after_seq || 0) ? active : null;
            let resumeEl = null;

            // The stored copy takes over: what the stream drew while this was
            // loading would show the same reply twice.
            if (requestAtLoad && !streamedHere) {
                messagesDiv.querySelectorAll(`[data-request-id="${CSS.escape(requestAtLoad)}"]`)
                    .forEach(el => el.remove());
            }
            // Nothing left to follow: the reply ended while this was loading.
            if (partialHere && (!resume || resume.request_id !== localRequest)) {
                detachLocalStream(localRequest);
                delete sessionActiveRequest[historyKey];
                refreshSessionStatus();
                resetSendBtnSendMode();
                onTurnSettled(historyKey, 'background');
            }

            data.messages.forEach(msg => {
                const hasContent = msg.content && msg.content.trim();
                const hasToolCalls = msg.role === 'assistant' && msg.tool_calls && msg.tool_calls.length > 0;
                const hasSteps = msg.role === 'assistant' && msg.steps && msg.steps.length > 0;
                const runState = msg.role === 'assistant' && msg.run_state;
                if (!hasContent && !hasToolCalls && !hasSteps && !runState) return;
                if (runState === 'running' && streamedHere) return;

                // Insert context divider when transitioning from above to below boundary
                if (ctxStartSeq > 0 && !dividerInserted && msg._seq !== undefined && msg._seq >= ctxStartSeq) {
                    dividerInserted = true;
                    const divider = document.createElement('div');
                    divider.className = 'context-divider';
                    divider.innerHTML = `<span>${t('context_cleared')}</span>`;
                    fragment.appendChild(divider);
                }

                // Skip a persisted self-evolution bubble whose live push copy is
                // already on screen. The push uses a random `evolution_` request
                // id that history can't carry, so dedupe on the content key set
                // by createBotMessageEl. Without this the same learning shows as
                // two identical bubbles after a reload.
                if (msg.role === 'assistant' && msg.kind === 'evolution') {
                    const key = evolutionContentKey(msg.content || '');
                    if (key && (
                        messagesDiv.querySelector(`[data-evolution-key="${CSS.escape(key)}"]`)
                        || fragment.querySelector(`[data-evolution-key="${CSS.escape(key)}"]`)
                    )) {
                        return;
                    }
                }

                const ts = new Date(msg.created_at * 1000);
                if (msg.role === 'user') {
                    const el = createUserMessageEl(msg.content, ts, undefined, msg.extras?.voice?.url);
                    if (msg._seq !== undefined) el.dataset.seq = msg._seq;
                    fragment.appendChild(el);
                    return;
                }
                // One stored turn can be several bubbles: a hand-off showed the
                // teammate answering in its own. The seq identifies the stored
                // message, so it goes on the last bubble — the one edit, delete
                // and regenerate act on.
                const parts = splitAssistantTurn(msg);
                parts.forEach((part, i) => {
                    const isLast = i === parts.length - 1;
                    // Only the closing bubble of the turn is the unfinished one.
                    const partMsg = runState && !isLast
                        ? Object.assign({}, part.msg, { run_state: null })
                        : part.msg;
                    const el = createBotMessageEl(partMsg.content || '', ts, null, partMsg, part.peer);
                    if (msg._seq !== undefined && isLast && !part.peer) {
                        el.dataset.seq = msg._seq;
                    }
                    if (resume && runState === 'running' && isLast && !part.peer) resumeEl = el;
                    fragment.appendChild(el);
                });
            });

            // If context was cleared but no new messages exist yet, append divider at the end
            if (ctxStartSeq > 0 && !dividerInserted) {
                const divider = document.createElement('div');
                divider.className = 'context-divider';
                divider.innerHTML = `<span>${t('context_cleared')}</span>`;
                fragment.appendChild(divider);
            }

            // Prepend history above any existing messages
            const sentinel = document.getElementById('history-load-more');
            const insertBefore = sentinel ? sentinel.nextSibling : messagesDiv.firstChild;
            messagesDiv.insertBefore(fragment, insertBefore);
            updateEditButtonsState();
            // Only under the latest reply, so a reload keeps its buttons.
            if (isFirstLoad && !resume) {
                const replies = messagesDiv.querySelectorAll('.bot-message-group');
                attachPendingApprovals(replies[replies.length - 1]);
            }
            // A background voice_attach can arrive before this history
            // fragment creates its target bubble. Retry now that seq metadata
            // is present in the DOM; do not autoplay delayed attachments.
            if (isFirstLoad) {
                flushPendingVoiceAttachments(historySessionId, false);
            }

            // Follow the in-flight reply from where the stored steps end. With
            // no bubble of its own to write on (nothing stored yet, or a
            // teammate spoke last) it continues in a fresh one.
            if (resume) {
                detachLocalStream(resume.request_id);
                setSendBtnCancelMode(resume.request_id);
                startSSE(
                    resume.request_id,
                    resumeEl ? null : addLoadingIndicator(),
                    new Date(), null,
                    { el: resumeEl, afterSeq: resume.after_seq || 0 }
                );
            }

            // Older pages load as the reader nears the top (chat/state.js);
            // the sentinel only marks that more history exists.
            if (data.has_more) {
                if (!document.getElementById('history-load-more')) {
                    const sentinel = document.createElement('div');
                    sentinel.id = 'history-load-more';
                    sentinel.className = 'flex justify-center py-3 text-xs text-slate-400 dark:text-slate-500';
                    sentinel.innerHTML = '<i class="fas fa-spinner fa-spin" aria-hidden="true"></i>';
                    messagesDiv.insertBefore(sentinel, messagesDiv.firstChild);
                }
            } else {
                const sentinel = document.getElementById('history-load-more');
                if (sentinel) sentinel.remove();
            }

            historyHasMore = data.has_more;
            historyPage = data.page || page;

            // Rebuild the navigation rail from the full user-message index on
            // the first load of a session (later pages don't change the index).
            if (isFirstLoad && typeof refreshTimeline === 'function') {
                refreshTimeline();
            }

            if (isFirstLoad) {
                // Re-pin late media/layout only while the reader has not moved.
                const pin = ++historyPinToken;
                historyPinSession = historySessionId;
                const repin = () => {
                    if (pin === historyPinToken && historyPinSession === sessionId && _autoScrollEnabled) scrollChatToBottom();
                    else refreshChatScrollControls();
                };
                requestAnimationFrame(repin);
                [120, 350, 700].forEach(d => setTimeout(repin, d));
            } else {
                // Restore scroll position so loading older messages doesn't jump the
                // view. Offset from where the reader was, not from the top: a page
                // can also be pulled in from mid-list (the message navigator).
                messagesDiv.scrollTop = prevScrollTop + (messagesDiv.scrollHeight - prevScrollHeight);
            }
        })
        .catch(() => {})
        .finally(() => {
            // A stale load must not unlock the one that replaced it.
            if (epoch === historyEpoch) historyLoading = false;
            renderComposerIdentity();
        }));
}

function addLoadingIndicator() {
    const el = document.createElement('div');
    el.className = 'flex gap-3 px-4 sm:px-6 py-3 loading-indicator';
    // Starts on the conversation's own Agent; setLoadingSpeaker swaps the face
    // once the server says who actually took the turn (an addressed teammate).
    el.innerHTML = `
        <span class="bot-face">${agentAvatarHTML(findAgent(activeAgentId), 32)}</span>
        <div class="bg-panel border border-slate-200 dark:border-white/10 rounded-2xl px-4 py-3">
            <div class="flex items-center gap-1.5">
                <span class="w-2 h-2 rounded-full bg-primary-400 animate-pulse-dot" style="animation-delay: 0s"></span>
                <span class="w-2 h-2 rounded-full bg-primary-400 animate-pulse-dot" style="animation-delay: 0.2s"></span>
                <span class="w-2 h-2 rounded-full bg-primary-400 animate-pulse-dot" style="animation-delay: 0.4s"></span>
            </div>
        </div>
    `;
    messagesDiv.appendChild(el);
    scrollChatToBottom();
    return el;
}

