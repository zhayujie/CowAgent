import {ApiError} from '../api/http';
import {tr, trf} from '../i18n';

/** A connection or request error in words, in the current language. Kept store-free so pure utils can use it. */
export function describeConnectError(e: unknown): string {
  if (e instanceof ApiError) {
    switch (e.kind) {
      case 'timeout':
        return tr('login_err_timeout');
      case 'network':
        return tr('login_err_network');
      case 'unauthorized':
        return tr('login_err_unauthorized');
      case 'invalid_response':
        return tr('login_err_not_cow');
      case 'server':
        return e.message;
      default:
        return trf('login_err_server_status', {status: e.status ?? tr('common_unknown')});
    }
  }
  return e instanceof Error ? e.message : String(e);
}
