// Comparing check-ins (prd/07 §4.7): two check-ins side by side with the server's alignment
// (both people the same height, centred on the hips, the same aspect), per view. Free: the
// first against the latest; any other pair opens the Pro sheet without asking the server. Pro:
// any two, the overlay slider and the timeline grid. Labels are only "Week 0 → Week 8" (B9).
import React, { useState } from 'react';
import { Image, type LayoutChangeEvent, ScrollView, View } from 'react-native';
import { useQuery } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { useMe } from '@/api/endpoints';
import { AppText, Button, Chips, RangeSlider, Screen, Sheet } from '@/components';
import type { AppScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { type Checkin, type View as PhotoView, VIEWS } from '../checkin/service';
import { type Crop, allowed, compare, compareKeys, completeCheckins, freePair, placement, weekOf } from './service';

type Mode = 'side' | 'overlay' | 'timeline';

export function CompareScreen({ navigation }: AppScreenProps<'CheckinCompare'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const me = useMe();
  const tier = me.data?.entitlement.tier;
  const pro = tier != null && tier !== 'free';
  const list = useQuery({ queryKey: compareKeys.list, queryFn: () => completeCheckins() });
  const checkins = list.data ?? [];
  const pair = freePair(checkins);
  const [from, setFrom] = useState<string | null>(null);
  const [to, setTo] = useState<string | null>(null);
  const [view, setView] = useState<PhotoView>('front');
  const [mode, setMode] = useState<Mode>('side');
  const [reveal, setReveal] = useState(50);
  const [locked, setLocked] = useState(false);
  const [overlayWidth, setOverlayWidth] = useState(0);
  const a = from ?? pair?.[0] ?? null;
  const b = to ?? pair?.[1] ?? null;
  const comparison = useQuery({
    queryKey: compareKeys.pair(a ?? '', b ?? ''),
    queryFn: () => compare(a!, b!),
    enabled: a != null && b != null && a !== b,
  });

  if (list.isLoading) return <Screen style={{ justifyContent: 'center' }}><AppText variant="body" color="onSurfaceMuted">{t('inbody.loading')}</AppText></Screen>;
  if (checkins.length < 2) {
    return (
      <Screen style={{ justifyContent: 'center', gap: spacing.md }}>
        <AppText variant="title" accessibilityRole="header">{t('compare.title')}</AppText>
        <AppText variant="body" color="onSurfaceMuted">{t('compare.needTwo')}</AppText>
        <Button label={t('checkin.done.close')} block onPress={() => navigation.goBack()} />
      </Screen>
    );
  }

  const first = checkins[0]!;
  const label = (c: Checkin) => t('compare.week', { n: weekOf(first, c) });
  const byId = new Map(checkins.map((c) => [c.id, c]));
  const choose = (which: 'from' | 'to', id: string) => {
    const nextFrom = which === 'from' ? id : a!;
    const nextTo = which === 'to' ? id : b!;
    if (!allowed(pro, checkins, nextFrom, nextTo)) {
      setLocked(true); // decided here, so a free user never meets the server's 403
      return;
    }
    if (which === 'from') setFrom(id);
    else setTo(id);
  };
  const chooseMode = (m: Mode) => (m !== 'side' && !pro ? setLocked(true) : setMode(m));
  const options = checkins.map((c) => ({ value: c.id, label: label(c) }));
  const align = comparison.data?.alignment[view] ?? null;
  const older = comparison.data?.from;
  const newer = comparison.data?.to;

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.lg }}>
        <AppText variant="title" accessibilityRole="header">{t('compare.title')}</AppText>
        {older && newer ? (
          <AppText variant="headline">{t('compare.range', { from: label(byId.get(older.id) ?? older), to: label(byId.get(newer.id) ?? newer) })}</AppText>
        ) : null}
        <Chips label={t('compare.mode')} value={mode} onChange={chooseMode}
          options={[{ value: 'side', label: t('compare.side') }, { value: 'overlay', label: t('compare.overlay') }, { value: 'timeline', label: t('compare.timeline') }]} />
        {mode !== 'timeline' ? (
          <>
            <Chips label={t('compare.from')} value={a!} onChange={(id) => choose('from', id)} options={options} />
            <Chips label={t('compare.to')} value={b!} onChange={(id) => choose('to', id)} options={options} />
          </>
        ) : null}
        <Chips label={t('compare.view')} value={view} onChange={setView} options={VIEWS.map((v) => ({ value: v, label: t(`checkin.view.${v}`) }))} />

        {comparison.isError ? <AppText variant="body" color="danger">{t('checkin.error.generic')}</AppText> : null}
        {mode === 'side' && older && newer ? (
          <View style={{ flexDirection: 'row', gap: spacing.sm }}>
            {[older, newer].map((c, i) => (
              <View key={c.id} style={{ flex: 1, gap: spacing.xs }}>
                <Aligned checkin={c} view={view} crop={align ? (i === 0 ? align.from : align.to) : null} aspect={align?.aspect ?? 0.75}
                  label={t('compare.photoLabel', { week: label(byId.get(c.id) ?? c), view: t(`checkin.view.${view}`) })} />
                <AppText variant="caption" color="onSurfaceMuted">{label(byId.get(c.id) ?? c)}</AppText>
              </View>
            ))}
          </View>
        ) : null}
        {mode === 'overlay' && older && newer ? (
          <View style={{ gap: spacing.sm }}>
            <View onLayout={(e: LayoutChangeEvent) => setOverlayWidth(e.nativeEvent.layout.width)}>
              <Aligned checkin={older} view={view} crop={align?.from ?? null} aspect={align?.aspect ?? 0.75} frameWidth={overlayWidth}
                label={t('compare.photoLabel', { week: label(byId.get(older.id) ?? older), view: t(`checkin.view.${view}`) })} />
              <View style={{ position: 'absolute', top: 0, left: 0, bottom: 0, width: `${reveal}%`, overflow: 'hidden' }}>
                <Aligned checkin={newer} view={view} crop={align?.to ?? null} aspect={align?.aspect ?? 0.75} frameWidth={overlayWidth}
                  label={t('compare.photoLabel', { week: label(byId.get(newer.id) ?? newer), view: t(`checkin.view.${view}`) })} />
              </View>
            </View>
            <RangeSlider label={t('compare.slider')} min={0} max={100} step={1} value={reveal} onChange={setReveal}
              format={(v) => t('compare.sliderValue', { value: Math.round(v) })} />
          </View>
        ) : null}
        {mode === 'timeline' ? (
          <View style={{ flexDirection: 'row', flexWrap: 'wrap', gap: spacing.sm }}>
            {checkins.map((c) => {
              const photo = c.photos[view];
              return (
                <View key={c.id} style={{ width: '31%', gap: spacing.xs }}>
                  {photo ? <Image source={{ uri: photo.thumb_url }} style={{ width: '100%', aspectRatio: 3 / 4, borderRadius: 8 }}
                    accessibilityLabel={t('compare.photoLabel', { week: label(c), view: t(`checkin.view.${view}`) })} /> : null}
                  <AppText variant="caption" color="onSurfaceMuted">{label(c)}</AppText>
                </View>
              );
            })}
          </View>
        ) : null}
      </ScrollView>

      <Sheet visible={locked} title={t('compare.lockedTitle')} onClose={() => setLocked(false)}>
        <View style={{ gap: spacing.md }}>
          <AppText variant="body">{t('compare.lockedBody')}</AppText>
          <Button label={t('checkin.done.close')} block onPress={() => setLocked(false)} />
        </View>
      </Sheet>
    </Screen>
  );
}

