import type {IconDefinition} from '@fortawesome/fontawesome-svg-core';
import {
  faCheck,
  faClockRotateLeft,
  faCodeBranch,
  faCodeMerge,
  faDesktop,
  faFlag,
  faGlobe,
  faLaptop,
  faMobileScreen,
  faMoon,
  faPen,
  faRotateLeft,
  faSeedling,
} from '@fortawesome/free-solid-svg-icons';
import React, {memo} from 'react';
import {Text, View} from 'react-native';
import Svg, {Circle, Line, Path} from 'react-native-svg';
import {tr, type MessageKey} from '../i18n';
import type {AssetDiff, AssetFileStatus, AssetVersion} from '../protocol/assets';
import type {Palette} from '../theme/palette';
import {makeStyles, useTheme} from '../theme/theme';
import {diffRows, GRAPH_LANE, isFirstVersion, type DiffRow, type GraphRow} from '../utils/assets';
import {Icon} from './Icon';
import {MONO} from './settings';

export function platformIcon(platform: string): IconDefinition {
  if (platform === 'git' || platform === 'github' || platform === 'gitlab') {
    return faCodeBranch;
  }
  if (platform === 'ios' || platform === 'android' || platform === 'harmony') {
    return faMobileScreen;
  }
  if (platform === 'desktop') {
    return faLaptop;
  }
  return platform === 'web' ? faGlobe : faDesktop;
}

const KIND_ICONS: Record<string, IconDefinition> = {
  edit: faPen,
  merge: faCodeMerge,
  revert: faRotateLeft,
  restore: faClockRotateLeft,
  resolve: faCheck,
  dream: faMoon,
  evolve: faSeedling,
};

function kindTone(t: Palette, kind: string): [string, string] | null {
  switch (kind) {
    case 'merge':
      return t.kind.web;
    case 'revert':
    case 'restore':
      return [t.warnSoft, t.warn];
    case 'resolve':
    case 'evolve':
      return [t.accentSoft, t.accent];
    case 'dream':
      return t.kind.media;
    default:
      return null;
  }
}

/** The small badge before a version: what kind of change it was. */
export function KindIcon({version, size = 26}: {version: Pick<AssetVersion, 'kind' | 'parents'>; size?: number}) {
  const t = useTheme();
  const styles = useStyles();
  const first = isFirstVersion(version);
  const tone = first ? null : kindTone(t, version.kind);
  return (
    <View
      style={[
        styles.kind,
        {width: size, height: size, borderRadius: size * 0.3, backgroundColor: tone ? tone[0] : t.bg2},
      ]}>
      <Icon icon={first ? faFlag : KIND_ICONS[version.kind] ?? faPen} size={Math.round(size * 0.46)} color={tone ? tone[1] : t.t3} />
    </View>
  );
}

export function FileStatus({status}: {status: AssetFileStatus}) {
  const t = useTheme();
  const styles = useStyles();
  const [bg, fg] =
    status === 'added' ? [t.accentSoft, t.accent] : status === 'deleted' ? [t.dangerSoft, t.danger] : t.kind.web;
  return (
    <Text style={[styles.status, {backgroundColor: bg, color: fg}]}>{tr(`assets_status_${status}` as MessageKey)}</Text>
  );
}

export function DiffCounts({added, removed}: {added: number; removed: number}) {
  const t = useTheme();
  const styles = useStyles();
  return (
    <Text style={styles.counts}>
      <Text style={{color: t.accent}}>+{added || 0}</Text> <Text style={{color: t.danger}}>−{removed || 0}</Text>
    </Text>
  );
}

export function DiffNote({children}: {children: string}) {
  const styles = useStyles();
  return <Text style={styles.note}>{children}</Text>;
}

/** Why a file shows no diff lines, or '' when it has some. */
export function diffNote(file: AssetDiff & {status?: AssetFileStatus}): string {
  if (file.binary) {
    return tr('assets_diff_binary');
  }
  if (file.too_large) {
    return tr('assets_diff_large');
  }
  if (file.lines.length) {
    return '';
  }
  return tr(file.status && file.status !== 'modified' ? 'assets_diff_blank' : 'assets_diff_empty');
}

/** One row of a unified diff, both sides' line numbers in the gutter; long lines wrap. */
export const DiffLine = memo(function DiffLine({row}: {row: DiffRow}) {
  const styles = useStyles();
  return (
    <View
      style={[
        styles.line,
        row.kind === 'hunk' && styles.hunk,
        row.kind === 'add' && styles.add,
        row.kind === 'del' && styles.del,
      ]}>
      <Text style={styles.no}>{row.old ?? ''}</Text>
      <Text style={styles.no}>{row.new ?? ''}</Text>
      <Text style={[styles.code, row.kind === 'hunk' && styles.hunkText]}>
        {row.kind === 'add' ? '+' : row.kind === 'del' ? '-' : row.kind === 'hunk' ? '' : ' '}
        {row.text || ' '}
      </Text>
    </View>
  );
});

