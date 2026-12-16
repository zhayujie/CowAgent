import {faCheck, faPlus, faXmark} from '@fortawesome/free-solid-svg-icons';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useEffect, useMemo, useRef, useState} from 'react';
import {Pressable, ScrollView, StyleSheet, Text, View} from 'react-native';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {createGuestShare, getGuestShare, getGuestShares, setGuestSharePassword, updateGuestShare} from '../api/cowApi';
import {InfoRow, InputRow, PickerSheet, Section, type PickerOption} from '../components/forms';
import {Icon} from '../components/Icon';
import {labelText} from '../components/ModelPicker';
import {ActionButton, FieldSheet, Toggle} from '../components/settings';
import {Sheet} from '../components/Sheet';
import {showToast, ToastHost} from '../components/Toast';
import {Chip, EmptyState, PageHeader} from '../components/ui';
import {WheelColumn, WheelGroup} from '../components/WheelPicker';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {GuestShare, GuestSharesOverview} from '../protocol/resources';
import {useConfigStore} from '../store/configStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {pad} from '../utils/format';
import {
  buildShareConfig,
  describeShareError,
  draftFromConfig,
  newShareDraft,
  SHARE_COLORS,
  SHARE_DEFAULT_COLOR,
  SHARE_LANGUAGES,
  SHARE_MAX_QUESTIONS,
  SHARE_PASSWORD_MIN,
  SHARE_TOOLS,
  toggleIn,
  TOOL_LABEL,
  validateDraft,
  type ShareDraft,
} from '../utils/guestShares';
import {AvoidKeyboard, useRevealFocused} from '../components/AvoidKeyboard';

type Props = StackScreenProps<RootStackParamList, 'GuestShareEdit'>;
type SheetKey =
  | 'name'
  | 'welcome'
  | 'model'
  | 'password'
  | 'quota'
  | 'expires'
  | 'color'
  | 'tools'
  | 'skills'
  | 'refs'
  | 'rules'
  | 'language'
  | 'footer'
  | null;

const PASSWORD_MASK = '••••••';

const referenceLabel = (r: {agent: string; category: string}) => {
  const kb = r.agent ? `${r.agent} · ${tr('share_ref_kb')}` : tr('share_ref_kb');
  return r.category ? `${kb} / ${r.category}` : kb;
};

