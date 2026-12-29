import React, {useMemo, useRef} from 'react';
import {PanResponder, StyleSheet, Text, View} from 'react-native';
import {create} from 'zustand';
import {tr, trf} from '../i18n';
import {LiveVoice, liveVoiceAvailable} from '../media/liveVoice';
import {cancelRecording, startRecording, stopRecording} from '../media/recorder';
import type {Recording} from '../media/types';
import {agentParam, useAgentStore} from '../store/agentStore';
import {useSpeechStore} from '../store/speechStore';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {formatClock} from '../utils/format';
import {showToast} from './Toast';

const MIN_MS = 700;
const MAX_MS = 60_000;
/** How far up the finger must slide before releasing cancels. */
const CANCEL_DY = 64;
const BARS = 22;

type Phase = 'idle' | 'recording';

interface VoiceState {
  phase: Phase;
  elapsed: number;
  /** Recent input levels, oldest first, each 0..1. */
  levels: number[];
  cancelArmed: boolean;
  /** What has been understood so far. */
  text: string;
}

/** A finished recording: a file, or one the server has been transcribing all along. */
export type Spoken = Recording | LiveVoice;

const QUIET = Array.from({length: BARS}, () => 0);
const IDLE: VoiceState = {phase: 'idle', elapsed: 0, levels: QUIET, cancelArmed: false, text: ''};

const useVoiceStore = create<VoiceState>(() => IDLE);

let starting: Promise<boolean> | null = null;
/** The recorder's start and stop, one after another: a press can come before the last stop is done. */
let recorder: Promise<unknown> = Promise.resolve();
/** The recording in progress when it is sent while it goes on; null when it goes to a file. */
let live: LiveVoice | null = null;
let press = 0;
let holding = false;
let armed = false;

function begin(onRecorded: (rec: Spoken) => void, agentId?: string) {
  if (holding) {
    return;
  }
  const id = ++press;
  holding = true;
  armed = false;
  useSpeechStore.getState().stop();
  useVoiceStore.setState({...IDLE, phase: 'recording'});
  const onTick = (elapsed: number, level: number | null) => {
    // Without metering, keep the bars breathing so the overlay never looks frozen.
    const next = level ?? 0.18 + Math.random() * 0.3;
    useVoiceStore.setState(s =>
      s.phase === 'recording' ? {elapsed, levels: [...s.levels.slice(1), next]} : s,
    );
    if (elapsed >= MAX_MS && holding) {
      finish(onRecorded);
    }
  };
  const onText = (text: string) => {
    if (id === press && holding) {
      useVoiceStore.setState({text});
    }
  };
  const start = () => {
    live = liveVoiceAvailable()
      ? new LiveVoice(agentParam(agentId ?? useAgentStore.getState().currentId), onText)
      : null;
    return live ? live.start(onTick) : startRecording(onTick);
  };
  starting = recorder.then(start).then(
    () => true,
    e => {
      if (id === press && holding) {
        holding = false;
        useVoiceStore.setState(IDLE);
      }
      showToast(e instanceof Error ? e.message : tr('voice_start_failed'));
      return false;
    },
  );
  recorder = starting;
}

function move(dy: number) {
  const next = dy < -CANCEL_DY;
  if (holding && next !== armed) {
    armed = next;
    useVoiceStore.setState({cancelArmed: next});
  }
}

async function finish(onRecorded: (rec: Spoken) => void, forceCancel = false) {
  if (!holding) {
    return;
  }
  holding = false;
  const cancel = armed || forceCancel;
  const started = starting;
  starting = null;
  // The pad is free again at once; the next press waits in line for this stop.
  useVoiceStore.setState(IDLE);
  const done = (async () => {
    if (!(await started)) {
      return;
    }
    const current = live;
    if (cancel) {
      await (current ? current.cancel() : cancelRecording());
      return;
    }
    const rec: Spoken | null = current ?? (await stopRecording());
    if (!rec || rec.durationMs < MIN_MS) {
      await current?.cancel();
      showToast(tr('voice_too_short'));
      return;
    }
    await current?.stop();
    onRecorded(rec);
  })();
  recorder = done.catch(() => undefined);
  await done;
}

