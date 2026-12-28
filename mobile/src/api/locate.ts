import {HttpClient} from './http';
import type {Discovery} from './pairing';

/** A device on the same network answers well within this; most addresses tried have nobody at them. */
const ASK_TIMEOUT_MS = 1200;
const AT_ONCE = 32;

const LAN_V4 = /^(https?:\/\/)((?:10\.\d+|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d+)\.(\d+)((?::\d+)?)$/i;

/**
 * The other addresses a computer last seen at `baseUrl` may have been given by
 * the router: same network, scheme and port, the closest ones first. None for
 * anything but a plain address in a private network.
 */
export function neighbours(baseUrl: string): string[] {
  const m = LAN_V4.exec(baseUrl);
  if (!m) {
    return [];
  }
  const [, scheme, network, host, port] = m;
  const last = Number(host);
  return Array.from({length: 254}, (_, i) => i + 1)
    .filter(n => n !== last)
    .sort((a, b) => Math.abs(a - last) - Math.abs(b - last))
    .map(n => `${scheme}${network}.${n}${port}`);
}

async function isAt(baseUrl: string, instanceId: string): Promise<boolean> {
  const client = new HttpClient();
  client.setBaseUrl(baseUrl);
  try {
    const info = await client.request<Discovery>('/.well-known/cowagent', {
      anonymous: true,
      timeoutMs: ASK_TIMEOUT_MS,
    });
    return info?.type === 'instance' && info.id === instanceId;
  } catch {
    return false;
  }
}

/**
 * The first of `urls` where the device with this id answers. Only discovery is
 * asked, which any CowAgent that can be paired with answers; no credentials go out.
 */
export async function locate(urls: string[], instanceId: string, wanted: () => boolean): Promise<string | null> {
  let found: string | null = null;
  let next = 0;
  const worker = async () => {
    while (!found && next < urls.length && wanted()) {
      const url = urls[next++];
      if ((await isAt(url, instanceId)) && !found) {
        found = url;
      }
    }
  };
  await new Promise<void>(resolve => {
    let left = AT_ONCE;
    for (let i = 0; i < AT_ONCE; i++) {
      worker().then(() => {
        left -= 1;
        // Once found there is no need to sit out the addresses still being asked.
        if (found || !left) {
          resolve();
        }
      });
    }
  });
  return found;
}