/** A full-size photo cropped to the server's box: the same person-height in both frames. */
function Aligned({ checkin, view, crop, aspect, label, frameWidth }: {
  checkin: Checkin; view: PhotoView; crop: Crop | null; aspect: number; label: string;
  /** A fixed width (the overlay's clipped top photo must not shrink with its clip). */
  frameWidth?: number;
}) {
  const { colors } = useTheme();
  const [measured, setWidth] = useState(0);
  const width = frameWidth ?? measured;
  const photo = checkin.photos[view];
  const size = frameWidth != null ? { width: frameWidth, height: frameWidth / aspect } : { width: '100%' as const, aspectRatio: aspect };
  if (!photo?.url) return <View style={{ ...size, backgroundColor: colors.track }} />;
  const at = crop && width > 0 ? placement(crop.box, photo, width) : null;
  return (
    <View
      onLayout={frameWidth == null ? (e: LayoutChangeEvent) => setWidth(e.nativeEvent.layout.width) : undefined}
      style={{ ...size, overflow: 'hidden', backgroundColor: colors.track }}
      accessible
      accessibilityRole="image"
      accessibilityLabel={label}
    >
      {at ? (
        <Image source={{ uri: photo.url }} style={{ position: 'absolute', ...at }} />
      ) : (
        <Image source={{ uri: photo.url }} style={{ width: '100%', height: '100%' }} resizeMode="contain" />
      )}
    </View>
  );
}
