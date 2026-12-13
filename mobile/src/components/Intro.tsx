import {faCalendar, faClock, faFolderOpen} from '@fortawesome/free-regular-svg-icons';
import {
  faBook,
  faKey,
  faLocationDot,
  faMagnifyingGlassChart,
  faMicrochip,
  faPuzzlePiece,
  faTerminal,
} from '@fortawesome/free-solid-svg-icons';
import type {IconDefinition} from '@fortawesome/fontawesome-svg-core';
import React, {useEffect, useState} from 'react';
import {Pressable, ScrollView, Text, useWindowDimensions, View} from 'react-native';
import {tr, trf, type MessageKey} from '../i18n';
import {LOCAL_SERVER_ID} from '../kernel/localKernel';
import type {AgentProfile} from '../protocol/resources';
import {useServerStore} from '../store/serverStore';
import {usePaneWidth} from '../theme/layout';
import type {Palette} from '../theme/palette';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {greeting} from '../utils/format';
import {AgentAvatar} from './AgentAvatar';
import {CowAgentServiceSheet} from './CowAgentServiceSheet';
import {useCowAgentSignIn} from './CowAgentSignIn';
import {HorizontalScroll} from './HorizontalScroll';
import {Icon} from './Icon';

const CARD_GAP = 10;
const CARDS_PAD = 12;

type Example = {
  key: string;
  icon: IconDefinition;
  tint: (t: Palette) => [string, string];
  send?: string;
};

const FILES: Example = {key: 'sys', icon: faFolderOpen, tint: t => t.kind.web};
const TASK: Example = {key: 'task', icon: faClock, tint: t => t.kind.image};
/** Only the agent on the phone itself reaches the phone's calendar and location. */
const CALENDAR: Example = {key: 'calendar', icon: faCalendar, tint: t => t.kind.web};
const NEARBY: Example = {key: 'nearby', icon: faLocationDot, tint: t => t.kind.image};

/** The web console's starter cards; the last one sends a command rather than prose. */
const examples = (onPhone: boolean): Example[] => [
  {key: 'research', icon: faMagnifyingGlassChart, tint: t => t.kind.doc},
  onPhone ? CALENDAR : FILES,
  onPhone ? NEARBY : TASK,
  {key: 'knowledge', icon: faBook, tint: t => t.kind.media},
  {key: 'skill', icon: faPuzzlePiece, tint: t => [t.dangerSoft, t.danger]},
  {key: 'cmd', icon: faTerminal, tint: t => t.kind.other, send: '/help'},
];

export function Intro({
  agent,
  isDefault,
  onPick,
  onSetupModel,
  onModelReady,
}: {
  agent?: AgentProfile;
  isDefault: boolean;
  /** Puts the text in the composer for the user to send or edit. */
  onPick: (text: string) => void;
  /** Set while chat has no usable model; shows the model setup card, this leading to the models screen. */
  onSetupModel?: () => void;
  /** Account sign-in from the card finished and chat has a model. */
  onModelReady?: () => void;
}) {
  const t = useTheme();
  const styles = useStyles();
  const custom = !isDefault && agent?.description?.trim();
  const onPhone = useServerStore(s => s.activeId === LOCAL_SERVER_ID);
  // With room for them, the cards sit in three columns as on the web console instead of one sideways row.
  const paneWidth = usePaneWidth();
  const {height} = useWindowDimensions();
  const grid = paneWidth >= 600 && height >= 600;
  const cardWidth = grid ? Math.floor((paneWidth - CARDS_PAD * 2 - CARD_GAP * 2) / 3) : undefined;
  const cards = examples(onPhone).map(e => {
    const [bg, fg] = e.tint(t);
    const text = tr(`chat_example_${e.key}_text` as MessageKey);
    return (
      <Pressable
        key={e.key}
        accessibilityRole="button"
        onPress={() => onPick(e.send ?? text)}
        style={({pressed}) => [styles.card, !!cardWidth && {width: cardWidth}, pressed && styles.cardPressed]}>
        <View style={styles.cardHead}>
          <View style={[styles.cardIcon, {backgroundColor: bg}]}>
            <Icon icon={e.icon} size={12} color={fg} />
          </View>
          <Text style={styles.cardTitle} numberOfLines={1}>
            {tr(`chat_example_${e.key}_title` as MessageKey)}
          </Text>
        </View>
        <Text style={styles.cardText} numberOfLines={2}>
          {text}
        </Text>
      </Pressable>
    );
  });

  return (
    <View style={styles.root}>
      <ScrollView
        style={styles.scroll}
        contentContainerStyle={styles.hero}
        keyboardShouldPersistTaps="handled"
        bounces={false}>
        <AgentAvatar agent={agent} isDefault={isDefault} size={52} />
        <Text style={styles.title}>{trf('chat_intro_title', {greeting: greeting()})}</Text>
        <Text style={styles.lead}>{custom || tr('chat_intro_lead')}</Text>

        {onSetupModel && <ModelSetup onOwnKey={onSetupModel} onSignedIn={onModelReady} />}
      </ScrollView>

      {/* Nothing can be sent before a model is set up. */}
      {!onSetupModel && (
        <View>
          {grid ? (
            <View style={[styles.cards, styles.grid]}>{cards}</View>
          ) : (
            <HorizontalScroll
              keyboardShouldPersistTaps="handled"
              style={styles.cardsScroll}
              contentContainerStyle={styles.cards}>
              {cards}
            </HorizontalScroll>
          )}
        </View>
      )}
    </View>
  );
}

