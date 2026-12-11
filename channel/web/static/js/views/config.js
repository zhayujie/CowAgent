/* Basic settings tab.
   Split out of console.js. These are classic scripts sharing one global
   scope; see channel/web/README.md before changing the load order. */

// =====================================================================
// Config View
// =====================================================================
let configProviders = {};
let configApiBases = {};
let configApiKeys = {};
let configCurrentModel = '';
let cfgProviderValue = '';
let cfgModelValue = '';
let cfgReasoningEffortValue = 'high';
let configReasoningByModel = {};
let cfgSavedPermission = '';
// Remembers the custom model name the user typed per provider, so switching
// away from a provider (which rebuilds its model dropdown) and back does not
// lose an unsaved custom model. Keyed by provider id.
let configCustomModelByProvider = {};
// Same idea for the Models tab capability cards: remember the custom model the
// user typed per (capability, provider) and the provider active before the
// last switch, so switching vendors and back restores the custom model.
// Keyed by `${capabilityId}:${providerId}` -> custom model string.
let capabilityCustomModelMemory = {};
// Keyed by capabilityId -> provider id active before the current switch.
let capabilityLastProviderId = {};

// Open the settings page at one field: its whole card scrolled into view (so
// the heading shows, not just the field), then the field focused and
// briefly highlighted.
function openConfigField(cardId, fieldId) {
    if (typeof navigateTo === 'function') navigateTo('config');
    setTimeout(() => {
        const card = document.getElementById(cardId);
        const el = document.getElementById(fieldId);
        if (card) card.scrollIntoView({ behavior: 'smooth', block: 'start' });
        else if (el) el.scrollIntoView({ behavior: 'smooth', block: 'center' });
        if (el) {
            el.focus({ preventScroll: true });
            el.classList.add('cfg-field-highlight');
            setTimeout(() => el.classList.remove('cfg-field-highlight'), 2000);
        }
    }, 250);
}

