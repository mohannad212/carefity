// A bottom sheet (the Log sheet, the limit sheet, pickers; prd/08 §2, §5). It always has a
// visible Close button (hidden close buttons are banned, prd/08 §9), closes on the scrim and on
// Android back, slides up over 200 ms (or appears at once under Reduce motion), and keeps the
// screen reader inside it while open.
import React, { useEffect, useRef } from 'react';
import { Animated, Easing, KeyboardAvoidingView, Modal, Platform, Pressable, StyleSheet, View } from 'react-native';
import { useTranslation } from 'react-i18next';
import { useSafeAreaInsets } from 'react-native-safe-area-context';

import { useTheme } from '@/theme';

import { AppText } from './AppText';
import { Button } from './Button';
import { useReducedMotion } from './motion';

export interface SheetProps {
  visible: boolean;
  title: string;
  onClose: () => void;
  children: React.ReactNode;
}

export function Sheet({ visible, title, onClose, children }: SheetProps) {
  const { t } = useTranslation();
  const { colors, radii, spacing, motion, elevation } = useTheme();
  const insets = useSafeAreaInsets();
  const reduced = useReducedMotion();
  const enter = useRef(new Animated.Value(0)).current;

  useEffect(() => {
    if (!visible) {
      enter.setValue(0);
      return;
    }
    if (reduced) {
      enter.setValue(1);
      return;
    }
    const a = Animated.timing(enter, { toValue: 1, duration: motion.base, easing: Easing.out(Easing.cubic), useNativeDriver: true });
    a.start();
    return () => a.stop();
  }, [visible, reduced, motion.base, enter]);

  const translateY = enter.interpolate({ inputRange: [0, 1], outputRange: [48, 0] });

  return (
    <Modal visible={visible} transparent animationType="none" onRequestClose={onClose} statusBarTranslucent>
      {/* A field in the sheet (Add weight, feedback) rides up with the keyboard instead of under it. */}
      <KeyboardAvoidingView style={styles.fill} behavior={Platform.OS === 'ios' ? 'padding' : undefined}>
        {/* Tapping outside closes; screen readers use the Close button instead. */}
        <Pressable
          testID="sheet-scrim"
          importantForAccessibility="no"
          accessibilityElementsHidden
          onPress={onClose}
          style={[StyleSheet.absoluteFill, { backgroundColor: colors.scrim }]}
        />
        <Animated.View
          accessibilityViewIsModal
          style={[styles.sheet, elevation.high, {
            backgroundColor: colors.surface,
            borderTopLeftRadius: radii.lg,
            borderTopRightRadius: radii.lg,
            paddingHorizontal: spacing.lg,
            paddingBottom: Math.max(insets.bottom, spacing.lg),
            opacity: enter,
            transform: [{ translateY }],
          }]}
        >
          <View style={[styles.handle, { backgroundColor: colors.border, borderRadius: radii.pill, marginVertical: spacing.sm }]} />
          <View style={[styles.header, { marginBottom: spacing.sm }]}>
            <AppText variant="headline" accessibilityRole="header" style={styles.title}>
              {title}
            </AppText>
            <Button variant="ghost" label={t('sheet.close')} onPress={onClose} />
          </View>
          {children}
        </Animated.View>
      </KeyboardAvoidingView>
    </Modal>
  );
}

const styles = StyleSheet.create({
  fill: { flex: 1, justifyContent: 'flex-end' },
  sheet: { maxHeight: '90%' },
  handle: { alignSelf: 'center', width: 36, height: 4 },
  header: { flexDirection: 'row', alignItems: 'center' },
  title: { flex: 1 },
});
