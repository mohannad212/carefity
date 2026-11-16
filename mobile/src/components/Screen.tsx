// A screen's frame: the theme background behind the safe area, with the standard side margin.
// Scrolling screens put their own ScrollView or FlashList inside. A navigation header already
// covers the top inset and the tab bar the bottom one, so those edges are left out then;
// otherwise the gap is doubled (a blank band under the header, or above the tabs).
import React, { useContext } from 'react';
import { StyleSheet, View, type ViewProps } from 'react-native';
import { BottomTabBarHeightContext } from '@react-navigation/bottom-tabs';
import { HeaderShownContext } from '@react-navigation/elements';
import { type Edge, SafeAreaView } from 'react-native-safe-area-context';

import { useTheme } from '@/theme';

export function Screen({ children, style, ...rest }: ViewProps) {
  const { colors, spacing } = useTheme();
  const underHeader = useContext(HeaderShownContext);
  const inTabs = useContext(BottomTabBarHeightContext) !== undefined;
  const edges: Edge[] = ['left', 'right'];
  if (!underHeader) edges.push('top');
  if (!inTabs) edges.push('bottom');
  return (
    <SafeAreaView edges={edges} style={[styles.fill, { backgroundColor: colors.background }]}>
      <View {...rest} style={[styles.fill, { paddingHorizontal: spacing.lg }, style]}>
        {children}
      </View>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({ fill: { flex: 1 } });
