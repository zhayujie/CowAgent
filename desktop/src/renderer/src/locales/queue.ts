// Strings for the composer's waiting list, merged into the main dictionaries by i18n.ts.
const strings: { zh: Record<string, string>; en: Record<string, string> } = {
  zh: {
    queue_add: '加入等待列表，当前回复结束后发送',
    queue_waiting: '{count} 条消息等待发送，当前回复结束后依次发出',
    queue_paused: '已暂停发送，{count} 条消息等待中',
    queue_pause: '暂停',
    queue_resume: '继续发送',
    queue_clear: '清空',
    queue_edit: '编辑',
    queue_remove: '删除',
    queue_send_now: '立即发送（会停止当前回复）',
    queue_expand: '展开等待列表',
    queue_collapse: '收起等待列表',
    queue_attach_only: '（仅附件）',
    queue_full: '最多可等待 {count} 条消息',
    queue_edit_busy: '请先发送或清空输入框中的内容',
    queue_uploading: '附件仍在上传，请稍后再加入等待列表',
  },
  en: {
    queue_add: 'Add to waiting list; sent after the current reply',
    queue_waiting: '{count} waiting, sent one by one after the current reply',
    queue_paused: 'Paused, {count} waiting',
    queue_pause: 'Pause',
    queue_resume: 'Resume',
    queue_clear: 'Clear',
    queue_edit: 'Edit',
    queue_remove: 'Delete',
    queue_send_now: 'Send now (stops the current reply)',
    queue_expand: 'Expand waiting list',
    queue_collapse: 'Collapse waiting list',
    queue_attach_only: '(attachments only)',
    queue_full: 'Up to {count} messages can wait',
    queue_edit_busy: 'Send or clear the input box first',
    queue_uploading: 'Attachments are still uploading; try again in a moment',
  },
}

export default strings
