/* Sending, regenerating, SSE streaming and the polling fallback.
   Split out of console.js. These are classic scripts sharing one global
   scope; see channel/web/README.md before changing the load order. */

// Regenerate bot response: find the preceding user message and resend it
async function regenerateResponse(botMsgEl) {
    if (botMsgEl.dataset.standalone) return;
    let prevEl = botMsgEl.previousElementSibling;
    while (prevEl && !prevEl.classList.contains('user-message-group')) {
        prevEl = prevEl.previousElementSibling;
    }

    if (!prevEl) {
        console.warn('No preceding user message found');
        return;
    }

    const userContent = prevEl.dataset.rawContent || '';
    const attachments = messageAttachments(prevEl);
    const voiceUrl = prevEl.dataset.voiceUrl;
    if (!userContent && !attachments.length) {
        console.warn('No content in preceding user message');
        return;
    }

    // Delete both the old user message AND bot reply from database
    // (because /message will create a fresh user message + new bot reply)
    // Must await to ensure delete completes before /message is sent
    const owner = chatTurnOwner();
    const regenAddressedList = typeof addressedAgentIds === 'function'
        ? addressedAgentIds(userContent)
        : [];
    const regenAddressed = regenAddressedList[0] || addressedAgentId(userContent);
    const userSeq = prevEl.dataset.seq;
    if (userSeq && !await deletePersistedMessage(userSeq, { delete_user: true })) return;

    // Remove the old user message and every reply to it from DOM: several
    // teammates may have answered. A pushed result in between stays.
    let nextEl = prevEl.nextElementSibling;
    while (nextEl && !nextEl.classList.contains('user-message-group')) {
        const el = nextEl;
        nextEl = el.nextElementSibling;
        if (el.classList.contains('bot-message-group') && !el.dataset.standalone) el.remove();
    }
    prevEl.remove();

    // The original turn was deleted even if the user switched chats while
    // waiting. Complete its replacement without drawing in the new chat.
    const timestamp = new Date();
    let loadingEl = null;
    if (isCurrentTurnOwner(owner)) {
        if (voiceUrl) addUserVoiceMessage(voiceUrl, userContent, timestamp);
        else addUserMessage(userContent, timestamp, attachments);
        loadingEl = addLoadingIndicator();
    }
    const body = { ...owner, message: userContent, stream: true, tool_confirm: true, timestamp: timestamp.toISOString(), lang: currentLang };
    if (attachments.length) body.attachments = attachmentPayload(attachments);
    if (regenAddressed) body.speaker_agent_id = regenAddressed;
    if (regenAddressedList.length > 1) body.speaker_agent_ids = regenAddressedList;
    if (voiceUrl) Object.assign(body, { is_voice: true, voice_url: voiceUrl });
    postChatTurn(body, loadingEl, timestamp);
}

// What the server needs of each attached file.
function attachmentPayload(attachments) {
    return attachments.map(a => ({
        file_path: a.file_path,
        file_name: a.file_name,
        file_type: a.file_type,
        file_count: a.file_count,
    }));
}

function chatTurnOwner() {
    return { session_id: sessionId, agent_id: activeAgentId || defaultAgentId };
}

function isCurrentTurnOwner(owner) {
    return owner.session_id === sessionId && owner.agent_id === (activeAgentId || defaultAgentId);
}

function sendMessage() {
    // Do NOT branch on sendBtnMode here: Enter should always send (so
    // typing "/cancel" submits normally). Cancel is wired only to the
    // send button's pointer click — see send-btn listener above.
    if (typeof voiceInput !== 'undefined' && voiceInput.deferSend()) return;

    const rawText = chatInput.value.trim();
    const quoteText = typeof getComposerQuote === 'function' ? getComposerQuote() : '';
    if (!rawText && !quoteText && pendingAttachments.length === 0) return;

    const text = quoteText && typeof formatQuotedMessage === 'function'
        ? formatQuotedMessage(quoteText, rawText)
        : rawText;

    const queued = shouldQueueMessage(text);
    // An upload still in flight has no path yet, so the message would leave
    // without its file. Only stopping and steering don't wait for it.
    if (pendingAttachments.some(a => a._uploading) && !_bypassesQueue(text)) {
        _wsToast(t('queue_uploading'));
        return;
    }

    const attachments = pendingAttachments.filter(a => !a._uploading);
    const spoken = typeof composerSpoken !== 'undefined' && composerSpoken;
    if (queued && !enqueueMessage(text, attachments, { raw: rawText, quote: quoteText, spoken })) return;
    if (spoken) composerSpoken = false;

    if (rawText) {
        inputHistory.push(rawText);
        historyIdx = -1;
        historySavedDraft = '';
    }

    chatInput.value = '';
    resetComposerHeight();
    pendingAttachments = pendingAttachments.filter(a => a._uploading);
    renderAttachmentPreview();
    if (typeof clearComposerQuote === 'function') clearComposerQuote();
    saveComposerDraft();
    if (queued) return;

    dispatchMessage(text, attachments, spoken);
}

// Post one user turn and stream its reply. The composer is not touched here:
// a waiting message goes out through this too, while the user may be typing.
// `spoken`: the text was dictated, so the reply may be read out.
function dispatchMessage(text, attachments, spoken) {
    const ws = document.getElementById('welcome-screen');
    const isFirstMessage = !!ws;
    if (ws) ws.remove();

    const titleInfo = (isFirstMessage && text) ? { sid: sessionId, userMsg: text } : null;
    syncTeamFromText(text);
    renderComposerIdentity();

    const timestamp = new Date();
    addUserMessage(text, timestamp, attachments);

    const loadingEl = addLoadingIndicator();

    sendBtn.disabled = true;
    if (typeof resetTurnArtifacts === 'function') resetTurnArtifacts();
    const dispatchKey = runtimeSessionKey(sessionId);
    dispatchingKeys.add(dispatchKey);

    const body = { ...chatTurnOwner(), message: text, stream: true, tool_confirm: true, timestamp: timestamp.toISOString(), lang: currentLang };
    // Naming one or more teammates hands them the turn in order. Sent
    // explicitly because the composer already knows who it wrote, and the
    // server re-checks it either way.
    const addressedList = typeof addressedAgentIds === 'function'
        ? addressedAgentIds(text)
        : [];
    const addressed = addressedList[0] || addressedAgentId(text);
    if (addressed) body.speaker_agent_id = addressed;
    if (addressedList.length > 1) body.speaker_agent_ids = addressedList;
    if (spoken) body.is_voice = true;
    if (attachments.length > 0) body.attachments = attachmentPayload(attachments);

    postChatTurn(body, loadingEl, timestamp, titleInfo, dispatchKey);
}

