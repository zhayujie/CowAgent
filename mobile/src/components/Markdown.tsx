import {faCopy} from '@fortawesome/free-regular-svg-icons';
import React, {
  cloneElement,
  Fragment,
  isValidElement,
  memo,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from 'react';
import {
  Image,
  Platform,
  Pressable,
  ScrollView,
  StyleSheet,
  Text,
  View,
  type ImageStyle,
  type TextProps,
  type TextStyle,
  type ViewStyle,
} from 'react-native';
import {Renderer, useMarkdown, type MarkedStyles} from 'react-native-marked';
import {
  type ChatFile,
  codeFilePath,
  fileBaseName,
  fileFromImageRef,
  rawUrlOf,
  splitFilePaths,
} from '../files/chatFile';
import {openFileRef, openLink, useImageViewer} from '../files/openFile';
import {tr, trf} from '../i18n';
import {usePaneWidth} from '../theme/layout';
import type {Palette} from '../theme/palette';
import {useTheme} from '../theme/theme';
import {languageOf} from '../utils/highlight';
import {copyText} from '../utils/clipboard';
import {MathTokenizer} from '../utils/mathTokenizer';
import {CodeText} from './CodeText';
import {FileSheet} from './FileViews';
import {Icon} from './Icon';
import {MathSvg, type MathStyle} from './MathSvg';
import {showToast} from './Toast';

const MONO = Platform.select({ios: 'Menlo', default: 'monospace'});
// Web preview renders inside a phone-sized frame (see web/index.html).
// Horizontal padding of the message column (and the scrollbar on web).
const COLUMN_INSET = 18 * 2;
const MIN_COL_WIDTH = 110;
const INLINE_BOX_PAD = 5;
// A box cannot wrap, and a list marker or the punctuation after it needs room on the same line;
// a box near a full line has no line it fits on, so Android leaves it past the edge.
const INLINE_BOX_MAX_SHARE = 0.6;

/** Rough width of a monospace run: wide (CJK) glyphs take about twice a narrow one. */
function monoWidth(text: string, fontSize: number): number {
  let width = 0;
  for (const ch of text) {
    width += /[\u1100-\uffef]/.test(ch) ? fontSize : fontSize * 0.62;
  }
  return width;
}

/**
 * Tables scroll sideways, so a drag that starts as a text selection in a cell is taken over by
 * the scroll and the system magnifier never hears the touch end, staying on screen. The copy
 * button under the reply still copies the table.
 */
function unselectable(nodes: ReactNode[]): ReactNode[] {
  return nodes.map(node =>
    isValidElement<TextProps>(node) && node.type === Text ? cloneElement(node, {selectable: false}) : node,
  );
}

// The stock renderer sizes every column at ~43% of the window width, which hides
// most columns off-screen; fit columns to the message column and scroll only when needed.
class ChatRenderer extends Renderer {
  constructor(
    private contentWidth: number,
    private t: Palette,
    private math: MathStyle,
    private onLink?: (href: string) => boolean,
    private canSelect = true,
  ) {
    super({selectable: canSelect});
  }

  private follow(href: string) {
    if (!this.onLink?.(href)) {
      openLink(href);
    }
  }

  text(text: string | ReactNode[], textStyle?: TextStyle): ReactNode {
    const parts = typeof text === 'string' ? splitFilePaths(text) : null;
    if (!parts) {
      return super.text(text, textStyle);
    }
    const {t} = this;
    return (
      <Text key={this.getKey()} selectable={this.canSelect} style={textStyle}>
        {parts.map((p, i) =>
          typeof p === 'string' ? (
            p
          ) : (
            <Text
              key={`f${i}`}
              accessibilityRole="link"
              accessibilityLabel={trf('file_open_named', {path: p.path})}
              onPress={() => openFileRef(p.path)}
              style={[styles.fileChip, {color: t.accent}]}>
              {fileBaseName(p.path)}
            </Text>
          ),
        )}
      </Text>
    );
  }

  code(text: string, language?: string, containerStyle?: ViewStyle, textStyle?: TextStyle): ReactNode {
    if (language === 'math-inline' || language === 'math-display') {
      const display = language === 'math-display';
      // A display block arrives as its own top-level token and may take the column
      // width to center in. An inline formula rides inside a text run: it goes in a
      // `Text` so the line lays it out, but must not claim a line of its own.
      return display ? (
        <View key={this.getKey()} style={styles.mathBlock}>
          <MathSvg tex={text} display style={this.math} width={this.contentWidth} />
        </View>
      ) : (
        <Text key={this.getKey()}>
          <MathSvg tex={text} display={false} style={this.math} width={this.contentWidth} />
        </Text>
      );
    }
    return (
      <CodeBlock
        key={this.getKey()}
        code={text}
        language={language}
        boxStyle={containerStyle}
        textStyle={textStyle}
        selectable={this.canSelect}
      />
    );
  }

  codespan(text: string, codeStyle?: TextStyle): ReactNode {
    const path = codeFilePath(text);
    // Text spans can only paint square tints, so the tint goes on a rounded box when the code fits one.
    const {backgroundColor, ...glyphs} = StyleSheet.flatten(codeStyle) ?? {};
    if (!path) {
      // Android rests an inline box on the baseline; the nudge puts its text back on the line.
      const fits =
        !text.includes('\n') &&
        monoWidth(text, glyphs.fontSize ?? 13) + INLINE_BOX_PAD * 2 <= this.contentWidth * INLINE_BOX_MAX_SHARE;
      if (fits) {
        return (
          <View key={this.getKey()} style={[styles.inlineCode, {backgroundColor, maxWidth: this.contentWidth}]}>
            <Text style={[glyphs, styles.inlineCodeText]}>{text}</Text>
          </View>
        );
      }
      // Code too long for a box keeps its tint as a square span and wraps with the text.
      return (
        <Text key={this.getKey()} selectable={this.canSelect} style={[glyphs, {backgroundColor}]}>
          {text}
        </Text>
      );
    }
    return (
      <Text
        key={this.getKey()}
        selectable={this.canSelect}
        accessibilityRole="link"
        accessibilityLabel={trf('file_open_named', {path})}
        onPress={() => openFileRef(path)}
        style={[glyphs, styles.codeLink, {color: this.t.accent}]}>
        {text}
      </Text>
    );
  }

  link(children: string | ReactNode[], href: string, linkStyle?: TextStyle): ReactNode {
    return (
      <Text
        key={this.getKey()}
        selectable={this.canSelect}
        accessibilityRole="link"
        onPress={() => this.follow(href)}
        style={linkStyle}>
        {children}
      </Text>
    );
  }

  image(uri: string, alt?: string, style?: ImageStyle, title?: string): ReactNode {
    if (/\.svg$/i.test(uri.replace(/[?#].*/, ''))) {
      return super.image(uri, alt, style, title);
    }
    return <ReplyImage key={this.getKey()} file={fileFromImageRef(uri, alt)} maxWidth={this.contentWidth} />;
  }

  linkImage(href: string, imageUrl: string, alt?: string): ReactNode {
    return (
      <Pressable key={this.getKey()} accessibilityRole="link" onPress={() => this.follow(href)}>
        <ReplyImage file={fileFromImageRef(imageUrl, alt)} maxWidth={this.contentWidth} />
      </Pressable>
    );
  }

  table(
    header: ReactNode[][],
    rows: ReactNode[][][],
    tableStyle?: ViewStyle,
    rowStyle?: ViewStyle,
    cellStyle?: ViewStyle,
  ): ReactNode {
    const {t} = this;
    const cols = Math.max(header.length, 1);
    const colWidth = Math.max(MIN_COL_WIDTH, Math.floor((this.contentWidth - 2) / cols));
    const renderRow = (cells: ReactNode[][], key: string, isHeader: boolean) => (
      <View
        key={key}
        style={[
          rowStyle,
          isHeader ? {backgroundColor: t.bg1} : [styles.rowDivider, {borderTopColor: t.line1}],
        ]}>
        {cells.map((cell, i) => (
          <View
            key={`c${i}`}
            style={[
              cellStyle,
              {width: colWidth},
              i > 0 && [styles.colDivider, {borderLeftColor: t.line1}],
            ]}>
            {unselectable(cell)}
          </View>
        ))}
      </View>
    );
    return (
      <ScrollView key={this.getKey()} horizontal showsHorizontalScrollIndicator={false}>
        <View style={tableStyle}>
          {renderRow(header, 'h', true)}
          {rows.map((row, i) => renderRow(row, `r${i}`, false))}
        </View>
      </ScrollView>
    );
  }
}

function buildStyles(t: Palette): MarkedStyles {
  const base = {fontSize: 15, lineHeight: 24.5, color: t.t1} as const;
  const heading = {color: t.t1, fontWeight: '600', letterSpacing: -0.3} as const;
  return {
    text: base,
    paragraph: {paddingVertical: 4},
    strong: {...base, fontWeight: '600'},
    em: {...base, fontStyle: 'italic'},
    strikethrough: {...base, textDecorationLine: 'line-through', color: t.t2},
    link: {...base, color: t.accent, fontStyle: 'normal', textDecorationLine: 'underline'},
    h1: {...heading, fontSize: 20, lineHeight: 28, marginTop: 12, marginBottom: 4, paddingBottom: 0, borderBottomWidth: 0},
    h2: {...heading, fontSize: 18, lineHeight: 26, marginTop: 12, marginBottom: 4, paddingBottom: 0, borderBottomWidth: 0},
    h3: {...heading, fontSize: 16.5, lineHeight: 24, marginTop: 10, marginBottom: 2},
    h4: {...heading, fontSize: 15, lineHeight: 23, marginTop: 8, marginBottom: 2},
    h5: {...heading, fontSize: 15, lineHeight: 23},
    h6: {...heading, fontSize: 14, lineHeight: 21, color: t.t2},
    codespan: {
      fontFamily: MONO,
      fontSize: 13,
      fontStyle: 'normal',
      fontWeight: '400',
      color: t.inlineCodeText,
      backgroundColor: t.inlineCodeBg,
    },
    code: {
      // The title bar and the code each pad themselves; the library's own padding would inset both.
      padding: 0,
      marginVertical: 8,
      borderRadius: 12,
      backgroundColor: t.codeBg,
      borderWidth: 1,
      borderColor: t.codeLine,
    },
    codeText: {fontFamily: MONO, fontSize: 12.5, lineHeight: 19, color: t.t1},
    blockquote: {
      marginVertical: 6,
      paddingLeft: 12,
      paddingVertical: 2,
      borderLeftWidth: 2,
      borderLeftColor: t.green,
      opacity: 1,
    },
    hr: {marginVertical: 14, borderBottomWidth: 1, borderBottomColor: t.line1},
    list: {marginVertical: 2},
    li: base,
    table: {
      marginVertical: 8,
      borderWidth: 1,
      borderColor: t.line2,
      borderRadius: 10,
      overflow: 'hidden',
    },
    tableCell: {paddingVertical: 7, paddingHorizontal: 10},
    image: {borderRadius: 10},
  };
}

/** Smaller and quieter, for text inside a reply's process timeline. */
function buildCompactStyles(t: Palette): MarkedStyles {
  const full = buildStyles(t);
  const base = {fontSize: 12.5, lineHeight: 19.5, color: t.t2} as const;
  const heading = {...base, color: t.t1, fontWeight: '600', marginTop: 6, marginBottom: 2} as const;
  return {
    ...full,
    text: base,
    paragraph: {paddingVertical: 2},
    strong: {...base, fontWeight: '600'},
    em: {...base, fontStyle: 'italic'},
    strikethrough: {...base, textDecorationLine: 'line-through'},
    link: {...base, color: t.accent, fontStyle: 'normal', textDecorationLine: 'underline'},
    li: base,
    h1: {...heading, fontSize: 14, lineHeight: 21, paddingBottom: 0, borderBottomWidth: 0},
    h2: {...heading, fontSize: 13.5, lineHeight: 20, paddingBottom: 0, borderBottomWidth: 0},
    h3: {...heading, fontSize: 13, lineHeight: 20},
    h4: heading,
    h5: heading,
    h6: heading,
    codespan: {...full.codespan, fontSize: 11.5},
    code: {...full.code, marginVertical: 4},
    codeText: {...full.codeText, fontSize: 11.5, lineHeight: 17},
  };
}

function buildTheme(t: Palette) {
  return {colors: {text: t.t1, link: t.accent, code: t.codeBg, border: t.line2}};
}

type Cached = {styles: MarkedStyles; theme: ReturnType<typeof buildTheme>};
const styleCache = new Map<Palette, Cached>();
const compactCache = new Map<Palette, Cached>();

function MarkdownImpl({
  value,
  compact,
  inset = COLUMN_INSET,
  onLink,
  selectable = true,
}: {
  value: string;
  compact?: boolean;
  /** Horizontal space around the text, so tables can size their columns to fit. */
  inset?: number;
  /** Gets first say on a tapped link; returning true keeps it from opening externally. */
  onLink?: (href: string) => boolean;
  /** Off in the chat list, which is inverted: selecting there scrolls it the wrong way. */
  selectable?: boolean;
}) {
  const t = useTheme();
  const contentWidth = usePaneWidth() - inset;
  const cache = compact ? compactCache : styleCache;
  let cached = cache.get(t);
  if (!cached) {
    cached = {styles: compact ? buildCompactStyles(t) : buildStyles(t), theme: buildTheme(t)};
    cache.set(t, cached);
  }
  const math = useMemo<MathStyle>(
    () => ({color: t.t1, fontSize: cached.styles.text?.fontSize ?? 15}),
    [t, cached],
  );
  // Element keys come from a counter that never resets, so a renderer reused
  // across streamed updates would give every element a new key and remount it.
  const renderer = useMemo(
    () => new ChatRenderer(contentWidth, t, math, onLink, selectable),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [contentWidth, t, math, value, onLink, selectable],
  );
  const tokenizer = useMemo(() => new MathTokenizer(), []);
  const elements = useMarkdown(value, {
    styles: cached.styles,
    theme: cached.theme,
    colorScheme: t.isDark ? 'dark' : 'light',
    renderer,
    tokenizer,
  });
  return (
    <View style={styles.root}>
      {elements.map((element, index) => (
        <Fragment key={`md-${index}`}>{element}</Fragment>
      ))}
    </View>
  );
}

export const Markdown = memo(MarkdownImpl);

/** A fenced block: its language and a copy button over the code, which scrolls sideways on its own. */
function CodeBlock({
  code,
  language,
  boxStyle,
  textStyle,
  selectable,
}: {
  code: string;
  language?: string;
  boxStyle?: ViewStyle;
  textStyle?: TextStyle;
  selectable: boolean;
}) {
  const t = useTheme();
  const lang = languageOf(language);
  const copy = () => copyText(code).then(ok => ok && showToast(tr('common_copied')));
  return (
    <View style={[boxStyle, styles.codeBox]}>
      <View style={[styles.codeHead, {backgroundColor: t.codeHeadBg, borderBottomColor: t.codeLine}]}>
        <Text style={[styles.codeLang, {color: t.t2}]} numberOfLines={1}>
          {language?.trim() || lang || 'text'}
        </Text>
        <Pressable
          accessibilityRole="button"
          accessibilityLabel={tr('common_copy')}
          hitSlop={8}
          onPress={copy}
          style={({pressed}) => [styles.codeCopy, pressed && styles.pressed]}>
          <Icon icon={faCopy} size={11} color={t.t2} />
          <Text style={[styles.codeCopyText, {color: t.t2}]}>{tr('common_copy')}</Text>
        </Pressable>
      </View>
      <ScrollView horizontal showsHorizontalScrollIndicator={false} contentContainerStyle={styles.codeScroll}>
        <CodeText code={code} lang={lang} style={textStyle} selectable={selectable} />
      </ScrollView>
    </View>
  );
}

const REPLY_IMAGE_MAX_H = 360;

/** A picture inside a reply's text, at its own proportions; a tap shows it full screen, a long press offers the rest. */
function ReplyImage({file, maxWidth}: {file: ChatFile; maxWidth: number}) {
  const t = useTheme();
  const uri = rawUrlOf(file);
  const [size, setSize] = useState<{w: number; h: number} | null>(null);
  const [acting, setActing] = useState(false);
  const [failed, setFailed] = useState(!uri);
  useEffect(() => {
    let alive = true;
    // Kept across streamed updates by position; `done` swaps a relative src for a served one.
    setSize(null);
    setFailed(!uri);
    if (uri) {
      Image.getSize(
        uri,
        (w, h) => alive && w > 0 && h > 0 && setSize({w, h}),
        () => alive && setFailed(true),
      );
    }
    return () => {
      alive = false;
    };
  }, [uri]);
  if (failed) {
    return (
      <Text style={[styles.imageMissing, {color: t.t3}]} numberOfLines={1}>
        {trf('file_image_missing', {name: file.name})}
      </Text>
    );
  }
  let width = Math.min(maxWidth, size?.w ?? maxWidth);
  let height = size ? (width * size.h) / size.w : width * 0.6;
  if (height > REPLY_IMAGE_MAX_H) {
    width = (width * REPLY_IMAGE_MAX_H) / height;
    height = REPLY_IMAGE_MAX_H;
  }
  return (
    <>
      <Pressable
        accessibilityRole="imagebutton"
        accessibilityLabel={trf('file_view_image_named', {name: file.name})}
        accessibilityHint={tr('file_long_press_hint')}
        onPress={() => useImageViewer.getState().show(file)}
        onLongPress={() => setActing(true)}
        delayLongPress={350}
        style={styles.imageWrap}>
        <Image
          source={{uri}}
          style={[styles.image, {width, height, backgroundColor: t.bg2}]}
          resizeMode="contain"
          resizeMethod="resize"
          onError={() => setFailed(true)}
        />
      </Pressable>
      <FileSheet file={file} visible={acting} onClose={() => setActing(false)} />
    </>
  );
}

const styles = StyleSheet.create({
  root: {flexShrink: 1},
  rowDivider: {borderTopWidth: 1},
  colDivider: {borderLeftWidth: 1},
  imageWrap: {alignSelf: 'flex-start', marginVertical: 6},
  image: {borderRadius: 10},
  imageMissing: {fontSize: 12, marginVertical: 4},
  fileChip: {fontWeight: '500', textDecorationLine: 'underline'},
  codeBox: {overflow: 'hidden'},
  mathBlock: {alignSelf: 'stretch'},
  inlineCode: {
    paddingHorizontal: INLINE_BOX_PAD,
    paddingVertical: 1,
    borderRadius: 5,
    transform: [{translateY: Platform.OS === 'android' ? 4 : 2}],
  },
  inlineCodeText: {lineHeight: 18},
  codeHead: {
    flexDirection: 'row',
    alignItems: 'center',
    paddingLeft: 12,
    paddingRight: 8,
    paddingVertical: 5,
    borderBottomWidth: 1,
  },
  codeLang: {flex: 1, fontSize: 11.5, fontWeight: '500', letterSpacing: 0.3, textTransform: 'lowercase'},
  codeCopy: {flexDirection: 'row', alignItems: 'center', gap: 5, paddingHorizontal: 6, paddingVertical: 3},
  codeCopyText: {fontSize: 11.5},
  codeScroll: {paddingHorizontal: 12, paddingTop: 10, paddingBottom: 12},
  pressed: {opacity: 0.55},
  codeLink: {textDecorationLine: 'underline'},
});
