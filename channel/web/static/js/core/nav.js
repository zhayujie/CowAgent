/* Sidebar routing: navigateTo plus the per-view lazy loading hook.
   Split out of console.js. These are classic scripts sharing one global
   scope; see channel/web/README.md before changing the load order. */

// =====================================================================
// Sidebar & Navigation
// =====================================================================
// `nav` names the sidebar entry to light when the view has none of its own.
const VIEW_META = {
    chat:     { group: 'nav_chat',    page: 'menu_chat' },
    artifacts:{ group: 'nav_chat',    page: 'menu_artifacts', nav: 'chat' },
    agents:   { group: 'nav_manage',  page: 'menu_agents' },
    config:   { group: 'nav_manage',  page: 'menu_config' },
    skills:   { group: 'nav_manage',  page: 'menu_skills' },
    memory:   { group: 'nav_manage',  page: 'menu_memory' },
    knowledge:{ group: 'nav_manage',  page: 'menu_knowledge' },
    channels: { group: 'nav_manage',  page: 'menu_channels' },
    tasks:    { group: 'nav_chat',    page: 'menu_tasks_all' },
    // One background task, opened from the board.
    task:     { group: 'nav_chat',    page: 'task_page_crumb', nav: 'tasks' },
    logs:     { group: 'nav_monitor', page: 'menu_logs' },
    // An artifact or link the user put in the menu; menu.js names it in the breadcrumb.
    custom:   { group: 'nav_chat',    page: 'menu_chat' },
};

let currentView = 'chat';

// The view switch itself. Callers want navigateTo() below, which wraps this
// with the unsaved-edit guard and the per-view lazy loading.
function _switchToView(viewId) {
    if (!VIEW_META[viewId]) return;
    document.querySelectorAll('.view').forEach(v => v.classList.remove('active'));
    const target = document.getElementById('view-' + viewId);
    if (target) target.classList.add('active');
    let meta = VIEW_META[viewId];
    if (viewId === 'config' && !accountIsAdmin()) meta = { ...meta, page: 'account_devices' };
    const artifactsBtn = document.getElementById('artifacts-toggle-btn');
    if (artifactsBtn) {
        artifactsBtn.classList.toggle('hidden', viewId !== 'chat' && viewId !== 'artifacts');
        artifactsBtn.classList.toggle('is-active', viewId === 'artifacts');
    }
    document.getElementById('breadcrumb-group').textContent = t(meta.group);
    document.getElementById('breadcrumb-group').dataset.i18n = meta.group;
    document.getElementById('breadcrumb-page').textContent = t(meta.page);
    document.getElementById('breadcrumb-page').dataset.i18n = meta.page;
    const breadcrumb = document.getElementById('header-breadcrumb');
    if (breadcrumb) breadcrumb.style.display = viewId === 'chat' ? 'none' : '';
    const leavingAgents = currentView === 'agents' && viewId !== 'agents';
    currentView = viewId;
    menuSyncActive();
    if (viewId === 'chat' && typeof clearViewingUnread === 'function') clearViewingUnread();
    // The Agent detail is a fixed drawer, so it would otherwise hang over
    // whatever view you navigate to. It only belongs to the Agent Team page.
    if (viewId !== 'agents') { closeAgentDetail(); closeMemberDetail(); }
    if (viewId === 'agents') {
        // The team page is a wide two-pane workbench; the history panel on top
        // of it would leave the detail cramped. Tuck it away on entry and put it
        // back the way it was when the user leaves (only if they hadn't already
        // toggled it themselves in the meantime).
        _sessionPanelWasOpen = sessionPanelOpen;
        if (sessionPanelOpen) closeSessionPanel(true);
        loadAgentCatalog();
        loadMembers();
    } else if (leavingAgents && _sessionPanelWasOpen) {
        _sessionPanelWasOpen = false;
        openSessionPanel();
    }
    
    // Clear status messages when navigating away
    document.querySelectorAll('[id$="-status"]').forEach(el => {
        el.classList.add('opacity-0');
    });
    
    if (window.innerWidth < 1024) closeSidebar();
}

