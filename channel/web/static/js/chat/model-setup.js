/* =====================================================================
   First-run guide on the chat view, shown while no chat model is set up.
   It covers the chat area only, so the sidebar stays usable, and every
   step can be skipped. Step 1 starts on the CowAgent model service
   (approve in the browser, the key is saved), with any other provider,
   key and model a pick away. Step 2 optionally sets the assistant's
   avatar, name and tone. Once skipped, a note above the composer says
   chat needs a model and reopens the guide.
   ===================================================================== */

const PERSONA_STYLE_KEYS = ['persona_style_pro', 'persona_style_fun', 'persona_style_warm', 'persona_style_brief'];
const DEFAULT_AGENT_NAME = APPEARANCE.name;
const CODEX_PROVIDER_ID = 'codex';
const CUSTOM_MODEL_VALUE = '__custom__';
// Skipping hides the guide until the tab is closed, as on the desktop app.
const ONBOARDING_SKIP_KEY = 'cow_onboarding_skipped';

// { state, step, provider, manualKey, avatarFile, originalName } while the guide is open.
let _ob = null;

const OB_INPUT_CLS = 'w-full px-3 py-2 rounded-lg border border-slate-200 dark:border-white/10 bg-panel text-sm text-slate-800 dark:text-slate-100 outline-none focus:border-primary-400 transition-colors';
const OB_LABEL_CLS = 'block mb-1.5 text-sm font-medium text-slate-600 dark:text-slate-400';

// Only a setup that clearly can't chat counts as missing, so a working one is never covered by
// the guide: a provider the list doesn't know (an older bot type) is taken as set up.
function _chatModelReady(state) {
    const chat = state && state.capabilities && state.capabilities.chat;
    if (!chat || !chat.current_provider) return false;
    const providers = Array.isArray(state.providers) ? state.providers : null;
    if (!providers) return true;
    const linkai = providers.find(p => p.id === 'linkai');
    if (chat.use_linkai && linkai && linkai.configured) return true;
    const provider = providers.find(p => p.id === chat.current_provider);
    if (!provider) return true;
    return !!(provider.configured || (provider.is_custom && (provider.custom_name || provider.api_base)));
}

function _modelsPost(body) {
    return fetch('/api/models', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
    }).then(r => r.json());
}

async function _loadModelsState() {
    const state = await fetch('/api/models').then(r => r.json());
    if (state.status !== 'success') throw new Error(state.message || '');
    return state;
}

async function refreshModelSetup() {
    if (!document.getElementById('chat-main') || !accountIsAdmin()) return;
    if (_ob && !document.getElementById('onboarding-panel')) _ob = null;
    let state;
    try {
        state = await _loadModelsState();
    } catch (e) {
        return;
    }
    if (_chatModelReady(state)) {
        _renderModelBanner(false);
        // Set up elsewhere (e.g. the models page): the guide is done, unless it is on the persona step.
        if (_ob && _ob.step === 1) _closeOnboarding();
        return;
    }
    if (_ob) return;
    if (sessionStorage.getItem(ONBOARDING_SKIP_KEY)) {
        _renderModelBanner(true);
        return;
    }
    _openOnboarding(state);
}

// Shown above the composer after the guide was skipped: chat can't work without a model.
function _renderModelBanner(show) {
    const existing = document.getElementById('model-setup-banner');
    if (!show) {
        if (existing) existing.remove();
        return;
    }
    const card = document.getElementById('composer-card');
    if (existing || !card) return;
    const banner = document.createElement('div');
    banner.id = 'model-setup-banner';
    banner.className = 'mb-2 flex items-center justify-center gap-2 text-xs text-slate-400 dark:text-slate-500';
    banner.innerHTML = `
        <span>${escapeHtml(t('setup_banner_text'))}</span>
        <button type="button" class="inline-flex items-center gap-1 font-medium text-primary-600 dark:text-primary-400 hover:underline cursor-pointer">${escapeHtml(t('setup_banner_action'))}<i class="fas fa-arrow-right text-[10px]"></i></button>`;
    banner.querySelector('button').addEventListener('click', async () => {
        sessionStorage.removeItem(ONBOARDING_SKIP_KEY);
        _renderModelBanner(false);
        await refreshModelSetup();
    });
    card.parentElement.insertBefore(banner, card);
}

