import {steerSession} from '../src/api/cowApi';
import {http} from '../src/api/http';

it('posts guidance to the selected agent and session and returns the inline outcome', async () => {
  const result = {steered: false, inline_reply: 'The active task is already finishing.'};
  const request = jest.spyOn(http, 'request').mockResolvedValue(result);

  await expect(steerSession('session-a', '/steer focus on tests', 'agent-b')).resolves.toEqual(result);

  expect(request).toHaveBeenCalledTimes(1);
  expect(request).toHaveBeenCalledWith('/message', {
    body: {
      session_id: 'session-a',
      agent_id: 'agent-b',
      message: '/steer focus on tests',
      steer: true,
      stream: false,
      lang: 'zh',
    },
  });
});
