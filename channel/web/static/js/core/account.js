/* Who is signed in to the console, and what of it they get to see. An instance
   with a single user never tells people apart: nothing here shows then.
   Hiding is a courtesy; the server is what refuses (channel/web/core/access.py).

   Loads before menu.js, which asks accountMayOpen() while it draws the sidebar
   at load time. Classic script sharing the global scope. */

const ACCOUNT_KEY = 'cow_account';
// The views open to someone who is not an admin. Of the settings they get the
// devices only, which is how a phone or a desktop client signs in as them.
const ACCOUNT_MEMBER_VIEWS = new Set(['chat', 'tasks', 'task', 'artifacts', 'agents', 'memory', 'knowledge', 'custom', 'config']);

// { id, name, username, role: owner | admin | member }. Starts as whoever was
// here last, so a member's page does not flash the admin's menu first.
let account = null;
let accountShared = false;  // whether anyone besides the owner has an account
try { account = JSON.parse(localStorage.getItem(ACCOUNT_KEY) || 'null'); } catch (_) { /* start over */ }

function accountIsAdmin() {
    return !account || account.role !== 'member';
}

function accountMayOpen(view) {
    return accountIsAdmin() || ACCOUNT_MEMBER_VIEWS.has(view);
}

function _accountPaintRole() {
    document.documentElement.classList.toggle('is-member', !accountIsAdmin());
}

/** Take the answer of /auth/check. Returns false when somebody else used this
    browser last: their open conversation and drafts are dropped and the page
    reloads. */
function accountApply(data) {
    const user = data && data.user;
    if (!user) return true;
    const last = account;
    account = user;
    accountShared = !!data.accounts;
    try { localStorage.setItem(ACCOUNT_KEY, JSON.stringify(user)); } catch (_) { /* private mode */ }
    if (last ? last.id !== user.id : user.role === 'member') {
        instanceClearScoped([ACCOUNT_KEY]);
        [_DRAFTS_KEY, _UNREAD_KEY].forEach(key => localStorage.removeItem(key));
        location.reload();
        return false;
    }
    _accountPaintRole();
    menuRenderSidebar();
    renderAccountButton();
    return true;
}

/** Ask again after the members changed, or one's own name did. */
function accountRefresh() {
    return fetch('/auth/check').then(r => r.json()).then(accountApply).catch(() => {});
}

// ---------------------------------------------------------------------------
// The account menu in the header
// ---------------------------------------------------------------------------

function accountRoleLabel(role) {
    return t(`members_role_${role}`);
}

/** With several people here the header shows who is signed in, and signing out
    moves into that menu. */
function renderAccountButton() {
    const wrap = document.getElementById('account-menu-wrap');
    if (!wrap) return;
    const shown = accountShared && !!account;
    wrap.classList.toggle('hidden', !shown);
    if (!shown) return;
    document.getElementById('logout-btn-header')?.classList.add('hidden');
    document.getElementById('account-btn').innerHTML = memberAvatarHTML(account, 28);
    document.getElementById('account-menu-name').textContent = account.name;
    document.getElementById('account-menu-role').textContent = `${account.username} · ${accountRoleLabel(account.role)}`;
}

function toggleAccountMenu(event) {
    event.stopPropagation();
    syncHeaderOverflow();
    document.getElementById('account-menu')?.classList.toggle('hidden');
}

// On phones the menu also carries the header actions; mirror their state.
function syncHeaderOverflow() {
    document.querySelectorAll('#account-menu [data-mirror]').forEach(link => {
        const source = document.getElementById(link.dataset.mirror);
        link.href = source.href;
        link.classList.toggle('hidden', source.classList.contains('hidden'));
    });
    document.querySelectorAll('.header-overflow-lang button').forEach(btn => {
        btn.classList.toggle('is-active', btn.dataset.lang === currentLang);
    });
    const timeline = document.getElementById('timeline-toggle-btn');
    document.getElementById('overflow-timeline').classList.toggle('hidden',
        timeline.classList.contains('hidden') || timeline.classList.contains('timeline-empty'));
}

function openTimelineFromMenu(event) {
    event.stopPropagation();
    closeAccountMenu();
    document.getElementById('timeline-toggle-btn').click();
}

function closeAccountMenu() {
    document.getElementById('account-menu')?.classList.add('hidden');
}

function openMyAccount() {
    closeAccountMenu();
    if (navigateTo('agents') === false) return;
    openMemberDetail(account.id);
}

function openMyDevices() {
    closeAccountMenu();
    navigateTo('config', 'devices');
}

document.addEventListener('click', e => {
    if (!e.target.closest('#account-menu-wrap')) closeAccountMenu();
});

_accountPaintRole();