// ---------------------------------------------------------------------
// Guide panel
// ---------------------------------------------------------------------

function _openOnboarding(state) {
    const host = document.getElementById('chat-main');
    if (!host) return;
    _renderModelBanner(false);
    _ob = { state, step: 1, provider: '', manualKey: false, avatarFile: null, originalName: DEFAULT_AGENT_NAME };
    const panel = document.createElement('div');
    panel.id = 'onboarding-panel';
    panel.className = 'absolute inset-0 z-30 flex overflow-y-auto bg-canvas';
    // m-auto rather than centering the column, so a tall step scrolls instead of clipping its top.
    panel.innerHTML = `
        <div class="m-auto w-full max-w-lg px-6 py-10">
            <div id="ob-dots" class="flex items-center justify-center gap-2 mb-8"></div>
            <div id="ob-step-model">${_modelStepHtml()}</div>
            <div id="ob-step-persona" class="hidden"></div>
            <p id="ob-error" class="mt-4 text-sm text-red-500 hidden"></p>
            <div class="mt-10 flex items-center justify-between gap-3">
                <span id="ob-step-label" class="text-xs text-slate-400"></span>
                <div class="flex items-center gap-2">
                    <button type="button" data-ob="back" class="hidden px-4 py-2 rounded-lg border border-slate-200 dark:border-white/10 text-sm font-medium text-slate-600 dark:text-slate-300 hover:bg-slate-100 dark:hover:bg-white/5 cursor-pointer transition-colors disabled:opacity-50 inline-flex items-center gap-1.5">
                        <i class="fas fa-arrow-left text-xs"></i>${escapeHtml(t('onboarding_back'))}
                    </button>
                    <button type="button" data-ob="skip" class="px-4 py-2 rounded-lg text-sm font-medium text-slate-400 hover:text-slate-600 dark:hover:text-slate-200 cursor-pointer transition-colors disabled:opacity-50">${escapeHtml(t('onboarding_skip'))}</button>
                    <button type="button" data-ob="next" class="px-5 py-2 rounded-lg bg-primary-500 hover:bg-primary-600 text-white text-sm font-medium cursor-pointer transition-colors disabled:opacity-50 disabled:cursor-not-allowed inline-flex items-center gap-1.5"></button>
                </div>
            </div>
        </div>`;
    host.appendChild(panel);
    panel.querySelector('[data-ob="back"]').addEventListener('click', () => _showStep(1));
    panel.querySelector('[data-ob="skip"]').addEventListener('click', _skipOnboarding);
    panel.querySelector('[data-ob="next"]').addEventListener('click', () => (_ob.step === 1 ? _saveModelStep() : _savePersonaStep()));
    _showStep(1);
    _bindModelStep();
}

function _closeOnboarding() {
    const signin = document.getElementById('ob-signin');
    if (signin) unmountCowAgentSignIn(signin);
    const panel = document.getElementById('onboarding-panel');
    if (panel) panel.remove();
    _ob = null;
}

function _skipOnboarding() {
    const modelMissing = _ob && _ob.step === 1;
    _closeOnboarding();
    // Past step 1 the model is already saved, so there is nothing left to come back for.
    if (modelMissing) {
        sessionStorage.setItem(ONBOARDING_SKIP_KEY, '1');
        _renderModelBanner(true);
    }
}

function _showStep(step) {
    _ob.step = step;
    _setError('');
    document.getElementById('ob-step-model').classList.toggle('hidden', step !== 1);
    document.getElementById('ob-step-persona').classList.toggle('hidden', step !== 2);
    document.getElementById('ob-dots').innerHTML = [1, 2].map(i => `<span class="h-1.5 rounded-full transition-all ${
        i === step ? 'w-8 bg-primary-500' : i < step ? 'w-4 bg-primary-500 opacity-50' : 'w-4 bg-slate-200 dark:bg-white/10'}"></span>`).join('');
    document.getElementById('ob-step-label').textContent = t('onboarding_step').replace('{n}', step).replace('{total}', 2);
    document.querySelector('#onboarding-panel [data-ob="back"]').classList.toggle('hidden', step !== 2);
    _setBusy(false);
}

