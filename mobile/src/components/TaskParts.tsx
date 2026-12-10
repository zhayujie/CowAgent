import type {IconDefinition} from '@fortawesome/fontawesome-svg-core';
import {
  faCheck,
  faChevronDown,
  faChevronUp,
  faCircleCheck,
  faCircleMinus,
  faCirclePlay,
  faCircleStop,
  faCircleXmark,
  faClock,
  faCodeCompare,
  faDesktop,
  faForward,
  faHand,
  faXmark,
} from '@fortawesome/free-solid-svg-icons';
import {useNavigation} from '@react-navigation/native';
import type {StackNavigationProp} from '@react-navigation/stack';
import React, {useCallback, useEffect, useState} from 'react';
import {ActivityIndicator, Keyboard, Pressable, StyleSheet, Text, TextInput, View} from 'react-native';
import {ScrollView as GestureScrollView} from 'react-native-gesture-handler';
import {getTaskInstances, getTaskRecipients} from '../api/cowApi';
import {tr, trf} from '../i18n';
import type {RootStackParamList} from '../navigation/types';
import type {BoardStatus, CalendarStatus, TaskApproval, TaskInstance, TaskRecipient} from '../protocol/resources';
import {describeConnectError} from '../store/serverStore';
import {useTaskInboxStore} from '../store/taskInboxStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {slotTone, statusColor} from '../utils/board';
import {ChannelIcon} from './ChannelIcon';
import {Icon} from './Icon';
import {Markdown} from './Markdown';
import {ChoiceSheet, FieldSheet, SettingRow} from './settings';
import {showToast} from './Toast';

export function StatusDot({status, size = 7}: {status: BoardStatus | CalendarStatus | (string & {}); size?: number}) {
  const t = useTheme();
  return (
    <View
      style={{
        width: size,
        height: size,
        borderRadius: size / 2,
        backgroundColor: statusColor(t, status),
      }}
    />
  );
}

const SLOT_ICON: Record<string, IconDefinition> = {
  scheduled: faClock,
  running: faCirclePlay,
  waiting: faHand,
  done: faCircleCheck,
  failed: faCircleXmark,
  cancelled: faCircleStop,
  skipped: faForward,
  missed: faCircleMinus,
};

/** What became of a run or slot, in its colour: a tinted pill with an icon. */
export function StatusPill({status, label}: {status: CalendarStatus | (string & {}); label: string}) {
  const t = useTheme();
  const styles = useStyles();
  const c = slotTone(t, status);
  return (
    <View style={[styles.pill, {backgroundColor: c.bg}]}>
      <Icon icon={SLOT_ICON[status] ?? faClock} size={10} color={c.ink} />
      <Text style={[styles.pillText, {color: c.ink}]} numberOfLines={1}>
        {label}
      </Text>
    </View>
  );
}

export interface IconTabItem<K extends string> {
  key: K;
  icon: IconDefinition;
  label: string;
  /** Shown on the icon when above zero. */
  count?: number;
  /** The count asks for the user, not just tells. */
  alert?: boolean;
}

/**
 * A row of tabs within a page: each an icon over its name, the chosen one marked by
 * a short line under it. They share the row while it fits, and scroll past that.
 */
export function IconTabs<K extends string>({items, value, onChange}: {items: IconTabItem<K>[]; value: K; onChange: (key: K) => void}) {
  const t = useTheme();
  const styles = useStyles();
  return (
    // The gesture handler's own scroll view, so sliding the row doesn't swipe the page's tabs.
    <GestureScrollView horizontal showsHorizontalScrollIndicator={false} style={styles.iconTabs} contentContainerStyle={styles.iconTabsRow}>
      {items.map(item => {
        const active = item.key === value;
        const count = item.count ?? 0;
        return (
          <Pressable
            key={item.key}
            accessibilityRole="tab"
            accessibilityLabel={item.count === undefined ? item.label : `${item.label} ${count}`}
            accessibilityState={{selected: active}}
            onPress={() => onChange(item.key)}
            style={({pressed}) => [styles.iconTab, pressed && styles.iconTabPressed]}>
            <View>
              <Icon icon={item.icon} size={17} color={active ? t.accent : t.t3} />
              {count > 0 && (
                <View style={[styles.iconTabBadge, item.alert && styles.iconTabBadgeAlert]}>
                  <Text style={[styles.iconTabBadgeText, item.alert && styles.iconTabBadgeTextAlert]}>{count > 99 ? '99+' : count}</Text>
                </View>
              )}
            </View>
            <Text style={[styles.iconTabText, active && styles.iconTabTextActive]} numberOfLines={1}>
              {item.label}
            </Text>
            <View style={[styles.iconTabLine, active && styles.iconTabLineActive]} />
          </Pressable>
        );
      })}
    </GestureScrollView>
  );
}

