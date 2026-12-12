import {useLangStore} from '../src/i18n';
import {describeCron, onceInputValue, scheduleUpdate} from '../src/utils/schedule';

describe('schedule edits', () => {
  const timezone = 'Asia/Shanghai';
  const cron = {type: 'cron', expression: '0 9 * * *', timezone};
  const once = {type: 'once', run_at: '2035-08-01T09:01:33+08:00', timezone};

  it('omits unchanged schedules and keeps the original seconds and offset on the server', () => {
    expect(scheduleUpdate(cron, {type: 'cron', expression: cron.expression})).toBeUndefined();
    expect(scheduleUpdate(once, {type: 'once', run_at: onceInputValue(once.run_at)})).toBeUndefined();
    const interval = {type: 'interval', seconds: 600};
    expect(scheduleUpdate(interval, {...interval})).toBeUndefined();
  });

  it('keeps the timezone on a cron edit without carrying old fields into a different type', () => {
    const edited = {type: 'cron', expression: '15 9 * * *'};
    expect(scheduleUpdate(cron, edited)).toEqual({...edited, timezone});
    const interval = {type: 'interval', seconds: 900};
    expect(scheduleUpdate(cron, interval)).toEqual(interval);
  });

  it('edits an instant in device time and sends it with an explicit offset', () => {
    const value = onceInputValue(once.run_at);
    expect(new Date(value).toISOString()).toBe('2035-08-01T01:01:00.000Z');
    const run_at = '2035-08-02T14:30';
    expect(scheduleUpdate(once, {type: 'once', run_at})).toEqual({...once, run_at: new Date(run_at).toISOString()});
  });

  it('preserves naive server wall times', () => {
    const original = {type: 'once', run_at: '2035-08-01 10:15:45'};
    expect(onceInputValue(original.run_at)).toBe('2035-08-01T10:15');
    const edited = {type: 'once', run_at: '2035-08-02T10:15'};
    expect(scheduleUpdate(original, edited)).toEqual(edited);
  });
});

describe('cron in words', () => {
  afterEach(() => useLangStore.getState().setLang('zh'));

  it('reads the common shapes', () => {
    useLangStore.getState().setLang('zh');
    expect(describeCron('30 14 * * 1-5')).toBe('工作日（周一至周五）14:30');
    expect(describeCron('0 9 * * *')).toBe('每天 09:00');
    expect(describeCron('0 9,18 * * *')).toBe('每天 09:00、18:00');
    expect(describeCron('0 10 * * 0,3')).toBe('每周三、周日 10:00');
    expect(describeCron('0 8 * * 2-4')).toBe('每周二至周四 08:00');
    expect(describeCron('15 7 1 * *')).toBe('每月 1 日 07:15');
  });

  it('says nothing for other shapes', () => {
    expect(describeCron('*/5 * * * *')).toBe('');
    expect(describeCron('0 9 * 1 *')).toBe('');
    expect(describeCron('')).toBe('');
  });

  it('follows the language', () => {
    useLangStore.getState().setLang('en');
    expect(describeCron('30 14 * * 1-5')).toBe('Weekdays (Mon–Fri) at 14:30');
    expect(describeCron('0 10 * * 0,3')).toBe('Every Wed, Sun at 10:00');
  });
});