/** "按住 说话" pad that replaces the text field in voice mode. */
export function HoldToTalk({
  disabled,
  waitLabel,
  agentId,
  onRecorded,
}: {
  disabled: boolean;
  /** What the pad says while disabled, when it is not a reply being waited for. */
  waitLabel?: string;
  /** Who is being talked to; the chat's current Agent when left out. */
  agentId?: string;
  onRecorded: (rec: Spoken) => void;
}) {
  const styles = useStyles();
  const phase = useVoiceStore(s => s.phase);
  const cancelArmed = useVoiceStore(s => s.cancelArmed);
  const onRecordedRef = useRef(onRecorded);
  onRecordedRef.current = onRecorded;
  const disabledRef = useRef(disabled);
  disabledRef.current = disabled;
  const agentRef = useRef(agentId);
  agentRef.current = agentId;

  const responder = useMemo(
    () =>
      PanResponder.create({
        onStartShouldSetPanResponder: () => !disabledRef.current,
        onMoveShouldSetPanResponder: () => false,
        // Keep the gesture while the finger slides up to cancel.
        onPanResponderTerminationRequest: () => false,
        onPanResponderGrant: () => begin(r => onRecordedRef.current(r), agentRef.current),
        onPanResponderMove: (_, g) => move(g.dy),
        onPanResponderRelease: () => {
          finish(r => onRecordedRef.current(r));
        },
        onPanResponderTerminate: () => {
          finish(r => onRecordedRef.current(r), true);
        },
      }),
    [],
  );

  const recording = phase === 'recording';
  let label = tr('voice_hold_to_talk');
  if (disabled && phase === 'idle') {
    label = waitLabel ?? tr('voice_wait_reply');
  } else if (recording) {
    label = cancelArmed ? tr('voice_release_cancel') : tr('voice_release_send');
  }

  return (
    <View
      {...responder.panHandlers}
      accessibilityRole="button"
      accessibilityLabel={tr('voice_pad_a11y')}
      style={[
        styles.pad,
        recording && styles.padActive,
        recording && cancelArmed && styles.padCancel,
      ]}>
      <Text
        selectable={false}
        style={[
          styles.padText,
          disabled && phase === 'idle' && styles.padTextMuted,
          recording && cancelArmed && styles.padTextCancel,
        ]}>
        {label}
      </Text>
    </View>
  );
}

/** Floating level meter shown while the finger is down, with the text understood so far. */
export function VoiceOverlay() {
  const t = useTheme();
  const styles = useStyles();
  const {phase, elapsed, levels, cancelArmed, text} = useVoiceStore();
  if (phase !== 'recording') {
    return null;
  }
  const left = Math.ceil((MAX_MS - elapsed) / 1000);
  return (
    <View pointerEvents="none" style={[StyleSheet.absoluteFill, styles.overlay]}>
      {!!text && (
        <View style={styles.spoken}>
          <Text style={[styles.spokenText, cancelArmed && styles.spokenMuted]}>{text}</Text>
        </View>
      )}
      <View style={[styles.meter, cancelArmed && styles.meterCancel]}>
        <View style={styles.bars}>
          {levels.map((l, i) => (
            <View
              key={i}
              style={[styles.bar, {height: 4 + Math.round(l * 26)}, cancelArmed && styles.barCancel]}
            />
          ))}
        </View>
        <Text style={[styles.clock, cancelArmed && styles.clockCancel]}>
          {left <= 10 ? trf('voice_seconds_left', {n: left}) : formatClock(elapsed)}
        </Text>
      </View>
      <Text style={[styles.hint, cancelArmed && {color: t.danger}]}>
        {cancelArmed ? tr('voice_hint_cancel') : tr('voice_hint_send')}
      </Text>
    </View>
  );
}

const useStyles = makeStyles(t => ({
  pad: {
    height: 48,
    marginHorizontal: 12,
    marginTop: 12,
    marginBottom: 2,
    borderRadius: radius.md,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.isDark ? t.bg3 : t.bg2,
  },
  padActive: {backgroundColor: t.accentSoft},
  padCancel: {backgroundColor: t.dangerSoft},
  padText: {fontSize: 15, fontWeight: '600', color: t.t1, letterSpacing: 1},
  padTextMuted: {fontSize: 14, fontWeight: '400', color: t.t3, letterSpacing: 0.4},
  padTextCancel: {color: t.danger},
  overlay: {
    alignItems: 'center',
    justifyContent: 'flex-end',
    paddingBottom: 150,
    backgroundColor: t.isDark ? 'rgba(0,0,0,0.42)' : 'rgba(15,15,20,0.16)',
  },
  // Bottom-aligned, so of a long text the last lines stay in sight.
  spoken: {
    alignSelf: 'stretch',
    maxHeight: 176,
    marginHorizontal: 24,
    marginBottom: 16,
    paddingHorizontal: 16,
    paddingVertical: 12,
    borderRadius: radius.lg,
    overflow: 'hidden',
    justifyContent: 'flex-end',
    backgroundColor: t.bg1,
  },
  spokenText: {fontSize: 16, lineHeight: 24, color: t.t1},
  spokenMuted: {color: t.t3},
  meter: {
    width: 188,
    paddingTop: 18,
    paddingBottom: 12,
    borderRadius: radius.lg,
    alignItems: 'center',
    gap: 10,
    backgroundColor: t.green,
  },
  meterCancel: {backgroundColor: t.isDark ? '#3A2324' : '#FBE3E2'},
  bars: {flexDirection: 'row', alignItems: 'center', gap: 3, height: 30},
  bar: {width: 3, borderRadius: 2, backgroundColor: 'rgba(255,255,255,0.92)'},
  barCancel: {backgroundColor: t.danger},
  clock: {
    fontSize: 12,
    color: 'rgba(255,255,255,0.86)',
    fontVariant: ['tabular-nums'],
    letterSpacing: 0.4,
  },
  clockCancel: {color: t.danger},
  hint: {marginTop: 14, fontSize: 13, color: t.isDark ? 'rgba(255,255,255,0.78)' : t.t2},
}));