// --- Custom dropdown helper ---
function initDropdown(el, options, selectedValue, onChange, opts) {
    // opts.placeholder: when set AND selectedValue is empty, render that text
    // in a dim style instead of auto-selecting options[0]. Useful for
    // "pick or empty" capabilities (asr / embedding) where we want the
    // user to make an explicit choice.
    opts = opts || {};
    const textEl = el.querySelector('.cfg-dropdown-text');
    const menuEl = el.querySelector('.cfg-dropdown-menu');
    const selEl = el.querySelector('.cfg-dropdown-selected');
    // Optional avatar face in the trigger (opts.withAvatar). Each option then
    // carries an `agent` object so both the row and the trigger can paint it.
    const faceEl = el.querySelector('.cfg-dropdown-face');

    el._ddValue = selectedValue || '';
    el._ddOnChange = onChange;

    function paintFace(opt) {
        if (!faceEl) return;
        faceEl.innerHTML = (opt && opt.agent) ? agentAvatarHTML(opt.agent, 20) : '';
    }

    // Optional small logo before the label: opt.icon is an image URL
    // (opt.iconRound for an avatar), opt.glyph a Font Awesome icon drawn as a
    // round avatar (opt.glyphTone adds a colour class). With both, the glyph
    // stands in when the image fails to load.
    const hasIcon = opt => !!(opt && (opt.icon || opt.glyph));
    function glyphEl(opt) {
        const face = document.createElement('span');
        face.className = 'cfg-dropdown-glyph' + (opt.glyphTone ? ` ${opt.glyphTone}` : '');
        const i = document.createElement('i');
        i.className = `fas ${opt.glyph}`;
        face.appendChild(i);
        return face;
    }
    function iconEl(opt) {
        const wrap = document.createElement('span');
        wrap.className = 'cfg-dropdown-icon-wrap';
        if (!opt.icon) {
            wrap.appendChild(glyphEl(opt));
            return wrap;
        }
        const img = document.createElement('img');
        img.className = 'cfg-dropdown-icon' + (opt.iconRound ? ' is-round' : '')
            + (opt.iconInvert ? ' provider-logo-invert-dark' : '');
        img.alt = '';
        img.referrerPolicy = 'no-referrer';
        if (opt.glyph) img.addEventListener('error', () => img.replaceWith(glyphEl(opt)), { once: true });
        img.src = opt.icon;
        wrap.appendChild(img);
        return wrap;
    }

    function paintText(opt, fallback) {
        textEl.textContent = '';
        if (hasIcon(opt)) textEl.appendChild(iconEl(opt));
        textEl.appendChild(document.createTextNode(opt ? opt.label : (fallback || '')));
    }

    function render() {
        menuEl.innerHTML = '';
        options.forEach(opt => {
            const item = document.createElement('div');
            item.className = 'cfg-dropdown-item' + (opt.value === el._ddValue ? ' active' : '');
            item.dataset.value = opt.value;
            // Hint is an optional dim secondary label rendered on the right
            // side of the row (e.g. friendly brand name next to a technical
            // model id). When absent the row degrades to the original
            // single-string layout.
            if (opt.agent) {
                const face = document.createElement('span');
                face.className = 'cfg-dropdown-item-face';
                face.innerHTML = agentAvatarHTML(opt.agent, 20);
                const labelEl = document.createElement('span');
                labelEl.className = 'cfg-dropdown-label';
                labelEl.textContent = opt.label;
                item.appendChild(face);
                item.appendChild(labelEl);
                // Optional trailing pill (e.g. a "default" marker) rendered
                // dim after the name.
                if (opt.badge) {
                    const badgeEl = document.createElement('span');
                    badgeEl.className = 'cfg-dropdown-badge';
                    badgeEl.textContent = opt.badge;
                    item.appendChild(badgeEl);
                }
            } else if (opt.hint || hasIcon(opt)) {
                if (hasIcon(opt)) item.appendChild(iconEl(opt));
                const labelEl = document.createElement('span');
                labelEl.className = 'cfg-dropdown-label';
                labelEl.textContent = opt.label;
                item.appendChild(labelEl);
                if (opt.hint) {
                    const hintEl = document.createElement('span');
                    hintEl.className = 'cfg-dropdown-hint';
                    hintEl.textContent = opt.hint;
                    item.appendChild(hintEl);
                }
            } else {
                item.textContent = opt.label;
            }
            item.addEventListener('click', (e) => {
                e.stopPropagation();
                el._ddValue = opt.value;
                paintText(opt);
                // Now that a real option is picked, drop the muted placeholder
                // style — otherwise the chosen label stays grey (visible on
                // dropdowns that start in a placeholder state, e.g. the chat
                // fallback pickers).
                textEl.classList.remove('text-slate-400', 'dark:text-slate-500');
                paintFace(opt);
                menuEl.querySelectorAll('.cfg-dropdown-item').forEach(i => i.classList.remove('active'));
                item.classList.add('active');
                el.classList.remove('open');
                if (el._ddOnChange) el._ddOnChange(opt.value);
            });
            menuEl.appendChild(item);
        });
        const sel = options.find(o => o.value === el._ddValue);
        if (sel) {
            paintText(sel);
            paintFace(sel);
            textEl.classList.remove('text-slate-400', 'dark:text-slate-500');
        } else if (opts.placeholder && !el._ddValue) {
            // No selection yet — show the placeholder in muted style.
            // Do NOT write a fallback value, so the dropdown stays
            // "unsaved" until the user explicitly picks.
            textEl.textContent = opts.placeholder;
            paintFace(null);
            textEl.classList.add('text-slate-400', 'dark:text-slate-500');
        } else {
            paintText(options[0], '--');
            paintFace(options[0]);
            textEl.classList.remove('text-slate-400', 'dark:text-slate-500');
            if (options[0]) el._ddValue = options[0].value;
        }
    }

    render();

    if (!el._ddBound) {
        selEl.addEventListener('click', (e) => {
            e.stopPropagation();
            document.querySelectorAll('.cfg-dropdown.open').forEach(d => { if (d !== el) d.classList.remove('open'); });
            const willOpen = !el.classList.contains('open');
            if (willOpen) {
                // Flip the menu above the control when it would otherwise be
                // clipped against the viewport bottom (e.g. the last channel's
                // config dropdown sitting near the window edge), or against
                // the scrolling body of the modal it sits in.
                const rect = el.getBoundingClientRect();
                const box = el.closest('.agent-modal-body')?.getBoundingClientRect();
                const below = Math.min(window.innerHeight, box ? box.bottom : Infinity) - rect.bottom;
                const above = rect.top - Math.max(0, box ? box.top : 0);
                const menuH = Math.min(menuEl.scrollHeight || 240, 280) + 8;
                el.classList.toggle('drop-up', below < menuH && above > below);
            }
            el.classList.toggle('open');
        });
        el._ddBound = true;
    }
}

document.addEventListener('click', () => {
    document.querySelectorAll('.cfg-dropdown.open').forEach(d => d.classList.remove('open'));
});

function getDropdownValue(el) { return el._ddValue || ''; }

