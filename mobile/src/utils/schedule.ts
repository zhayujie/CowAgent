import {tr, trf, type MessageKey} from '../i18n';
import {pad} from './format';

const dayName = (d: number) => trf('task_rule_weekday', {d: tr(`task_weekday_${d % 7}` as MessageKey)});

/**
 * A cron expression in words when it has a common shape (every day, given weekdays,
 * a weekday range, a day of the month, at fixed hours); '' otherwise. The console's
 * describeCron, so both read a schedule the same way.
 */
export function describeCron(expr: string | undefined): string {
  const f = String(expr || '')
    .trim()
    .split(/\s+/);
  if (f.length !== 5) {
    return '';
  }
  const [min, hour, dom, mon, dow] = f;
  if (!/^\d{1,2}$/.test(min) || !/^\d{1,2}(,\d{1,2})*$/.test(hour) || mon !== '*') {
    return '';
  }
  const m = Number(min);
  const hours = hour.split(',').map(Number);
  if (m > 59 || hours.some(h => h > 23)) {
    return '';
  }
  const sep = tr('task_rule_sep');
  const time = hours.map(h => `${pad(h)}:${pad(m)}`).join(sep);
  if (dom === '*' && dow === '*') {
    return trf('task_rule_daily', {time});
  }
  if (dom === '*' && /^[0-7](,[0-7])*$/.test(dow)) {
    // Monday first; cron counts Sunday as 0 or 7.
    const days = [...new Set(dow.split(',').map(d => Number(d) % 7))].sort((a, b) => ((a + 6) % 7) - ((b + 6) % 7));
    return trf('task_rule_weekly', {days: days.map(dayName).join(sep), time});
  }
  const range = /^([0-7])-([0-7])$/.exec(dow);
  if (dom === '*' && range && Number(range[1]) < Number(range[2])) {
    if (range[1] === '1' && range[2] === '5') {
      return trf('task_rule_weekdays', {time});
    }
    return trf('task_rule_range', {from: dayName(Number(range[1])), to: dayName(Number(range[2])), time});
  }
  if (/^\d{1,2}$/.test(dom) && Number(dom) >= 1 && Number(dom) <= 31 && dow === '*') {
    return trf('task_rule_monthly', {day: String(Number(dom)), time});
  }
  return '';
}
