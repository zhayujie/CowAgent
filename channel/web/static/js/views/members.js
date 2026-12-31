/* The people on the team page: one person's detail, adding someone, and linking
   IM accounts. Talks to /api/members; views/team-tree.js lists them.
   Classic script sharing the global scope; uses the avatars, field labels and
   form styles of views/agents.js. */

let membersList = [];
let membersPasswordSet = true;  // the access password; accounts need one
let selectedMemberId = '';
let memberPasswordOpen = false;
let memberLink = null;          // { code, command, until }
let _memberLinkTimer = null;
let memberPick = null;          // the open list of people to link: { query, rows }
let _memberPickTimer = null;
let memberEnvOpen = false;      // the fields for a new variable
let _memberCreateFrom = null;   // the contact a new member is made from

function findMember(id) {
    return membersList.find(m => m.id === id) || null;
}

function memberAvatarHTML(member, size) {
    // The id picks the colour. Not one an Agent can have, so nobody is drawn
    // with the default Agent's logo.
    const initial = agentAvatarHTML({ id: `person:${member.id}`, name: member.name }, size);
    if (!member.avatar) return initial;
    return `<img class="agent-avatar agent-avatar-${size}" src="${escapeHtml(member.avatar)}" alt="" referrerpolicy="no-referrer"
        onerror="this.outerHTML=this.dataset.fallback" data-fallback="${escapeHtml(initial)}">`;
}

function _membersFetch(path, method, body) {
    return fetch(`/api/members${path}`, {
        method: method || 'GET',
        headers: { 'Content-Type': 'application/json' },
        body: body ? JSON.stringify(body) : undefined,
    }).then(r => r.json()).then(data => {
        if (data.status !== 'success') {
            const err = new Error(data.message || t('members_failed'));
            err.reason = data.reason;
            throw err;
        }
        return data;
    });
}

function loadMembers() {
    return _membersFetch('').then(data => {
        membersList = data.members || [];
        membersPasswordSet = !!data.password_set;
        teamOrg = data.org || teamOrg;
        if (selectedMemberId && !findMember(selectedMemberId)) closeMemberDetail();
        renderTeam();
        if (selectedMemberId) renderMemberDetail();
    }).catch(() => {});
}

// ---------------------------------------------------------------------------
// Detail
// ---------------------------------------------------------------------------

function openMemberDetail(id) {
    selectedMemberId = id;
    memberPasswordOpen = false;
    memberEnvOpen = false;
    _stopMemberLink();
    closeAgentDetail();
    document.getElementById('view-agents')?.classList.add('shows-member');
    document.getElementById('member-detail')?.classList.remove('hidden');
    renderTeam();
    if (findMember(id)) renderMemberDetail();
    else loadMembers();
}

function closeMemberDetail() {
    if (!selectedMemberId) return;
    selectedMemberId = '';
    _stopMemberLink();
    document.getElementById('view-agents')?.classList.remove('shows-member');
    document.getElementById('member-detail')?.classList.add('hidden');
    renderTeam();
}

function _memberInput(id, label, value, attrs) {
    return `<div class="agent-field">
        <label class="agent-field-label" for="${id}">${escapeHtml(label)}</label>
        <input id="${id}" class="agent-input" value="${escapeHtml(value || '')}" ${attrs || ''}>
    </div>`;
}

function _renderMemberHead(member) {
    // Their own picture: theirs or the owner's to change.
    const mayPicture = member.is_self || !account || account.role === 'owner';
    const actions = !mayPicture ? '' : `<div class="flex items-center gap-3 mt-1">
        <label class="text-xs text-primary-500 hover:text-primary-600 font-medium cursor-pointer">${escapeHtml(t('contacts_avatar_upload'))}
            <input type="file" id="member-avatar-file" accept="image/png,image/jpeg,image/webp" hidden onchange="pickMemberAvatar(this)">
        </label>
        ${member.own_avatar ? `<button type="button" class="text-xs text-slate-400 hover:text-slate-600 dark:hover:text-slate-300" onclick="saveMemberAvatar('')">${escapeHtml(t('contacts_avatar_reset'))}</button>` : ''}
    </div>`;
    document.getElementById('member-detail-identity').innerHTML = `${memberAvatarHTML(member, 56)}
        <div class="min-w-0">
            <div class="text-lg font-semibold text-slate-800 dark:text-slate-100 truncate">${escapeHtml(member.name)}</div>
            <div class="text-xs text-slate-400 truncate">${member.role === 'owner' ? escapeHtml(accountRoleLabel(member.role)) : ''}</div>
            ${actions}
        </div>`;
}

