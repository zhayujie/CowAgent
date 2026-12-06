import {useLangStore} from '../src/i18n';
import {describeCron} from '../src/utils/schedule';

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