function _setBusy(busy) {
    const panel = document.getElementById('onboarding-panel');
    if (!panel) return;
    panel.querySelectorAll('[data-ob]').forEach(b => { b.disabled = busy; });
    const next = panel.querySelector('[data-ob="next"]');
    next.innerHTML = busy
        ? `<i class="fas fa-spinner fa-spin text-xs"></i>${escapeHtml(t('onboarding_saving'))}`
        : `${escapeHtml(t(_ob.step === 1 ? 'onboarding_next' : 'onboarding_finish'))}<i class="fas fa-arrow-right text-xs"></i>`;
    if (!busy) _syncNext();
}

function _setError(message) {
    const el = document.getElementById('ob-error');
    if (!el) return;
    el.textContent = message || '';
    el.classList.toggle('hidden', !message);
}

// ---------------------------------------------------------------------
// Step 1: chat model
// ---------------------------------------------------------------------

function _dropdownHtml(id) {
    return `<div id="${id}" class="cfg-dropdown" tabindex="0">
        <div class="cfg-dropdown-selected"><span class="cfg-dropdown-text">--</span><i class="fas fa-chevron-down cfg-dropdown-arrow"></i></div>
        <div class="cfg-dropdown-menu"></div>
    </div>`;
}

function _modelStepHtml() {
    return `
        <div class="text-center">
            <div class="w-14 h-14 rounded-2xl bg-primary-50 dark:bg-primary-900/30 text-primary-500 flex items-center justify-center mx-auto">
                <i class="fas fa-wand-magic-sparkles text-xl"></i>
            </div>
            <h1 class="mt-4 text-2xl font-bold text-slate-800 dark:text-slate-100">${escapeHtml(t('onboarding_welcome_title'))}</h1>
            <p class="mt-2 text-sm text-slate-500 dark:text-slate-400">${escapeHtml(t('setup_model_desc'))}</p>
        </div>
        <div class="mt-8 space-y-4">
            <div>
                <label class="${OB_LABEL_CLS}">${escapeHtml(t('config_provider'))}</label>
                ${_dropdownHtml('ob-provider')}
            </div>
            <div id="ob-signin-wrap" class="hidden">
                <div id="ob-signin" class="rounded-lg border border-slate-200 dark:border-white/10 bg-panel p-4"></div>
                <p class="mt-3 text-center text-xs">
                    <button type="button" id="ob-manual" class="text-slate-500 dark:text-slate-400 hover:text-primary-600 dark:hover:text-primary-400 cursor-pointer">${escapeHtml(t('setup_signin_manual'))}</button>
                </p>
            </div>
            <div id="ob-codex" class="hidden rounded-lg border border-slate-200 dark:border-white/10 p-4">
                <p class="text-xs text-slate-500 dark:text-slate-400 leading-relaxed">${escapeHtml(t('models_codex_intro'))}</p>
                <button type="button" id="ob-codex-login" class="mt-3 px-4 py-2 rounded-lg bg-primary-500 hover:bg-primary-600 text-white text-sm font-medium cursor-pointer transition-colors">${escapeHtml(t('models_codex_sign_in'))}</button>
            </div>
            <div id="ob-key-wrap" class="hidden">
                <label class="${OB_LABEL_CLS}">API Key</label>
                <input id="ob-key" type="password" autocomplete="off" class="${OB_INPUT_CLS} font-mono placeholder:font-sans" placeholder="${escapeHtml(t('onboarding_apikey_placeholder'))}">
                <a id="ob-key-guide" target="_blank" rel="noreferrer" class="hidden mt-1.5 inline-flex items-center gap-1 text-xs text-primary-600 dark:text-primary-400 hover:underline">
                    ${escapeHtml(t('onboarding_key_guide'))}<i class="fas fa-arrow-up-right-from-square text-[10px]"></i>
                </a>
            </div>
            <div id="ob-base-wrap" class="hidden">
                <div class="mb-1.5 flex items-center justify-between gap-2">
                    <label class="text-sm font-medium text-slate-600 dark:text-slate-400">${escapeHtml(t('onboarding_apibase'))}</label>
                    <div id="ob-base-presets" class="flex items-center gap-1.5"></div>
                </div>
                <input id="ob-base" type="text" class="${OB_INPUT_CLS} font-mono">
            </div>
            <div id="ob-model-wrap" class="hidden">
                <label class="${OB_LABEL_CLS}">${escapeHtml(t('config_model_name'))}</label>
                ${_dropdownHtml('ob-model')}
                <input id="ob-model-custom" type="text" class="${OB_INPUT_CLS} font-mono mt-2 hidden" placeholder="${escapeHtml(t('config_custom_model_hint'))}">
            </div>
        </div>
        <p id="ob-signin-back" class="hidden mt-4 text-center text-xs text-slate-400">
            ${escapeHtml(t('setup_signin_title'))}
            <button type="button" id="ob-signin-back-btn" class="text-primary-600 dark:text-primary-400 hover:underline cursor-pointer">${escapeHtml(t('setup_signin_entry'))}</button>
        </p>`;
}