// --- Config init ---
function initConfigView(data) {
    configProviders = data.providers || {};
    configApiBases = data.api_bases || {};
    configApiKeys = data.api_keys || {};
    configCurrentModel = data.model || '';
    configReasoningByModel = data.reasoning_effort_by_model || {};
    cfgReasoningEffortValue = data.reasoning_effort || 'high';

    const providerEl = document.getElementById('cfg-provider');
    const providerOpts = Object.entries(configProviders).map(([pid, p]) => ({ value: pid, label: localizedLabel(p.label) }));

    // if use_linkai is enabled, always select linkai as the provider
    // Otherwise prefer bot_type from config, fall back to model-based detection
    const detected = data.use_linkai ? 'linkai'
        : (data.bot_type && configProviders[data.bot_type] ? data.bot_type : detectProvider(configCurrentModel));
    cfgProviderValue = detected || (providerOpts[0] ? providerOpts[0].value : '');

    initDropdown(providerEl, providerOpts, cfgProviderValue, onProviderChange);

    onProviderChange(cfgProviderValue);
    syncModelSelection(configCurrentModel);

    document.getElementById('cfg-max-tokens').value = data.agent_max_context_tokens ?? 200000;
    document.getElementById('cfg-max-turns').value = data.agent_max_context_turns || 30;
    document.getElementById('cfg-max-steps').value = data.agent_max_steps || 100;
    const thinkingEl = document.getElementById('cfg-enable-thinking');
    thinkingEl.checked = data.enable_thinking === true;
    if (!thinkingEl._cfgReasoningBound) {
        thinkingEl.addEventListener('change', syncReasoningEffortOptions);
        thinkingEl._cfgReasoningBound = true;
    }
    const customModelEl = document.getElementById('cfg-model-custom');
    if (customModelEl && !customModelEl._cfgReasoningBound) {
        customModelEl.addEventListener('input', () => {
            // Remember the typed custom model for the current provider so a
            // provider switch and switch-back doesn't lose it.
            if (cfgModelValue === '__custom__') {
                configCustomModelByProvider[cfgProviderValue] = customModelEl.value.trim();
            }
            syncReasoningEffortOptions();
        });
        customModelEl._cfgReasoningBound = true;
    }
    syncReasoningEffortOptions();
    document.getElementById('cfg-subagent').checked = data.subagent_enabled !== false;
    document.getElementById('cfg-self-evolution').checked = data.self_evolution_enabled === true;
    // Background tasks are switched in the config file; /config only says
    // whether they are on.
    if (typeof setTaskFeatureEnabled === 'function') {
        if (data.task_enabled === true) pollTaskSummary();
        else setTaskFeatureEnabled(false);
    }

    // Reflect the current UI language (already resolved, may include the user's
    // local choice) on the selector so it stays in sync with the top-right toggle.
    const langSel = document.getElementById('cfg-lang-select');
    if (langSel) {
        initDropdown(
            langSel,
            [{ value: 'zh', label: '简体中文' }, { value: 'zh-Hant', label: '繁體中文' }, { value: 'en', label: 'English' }],
            currentLang,
            (val) => setLanguage(val)
        );
    }

    // Default permission mode for new conversations, saved with the card's button.
    const permEl = document.getElementById('cfg-permission');
    if (permEl) {
        const offered = data.permission_modes && data.permission_modes.length
            ? data.permission_modes
            : Object.keys(PERMISSION_META);
        const permOpts = Object.keys(PERMISSION_META)
            .filter(mode => offered.includes(mode))
            .map(mode => ({ value: mode, label: t(PERMISSION_META[mode].key) }));
        cfgSavedPermission = data.agent_permission_mode || 'full-access';
        initDropdown(permEl, permOpts, cfgSavedPermission, null);
    }

    const pwdInput = document.getElementById('cfg-password');
    const maskedPwd = data.web_password_masked || '';
    // A managed deployment signs the owner in; a password left over from
    // before stays visible so it can still be cleared.
    document.getElementById('cfg-password-row').classList.toggle('hidden', !!data.managed && !maskedPwd);
    pwdInput.value = maskedPwd;
    pwdInput.dataset.masked = maskedPwd ? '1' : '';
    pwdInput.dataset.maskedVal = maskedPwd;
    pwdInput.classList.toggle('cfg-key-masked', !!maskedPwd);
    updatePasswordStrength('');

    if (maskedPwd) {
        pwdInput.placeholder = '••••••••';
    } else {
        pwdInput.placeholder = '';
    }

    if (!pwdInput._cfgBound) {
        pwdInput.addEventListener('focus', function() {
            if (this.dataset.masked !== '1') return;
            setTimeout(() => this.setSelectionRange(this.value.length, this.value.length));
        });
        // The mask stands in for a password this page never sees, so it can
        // only go as a whole: deleting empties the field, typing replaces it.
        pwdInput.addEventListener('beforeinput', function(e) {
            if (this.dataset.masked !== '1') return;
            e.preventDefault();
            this.value = e.inputType.startsWith('insert')
                ? (e.data ?? e.dataTransfer?.getData('text/plain') ?? '')
                : '';
            this.dataset.masked = '';
            this.classList.remove('cfg-key-masked');
            updatePasswordStrength(this.value.trim());
        });
        pwdInput.addEventListener('input', function() {
            this.dataset.masked = '';
            updatePasswordStrength(this.value.trim());
        });
        pwdInput._cfgBound = true;
    }
}

function detectProvider(model) {
    if (!model) return Object.keys(configProviders)[0] || '';
    for (const [pid, p] of Object.entries(configProviders)) {
        if (pid === 'linkai') continue;
        if (p.models && p.models.includes(model)) return pid;
    }
    return Object.keys(configProviders)[0] || '';
}

