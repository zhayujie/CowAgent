import {create} from 'zustand';
import {readJSON, writeJSON} from '../storage/kv';

export type TasksTab = 'board' | 'tasks';
export type ScheduleView = 'week' | 'list';

interface PersistedTaskView {
  tab?: TasksTab;
  view?: ScheduleView;
}

interface TaskViewState {
  /** The tab picked last; unset until one is picked. */
  tab?: TasksTab;
  view: ScheduleView;
  hydrate: () => Promise<void>;
  setTab: (tab: TasksTab) => void;
  setView: (view: ScheduleView) => void;
}

const KEY = 'tasks:view';

/** Which tab and schedule view the tasks page was left on, kept across launches. */
export const useTaskViewStore = create<TaskViewState>((set, get) => {
  const save = () => writeJSON(KEY, {tab: get().tab, view: get().view} satisfies PersistedTaskView).catch(() => undefined);
  return {
    view: 'week',
    hydrate: async () => {
      const saved = await readJSON<PersistedTaskView>(KEY, {});
      set({tab: saved.tab, view: saved.view ?? 'week'});
    },
    setTab: tab => {
      set({tab});
      save();
    },
    setView: view => {
      set({view});
      save();
    },
  };
});
