const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const script = fs.readFileSync(path.join(__dirname, '../channel/web/static/js/views/channels-feishu.js'), 'utf8');

test('the upstream QR flow reconnects the selected bot without modifying memory grants', async () => {
    const requests = [];
    let nextPoll;
    const status = {
        closest: () => ({ dataset: { active: '1', iid: 'feishu-existing' } }),
        querySelector: () => null,
    };
    const ctx = vm.createContext({
        document: { getElementById: () => status },
        t: key => key,
        setTimeout: callback => { nextPoll = callback; return 1; },
        clearTimeout() {},
        onChannelConnected() {},
        _wsToast(message) { throw new Error(message); },
        fetch: async (url, options) => {
            requests.push({ url, body: options ? JSON.parse(options.body) : null });
            const payload = url === '/api/channels'
                ? { status: 'success' }
                : options
                    ? { status: 'success', register_status: 'done', app_id: 'cli_new', app_secret: 'secret' }
                    : { status: 'success' };
            return { json: async () => payload };
        },
    });
    vm.runInContext(script, ctx);
    vm.runInContext('renderFeishuQr = () => {}; startFeishuRegister("status");', ctx);
    await new Promise(setImmediate);
    nextPoll();
    await new Promise(setImmediate);

    assert.deepEqual(requests, [
        { url: '/api/feishu/register', body: null },
        { url: '/api/feishu/register', body: { action: 'poll' } },
        { url: '/api/channels', body: {
            action: 'connect', channel: 'feishu', instance_id: 'feishu-existing',
            config: { feishu_app_id: 'cli_new', feishu_app_secret: 'secret' },
        } },
    ]);
});