function onProviderChange(pid) {
    cfgProviderValue = pid || getDropdownValue(document.getElementById('cfg-provider'));
    const p = configProviders[cfgProviderValue];
    if (!p) return;

    const customTip = document.getElementById('cfg-custom-tip');
    if (customTip) customTip.classList.toggle('hidden', cfgProviderValue !== 'custom');

    const modelEl = document.getElementById('cfg-model-select');
    const modelOpts = (p.models || []).map(m => ({ value: m, label: m }));
    modelOpts.push({ value: '__custom__', label: t('config_custom_option') });

    // Restore a custom model the user typed for this provider earlier in the
    // session (kept in configCustomModelByProvider). Fall back to the first
    // preset. For a custom provider with no preset models the picker only has
    // the "__custom__" entry, so a remembered value is the only way its model
    // survives a provider switch.
    const rememberedCustom = configCustomModelByProvider[cfgProviderValue];
    const initialModelValue = rememberedCustom
        ? '__custom__'
        : (modelOpts[0] ? modelOpts[0].value : '');

    initDropdown(modelEl, modelOpts, initialModelValue, onModelSelectChange);

    // API Key
    const keyField = p.api_key_field;
    const keyWrap = document.getElementById('cfg-api-key-wrap');
    const keyInput = document.getElementById('cfg-api-key');

    // Aggregators get a link to the console that issues their key; other
    // providers manage keys on their own sites. Providers with base presets
    // link to the console of the preset matching the API Base (see
    // syncCfgManageKey).
    const cfgManageKey = document.getElementById('cfg-manage-key');
    if (cfgManageKey) {
        if (!cfgManageKey.dataset.defaultHref) cfgManageKey.dataset.defaultHref = cfgManageKey.href;
        cfgManageKey.href = cfgManageKey.dataset.defaultHref;
        cfgManageKey.classList.toggle('hidden', cfgProviderValue !== 'linkai');
    }
    if (keyField) {
        keyWrap.classList.remove('hidden');
        keyInput.classList.add('cfg-key-masked');
        const maskedVal = configApiKeys[keyField] || '';
        keyInput.value = maskedVal;
        keyInput.dataset.field = keyField;
        keyInput.dataset.masked = maskedVal ? '1' : '';
        keyInput.dataset.maskedVal = maskedVal;
        const toggleIcon = document.querySelector('#cfg-api-key-toggle i');
        if (toggleIcon) toggleIcon.className = 'fas fa-eye text-xs';

        if (!keyInput._cfgBound) {
            keyInput.addEventListener('focus', function() {
                if (this.dataset.masked === '1') {
                    this.value = '';
                    this.dataset.masked = '';
                    this.classList.remove('cfg-key-masked');
                }
            });
            keyInput.addEventListener('blur', function() {
                if (!this.value.trim() && this.dataset.maskedVal) {
                    this.value = this.dataset.maskedVal;
                    this.dataset.masked = '1';
                    this.classList.add('cfg-key-masked');
                }
            });
            keyInput.addEventListener('input', function() {
                this.dataset.masked = '';
            });
            keyInput._cfgBound = true;
        }
    } else {
        keyWrap.classList.add('hidden');
        keyInput.value = '';
        keyInput.dataset.field = '';
    }

    // API Base
    const apiBaseInput = document.getElementById('cfg-api-base');
    if (p.api_base_key) {
        document.getElementById('cfg-api-base-wrap').classList.remove('hidden');
        const presets = p.api_base_presets || [];
        // Unset bases follow the UI language: the China site for zh, otherwise the global one.
        const presetBase = presets.length ? presets[currentLang === 'zh' ? 0 : presets.length - 1].value : '';
        apiBaseInput.value = configApiBases[p.api_base_key] || presetBase || p.api_base_default || '';
        // Hint the version-path tail (e.g. /v1) so users are reminded to
        // include it themselves. We don't auto-rewrite anything server-side.
        apiBaseInput.placeholder = p.api_base_placeholder || 'https://...';
        apiBaseInput.oninput = presets.length ? () => syncCfgManageKey(presets) : null;
        if (presets.length) syncCfgManageKey(presets);
    } else {
        apiBaseInput.oninput = null;
        document.getElementById('cfg-api-base-wrap').classList.add('hidden');
        apiBaseInput.value = '';
        apiBaseInput.placeholder = 'https://...';
    }

    onModelSelectChange(initialModelValue, { restoredCustom: rememberedCustom });
    syncReasoningEffortOptions();
}

