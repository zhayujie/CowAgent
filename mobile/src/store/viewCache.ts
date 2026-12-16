import {http} from '../api/http';
import type {BoardTask} from '../protocol/resources';
import {onServerDataReset} from './reset';

/**
 * What a page showed last, per server, so opening it again shows that at once while
 * it reloads. Only in memory: a cold start loads afresh.
 */

const VIEWS_MAX = 40;
const CARDS_MAX = 500;

const views = new Map<string, unknown>();
/** Tasks as the lists last had them, for a task page to open with before its own load. */
const cards = new Map<string, BoardTask>();

const scoped = (key: string) => `${http.getBaseUrl()}\n${key}`;

function put<T>(map: Map<string, T>, key: string, value: T, max: number) {
  map.delete(key);
  map.set(key, value);
  if (map.size > max) {
    const oldest = map.keys().next().value;
    if (oldest !== undefined) {
      map.delete(oldest);
    }
  }
}

export function peekView<T>(key: string): T | undefined {
  return views.get(scoped(key)) as T | undefined;
}

export function keepView<T>(key: string, value: T) {
  put(views, scoped(key), value, VIEWS_MAX);
}

export function keepCards(tasks: BoardTask[]) {
  tasks.forEach(task => put(cards, scoped(String(task.id)), task, CARDS_MAX));
}

export function peekCard(taskId: number): BoardTask | undefined {
  return cards.get(scoped(String(taskId)));
}

onServerDataReset(() => {
  views.clear();
  cards.clear();
});