/** No model yet: go enter a key, or open the CowAgent model service from the link below. */
function ModelSetup({onOwnKey, onSignedIn}: {onOwnKey: () => void; onSignedIn?: () => void}) {
  const t = useTheme();
  const styles = useStyles();
  const [serviceOpen, setServiceOpen] = useState(false);
  const login = useCowAgentSignIn(() => {
    setServiceOpen(false);
    onSignedIn?.();
  });
  const {state, busy} = login;
  // A sign-in still waiting from earlier comes back in its sheet.
  useEffect(() => {
    if (state.phase === 'waiting') {
      setServiceOpen(true);
    }
  }, [state.phase]);
  const closeService = () => {
    if (busy) {
      login.cancel();
    }
    setServiceOpen(false);
  };
  return (
    <View style={styles.setup}>
      <View style={styles.setupHead}>
        <View style={styles.setupIcon}>
          <Icon icon={faMicrochip} size={15} color={t.onAccent} />
        </View>
        <View style={styles.setupText}>
          <Text style={styles.setupTitle}>{tr('connect_setup_model_title')}</Text>
          <Text style={styles.setupDesc}>{tr('connect_setup_model_desc')}</Text>
        </View>
      </View>
      <Pressable
        accessibilityRole="button"
        onPress={onOwnKey}
        style={({pressed}) => [styles.primary, pressed && styles.pressed]}>
        <Icon icon={faKey} size={13} color={t.onAccent} />
        <Text style={styles.primaryText}>{tr('connect_setup_own_key')}</Text>
      </Pressable>
      <Pressable accessibilityRole="button" hitSlop={8} onPress={() => setServiceOpen(true)} style={styles.service}>
        <Text style={styles.serviceText}>
          {tr('connect_signin_title')} <Text style={styles.link}>{tr('connect_signin_entry')}</Text>
        </Text>
      </Pressable>
      <CowAgentServiceSheet visible={serviceOpen} login={login} onClose={closeService} />
    </View>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1},
  scroll: {flex: 1},
  hero: {flexGrow: 1, justifyContent: 'center', alignItems: 'center', paddingHorizontal: 32, paddingVertical: 24},
  title: {
    fontSize: 22,
    lineHeight: 30,
    fontWeight: '600',
    letterSpacing: -0.4,
    color: t.t1,
    textAlign: 'center',
    marginTop: 18,
  },
  lead: {fontSize: 14, lineHeight: 22, color: t.t3, textAlign: 'center', marginTop: 8, maxWidth: 300},
  setup: {
    gap: 12,
    alignSelf: 'stretch',
    marginTop: 28,
    padding: 14,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: t.line1,
    backgroundColor: t.bg1,
  },
  setupHead: {flexDirection: 'row', alignItems: 'center', gap: 12},
  pressed: {opacity: 0.6},
  primary: {
    height: 44,
    flexDirection: 'row',
    gap: 8,
    borderRadius: radius.md,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.green,
  },
  primaryText: {fontSize: 15, fontWeight: '600', color: t.onAccent},
  service: {alignSelf: 'center'},
  serviceText: {fontSize: 13, color: t.t3, textAlign: 'center'},
  link: {color: t.accent},
  setupIcon: {
    width: 36,
    height: 36,
    borderRadius: radius.sm,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.green,
  },
  setupText: {flex: 1},
  setupTitle: {fontSize: 15, fontWeight: '600', color: t.t1},
  setupDesc: {fontSize: 12, lineHeight: 18, color: t.t2, marginTop: 3},
  cardsScroll: {flexGrow: 0},
  cards: {gap: CARD_GAP, paddingHorizontal: CARDS_PAD, paddingTop: 4, paddingBottom: 6},
  grid: {flexDirection: 'row', flexWrap: 'wrap'},
  card: {
    width: 164,
    paddingHorizontal: 14,
    paddingVertical: 12,
    borderRadius: 18,
    backgroundColor: t.bg1,
    borderWidth: 1,
    borderColor: t.line1,
  },
  cardPressed: {backgroundColor: t.bg2},
  cardHead: {flexDirection: 'row', alignItems: 'center', gap: 8},
  cardIcon: {width: 22, height: 22, borderRadius: 7, alignItems: 'center', justifyContent: 'center'},
  cardTitle: {flexShrink: 1, fontSize: 14, fontWeight: '600', color: t.t1},
  cardText: {fontSize: 13, lineHeight: 19, color: t.t3, marginTop: 8, minHeight: 38},
}));
