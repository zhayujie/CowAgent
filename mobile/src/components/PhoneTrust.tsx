import {faShieldHalved} from '@fortawesome/free-solid-svg-icons';
import React, {useEffect, useState} from 'react';
import {Pressable, Text, View} from 'react-native';
import {tr, type MessageKey} from '../i18n';
import {LOCAL_SERVER_ID} from '../kernel/localKernel';
import {trustScope} from '../phone/handlers';
import {loadTrusted, setTrusted, trustsTool, untrustTool, usePhonePrompts} from '../phone/prompts';
import {useServerStore} from '../store/serverStore';
import {makeStyles, useTheme} from '../theme/theme';
import {Icon} from './Icon';

/** Under a phone tool's call the user said to always allow: the way back to being asked. */
export function PhoneTrust({tool, args}: {tool: string; args?: Record<string, unknown>}) {
  const local = useServerStore(s => s.activeId === LOCAL_SERVER_ID);
  const scope = local ? trustScope(tool, args) : null;
  const trusted = usePhonePrompts(s => !!scope && s.trusted.includes(scope));
  return scope ? <TrustRow trusted={trusted} note="phone_trusted_note" onRevoke={() => setTrusted(scope, false)} /> : null;
}

/** In the tool list: whether anything a phone tool does is always allowed, and the way back to being asked. */
export function PhoneToolTrust({tool}: {tool: string}) {
  const local = useServerStore(s => s.activeId === LOCAL_SERVER_ID);
  const trusted = usePhonePrompts(s => local && trustsTool(s.trusted, tool));
  useEffect(() => {
    loadTrusted();
  }, []);
  return <TrustRow trusted={trusted} note="phone_trusted_some" onRevoke={() => untrustTool(tool)} />;
}

function TrustRow({trusted, note, onRevoke}: {trusted: boolean; note: MessageKey; onRevoke: () => void}) {
  const t = useTheme();
  const styles = useStyles();
  const [revoked, setRevoked] = useState(false);
  if (!trusted && !revoked) {
    return null;
  }
  return (
    <View style={styles.row}>
      <Icon icon={faShieldHalved} size={11} color={t.t4} />
      <Text style={styles.note}>{tr(trusted ? note : 'phone_trusted_revoked')}</Text>
      {trusted && (
        <Pressable
          accessibilityRole="button"
          hitSlop={8}
          onPress={() => {
            onRevoke();
            setRevoked(true);
          }}>
          <Text style={styles.action}>{tr('phone_trusted_revoke')}</Text>
        </Pressable>
      )}
    </View>
  );
}

const useStyles = makeStyles(t => ({
  row: {flexDirection: 'row', alignItems: 'center', gap: 6, paddingVertical: 2},
  note: {fontSize: 12, color: t.t3},
  action: {fontSize: 12, fontWeight: '600', color: t.accent},
}));