function _providerMeta(id) {
    return ((_ob && _ob.state.providers) || []).find(p => p.id === id) || null;
}

function _hasCowAgent() {
    const chat = _ob.state.capabilities.chat || {};
    return (chat.providers || []).includes(COWAGENT_PROVIDER_ID);
}

// The CowAgent model service leads; every other provider follows in the backend's order.
function _providerOptions() {
    const ids = ((_ob.state.capabilities.chat || {}).providers || []).slice();
    ids.sort((a, b) => (b === COWAGENT_PROVIDER_ID) - (a === COWAGENT_PROVIDER_ID));
    return ids.map(id => {
        const meta = _providerMeta(id);
        return { value: id, label: (meta && localizedLabel(meta.label)) || id };
    });
}

function _selectProvider(id) {
    initDropdown(document.getElementById('ob-provider'), _providerOptions(), id, _pickProvider, { placeholder: t('onboarding_select_provider') });
    if (id) _pickProvider(id);
}

function _bindModelStep() {
    document.getElementById('ob-key').addEventListener('input', _syncNext);
    document.getElementById('ob-base').addEventListener('input', _syncBasePresets);
    document.getElementById('ob-model-custom').addEventListener('input', _syncNext);
    document.getElementById('ob-codex-login').addEventListener('click', _codexSignIn);
    document.getElementById('ob-manual').addEventListener('click', () => {
        _ob.manualKey = true;
        _pickProvider(COWAGENT_PROVIDER_ID);
        document.getElementById('ob-key').focus();
    });
    document.getElementById('ob-signin-back-btn').addEventListener('click', () => {
        _ob.manualKey = false;
        _pickProvider(COWAGENT_PROVIDER_ID);
    });
    _selectProvider(_hasCowAgent() ? COWAGENT_PROVIDER_ID : '');
}

function _pickProvider(id) {
    _ob.provider = id;
    _setError('');
    const meta = _providerMeta(id);
    const isCodex = id === CODEX_PROVIDER_ID;
    const isCowAgent = id === COWAGENT_PROVIDER_ID;
    // A CowAgent key saved before (e.g. in config.json) goes straight to the fields.
    const signIn = isCowAgent && !(meta && meta.configured);
    const fields = !isCodex && (!signIn || _ob.manualKey);
    const codexReady = isCodex && !!(meta && meta.configured && (meta.models || []).length);

    const signinHost = document.getElementById('ob-signin');
    const showSignIn = signIn && !_ob.manualKey;
    document.getElementById('ob-signin-wrap').classList.toggle('hidden', !showSignIn);
    if (showSignIn) {
        mountCowAgentSignIn(signinHost, { meta, useForChat: true, onDone: _onSignedIn });
    } else {
        unmountCowAgentSignIn(signinHost);
    }
    document.getElementById('ob-codex').classList.toggle('hidden', !isCodex || codexReady);
    document.getElementById('ob-key-wrap').classList.toggle('hidden', !fields);
    document.getElementById('ob-base-wrap').classList.toggle('hidden', !fields || !(meta && meta.api_base_field));
    document.getElementById('ob-model-wrap').classList.toggle('hidden', isCodex ? !codexReady : !fields);
    document.getElementById('ob-signin-back').classList.toggle('hidden', !signIn || !_ob.manualKey);

    const key = document.getElementById('ob-key');
    key.value = '';
    // A key saved before (e.g. in config.json) can stay as it is.
    key.placeholder = meta && meta.configured && meta.api_key_masked ? meta.api_key_masked : t('onboarding_apikey_placeholder');
    if (fields && meta && meta.api_base_field) _fillBase(meta);
    _fillModels(id);
    _syncNext();
}

