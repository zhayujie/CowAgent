import {faCamera} from '@fortawesome/free-solid-svg-icons';
import React, {useEffect, useState} from 'react';
import {ActivityIndicator, Image, Pressable, Text, TextInput, View} from 'react-native';
import {setAgentPersona} from '../api/cowApi';
import {tr, type MessageKey} from '../i18n';
import type {PickedFile} from '../media/types';
import {useAgentStore} from '../store/agentStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {pickAgentAvatar} from '../utils/agentAvatar';
import {AgentAvatar} from './AgentAvatar';
import {Icon} from './Icon';
import {Sheet} from './Sheet';

const DEFAULT_NAME = 'CowAgent';
const AVATAR_SIZE = 64;
const STYLES: MessageKey[] = [
  'chat_persona_style_pro',
  'chat_persona_style_fun',
  'chat_persona_style_warm',
  'chat_persona_style_brief',
];

/**
 * Right after the first model is set up: an avatar and name for the assistant,
 * what it should call you and its tone. All optional; closing it, or saving it
 * untouched, leaves this to the first chat.
 */
export function PersonaSheet({
  visible,
  agentId,
  onClose,
  onSaved,
}: {
  visible: boolean;
  agentId?: string;
  onClose: () => void;
  onSaved: () => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  const agent = useAgentStore(s => (agentId ? s.agents.find(a => a.id === agentId) : undefined));
  const originalName = agent?.name?.trim() || DEFAULT_NAME;
  const [name, setName] = useState(originalName);
  const [userName, setUserName] = useState('');
  const [personality, setPersonality] = useState('');
  const [avatar, setAvatar] = useState<PickedFile | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (visible) {
      setName(originalName);
      setUserName('');
      setPersonality('');
      setAvatar(null);
      setError('');
    }
    // Reset only as the sheet opens, not when the roster reloads under it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [visible]);

  const pickAvatar = async () => {
    try {
      const file = await pickAgentAvatar();
      if (file) {
        setAvatar(file);
        setError('');
      }
    } catch (e) {
      setError(e instanceof Error ? e.message : tr('chat_persona_failed'));
    }
  };

  const save = async () => {
    const trimmed = name.trim();
    const fields = {name: trimmed || originalName, user_name: userName.trim(), personality: personality.trim()};
    if (!agentId || ((!trimmed || trimmed === originalName) && !fields.user_name && !fields.personality && !avatar)) {
      onClose();
      return;
    }
    setSaving(true);
    setError('');
    try {
      await setAgentPersona(agentId, fields);
      if (avatar) {
        await useAgentStore.getState().setAvatar(agentId, avatar);
      }
      onSaved();
    } catch {
      setError(tr('chat_persona_failed'));
    } finally {
      setSaving(false);
    }
  };

  const selected = personality.trim();
  return (
    <Sheet visible={visible} onClose={onClose} title={tr('chat_persona_title')}>
      <View style={styles.body}>
        <Text style={styles.lead}>{tr('chat_persona_desc')}</Text>
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={tr('chat_persona_avatar')}
          disabled={saving}
          onPress={pickAvatar}
          style={styles.avatar}>
          {avatar ? (
            <Image source={{uri: avatar.uri}} style={styles.avatarImage} />
          ) : (
            <AgentAvatar agent={agent} isDefault size={AVATAR_SIZE} />
          )}
          <View style={styles.avatarBadge}>
            <Icon icon={faCamera} size={11} color={t.onAccent} />
          </View>
        </Pressable>
        <Text style={styles.label}>{tr('chat_persona_name')}</Text>
        <TextInput
          style={styles.input}
          value={name}
          onChangeText={setName}
          placeholder={DEFAULT_NAME}
          placeholderTextColor={t.t4}
          selectionColor={t.accent}
          maxLength={40}
        />
        <Text style={styles.label}>{tr('chat_persona_user')}</Text>
        <TextInput
          style={styles.input}
          value={userName}
          onChangeText={setUserName}
          placeholder={tr('chat_persona_user_placeholder')}
          placeholderTextColor={t.t4}
          selectionColor={t.accent}
          maxLength={40}
        />
        <Text style={styles.label}>{tr('chat_persona_style')}</Text>
        <View style={styles.chips}>
          {STYLES.map(key => {
            const label = tr(key);
            const on = selected === label;
            return (
              <Pressable
                key={key}
                accessibilityRole="radio"
                accessibilityState={{selected: on}}
                onPress={() => setPersonality(on ? '' : label)}
                style={[styles.chip, on && styles.chipOn]}>
                <Text style={[styles.chipText, on && styles.chipTextOn]}>{label}</Text>
              </Pressable>
            );
          })}
        </View>
        <TextInput
          style={styles.input}
          value={personality}
          onChangeText={setPersonality}
          placeholder={tr('chat_persona_style_placeholder')}
          placeholderTextColor={t.t4}
          selectionColor={t.accent}
          maxLength={120}
        />
        {!!error && <Text style={styles.error}>{error}</Text>}
        <View style={styles.actions}>
          <Pressable accessibilityRole="button" disabled={saving} onPress={onClose} style={styles.skip}>
            <Text style={styles.skipText}>{tr('chat_persona_skip')}</Text>
          </Pressable>
          <Pressable
            accessibilityRole="button"
            disabled={saving}
            onPress={save}
            style={({pressed}) => [styles.save, pressed && styles.pressed]}>
            {saving ? (
              <ActivityIndicator color={t.onAccent} />
            ) : (
              <Text style={styles.saveText}>{tr('chat_persona_save')}</Text>
            )}
          </Pressable>
        </View>
      </View>
    </Sheet>
  );
}

const useStyles = makeStyles(t => ({
  body: {paddingHorizontal: 20, paddingBottom: 8},
  lead: {fontSize: 13, lineHeight: 19, color: t.t3, marginBottom: 16},
  avatar: {alignSelf: 'center', marginBottom: 18},
  avatarImage: {width: AVATAR_SIZE, height: AVATAR_SIZE, borderRadius: Math.round(AVATAR_SIZE * 0.3)},
  avatarBadge: {
    position: 'absolute',
    right: -4,
    bottom: -4,
    width: 24,
    height: 24,
    borderRadius: 12,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.green,
    borderWidth: 2,
    borderColor: t.bg1,
  },
  label: {fontSize: 12, color: t.t3, marginBottom: 8, letterSpacing: 0.2},
  input: {
    height: 44,
    marginBottom: 14,
    paddingHorizontal: 14,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: t.line2,
    backgroundColor: t.bg2,
    color: t.t1,
    fontSize: 15,
  },
  chips: {flexDirection: 'row', flexWrap: 'wrap', gap: 8, marginBottom: 10},
  chip: {paddingHorizontal: 12, paddingVertical: 7, borderRadius: 999, borderWidth: 1, borderColor: t.line2},
  chipOn: {borderColor: t.accentLine, backgroundColor: t.accentSoft},
  chipText: {fontSize: 14, color: t.t2},
  chipTextOn: {color: t.accent, fontWeight: '600'},
  error: {fontSize: 13, color: t.danger, marginBottom: 12},
  actions: {flexDirection: 'row', gap: 10},
  skip: {flex: 1, height: 46, borderRadius: radius.md, alignItems: 'center', justifyContent: 'center', backgroundColor: t.bg2},
  skipText: {fontSize: 15, fontWeight: '600', color: t.t2},
  save: {flex: 2, height: 46, borderRadius: radius.md, alignItems: 'center', justifyContent: 'center', backgroundColor: t.green},
  saveText: {fontSize: 15, fontWeight: '600', color: t.onAccent},
  pressed: {opacity: 0.7},
}));
