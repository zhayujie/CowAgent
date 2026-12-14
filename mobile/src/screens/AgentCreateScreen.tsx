import {faCamera, faFile} from '@fortawesome/free-solid-svg-icons';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useEffect, useRef, useState} from 'react';
import {ActivityIndicator, Image, Pressable, ScrollView, StyleSheet, Text, TextInput, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {createAgent, uploadAgentAvatar} from '../api/cowApi';
import {AgentAvatar} from '../components/AgentAvatar';
import {AvoidKeyboard, useRevealFocused} from '../components/AvoidKeyboard';
import {Icon} from '../components/Icon';
import {
  ActionButton,
  CardLabel,
  ChoiceSheet,
  ConfirmSheet,
  SettingCard,
  SettingRow,
} from '../components/settings';
import {showToast, ToastHost} from '../components/Toast';
import {PageHeader} from '../components/ui';
import {tr, trf} from '../i18n';
import type {PickedFile} from '../media/types';
import type {RootStackParamList} from '../navigation/types';
import {useAgentStore} from '../store/agentStore';
import {describeConnectError} from '../store/serverStore';
import {makeStyles, useTheme} from '../theme/theme';
import {pickAgentAvatar} from '../utils/agentAvatar';
import {newAgentId} from '../utils/agentId';

type Props = StackScreenProps<RootStackParamList, 'AgentCreate'>;

/** Agent ids are slugs, so a leading colon can never collide with one. */
const NO_CLONE = ':none';

export function AgentCreateScreen({navigation}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const reveal = useRevealFocused();
  const roster = useAgentStore(s => s.roster);
  const defaultId = useAgentStore(s => s.defaultId);
  const load = useAgentStore(s => s.load);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [cloneFrom, setCloneFrom] = useState('');
  const [clonePicker, setClonePicker] = useState(false);
  const [avatar, setAvatar] = useState<PickedFile | null>(null);
  const [picking, setPicking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [leaving, setLeaving] = useState<(() => void) | null>(null);
  // Only CowAgent-run Agents carry memory and skills worth cloning.
  const cloneable = roster.filter(a => !a.engine);
  const cloneSource = cloneable.find(a => a.id === cloneFrom);
  const dirty = !!(name.trim() || description.trim() || cloneFrom || avatar);
  const guard = useRef(dirty);
  guard.current = dirty && !busy;

  useEffect(
    () =>
      navigation.addListener('beforeRemove', e => {
        if (!guard.current) {
          return;
        }
        e.preventDefault();
        setLeaving(() => () => navigation.dispatch(e.data.action));
      }),
    [navigation],
  );

  const chooseAvatar = async () => {
    // Android copies and scales the photo after the picker closes, which takes a moment.
    setPicking(true);
    try {
      const file = await pickAgentAvatar();
      if (file) {
        setAvatar(file);
      }
    } catch (e) {
      showToast(e instanceof Error ? e.message : String(e));
    } finally {
      setPicking(false);
    }
  };

  const submit = async () => {
    const trimmed = name.trim();
    if (!trimmed) {
      setError(tr('agent_create_name_required'));
      return;
    }
    const id = newAgentId(
      trimmed,
      roster.map(a => a.id),
    );
    setBusy(true);
    setError(null);
    try {
      await createAgent({id, name: trimmed, description: description.trim(), cloneFrom});
    } catch (e) {
      setError(describeConnectError(e));
      setBusy(false);
      return;
    }
    guard.current = false;
    // The Agent exists by now; a failed avatar is reported but doesn't undo it.
    if (avatar) {
      try {
        await uploadAgentAvatar(id, avatar);
      } catch (e) {
        showToast(trf('agent_avatar_failed', {error: describeConnectError(e)}));
      }
    }
    await load().catch(() => undefined);
    showToast(tr('agent_created'));
    navigation.replace('AgentDetail', {agentId: id});
  };

  const edit = (onChange: (v: string) => void) => (v: string) => {
    onChange(v);
    setError(null);
  };

  return (
    <View style={styles.root}>
      <PageHeader title={tr('agent_create')} onBack={navigation.goBack} background={t.grouped} />
      <AvoidKeyboard style={styles.flex}>
        <ScrollView
          {...reveal}
          contentContainerStyle={[styles.body, {paddingBottom: insets.bottom + 32}]}
          keyboardShouldPersistTaps="handled">
          <SettingCard>
            <View style={styles.hero}>
              <Pressable
                accessibilityRole="button"
                accessibilityLabel={tr('agent_create_avatar')}
                accessibilityState={{busy: picking}}
                disabled={picking}
                onPress={chooseAvatar}
                style={({pressed}) => [styles.avatar, pressed && styles.pressed]}>
                {/* Android may not draw an image mounted while its clipping parent restyles,
                    so the frame stays fixed and the image rounds itself. */}
                {avatar ? (
                  <Image
                    key={avatar.uri}
                    source={{uri: avatar.uri}}
                    style={styles.avatarImage}
                    resizeMethod="resize"
                    fadeDuration={0}
                  />
                ) : (
                  <View style={styles.avatarEmpty}>
                    {!picking && <Icon icon={faCamera} size={18} color={t.t3} />}
                  </View>
                )}
                {picking && (
                  <View style={[styles.avatarCenter, !!avatar && styles.avatarBusy]}>
                    <ActivityIndicator size="small" color={avatar ? t.onAccent : t.t3} />
                  </View>
                )}
                {!!avatar && !picking && (
                  <View style={styles.avatarBadge}>
                    <Icon icon={faCamera} size={10} color={t.onAccent} />
                  </View>
                )}
              </Pressable>
              <TextInput
                value={name}
                onChangeText={edit(setName)}
                placeholder={tr('agent_name_placeholder')}
                placeholderTextColor={t.t4}
                selectionColor={t.accent}
                cursorColor={t.accent}
                autoCorrect={false}
                accessibilityLabel={tr('common_name')}
                style={styles.name}
              />
            </View>
            <TextInput
              value={description}
              onChangeText={edit(setDescription)}
              placeholder={tr('agent_duty_placeholder')}
              placeholderTextColor={t.t4}
              selectionColor={t.accent}
              cursorColor={t.accent}
              autoCorrect={false}
              multiline
              accessibilityLabel={tr('agent_duty')}
              style={styles.duty}
            />
          </SettingCard>

          {cloneable.length > 0 && (
            <>
              <CardLabel>{tr('agent_clone_from')}</CardLabel>
              <SettingCard>
                <SettingRow
                  icon={cloneSource ? undefined : faFile}
                  leading={
                    cloneSource && (
                      <AgentAvatar agent={cloneSource} isDefault={cloneSource.id === defaultId} size={30} />
                    )
                  }
                  title={cloneSource ? cloneSource.name || cloneSource.id : tr('agent_clone_none')}
                  detail={cloneSource ? cloneSource.description || undefined : tr('agent_clone_none_hint')}
                  onPress={() => setClonePicker(true)}
                  chevron
                  last
                />
              </SettingCard>
            </>
          )}

          {!!error && <Text style={styles.error}>{error}</Text>}
          <View style={styles.primary}>
            <ActionButton label={tr('agent_create_submit')} tone="primary" loading={busy} onPress={submit} />
          </View>
        </ScrollView>
      </AvoidKeyboard>
      <ChoiceSheet
        visible={clonePicker}
        title={tr('agent_clone_from')}
        options={[
          {key: NO_CLONE, label: tr('agent_clone_none'), desc: tr('agent_clone_none_hint'), icon: faFile},
          ...cloneable.map(a => ({
            key: a.id,
            label: a.name || a.id,
            desc: a.description || undefined,
            leading: <AgentAvatar agent={a} isDefault={a.id === defaultId} size={34} />,
          })),
        ]}
        selected={cloneFrom || NO_CLONE}
        onSelect={key => {
          setCloneFrom(key === NO_CLONE ? '' : key);
          setClonePicker(false);
        }}
        onClose={() => setClonePicker(false)}
      />
      <ConfirmSheet
        visible={!!leaving}
        title={tr('agent_create_discard_title')}
        message={tr('agent_create_discard_message')}
        confirmLabel={tr('skill_discard')}
        danger
        onConfirm={() => {
          const go = leaving;
          setLeaving(null);
          guard.current = false;
          go?.();
        }}
        onClose={() => setLeaving(null)}
      />
      <ToastHost bottom={insets.bottom + 28} />
    </View>
  );
}

// Same frame as the Agent page's avatar, so the new Agent looks the way it will once created.
const AVATAR_SIZE = 52;
const AVATAR_RADIUS = Math.round(AVATAR_SIZE * 0.3);

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.grouped},
  flex: {flex: 1},
  body: {paddingTop: 8},
  hero: {flexDirection: 'row', alignItems: 'center', gap: 14, paddingHorizontal: 14, paddingVertical: 14},
  pressed: {opacity: 0.7},
  avatar: {width: AVATAR_SIZE, height: AVATAR_SIZE},
  avatarEmpty: {
    width: AVATAR_SIZE,
    height: AVATAR_SIZE,
    borderRadius: AVATAR_RADIUS,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.isDark ? t.bg3 : t.bg2,
  },
  avatarImage: {width: AVATAR_SIZE, height: AVATAR_SIZE, borderRadius: AVATAR_RADIUS, backgroundColor: t.bg2},
  avatarCenter: {
    ...StyleSheet.absoluteFillObject,
    borderRadius: AVATAR_RADIUS,
    alignItems: 'center',
    justifyContent: 'center',
  },
  avatarBusy: {backgroundColor: 'rgba(0,0,0,0.45)'},
  avatarBadge: {
    position: 'absolute',
    right: -3,
    bottom: -3,
    width: 20,
    height: 20,
    borderRadius: 10,
    borderWidth: 2,
    borderColor: t.card,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.accent,
  },
  name: {
    flex: 1,
    minWidth: 0,
    paddingVertical: 6,
    fontSize: 17,
    fontWeight: '600',
    letterSpacing: -0.3,
    color: t.t1,
  },
  duty: {
    minHeight: 21 * 3 + 24,
    marginHorizontal: 14,
    paddingHorizontal: 0,
    paddingVertical: 12,
    borderTopWidth: 1,
    borderTopColor: t.line1,
    fontSize: 14,
    lineHeight: 21,
    color: t.t2,
    textAlignVertical: 'top',
  },
  error: {fontSize: 13, lineHeight: 20, color: t.danger, paddingHorizontal: 18, paddingTop: 16},
  primary: {paddingHorizontal: 16, paddingTop: 24},
}));