function renderMemberDetail() {
    const member = findMember(selectedMemberId);
    const body = document.getElementById('member-detail-body');
    if (!member || !body) return;
    _renderMemberHead(member);

    const mine = member.is_self;
    const owner = member.role === 'owner';
    const viewerOwner = !account || account.role === 'owner';
    // The owner's account is the owner's alone to change.
    const editable = mine || (accountIsAdmin() && (!owner || viewerOwner));
    if (!editable) {
        body.innerHTML = '';
        return;
    }
    const runs = accountIsAdmin();
    const fields = [
        _memberInput('member-name', t('members_name'), member.name, 'maxlength="40"'),
        _memberInput('member-username', t('members_username'), member.username,
            `autocomplete="off" spellcheck="false"${runs ? '' : ' disabled'}`),
    ];
    // A password or a linked chat account lets one act as that person, so
    // they are the person's own (or the owner's) to set.
    if (mine || viewerOwner) {
        fields.push(`<div class="agent-field">
            <label class="agent-field-label">${escapeHtml(t('members_password'))}</label>
            ${_memberPasswordHTML(member)}
        </div>`);
        fields.push(`<div class="agent-field">
            ${fieldLabelWithTip(t('members_im'), t('members_im_tip'))}
            <div id="member-im">${_memberImHTML(member)}</div>
        </div>`);
    }
    // Alone on the instance there is nobody to keep an account from.
    if (member.env && (membersList.length > 1 || member.env.length)) {
        fields.push(`<div class="agent-field">
            ${fieldLabelWithTip(t('members_env'), t('members_env_tip'))}
            <div id="member-env">${_memberEnvHTML(member)}</div>
        </div>`);
    }
    const manage = runs && !mine && !owner ? `
        <span class="agent-detail-delete">
            <button type="button" class="agent-btn agent-btn-text" onclick="toggleMemberDisabled()">${escapeHtml(t(member.disabled ? 'members_enable' : 'members_disable'))}</button>
            <button type="button" class="agent-btn agent-btn-danger" onclick="deleteMember()">${escapeHtml(t('members_delete'))}</button>
        </span>` : '';
    body.innerHTML = `${fields.join('')}
        <div class="agent-detail-actions">
            <button type="button" class="agent-btn agent-btn-primary" onclick="saveMember()">${escapeHtml(t('save'))}</button>${manage}
        </div>
        <div id="member-status" class="agent-field-hint mt-3"></div>`;
}

function _memberPasswordHTML(member) {
    if (member.role === 'owner') {
        return `<button type="button" class="agent-btn agent-btn-ghost" onclick="goToConsolePassword()">${escapeHtml(t(membersPasswordSet ? 'members_password_change' : 'members_password_set'))}</button>`;
    }
    if (!memberPasswordOpen) {
        return `<button type="button" class="agent-btn agent-btn-ghost" onclick="openMemberPassword()">${escapeHtml(t(member.is_self ? 'members_password_change' : 'members_password_reset'))}</button>`;
    }
    const current = member.is_self
        ? `<input id="member-password-current" type="password" class="agent-input mb-2" autocomplete="current-password" placeholder="${escapeHtml(t('members_password_current'))}">` : '';
    return `${current}<input id="member-password" type="password" class="agent-input" autocomplete="new-password" placeholder="${escapeHtml(t('members_password_new'))}">`;
}

