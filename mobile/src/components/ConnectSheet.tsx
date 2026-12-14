import React, {useEffect, useState} from 'react';
import {Text, TextInput, View} from 'react-native';
import {addressCandidates, parsePairLink, type PairTarget} from '../api/pairing';
import {tr} from '../i18n';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {ActionButton, MONO} from './settings';
import {Sheet} from './Sheet';

/** What the typed address and code lead to: a pasted pairing link stands alone, an address needs its code. */
export function connectTarget(address: string, code: string): PairTarget | null {
  const link = parsePairLink(address);
  if (link) {
    return link;
  }
  return address.trim() && code.trim() ? {code: code.trim(), urls: addressCandidates(address)} : null;
}

/** The address and pairing code another CowAgent shows, as typed instead of scanned. */
export function ConnectFields({
  address,
  code,
  onAddress,
  onCode,
  editable = true,
  onSubmit,
}: {
  address: string;
  code: string;
  onAddress: (v: string) => void;
  onCode: (v: string) => void;
  editable?: boolean;
  onSubmit?: () => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  const link = !!parsePairLink(address);
  return (
    <View>
      <Text style={styles.label}>{tr('connect_address')}</Text>
      <TextInput
        value={address}
        onChangeText={onAddress}
        placeholder={tr('connect_address_placeholder')}
        placeholderTextColor={t.t4}
        selectionColor={t.accent}
        cursorColor={t.accent}
        editable={editable}
        autoCapitalize="none"
        autoCorrect={false}
        keyboardType="url"
        returnKeyType={link ? 'go' : 'next'}
        onSubmitEditing={link ? onSubmit : undefined}
        style={styles.field}
      />
      {!link && (
        <>
          <Text style={styles.label}>{tr('connect_code')}</Text>
          <TextInput
            value={code}
            onChangeText={onCode}
            placeholder={tr('connect_code_placeholder')}
            placeholderTextColor={t.t4}
            selectionColor={t.accent}
            cursorColor={t.accent}
            editable={editable}
            autoCapitalize="characters"
            autoCorrect={false}
            maxLength={12}
            returnKeyType="go"
            onSubmitEditing={onSubmit}
            style={[styles.field, styles.code]}
          />
        </>
      )}
    </View>
  );
}

/** Connect to another CowAgent by address, without leaving the page it was opened from. */
export function ConnectSheet({
  visible,
  busy,
  error,
  onSubmit,
  onClose,
}: {
  visible: boolean;
  busy: boolean;
  error?: string | null;
  onSubmit: (target: PairTarget) => void;
  onClose: () => void;
}) {
  const styles = useStyles();
  const [address, setAddress] = useState('');
  const [code, setCode] = useState('');
  const target = connectTarget(address, code);

  useEffect(() => {
    if (visible) {
      setAddress('');
      setCode('');
    }
  }, [visible]);

  const submit = () => {
    if (target && !busy) {
      onSubmit(target);
    }
  };

  return (
    <Sheet visible={visible} onClose={busy ? () => undefined : onClose} title={tr('connect_manual_title')}>
      <View style={styles.body}>
        <Text style={styles.lead}>{tr('connect_manual_lead')}</Text>
        <ConnectFields
          address={address}
          code={code}
          onAddress={setAddress}
          onCode={setCode}
          editable={!busy}
          onSubmit={submit}
        />
        {!!error && <Text style={styles.error}>{error}</Text>}
        <ActionButton
          label={tr('connect_submit')}
          tone="primary"
          loading={busy}
          disabled={!target}
          onPress={submit}
          style={styles.submit}
        />
      </View>
    </Sheet>
  );
}

const useStyles = makeStyles(t => ({
  body: {paddingHorizontal: 12, paddingBottom: 8},
  lead: {fontSize: 13, lineHeight: 19, color: t.t3},
  label: {fontSize: 12, fontWeight: '500', color: t.t2, marginTop: 14, marginBottom: 6},
  field: {
    minHeight: 44,
    paddingHorizontal: 13,
    paddingVertical: 10,
    borderRadius: radius.sm,
    backgroundColor: t.bg2,
    borderWidth: 1,
    borderColor: t.line1,
    fontSize: 15,
    color: t.t1,
  },
  code: {fontFamily: MONO, letterSpacing: 2},
  error: {fontSize: 12, lineHeight: 18, color: t.danger, marginTop: 10},
  submit: {marginTop: 16},
}));