const DETAILS_MAX = 320;

type Busy = 'reject' | number | null;

/**
 * What a task asks before going on, drawn as the console draws it: the question, the
 * Agent's details, a note box and the answers. The options the Agent offers stand in
 * for the plain approve, recommended first; the note goes along with any answer, and
 * rejecting with it empty asks why first. `page` lays it out as a page of its own:
 * no frame, the question in full and the details unfolded.
 */
export function ApprovalCard({approval, page, onDecided}: {approval: TaskApproval; page?: boolean; onDecided?: () => void}) {
  const t = useTheme();
  const styles = useStyles();
  const [open, setOpen] = useState(false);
  const [detailsHeight, setDetailsHeight] = useState(0);
  const summary = approval.summary?.trim() ?? '';
  const max = page ? Infinity : DETAILS_MAX;

  return (
    <View style={page ? undefined : styles.approval}>
      <Text style={page ? styles.approvalTitle : styles.approvalLabel} numberOfLines={page ? undefined : 2} selectable={page}>
        {approval.label}
      </Text>
      {!!summary && (
        <View style={[styles.details, page && styles.detailsPage, !open && !page && {maxHeight: max}]}>
          <View onLayout={e => setDetailsHeight(e.nativeEvent.layout.height)}>
            <Markdown value={summary} />
          </View>
        </View>
      )}
      {detailsHeight > max + 4 && (
        <Pressable hitSlop={8} onPress={() => setOpen(v => !v)} style={styles.more}>
          <Text style={styles.moreText}>{tr(open ? 'approval_less' : 'approval_more')}</Text>
          <Icon icon={open ? faChevronUp : faChevronDown} size={9} color={t.t3} />
        </Pressable>
      )}
      <ApprovalReply approval={approval} onDecided={onDecided} />
    </View>
  );
}

/**
 * The note box and the answers to an approval. `compact` keeps it to a line each, for
 * a list: reject beside approve, which takes the recommended option when there are some;
 * `allOptions` gives back every answer, as on the approval's own page, one per line.
 */
