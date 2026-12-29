import {faComments} from '@fortawesome/free-regular-svg-icons';
import {faArrowDown, faChevronDown, faInbox, faPlus} from '@fortawesome/free-solid-svg-icons';
import {useFocusEffect} from '@react-navigation/native';
import type {StackScreenProps} from '@react-navigation/stack';
import React, {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import {
  ActivityIndicator,
  BackHandler,
  FlatList,
  Keyboard,
  Platform,
  Pressable,
  Text,
  View,
  type LayoutChangeEvent,
  type NativeScrollEvent,
  type NativeSyntheticEvent,
  type StyleProp,
  type ViewStyle,
} from 'react-native';
import {Gesture, GestureDetector, type GestureType} from 'react-native-gesture-handler';
import Animated, {FadeIn, FadeOut, useSharedValue} from 'react-native-reanimated';
import {scheduleOnRN} from 'react-native-worklets';
import {useSafeAreaInsets} from 'react-native-safe-area-context';
import {getModels, newSessionId, optimizePrompt, searchWorkspace, serverUrl, steerSession, transcribeVoice} from '../api/cowApi';
import {AgentAvatar} from '../components/AgentAvatar';
import {AgentSheet} from '../components/AgentSheet';
import {
  AttachSheet,
  ModelSheet,
  modelDisplayName,
  PermissionSheet,
  type AttachSource,
} from '../components/ComposerSheets';
import {Dock, type DockHandle} from '../components/Dock';
import {DrawerMenu, type DrawerRoute, type DrawerView} from '../components/DrawerMenu';
import {DrawerSwipeContext} from '../components/HorizontalScroll';
import {Icon} from '../components/Icon';
import {Intro} from '../components/Intro';
import {LinkBanner} from '../components/LinkBanner';
import {ListPinContext, ListShiftContext} from '../components/listAnchor';
import {MessageItem} from '../components/MessageItem';
import {MessageQueue} from '../components/MessageQueue';
import {ServerSheet} from '../components/ServerSheet';
import {SessionActions} from '../components/SessionActions';
import {SessionSheet} from '../components/SessionSheet';
import {SHEET_DISMISS_MS} from '../components/Sheet';
import {ConfirmSheet, FieldSheet} from '../components/settings';
import {SlideDrawer, type SlideDrawerHandle} from '../components/SlideDrawer';
import {TeamChatSheet} from '../components/TeamChatSheet';
import {OnboardingGuide} from '../components/OnboardingGuide';
import {showToast, ToastHost} from '../components/Toast';
import {Burger, IconButton} from '../components/ui';
import {VoiceOverlay} from '../components/VoiceInput';
import {WorkspaceSheet} from '../components/WorkspaceSheet';
import type {ChatFile} from '../files/chatFile';
import {openFile} from '../files/openFile';
import {tr, trf} from '../i18n';
import {LOCAL_SERVER_ID} from '../kernel/localKernel';
import {LiveVoice} from '../media/liveVoice';
import {canTakePhoto, pickDocuments, pickPhotos, takePhoto} from '../media/picker';
import type {Recording} from '../media/types';
import {linkAsPage} from '../navigation/menuViews';
import {openWebPage} from '../navigation/openWeb';
import type {RootStackParamList} from '../navigation/types';
import type {SessionItem} from '../protocol/events';
import type {AgentBadge, PermissionMode, WorkspaceHit} from '../protocol/resources';
import {agentParam, useAgentStore, useCurrentAgent} from '../store/agentStore';
import {chatToResume, trackOpenChat} from '../store/chatResume';
import {MAX_REPLYING, useChatStore, type ChatMessage} from '../store/chatStore';
import {MAX_ATTACHMENTS, useComposerStore} from '../store/composerStore';
import {useLayoutStore} from '../store/layoutStore';
import {useLinkStore} from '../store/linkStore';
import {useMenuStore} from '../store/menuStore';
import {MESSAGE_QUEUE_MAX, onQueuedSend, useMessageQueueStore, type QueuedMessage} from '../store/messageQueueStore';
import {useOverviewStore} from '../store/overviewStore';
import {useProjectStore} from '../store/projectStore';
import {useSessionSettingsStore} from '../store/sessionSettingsStore';
import {useServerStore} from '../store/serverStore';
import {useSessionStore} from '../store/sessionStore';
import {useSpeechStore} from '../store/speechStore';
import {useTaskInboxStore} from '../store/taskInboxStore';
import {takeIncomingShare, useIncomingShare} from '../share/incoming';
import {CHAT_WIDTH, PaneWidthProvider, usePaneWidth, useSidebarLayout} from '../theme/layout';
import {radius} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {chatModelReady} from '../utils/capabilities';
import {canSteerDraft} from '../utils/composerCommands';
import type {Space} from '../utils/sessionGroups';
import {AvoidKeyboard, TrackKeyboard} from '../components/AvoidKeyboard';

type Props = StackScreenProps<RootStackParamList, 'Chat'>;

const EMPTY: ChatMessage[] = [];
const OPTIMIZE_CONTEXT = 6;
/** Further than this from the newest message counts as reading back. */
const AWAY_PX = 240;
const HISTORY_MAX = 20;
const TO_BOTTOM_RIGHT = 22;
const TO_BOTTOM_GAP = 10;
/** The waiting list lines up with the composer card, which the dock pads by this much. */
const QUEUE_INSET = 12;
const QUEUE_GAP = 8;
/** Within this of the bottom, a new bubble is followed instead of held below the screen. */
const FOLLOW_PX = 80;
/**
 * At the bottom the newest row is the anchor, so a growing reply rises into view. Scrolled up, the row
 * above it is, and the system holds the page still in the same frame the reply grows.
 */
const FOLLOW_POSITION = {minIndexForVisible: 0, autoscrollToTopThreshold: FOLLOW_PX};
const HOLD_POSITION = {minIndexForVisible: 1, autoscrollToTopThreshold: FOLLOW_PX};
/** iOS follows the keyboard frame by frame, above the home-indicator inset kept under the composer. */
function KeyboardBody({children, inset, style}: {children: React.ReactNode; inset: number; style: StyleProp<ViewStyle>}) {
  return Platform.OS === 'ios' ? (
    <TrackKeyboard style={style} inset={inset}>
      {children}
    </TrackKeyboard>
  ) : (
    <AvoidKeyboard style={style}>{children}</AvoidKeyboard>
  );
}

/** How long the row above a toggled message stays held, past the frames it takes to lay out. */
const PIN_MS = 600;
const SHOW_AI_NOTICE = (Platform.OS as string) === 'harmony';

const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e));

/** Servers the setup guide has shown on since the app started. */
const guidedServers = new Set<string | null>();