// Keep sends, retries and acknowledgements scoped to the original conversation.
// Only composer sends own a dispatch key in the message queue.
function postChatTurn(body, loadingEl, timestamp, titleInfo, dispatchKey) {
    const owner = { session_id: body.session_id, agent_id: body.agent_id };
    const url = `/message?agent_id=${encodeURIComponent(owner.agent_id)}`;
    const MAX_RETRIES = 2;

    function failed(key) {
        loadingEl?.remove();
        if (isCurrentTurnOwner(owner)) {
            addBotMessage(t(key), new Date());
            resetSendBtnSendMode();
        }
        if (dispatchKey) onDispatchFailed(dispatchKey);
    }

    function postWithRetry(attempt) {
        fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body)
        })
        .then(r => r.json())
        .then(data => {
            if (data.status !== 'success') {
                failed('error_send');
                return;
            }
            const active = isCurrentTurnOwner(owner);
            rememberLiveSpeaker(data);
            if (active) setLoadingSpeaker(loadingEl, data.request_id);
            // Title on acceptance, even if the reply will finish in the background.
            if (titleInfo && !data.inline_reply) {
                generateSessionTitle(titleInfo.sid, titleInfo.userMsg, '', owner.agent_id);
            }
            if (dispatchKey) dispatchingKeys.delete(dispatchKey);
            if (data.inline_reply) {
                loadingEl?.remove();
                if (active) {
                    addBotMessage(data.inline_reply, new Date());
                    if (dispatchKey) updateSendBtnState();
                }
            } else if (data.stream) {
                if (active) setSendBtnCancelMode(data.request_id);
                startSSE(data.request_id, loadingEl, timestamp, null, null, owner);
                return;
            } else if (loadingEl) {
                loadingContainers[data.request_id] = loadingEl;
            }
            if (dispatchKey) onTurnSettled(dispatchKey, 'done');
        }, err => {
            if (err.name === 'AbortError') {
                failed('error_timeout');
            } else if (attempt < MAX_RETRIES) {
                setTimeout(() => postWithRetry(attempt + 1), 1000 * (attempt + 1));
            } else {
                failed('error_send');
            }
        });
    }
    postWithRetry(0);
}

function reloadHistoryView() {
    stopBotSpeech();
    messagesDiv.innerHTML = '';
    historyPage = 0;
    historyHasMore = false;
    historyLoading = false;
    historyEpoch++;
    loadHistory(1);
}

