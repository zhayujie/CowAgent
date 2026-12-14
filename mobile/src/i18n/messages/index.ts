import access from './access';
import assets from './assets';
import board from './board';
import chat from './chat';
import common from './common';
import connect from './connect';
import devices from './devices';
import engine from './engine';
import files from './files';
import knowledge from './knowledge';
import phone from './phone';
import settings from './settings';
import skills from './skills';
import tasks from './tasks';

/** One module per area, each with its own key prefix; __tests__/i18n.test.ts rejects keys defined twice. */
export const MESSAGE_MODULES = {
  access,
  assets,
  board,
  chat,
  common,
  connect,
  devices,
  engine,
  files,
  knowledge,
  phone,
  settings,
  skills,
  tasks,
};

export const zh = {
  ...common.zh,
  ...access.zh,
  ...connect.zh,
  ...chat.zh,
  ...devices.zh,
  ...engine.zh,
  ...files.zh,
  ...knowledge.zh,
  ...phone.zh,
  ...settings.zh,
  ...skills.zh,
  ...tasks.zh,
  ...board.zh,
  ...assets.zh,
};

export type MessageKey = keyof typeof zh;

export const en: Record<MessageKey, string> = {
  ...common.en,
  ...access.en,
  ...connect.en,
  ...chat.en,
  ...devices.en,
  ...engine.en,
  ...files.en,
  ...knowledge.en,
  ...phone.en,
  ...settings.en,
  ...skills.en,
  ...tasks.en,
  ...board.en,
  ...assets.en,
};