function onModelSelectChange(val, opts) {
    opts = opts || {};
    cfgModelValue = val || getDropdownValue(document.getElementById('cfg-model-select'));
    const customWrap = document.getElementById('cfg-model-custom-wrap');
    const customInput = document.getElementById('cfg-model-custom');
    if (cfgModelValue === '__custom__') {
        customWrap.classList.remove('hidden');
        // When switching back to a provider we restore the remembered value;
        // otherwise this is a fresh pick of "custom" and we focus for input.
        if (opts.restoredCustom) {
            customInput.value = opts.restoredCustom;
        } else {
            customInput.focus();
        }
    } else {
        customWrap.classList.add('hidden');
        customInput.value = '';
    }
    syncReasoningEffortOptions();
}

function syncModelSelection(model) {
    const p = configProviders[cfgProviderValue];
    if (!p) return;

    const modelEl = document.getElementById('cfg-model-select');
    if (p.models && p.models.includes(model)) {
        const modelOpts = (p.models || []).map(m => ({ value: m, label: m }));
        modelOpts.push({ value: '__custom__', label: t('config_custom_option') });
        initDropdown(modelEl, modelOpts, model, onModelSelectChange);
        cfgModelValue = model;
        document.getElementById('cfg-model-custom-wrap').classList.add('hidden');
    } else {
        cfgModelValue = '__custom__';
        const modelOpts = (p.models || []).map(m => ({ value: m, label: m }));
        modelOpts.push({ value: '__custom__', label: t('config_custom_option') });
        initDropdown(modelEl, modelOpts, '__custom__', onModelSelectChange);
        document.getElementById('cfg-model-custom-wrap').classList.remove('hidden');
        document.getElementById('cfg-model-custom').value = model;
        // Seed the per-provider memory so switching away and back keeps it.
        if (model) configCustomModelByProvider[cfgProviderValue] = model;
    }
    syncReasoningEffortOptions();
}

function syncReasoningEffortOptions() {
    const wrap = document.getElementById('cfg-reasoning-effort-wrap');
    const el = document.getElementById('cfg-reasoning-effort');
    if (!wrap || !el) return;

    const provider = configProviders[cfgProviderValue] || {};
    const selectedModel = getSelectedModel();
    const reasoningByModel = provider.reasoning_by_model || {};
    const reasoning = reasoningByModel[selectedModel] || provider.reasoning || {};
    const options = reasoning.supported ? (reasoning.options || []) : [];
    const thinkingEl = document.getElementById('cfg-enable-thinking');

    if (options.length) {
        const values = options.map(opt => opt.value);
        // Prefer this model's own saved effort (per-model config) so switching
        // vendors never reinterprets a value set for a different model. Key is
        // the lowercased model name, matching the backend resolve path.
        const savedForModel = configReasoningByModel[`${cfgProviderValue}:${selectedModel.trim().toLowerCase()}`]
            || configReasoningByModel[cfgProviderValue + ':' + selectedModel];
        const saved = savedForModel || (reasoning.inherit_global === false ? '' : cfgReasoningEffortValue);
        // Fall back to the active model's native enum when the saved value is
        // not valid here. Resolved even while hidden so a save never writes
        // another model's enum under this model's key.
        cfgReasoningEffortValue = values.includes(saved) ? saved : (reasoning.default || options[0].value);
    }

    // Effort only shapes a thinking pass, so the field follows the toggle.
    if (!options.length || (!reasoning.thinking_only && (!thinkingEl || !thinkingEl.checked))) {
        wrap.classList.add('hidden');
        return;
    }

    wrap.classList.remove('hidden');
    initDropdown(
        el,
        options.map(opt => ({ value: opt.value, label: opt.label || opt.value })),
        cfgReasoningEffortValue,
        (val) => { cfgReasoningEffortValue = val; }
    );
}

function getSelectedModel() {
    if (cfgModelValue === '__custom__') {
        return document.getElementById('cfg-model-custom').value.trim();
    }
    return cfgModelValue;
}

function syncCfgManageKey(presets) {
    const link = document.getElementById('cfg-manage-key');
    if (!link) return;
    const active = matchBasePreset(presets, document.getElementById('cfg-api-base').value);
    link.classList.toggle('hidden', !(active && active.keys_url));
    if (active && active.keys_url) link.href = active.keys_url;
}

function toggleApiKeyVisibility() {
    const input = document.getElementById('cfg-api-key');
    const icon = document.querySelector('#cfg-api-key-toggle i');
    if (input.classList.contains('cfg-key-masked')) {
        input.classList.remove('cfg-key-masked');
        icon.className = 'fas fa-eye-slash text-xs';
    } else {
        input.classList.add('cfg-key-masked');
        icon.className = 'fas fa-eye text-xs';
    }
}

function showStatus(elId, msgKey, isError) {
    const el = document.getElementById(elId);
    el.textContent = t(msgKey);
    el.classList.toggle('text-red-500', !!isError);
    el.classList.toggle('text-primary-500', !isError);
    el.classList.remove('opacity-0');
    // Warning messages (errors) should stay visible, success messages auto-hide
    if (!isError) {
        setTimeout(() => el.classList.add('opacity-0'), 2500);
    }
}