function openMemberPassword() {
    memberPasswordOpen = true;
    // Only this field is redrawn: what was typed in the others stays.
    const field = document.querySelector('#member-detail-body [onclick="openMemberPassword()"]').parentElement;
    field.lastElementChild.outerHTML = _memberPasswordHTML(findMember(selectedMemberId));
    field.querySelector('input').focus();
}

function _memberStatus(text, bad) {
    const el = document.getElementById('member-status');
    if (!el) return;
    el.textContent = text;
    el.classList.toggle('text-red-500', !!bad);
}

function _memberTake(member) {
    const i = membersList.findIndex(m => m.id === member.id);
    if (i >= 0) membersList[i] = member;
    renderTeam();
    if (member.id === selectedMemberId) renderMemberDetail();
}

function saveMember() {
    const member = findMember(selectedMemberId);
    if (!member) return;
    const value = id => document.getElementById(id)?.value;
    const body = { name: value('member-name').trim() };
    if (accountIsAdmin()) body.username = value('member-username').trim();
    if (value('member-password')) {
        body.password = value('member-password');
        body.current_password = value('member-password-current') || '';
    }
    _membersFetch(`/${member.id}`, 'PATCH', body).then(data => {
        memberPasswordOpen = false;
        _memberTake(data.member);
        _memberStatus(t('members_saved'));
        if (data.member.is_self) accountRefresh();
    }).catch(err => _memberStatus(err.message, true));
}

function pickMemberAvatar(input) {
    const file = input.files && input.files[0];
    input.value = '';
    if (file) squareAvatar(file).then(saveMemberAvatar).catch(err => _memberStatus(err.message, true));
}

/** Saved at once. Only the head is redrawn: what was typed below stays. */
function saveMemberAvatar(avatar) {
    const id = selectedMemberId;
    _membersFetch(`/${id}`, 'PATCH', { avatar }).then(data => {
        const member = Object.assign(findMember(id), { avatar: data.member.avatar, own_avatar: data.member.own_avatar });
        renderTeam();
        if (member.id === selectedMemberId) {
            _renderMemberHead(member);
            _memberStatus(t('members_saved'));
        }
        if (member.is_self) accountRefresh();
    }).catch(err => _memberStatus(err.message, true));
}

function toggleMemberDisabled() {
    const member = findMember(selectedMemberId);
    const apply = () => _membersFetch(`/${member.id}`, 'PATCH', { disabled: !member.disabled })
        .then(data => _memberTake(data.member)).catch(err => _memberStatus(err.message, true));
    if (member.disabled) return apply();
    showConfirmDialog({
        title: t('members_disable_title').replace('{name}', member.name),
        message: t('members_disable_message'),
        okText: t('members_disable'),
        onConfirm: apply,
    });
}

function deleteMember() {
    const member = findMember(selectedMemberId);
    showConfirmDialog({
        title: t('members_delete_title').replace('{name}', member.name),
        message: t('members_delete_message'),
        okText: t('members_delete'),
        onConfirm: () => _membersFetch(`/${member.id}`, 'DELETE').then(() => {
            closeMemberDetail();
            loadMembers();
            accountRefresh();
        }).catch(err => _memberStatus(err.message, true)),
    });
}

// ---------------------------------------------------------------------------
// IM accounts
// ---------------------------------------------------------------------------

