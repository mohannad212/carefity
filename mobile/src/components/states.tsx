// The six states every screen has (prd/08 §3): loading (a skeleton in the shape of the content),
// empty (an invitation with the action that fills it), error (what happened, the request ID for
// support, and Retry), offline (what still works), locked (what Pro adds, with one action), and
// content. `StateView` picks one, so a screen describes its state instead of branching on it.
import React, { useEffect, useRef } from 'react';
import { Animated, StyleSheet, View, type DimensionValue } from 'react-native';
import { useTranslation } from 'react-i18next';

import { ApiError, NetworkError } from '@/api/errors';
import { useTheme } from '@/theme';

import { AppText } from './AppText';
import { Button } from './Button';
import { useReducedMotion } from './motion';

export type ScreenState =
  | { kind: 'loading' }
  | { kind: 'empty'; title: string; body: string; action?: { label: string; onPress: () => void } }
  | { kind: 'error'; error: unknown; onRetry: () => void }
  | { kind: 'offline' }
  | { kind: 'locked'; title: string; body: string; action: { label: string; onPress: () => void } }
  | { kind: 'content' };

export interface StateViewProps {
  state: ScreenState;
  /** The skeleton for this screen; a generic one is used when omitted. */
  skeleton?: React.ReactNode;
  children?: React.ReactNode;
}

export function StateView({ state, skeleton, children }: StateViewProps) {
  switch (state.kind) {
    case 'loading':
      return <>{skeleton ?? <SkeletonList />}</>;
    case 'empty':
      return <Message title={state.title} body={state.body} action={state.action} />;
    case 'error':
      return <ErrorState error={state.error} onRetry={state.onRetry} />;
    case 'offline':
      return <OfflineState />;
    case 'locked':
      return <Message title={state.title} body={state.body} action={state.action} />;
    case 'content':
      return <>{children}</>;
  }
}

/** A grey block that gently pulses (still under Reduce motion). Hidden from screen readers. */
export function Skeleton({ width = '100%', height = 16, radius }: { width?: DimensionValue; height?: number; radius?: number }) {
  const { colors, radii } = useTheme();
  const reduced = useReducedMotion();
  const pulse = useRef(new Animated.Value(1)).current;
  useEffect(() => {
    if (reduced) return;
    const loop = Animated.loop(Animated.sequence([
      Animated.timing(pulse, { toValue: 0.55, duration: 700, useNativeDriver: true }),
      Animated.timing(pulse, { toValue: 1, duration: 700, useNativeDriver: true }),
    ]));
    loop.start();
    return () => loop.stop();
  }, [reduced, pulse]);
  return (
    <Animated.View
      importantForAccessibility="no-hide-descendants"
      accessibilityElementsHidden
      style={{ width, height, borderRadius: radius ?? radii.sm, backgroundColor: colors.track, opacity: pulse }}
    />
  );
}

export function SkeletonList({ rows = 4 }: { rows?: number }) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  return (
    <View accessible accessibilityRole="progressbar" accessibilityLabel={t('state.loading')} style={{ gap: spacing.lg, padding: spacing.lg }}>
      {Array.from({ length: rows }, (_, i) => (
        <View key={i} style={{ gap: spacing.sm }}>
          <Skeleton width="40%" height={12} />
          <Skeleton width={i % 2 ? '70%' : '85%'} height={18} />
        </View>
      ))}
    </View>
  );
}

function Message({ title, body, action, children }: {
  title: string; body: string; action?: { label: string; onPress: () => void }; children?: React.ReactNode;
}) {
  const { spacing } = useTheme();
  return (
    <View style={[styles.message, { padding: spacing.xl, gap: spacing.sm }]}>
      <AppText variant="headline" accessibilityRole="header">
        {title}
      </AppText>
      <AppText variant="body" color="onSurfaceMuted">
        {body}
      </AppText>
      {children}
      {action ? (
        <View style={{ marginTop: spacing.md }}>
          <Button label={action.label} onPress={action.onPress} />
        </View>
      ) : null}
    </View>
  );
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry: () => void }) {
  const { t } = useTranslation();
  const offline = error instanceof NetworkError;
  const requestId = error instanceof ApiError ? error.requestId : null;
  return (
    <Message
      title={offline ? t('state.error.networkTitle') : t('state.error.title')}
      body={offline ? t('state.error.networkBody') : t('state.error.body')}
      action={{ label: t('state.retry'), onPress: onRetry }}
    >
      {requestId ? (
        <AppText variant="caption" color="onSurfaceMuted" numeric selectable>
          {t('state.error.requestId', { id: requestId })}
        </AppText>
      ) : null}
    </Message>
  );
}

export function OfflineState() {
  const { t } = useTranslation();
  return <Message title={t('state.offline.title')} body={t('state.offline.body')} />;
}

const styles = StyleSheet.create({
  message: { alignItems: 'flex-start' },
});