// `resume` ({ el, afterSeq }) picks up a reply already in flight: events up to
// afterSeq are skipped, and `el`, the bubble of its stored steps, is written on.
function startSSE(requestId, loadingEl, timestamp, replayItems, resume, owner = chatTurnOwner()) {
    let botEl = null;
    let stepsEl = null;    // .agent-steps  (thinking summaries + tool indicators)
    let contentEl = null;  // .answer-content (final streaming answer)
    let mediaEl = null;    // .media-content (images & file attachments)
    let accumulatedText = '';
    const toolElements = new Map();
    let currentReasoningEl = null;  // live reasoning bubble
    let reasoningText = '';
    let reasoningStartTime = 0;
    let done = false;
    let mainDone = false;
    let completedBotSeq = null;
    let cancelled = false;
    // Set when a stop hands the conversation to the next message right away:
    // the rest of this stream still fills its own bubble, nothing else.
    let handedOff = false;
    let lastSeq = (resume && resume.afterSeq) || 0;

    // Who the bubble currently being written belongs to. A delegation hands the
    // floor to a teammate partway through the turn: the teammate's reply gets
    // its own bubble, and when it ends the floor returns to whoever held it
    // before. Nesting therefore reads as a flat run of turns, in the order they
    // happened, rather than turns buried inside each other.
    const speakerStack = [];
    const peerSpeaker = () => (speakerStack.length ? speakerStack[speakerStack.length - 1] : null);

    // Seal the current bubble so whatever comes next starts a new one. In-flight
    // tools are deliberately left alone: the delegating call is still running
    // while its teammate speaks, and its card should keep spinning.
    function closeBubble() {
        if (currentReasoningEl) {
            finalizeThinking(currentReasoningEl, reasoningStartTime, reasoningText);
            currentReasoningEl = null;
            reasoningText = '';
        }
        if (botEl && contentEl) {
            if (accumulatedText.trim()) {
                contentEl.innerHTML = renderMarkdown(accumulatedText);
                contentEl.dataset.rawMd = accumulatedText;
                const copyBtn = botEl.querySelector('.copy-msg-btn');
                if (copyBtn) copyBtn.style.display = '';
            }
            contentEl.classList.remove('sse-streaming');
            applyHighlighting(botEl);
        }
        accumulatedText = '';
        botEl = null;
        stepsEl = null;
        contentEl = null;
        mediaEl = null;
    }

    // A stream can end while tools are still marked in-flight (cancel, dropped
    // connection). Settle them so nothing spins forever.
    function settlePendingTools() {
        toolElements.forEach(el => {
            el.classList.remove('tool-streaming');
            const icon = el.querySelector('.tool-icon');
            if (icon) icon.className = 'fas fa-minus text-slate-400 flex-shrink-0 tool-icon';
        });
        toolElements.clear();
    }

    // The session this stream belongs to. Sessions run in parallel: the user
    // may switch to another session while this one is still streaming. The
    // stream keeps running in the background (so the reply still completes and
    // persists); when foreign it does not touch the view but still records
    // every event into a buffer, so returning to the session can rebuild the
    // bubble by replaying the buffer and then resume live rendering.
    const { session_id: ownerSession, agent_id: ownerAgent } = owner;
    const ownerKey = runtimeSessionKey(ownerSession, ownerAgent);
    const isActive = () => isCurrentTurnOwner(owner);
    sessionActiveRequest[ownerKey] = requestId;
    // An earlier result's dot must not resurface while this reply is running.
    if (typeof clearSessionUnread === 'function') clearSessionUnread(ownerSession, ownerAgent);
    updateEditButtonsState();
    refreshSessionStatus();
    // Per-request event buffer used to rebuild the bubble on re-attach.
    // A resumed reply only sees what came after its stored steps.
    const buffer = streamBuffers[requestId] || { items: [], timestamp, partial: !!resume };
    streamBuffers[requestId] = buffer;
    // The conversation is free again once the answer is stored ("done"): with
    // auto TTS on, the stream stays open up to a minute longer for the audio,
    // and the next message must not wait for that.
    const releaseOwner = () => {
        if (sessionActiveRequest[ownerKey] !== requestId) return;
        delete sessionActiveRequest[ownerKey];
        updateEditButtonsState();
        refreshSessionStatus();
        onTurnSettled(ownerKey, cancelled ? 'stopped' : (mainDone ? 'done' : 'failed'));
    };
    const clearOwnerRequest = () => {
        releaseOwner();
        delete streamBuffers[requestId];
    };
    // After "done" the next turn may already own the composer and the view;
    // only the audio tail of this one is left to handle then.
    const ownsComposer = () => !handedOff && (!mainDone || !(typeof isConversationBusy === 'function'
        ? isConversationBusy(ownerKey)
        : sessionActiveRequest[ownerKey]));
    const resetComposer = () => { if (!handedOff && isActive()) resetSendBtnSendMode(); };

    const MAX_RECONNECTS = 10;
    const RECONNECT_BASE_MS = 1000;
    let reconnectCount = 0;

    function ensureBotEl() {
        if (botEl) return;
        if (loadingEl) { loadingEl.remove(); loadingEl = null; }
        botEl = document.createElement('div');
        botEl.className = 'flex gap-3 px-4 sm:px-6 py-3 bot-message-group';
        botEl.dataset.requestId = requestId;
        // Regenerate button starts hidden; it's revealed in the "done"
        // event handler once seq metadata arrives from the backend.
        // The streaming face is whoever is answering this request: the addressed
        // teammate if one was named, else the conversation's own Agent. Wrapped
        // in .bot-face so a later avatar change repaints it like any bubble.
        const peer = peerSpeaker();
        const speaker = peer || liveSpeakerAgent(requestId);
        if (speaker && speaker.id) botEl.dataset.speakerAgent = speaker.id;
        // Marks the bubble as belonging to a teammate rather than to the Agent
        // this request was addressed to, so lookups for "the reply" skip it.
        if (peer) botEl.dataset.peerBubble = '1';
        // In a group the bubble is labelled with its author while it streams,
        // exactly as the replayed history shows it — a solo chat stays unlabelled.
        // A teammate's bubble is always labelled: the label is what makes it read
        // as someone else answering instead of the Agent changing voice mid-reply.
        const speakerName = ((peer || sharedConversation()) && speaker)
            ? `<div class="bot-speaker">${escapeHtml(speaker.name || speaker.id)}</div>`
            : '';
        botEl.innerHTML = `
            <span class="bot-face">${agentAvatarHTML(speaker, 32)}</span>
            <div class="min-w-0 flex-1 max-w-[85%]">
                ${speakerName}
                <div class="bg-panel border border-slate-200 dark:border-white/10 rounded-2xl px-4 py-3 text-sm leading-relaxed msg-content text-slate-700 dark:text-slate-200">
                    <div class="agent-steps"></div>
                    <div class="answer-content sse-streaming"></div>
                    <div class="media-content"></div>
                    <div class="bot-audio-slot"></div>
                </div>
                <div class="bot-message-meta flex items-center gap-2 mt-1.5 flex-wrap">
                    <span class="text-xs text-slate-400 dark:text-slate-500">${formatTime(timestamp)}</span>
                    <button class="copy-msg-btn text-xs text-slate-300 dark:text-slate-600 hover:text-slate-500 dark:hover:text-slate-400 transition-colors cursor-pointer" data-tip-float data-tooltip="${currentLang === 'zh' ? '复制' : 'Copy'}" style="display:none">
                        <i class="fas fa-copy"></i>
                    </button>
                    <button class="speak-msg-btn text-xs text-slate-300 dark:text-slate-600 hover:text-slate-500 dark:hover:text-slate-400 transition-colors cursor-pointer" data-tip-float data-tooltip="${t('speak_msg')}" style="display:none;">
                        <i class="fas fa-volume-up"></i>
                    </button>
                    <button class="regenerate-msg-btn text-xs text-slate-300 dark:text-slate-600 hover:text-primary-400 dark:hover:text-primary-400 transition-colors cursor-pointer" data-tip-float data-tooltip="${t('regenerate_response')}" style="display:none;">
                        <i class="fas fa-rotate-right"></i>
                    </button>
                </div>
            </div>
        `;
        messagesDiv.appendChild(botEl);
        refreshChatScrollControls();
        stepsEl = botEl.querySelector('.agent-steps');
        contentEl = botEl.querySelector('.answer-content');
        mediaEl = botEl.querySelector('.media-content');
    }

    // Write on in a bubble rendered from this reply's stored steps. Its
    // actions stay hidden until the answer lands, as in a live bubble.
    function adoptBotEl(el) {
        const box = el.querySelector('.msg-content');
        if (!box) return;
        botEl = el;
        botEl.dataset.requestId = requestId;
        contentEl = box.querySelector('.answer-content');
        mediaEl = box.querySelector('.media-content');
        stepsEl = box.querySelector('.agent-steps');
        if (!stepsEl) {
            stepsEl = document.createElement('div');
            stepsEl.className = 'agent-steps';
            box.insertBefore(stepsEl, contentEl);
        }
        box.querySelectorAll('.agent-status-step').forEach(status => status.remove());
        contentEl.classList.add('sse-streaming');
        botEl.querySelectorAll('.copy-msg-btn, .speak-msg-btn, .regenerate-msg-btn')
            .forEach(btn => { btn.style.display = 'none'; });
    }
    if (resume && resume.el) adoptBotEl(resume.el);

    // Holds the live EventSource so terminal events (done/voice_attach/error)
    // can close it. During replay there is no live connection (null).
    let currentEs = null;

    // After `done` the reply's speak button spins while the stream waits on
    // its speech. A stream with none to wait for ends before the timer fires.
    let speechPendingTimer = null;
    let speechPendingEl = null;
    function clearSpeechPending() {
        if (speechPendingTimer) { clearTimeout(speechPendingTimer); speechPendingTimer = null; }
        if (speechPendingEl) { setBotSpeechLoading(speechPendingEl, false); speechPendingEl = null; }
    }

    // Deltas may arrive in a burst (an upstream that buffers the reply and
    // flushes it at once). Re-rendering the whole answer per delta would then
    // block the main thread, so renders are coalesced to at most one per frame.
    let deltaRenderRaf = null;
    function renderAccumulatedText() {
        if (contentEl) contentEl.innerHTML = renderMarkdown(accumulatedText);
    }
    function scheduleDeltaRender() {
        if (deltaRenderRaf !== null) return;
        deltaRenderRaf = requestAnimationFrame(() => {
            deltaRenderRaf = null;
            renderAccumulatedText();
            scrollChatToBottom();
        });
    }
    // Any non-delta event may read or replace contentEl, so the pending text
    // must be on screen before it runs.
    function flushDeltaRender() {
        if (deltaRenderRaf === null) return;
        cancelAnimationFrame(deltaRenderRaf);
        deltaRenderRaf = null;
        renderAccumulatedText();
    }

    // Render one SSE event into the bubble. Used by the live handler and by
    // re-attach replay alike, so both paths produce identical UI.
    function processSSEItem(item) {
            if (item.type !== 'delta') flushDeltaRender();
            if (item.type === 'reasoning') {
                ensureBotEl();
                reasoningText += item.content;
                if (!currentReasoningEl) {
                    reasoningStartTime = Date.now();
                    currentReasoningEl = document.createElement('div');
                    currentReasoningEl.className = 'agent-step agent-thinking-step';
                    // During streaming, use a <pre> with a single text node and
                    // append-only updates. This avoids re-parsing markdown and
                    // re-setting innerHTML on every chunk, which is what causes
                    // the page to crash on long chains-of-thought.
                    currentReasoningEl.innerHTML = `
                        <div class="thinking-header" onclick="this.parentElement.classList.toggle('expanded')">
                            <i class="fas fa-lightbulb text-amber-400 flex-shrink-0"></i>
                            <span class="thinking-summary">${t('thinking_in_progress')}</span>
                            <i class="fas fa-chevron-right thinking-chevron"></i>
                        </div>
                        <div class="thinking-full"><pre class="thinking-stream-pre"></pre></div>`;
                    stepsEl.appendChild(currentReasoningEl);
                    const preEl = currentReasoningEl.querySelector('.thinking-stream-pre');
                    preEl.appendChild(document.createTextNode(''));
                    currentReasoningEl._streamTextNode = preEl.firstChild;
                    currentReasoningEl._streamPendingText = '';
                    currentReasoningEl._streamRafScheduled = false;
                    currentReasoningEl._streamCharsRendered = 0;
                    currentReasoningEl._streamCapped = false;
                }
                // Hard cap: once REASONING_RENDER_CAP chars are in the DOM, stop
                // appending further deltas. The full text is still kept in
                // `reasoningText` for finalize-time head+tail rendering.
                if (!currentReasoningEl._streamCapped) {
                    currentReasoningEl._streamPendingText += item.content;
                    if (!currentReasoningEl._streamRafScheduled) {
                        currentReasoningEl._streamRafScheduled = true;
                        const elRef = currentReasoningEl;
                        requestAnimationFrame(() => {
                            elRef._streamRafScheduled = false;
                            if (!elRef.isConnected || !elRef._streamTextNode) return;
                            let pending = elRef._streamPendingText;
                            elRef._streamPendingText = '';
                            if (!pending) return;
                            const remaining = REASONING_RENDER_CAP - elRef._streamCharsRendered;
                            if (remaining <= 0) {
                                elRef._streamCapped = true;
                            } else {
                                if (pending.length > remaining) {
                                    pending = pending.slice(0, remaining);
                                    elRef._streamCapped = true;
                                }
                                elRef._streamTextNode.appendData(pending);
                                elRef._streamCharsRendered += pending.length;
                                if (elRef._streamCapped) {
                                    elRef._streamTextNode.appendData(
                                        '\n\n... [reasoning truncated for display] ...'
                                    );
                                }
                            }
                            scrollChatToBottom();
                        });
                    }
                }

            } else if (item.type === 'delta') {
                ensureBotEl();
                if (currentReasoningEl) {
                    finalizeThinking(currentReasoningEl, reasoningStartTime, reasoningText);
                    currentReasoningEl = null;
                    reasoningText = '';
                }
                accumulatedText += item.content;
                scheduleDeltaRender();

            } else if (item.type === 'message_end') {
                if (item.has_tool_calls && accumulatedText.trim()) {
                    ensureBotEl();
                    const frozenEl = document.createElement('div');
                    frozenEl.className = 'agent-step agent-content-step';
                    frozenEl.innerHTML = `<div class="agent-content-body">${renderMarkdown(accumulatedText.trim())}</div>`;
                    stepsEl.appendChild(frozenEl);
                    accumulatedText = '';
                    contentEl.innerHTML = '';
                    scrollChatToBottom();
                }

            } else if (item.type === 'peer_start') {
                // A teammate takes the floor. Everything until the matching
                // peer_end is its reply, and it renders through the very same
                // branches below — it just lands in a bubble wearing its face.
                closeBubble();
                speakerStack.push(
                    findAgent(item.agent_id)
                    || { id: item.agent_id || '', name: item.agent_name || item.agent_id || '' }
                );
                // The card that spawned this turn now only needs to say who was
                // handed the work; the answer itself is the bubble.
                markHandoffCard(toolElements.get(item.card_id), item);

            } else if (item.type === 'peer_end') {
                closeBubble();
                speakerStack.pop();

            } else if (item.type === 'tool_retrieval') {
                ensureBotEl();
                const fallback = item.mode === 'fallback';
                const selected = Array.isArray(item.selected_tools) ? item.selected_tools : [];
                const ranked = Array.isArray(item.ranked_tools) ? item.ranked_tools : [];
                const summary = (fallback ? t('retrieval_fallback') : t('retrieval_selected'))
                    .replace('{selected}', String(item.selected_mcp_tools || 0))
                    .replace('{total}', String(item.total_mcp_tools || 0));
                const details = [];
                if (!fallback && selected.length) {
                    details.push(`
                        <div class="tool-detail-section">
                            <div class="tool-detail-label">${t('retrieval_selected_tools')}</div>
                            <pre class="tool-detail-content">${escapeHtml(selected.join(', '))}</pre>
                        </div>`);
                }
                if (!fallback && ranked.length) {
                    const ranking = ranked.map(tool => {
                        const score = Number(tool.score);
                        return `${tool.name} (${Number.isFinite(score) ? score.toFixed(3) : '0.000'})`;
                    }).join(', ');
                    details.push(`
                        <div class="tool-detail-section">
                            <div class="tool-detail-label">${t('retrieval_ranking')}</div>
                            <pre class="tool-detail-content">${escapeHtml(ranking)}</pre>
                        </div>`);
                }
                if (item.fallback_reason) {
                    details.push(`
                        <div class="tool-detail-section">
                            <div class="tool-detail-label">${t('retrieval_fallback_reason')}</div>
                            <pre class="tool-detail-content">${escapeHtml(String(item.fallback_reason))}</pre>
                        </div>`);
                }

                const retrievalEl = document.createElement('div');
                retrievalEl.className = 'agent-step agent-tool-step agent-retrieval-step';
                retrievalEl.innerHTML = `
                    <div class="tool-header" onclick="this.parentElement.classList.toggle('expanded')">
                        <i class="fas ${fallback ? 'fa-layer-group text-amber-400' : 'fa-filter text-primary-400'} flex-shrink-0 tool-icon"></i>
                        <span class="tool-name">${escapeHtml(summary)}</span>
                        <i class="fas fa-chevron-right tool-chevron"></i>
                    </div>
                    <div class="tool-detail">${details.join('')}</div>`;
                stepsEl.appendChild(retrievalEl);
                scrollChatToBottom();

            } else if (item.type === 'model_fallback' && item.model) {
                ensureBotEl();
                const summary = t('model_fallback').replace('{model}', String(item.model));
                const fallbackEl = document.createElement('div');
                fallbackEl.className = 'agent-step agent-tool-step agent-retrieval-step';
                fallbackEl.innerHTML = `
                    <div class="tool-header" onclick="this.parentElement.classList.toggle('expanded')">
                        <i class="fas fa-shuffle text-amber-400 flex-shrink-0 tool-icon"></i>
                        <span class="tool-name">${escapeHtml(summary)}</span>
                        ${item.reason ? '<i class="fas fa-chevron-right tool-chevron"></i>' : ''}
                    </div>
                    ${item.reason ? `
                    <div class="tool-detail">
                        <div class="tool-detail-section">
                            <div class="tool-detail-label">${t('model_fallback_reason')}</div>
                            <pre class="tool-detail-content">${escapeHtml(String(item.reason))}</pre>
                        </div>
                    </div>` : ''}`;
                stepsEl.appendChild(fallbackEl);
                scrollChatToBottom();

            } else if (item.type === 'tool_confirm') {
                ensureBotEl();
                _appendToolConfirmCard(stepsEl, item);
                scrollChatToBottom();

            } else if (item.type === 'tool_confirm_done') {
                _settleToolConfirmCard(item.confirm_id, item.allowed);

            } else if (item.type === 'tool_start') {
                ensureBotEl();
                if (currentReasoningEl) {
                    finalizeThinking(currentReasoningEl, reasoningStartTime, reasoningText);
                    currentReasoningEl = null;
                    reasoningText = '';
                }
                accumulatedText = '';
                contentEl.innerHTML = '';

                // Add tool execution indicator (collapsible)
                const toolEl = document.createElement('div');
                toolEl.className = 'agent-step agent-tool-step tool-streaming';
                toolEl.dataset.progressReceived = 'false';
                const argsStr = formatToolArgs(item.arguments || {});
                toolEl.innerHTML = `
                    <div class="tool-header" onclick="this.parentElement.classList.toggle('expanded')">
                        <i class="fas fa-cog fa-spin text-primary-400 flex-shrink-0 tool-icon"></i>
                        <span class="tool-name">${escapeHtml(item.tool || '')}</span>
                        <span class="tool-substep-count"></span>
                        <i class="fas fa-chevron-right tool-chevron"></i>
                    </div>
                    <div class="tool-detail">
                        <div class="tool-detail-section">
                            <div class="tool-detail-label">Input</div>
                            <pre class="tool-detail-content">${argsStr}</pre>
                        </div>
                        <div class="tool-detail-section tool-substeps-section hidden">
                            <div class="tool-detail-label">Steps</div>
                            <div class="tool-substeps"></div>
                        </div>
                        <div class="tool-detail-section tool-output-section">
                            <div class="tool-detail-label tool-output-label">Output</div>
                            <pre class="tool-detail-content tool-live-output"></pre>
                            <div class="tool-display-output"></div>
                        </div>
                    </div>`;
                stepsEl.appendChild(toolEl);
                toolElements.set(item.tool_call_id, toolEl);

                scrollChatToBottom();

            } else if (item.type === 'tool_progress') {
                const toolEl = toolElements.get(item.tool_call_id);
                if (toolEl) {
                    if (toolEl.dataset.progressReceived !== 'true') {
                        toolEl.classList.add('expanded');
                        toolEl.dataset.progressReceived = 'true';
                    }
                    toolEl.querySelector('.tool-live-output').textContent = String(item.content || '');
                    scrollChatToBottom();
                }

            } else if (item.type === 'tool_end') {
                const toolEl = toolElements.get(item.tool_call_id);
                if (toolEl) {
                    const isError = item.status !== 'success';
                    // A hand-off keeps the icon that says what it was, rather
                    // than the generic tick: the teammate's bubble below is the
                    // outcome, and this row is the fact that work was passed on.
                    const handoff = !isError && toolEl.classList.contains('agent-handoff-step');
                    const icon = toolEl.querySelector('.tool-icon');
                    icon.className = isError
                        ? 'fas fa-times text-red-400 flex-shrink-0 tool-icon'
                        : `fas ${handoff ? 'fa-share' : 'fa-check'} text-primary-400 flex-shrink-0 tool-icon`;

                    // Show execution time
                    const nameEl = toolEl.querySelector('.tool-name');
                    if (item.execution_time !== undefined) {
                        nameEl.innerHTML += ` <span class="tool-time">${item.execution_time}s</span>`;
                    }

                    // Fill output section. A tool that wrote its outcome for a
                    // person (item.display) gets rendered as markdown; the raw
                    // result is what the model reads and stays hidden then.
                    const outputLabel = toolEl.querySelector('.tool-output-label');
                    const outputEl = toolEl.querySelector('.tool-live-output');
                    const displayEl = toolEl.querySelector('.tool-display-output');
                    // A scheduler or started-task link becomes a card under the reply.
                    const scheduleLink = !isError && item.tool === 'scheduler' ? scheduleCardLink(item.display) : null;
                    const taskCard = !isError && item.tool === 'task' && typeof taskCardHtml === 'function'
                        && !!taskCardHtml(item.display);
                    const display = scheduleLink || taskCard ? '' : item.display;
                    if (outputLabel) outputLabel.textContent = isError ? 'Error' : 'Output';
                    if (displayEl && display) {
                        displayEl.innerHTML = renderMarkdown(String(display));
                        displayEl.classList.add('has-content');
                        if (outputEl) outputEl.textContent = '';
                    } else if (outputEl) {
                        outputEl.textContent = item.result ? String(item.result) : '';
                        outputEl.classList.toggle('tool-error-text', isError);
                    }

                    toolEl.classList.remove('tool-streaming');
                    // Tools collapse once they are done; their output is a
                    // trace. A tool that wrote something for a person to read
                    // stays open — the reader just waited for it. A hand-off is
                    // the exception: its answer is already the bubble below, so
                    // it folds away and keeps the task it passed on for whoever
                    // opens it.
                    toolEl.classList.toggle('expanded', !!display && !handoff);
                    if (!item.result && !display) {
                        const outputSection = toolEl.querySelector('.tool-output-section');
                        if (outputSection) outputSection.remove();
                    }
                    if (isError) toolEl.classList.add('tool-failed');
                    if (taskCard) {
                        appendTaskCard(mediaEl, item.display);
                    }
                    if (scheduleLink) appendScheduleCard(mediaEl, scheduleLink);
                    // A permission refusal is not an ordinary failure: surface a
                    // one-click way to raise this session's permission instead of
                    // leaving the user to decode the model's error text.
                    if (item.permission_denied) {
                        _appendPermissionDeniedHint(toolEl, item.permission_mode);
                    }
                    toolElements.delete(item.tool_call_id);
                }

            } else if (item.type === 'subagent_step') {
                // A tool call made inside a sub agent, rendered under that sub
                // agent's card so its minutes of work are followable.
                renderSubagentStep(toolElements.get(item.card_id), item);
                scrollChatToBottom();

            } else if (item.type === 'image') {
                ensureBotEl();
                const imgEl = document.createElement('img');
                imgEl.onerror = () => _onImageLoadError(imgEl);
                imgEl.src = item.content;
                imgEl.alt = item.file_name || 'image';
                imgEl.style.cssText = 'max-width:600px;border-radius:8px;margin:8px 0;cursor:zoom-in;box-shadow:0 1px 4px rgba(0,0,0,0.1);';
                imgEl.onclick = () => _openImageLightbox(imgEl.src);
                mediaEl.appendChild(imgEl);
                scrollChatToBottom();

            } else if (item.type === 'text') {
                // Intermediate text sent before media items; display it but keep SSE open.
                ensureBotEl();
                contentEl.classList.remove('sse-streaming');
                const textContent = item.content || accumulatedText;
                if (textContent) contentEl.innerHTML = renderMarkdown(textContent);
                applyHighlighting(botEl);
                scrollChatToBottom();

            } else if (item.type === 'video') {
                ensureBotEl();
                const wrapper = document.createElement('div');
                wrapper.innerHTML = _buildVideoHtml(item.content);
                mediaEl.appendChild(wrapper.firstElementChild || wrapper);
                scrollChatToBottom();

            } else if (item.type === 'file' && item.file_type === 'video') {
                ensureBotEl();
                const wrapper = document.createElement('div');
                wrapper.innerHTML = _buildVideoHtml(item.content);
                mediaEl.appendChild(wrapper.firstElementChild || wrapper);
                scrollChatToBottom();

            } else if (item.type === 'file' && item.abs_path && typeof appendArtifactCard === 'function') {
                // A local document delivered with `send`: the same card as a
                // file the agent wrote, so it previews and opens in Artifacts.
                // A file the turn already produced keeps its one card.
                ensureBotEl();
                const name = item.file_name || item.abs_path.split(/[\\/]/).pop();
                const kind = item.kind || wsKindOf(name);
                appendArtifactCard(mediaEl, Object.assign({}, item, {
                    file_name: name,
                    kind: kind,
                    rel_path: item.rel_path || name,
                    raw_url: item.content,
                    previewable: item.previewable != null ? item.previewable : WS_PREVIEWABLE.has(kind),
                }));
                scrollChatToBottom();

            } else if (item.type === 'file') {
                ensureBotEl();
                const fileName = item.file_name || item.content.split('/').pop();
                const fileEl = document.createElement('a');
                fileEl.href = item.content;
                fileEl.download = fileName;
                fileEl.target = '_blank';
                fileEl.className = 'file-attachment';
                fileEl.style.cssText = 'display:inline-flex;align-items:center;gap:6px;padding:8px 14px;margin:8px 0;border-radius:8px;background:var(--bg-secondary,#f3f4f6);color:var(--text-primary,#374151);text-decoration:none;font-size:14px;border:1px solid var(--border-color,#e5e7eb);';
                fileEl.innerHTML = `<i class="fas fa-file-download" style="color:#6b7280;"></i> ${fileName}`;
                mediaEl.appendChild(fileEl);
                scrollChatToBottom();

            } else if (item.type === 'artifact') {
                // A user-facing file the agent wrote; render a card and let the
                // workspace panel decide whether to auto-open it (workspace.js).
                ensureBotEl();
                if (typeof appendArtifactCard === 'function') {
                    appendArtifactCard(mediaEl, item);
                }
                scrollChatToBottom();

            } else if (item.type === 'phase') {
                // Coarse progress (e.g. cow install-browser); must not close SSE (unlike "done")
                ensureBotEl();
                const wrap = document.createElement('div');
                wrap.className = 'text-xs sm:text-sm text-slate-600 dark:text-slate-400 border-l-2 border-primary-400 pl-2 py-1 my-0.5';
                wrap.textContent = String(item.content || '');
                stepsEl.appendChild(wrap);
                scrollChatToBottom();

            } else if (item.type === 'cancelled') {
                // Agent acknowledged the stop; mark the bubble. A trailing
                // "done" still arrives with the partial answer.
                cancelled = true;
                ensureBotEl();
                if (currentReasoningEl) {
                    finalizeThinking(currentReasoningEl, reasoningStartTime, reasoningText);
                    currentReasoningEl = null;
                    reasoningText = '';
                }
                if (!stepsEl.querySelector('.agent-status-step')) {
                    stepsEl.insertAdjacentHTML('beforeend', replyStatusHtml('cancelled'));
                }
                resetComposer();

            } else if (item.type === 'done') {
                // The answer is persisted, but async attachments may still
                // follow. Only stream_end closes the request lifecycle.
                mainDone = true;
                if (item.bot_seq !== undefined && item.bot_seq !== null) {
                    completedBotSeq = item.bot_seq;
                }
                settlePendingTools();
                resetComposer();
                releaseOwner();

                const finalTextRaw = item.content || accumulatedText;
                // A stopped reply is already marked by its status line.
                const finalText = cancelled && isCancelMarker(finalTextRaw)
                    ? ''
                    : localizeCancelMarker(finalTextRaw);
                // Steps that finished after the stop was pressed land below
                // the status line; it belongs at the end.
                const statusEl = stepsEl && stepsEl.querySelector('.agent-status-step');
                if (statusEl) stepsEl.appendChild(statusEl);

                if (!botEl && finalText) {
                    if (loadingEl) { loadingEl.remove(); loadingEl = null; }
                    addBotMessage(finalText, new Date((item.timestamp || Date.now() / 1000) * 1000), requestId);
                } else if (!botEl) {
                    if (loadingEl) { loadingEl.remove(); loadingEl = null; }
                } else if (botEl) {
                    contentEl.classList.remove('sse-streaming');
                    if (finalText) contentEl.innerHTML = renderMarkdown(finalText);
                    contentEl.dataset.rawMd = finalTextRaw || '';
                    const copyBtn = botEl.querySelector('.copy-msg-btn');
                    if (copyBtn && finalText) copyBtn.style.display = '';
                    applyHighlighting(botEl);
                }

                // Backfill seq metadata so edit/regenerate buttons can call
                // the delete API without a page refresh. Backend includes
                // user_seq / bot_seq on the done event after persistence.
                // Never a teammate's bubble: the seq being backfilled belongs to
                // the reply this request persisted, which is the Agent's own.
                const targetBotEl = botEl || (requestId
                    ? messagesDiv.querySelector(`[data-request-id="${requestId}"]:not([data-peer-bubble])`)
                    : null);
                if (targetBotEl) {
                    if (item.output_truncated) showOutputTruncation(targetBotEl);
                    if (item.error_detail) showErrorDetail(targetBotEl, item.error_detail);
                    attachMessageUsage(targetBotEl, item.usage);
                    attachPendingApprovals(targetBotEl);
                    if (item.bot_seq !== undefined && item.bot_seq !== null) {
                        targetBotEl.dataset.seq = item.bot_seq;
                    }
                    // Reveal regenerate button now that the seq is wired up.
                    const regenBtn = targetBotEl.querySelector('.regenerate-msg-btn');
                    if (regenBtn) regenBtn.style.display = '';
                    if (item.user_seq !== undefined && item.user_seq !== null) {
                        // Locate the preceding user bubble for this turn.
                        let prev = targetBotEl.previousElementSibling;
                        while (prev && !prev.classList.contains('user-message-group')) {
                            prev = prev.previousElementSibling;
                        }
                        if (prev && !prev.dataset.seq) {
                            prev.dataset.seq = item.user_seq;
                        }
                    }
                }
                // The turn is persisted: refresh the navigation rail so the new
                // question gets its own dot (only for the foreground session).
                if (isActive() && typeof refreshTimeline === 'function') {
                    refreshTimeline();
                }
                renderBotSpeakerButton(botEl, finalText);
                clearSpeechPending();
                if (!cancelled && finalText && targetBotEl) {
                    speechPendingTimer = setTimeout(() => {
                        speechPendingTimer = null;
                        speechPendingEl = targetBotEl;
                        setBotSpeechLoading(targetBotEl, true);
                    }, SPEECH_PENDING_DELAY_MS);
                }
                scrollChatToBottom();

                if (typeof maybeAutoOpenArtifact === 'function') maybeAutoOpenArtifact();

                if (sessionPanelOpen) loadSessionList();

            } else if (item.type === 'voice_attach') {
                // TTS finished — give the persisted bot bubble its speech. If
                // history is still loading after a session switch, keep the
                // attachment until that bubble exists.
                clearSpeechPending();
                if (item.url && completedBotSeq !== null) {
                    rememberPendingVoiceAttachment(
                        ownerSession, completedBotSeq, item.url
                    );
                    flushPendingVoiceAttachments(ownerSession, true);
                }

            } else if (item.type === 'stream_end') {
                done = true;
                clearSpeechPending();
                if (currentEs) { currentEs.close(); }
                delete activeStreams[requestId];
                clearOwnerRequest();

            } else if (item.type === 'resync_required') {
                done = true;
                clearSpeechPending();
                settlePendingTools();
                if (currentEs) { currentEs.close(); }
                delete activeStreams[requestId];
                clearOwnerRequest();
                if (ownsComposer()) {
                    resetSendBtnSendMode();
                    if (isActive()) reloadHistoryView();
                }

            } else if (item.type === 'error') {
                done = true;
                clearSpeechPending();
                settlePendingTools();
                if (currentEs) { currentEs.close(); }
                delete activeStreams[requestId];
                clearOwnerRequest();
                if (loadingEl) { loadingEl.remove(); loadingEl = null; }
                if (contentEl) contentEl.classList.remove('sse-streaming');
                // After a stop the stream is expected to end; the bubble is
                // already marked stopped, so don't stack a failure on top.
                // An unknown request after "done" only means its log was
                // reclaimed: the reply is persisted and already on screen.
                // Before "done" the service restarted mid-reply: what it
                // stored shows up, marked interrupted, once history reloads.
                const unknown = item.reason === 'unknown_request';
                if (unknown && !mainDone && !cancelled) {
                    if (isActive()) reloadHistoryView();
                } else if (!cancelled && !unknown && ownsComposer()) {
                    addBotMessage(t('error_send'), new Date());
                }
                if (ownsComposer()) resetSendBtnSendMode();
            }
    }

    function connect() {
        // A reconnect that was waiting while another stream took this reply over.
        if (streamBuffers[requestId] !== buffer) return;
        const es = new EventSource(
            `/stream?request_id=${encodeURIComponent(requestId)}`
            + `&after_seq=${lastSeq}`
        );
        currentEs = es;
        activeStreams[requestId] = es;

        es.onmessage = function(e) {
            let item;
            try { item = JSON.parse(e.data); } catch (_) { return; }

            const seq = Number(item.seq || 0);
            if (seq && seq <= lastSeq) return;

            // Successful data received, reset reconnect counter
            reconnectCount = 0;

            // Record every event for re-attach replay (capped to avoid
            // unbounded growth on very long streams).
            if (item.type === 'tool_progress' && item.tool_call_id) {
                const previousIndex = buffer.items.findIndex(
                    buffered => buffered.type === 'tool_progress'
                        && buffered.tool_call_id === item.tool_call_id
                );
                if (previousIndex >= 0) buffer.items.splice(previousIndex, 1);
            }
            if (buffer.items.length < 5000) buffer.items.push(item);
            else buffer.partial = true;
            if (item.type === 'resync_required' && resume) {
                expiredResumes.set(requestId, resume.afterSeq || 0);
            }
            if (seq) lastSeq = seq;

            // done is persisted before it is published. Remember that state
            // even while this session is in the background, where rendering
            // is intentionally skipped. Notify for both foreground and
            // background sessions, before the render guard below.
            if (item.type === 'done') {
                mainDone = true;
                if (item.bot_seq !== undefined && item.bot_seq !== null) {
                    completedBotSeq = item.bot_seq;
                }
                // Scheduler deliveries are notified solely by the global runs
                // poller (maybeNotifyScheduledRun), which forces a notice across
                // all sessions and dedupes by run id. Notifying here too would
                // double-pop, so skip scheduler streams.
                // A stopped reply ends with "done" too, but nothing finished:
                // the next message may already be running in its place.
                if (!cancelled) {
                    if (!isSchedulerRequest(requestId)) {
                        notifyTaskFinished(ownerSession, 'done', item.content, ownerAgent);
                    }
                    markSessionUnread(ownerSession, ownerAgent);
                }
                releaseOwner();
            } else if (item.type === 'cancelled') {
                // Recorded here as well: a session in the background skips rendering.
                cancelled = true;
                if (typeof takesOverAfterStop === 'function' && takesOverAfterStop(ownerKey)) {
                    handedOff = true;
                    releaseOwner();
                }
            } else if (item.type === 'error') {
                if (!cancelled && !mainDone) {
                    markSessionUnread(ownerSession, ownerAgent);
                    if (!isSchedulerRequest(requestId)) notifyTaskFinished(ownerSession, 'error', '', ownerAgent);
                }
            } else if (
                item.type === 'voice_attach'
                && item.url
                && completedBotSeq !== null
            ) {
                // Background sessions skip rendering below. Preserve their
                // attachment so loadHistory can mount it when the user returns.
                rememberPendingVoiceAttachment(
                    ownerSession, completedBotSeq, item.url
                );
            }

            // Background session: keep the stream alive so the reply finishes
            // and persists, but skip rendering into the now-foreign view. The
            // buffer above still grows so returning to the session can rebuild
            // the bubble and resume live rendering.
            if (!isActive()) {
                if (item.type === 'stream_end' || item.type === 'error' || item.type === 'resync_required') {
                    done = true;
                    es.close();
                    delete activeStreams[requestId];
                    clearOwnerRequest();
                }
                return;
            }

            processSSEItem(item);
        };

        es.onerror = function() {
            es.close();
            delete activeStreams[requestId];

            if (done) {
                // stream_end or an unrecoverable event already closed it.
                return;
            }

            if (cancelled && !mainDone) {
                // The user stopped the run, so the stream ending here is the
                // expected outcome. Reconnecting would only land on a queue
                // the backend has already reclaimed.
                settlePendingTools();
                clearOwnerRequest();
                if (loadingEl) { loadingEl.remove(); loadingEl = null; }
                if (contentEl) contentEl.classList.remove('sse-streaming');
                resetComposer();
                return;
            }

            if (currentReasoningEl) {
                finalizeThinking(currentReasoningEl, reasoningStartTime, reasoningText);
                currentReasoningEl = null;
                reasoningText = '';
            }

            if (reconnectCount < MAX_RECONNECTS) {
                reconnectCount++;
                const delay = Math.min(RECONNECT_BASE_MS * reconnectCount, 5000);
                console.warn(`[SSE] connection lost for ${requestId}, reconnecting in ${delay}ms (attempt ${reconnectCount}/${MAX_RECONNECTS})`);
                setTimeout(connect, delay);
                return;
            }

            // Exhausted retries. Only surface the failure in the owning view —
            // a background session must not mutate the currently shown chat.
            clearSpeechPending();
            clearOwnerRequest();
            settlePendingTools();
            if (!isActive()) return;
            if (loadingEl) { loadingEl.remove(); loadingEl = null; }
            if (botEl && contentEl) {
                contentEl.classList.remove('sse-streaming');
                if (accumulatedText) contentEl.innerHTML = renderMarkdown(accumulatedText);
                applyHighlighting(botEl);
            }
            // The message itself was accepted; only the live view dropped, and
            // the server may still finish and persist the reply.
            if (ownsComposer()) {
                if (!mainDone) addBotMessage(t('error_connection_lost'), new Date());
                resetSendBtnSendMode();
            }
        };
    }

    // Re-attach replay: rebuild the bubble from buffered events (snapshot,
    // not animated) before connecting for the live tail. `processSSEItem`
    // is the same renderer used by the live onmessage handler, so the
    // snapshot matches exactly what live rendering would have produced.
    if (replayItems && replayItems.length) {
        for (const item of replayItems) {
            const seq = Number(item.seq || 0);
            if (seq > lastSeq) lastSeq = seq;
            try { processSSEItem(item); } catch (_) {}
            if (item.type === 'stream_end' || item.type === 'error' || item.type === 'resync_required') {
                done = true;
            }
        }
        // If the buffered stream already finished, don't reconnect — the
        // reply is complete and persisted; show its final state and stop.
        if (done) {
            clearOwnerRequest();
            resetSendBtnSendMode();
            scrollChatToBottom(true);
            return;
        }
    }

    connect();
}