function _memberImHTML(member) {
    const rows = (member.identities || []).map(i => `
        <div class="member-im-row">
            ${contactAvatarHTML(i, 22)}
            <span class="truncate">${escapeHtml(i.channel_label)}${i.name ? ` · ${escapeHtml(i.name)}` : ''}</span>
            <button type="button" class="dev-icon-btn" onclick="unlinkMemberIm(${Number(i.id)})" data-tooltip="${escapeHtml(t('members_im_unlink'))}" data-tip-float><i class="fas fa-xmark"></i></button>
        </div>`).join('');
    if (memberPick) {
        return `${rows}<div class="member-pick">
            <input id="member-pick-query" class="agent-input" value="${escapeHtml(memberPick.query)}" oninput="searchMemberPick(this.value)"
                placeholder="${escapeHtml(t('members_pick_search'))}" autocomplete="off" spellcheck="false">
            <div id="member-pick-list" class="member-pick-list">${_memberPickRowsHTML()}</div>
            <div class="member-pick-foot">
                <button type="button" class="agent-btn agent-btn-text" onclick="startMemberLink()">${escapeHtml(t('members_im_by_code'))}</button>
                <button type="button" class="agent-btn agent-btn-text" onclick="cancelMemberLink()">${escapeHtml(t('cancel'))}</button>
            </div>
        </div>`;
    }
    if (!memberLink) {
        // Picking someone hands over their chat account, so it is the owner's
        // to do; everyone else proves an account is theirs with a code.
        const start = !account || account.role === 'owner' ? 'openMemberPick()' : 'startMemberLink()';
        return `${rows}<button type="button" class="agent-btn agent-btn-ghost" onclick="${start}"${member.disabled ? ' disabled' : ''}>${escapeHtml(t('members_im_link'))}</button>`;
    }
    return `${rows}<div class="member-link">
        <div class="member-link-code"><code>${escapeHtml(memberLink.command)}</code>
            <button type="button" class="dev-icon-btn" onclick="copyMemberLink(this)" data-tooltip="${escapeHtml(t('members_im_copy'))}" data-tip-float><i class="far fa-copy"></i></button>
        </div>
        <div class="agent-field-hint">${escapeHtml(t('members_im_send'))}</div>
        <button type="button" class="agent-btn agent-btn-text member-link-cancel" onclick="cancelMemberLink()">${escapeHtml(t('cancel'))}</button>
    </div>`;
}

function _renderMemberIm() {
    const box = document.getElementById('member-im');
    const member = findMember(selectedMemberId);
    if (box && member) box.innerHTML = _memberImHTML(member);
}

function _stopMemberLink() {
    clearTimeout(_memberLinkTimer);
    clearTimeout(_memberPickTimer);
    memberLink = null;
    memberPick = null;
}

function _memberPickRowsHTML() {
    if (!memberPick.rows) return '';
    if (!memberPick.rows.length) return `<div class="member-pick-empty">${escapeHtml(t('members_pick_empty'))}</div>`;
    return memberPick.rows.map((c, i) => `
        <button type="button" class="member-pick-row" onclick="pickMemberContact(${i})"${c.member ? ' disabled' : ''}>
            ${contactAvatarHTML(c, 28)}
            <span class="member-pick-name">${escapeHtml(c.name || c.id)}</span>
            <span class="member-pick-note">${escapeHtml(c.member
                ? t('members_pick_taken').replace('{name}', c.member.name)
                : [c.channel_label, boardRelTime(c.last_seen)].filter(Boolean).join(' · '))}</span>
        </button>`).join('');
}

function openMemberPick() {
    memberPick = { query: '', rows: null };
    _renderMemberIm();
    document.getElementById('member-pick-query')?.focus();
    _loadMemberPick();
}

function searchMemberPick(query) {
    memberPick.query = query;
    clearTimeout(_memberPickTimer);
    _memberPickTimer = setTimeout(_loadMemberPick, 250);
}

function _loadMemberPick() {
    const pick = memberPick, query = pick.query;
    _membersFetch(`/contacts?query=${encodeURIComponent(query)}`).then(data => {
        if (memberPick !== pick || pick.query !== query) return;
        pick.rows = data.contacts;
        const list = document.getElementById('member-pick-list');
        if (list) list.innerHTML = _memberPickRowsHTML();
    }).catch(err => _memberStatus(err.message, true));
}

function pickMemberContact(index) {
    const { instance_id, id } = memberPick.rows[index];
    _membersFetch(`/${selectedMemberId}/identities`, 'POST', { instance_id, id }).then(data => {
        _stopMemberLink();
        _memberTakeIdentities(data.member);
    }).catch(err => _memberStatus(err.message, true));
}

/** Only the accounts are redrawn: what was typed in the other fields stays. */
function _memberTakeIdentities(member) {
    const mine = Object.assign(findMember(member.id), { identities: member.identities, avatar: member.avatar });
    renderTeam();
    if (member.id !== selectedMemberId) return;
    _renderMemberHead(mine);
    _renderMemberIm();
}

