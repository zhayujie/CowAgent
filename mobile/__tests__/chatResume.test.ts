import AsyncStorage from '@react-native-async-storage/async-storage';

let onAppState: (state: string) => void = () => undefined;

/** A reload is an app restart: what the app stored stays. */
function load(): typeof import('../src/store/chatResume') {
  jest.resetModules();
  jest.doMock('@react-native-async-storage/async-storage', () => AsyncStorage);
  const RN = require('react-native');
  RN.AppState.addEventListener = jest.fn((_type: string, listener: (state: string) => void) => {
    onAppState = listener;
    return {remove: () => undefined};
  });
  return require('../src/store/chatResume');
}

const chat = {serverId: 'local', sessionId: 's1', isNew: false, draft: 'half a thought'};

async function leaveWith(open: typeof chat) {
  load().trackOpenChat(open);
  onAppState('background');
  await new Promise(resolve => setTimeout(resolve, 0));
}

beforeEach(async () => {
  await AsyncStorage.clear();
  jest.useRealTimers();
});

it('reopens the chat left open, draft and all', async () => {
  await leaveWith(chat);
  const resume = load();
  await resume.loadChatResume();
  expect(resume.chatToResume('local')).toMatchObject(chat);
  expect(resume.chatToResume('other')).toBeNull();
});

it('reopens the chat after a long while', async () => {
  await leaveWith(chat);
  const later = Date.now() + 24 * 60 * 60 * 1000;
  jest.spyOn(Date, 'now').mockReturnValue(later);
  const resume = load();
  await resume.loadChatResume();
  expect(resume.chatToResume('local')).toMatchObject(chat);
  jest.restoreAllMocks();
});

it('reopens the chat it was on even when it never went to the background', async () => {
  load().trackOpenChat({...chat, draft: ''});
  await new Promise(resolve => setTimeout(resolve, 0));
  const resume = load();
  await resume.loadChatResume();
  expect(resume.chatToResume('local')).toMatchObject({sessionId: 's1'});
});

it('offers the chat only until a chat screen has opened', async () => {
  await leaveWith(chat);
  const resume = load();
  await resume.loadChatResume();
  resume.trackOpenChat({...chat, sessionId: 's2', draft: ''});
  expect(resume.chatToResume('local')).toBeNull();
});

it('comes back to the chat each server was left on', async () => {
  const resume = load();
  const remote = {serverId: 'remote', sessionId: 'r1', isNew: false, draft: 'next question'};
  resume.trackOpenChat(remote);
  expect(resume.chatToResume('local')).toBeNull();
  resume.trackOpenChat(chat);
  expect(resume.chatToResume('remote')).toMatchObject(remote);

  resume.trackOpenChat(remote);
  expect(resume.chatToResume('remote')).toBeNull();
  expect(resume.chatToResume('local')).toMatchObject(chat);
});

it('still knows the chat another server was left on after a restart', async () => {
  const resume = load();
  resume.trackOpenChat({...chat, serverId: 'remote', sessionId: 'r1'});
  resume.trackOpenChat(chat);
  await new Promise(resolve => setTimeout(resolve, 0));
  const restarted = load();
  await restarted.loadChatResume();
  expect(restarted.chatToResume('local')).toMatchObject({sessionId: 's1'});
  expect(restarted.chatToResume('remote')).toMatchObject({sessionId: 'r1'});
});