export function GuestShareEditScreen({navigation, route}: Props) {
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const reveal = useRevealFocused();
  const {slug, focus} = route.params;
  const defaultModel = useConfigStore(s => s.config?.model ?? '');
  const [overview, setOverview] = useState<GuestSharesOverview | null>(null);
  const [share, setShare] = useState<GuestShare | null>(null);
  const [draft, setDraft] = useState<ShareDraft | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [sheet, setSheet] = useState<SheetKey>(null);
  const focusDone = useRef(false);

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const [list, detail] = await Promise.all([getGuestShares(), slug ? getGuestShare(slug) : Promise.resolve(null)]);
        if (!alive) {
          return;
        }
        setOverview(list);
        setShare(detail?.share ?? null);
        setDraft(detail ? draftFromConfig(detail.share, detail.share.raw_config ?? {}, detail.share.guest_md ?? '') : newShareDraft());
      } catch (e) {
        if (alive) {
          setLoadError(describeShareError(e));
        }
      }
    })();
    return () => {
      alive = false;
    };
  }, [slug]);

  // Opening with focus: 'password' (e.g. from a "set a password" prompt) jumps straight to the password sheet.
  useEffect(() => {
    if (!focusDone.current && draft && focus === 'password') {
      focusDone.current = true;
      setSheet('password');
    }
  }, [draft, focus]);

  const modelOptions = useMemo<PickerOption[]>(() => {
    const options: PickerOption[] = [{value: '', label: tr('share_default_model'), hint: defaultModel || undefined}];
    const seen = new Set<string>();
    for (const p of overview?.models ?? []) {
      for (const m of p.models ?? []) {
        seen.add(`${p.id}|${m}`);
        options.push({value: `${p.id}|${m}`, label: m, group: labelText(p.label, p.id)});
      }
    }
    if (draft?.model && !seen.has(draft.model)) {
      options.push({value: draft.model, label: draft.model.slice(draft.model.indexOf('|') + 1)});
    }
    return options;
  }, [overview, defaultModel, draft?.model]);

  const title = tr(slug ? 'share_edit_title' : 'share_new');
  if (!draft || !overview) {
    return (
      <View style={styles.root}>
        <PageHeader title={title} onBack={navigation.goBack} background={t.grouped} />
        <EmptyState loading={!loadError} title={tr('common_load_failed')} hint={loadError ?? undefined} />
      </View>
    );
  }

  const set = (patch: Partial<ShareDraft>) => setDraft({...draft, ...patch});
  const passwordSet = !!share?.password_set;
  const modelLabel = draft.model ? draft.model.slice(draft.model.indexOf('|') + 1) : tr('share_default_model');
  const languageLabel = SHARE_LANGUAGES.find(l => l.value === draft.language)?.label ?? SHARE_LANGUAGES[0].label;
  const passwordSummary = draft.password ? PASSWORD_MASK : passwordSet ? tr('share_password_isset') : tr('common_not_set');
  const skills = [
    ...overview.skills.filter(s => !s.needs_shell || draft.skills.includes(s.name)).map(s => s.name),
    ...draft.skills.filter(name => !overview.skills.some(s => s.name === name)),
  ];
  const references = [
    ...overview.references.map(r => ({path: r.path, label: referenceLabel(r)})),
    ...draft.references
      .filter(r => !overview.references.some(x => x.path === r.path))
      .map(r => ({path: r.path, label: r.path})),
  ];

  const toggleReference = (path: string) => {
    const has = draft.references.some(r => r.path === path);
    set({references: has ? draft.references.filter(r => r.path !== path) : [...draft.references, {path, note: ''}]});
  };

  const save = async () => {
    const problem = validateDraft(draft, passwordSet);
    if (problem) {
      showToast(problem);
      return;
    }
    setSaving(true);
    const config = buildShareConfig(draft, share?.raw_config);
    try {
      const saved = share
        ? (await updateGuestShare(share.slug, config, draft.rules)).share
        : (await createGuestShare(config, draft.rules)).share;
      // A retry after the password step fails must update this page, not create another.
      setShare(saved);
      if (draft.passwordRequired && draft.password) {
        await setGuestSharePassword(saved.slug, draft.password);
      }
      showToast(tr(slug ? 'common_saved' : 'share_created'));
      navigation.goBack();
    } catch (e) {
      showToast(describeShareError(e));
      setSaving(false);
    }
  };

  return (
    <View style={styles.root}>
      <PageHeader
        title={title}
        onBack={navigation.goBack}
        background={t.grouped}
      />
      <AvoidKeyboard style={styles.flex}>
        <ScrollView {...reveal} style={styles.flex} contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
          <Section groupStyle={styles.card} title={tr('share_section_basic')}>
            <InfoRow first title={tr('common_name')} value={draft.name || tr('common_not_set')} onPress={() => setSheet('name')} />
            <InfoRow title={tr('share_model')} value={modelLabel} mono={!!draft.model} onPress={() => setSheet('model')} />
            <InfoRow
              title={tr('share_welcome')}
              value={draft.welcome || tr('common_not_set')}
              onPress={() => setSheet('welcome')}
            />
          </Section>

          <Section groupStyle={styles.card}
            title={trf('share_questions_count', {n: draft.questions.length, max: SHARE_MAX_QUESTIONS})}>
            {draft.questions.map((q, i) => (
              <InputRow
                key={i}
                first={i === 0}
                value={q}
                onChangeText={v => set({questions: draft.questions.map((x, j) => (j === i ? v : x))})}
                placeholder={tr('share_question_ph')}
                right={
                  <Pressable
                    accessibilityRole="button"
                    accessibilityLabel={tr('share_remove_question')}
                    hitSlop={10}
                    onPress={() => set({questions: draft.questions.filter((_, j) => j !== i)})}
                    style={styles.remove}>
                    <Icon icon={faXmark} size={11} color={t.t3} />
                  </Pressable>
                }
              />
            ))}
            {draft.questions.length < SHARE_MAX_QUESTIONS && (
              <Pressable
                accessibilityRole="button"
                onPress={() => set({questions: [...draft.questions, '']})}
                style={({pressed}) => [styles.addRow, !!draft.questions.length && styles.divider, pressed && styles.pressed]}>
                <Icon icon={faPlus} size={12} color={t.t2} />
                <Text style={styles.addText}>{tr('share_add_question')}</Text>
              </Pressable>
            )}
          </Section>

          <Section groupStyle={styles.card} title={tr('share_section_access')}>
            <InfoRow
              first
              title={tr('share_password')}
              hint={draft.passwordRequired ? undefined : tr('share_password_off')}
              right={
                <Toggle
                  value={draft.passwordRequired}
                  onValueChange={passwordRequired => set({passwordRequired})}
                  label={tr('share_password')}
                />
              }
            />
            {draft.passwordRequired && (
              <InfoRow
                title={tr('share_password_edit')}
                value={passwordSummary}
                mono={!!draft.password}
                onPress={() => setSheet('password')}
              />
            )}
            <InfoRow
              title={tr('share_quota')}
              value={Number(draft.quota) > 0 ? draft.quota : tr('share_quota_none')}
              onPress={() => setSheet('quota')}
            />
            <InfoRow
              title={tr('share_expires')}
              value={draft.expires || tr('share_expires_forever')}
              mono={!!draft.expires}
              onPress={() => setSheet('expires')}
            />
          </Section>

          <Section groupStyle={styles.card} title={tr('share_section_content')}>
            <InfoRow
              first
              title={tr('share_color')}
              right={<View style={[styles.colorDot, {backgroundColor: draft.color || SHARE_DEFAULT_COLOR}]} />}
              onPress={() => setSheet('color')}
            />
            <InfoRow
              title={tr('share_tools')}
              value={draft.tools.length ? trf('share_selected_count', {n: draft.tools.length}) : tr('common_not_set')}
              onPress={() => setSheet('tools')}
            />
            <InfoRow
              title={tr('share_skills')}
              value={draft.skills.length ? trf('share_selected_count', {n: draft.skills.length}) : tr('common_not_set')}
              onPress={() => setSheet('skills')}
            />
            <InfoRow
              title={tr('share_refs')}
              value={draft.references.length ? trf('share_selected_count', {n: draft.references.length}) : tr('common_not_set')}
              onPress={() => setSheet('refs')}
            />
            <InfoRow
              title={tr('share_rules')}
              value={draft.rules.trim() || tr('common_not_set')}
              onPress={() => setSheet('rules')}
            />
            <InfoRow title={tr('share_language')} value={languageLabel} onPress={() => setSheet('language')} />
            <InfoRow
              title={tr('share_footer')}
              value={draft.footerText.trim() || tr('common_not_set')}
              onPress={() => setSheet('footer')}
            />
          </Section>
        </ScrollView>
        <View style={[styles.footer, {paddingBottom: insets.bottom + 10}]}>
          <ActionButton
            label={tr(slug ? 'common_save' : 'share_create')}
            tone="primary"
            loading={saving}
            onPress={save}
          />
        </View>
      </AvoidKeyboard>

      <FieldSheet
        visible={sheet === 'name'}
        title={tr('common_name')}
        initial={draft.name}
        placeholder={tr('share_name_ph')}
        allowEmpty={false}
        onSubmit={name => set({name})}
        onClose={() => setSheet(null)}
      />

      <FieldSheet
        visible={sheet === 'welcome'}
        title={tr('share_welcome')}
        initial={draft.welcome}
        placeholder={tr('share_welcome_ph')}
        multiline
        onSubmit={welcome => set({welcome})}
        onClose={() => setSheet(null)}
      />

      <PickerSheet
        visible={sheet === 'model'}
        title={tr('share_model')}
        options={modelOptions}
        selected={draft.model}
        onSelect={model => {
          setSheet(null);
          set({model});
        }}
        onClose={() => setSheet(null)}
      />

      <FieldSheet
        visible={sheet === 'password'}
        title={tr('share_password_edit')}
        initial={draft.password}
        placeholder={passwordSet ? tr('share_password_keep') : trf('share_password_new', {min: SHARE_PASSWORD_MIN})}
        secure
        mono
        onSubmit={password => set({password})}
        onClose={() => setSheet(null)}
      />

      <FieldSheet
        visible={sheet === 'quota'}
        title={tr('share_quota')}
        initial={draft.quota}
        placeholder={tr('share_quota_ph')}
        keyboardType="number-pad"
        onSubmit={quota => set({quota: quota.replace(/[^\d]/g, '')})}
        onClose={() => setSheet(null)}
      />

      <ExpiresSheet
        visible={sheet === 'expires'}
        value={draft.expires}
        onChange={expires => set({expires})}
        onClose={() => setSheet(null)}
      />

      <ColorSheet
        visible={sheet === 'color'}
        value={draft.color}
        info={tr('share_color_tip')}
        onChange={color => set({color})}
        onClose={() => setSheet(null)}
      />

      <ChipSheet
        visible={sheet === 'tools'}
        title={tr('share_tools')}
        info={tr('share_tools_tip')}
        options={SHARE_TOOLS.map(id => ({id, label: TOOL_LABEL[id] ?? id}))}
        selected={draft.tools}
        onToggle={id => set({tools: toggleIn(draft.tools, id)})}
        onClose={() => setSheet(null)}
      />

      <ChipSheet
        visible={sheet === 'skills'}
        title={tr('share_skills')}
        info={tr('share_skills_tip')}
        options={skills.map(name => ({id: name, label: name}))}
        selected={draft.skills}
        empty={tr('share_skills_empty')}
        onToggle={name => set({skills: toggleIn(draft.skills, name)})}
        onClose={() => setSheet(null)}
      />

      <ChipSheet
        visible={sheet === 'refs'}
        title={tr('share_refs')}
        info={tr('share_refs_tip')}
        options={references.map(r => ({id: r.path, label: r.label}))}
        selected={draft.references.map(r => r.path)}
        empty={tr('share_refs_empty')}
        onToggle={toggleReference}
        onClose={() => setSheet(null)}
      />

      <FieldSheet
        visible={sheet === 'rules'}
        title={tr('share_rules')}
        initial={draft.rules}
        placeholder={tr('share_rules_ph')}
        hint={tr('share_rules_tip')}
        multiline
        onSubmit={rules => set({rules})}
        onClose={() => setSheet(null)}
      />

      <PickerSheet
        visible={sheet === 'language'}
        title={tr('share_language')}
        options={SHARE_LANGUAGES.map(l => ({value: l.value, label: l.label}))}
        selected={draft.language}
        onSelect={language => {
          setSheet(null);
          set({language});
        }}
        onClose={() => setSheet(null)}
      />

      <FooterSheet
        visible={sheet === 'footer'}
        text={draft.footerText}
        url={draft.footerUrl}
        onChangeText={footerText => set({footerText})}
        onChangeUrl={footerUrl => set({footerUrl})}
        onClose={() => setSheet(null)}
      />

      <ToastHost bottom={insets.bottom + 76} />
    </View>
  );
}