function cancelMemberLink() {
    _stopMemberLink();
    _renderMemberIm();
}

function startMemberLink() {
    const id = selectedMemberId;
    _membersFetch(`/${id}/link`, 'POST', {}).then(data => {
        if (selectedMemberId !== id) return;
        _stopMemberLink();
        memberLink = { command: data.command, until: Date.now() + data.expires_in * 1000 };
        _renderMemberIm();
        _pollMemberLink(id, (findMember(id).identities || []).map(i => i.id).join());
    }).catch(err => _memberStatus(err.message, true));
}

/** Wait for the code to arrive in a chat. */
function _pollMemberLink(id, before) {
    _memberLinkTimer = setTimeout(() => {
        if (!memberLink || selectedMemberId !== id) return;
        if (Date.now() > memberLink.until || currentView !== 'agents') return cancelMemberLink();
        _membersFetch(`/${id}/link`).then(data => {
            if (!memberLink || selectedMemberId !== id) return;
            if ((data.member.identities || []).map(i => i.id).join() === before) return _pollMemberLink(id, before);
            _stopMemberLink();
            _memberTakeIdentities(data.member);
            _wsToast(t('members_im_linked'));
        }).catch(() => _pollMemberLink(id, before));
    }, 2500);
}

function copyMemberLink(btn) {
    copyToClipboard(memberLink.command).then(() => {
        const icon = btn.querySelector('i');
        icon.className = 'fas fa-check';
        setTimeout(() => { icon.className = 'far fa-copy'; }, 1200);
    }).catch(() => {});
}

function unlinkMemberIm(identityId) {
    _membersFetch(`/${selectedMemberId}/identities/${identityId}`, 'DELETE')
        .then(data => _memberTakeIdentities(data.member))
        .catch(err => _memberStatus(err.message, true));
}

// ---------------------------------------------------------------------------
// Variables of their own
// ---------------------------------------------------------------------------

function _memberEnvHTML(member) {
    const rows = member.env.map(v => `
        <div class="member-im-row">
            <span class="truncate font-mono">${escapeHtml(v.name)}</span>
            <code class="member-env-value">${escapeHtml(v.value)}</code>
            <button type="button" class="dev-icon-btn" onclick="deleteMemberEnv('${v.name}')" data-tooltip="${escapeHtml(t('members_delete'))}" data-tip-float><i class="fas fa-xmark"></i></button>
        </div>`).join('');
    if (!memberEnvOpen) {
        return `${rows}<button type="button" class="agent-btn agent-btn-ghost" onclick="openMemberEnv()">${escapeHtml(t('members_env_add'))}</button>`;
    }
    return `${rows}<div class="member-env-form">
        <input id="member-env-name" class="agent-input font-mono" placeholder="${escapeHtml(t('members_env_name'))}" autocomplete="off" spellcheck="false">
        <input id="member-env-value" type="password" class="agent-input" placeholder="${escapeHtml(t('members_env_value'))}" autocomplete="new-password"
            onkeydown="if (event.key === 'Enter') saveMemberEnv()">
        <div class="member-pick-foot">
            <button type="button" class="agent-btn agent-btn-text" onclick="closeMemberEnv()">${escapeHtml(t('cancel'))}</button>
            <button type="button" class="agent-btn agent-btn-ghost" onclick="saveMemberEnv()">${escapeHtml(t('members_env_save'))}</button>
        </div>
    </div>`;
}

function _renderMemberEnv() {
    const box = document.getElementById('member-env');
    const member = findMember(selectedMemberId);
    if (box && member) box.innerHTML = _memberEnvHTML(member);
}

function openMemberEnv() {
    memberEnvOpen = true;
    _renderMemberEnv();
    document.getElementById('member-env-name').focus();
}

function closeMemberEnv() {
    memberEnvOpen = false;
    _renderMemberEnv();
}