function toggleSidebar() {
    const sidebar = document.getElementById('sidebar');
    const overlay = document.getElementById('sidebar-overlay');
    const isOpen = !sidebar.classList.contains('-translate-x-full');
    if (isOpen) {
        closeSidebar();
    } else {
        sidebar.classList.remove('-translate-x-full');
        overlay.classList.remove('hidden');
    }
}

function closeSidebar() {
    document.getElementById('sidebar').classList.add('-translate-x-full');
    document.getElementById('sidebar-overlay').classList.add('hidden');
}

// Group open/closed state and the collapsed rail are remembered per browser.
// The first paint already honours both: the <head> script sets
// html.sidebar-collapsed and sidebar.html closes the stored groups inline.
const SIDEBAR_COLLAPSED_KEY = 'cow_sidebar_collapsed';
const SIDEBAR_GROUPS_KEY = 'cow_sidebar_groups';

function _saveSidebarGroups() {
    // Merged into what is stored: a group the menu does not draw right now
    // keeps the state it had.
    let state = {};
    try { state = JSON.parse(localStorage.getItem(SIDEBAR_GROUPS_KEY) || '{}'); } catch (_) { /* start over */ }
    document.querySelectorAll('#sidebar .menu-group[data-group]').forEach(g => {
        state[g.dataset.group] = g.classList.contains('open');
    });
    try { localStorage.setItem(SIDEBAR_GROUPS_KEY, JSON.stringify(state)); } catch (_) { /* private mode */ }
}

// Delegated: menu.js redraws the entries whenever the menu changes.
document.getElementById('sidebar-nav').addEventListener('click', e => {
    const header = e.target.closest('.menu-group-head');
    if (header) {
        header.parentElement.classList.toggle('open');
        _saveSidebarGroups();
        return;
    }
    const item = e.target.closest('.sidebar-item');
    if (!item) return;
    if (item.dataset.menuId) menuOpenItem(item.dataset.menuId);
    else navigateTo(item.dataset.view);
});

function isSidebarCollapsed() {
    return document.documentElement.classList.contains('sidebar-collapsed');
}

// The rail hides every label, so each entry carries its name as a hover tip
// instead. Re-run on language switch (applyI18n) and on every toggle.
function syncSidebarTips() {
    const collapsed = isSidebarCollapsed();
    document.querySelectorAll('#sidebar .sidebar-item').forEach(item => {
        const label = item.querySelector(':scope > span');
        if (collapsed && label) {
            item.setAttribute('data-tooltip', label.textContent.trim());
            item.setAttribute('data-tooltip-pos', 'right');
            item.setAttribute('data-tip-float', '');
        } else {
            item.removeAttribute('data-tooltip');
            item.removeAttribute('data-tooltip-pos');
            item.removeAttribute('data-tip-float');
        }
    });
    if (typeof renderInstanceSwitcher === 'function') renderInstanceSwitcher();
    const toggle = document.getElementById('sidebar-collapse-btn');
    if (toggle) {
        toggle.setAttribute('data-tooltip', t(collapsed ? 'sidebar_expand' : 'sidebar_collapse'));
        toggle.setAttribute('data-tooltip-pos', collapsed ? 'right' : 'top');
        toggle.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
    }
}

function toggleSidebarCollapsed() {
    const collapsed = !isSidebarCollapsed();
    document.documentElement.classList.toggle('sidebar-collapsed', collapsed);
    try { localStorage.setItem(SIDEBAR_COLLAPSED_KEY, collapsed ? '1' : '0'); } catch (_) { /* private mode */ }
    if (typeof closeUpdateMenu === 'function') closeUpdateMenu();
    syncSidebarTips();
}

syncSidebarTips();