function saveModelConfig() {
    const model = getSelectedModel();
    if (!model) return;

    const updates = { model: model };
    const effortWrap = document.getElementById('cfg-reasoning-effort-wrap');
    if (effortWrap && !effortWrap.classList.contains('hidden')) {
        updates.reasoning_effort_by_model = { [`${cfgProviderValue}:${model.trim().toLowerCase()}`]: cfgReasoningEffortValue };
    }
    const p = configProviders[cfgProviderValue];
    updates.use_linkai = (cfgProviderValue === 'linkai');
    if (cfgProviderValue === 'linkai') {
        updates.bot_type = '';
    } else {
        updates.bot_type = cfgProviderValue;
    }
    if (p && p.api_base_key) {
        const base = document.getElementById('cfg-api-base').value.trim();
        if (base) updates[p.api_base_key] = base;
    }
    if (p && p.api_key_field) {
        const keyInput = document.getElementById('cfg-api-key');
        const rawVal = keyInput.value.trim();
        if (rawVal && keyInput.dataset.masked !== '1') {
            updates[p.api_key_field] = rawVal;
        }
    }

    const btn = document.getElementById('cfg-model-save');
    btn.disabled = true;
    fetch('/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ updates })
    })
    .then(r => r.json())
    .then(data => {
        if (data.status === 'success') {
            configCurrentModel = model;
            if (updates.reasoning_effort_by_model) Object.assign(configReasoningByModel, updates.reasoning_effort_by_model);
            if (data.applied) {
                const keyInput = document.getElementById('cfg-api-key');
                Object.entries(data.applied).forEach(([k, v]) => {
                    if (k === 'model') return;
                    if (k.includes('api_key')) {
                        const masked = v.length > 8
                            ? v.substring(0, 4) + '*'.repeat(v.length - 8) + v.substring(v.length - 4)
                            : v;
                        configApiKeys[k] = masked;
                        if (keyInput.dataset.field === k) {
                            keyInput.value = masked;
                            keyInput.dataset.masked = '1';
                            keyInput.dataset.maskedVal = masked;
                            keyInput.classList.add('cfg-key-masked');
                            const toggleIcon = document.querySelector('#cfg-api-key-toggle i');
                            if (toggleIcon) toggleIcon.className = 'fas fa-eye text-xs';
                        }
                    } else {
                        configApiBases[k] = v;
                    }
                });
            }
            showStatus('cfg-model-status', 'config_saved', false);
        } else {
            showStatus('cfg-model-status', 'config_save_error', true);
        }
    })
    .catch(() => showStatus('cfg-model-status', 'config_save_error', true))
    .finally(() => { btn.disabled = false; });
}

function saveAgentConfig() {
    const updates = {
        agent_max_context_tokens: parseInt(document.getElementById('cfg-max-tokens').value) || 0,
        agent_max_context_turns: parseInt(document.getElementById('cfg-max-turns').value) || 30,
        agent_max_steps: parseInt(document.getElementById('cfg-max-steps').value) || 100,
        enable_thinking: document.getElementById('cfg-enable-thinking').checked,
        subagent_enabled: document.getElementById('cfg-subagent').checked,
        self_evolution_enabled: document.getElementById('cfg-self-evolution').checked,
    };

    const btn = document.getElementById('cfg-agent-save');
    btn.disabled = true;
    fetch('/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ updates })
    })
    .then(r => r.json())
    .then(data => {
        if (data.status === 'success') {
            showStatus('cfg-agent-status', 'config_saved', false);
        } else {
            showStatus('cfg-agent-status', 'config_save_error', true);
        }
    })
    .catch(() => showStatus('cfg-agent-status', 'config_save_error', true))
    .finally(() => { btn.disabled = false; });
}

const PASSWORD_MIN_LENGTH = 6;
const COMMON_PASSWORDS = new Set([
    'password', 'passw0rd', 'password1', 'admin', 'admin123', 'administrator', 'root123',
    'qwerty', 'qwerty123', 'iloveyou', '1q2w3e4r', 'a123456', '123456a', 'abc123456', 'woaini1314',
]);
const PASSWORD_SEQUENCES = ['01234567890', '9876543210', 'abcdefghijklmnopqrstuvwxyz', 'qwertyuiopasdfghjklzxcvbnm'];
const PASSWORD_STRENGTH_COLOR = {
    short: 'text-red-500', weak: 'text-red-500', medium: 'text-amber-500', strong: 'text-primary-500',
};

// A rough hint while typing, not a guarantee: length and character variety,
// with common and keyboard-run passwords always rated weak.
function passwordStrength(pwd) {
    if (pwd.length < PASSWORD_MIN_LENGTH) return 'short';
    const lower = pwd.toLowerCase();
    if (COMMON_PASSWORDS.has(lower) || /^(.)\1+$/.test(pwd) || PASSWORD_SEQUENCES.some(s => s.includes(lower))) return 'weak';
    const kinds = [/[a-z]/, /[A-Z]/, /\d/, /[^A-Za-z0-9]/].filter(re => re.test(pwd)).length;
    if ((pwd.length >= 10 && kinds >= 3) || (pwd.length >= 14 && kinds >= 2)) return 'strong';
    if (pwd.length >= 8 && kinds >= 2) return 'medium';
    return 'weak';
}