function _changeMemberEnv(path, method, body) {
    const id = selectedMemberId;
    return _membersFetch(`/${id}/env${path}`, method, body).then(data => {
        Object.assign(findMember(id), { env: data.member.env });
        if (selectedMemberId !== id) return;
        memberEnvOpen = false;
        _memberStatus('');
        _renderMemberEnv();
    }).catch(err => _memberStatus(err.message, true));
}

function saveMemberEnv() {
    const value = id => document.getElementById(id).value.trim();
    const body = { name: value('member-env-name'), value: value('member-env-value') };
    if (!body.name || !body.value) return _memberStatus(t('members_fill_all'), true);
    _changeMemberEnv('', 'POST', body);
}

function deleteMemberEnv(name) {
    showConfirmDialog({
        title: t('members_env_delete_title').replace('{name}', name),
        message: t('members_env_delete_message'),
        okText: t('members_delete'),
        onConfirm: () => _changeMemberEnv(`/${name}`, 'DELETE'),
    });
}

// ---------------------------------------------------------------------------
// Adding someone
// ---------------------------------------------------------------------------

/** `contact` is someone who has talked to a bot: the new account is linked to them. */
function openMemberCreateForm(contact) {
    _memberCreateFrom = contact || null;
    const form = document.getElementById('member-create-form');
    // Without an access password whoever opens the console is the owner, so
    // the first member needs one to be set; it is asked for right here.
    document.getElementById('member-create-body').innerHTML = [
        contact ? `<div class="agent-field"><div class="member-im-row">${contactAvatarHTML(contact, 22)}
            <span class="truncate">${escapeHtml(_contactSourceLabel(contact.channel_type))} · ${escapeHtml(contact.name || contact.id)}</span></div></div>` : '',
        _memberInput('member-new-name', t('members_name'), contact ? contact.name : '', 'maxlength="40" autocomplete="off"'),
        _memberInput('member-new-username', t('members_username'), '', 'autocomplete="off" spellcheck="false"'),
        _memberInput('member-new-password', t('members_password_initial'), '', 'type="password" autocomplete="new-password"'),
        membersPasswordSet ? '' : `<div class="agent-field">
            ${fieldLabelWithTip(t('members_own_password'), t('members_own_password_tip'))}
            <input id="member-own-password" type="password" class="agent-input" autocomplete="new-password">
        </div>`,
    ].join('');
    document.getElementById('member-create-status').textContent = '';
    form.classList.remove('hidden');
    document.getElementById(contact && contact.name ? 'member-new-username' : 'member-new-name').focus();
}

function closeMemberCreateForm() {
    document.getElementById('member-create-form')?.classList.add('hidden');
}

async function createMember() {
    const status = document.getElementById('member-create-status');
    const button = document.getElementById('member-create-ok');
    const value = id => document.getElementById(id)?.value || '';
    const body = {
        name: value('member-new-name').trim(),
        username: value('member-new-username').trim(),
        password: value('member-new-password'),
    };
    if (_memberCreateFrom) body.contact = { instance_id: _memberCreateFrom.instance_id, id: _memberCreateFrom.id };
    status.textContent = '';
    if (!body.name || !body.username || !body.password || (!membersPasswordSet && !value('member-own-password'))) {
        status.textContent = t('members_fill_all');
        return;
    }
    button.disabled = true;
    try {
        if (!membersPasswordSet) {
            const saved = await fetch('/config', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ updates: { web_password: value('member-own-password') } }),
            }).then(r => r.json());
            if (saved.status !== 'success') throw new Error(saved.message || t('members_failed'));
            membersPasswordSet = true;
        }
        const data = await _membersFetch('', 'POST', body);
        closeMemberCreateForm();
        await loadMembers();
        accountRefresh();
        if (currentView === 'channels') {
            _wsToast(t('members_saved'));
            fetchContacts();
        } else {
            openMemberDetail(data.member.id);
        }
    } catch (err) {
        status.textContent = err.message;
    } finally {
        button.disabled = false;
    }
}

document.addEventListener('click', e => {
    if (e.target.id === 'member-create-form') closeMemberCreateForm();
});
