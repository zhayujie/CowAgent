import React, {memo, useMemo} from 'react';
import {StyleSheet, Text, View} from 'react-native';
import {SvgXml} from 'react-native-svg';
import {texToSvg} from '../utils/texToSvg';

export interface MathStyle {
  color: string;
  fontSize: number;
}

/**
 * TeX rendered as SVG, laid out by the native text engine rather than a web view.
 * An inline formula is a sized box inside the line; a display one takes its own row,
 * narrowed when it is wider than the column.
 */
function MathSvgImpl({
  tex,
  display,
  style,
  width,
}: {
  tex: string;
  display: boolean;
  style: MathStyle;
  width: number;
}) {
  const parsed = useMemo(() => texToSvg(tex, display, style.fontSize), [tex, display, style.fontSize]);
  if (parsed.error) {
    return <Text style={[styles.source, {color: style.color, fontSize: style.fontSize}]}>{tex}</Text>;
  }
  const scale = parsed.width > width ? width / parsed.width : 1;
  const box = {width: Math.round(parsed.width * scale), height: Math.round(parsed.height * scale)};
  if (!display) {
    // An inline-level SVG puts its bottom edge on the text baseline, so a formula whose
    // baseline sits above its bottom floats by that distance. Pushing it down by the
    // remainder sets the ink back on the line.
    const shift = box.height - Math.round(parsed.baseline * scale);
    return (
      <SvgXml
        xml={parsed.xml}
        {...box}
        color={style.color}
        style={[styles.inline, shift !== 0 && {transform: [{translateY: shift}]}]}
      />
    );
  }
  return (
    <View style={styles.display}>
      <SvgXml xml={parsed.xml} {...box} color={style.color} />
    </View>
  );
}

const styles = StyleSheet.create({
  source: {fontStyle: 'italic'},
  inline: {marginHorizontal: 1},
  display: {width: '100%', alignItems: 'center', marginVertical: 6},
});

export const MathSvg = memo(MathSvgImpl);