// Same rule as the models page: a provider not set up yet starts on the preset for the UI language.
function _fillBase(meta) {
    const input = document.getElementById('ob-base');
    const wrap = document.getElementById('ob-base-presets');
    const presets = meta.api_base_presets || [];
    const showChips = currentLang === 'zh' && presets.length > 1;
    input.placeholder = meta.api_base_default || meta.api_base_placeholder || '';
    input.value = meta.api_base || '';
    if (presets.length && !meta.configured && (!meta.api_base || meta.api_base === meta.api_base_default)) {
        input.value = presets[currentLang === 'zh' ? 0 : presets.length - 1].value;
    }
    wrap.innerHTML = showChips ? presets.map(p => `<button type="button" data-base="${escapeHtml(p.value)}"
        class="px-2 py-0.5 rounded-md text-xs border cursor-pointer transition-colors">${escapeHtml(localizedLabel(p.label))}</button>`).join('') : '';
    wrap.querySelectorAll('[data-base]').forEach(chip => {
        chip.addEventListener('click', () => {
            input.value = chip.dataset.base;
            _syncBasePresets();
        });
    });
    _syncBasePresets();
}

function _syncBasePresets() {
    const meta = _providerMeta(_ob.provider);
    const presets = (meta && meta.api_base_presets) || [];
    const active = presets.length ? matchBasePreset(presets, document.getElementById('ob-base').value) : null;
    document.querySelectorAll('#ob-base-presets [data-base]').forEach(chip => {
        const on = !!active && chip.dataset.base === active.value;
        chip.classList.toggle('border-primary-500', on);
        chip.classList.toggle('text-primary-500', on);
        chip.classList.toggle('border-slate-200', !on);
        chip.classList.toggle('dark:border-slate-600', !on);
        chip.classList.toggle('text-slate-500', !on);
    });
    const guide = document.getElementById('ob-key-guide');
    const url = active && active.keys_url;
    guide.classList.toggle('hidden', !url);
    if (url) guide.href = url;
}

function _fillModels(providerId) {
    const chat = _ob.state.capabilities.chat || {};
    const meta = _providerMeta(providerId);
    const raw = (chat.provider_models && chat.provider_models[providerId]) || (meta && meta.models) || [];
    const options = raw.map(m => (typeof m === 'string'
        ? { value: m, label: m }
        : { value: m.value, label: m.label || m.value, hint: m.hint || '' })).filter(o => o.value);
    options.push({ value: CUSTOM_MODEL_VALUE, label: t('onboarding_custom_model') });
    const custom = document.getElementById('ob-model-custom');
    custom.value = '';
    const onPick = (value) => {
        custom.classList.toggle('hidden', value !== CUSTOM_MODEL_VALUE);
        if (value === CUSTOM_MODEL_VALUE) custom.focus();
        _syncNext();
    };
    initDropdown(document.getElementById('ob-model'), options, options[0].value, onPick);
    custom.classList.toggle('hidden', options[0].value !== CUSTOM_MODEL_VALUE);
}

function _selectedModel() {
    const value = getDropdownValue(document.getElementById('ob-model'));
    return value === CUSTOM_MODEL_VALUE ? document.getElementById('ob-model-custom').value.trim() : value;
}