export function ApprovalReply({
  approval,
  compact,
  allOptions,
  onDecided,
}: {
  approval: TaskApproval;
  compact?: boolean;
  allOptions?: boolean;
  onDecided?: () => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  const decide = useTaskInboxStore(s => s.decide);
  const navigation = useNavigation<StackNavigationProp<RootStackParamList>>();
  const conflict = approval.kind === 'asset_conflict';
  const [busy, setBusy] = useState<Busy>(null);
  const [rejecting, setRejecting] = useState(false);
  const [note, setNote] = useState('');
  const answers = approval.options?.length
    ? approval.options.map((label, i) => ({
        label,
        choice: i as number | undefined,
      }))
    : [{label: tr('approval_approve'), choice: undefined}];
  const answer = async (decision: 'approve' | 'reject', said: string, choice?: number) => {
    Keyboard.dismiss();
    setBusy(decision === 'reject' ? 'reject' : choice ?? -1);
    try {
      await decide(approval, decision, said.trim(), choice);
      showToast(tr(decision === 'approve' ? 'approval_approved_toast' : 'approval_rejected_toast'));
      onDecided?.();
    } catch (e) {
      showToast(trf('board_action_failed', {error: describeConnectError(e)}));
      throw e;
    } finally {
      setBusy(null);
    }
  };
  const reject = () => (note.trim() ? answer('reject', note).catch(() => undefined) : setRejecting(true));
  // A conflict takes no note, and rejecting it would only keep the version in place.
  const rejectButton = conflict ? null : (
    <SmallButton
      label={tr('approval_reject')}
      busy={busy === 'reject'}
      disabled={busy !== null}
      fill={compact && !allOptions}
      block={allOptions}
      onPress={reject}
    />
  );

  return (
    <>
      {!conflict && (
        <TextInput
          value={note}
          onChangeText={setNote}
          placeholder={compact ? tr('approval_note_short') : approval.note_hint || tr('approval_note_placeholder')}
          placeholderTextColor={t.t4}
          multiline={!compact}
          maxLength={1000}
          editable={busy === null}
          returnKeyType={compact ? 'done' : undefined}
          style={[styles.note, compact && styles.noteCompact]}
        />
      )}
      {conflict && (
        <View style={styles.approvalDiff}>
          <SmallButton
            label={tr('assets_conflict_view')}
            icon={faCodeCompare}
            disabled={busy !== null}
            block
            onPress={() => navigation.navigate('AssetsConflict', {approvalId: approval.id})}
          />
        </View>
      )}
      {compact && !allOptions ? (
        <View style={styles.approvalActionsCompact}>
          {rejectButton}
          <SmallButton
            label={tr('approval_approve')}
            primary
            busy={busy === (answers[0].choice ?? -1)}
            disabled={busy !== null}
            fill
            onPress={() => answer('approve', note, answers[0].choice).catch(() => undefined)}
          />
        </View>
      ) : (
        <View style={allOptions ? styles.approvalActionsStacked : styles.approvalActions}>
          {answers.map(({label, choice}, i) => (
            <SmallButton
              key={label}
              label={label}
              primary={i === 0}
              icon={i === 0 ? faCheck : undefined}
              busy={busy === (choice ?? -1)}
              disabled={busy !== null}
              block={allOptions}
              onPress={() => answer('approve', note, choice).catch(() => undefined)}
            />
          ))}
          {rejectButton}
        </View>
      )}
      <FieldSheet
        visible={rejecting}
        title={tr('approval_reject_title')}
        placeholder={tr('approval_reject_placeholder')}
        hint={tr('approval_reject_hint')}
        multiline
        submitLabel={tr('approval_reject')}
        onSubmit={said => answer('reject', said)}
        onClose={() => setRejecting(false)}
      />
    </>
  );
}

function SmallButton({
  label,
  primary,
  icon,
  busy,
  disabled,
  fill,
  block,
  onPress,
}: {
  label: string;
  primary?: boolean;
  icon?: IconDefinition;
  busy?: boolean;
  disabled?: boolean;
  /** Takes an even share of the row, its label cut short to fit. */
  fill?: boolean;
  /** Takes a line of its own, its label wrapping. */
  block?: boolean;
  onPress: () => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  const color = primary ? t.onAccent : fill ? t.t1 : t.t2;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityState={{disabled, busy}}
      disabled={disabled}
      onPress={onPress}
      style={({pressed}) => [
        styles.btn,
        fill && styles.btnFill,
        block && styles.btnBlock,
        primary ? styles.btnPrimary : fill ? styles.btnSoft : styles.btnGhost,
        pressed && styles.pressed,
        disabled && !busy && styles.disabled,
      ]}>
      {busy ? (
        <ActivityIndicator size="small" color={color} />
      ) : (
        <>
          {icon && <Icon icon={icon} size={10} color={color} />}
          <Text style={[styles.btnText, fill && styles.btnTextFill, block && styles.btnTextBlock, {color}]} numberOfLines={block ? 2 : 1}>
            {label}
          </Text>
        </>
      )}
    </Pressable>
  );
}

/** Where a task reports: null keeps it in the console's inbox and board. */
export type TargetChoice = {
  instance_id: string;
  receiver: string;
  label: string;
  bot?: string;
  chat?: string;
} | null;

const recipientInstance = (r: TaskRecipient) => r.instance_id || r.channel_type;

const targetFrom = (inst: TaskInstance, r: TaskRecipient): TargetChoice => {
  const who = r.name || r.receiver;
  return {instance_id: inst.instance_id, receiver: r.receiver, label: `${inst.name} · ${who}`, bot: inst.name, chat: who};
};

const CONSOLE_TARGET = '__console__';

/** The bot and the chat of a choice; one saved or worded by the server has only its label, which ends with the chat. */
function targetParts(value: NonNullable<TargetChoice>): {bot: string; chat: string} {
  const cut = value.label.lastIndexOf(' · ');
  return {
    bot: value.bot ?? (cut > 0 ? value.label.slice(0, cut) : value.label),
    chat: value.chat ?? (cut > 0 ? value.label.slice(cut + 3) : value.receiver),
  };
}

/** A scheduled task's channel and recipient rows, read from the same directory, for where a background task reports. */
export function TargetField({
  value,
  onChange,
  last,
}: {
  value: TargetChoice;
  onChange: (target: TargetChoice) => void | Promise<void>;
  last?: boolean;
}) {
  const [sheet, setSheet] = useState<'instance' | 'recipient' | null>(null);
  const [instances, setInstances] = useState<TaskInstance[] | null>(null);
  const [recipients, setRecipients] = useState<TaskRecipient[]>([]);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [inst, rec] = await Promise.all([getTaskInstances(), getTaskRecipients()]);
      setInstances(inst.instances ?? []);
      setRecipients(rec.recipients ?? []);
      setError(null);
    } catch (e) {
      setInstances(prev => prev ?? []);
      setError(describeConnectError(e));
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  const choose = (target: TargetChoice) => {
    setSheet(null);
    Promise.resolve(onChange(target)).catch(() => undefined);
  };

  const inScope = (id: string) => recipients.filter(r => recipientInstance(r) === id);

  // As a scheduled task's channel: picking one takes its first recipient, and the recipient row changes it.
  const pickInstance = (key: string) => {
    if (key === CONSOLE_TARGET) {
      if (value) {
        choose(null);
      }
      setSheet(null);
      return;
    }
    const next = instances?.find(i => i.instance_id === key);
    if (!next || key === value?.instance_id) {
      setSheet(null);
      return;
    }
    const first = inScope(key)[0];
    if (!first) {
      showToast(tr('task_recipient_empty_hint'));
      return;
    }
    choose(targetFrom(next, first));
  };

  const parts = value ? targetParts(value) : null;
  const instance = value ? instances?.find(i => i.instance_id === value.instance_id) : undefined;
  const scoped = value ? inScope(value.instance_id) : [];
  const recipient = value ? scoped.find(r => r.receiver === value.receiver) : undefined;

  return (
    <>
      <SettingRow
        title={tr('task_channel')}
        value={!value ? tr('task_console_only') : instance ? instance.name : parts?.bot}
        detail={error || undefined}
        onPress={() => {
          setSheet('instance');
          load();
        }}
        last={last && !value}
      />
      {!!value && (
        <SettingRow
          title={tr('task_recipient')}
          value={recipient ? recipient.name || recipient.receiver : parts?.chat}
          onPress={instance && scoped.length ? () => setSheet('recipient') : undefined}
          last={last}
        />
      )}
      <ChoiceSheet
        visible={sheet === 'instance'}
        title={tr('task_channel')}
        options={[
          {key: CONSOLE_TARGET, label: tr('task_console_only'), desc: tr('board_target_console_hint'), icon: faDesktop},
          ...(instances ?? []).map(i => ({
            key: i.instance_id,
            label: i.name,
            desc: i.channel_label || i.channel_type,
            leading: <ChannelIcon name={i.channel_type} size={34} />,
          })),
        ]}
        selected={value?.instance_id ?? CONSOLE_TARGET}
        note={!instances ? tr('common_loading') : !instances.length ? error || tr('task_instance_empty') : undefined}
        onSelect={pickInstance}
        onClose={() => setSheet(null)}
      />
      <ChoiceSheet
        visible={sheet === 'recipient'}
        title={tr('task_recipient')}
        options={scoped.map(r => ({key: r.receiver, label: r.name || r.receiver, desc: r.receiver}))}
        selected={value?.receiver}
        onSelect={key => {
          const next = scoped.find(r => r.receiver === key);
          if (instance && next) {
            choose(targetFrom(instance, next));
          }
        }}
        onClose={() => setSheet(null)}
      />
    </>
  );
}

const CHECKPOINT_MAX = 10;
const CHECKPOINT_LEN = 200;

/** The steps a task stops at to ask first: a list with a field to add one. */
export function CheckpointEditor({value, onChange}: {value: string[]; onChange: (next: string[]) => void}) {
  const t = useTheme();
  const styles = useStyles();
  const [draft, setDraft] = useState('');
  const full = value.length >= CHECKPOINT_MAX;

  const add = () => {
    const text = draft.trim().slice(0, CHECKPOINT_LEN);
    if (!text || full) {
      return;
    }
    if (!value.includes(text)) {
      onChange([...value, text]);
    }
    setDraft('');
  };

  return (
    <View style={styles.ckpt}>
      {value.map((text, i) => (
        <View key={`${i}:${text}`} style={styles.ckptItem}>
          <Text style={styles.ckptNo}>{i + 1}</Text>
          <Text style={styles.ckptText}>{text}</Text>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={trf('ckpt_remove', {text})}
            hitSlop={8}
            onPress={() => onChange(value.filter((_, j) => j !== i))}
            style={({pressed}) => pressed && styles.pressed}>
            <Icon icon={faXmark} size={12} color={t.t4} />
          </Pressable>
        </View>
      ))}
      {full ? (
        <Text style={styles.ckptHint}>{trf('ckpt_limit', {n: CHECKPOINT_MAX})}</Text>
      ) : (
        <View style={styles.ckptAdd}>
          <TextInput
            value={draft}
            onChangeText={setDraft}
            placeholder={tr('ckpt_placeholder')}
            placeholderTextColor={t.t4}
            selectionColor={t.accent}
            cursorColor={t.accent}
            maxLength={CHECKPOINT_LEN}
            returnKeyType="done"
            onSubmitEditing={add}
            blurOnSubmit={false}
            style={styles.ckptInput}
          />
          <Pressable
            accessibilityRole="button"
            disabled={!draft.trim()}
            onPress={add}
            hitSlop={6}
            style={({pressed}) => [styles.ckptButton, !draft.trim() && styles.disabled, pressed && styles.pressed]}>
            <Text style={styles.ckptButtonText}>{tr('ckpt_add')}</Text>
          </Pressable>
        </View>
      )}
    </View>
  );
}

const useStyles = makeStyles(t => ({
  pill: {flexDirection: 'row', alignItems: 'center', gap: 4, height: 24, paddingHorizontal: 9, borderRadius: 12, flexShrink: 0},
  pillText: {fontSize: 12, fontWeight: '500'},
  iconTabs: {flexGrow: 0, flexShrink: 0, borderBottomWidth: StyleSheet.hairlineWidth, borderBottomColor: t.line1},
  iconTabsRow: {flexGrow: 1, paddingHorizontal: 6},
  iconTab: {flexGrow: 1, minWidth: 58, alignItems: 'center', gap: 5, paddingHorizontal: 8, paddingTop: 10},
  iconTabPressed: {opacity: 0.6},
  iconTabText: {fontSize: 12, color: t.t3},
  iconTabTextActive: {color: t.accent, fontWeight: '600'},
  iconTabLine: {width: 22, height: 2, borderRadius: 1, marginTop: 3},
  iconTabLineActive: {backgroundColor: t.accent},
  iconTabBadge: {
    position: 'absolute',
    top: -6,
    left: 11,
    minWidth: 16,
    height: 15,
    paddingHorizontal: 4,
    borderRadius: 8,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.bg2,
  },
  iconTabBadgeAlert: {backgroundColor: t.warn},
  iconTabBadgeText: {fontSize: 10, lineHeight: 13, fontWeight: '600', color: t.t3, fontVariant: ['tabular-nums']},
  iconTabBadgeTextAlert: {color: t.onAccent},
  flex: {flex: 1, minWidth: 0},
  pressed: {opacity: 0.6},
  disabled: {opacity: 0.4},
  approval: {
    padding: 14,
    borderRadius: radius.md,
    borderWidth: 1,
    borderColor: t.isDark ? t.line1 : t.line2,
    backgroundColor: t.card,
  },
  approvalLabel: {
    fontSize: 15,
    lineHeight: 22,
    fontWeight: '600',
    color: t.t1,
  },
  approvalTitle: {
    fontSize: 20,
    lineHeight: 28,
    fontWeight: '600',
    letterSpacing: -0.3,
    color: t.t1,
  },
  details: {marginTop: 4, overflow: 'hidden'},
  detailsPage: {marginTop: 10},
  note: {
    minHeight: 40,
    maxHeight: 160,
    marginTop: 12,
    paddingHorizontal: 12,
    paddingTop: 10,
    paddingBottom: 10,
    borderRadius: radius.sm,
    backgroundColor: t.bg2,
    fontSize: 14,
    lineHeight: 20,
    color: t.t1,
    textAlignVertical: 'top',
  },
  noteCompact: {minHeight: 0, height: 40, marginTop: 12, paddingTop: 0, paddingBottom: 0, textAlignVertical: 'center'},
  approvalActions: {
    flexDirection: 'row',
    flexWrap: 'wrap',
    gap: 8,
    marginTop: 10,
  },
  approvalActionsCompact: {flexDirection: 'row', gap: 10, marginTop: 10},
  approvalActionsStacked: {gap: 8, marginTop: 10},
  approvalDiff: {marginTop: 10},
  btn: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'center',
    gap: 5,
    minWidth: 56,
    minHeight: 34,
    paddingHorizontal: 14,
    borderRadius: radius.xs,
    borderWidth: 1,
  },
  btnFill: {flex: 1, minWidth: 0, minHeight: 42, borderRadius: radius.sm},
  btnTextFill: {flexShrink: 1, fontSize: 15},
  btnSoft: {backgroundColor: t.bg2, borderColor: t.bg2},
  btnBlock: {minHeight: 40, paddingVertical: 8, borderRadius: radius.sm},
  btnTextBlock: {flexShrink: 1, fontSize: 14, textAlign: 'center'},
  btnPrimary: {backgroundColor: t.green, borderColor: t.green},
  btnGhost: {backgroundColor: 'transparent', borderColor: t.line2},
  btnText: {fontSize: 13, fontWeight: '500'},
  more: {
    flexDirection: 'row',
    alignItems: 'center',
    alignSelf: 'flex-start',
    gap: 5,
    paddingTop: 6,
  },
  moreText: {fontSize: 13, color: t.t3},
  ckpt: {marginHorizontal: 18, gap: 8},
  ckptItem: {
    flexDirection: 'row',
    alignItems: 'flex-start',
    gap: 10,
    paddingHorizontal: 12,
    paddingVertical: 10,
    borderRadius: radius.sm,
    backgroundColor: t.bg1,
    borderWidth: 1,
    borderColor: t.line1,
  },
  ckptNo: {
    width: 16,
    fontSize: 12,
    lineHeight: 20,
    color: t.t4,
    fontVariant: ['tabular-nums'],
  },
  ckptText: {flex: 1, fontSize: 14, lineHeight: 20, color: t.t1},
  ckptHint: {fontSize: 12, color: t.t4, paddingTop: 2},
  ckptAdd: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    paddingLeft: 12,
    paddingRight: 6,
    minHeight: 44,
    borderRadius: radius.sm,
    borderWidth: 1,
    borderStyle: 'dashed',
    borderColor: t.line2,
  },
  ckptInput: {flex: 1, fontSize: 14, color: t.t1, paddingVertical: 10},
  ckptButton: {
    paddingHorizontal: 12,
    paddingVertical: 7,
    borderRadius: radius.xs,
    backgroundColor: t.bg2,
  },
  ckptButtonText: {fontSize: 13, fontWeight: '500', color: t.t1},
}));