export function ChatScreen({route, navigation}: Props) {
  const {sessionId, isNew} = route.params;
  const t = useTheme();
  const styles = useStyles();
  const insets = useSafeAreaInsets();
  const messages = useChatStore(s => s.messages[sessionId] ?? EMPTY);
  const loading = useChatStore(s => !!s.loading[sessionId]);
  const active = useChatStore(s => s.active[sessionId]);
  const busy = !!active;
  const [steering, setSteering] = useState(false);
  const replying = useChatStore(s => Object.keys(s.active).sort().join('\n'));
  const pinned = useSessionStore(s => !!s.sessions.find(x => x.session_id === sessionId)?.pinned);
  const agent = useCurrentAgent();
  const defaultAgentId = useAgentStore(s => s.defaultId);
  const currentAgentId = useAgentStore(s => s.currentId);
  const attachments = useComposerStore(s => s.items);
  const settings = useSessionSettingsStore(s => s.bySession[sessionId]);
  const team = settings?.team;
  const teamSize = team?.members.length ?? 0;
  const serverId = useServerStore(s => s.activeId);
  // The kernel on this phone has no folders of a computer to work in, only its default workspace.
  const remote = !!serverId && serverId !== LOCAL_SERVER_ID;
  const projects = useProjectStore(s => s.bySession[sessionId]);
  const [draft, setDraft] = useState(() => {
    const resumed = chatToResume(useServerStore.getState().activeId);
    return resumed?.sessionId === sessionId ? resumed.draft : '';
  });
  const unsent = !!isNew && !messages.length;
  useEffect(() => {
    if (serverId) {
      trackOpenChat({serverId, sessionId, isNew: unsent, draft});
    }
  }, [serverId, sessionId, unsent, draft]);
  // On a wide screen the menu stays open beside the chat instead of sliding over it.
  const wide = useSidebarLayout();
  const paneWidth = usePaneWidth();
  const columnWidth = Math.min(paneWidth, CHAT_WIDTH);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [drawerView, setDrawerView] = useState<DrawerView>('menu');
  const [drawerNested, setDrawerNested] = useState(false);
  const [agentSheetOpen, setAgentSheetOpen] = useState(false);
  const [serverSheetOpen, setServerSheetOpen] = useState(false);
  const [teamSheetOpen, setTeamSheetOpen] = useState(false);
  const [attachOpen, setAttachOpen] = useState(false);
  const [modelOpen, setModelOpen] = useState(false);
  const [permissionOpen, setPermissionOpen] = useState(false);
  const [workspaceOpen, setWorkspaceOpen] = useState(false);
  const [newProjectOpen, setNewProjectOpen] = useState(false);
  const [optimizing, setOptimizing] = useState(false);
  const [sessionOpen, setSessionOpen] = useState(false);
  const [contextOnly, setContextOnly] = useState(false);
  const [renameOpen, setRenameOpen] = useState(false);
  const [deleteOpen, setDeleteOpen] = useState(false);
  const [actingSession, setActingSession] = useState<SessionItem | null>(null);
  const dock = useRef<DockHandle>(null);
  // The keyboard covers the home indicator, so the composer sits right on it.
  const [keyboardShown, setKeyboardShown] = useState(false);
  useEffect(() => {
    const ios = Platform.OS === 'ios';
    const show = Keyboard.addListener(ios ? 'keyboardWillShow' : 'keyboardDidShow', () => setKeyboardShown(true));
    const hide = Keyboard.addListener(ios ? 'keyboardWillHide' : 'keyboardDidHide', () => setKeyboardShown(false));
    return () => {
      show.remove();
      hide.remove();
    };
  }, []);

  useEffect(() => {
    useAgentStore.getState().load().catch(() => undefined);
    useMenuStore.getState().load().catch(() => undefined);
    useSessionStore.getState().refresh();
    useOverviewStore.getState().load().catch(() => undefined);
  }, []);

  // Checked again on every return, so the card goes away once a model is set up. Null until first known.
  const [modelMissing, setModelMissing] = useState<boolean | null>(null);
  // The full-page guide, once per server while the app runs; skipping it leaves the setup card, which reopens it.
  const [guideOpen, setGuideOpen] = useState(false);
  useEffect(() => {
    if (modelMissing && !guidedServers.has(serverId)) {
      guidedServers.add(serverId);
      setGuideOpen(true);
    }
  }, [modelMissing, serverId]);
  const closeGuide = () => {
    setGuideOpen(false);
    useAgentStore.getState().load().catch(() => undefined);
    useSessionSettingsStore
      .getState()
      .load(sessionId, useAgentStore.getState().currentId)
      .catch(() => undefined);
    getModels().then(
      state => setModelMissing(!chatModelReady(state)),
      () => undefined,
    );
  };
  useFocusEffect(
    useCallback(() => {
      let live = true;
      getModels().then(
        state => live && setModelMissing(!chatModelReady(state)),
        () => live && setModelMissing(m => m ?? false),
      );
      return () => {
        live = false;
      };
    }, []),
  );

  useEffect(() => {
    useChatStore.getState().setCurrentSession(sessionId);
  }, [sessionId]);

  // The history is kept by the session's Agent: asked before the Agents load, it would come from the default one.
  const agentKnown = !!currentAgentId;
  useEffect(() => {
    if (!isNew && agentKnown) {
      useChatStore.getState().loadHistory(sessionId, useAgentStore.getState().currentId).catch(() => undefined);
    }
  }, [sessionId, isNew, agentKnown]);

  // A reply read aloud belongs to its chat; it stops when the chat changes or closes.
  useEffect(() => () => useSpeechStore.getState().stop(), [sessionId]);

  // Whatever failed to load while the device was out of reach loads once it answers again.
  const recovered = useLinkStore(s => s.recovered);
  const reloadMissed = useRef(() => {});
  reloadMissed.current = () => {
    const agents = useAgentStore.getState().load().catch(() => undefined);
    useMenuStore.getState().load().catch(() => undefined);
    useSessionStore.getState().refresh();
    useOverviewStore.getState().load().catch(() => undefined);
    getModels().then(state => setModelMissing(!chatModelReady(state)), () => setModelMissing(m => m ?? false));
    agents.then(() => {
      const agentId = useAgentStore.getState().currentId;
      if (!agentId) {
        return;
      }
      useProjectStore.getState().load(sessionId, agentId).catch(() => undefined);
      if (!isNew && !useChatStore.getState().messages[sessionId]?.length) {
        useChatStore.getState().loadHistory(sessionId, agentId).catch(() => undefined);
      }
    });
  };
  useEffect(() => {
    if (recovered) {
      reloadMissed.current();
    }
  }, [recovered]);

  // Uploads are filed under the session they were picked in; never carry them over.
  useEffect(() => {
    useComposerStore.getState().clear();
  }, [sessionId]);

  const loadSettings = useCallback(
    () => useSessionSettingsStore.getState().load(sessionId, useAgentStore.getState().currentId),
    [sessionId],
  );

  useEffect(() => {
    if (currentAgentId) {
      loadSettings().catch(() => undefined);
    }
  }, [loadSettings, currentAgentId]);

  const loadProjects = useCallback(
    () => useProjectStore.getState().load(sessionId, useAgentStore.getState().currentId),
    [sessionId],
  );

  // Until the server answers, or if it fails, the composer shows no folder button.
  useEffect(() => {
    if (currentAgentId) {
      loadProjects().catch(() => undefined);
    }
  }, [loadProjects, currentAgentId]);

  // Back from the model settings, the composer shows the model the chat now runs on.
  useFocusEffect(
    useCallback(() => {
      if (useSessionSettingsStore.getState().bySession[sessionId]) {
        loadSettings().catch(() => undefined);
      }
    }, [sessionId, loadSettings]),
  );

  // A finished reply may have titled a new session or produced artifacts.
  const wasReplying = useRef(replying);
  useEffect(() => {
    const now = replying.split('\n');
    if (wasReplying.current && wasReplying.current.split('\n').some(id => !now.includes(id))) {
      useSessionStore.getState().refresh();
      useOverviewStore.getState().load().catch(() => undefined);
    }
    wasReplying.current = replying;
  }, [replying]);

  const refreshDrawer = useCallback(() => {
    useMenuStore.getState().load().catch(() => undefined);
    useSessionStore.getState().refresh();
    useOverviewStore.getState().load().catch(() => undefined);
  }, []);
  const openDrawer = useCallback(
    (view: DrawerView) => {
      // Blur, don't only dismiss: on Android a still-focused box reopens the keyboard when the drawer leaves.
      dock.current?.blur();
      if (wide) {
        useLayoutStore.getState().toggleSidebar(view);
        return;
      }
      setDrawerView(view);
      setDrawerNested(false);
      setDrawerOpen(true);
      refreshDrawer();
    },
    [refreshDrawer, wide],
  );
  const closeDrawer = useCallback(() => setDrawerOpen(false), []);
  useEffect(() => {
    if (wide) {
      setDrawerOpen(false);
    }
  }, [wide]);

  // Conversations visited in this screen, so back returns to the previous one before leaving the app.
  const visited = useRef<{sessionId: string; agentId: string | null}[]>([]);
  const goingBack = useRef(false);
  const shownRef = useRef({sessionId, isNew: !!isNew, agentId: currentAgentId});
  const emptyRef = useRef(true);
  useEffect(() => {
    const prev = shownRef.current;
    if (prev.sessionId !== sessionId) {
      // A blank new chat left behind holds nothing to come back to.
      const blank = prev.isNew && emptyRef.current;
      const top = visited.current[visited.current.length - 1];
      if (!goingBack.current && !blank && top?.sessionId !== prev.sessionId) {
        visited.current = [...visited.current, {sessionId: prev.sessionId, agentId: prev.agentId}].slice(-HISTORY_MAX);
      }
      goingBack.current = false;
    }
    shownRef.current = {sessionId, isNew: !!isNew, agentId: useAgentStore.getState().currentId};
  }, [sessionId, isNew]);

  // An existing conversation always speaks as the Agent it belongs to, however it was reached.
  const sessionAgentId = useSessionStore(s =>
    isNew ? undefined : s.sessions.find(x => x.session_id === sessionId)?.agent?.id,
  );
  const sessionAgentKnown = useAgentStore(s => !!sessionAgentId && s.agents.some(a => a.id === sessionAgentId));
  useEffect(() => {
    if (sessionAgentId && sessionAgentKnown) {
      useAgentStore.getState().select(sessionAgentId);
      shownRef.current = {...shownRef.current, agentId: sessionAgentId};
    }
  }, [sessionAgentId, sessionAgentKnown]);

  useFocusEffect(
    useCallback(() => {
      const sub = BackHandler.addEventListener('hardwareBackPress', () => {
        const prev = visited.current[visited.current.length - 1];
        if (!prev) {
          return false;
        }
        visited.current = visited.current.slice(0, -1);
        goingBack.current = true;
        const owner =
          useSessionStore.getState().sessions.find(s => s.session_id === prev.sessionId)?.agent?.id ?? prev.agentId;
        if (owner) {
          useAgentStore.getState().select(owner);
        }
        setDraft('');
        navigation.setParams({sessionId: prev.sessionId, isNew: false});
        return true;
      });
      return () => sub.remove();
    }, [navigation]),
  );

  const forgetSession = useCallback((id: string) => {
    visited.current = visited.current.filter(v => v.sessionId !== id);
  }, []);

  /** null leaves the new chat in the Agent's own workspace, without asking the server. */
  const openNewChat = useCallback(
    (space: Space | null) => {
      setDrawerOpen(false);
      setDraft('');
      const id = newSessionId();
      if (space) {
        useProjectStore
          .getState()
          .startIn(id, useAgentStore.getState().currentId, space)
          .catch(e => showToast(trf('composer_ws_switch_failed', {error: errorText(e)})));
      }
      navigation.setParams({sessionId: id, isNew: true});
    },
    [navigation],
  );

  // A new chat keeps working in the project the current one is in.
  const inherited = remote ? projects?.current : null;
  const startNewChat = useCallback(() => openNewChat(inherited ?? null), [openNewChat, inherited]);

  const openSession = useCallback(
    (session: SessionItem) => {
      setDrawerOpen(false);
      if (session.agent?.id) {
        useAgentStore.getState().select(session.agent.id);
      }
      navigation.setParams({sessionId: session.session_id, isNew: false});
    },
    [navigation],
  );

  const goTo = useCallback(
    (target: DrawerRoute) => {
      dock.current?.blur();
      setDrawerOpen(false);
      navigation.navigate(target);
    },
    [navigation],
  );

  const openMenuFile = useCallback((file: ChatFile) => {
    dock.current?.blur();
    setDrawerOpen(false);
    openFile(file);
  }, []);

  const openLink = useCallback(
    (label: string, url: string, external: boolean) => {
      dock.current?.blur();
      setDrawerOpen(false);
      if (external) {
        openWebPage(serverUrl(url), label);
        return;
      }
      navigation.navigate('FilePreview', {file: linkAsPage(label, url)});
    },
    [navigation],
  );

  useEffect(() => {
    useLayoutStore.setState({
      chat: {
        newChat: startNewChat,
        newChatIn: openNewChat,
        openSession,
        sessionActions: setActingSession,
        openFile: openMenuFile,
        openLink,
        switchServer: () => setServerSheetOpen(true),
      },
    });
  }, [startNewChat, openNewChat, openSession, openMenuFile, openLink]);
  useEffect(() => () => useLayoutStore.setState({chat: null}), []);
  useEffect(() => useLayoutStore.setState({sessionId}), [sessionId]);

  const startTeamChat = useCallback(
    async (owner: string, members: string[]) => {
      setTeamSheetOpen(false);
      const sid = newSessionId();
      try {
        await useSessionSettingsStore.getState().setMembers(sid, owner, members);
      } catch (e) {
        showToast(trf('chat_team_create_failed', {error: errorText(e)}));
        return;
      }
      if (owner !== useAgentStore.getState().currentId) {
        useAgentStore.getState().select(owner);
      }
      setDraft('');
      navigation.setParams({sessionId: sid, isNew: true});
    },
    [navigation],
  );

  const switchAgent = useCallback(
    (agentId: string) => {
      setAgentSheetOpen(false);
      if (agentId === useAgentStore.getState().currentId) {
        startNewChat();
        return;
      }
      // The project record belongs to the Agent left behind, so the new one starts on its own.
      useAgentStore.getState().select(agentId);
      openNewChat(null);
    },
    [startNewChat, openNewChat],
  );

  const list = useRef<FlatList<ChatMessage>>(null);
  const offsetRef = useRef(0);
  const [holding, setHolding] = useState(false);
  const holdingRef = useRef(false);
  const shiftList = useCallback((dy: number, newest: boolean) => {
    if (newest && holdingRef.current) {
      return;
    }
    const next = Math.max(0, offsetRef.current + dy);
    offsetRef.current = next;
    list.current?.scrollToOffset({offset: next, animated: false});
  }, []);
  // While a message opens or closes something, the row above it holds still and the message grows downwards.
  const [heldRow, setHeldRow] = useState<number | null>(null);
  const heldRef = useRef<number | null>(null);
  const pinApply = useRef<(() => void) | null>(null);
  const pinTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const dataRef = useRef<ChatMessage[]>([]);
  const pinRow = useCallback((id: string, apply: () => void) => {
    const above = dataRef.current.findIndex(m => m.id === id) + 1;
    if (above <= 0 || above >= dataRef.current.length) {
      return false;
    }
    clearTimeout(pinTimer.current);
    pinTimer.current = setTimeout(() => {
      heldRef.current = null;
      setHeldRow(null);
    }, PIN_MS);
    if (heldRef.current === above) {
      apply();
      return true;
    }
    pinApply.current = apply;
    heldRef.current = above;
    setHeldRow(above);
    return true;
  }, []);
  // The toggle waits for the hold to reach the list, or the first frame would still move.
  useEffect(() => {
    const apply = pinApply.current;
    pinApply.current = null;
    apply?.();
  }, [heldRow]);
  useEffect(() => () => clearTimeout(pinTimer.current), []);
  // A conversation shorter than the screen sits at its top (flex-end, inverted), so the newest row moves
  // up as it grows. Keeping that row in place would scroll the page away and animate it back every chunk.
  const [overflowing, setOverflowing] = useState(false);
  const listHeight = useRef(0);
  const contentHeight = useRef(0);
  const checkOverflow = useCallback(() => setOverflowing(contentHeight.current > listHeight.current + 1), []);
  const onListLayout = useCallback(
    (e: LayoutChangeEvent) => {
      listHeight.current = e.nativeEvent.layout.height;
      checkOverflow();
    },
    [checkOverflow],
  );
  const onListContentSize = useCallback(
    (_w: number, h: number) => {
      contentHeight.current = h;
      checkOverflow();
    },
    [checkOverflow],
  );
  // The list is inverted, so its bottom is offset 0; wait a frame for the new bubble to be laid out.
  const toBottom = useCallback(() => {
    requestAnimationFrame(() => list.current?.scrollToOffset({offset: 0, animated: true}));
  }, []);

  // Scrolled up to read: the reply keeps growing below without moving the page, and a button leads back.
  const [away, setAway] = useState(false);
  const [unread, setUnread] = useState(false);
  const awayRef = useRef(false);
  const onListScroll = useCallback((e: NativeSyntheticEvent<NativeScrollEvent>) => {
    offsetRef.current = e.nativeEvent.contentOffset.y;
    const hold = e.nativeEvent.contentOffset.y > FOLLOW_PX;
    if (hold !== holdingRef.current) {
      holdingRef.current = hold;
      setHolding(hold);
    }
    const next = e.nativeEvent.contentOffset.y > AWAY_PX;
    if (next !== awayRef.current) {
      awayRef.current = next;
      setAway(next);
      if (!next) {
        setUnread(false);
      }
    }
  }, []);
  useEffect(() => {
    awayRef.current = false;
    offsetRef.current = 0;
    holdingRef.current = false;
    setHolding(false);
    setAway(false);
    setUnread(false);
  }, [sessionId]);
  const tail = messages[messages.length - 1];
  const tailKey = tail ? `${tail.id}:${tail.content.length}:${tail.steps?.length ?? 0}:${tail.files?.length ?? 0}` : '';
  useEffect(() => {
    if (awayRef.current && tailKey) {
      setUnread(true);
    }
  }, [tailKey]);

  const send = useCallback(
    (text: string, voice?: {replaceId: string; url?: string}) => {
      const chat = useChatStore.getState();
      // The store would drop this one silently.
      const own = !!chat.active[sessionId];
      if (own || Object.keys(chat.active).length >= MAX_REPLYING) {
        if (voice) {
          chat.removeMessage(sessionId, voice.replaceId);
        }
        showToast(own ? tr('chat_busy_wait') : trf('chat_too_many_replying', {n: MAX_REPLYING}));
        return false;
      }
      const files = useComposerStore.getState().take();
      chat
        .send(sessionId, text, useAgentStore.getState().currentId, {
          attachments: files,
          voice: !!voice,
          voiceUrl: voice?.url,
          replaceId: voice?.replaceId,
        })
        .catch(() => undefined);
      toBottom();
      return true;
    },
    [sessionId, toBottom],
  );
  const sendText = useCallback((text: string) => send(text), [send]);

  const steer = async () => {
    if (steering || !useChatStore.getState().active[sessionId]?.requestId) {
      return;
    }
    setSteering(true);
    try {
      const result = await steerSession(sessionId, draft.trim(), agentParam(currentAgentId));
      if (useChatStore.getState().currentSessionId === sessionId && useServerStore.getState().activeId === serverId) {
        showToast(result.inline_reply);
        if (result.steered) {
          setDraft(current => current === draft ? '' : current);
        }
      }
    } catch (e) {
      showToast(trf('chat_action_failed', {error: errorText(e)}));
    } finally {
      setSteering(false);
    }
  };

  // Only a reply on screen sends the next waiting message; one that ends out of sight pauses its list.
  useFocusEffect(
    useCallback(() => {
      const queue = useMessageQueueStore.getState();
      queue.setViewing(sessionId);
      return () => {
        if (useMessageQueueStore.getState().viewing === sessionId) {
          queue.setViewing(null);
        }
      };
    }, [sessionId]),
  );
  useEffect(() => onQueuedSend(sid => sid === sessionId && toBottom()), [sessionId, toBottom]);

  /** A message written while the reply runs waits for it; the commands the server answers at once do not. */
  const queueText = (text: string) => {
    if (/^\/cancel$/i.test(text) && !attachments.length) {
      useChatStore.getState().cancel(sessionId).catch(() => undefined);
      return true;
    }
    if (/^\/steer(\s|$)/i.test(text)) {
      if (canSteerDraft(text)) {
        steer();
      }
      return false;
    }
    if (attachments.some(a => a.status === 'uploading')) {
      showToast(tr('queue_uploading'));
      return false;
    }
    const queue = useMessageQueueStore.getState();
    if (queue.isFull(sessionId)) {
      showToast(trf('queue_full', {n: MESSAGE_QUEUE_MAX}));
      return false;
    }
    const files = useComposerStore.getState().take();
    if (!text && !files.length) {
      return false;
    }
    return queue.enqueue(sessionId, text, files);
  };

  const editQueued = (item: QueuedMessage) => {
    if (draft.trim() || attachments.length) {
      showToast(tr('queue_edit_busy'));
      return;
    }
    const taken = useMessageQueueStore.getState().take(sessionId, item.id);
    if (!taken) {
      return;
    }
    setDraft(taken.text);
    useComposerStore.getState().restore(taken.attachments);
    dock.current?.focus();
  };
  const [queueHeight, setQueueHeight] = useState(0);
  // Android takes no touches outside a parent's bounds: the list never grows past the space above the composer.
  const [bodyHeight, setBodyHeight] = useState(0);
  const queueShown = useMessageQueueStore(s => !!s.queues[sessionId]?.items.length);

  const pickExample = useCallback((text: string) => {
    setDraft(text);
    dock.current?.focus();
  }, []);

  // Who `@` can address: only a shared conversation has anyone besides its owner.
  const roster = useMemo<AgentBadge[]>(
    () => (team && team.members.length ? [team.owner, ...team.members.filter(m => m.available !== false)] : []),
    [team],
  );
  const searchFiles = useCallback(
    async (q: string) =>
      (await searchWorkspace(q, sessionId, agentParam(useAgentStore.getState().currentId))).results ?? [],
    [sessionId],
  );
  const pickFile = useCallback((hit: WorkspaceHit) => {
    useComposerStore.getState().addRef(hit.path, hit.name);
  }, []);

  const sendVoice = useCallback(
    async (rec: Recording | LiveVoice) => {
      const chat = useChatStore.getState();
      const placeholder = chat.addTranscribing(sessionId);
      toBottom();
      try {
        const res = await (rec instanceof LiveVoice
          ? rec.result()
          : transcribeVoice(rec, agentParam(useAgentStore.getState().currentId)));
        const text = res.text?.trim();
        if (text) {
          send(text, {replaceId: placeholder, url: res.audio_url});
          return;
        }
        chat.removeMessage(sessionId, placeholder);
        showToast(tr('voice_not_heard'));
      } catch (e) {
        chat.removeMessage(sessionId, placeholder);
        showToast(trf('voice_failed', {error: errorText(e)}));
      }
    },
    [sessionId, send, toBottom],
  );
  const transcribing = useMemo(() => messages.some(m => m.transcribing), [messages]);

  const pick = useCallback(
    (source: AttachSource) => {
      setAttachOpen(false);
      setTimeout(async () => {
        try {
          let files;
          if (source === 'photos') {
            files = await pickPhotos();
          } else if (source === 'camera') {
            files = await takePhoto();
          } else {
            files = await pickDocuments();
          }
          if (!files.length) {
            return;
          }
          const skipped = useComposerStore
            .getState()
            .add(files, sessionId, useAgentStore.getState().currentId);
          if (skipped) {
            showToast(trf('chat_attach_skipped', {max: MAX_ATTACHMENTS, n: skipped}));
          }
        } catch (e) {
          showToast(errorText(e));
        }
      }, SHEET_DISMISS_MS);
    },
    [sessionId],
  );

  // What another app shared here goes into the composer of the chat on screen, a new one on a cold
  // start, for the user to say what to do with it: whatever covers the composer gives way.
  const incoming = useIncomingShare(s => s.files.length > 0 || !!s.text);
  useEffect(() => {
    if (!incoming) {
      return;
    }
    const {files, text} = takeIncomingShare();
    if (!navigation.isFocused()) {
      navigation.popToTop();
    }
    setDrawerOpen(false);
    setAttachOpen(false);
    setModelOpen(false);
    setPermissionOpen(false);
    setWorkspaceOpen(false);
    setNewProjectOpen(false);
    setAgentSheetOpen(false);
    setServerSheetOpen(false);
    setTeamSheetOpen(false);
    setSessionOpen(false);
    setTimeout(() => dock.current?.focus(), SHEET_DISMISS_MS);
    if (text) {
      setDraft(d => (d ? `${d}\n${text}` : text));
    }
    if (files.length) {
      const skipped = useComposerStore.getState().add(files, sessionId, useAgentStore.getState().currentId);
      if (skipped) {
        showToast(trf('chat_attach_skipped', {max: MAX_ATTACHMENTS, n: skipped}));
      }
    }
  }, [incoming, sessionId, navigation]);

  const optimize = useCallback(async () => {
    const input = draft.trim();
    if (!input) {
      return;
    }
    setOptimizing(true);
    try {
      const context = messages
        .filter(m => m.content)
        .slice(-OPTIMIZE_CONTEXT)
        .map(m => ({role: m.role, content: m.content.slice(0, 200)}));
      const res = await optimizePrompt(input, context);
      const optimized = res.optimized?.trim();
      if (optimized) {
        setDraft(optimized);
        setAttachOpen(false);
      } else {
        showToast(tr('composer_optimize_noop'));
      }
    } catch (e) {
      showToast(trf('composer_optimize_failed', {error: errorText(e)}));
    } finally {
      setOptimizing(false);
    }
  }, [draft, messages]);

  // Vendors and models may have changed since the settings were read, so they are read again.
  const openSettingsSheet = useCallback(
    (open: (v: boolean) => void) => {
      open(true);
      const cached = !!useSessionSettingsStore.getState().bySession[sessionId];
      loadSettings().catch(e => {
        if (!cached) {
          open(false);
          showToast(trf('session_settings_load_failed', {error: errorText(e)}));
        }
      });
    },
    [sessionId, loadSettings],
  );

  const selectModel = useCallback(
    (choice: {provider: string; model: string} | null) => {
      setModelOpen(false);
      useSessionSettingsStore
        .getState()
        .setModel(sessionId, useAgentStore.getState().currentId, choice)
        .catch(e => showToast(trf('composer_model_switch_failed', {error: errorText(e)})));
    },
    [sessionId],
  );

  const selectPermission = useCallback(
    (mode: PermissionMode | null) => {
      setPermissionOpen(false);
      useSessionSettingsStore
        .getState()
        .setPermission(sessionId, useAgentStore.getState().currentId, mode)
        .catch(e => showToast(trf('composer_perm_switch_failed', {error: errorText(e)})));
    },
    [sessionId],
  );

  // Recent projects may have been opened from another device since they were read.
  const openWorkspace = useCallback(() => {
    setWorkspaceOpen(true);
    loadProjects().catch(() => undefined);
  }, [loadProjects]);

  const selectWorkspace = useCallback(
    (projectDir: string | null) => {
      setWorkspaceOpen(false);
      useProjectStore
        .getState()
        .select(sessionId, useAgentStore.getState().currentId, projectDir)
        .catch(e => showToast(trf('composer_ws_switch_failed', {error: errorText(e)})));
    },
    [sessionId],
  );

  const openNewProject = useCallback(() => {
    setWorkspaceOpen(false);
    setTimeout(() => setNewProjectOpen(true), SHEET_DISMISS_MS);
  }, []);

  const createWorkspace = useCallback(
    async (name: string) => {
      if (!name) {
        throw new Error(tr('composer_ws_name_required'));
      }
      if (/[/\\]/.test(name)) {
        throw new Error(tr('composer_ws_name_no_slash'));
      }
      await useProjectStore.getState().create(sessionId, useAgentStore.getState().currentId, name);
    },
    [sessionId],
  );

  const sessionItem = useCallback((): SessionItem => {
    const found = useSessionStore.getState().sessions.find(s => s.session_id === sessionId);
    const current = useAgentStore.getState().currentId;
    return (
      found ?? {
        session_id: sessionId,
        title: '',
        created_at: 0,
        last_active: 0,
        msg_count: messages.length,
        agent: current ? {id: current, name: ''} : undefined,
      }
    );
  }, [sessionId, messages.length]);

  const fromSessionSheet = useCallback((open: () => void) => {
    setSessionOpen(false);
    setTimeout(open, SHEET_DISMISS_MS);
  }, []);

  const renameSession = useCallback(
    async (title: string) => {
      await useSessionStore.getState().rename(sessionItem(), title.trim());
      showToast(tr('session_renamed'));
    },
    [sessionItem],
  );

  const togglePin = useCallback(() => {
    setSessionOpen(false);
    const item = sessionItem();
    useSessionStore
      .getState()
      .setPinned(item, !item.pinned)
      .then(() => showToast(item.pinned ? tr('session_unpinned') : tr('session_pinned')))
      .catch(e => showToast(trf('common_save_failed_detail', {error: errorText(e)})));
  }, [sessionItem]);

  const deleteSession = useCallback(async () => {
    try {
      await useSessionStore.getState().remove(sessionItem());
      forgetSession(sessionId);
      setDeleteOpen(false);
      startNewChat();
    } catch (e) {
      setDeleteOpen(false);
      showToast(trf('common_delete_failed', {error: errorText(e)}));
    }
  }, [sessionItem, startNewChat, forgetSession, sessionId]);

  // Swiping right anywhere pulls the features drawer out under the finger.
  // It runs as a native gesture so the message list cannot steal a sideways
  // drag; sideways scrollers such as code blocks keep their own drags instead,
  // claiming them over the shared ref in `HorizontalScroll`, which is why that
  // ref is handed down and why this gesture covers the whole screen.
  // Built once: a detector handed a new gesture can stop answering touches, so
  // what decides a touch lives in shared values instead of toggling `enabled`.
  // The callbacks are worklets: only there can a touch be failed outright.
  const drawerRef = useRef<SlideDrawerHandle>(null);
  const swipeGesture = useRef<GestureType | undefined>(undefined);
  const swipeBlocked = useSharedValue(false);
  useEffect(() => {
    swipeBlocked.value = drawerOpen || wide;
  }, [drawerOpen, wide, swipeBlocked]);
  const swipeStart = useCallback(() => {
    dock.current?.blur();
    setDrawerView('menu');
    setDrawerNested(false);
    refreshDrawer();
  }, [refreshDrawer]);
  const swipeMove = useCallback((dx: number) => drawerRef.current?.drag(dx), []);
  const swipeEnd = useCallback((success: boolean, dx: number, vx: number) => {
    // Pan velocity is in px/s; the drawer's fling threshold is px/ms.
    const opened = success ? drawerRef.current?.release(dx, vx / 1000) : drawerRef.current?.release(0, 0);
    setDrawerOpen(!!opened);
  }, []);
  const drawerSwipe = useMemo(
    () =>
      Gesture.Pan()
        .withRef(swipeGesture)
        .activeOffsetX(12)
        .failOffsetX(-12)
        .failOffsetY([-14, 14])
        .onTouchesDown((_e, manager) => {
          'worklet';
          if (swipeBlocked.value) {
            manager.fail();
          }
        })
        .onStart(() => {
          'worklet';
          scheduleOnRN(swipeStart);
        })
        .onUpdate(e => {
          'worklet';
          scheduleOnRN(swipeMove, e.translationX);
        })
        .onEnd((e, success) => {
          'worklet';
          scheduleOnRN(swipeEnd, success, e.translationX, e.velocityX);
        }),
    [swipeBlocked, swipeStart, swipeMove, swipeEnd],
  );

  // Inverted list keeps the newest message pinned to the bottom while streaming.
  const data = useMemo(() => [...messages].reverse(), [messages]);
  dataRef.current = data;
  // A shared conversation names whoever said each reply.
  const shared = teamSize > 0;
  const openContext = useCallback(() => {
    setContextOnly(true);
    setSessionOpen(true);
  }, []);
  // A reply's small button: the question behind it is asked again.
  const retryMessage = useCallback(
    (message: ChatMessage) => {
      useChatStore
        .getState()
        .retry(sessionId, message.id, useAgentStore.getState().currentId)
        .then(result => {
          if (result === 'busy') {
            showToast(
              useChatStore.getState().active[sessionId]
                ? tr('chat_busy_wait')
                : trf('chat_too_many_replying', {n: MAX_REPLYING}),
            );
          } else if (result !== 'ok') {
            showToast(tr('chat_action_unavailable'));
          }
        })
        .catch(e => showToast(trf('chat_action_failed', {error: errorText(e)})));
    },
    [sessionId],
  );
  // A question's small button: it and every later turn go, and its text and files come back to the box.
  const editMessage = useCallback(
    (message: ChatMessage) => {
      useChatStore
        .getState()
        .editMessage(sessionId, message.id, useAgentStore.getState().currentId)
        .then(res => {
          if (res.result === 'busy') {
            showToast(tr('chat_busy_wait'));
          } else if (res.result !== 'ok' || res.text === undefined) {
            showToast(tr('chat_action_unavailable'));
          } else {
            setDraft(res.text);
            if (res.attachments?.length) {
              useComposerStore.getState().restore(res.attachments);
            }
            dock.current?.focus();
          }
        })
        .catch(e => showToast(trf('chat_action_failed', {error: errorText(e)})));
    },
    [sessionId],
  );
  const renderItem = useCallback(
    ({item, index}: {item: ChatMessage; index: number}) => (
      <MessageItem
        message={item}
        sessionId={sessionId}
        labelled={shared}
        newest={index === 0}
        onOpenContext={openContext}
        onRetry={retryMessage}
        onEdit={editMessage}
      />
    ),
    [sessionId, shared, openContext, retryMessage, editMessage],
  );
  const empty = messages.length === 0;
  emptyRef.current = empty;
  // A conversation that exists, or already has teammates, is about itself rather than about who to start one with.
  const showInfo = !empty || teamSize > 0;
  const crew = team && teamSize > 0 ? [team.owner, ...team.members] : null;

  if (guideOpen) {
    return <OnboardingGuide agentId={defaultAgentId || undefined} onDone={closeGuide} />;
  }

  return (
    <DrawerSwipeContext.Provider value={swipeGesture}>
    <GestureDetector gesture={drawerSwipe}>
      <View style={styles.root}>
        <View style={[styles.top, {paddingTop: insets.top + 6}]}>
          <View style={styles.topLeft}>
            <View style={styles.panes}>
              <IconButton label={tr('chat_features')} onPress={() => openDrawer('menu')}>
                <Burger />
              </IconButton>
              <View style={styles.panesDivider} />
              <IconButton icon={faComments} label={tr('chat_session_list')} onPress={() => openDrawer('sessions')} size={15} />
            </View>
          </View>
          <Pressable
            accessibilityRole="button"
            accessibilityLabel={trf(showInfo ? 'chat_info_a11y' : 'chat_agent_a11y', {
              name: agent?.name ?? 'CowAgent',
              team: teamSize ? trf('chat_agent_a11y_team', {n: teamSize}) : '',
            })}
            onPress={() => {
              Keyboard.dismiss();
              if (showInfo) {
                setContextOnly(false);
                setSessionOpen(true);
              } else {
                setAgentSheetOpen(true);
              }
            }}
            style={({pressed}) => [styles.agent, pressed && styles.agentPressed]}>
            {crew ? (
              <AvatarStack agents={crew} defaultId={defaultAgentId} />
            ) : (
              <AgentAvatar agent={agent} isDefault={!agent || agent.id === defaultAgentId} size={24} />
            )}
            <Text style={styles.agentName} numberOfLines={1}>
              {crew ? crew.map(a => a.name).join(tr('chat_names_sep')) : (agent?.name ?? 'CowAgent')}
            </Text>
            <Icon icon={faChevronDown} size={8} color={t.t3} />
          </Pressable>
          <View style={styles.topRight}>
            <InboxBell onPress={() => navigation.navigate('Inbox')} />
            {!empty && (
              <IconButton icon={faPlus} label={tr('session_new')} onPress={startNewChat} size={18} />
            )}
          </View>
        </View>
        <LinkBanner />

        <KeyboardBody style={styles.body} inset={insets.bottom}>
          <PaneWidthProvider width={columnWidth}>
            <View style={styles.body} onLayout={e => setBodyHeight(e.nativeEvent.layout.height)}>
            {empty ? (
              loading || modelMissing === null ? (
                <View style={styles.center}>
                  <ActivityIndicator color={t.t3} />
                </View>
              ) : (
                <View style={[styles.body, styles.column]}>
                  <Intro
                    agent={agent}
                    isDefault={!agent || agent.id === defaultAgentId}
                    onPick={pickExample}
                    onSetupModel={modelMissing ? () => setGuideOpen(true) : undefined}
                  />
                </View>
              )
            ) : (
              <ListPinContext.Provider value={pinRow}>
              <ListShiftContext.Provider value={shiftList}>
                <View style={styles.body}>
                  <FlatList
                    ref={list}
                    inverted
                    data={data}
                    keyExtractor={m => m.id}
                    renderItem={renderItem}
                    contentContainerStyle={[styles.list, styles.column]}
                    keyboardShouldPersistTaps="handled"
                    keyboardDismissMode="on-drag"
                    maintainVisibleContentPosition={
                      heldRow !== null
                        ? {minIndexForVisible: heldRow}
                        : overflowing
                          ? holding
                            ? HOLD_POSITION
                            : FOLLOW_POSITION
                          : undefined
                    }
                    onLayout={onListLayout}
                    onContentSizeChange={onListContentSize}
                    onScroll={onListScroll}
                    scrollEventThrottle={32}
                  />
                  {away && (
                    <Animated.View
                      entering={FadeIn.duration(160)}
                      exiting={FadeOut.duration(120)}
                      style={[
                        styles.toBottom,
                        {right: TO_BOTTOM_RIGHT + (paneWidth - columnWidth) / 2},
                        queueShown && {bottom: TO_BOTTOM_GAP + queueHeight + QUEUE_GAP},
                      ]}>
                      <Pressable
                        accessibilityRole="button"
                        accessibilityLabel={unread ? tr('chat_back_to_latest_unread') : tr('chat_back_to_latest')}
                        onPress={toBottom}
                        hitSlop={8}
                        style={({pressed}) => [styles.toBottomButton, pressed && styles.agentPressed]}>
                        <Icon icon={faArrowDown} size={12} color={t.t2} />
                        {unread && <View style={styles.unreadDot} />}
                      </Pressable>
                    </Animated.View>
                  )}
                </View>
              </ListShiftContext.Provider>
              </ListPinContext.Provider>
            )}
            <MessageQueue
              sessionId={sessionId}
              onEdit={editQueued}
              onLayout={e => setQueueHeight(e.nativeEvent.layout.height)}
              style={[
                styles.queue,
                {
                  left: QUEUE_INSET + (paneWidth - columnWidth) / 2,
                  right: QUEUE_INSET + (paneWidth - columnWidth) / 2,
                },
                bodyHeight > 0 && {maxHeight: Math.max(0, bodyHeight - QUEUE_GAP * 2)},
              ]}
            />
            </View>
            <View style={styles.column}>
              <Dock
                ref={dock}
                text={draft}
                onChangeText={setDraft}
                placeholder={shared ? tr('composer_placeholder_team') : tr('composer_placeholder')}
                busy={busy}
                onSend={sendText}
                onStop={() => {
                  useChatStore.getState().cancel(sessionId).catch(() => undefined);
                }}
                onQueue={queueText}
                onVoice={sendVoice}
                transcribing={transcribing}
                attachments={attachments}
                onRemoveAttachment={id => useComposerStore.getState().remove(id)}
                onRetryAttachment={id =>
                  useComposerStore.getState().retry(id, sessionId, useAgentStore.getState().currentId)
                }
                onOpenAttach={() => setAttachOpen(true)}
                model={modelDisplayName(settings?.model)}
                onOpenModel={() => openSettingsSheet(setModelOpen)}
                permission={settings?.permission.mode}
                onOpenPermission={remote ? () => openSettingsSheet(setPermissionOpen) : undefined}
                project={remote ? projects?.current?.name ?? null : null}
                onOpenWorkspace={remote && projects ? openWorkspace : undefined}
                roster={roster}
                defaultAgentId={defaultAgentId}
                searchFiles={searchFiles}
                onPickFile={pickFile}
              />
              {SHOW_AI_NOTICE && <Text style={styles.aiNotice}>{tr('chat_ai_notice')}</Text>}
            </View>
          </PaneWidthProvider>
          {(Platform.OS === 'ios' || !keyboardShown) && <View style={{height: insets.bottom}} />}
        </KeyboardBody>

        <VoiceOverlay />
        <ToastHost bottom={insets.bottom + 150} />

        {!wide && (
          <SlideDrawer ref={drawerRef} open={drawerOpen} onClose={closeDrawer}>
            <DrawerMenu
              view={drawerView}
              nested={drawerNested}
              open={drawerOpen}
              onViewChange={view => {
                setDrawerView(view);
                setDrawerNested(view === 'sessions');
              }}
              currentSessionId={sessionId}
              onNewChat={startNewChat}
              onNewChatIn={openNewChat}
              onOpenSession={openSession}
              onSessionActions={setActingSession}
              onNavigate={goTo}
              onOpenFile={openMenuFile}
              onOpenLink={openLink}
              onSwitchServer={() => {
                setDrawerOpen(false);
                setServerSheetOpen(true);
              }}
            />
          </SlideDrawer>
        )}

        <ServerSheet
          visible={serverSheetOpen}
          onClose={() => setServerSheetOpen(false)}
          onManage={() => navigation.navigate('Devices')}
        />

        <TeamChatSheet visible={teamSheetOpen} onClose={() => setTeamSheetOpen(false)} onStart={startTeamChat} />

        <AgentSheet
          visible={agentSheetOpen}
          onClose={() => setAgentSheetOpen(false)}
          onSelect={switchAgent}
          onTeamChat={() => {
            setAgentSheetOpen(false);
            setTimeout(() => setTeamSheetOpen(true), SHEET_DISMISS_MS);
          }}
          onManage={() => {
            setAgentSheetOpen(false);
            navigation.navigate('Agents');
          }}
        />
        <AttachSheet
          visible={attachOpen}
          onClose={() => setAttachOpen(false)}
          onPick={pick}
          canTakePhoto={canTakePhoto}
          remaining={MAX_ATTACHMENTS - attachments.length}
          canOptimize={draft.trim().length > 0}
          optimizing={optimizing}
          onOptimize={optimize}
        />
        <ModelSheet
          visible={modelOpen}
          onClose={() => setModelOpen(false)}
          settings={settings}
          onSelect={selectModel}
        />
        <PermissionSheet
          visible={permissionOpen}
          onClose={() => setPermissionOpen(false)}
          settings={settings}
          onSelect={selectPermission}
        />
        <WorkspaceSheet
          visible={workspaceOpen}
          onClose={() => setWorkspaceOpen(false)}
          state={projects}
          withProjects={remote}
          onSelect={selectWorkspace}
          onNew={openNewProject}
        />
        <FieldSheet
          visible={newProjectOpen}
          title={tr('composer_ws_new_title')}
          placeholder={tr('composer_ws_new_placeholder')}
          hint={projects ? trf('composer_ws_new_hint', {root: projects.projects_root}) : undefined}
          describe={v => (/[/\\]/.test(v) ? {text: tr('composer_ws_name_no_slash'), tone: 'danger'} : null)}
          allowEmpty={false}
          submitLabel={tr('composer_ws_create')}
          onSubmit={createWorkspace}
          onClose={() => setNewProjectOpen(false)}
        />
        <SessionSheet
          visible={sessionOpen}
          onClose={() => setSessionOpen(false)}
          title={contextOnly ? tr('session_ctx_title') : sessionItem().title || tr('session_untitled')}
          contextOnly={contextOnly}
          sessionId={sessionId}
          agentId={currentAgentId}
          isNew={!!isNew && empty}
          replying={busy}
          pinned={pinned}
          onTogglePin={togglePin}
          onRename={() => fromSessionSheet(() => setRenameOpen(true))}
          onDelete={() => fromSessionSheet(() => setDeleteOpen(true))}
        />
        <SessionActions
          session={actingSession}
          onClose={() => setActingSession(null)}
          onDeleted={s => {
            forgetSession(s.session_id);
            if (s.session_id === sessionId) {
              startNewChat();
            }
          }}
        />
        <FieldSheet
          visible={renameOpen}
          title={tr('session_rename_title')}
          initial={sessionItem().title}
          placeholder={tr('session_title_placeholder')}
          onSubmit={renameSession}
          onClose={() => setRenameOpen(false)}
        />
        <ConfirmSheet
          visible={deleteOpen}
          title={tr('session_delete_title')}
          message={
            (settings?.team?.members.length ?? 0) > 0 ? tr('session_delete_team_msg') : tr('session_delete_msg')
          }
          confirmLabel={tr('common_delete')}
          danger
          onConfirm={deleteSession}
          onClose={() => setDeleteOpen(false)}
        />
      </View>
    </GestureDetector>
    </DrawerSwipeContext.Provider>
  );
}