/** A whole unified diff at once, for one short file; a long one goes in a list of `DiffLine`s. */
export const DiffView = memo(function DiffLines({file}: {file: AssetDiff}) {
  const note = diffNote(file);
  if (note) {
    return <DiffNote>{note}</DiffNote>;
  }
  return (
    <View>
      {diffRows(file.lines).map((row, i) => (
        <DiffLine key={i} row={row} />
      ))}
      {!!file.truncated && <DiffNote>{tr('assets_diff_truncated')}</DiffNote>}
    </View>
  );
});

export function graphColors(t: Palette): string[] {
  return [t.accent, '#3B82F6', '#F59E0B', '#8B5CF6', '#EC4899', '#06B6D4'];
}

const laneX = (i: number) => 4 + i * GRAPH_LANE + GRAPH_LANE / 2;

/** One version's slice of the lines: what runs past it, ends at it, and leaves it. */
export function GraphCell({row, width, height, nodeY}: {row: GraphRow; width: number; height: number; nodeY: number}) {
  const t = useTheme();
  const colors = graphColors(t);
  const x = laneX(row.col);
  const color = colors[row.color] ?? t.t3;
  return (
    <Svg width={width} height={height}>
      {row.through.map(([lane, c]) => (
        <Line key={`t${lane}`} x1={laneX(lane)} y1={0} x2={laneX(lane)} y2={height} stroke={colors[c]} strokeWidth={1.5} />
      ))}
      {row.into.map(([lane, c]) =>
        lane === row.col ? (
          <Line key={`i${lane}`} x1={x} y1={0} x2={x} y2={nodeY} stroke={colors[c]} strokeWidth={1.5} />
        ) : (
          <Path
            key={`i${lane}`}
            d={`M ${laneX(lane)} 0 C ${laneX(lane)} ${nodeY * 0.6}, ${x} ${nodeY * 0.4}, ${x} ${nodeY}`}
            stroke={colors[c]}
            strokeWidth={1.5}
            fill="none"
          />
        ),
      )}
      {row.down && <Line x1={x} y1={nodeY} x2={x} y2={height} stroke={color} strokeWidth={1.5} />}
      {row.joins.map(([lane, c]) => (
        <Path
          key={`j${lane}`}
          d={`M ${x} ${nodeY} C ${x} ${height * 0.8}, ${laneX(lane)} ${nodeY + 4}, ${laneX(lane)} ${height}`}
          stroke={colors[c]}
          strokeWidth={1.5}
          fill="none"
        />
      ))}
      <Circle
        cx={x}
        cy={nodeY}
        r={row.merge ? 3.5 : 4}
        fill={row.merge ? t.bg0 : color}
        stroke={color}
        strokeWidth={row.merge ? 2 : 0}
      />
    </Svg>
  );
}

/** The lines that carry on past a day heading. */
export function GraphGap({lanes, width, height}: {lanes: ({color: number} | null)[]; width: number; height: number}) {
  const t = useTheme();
  const colors = graphColors(t);
  return (
    <Svg width={width} height={height}>
      {lanes.map((l, i) =>
        l ? <Line key={i} x1={laneX(i)} y1={0} x2={laneX(i)} y2={height} stroke={colors[l.color]} strokeWidth={1.5} /> : null,
      )}
    </Svg>
  );
}

const useStyles = makeStyles(t => ({
  kind: {alignItems: 'center', justifyContent: 'center'},
  status: {
    fontSize: 11,
    lineHeight: 16,
    paddingHorizontal: 7,
    borderRadius: 8,
    overflow: 'hidden',
  },
  counts: {fontFamily: MONO, fontSize: 12, color: t.t3},
  note: {fontSize: 13, lineHeight: 19, color: t.t3, paddingHorizontal: 12, paddingVertical: 10},
  line: {flexDirection: 'row', alignItems: 'flex-start'},
  hunk: {backgroundColor: t.kind.web[0]},
  add: {backgroundColor: t.isDark ? 'rgba(53,168,91,0.16)' : 'rgba(53,168,91,0.12)'},
  del: {backgroundColor: t.isDark ? 'rgba(242,112,107,0.14)' : 'rgba(217,63,58,0.09)'},
  no: {
    width: 30,
    paddingRight: 5,
    textAlign: 'right',
    fontFamily: MONO,
    fontSize: 10.5,
    lineHeight: 18,
    color: t.t4,
  },
  code: {flex: 1, minWidth: 0, paddingLeft: 6, paddingRight: 8, fontFamily: MONO, fontSize: 12, lineHeight: 18, color: t.t1},
  hunkText: {color: t.t3},
}));