function updatePasswordStrength(pwd) {
    const hint = document.getElementById('cfg-password-hint');
    const el = document.getElementById('cfg-password-strength');
    if (!hint || !el) return;
    const level = pwd ? passwordStrength(pwd) : '';
    hint.classList.toggle('hidden', !!level);
    el.classList.toggle('hidden', !level);
    el.className = el.className.replace(/\btext-(red|amber|primary)-500\b/g, '').trim();
    if (!level) return;
    el.classList.add(PASSWORD_STRENGTH_COLOR[level]);
    el.textContent = t(`config_password_${level}`);
}

// Saves the default permission and the access password, whichever changed.
function saveSecurityConfig() {
    const updates = {};
    const permEl = document.getElementById('cfg-permission');
    const mode = permEl ? getDropdownValue(permEl) : '';
    if (mode && mode !== cfgSavedPermission) updates.agent_permission_mode = mode;

    const input = document.getElementById('cfg-password');
    const pwdShown = !document.getElementById('cfg-password-row').classList.contains('hidden');
    const newPwd = input.value.trim();
    // Edited: a new password typed, or the one set before cleared.
    const pwdChanged = pwdShown && input.dataset.masked !== '1' && !!(newPwd || input.dataset.maskedVal);
    if (pwdChanged) {
        if (newPwd && passwordStrength(newPwd) === 'short') {
            showStatus('cfg-security-status', 'config_password_short', true);
            return;
        }
        updates.web_password = newPwd;
    }
    if (!Object.keys(updates).length) {
        showStatus('cfg-security-status', 'config_saved', false);
        return;
    }
    const btn = document.getElementById('cfg-security-save');
    btn.disabled = true;
    fetch('/config', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ updates })
    })
    .then(r => r.json())
    .then(data => {
        if (data.status !== 'success') {
            showStatus('cfg-security-status', 'config_save_error', true);
            return;
        }
        if (updates.agent_permission_mode) {
            cfgSavedPermission = mode;
            // Sessions that never pinned their own follow the default.
            refreshSessionSettings();
        }
        if (!pwdChanged) {
            showStatus('cfg-security-status', 'config_saved', false);
            return;
        }
        updatePasswordStrength('');
        const logoutBtn = document.getElementById('logout-btn-header');
        if (newPwd) {
            showStatus('cfg-security-status', 'config_password_changed', false);
            // Mark as masked so user needs to re-enter to change again
            input.dataset.masked = '1';
            input.dataset.maskedVal = newPwd;
            input.value = '••••••••';
            input.classList.add('cfg-key-masked');
            if (logoutBtn) logoutBtn.classList.remove('hidden');
        } else {
            input.dataset.masked = '';
            input.dataset.maskedVal = '';
            input.classList.remove('cfg-key-masked');
            // Show security warning if password was cleared with public host
            if (data.warning === 'password_cleared_with_public_host') {
                showStatus('cfg-security-status', 'config_password_security_warning', true);
            } else {
                showStatus('cfg-security-status', 'config_password_cleared', false);
            }
            if (logoutBtn) logoutBtn.classList.add('hidden');
        }
    })
    .catch(() => showStatus('cfg-security-status', 'config_save_error', true))
    .finally(() => { btn.disabled = false; });
}

function loadConfigView() {
    fetch('/config').then(r => r.json()).then(data => {
        if (data.status !== 'success') return;
        appConfig = data;
        initConfigView(data);
    }).catch(() => {});
}

// ---- Chat API: the OpenAI-compatible /v1 endpoint, an entry in Integrations --

let externalApiState = { enabled: false, api_key: '' };
let externalApiLang = 'curl';

function _externalApiRevealed() {
    return !document.getElementById('cfg-api-token').classList.contains('cfg-key-masked');
}

function externalApiExample(lang, reveal) {
    const base = `${integrationBaseUrl()}/v1`;
    const raw = externalApiState.api_key || '';
    const key = reveal ? raw : raw.slice(0, 7) + '********' + raw.slice(-4);
    if (lang === 'python') {
        return [
            'import requests',
            '',
            'resp = requests.post(',
            `    "${base}/chat/completions",`,
            `    headers={"Authorization": "Bearer ${key}"},`,
            '    json={"messages": [{"role": "user", "content": "Hello"}]},',
            ')',
            'print(resp.json()["choices"][0]["message"]["content"])',
        ].join('\n');
    }
    if (lang === 'node') {
        return [
            `const resp = await fetch("${base}/chat/completions", {`,
            '  method: "POST",',
            `  headers: { "Authorization": "Bearer ${key}", "Content-Type": "application/json" },`,
            '  body: JSON.stringify({ messages: [{ role: "user", content: "Hello" }] }),',
            '});',
            'const data = await resp.json();',
            'console.log(data.choices[0].message.content);',
        ].join('\n');
    }
    return [
        `curl ${base}/chat/completions \\`,
        `  -H "Authorization: Bearer ${key}" \\`,
        '  -H "Content-Type: application/json" \\',
        `  -d '{"messages": [{"role": "user", "content": "Hello"}]}'`,
    ].join('\n');
}