// The logo goes home, same as the sidebar items do: through navigateTo, so the
// address bar, the unsaved-edit guard and the mobile drawer all behave as they
// do for any other destination. It is not a .sidebar-item because it must not
// pick up the active highlight the chat entry already carries.
const sidebarHome = document.getElementById('sidebar-home');
if (sidebarHome) {
    sidebarHome.addEventListener('click', () => navigateTo('chat'));
    // role="button" without this is a lie to anyone not using a mouse.
    sidebarHome.addEventListener('keydown', e => {
        if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            navigateTo('chat');
        }
    });
}

window.addEventListener('resize', () => {
    if (window.innerWidth >= 1024) {
        document.getElementById('sidebar').classList.remove('-translate-x-full');
        document.getElementById('sidebar-overlay').classList.add('hidden');
    } else {
        if (!document.getElementById('sidebar').classList.contains('-translate-x-full')) {
            closeSidebar();
        }
    }
});

// =====================================================================
// View Navigation
// =====================================================================
// Everything routes through here: the sidebar, the breadcrumb and the
// navigateTo() calls in generated onclick handlers.
// `tab` is optional and comes from the address bar; a caller that does not
// name one gets the view's usual landing tab. Returns false when the guard
// below refused to leave the current view, which is what lets the router put
// the address bar back after a Back it could not honour.
function navigateTo(viewId, tab) {
    if (!accountMayOpen(viewId)) { viewId = 'chat'; tab = ''; }
    if (viewId === 'config' && !accountIsAdmin()) tab = 'devices';
    // An open document editor is about to be replaced by another view, which
    // would drop the edit with nothing on screen to say so.
    if (!docGuardUnsaved(() => navigateTo(viewId, tab))) return false;
    if (!mdEditorGuard(() => navigateTo(viewId, tab))) return false;

    // Stop log stream when leaving logs view
    if (currentView === 'logs' && viewId !== 'logs') stopLogStream();
    if (currentView === 'task' && viewId !== 'task' && typeof leaveTaskPage === 'function') leaveTaskPage();

    _switchToView(viewId);
    // The address bar follows the view, so a reload lands back here.
    routeEnterView(viewId, tab);

    // Lazy-load view data
    if (viewId === 'config') { loadConfigView(); switchConfigTab(tab || 'basic'); }
    else if (viewId === 'skills') { resetSkillViewer(); loadSkillsView(); switchSkillsTab(tab || 'skills'); }
    else if (viewId === 'memory') {
        memoryEditor.forget();
        document.getElementById('memory-panel-viewer').classList.add('hidden');
        document.getElementById('memory-panel-list').classList.remove('hidden');
        // Keep the last viewed Agent across refreshes, but drop it if that
        // Agent has since been deleted so we don't point at a ghost.
        if (memoryAgentId && agentCatalog.length && !agentCatalog.some(a => a.id === memoryAgentId)) {
            memoryAgentId = '';
            localStorage.removeItem('cow_memory_agent');
        }
        if (!memoryAgentId) memoryAgentId = activeAgentId || defaultAgentId;
        renderMemoryAgentSelect();
        switchMemoryTab(tab || 'files');
    }
    // loadKnowledgeView lands on the docs tab itself, so unlike the views
    // above there is no default to pass -- only a route-named tab to override
    // it with.
    else if (viewId === 'knowledge') { loadKnowledgeView(); if (tab) switchKnowledgeTab(tab); }
    else if (viewId === 'channels') { loadChannelsView(); setChannelsTab(tab || 'channels'); }
    else if (viewId === 'tasks') {
        // The tab picked last; failing that, the board while background tasks are on.
        switchTasksTab(tab || rememberedTasksTab() || routeDefaultTab('tasks'));
        loadTasksView();
    }
    else if (viewId === 'logs') startLogStream();
    else if (viewId === 'chat') refreshModelSetup();
    else if (viewId === 'artifacts') loadArtifactsView();
    else if (viewId === 'custom') menuShowPage(tab);
    else if (viewId === 'task') showTaskPage(parseInt(tab, 10));
    return true;
}