/** The theme color, picked from swatches in a sheet; the row shows the current one as a dot. */
function ColorSheet({
  visible,
  value,
  info,
  onChange,
  onClose,
}: {
  visible: boolean;
  value: string;
  info?: string;
  onChange: (value: string) => void;
  onClose: () => void;
}) {
  const styles = useStyles();
  return (
    <Sheet visible={visible} onClose={onClose} title={tr('share_color')}>
      <View style={styles.sheetBody}>
        {!!info && <Text style={styles.sheetInfo}>{info}</Text>}
        <View style={styles.swatches}>
          {['', ...SHARE_COLORS].map(c => {
            const active = value === c;
            return (
              <Pressable
                key={c || 'default'}
                accessibilityRole="radio"
                accessibilityLabel={c || tr('share_color_default')}
                accessibilityState={{selected: active}}
                onPress={() => {
                  onChange(c);
                  onClose();
                }}
                style={[styles.swatch, {backgroundColor: c || SHARE_DEFAULT_COLOR}, active && styles.swatchActive]}>
                {active && <Icon icon={faCheck} size={12} color="#fff" />}
              </Pressable>
            );
          })}
        </View>
      </View>
    </Sheet>
  );
}

/** A multi-select of chips in a sheet; what's picked shows as a count on the row. */
function ChipSheet({
  visible,
  title,
  info,
  options,
  selected,
  empty,
  onToggle,
  onClose,
}: {
  visible: boolean;
  title: string;
  info?: string;
  options: {id: string; label: string}[];
  selected: string[];
  empty?: string;
  onToggle: (id: string) => void;
  onClose: () => void;
}) {
  const styles = useStyles();
  return (
    <Sheet visible={visible} onClose={onClose} title={title}>
      <View style={styles.sheetBody}>
        {!!info && <Text style={styles.sheetInfo}>{info}</Text>}
        {options.length ? (
          <View style={styles.chips}>
            {options.map(o => (
              <Chip key={o.id} label={o.label} active={selected.includes(o.id)} onPress={() => onToggle(o.id)} />
            ))}
          </View>
        ) : (
          <Text style={styles.empty}>{empty}</Text>
        )}
      </View>
    </Sheet>
  );
}