function startPolling() {
    const gen = ++pollGeneration;
    isPolling = true;
    let pollInFlight = false;

    function poll() {
        if (gen !== pollGeneration) return;
        if (pollInFlight) return;
        // Keep polling while hidden: push messages are exactly what the
        // notification below should deliver to a background tab.
        pollInFlight = true;
        fetch('/poll', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ session_id: sessionId })
        })
        .then(r => r.json())
        .then(data => {
            pollInFlight = false;
            if (gen !== pollGeneration) return;
            if (data.status === 'success' && data.has_content) {
                const rid = data.request_id;
                if (loadingContainers[rid]) {
                    loadingContainers[rid].remove();
                    delete loadingContainers[rid];
                }
                // Skip if this reply is already on screen. Happens when a reply
                // arrives via both the SSE stream and the poll queue (e.g. the
                // user switched away mid-run, leaving the queued reply to be
                // re-fetched on return) — render it only once.
                const already = rid && messagesDiv.querySelector(
                    `[data-request-id="${rid}"]`
                );
                if (!already) {
                    const welcomeScreen = document.getElementById('welcome-screen');
                    if (welcomeScreen) welcomeScreen.remove();
                    addBotMessage(data.content, new Date(data.timestamp * 1000), rid, {
                        extras: { output_truncated: data.output_truncated },
                        schedule_task_id: data.schedule_task_id || '',
                        standalone: isSchedulerRequest(rid) || !!rid?.startsWith('task_push_'),
                    });
                    if (typeof linkTaskPushBubbles === 'function') linkTaskPushBubbles();
                    scrollChatToBottom();
                    markSessionUnread(sessionId, activeAgentId);
                    // Scheduler executions are notified by the global runs poll
                    // (maybeNotifyScheduledRun) — it forces a notice across ALL
                    // sessions, including this one and manual "run now", and
                    // dedupes by run id. Notifying here too would double-pop, so
                    // only notify for an ordinary missed reply.
                    if (!isSchedulerRequest(rid)) {
                    showTaskNotification(
                        sessionTitleOf(sessionId) || APPEARANCE.name,
                        firstLineSnippet(data.content),
                            sessionId,
                            activeAgentId
                    );
                    }
                }
            }
            const delay = (data.status === 'success' && data.has_content) ? 5000 : 10000;
            setTimeout(poll, delay);
        })
        .catch(() => { pollInFlight = false; setTimeout(poll, 10000); });
    }
    poll();
}

