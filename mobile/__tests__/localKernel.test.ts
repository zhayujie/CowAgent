import {NativeModules} from 'react-native';

jest.mock('@react-native-async-storage/async-storage', () =>
  require('@react-native-async-storage/async-storage/jest/async-storage-mock'),
);

it('starts the kernel again when it stopped on the way up, wherever it comes up next', async () => {
  jest.useFakeTimers();
  const start = jest
    .fn()
    .mockResolvedValueOnce({port: 4000, password: 'pw'})
    .mockResolvedValue({port: 4001, password: 'pw'});
  NativeModules.CowKernel = {start};
  globalThis.fetch = jest.fn(async (url: string) => {
    if (url.startsWith('http://127.0.0.1:4000')) {
      throw new TypeError('Network request failed');
    }
    return {ok: true} as Response;
  }) as unknown as typeof fetch;
  const {startLocalKernel} = require('../src/kernel/localKernel') as typeof import('../src/kernel/localKernel');

  const started = startLocalKernel();
  await jest.advanceTimersByTimeAsync(11_000);

  await expect(started).resolves.toEqual({baseUrl: 'http://127.0.0.1:4001', password: 'pw'});
  expect(start).toHaveBeenCalledTimes(2);
  jest.useRealTimers();
});