// On the CowAgent sign-in, the browser approval moves on by itself.
function _onSignIn() {
    return !document.getElementById('ob-signin-wrap').classList.contains('hidden');
}

function _modelStepReady() {
    const id = _ob.provider;
    if (!id || _onSignIn()) return false;
    const meta = _providerMeta(id);
    if (id === CODEX_PROVIDER_ID) return !!(meta && meta.configured) && !!_selectedModel();
    const hasKey = !!document.getElementById('ob-key').value.trim() || !!(meta && meta.configured);
    return hasKey && !!_selectedModel();
}

function _syncNext() {
    const next = document.querySelector('#onboarding-panel [data-ob="next"]');
    if (!next || !_ob) return;
    next.classList.toggle('hidden', _ob.step === 1 && _onSignIn());
    next.disabled = _ob.step === 1 && !_modelStepReady();
}

// Fresh provider data first, so going back to step 1 shows the saved key rather than the sign-in.
async function _onSignedIn() {
    try {
        const state = await _loadModelsState();
        if (!_ob) return;
        _ob.state = state;
        _pickProvider(_ob.provider);
    } catch (e) {
        if (!_ob) return;
    }
    _enterPersonaStep();
}

// Codex signs in with a ChatGPT account through the models page dialog.
function _codexSignIn() {
    modelsState.providers = _ob.state.providers || [];
    modelsState.capabilities = _ob.state.capabilities || {};
    openVendorModal(CODEX_PROVIDER_ID, async () => {
        if (!_ob) return;
        try {
            _ob.state = await _loadModelsState();
        } catch (e) {
            return;
        }
        _pickProvider(CODEX_PROVIDER_ID);
    });
}

async function _saveModelStep() {
    if (!_modelStepReady()) return;
    const provider = _ob.provider;
    const key = document.getElementById('ob-key').value.trim();
    const meta = _providerMeta(provider);
    const base = meta && meta.api_base_field ? document.getElementById('ob-base').value.trim() : '';
    _setError('');
    _setBusy(true);
    try {
        if (provider !== CODEX_PROVIDER_ID && (key || base)) {
            const res = await _modelsPost({
                action: 'set_provider',
                provider_id: provider,
                ...(key ? { api_key: key } : {}),
                ...(base ? { api_base: base } : {}),
            });
            if (res.status !== 'success') throw new Error(res.message || '');
        }
        const res = await _modelsPost({ action: 'set_capability', capability: 'chat', provider_id: provider, model: _selectedModel() });
        if (res.status !== 'success') throw new Error(res.message || '');
    } catch (e) {
        _setBusy(false);
        _setError(e.message || t('onboarding_save_failed'));
        return;
    }
    _enterPersonaStep();
}

// ---------------------------------------------------------------------
// Step 2: the assistant, all optional
// ---------------------------------------------------------------------

function _enterPersonaStep() {
    refreshSessionSettings();
    const host = document.getElementById('ob-step-persona');
    if (!host || !_ob) return;
    // Rendered on first entry; going back and forth keeps what was typed.
    if (!host.dataset.ready) {
        const agent = typeof findAgent === 'function' ? findAgent(defaultAgentId) : null;
        _ob.originalName = (agent && agent.name) || DEFAULT_AGENT_NAME;
        host.innerHTML = _personaStepHtml(_ob.originalName);
        _bindPersonaStep(host);
        host.dataset.ready = '1';
    }
    _showStep(2);
}

