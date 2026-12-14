import {faCamera} from '@fortawesome/free-solid-svg-icons';
import React, {useState} from 'react';
import {Image, Pressable, Text, TextInput, View} from 'react-native';
import {setAgentPersona} from '../api/cowApi';
import {tr, type MessageKey} from '../i18n';
import type {PickedFile} from '../media/types';
import {useAgentStore} from '../store/agentStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {pickAgentAvatar} from '../utils/agentAvatar';
import {AgentAvatar} from './AgentAvatar';
import {Icon} from './Icon';

const DEFAULT_NAME = 'CowAgent';
const AVATAR_SIZE = 64;
const STYLES: MessageKey[] = [
  'chat_persona_style_pro',
  'chat_persona_style_fun',
  'chat_persona_style_warm',
  'chat_persona_style_brief',
];

/**
 * An avatar and name for the assistant, what it should call you and its tone.
 * All optional; saving it untouched leaves this to the first chat.
 */
export function usePersonaForm(agentId?: string) {
  const agent = useAgentStore(s => (agentId ? s.agents.find(a => a.id === agentId) : undefined));
  const originalName = agent?.name?.trim() || DEFAULT_NAME;
  const [name, setName] = useState(originalName);
  const [userName, setUserName] = useState('');
  const [personality, setPersonality] = useState('');
  const [avatar, setAvatar] = useState<PickedFile | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  const reset = () => {
    setName(originalName);
    setUserName('');
    setPersonality('');
    setAvatar(null);
    setError('');
  };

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

  /** True once saved, or when there was nothing to save; false if saving failed. */
  const save = async (): Promise<boolean> => {
    const trimmed = name.trim();
    const fields = {name: trimmed || originalName, user_name: userName.trim(), personality: personality.trim()};
    if (!agentId || ((!trimmed || trimmed === originalName) && !fields.user_name && !fields.personality && !avatar)) {
      return true;
    }
    setSaving(true);
    setError('');
    try {
      await setAgentPersona(agentId, fields);
      if (avatar) {
        await useAgentStore.getState().setAvatar(agentId, avatar);
      }
      return true;
    } catch {
      setError(tr('chat_persona_failed'));
      return false;
    } finally {
      setSaving(false);
    }
  };

  return {
    agent,
    name,
    setName,
    userName,
    setUserName,
    personality,
    setPersonality,
    avatar,
    pickAvatar,
    saving,
    error,
    reset,
    save,
  };
}

export type PersonaForm = ReturnType<typeof usePersonaForm>;

export function PersonaFields({form}: {form: PersonaForm}) {
  const t = useTheme();
  const styles = useStyles();
  const selected = form.personality.trim();
  return (
    <>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={tr('chat_persona_avatar')}
        disabled={form.saving}
        onPress={form.pickAvatar}
        style={styles.avatar}>
        {form.avatar ? (
          <Image source={{uri: form.avatar.uri}} style={styles.avatarImage} />
        ) : (
          <AgentAvatar agent={form.agent} isDefault size={AVATAR_SIZE} />
        )}
        <View style={styles.avatarBadge}>
          <Icon icon={faCamera} size={11} color={t.onAccent} />
        </View>
      </Pressable>
      <Text style={styles.label}>{tr('chat_persona_name')}</Text>
      <TextInput
        style={styles.input}
        value={form.name}
        onChangeText={form.setName}
        placeholder={DEFAULT_NAME}
        placeholderTextColor={t.t4}
        selectionColor={t.accent}
        maxLength={40}
      />
      <Text style={styles.label}>{tr('chat_persona_user')}</Text>
      <TextInput
        style={styles.input}
        value={form.userName}
        onChangeText={form.setUserName}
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
              onPress={() => form.setPersonality(on ? '' : label)}
              style={[styles.chip, on && styles.chipOn]}>
              <Text style={[styles.chipText, on && styles.chipTextOn]}>{label}</Text>
            </Pressable>
          );
        })}
      </View>
      <TextInput
        style={styles.input}
        value={form.personality}
        onChangeText={form.setPersonality}
        placeholder={tr('chat_persona_style_placeholder')}
        placeholderTextColor={t.t4}
        selectionColor={t.accent}
        maxLength={120}
      />
      {!!form.error && <Text style={styles.error}>{form.error}</Text>}
    </>
  );
}

const useStyles = makeStyles(t => ({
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
}));