const useStyles = makeStyles(t => ({
  root: {flex: 1, backgroundColor: t.bg0},
  top: {
    flexDirection: 'row',
    alignItems: 'center',
    justifyContent: 'space-between',
    gap: 8,
    paddingHorizontal: 12,
    paddingBottom: 8,
  },
  // Equal-width sides keep the agent pill on the true centre line.
  topLeft: {flex: 1, flexBasis: 0, flexDirection: 'row', alignItems: 'center'},
  panes: {
    flexDirection: 'row',
    alignItems: 'center',
    borderRadius: radius.sm,
    borderWidth: 1,
    borderColor: t.line1,
  },
  panesDivider: {width: 1, height: 16, backgroundColor: t.line1},
  topRight: {flex: 1, flexBasis: 0, flexDirection: 'row', alignItems: 'center', justifyContent: 'flex-end', gap: 4},
  agent: {
    flexDirection: 'row',
    alignItems: 'center',
    gap: 8,
    flexShrink: 1,
    maxWidth: '54%',
    paddingLeft: 4,
    paddingRight: 12,
    paddingVertical: 4,
    borderRadius: 999,
    backgroundColor: t.bg2,
  },
  agentPressed: {backgroundColor: t.bg3},
  stack: {flexDirection: 'row', alignItems: 'center'},
  stackItem: {borderRadius: 9, borderWidth: 1.5, borderColor: t.bg2, overflow: 'hidden', backgroundColor: t.bg2},
  stackOverlap: {marginLeft: -9},
  stackMore: {
    width: 24,
    height: 24,
    borderRadius: 8,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.bg3,
  },
  stackMoreText: {fontSize: 10, fontWeight: '600', color: t.t2, fontVariant: ['tabular-nums']},
  agentName: {fontSize: 15, fontWeight: '500', letterSpacing: -0.2, color: t.t1, flexShrink: 1},
  body: {flex: 1},
  column: {width: '100%', maxWidth: CHAT_WIDTH, alignSelf: 'center'},
  aiNotice: {fontSize: 11, lineHeight: 14, color: t.t3, textAlign: 'center', paddingBottom: 6},
  center: {flex: 1, alignItems: 'center', justifyContent: 'center'},
  // The list is inverted: flex-end is the visual top, so a short conversation starts there.
  list: {flexGrow: 1, justifyContent: 'flex-end', paddingTop: 20, paddingBottom: 8},
  toBottom: {position: 'absolute', bottom: TO_BOTTOM_GAP},
  queue: {position: 'absolute', bottom: QUEUE_GAP},
  // No elevation: Android draws a fading elevated circle's shadow as a jagged polygon.
  toBottomButton: {
    width: 32,
    height: 32,
    borderRadius: 16,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.isDark ? t.bg2 : t.bg0,
    borderWidth: 1,
    borderColor: t.line2,
    shadowColor: '#000',
    shadowOpacity: t.isDark ? 0 : 0.08,
    shadowRadius: 8,
    shadowOffset: {width: 0, height: 2},
  },
  unreadDot: {
    position: 'absolute',
    top: 3,
    right: 3,
    width: 8,
    height: 8,
    borderRadius: 4,
    backgroundColor: t.green,
    borderWidth: 1.5,
    borderColor: t.isDark ? t.bg2 : t.bg0,
  },
  bellCount: {
    position: 'absolute',
    top: 1,
    right: 0,
    minWidth: 16,
    height: 16,
    paddingHorizontal: 4,
    borderRadius: 8,
    alignItems: 'center',
    justifyContent: 'center',
    backgroundColor: t.danger,
    borderWidth: 1.5,
    borderColor: t.bg0,
  },
  bellCountText: {fontSize: 9, lineHeight: 11, fontWeight: '700', color: '#FFFFFF', fontVariant: ['tabular-nums']},
}));

