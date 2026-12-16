import {faCheck, faMagnifyingGlass} from '@fortawesome/free-solid-svg-icons';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useCallback, useEffect, useRef, useState} from 'react';
import {ActivityIndicator, FlatList, Pressable, ScrollView, Text, TextInput, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {
  confirmSkillInstall,
  discardSkillPreview,
  getHubSkills,
  installHubSkill,
  previewSkill,
} from '../api/cowApi';
import {AvoidKeyboard, useRevealFocused} from '../components/AvoidKeyboard';
import {Icon} from '../components/Icon';
import {ActionButton, MONO} from '../components/settings';
import {SkillInstallSheet} from '../components/SkillInstallSheet';
import {showToast, ToastHost} from '../components/Toast';
import {PageHeader, Segmented} from '../components/ui';
import {getLang, tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {HubSkill, SkillMarketSource, SkillPreview} from '../protocol/resources';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {skillErrorText} from './SkillsScreen';

type Props = StackScreenProps<RootStackParamList, 'SkillMarket'>;

const SEARCH_DEBOUNCE_MS = 300;

/** Install from a market, as in the web console's add dialog: the Skill Hub lists its skills, the others take a name or link. */
export function SkillMarketScreen({navigation}: Props) {
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const [source, setSource] = useState<SkillMarketSource>('hub');

  return (
    <View style={styles.root}>
      <PageHeader title={tr('skill_add_market')} onBack={navigation.goBack} />
      <Segmented
        value={source}
        onChange={setSource}
        options={[
          {key: 'hub', label: 'Cow Skill Hub'},
          {key: 'github', label: 'GitHub'},
          {key: 'clawhub', label: 'ClawHub'},
        ]}
      />
      {source === 'hub' ? <HubList /> : <ByName key={source} source={source} />}
      <ToastHost bottom={insets.bottom + 28} />
    </View>
  );
}

function HubList() {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const [query, setQuery] = useState('');
  const [items, setItems] = useState<HubSkill[]>([]);
  const [page, setPage] = useState(1);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const [installing, setInstalling] = useState<Set<string>>(new Set());
  const [errors, setErrors] = useState<Record<string, string>>({});
  const req = useRef(0);

  const load = useCallback(async (q: string, p: number) => {
    const id = ++req.current;
    setLoading(true);
    setFailed(false);
    try {
      const res = await getHubSkills(q, p, getLang());
      if (id !== req.current) {
        return;
      }
      setItems(prev => (p === 1 ? res.skills : [...prev, ...res.skills]));
      setHasMore(!!res.has_more);
      setPage(p);
    } catch {
      if (id === req.current) {
        setFailed(true);
      }
    } finally {
      if (id === req.current) {
        setLoading(false);
      }
    }
  }, []);

  useEffect(() => {
    const timer = setTimeout(() => load(query.trim(), 1), query ? SEARCH_DEBOUNCE_MS : 0);
    return () => clearTimeout(timer);
  }, [query, load]);

  const install = async (skill: HubSkill) => {
    if (skill.installed || installing.has(skill.name)) {
      return;
    }
    setInstalling(prev => new Set(prev).add(skill.name));
    setErrors(({[skill.name]: _, ...rest}) => rest);
    try {
      await installHubSkill(skill);
      setItems(prev => prev.map(s => (s.name === skill.name ? {...s, installed: true} : s)));
      showToast(trf('skill_installed_names', {names: skill.display_name || skill.name}));
    } catch (e) {
      setErrors(prev => ({...prev, [skill.name]: skillErrorText(e)}));
    } finally {
      setInstalling(prev => {
        const next = new Set(prev);
        next.delete(skill.name);
        return next;
      });
    }
  };

  const renderItem = ({item}: {item: HubSkill}) => {
    const busy = installing.has(item.name);
    const error = errors[item.name];
    return (
      <View style={styles.row}>
        <View style={styles.rowText}>
          <View style={styles.rowHead}>
            <Text style={styles.name} numberOfLines={1}>
              {item.display_name || item.name}
            </Text>
            {!!item.display_name && item.display_name !== item.name && (
              <Text style={styles.id} numberOfLines={1}>
                {item.name}
              </Text>
            )}
          </View>
          {!!item.description && (
            <Text style={styles.desc} numberOfLines={2}>
              {item.description}
            </Text>
          )}
          {!!error && <Text style={styles.rowError}>{error}</Text>}
        </View>
        {item.installed ? (
          <View style={styles.installed}>
            <Icon icon={faCheck} size={10} color={t.accent} />
            <Text style={styles.installedText}>{tr('skill_hub_installed')}</Text>
          </View>
        ) : (
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={`${tr('skill_hub_install')} ${item.display_name || item.name}`}
            disabled={busy}
            onPress={() => install(item)}
            style={({pressed}) => [styles.install, (pressed || busy) && styles.pressed]}>
            {busy && <ActivityIndicator size="small" color={t.accent} />}
            <Text style={styles.installText}>{busy ? tr('skill_hub_installing') : tr('skill_hub_install')}</Text>
          </Pressable>
        )}
      </View>
    );
  };

  const note = items.length ? null : loading ? tr('skill_hub_loading') : failed ? tr('skill_hub_error') : tr('skill_hub_empty');

  return (
    <FlatList
      data={items}
      keyExtractor={s => s.name}
      renderItem={renderItem}
      keyboardShouldPersistTaps="handled"
      contentContainerStyle={[styles.list, {paddingBottom: insets.bottom + 24}]}
      ListHeaderComponent={
        <View style={styles.search}>
          <Icon icon={faMagnifyingGlass} size={12} color={t.t3} />
          <TextInput
            value={query}
            onChangeText={setQuery}
            placeholder={tr('skill_hub_search')}
            placeholderTextColor={t.t4}
            selectionColor={t.accent}
            autoCapitalize="none"
            autoCorrect={false}
            returnKeyType="search"
            style={styles.searchInput}
          />
        </View>
      }
      ListEmptyComponent={note ? <Text style={styles.note}>{note}</Text> : null}
      ListFooterComponent={
        items.length && (hasMore || loading) ? (
          loading ? (
            <ActivityIndicator color={t.t3} style={styles.more} />
          ) : (
            <Pressable accessibilityRole="button" onPress={() => load(query.trim(), page + 1)} style={styles.more}>
              <Text style={styles.moreText}>{tr('skill_hub_more')}</Text>
            </Pressable>
          )
        ) : null
      }
    />
  );
}

/** GitHub and ClawHub: fetch by name or link, review what was found, then install. */
function ByName({source}: {source: Exclude<SkillMarketSource, 'hub'>}) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const reveal = useRevealFocused();
  const [value, setValue] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<SkillPreview | null>(null);
  const github = source === 'github';

  const fetchPreview = async () => {
    if (!value.trim() || busy) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      setPreview(await previewSkill(source, value.trim()));
    } catch (e) {
      setError(skillErrorText(e));
    } finally {
      setBusy(false);
    }
  };

  const install = async (names: string[]) => {
    if (!preview) {
      return;
    }
    let installed: string[];
    try {
      installed = (await confirmSkillInstall(preview.token, names)).installed ?? [];
    } catch (e) {
      throw new Error(skillErrorText(e));
    }
    setPreview(null);
    setValue('');
    showToast(
      installed.length ? trf('skill_installed_names', {names: installed.join(tr('skill_list_sep'))}) : tr('skill_installed'),
    );
  };

  const closePreview = () => {
    if (preview) {
      discardSkillPreview(preview.token);
    }
    setPreview(null);
  };

  return (
    <AvoidKeyboard style={styles.flex}>
      <ScrollView
        {...reveal}
        contentContainerStyle={[styles.body, {paddingBottom: insets.bottom + 24}]}
        keyboardShouldPersistTaps="handled">
        <Text style={styles.label}>{github ? tr('skill_value_github') : tr('skill_value_clawhub')}</Text>
        <TextInput
          value={value}
          onChangeText={v => {
            setValue(v);
            setError(null);
          }}
          placeholder={github ? 'https://github.com/owner/repo' : 'skill-name'}
          placeholderTextColor={t.t4}
          selectionColor={t.accent}
          autoCapitalize="none"
          autoCorrect={false}
          keyboardType={github ? 'url' : 'default'}
          returnKeyType="go"
          onSubmitEditing={fetchPreview}
          style={styles.field}
        />
        <Text style={styles.hint}>{github ? tr('skill_hint_github') : tr('skill_hint_clawhub')}</Text>
        {!!error && <Text style={styles.error}>{error}</Text>}
        <ActionButton
          label={tr('skill_fetch')}
          tone="primary"
          loading={busy}
          disabled={!value.trim()}
          onPress={fetchPreview}
          style={styles.submit}
        />
      </ScrollView>
      <SkillInstallSheet preview={preview} onInstall={install} onClose={closePreview} />
    </AvoidKeyboard>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.bg0},
  flex: {flex: 1},
  list: {paddingTop: 4, flexGrow: 1},
  search: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    height: 40,
    marginHorizontal: 14,
    marginTop: 6,
    marginBottom: 10,
    paddingHorizontal: 12,
    borderRadius: radius.sm,
    backgroundColor: t.bg2,
  },
  searchInput: {flex: 1, padding: 0, fontSize: 14, color: t.t1},
  row: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 12,
    marginHorizontal: 14,
    marginBottom: 8,
    paddingHorizontal: 14,
    paddingVertical: 12,
    borderRadius: radius.md,
    backgroundColor: t.bg1,
    borderWidth: 1,
    borderColor: t.line1,
  },
  rowText: {flex: 1, minWidth: 0},
  rowHead: {flexDirection: 'row', alignItems: 'baseline', gap: 6},
  name: {flexShrink: 1, fontSize: 15, fontWeight: '600', color: t.t1},
  id: {flexShrink: 1, fontFamily: MONO, fontSize: 11.5, color: t.t4},
  desc: {fontSize: 12.5, lineHeight: 18, color: t.t3, marginTop: 3},
  rowError: {fontSize: 12, lineHeight: 17, color: t.danger, marginTop: 4},
  install: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 6,
    paddingHorizontal: 14,
    height: 32,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: t.accentLine,
    backgroundColor: t.accentSoft,
  },
  installText: {fontSize: 13, fontWeight: '600', color: t.accent},
  installed: {flexDirection: 'row', alignItems: 'center', gap: 4},
  installedText: {fontSize: 12, color: t.t3},
  pressed: {opacity: 0.6},
  note: {fontSize: 13, color: t.t3, textAlign: 'center', paddingVertical: 32},
  more: {alignItems: 'center', paddingVertical: 14},
  moreText: {fontSize: 13, color: t.t3},
  body: {paddingHorizontal: 18, paddingTop: 8},
  label: {fontSize: 12, color: t.t3, marginTop: 10, marginBottom: 7},
  field: {
    minHeight: 46,
    paddingHorizontal: 14,
    paddingVertical: 12,
    borderRadius: radius.sm,
    backgroundColor: t.bg1,
    borderWidth: 1,
    borderColor: t.line1,
    fontFamily: MONO,
    fontSize: 13,
    color: t.t1,
  },
  hint: {fontSize: 12, lineHeight: 18, color: t.t4, marginTop: 6},
  error: {fontSize: 13, lineHeight: 20, color: t.danger, marginTop: 12},
  submit: {marginTop: 20},
}));