function _personaStepHtml(name) {
    const chips = PERSONA_STYLE_KEYS.map(k => `
        <button type="button" data-style="${escapeHtml(t(k))}"
                class="persona-style px-3 py-1.5 rounded-full border border-slate-300 dark:border-white/15 text-sm text-slate-600 dark:text-slate-300 cursor-pointer transition-colors">${escapeHtml(t(k))}</button>`).join('');
    return `
        <div class="text-center">
            <label class="relative w-14 h-14 mx-auto block cursor-pointer" title="${escapeHtml(t('persona_avatar'))}">
                <img id="persona-avatar-img" src="/assets/logo.jpg" alt="" class="w-14 h-14 rounded-2xl object-cover">
                <span class="absolute -right-1.5 -bottom-1.5 w-6 h-6 rounded-full bg-primary-500 text-white border-2 border-white dark:border-slate-900 flex items-center justify-center">
                    <i class="fas fa-pen text-[10px]"></i>
                </span>
                <input id="persona-avatar" type="file" accept="image/png,image/jpeg,image/webp,image/gif" class="hidden">
            </label>
            <h1 class="mt-4 text-2xl font-bold text-slate-800 dark:text-slate-100">${escapeHtml(t('persona_title'))}</h1>
            <p class="mt-2 text-sm text-slate-500 dark:text-slate-400">${escapeHtml(t('persona_desc'))}</p>
        </div>
        <div class="mt-8 space-y-4">
            <div>
                <label class="${OB_LABEL_CLS}">${escapeHtml(t('persona_name'))}</label>
                <input id="persona-name" maxlength="40" value="${escapeHtml(name)}" placeholder="${escapeHtml(DEFAULT_AGENT_NAME)}" class="${OB_INPUT_CLS}">
            </div>
            <div>
                <label class="${OB_LABEL_CLS}">${escapeHtml(t('persona_user'))}</label>
                <input id="persona-user" maxlength="40" placeholder="${escapeHtml(t('persona_user_placeholder'))}" class="${OB_INPUT_CLS}">
            </div>
            <div>
                <label class="${OB_LABEL_CLS}">${escapeHtml(t('persona_style'))}</label>
                <div class="flex flex-wrap gap-2">${chips}</div>
                <input id="persona-style" maxlength="120" placeholder="${escapeHtml(t('persona_style_placeholder'))}" class="${OB_INPUT_CLS} mt-2">
            </div>
        </div>`;
}

function _bindPersonaStep(host) {
    const avatarInput = host.querySelector('#persona-avatar');
    avatarInput.addEventListener('change', () => {
        _ob.avatarFile = (avatarInput.files && avatarInput.files[0]) || null;
        if (_ob.avatarFile) host.querySelector('#persona-avatar-img').src = URL.createObjectURL(_ob.avatarFile);
    });
    const styleInput = host.querySelector('#persona-style');
    const paintChips = () => {
        const value = styleInput.value.trim();
        host.querySelectorAll('.persona-style').forEach(c => {
            const on = c.dataset.style === value;
            ['border-primary-400', 'text-primary-600', 'bg-primary-50', 'dark:text-primary-400', 'dark:bg-primary-900/20']
                .forEach(cls => c.classList.toggle(cls, on));
            ['border-slate-300', 'dark:border-white/15', 'text-slate-600', 'dark:text-slate-300']
                .forEach(cls => c.classList.toggle(cls, !on));
        });
    };
    host.querySelectorAll('.persona-style').forEach(chip => {
        chip.addEventListener('click', () => {
            styleInput.value = styleInput.value.trim() === chip.dataset.style ? '' : chip.dataset.style;
            paintChips();
        });
    });
    styleInput.addEventListener('input', paintChips);
}

async function _savePersonaStep() {
    const name = document.getElementById('persona-name').value.trim();
    const userName = document.getElementById('persona-user').value.trim();
    const style = document.getElementById('persona-style').value.trim();
    const avatarFile = _ob.avatarFile;
    // Untouched, it stays with the first chat to get to know each other.
    if ((!name || name === _ob.originalName) && !userName && !style && !avatarFile) {
        _closeOnboarding();
        return;
    }
    _setError('');
    _setBusy(true);
    try {
        const res = await fetch('/api/agents', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
                action: 'set_persona', id: defaultAgentId,
                name: name || _ob.originalName, user_name: userName, personality: style,
            }),
        }).then(r => r.json());
        if (res.status !== 'success') throw new Error(res.message || '');
    } catch (e) {
        _setBusy(false);
        _setError(t('persona_failed'));
        return;
    }
    _closeOnboarding();
    if (typeof loadAgentCatalog === 'function') await loadAgentCatalog();
    if (avatarFile && typeof uploadAgentAvatar === 'function') uploadAgentAvatar(defaultAgentId, avatarFile);
}