/** Only with background tasks on, as on the console: one count for approvals waiting and results not yet seen. */
function InboxBell({onPress}: {onPress: () => void}) {
  const t = useTheme();
  const styles = useStyles();
  const enabled = useTaskInboxStore(s => s.enabled);
  const total = useTaskInboxStore(s => s.pending + s.unread);
  if (!enabled) {
    return null;
  }
  return (
    <IconButton label={trf('inbox_a11y', {n: total})} onPress={onPress}>
      <Icon icon={faInbox} size={16} color={t.t2} />
      {total > 0 && (
        <View style={styles.bellCount}>
          <Text style={styles.bellCountText}>{total > 99 ? '99+' : total}</Text>
        </View>
      )}
    </IconButton>
  );
}

const STACK_MAX = 3;

/** Overlapping faces for a shared conversation: owner first, then teammates. */
function AvatarStack({agents, defaultId}: {agents: AgentBadge[]; defaultId: string | null}) {
  const styles = useStyles();
  const shown = agents.slice(0, STACK_MAX);
  const rest = agents.length - shown.length;
  return (
    <View style={styles.stack}>
      {shown.map((a, i) => (
        <View key={a.id} style={[styles.stackItem, i > 0 && styles.stackOverlap, {zIndex: STACK_MAX - i}]}>
          <AgentAvatar agent={a} isDefault={a.id === defaultId} size={24} />
        </View>
      ))}
      {rest > 0 && (
        <View style={[styles.stackItem, styles.stackOverlap]}>
          <View style={styles.stackMore}>
            <Text style={styles.stackMoreText}>+{rest}</Text>
          </View>
        </View>
      )}
    </View>
  );
}