/** The page footer's text and link, edited together. */
function FooterSheet({
  visible,
  text,
  url,
  onChangeText,
  onChangeUrl,
  onClose,
}: {
  visible: boolean;
  text: string;
  url: string;
  onChangeText: (value: string) => void;
  onChangeUrl: (value: string) => void;
  onClose: () => void;
}) {
  const styles = useStyles();
  return (
    <Sheet visible={visible} onClose={onClose} title={tr('share_footer')}>
      <View style={styles.sheetBody}>
        <View style={styles.sheetField}>
          <InputRow
            first
            label={tr('share_footer_text')}
            value={text}
            onChangeText={onChangeText}
            placeholder={tr('share_footer_text_ph')}
          />
          <InputRow
            label={tr('share_footer_url')}
            value={url}
            onChangeText={onChangeUrl}
            placeholder={tr('share_footer_url_ph')}
            keyboardType="url"
            mono
          />
        </View>
        <ActionButton label={tr('common_done')} tone="primary" onPress={onClose} />
      </View>
    </Sheet>
  );
}

const EXPIRES_YEARS = 10;

/** Pick an expiry date by wheel, or clear it for no expiry. YYYY-MM-DD, matching the stored value. */
function ExpiresSheet({
  visible,
  value,
  onChange,
  onClose,
}: {
  visible: boolean;
  value: string;
  onChange: (value: string) => void;
  onClose: () => void;
}) {
  return (
    <Sheet visible={visible} onClose={onClose} title={tr('share_expires')}>
      <ExpiresWheels
        value={value}
        onDone={v => {
          onChange(v);
          onClose();
        }}
        onCancel={onClose}
      />
    </Sheet>
  );
}