function renderExternalApi() {
    const s = externalApiState;
    renderIntegrations();
    const docs = document.getElementById('cfg-api-docs');
    if (docs) docs.href = (currentLang === 'zh' ? 'https://docs.cowagent.ai/zh' : 'https://docs.cowagent.ai') + '/channels/chat-api';
    if (!s.enabled || !document.getElementById('cfg-api-token')) return;
    document.getElementById('cfg-api-base-url').value = `${integrationBaseUrl()}/v1`;
    document.getElementById('cfg-api-token').value = s.api_key || '';
    document.querySelectorAll('.cfg-api-lang').forEach(btn => {
        btn.classList.toggle('active', btn.dataset.lang === externalApiLang);
    });
    document.getElementById('cfg-api-example').textContent = externalApiExample(externalApiLang, _externalApiRevealed());
}

function loadExternalApi() {
    return fetch('/api/external_api').then(r => r.json()).then(data => {
        if (data.status !== 'success') return;
        externalApiState = data;
        renderExternalApi();
    }).catch(() => {});
}

function _postExternalApi(action) {
    return fetch('/api/external_api', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ action })
    })
    .then(r => r.json())
    .then(data => {
        if (data.status === 'success') externalApiState = data;
    })
    .catch(() => {})
    .finally(renderExternalApi);
}

function openExternalApi() {
    const overlay = document.getElementById('intg-api-overlay');
    if (!overlay._bound) {
        overlay._bound = true;
        overlay.addEventListener('click', e => { if (e.target === overlay) closeExternalApi(); });
    }
    renderExternalApi();
    overlay.classList.remove('hidden');
}

function closeExternalApi() {
    document.getElementById('intg-api-overlay').classList.add('hidden');
}

/** Turn it on from the add dialog, then show the key and examples. */
function pickAddChatApi() {
    closeAddIntegration();
    showConfirmDialog({
        title: t('config_api_enable'),
        message: t('config_api_enable_confirm'),
        okText: t('config_api_enable_ok'),
        onConfirm: () => _postExternalApi('enable').then(() => { if (externalApiState.enabled) openExternalApi(); }),
    });
}

function disableExternalApi() {
    showConfirmDialog({
        title: t('config_api_disable'),
        message: t('config_api_disable_confirm'),
        okText: t('config_api_disable_ok'),
        tone: 'danger',
        onConfirm: () => _postExternalApi('disable').then(closeExternalApi),
    });
}

function regenerateExternalApiKey() {
    showConfirmDialog({
        title: t('config_api_regenerate'),
        message: t('config_api_regenerate_confirm'),
        okText: t('config_api_regenerate'),
        onConfirm: () => _postExternalApi('regenerate'),
    });
}

function switchExternalApiExample(lang) {
    externalApiLang = lang;
    renderExternalApi();
}

function toggleExternalApiKey() {
    const input = document.getElementById('cfg-api-token');
    const masked = input.classList.toggle('cfg-key-masked');
    document.querySelector('#cfg-api-token-toggle i').className = masked ? 'fas fa-eye text-xs' : 'fas fa-eye-slash text-xs';
    renderExternalApi();
}

function copyExternalApiField(id, btn) {
    const text = id === 'cfg-api-example'
        ? externalApiExample(externalApiLang, true)
        : document.getElementById(id).value;
    copyToClipboard(text).then(() => {
        const icon = btn.querySelector('i');
        const original = icon.className;
        icon.className = original.replace(/far fa-copy/, 'fas fa-check');
        setTimeout(() => { icon.className = original; }, 1200);
    }).catch(() => {});
}

function switchConfigTab(tab) {
    ['basic', 'models', 'devices'].forEach(name => {
        document.getElementById(`config-tab-${name}`)?.classList.toggle('active', name === tab);
        document.getElementById(`config-panel-${name}`)?.classList.toggle('hidden', name !== tab);
    });
    if (tab === 'models') loadModelsView();
    if (tab === 'devices') loadDevicesView();
    else stopDevicesView();
    // Re-pull /config when returning to Basic: a provider added on the Models
    // tab must show up in the basic main-model provider picker without a manual
    // page refresh. loadConfigView re-renders from the fresh provider list.
    if (tab === 'basic') loadConfigView();
    routeNoteTab('config', tab);
}