/** Mounted fresh on every open, so the wheels always start from the saved value. */
function ExpiresWheels({value, onDone, onCancel}: {value: string; onDone: (value: string) => void; onCancel: () => void}) {
  const styles = useStyles();
  const thisYear = useMemo(() => new Date().getFullYear(), []);
  const years = useMemo(() => Array.from({length: EXPIRES_YEARS + 1}, (_, i) => thisYear + i), [thisYear]);
  const months = useMemo(() => Array.from({length: 12}, (_, i) => i + 1), []);

  const parsed = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value.trim());
  const start = parsed ? new Date(+parsed[1], +parsed[2] - 1, +parsed[3]) : new Date();
  const [year, setYear] = useState(Math.max(0, Math.min(EXPIRES_YEARS, start.getFullYear() - thisYear)));
  const [month, setMonth] = useState(start.getMonth());
  const [day, setDay] = useState(start.getDate() - 1);

  // A short month pulls a late day back to its last day.
  const daysInMonth = new Date(years[year], month + 1, 0).getDate();
  const dayIndex = Math.min(day, daysInMonth - 1);
  const dayItems = useMemo(() => Array.from({length: daysInMonth}, (_, i) => pad(i + 1)), [daysInMonth]);

  const done = () => onDone(`${years[year]}-${pad(month + 1)}-${pad(dayIndex + 1)}`);

  return (
    <View style={styles.sheetBody}>
      <WheelGroup>
        <WheelColumn label={tr('share_wheel_year')} items={years.map(String)} index={year} onChange={setYear} flex={1.4} />
        <WheelColumn label={tr('share_wheel_month')} items={months.map(m => pad(m))} index={month} onChange={setMonth} />
        <WheelColumn label={tr('share_wheel_day')} items={dayItems} index={dayIndex} onChange={setDay} />
      </WheelGroup>
      <Pressable accessibilityRole="button" hitSlop={8} onPress={() => onDone('')} style={styles.expiresClear}>
        <Text style={styles.expiresClearText}>{tr('share_expires_forever')}</Text>
      </Pressable>
      <View style={styles.sheetActions}>
        <ActionButton label={tr('common_cancel')} onPress={onCancel} style={styles.flex} />
        <ActionButton label={tr('common_confirm')} tone="primary" onPress={done} style={styles.flex} />
      </View>
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.grouped},
  flex: {flex: 1},
  sheetBody: {paddingHorizontal: 12, paddingTop: 4},
  sheetInfo: {fontSize: 13, lineHeight: 18, color: t.t3, paddingHorizontal: 6, paddingTop: 2},
  sheetField: {
    backgroundColor: t.card,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: t.line1,
    overflow: 'hidden',
    marginTop: 4,
    marginBottom: 14,
  },
  sheetActions: {flexDirection: 'row', gap: 10, marginTop: 16, marginBottom: 4},
  expiresClear: {alignSelf: 'center', paddingVertical: 10, marginTop: 4},
  expiresClearText: {fontSize: 14, color: t.accent},
  card: {marginHorizontal: 16, backgroundColor: t.card, borderWidth: t.isDark ? 1 : 0},
  divider: {borderTopWidth: 1, borderTopColor: t.line1},
  pressed: {backgroundColor: t.bg2},
  remove: {width: 26, height: 26, alignItems: 'center', justifyContent: 'center', borderRadius: 13, backgroundColor: t.bg2},
  addRow: {flexDirection: 'row', alignItems: 'center', gap: 10, paddingHorizontal: 14, paddingVertical: 14},
  addText: {fontSize: 15, color: t.t1},
  colorDot: {width: 22, height: 22, borderRadius: 11},
  swatches: {flexDirection: 'row', flexWrap: 'wrap', gap: 12, paddingHorizontal: 14, paddingVertical: 14},
  swatch: {width: 30, height: 30, borderRadius: 15, alignItems: 'center', justifyContent: 'center'},
  swatchActive: {borderWidth: 2, borderColor: t.card, transform: [{scale: 1.12}]},
  chips: {flexDirection: 'row', flexWrap: 'wrap', gap: 8, padding: 12},
  empty: {fontSize: 13, color: t.t3, paddingHorizontal: 14, paddingVertical: 14},
  body: {paddingBottom: 28},
  footer: {
    paddingHorizontal: 16,
    paddingTop: 10,
    borderTopWidth: StyleSheet.hairlineWidth,
    borderTopColor: t.line1,
    backgroundColor: t.grouped,
  },
}));
