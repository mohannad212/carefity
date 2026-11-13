// Reviewing an InBody reading before it counts (prd/07 §2.3, B1): every value as read, the
// flagged ones highlighted next to the user's photo of the sheet (pinch to zoom), each flagged
// value either confirmed as right or corrected (`PATCH`), and Confirm only once every flag is
// reviewed. A weight far from the user's recent weigh-ins asks "Is this your report?" first.
import React, { useState } from 'react';
import { Image, ScrollView, View } from 'react-native';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { api } from '@/api/client';
import { AppText, Button, Screen, Sheet, TextField, Toggle } from '@/components';
import { formatDay } from '@/format/dates';
import { formatDecimal, parseDecimal } from '@/format/numbers';
import type { AppScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { weightKeys } from '../weight/service';
import { FIELDS, type Field, RANGES, type Reading, canConfirm, confirm, correct, getReading, inbodyKeys } from './service';

export function InBodyReviewScreen({ navigation, route }: AppScreenProps<'InBodyReview'>) {
  const { id, sheetUri } = route.params;
  const { t } = useTranslation();
  const { spacing, colors, radii } = useTheme();
  const queryClient = useQueryClient();
  const query = useQuery({ queryKey: inbodyKeys.one(id), queryFn: () => getReading(id) });
  const [reviewed, setReviewed] = useState<Set<string>>(new Set());
  const [editing, setEditing] = useState<Field | null>(null);
  const [text, setText] = useState('');
  const [fieldError, setFieldError] = useState<string | null>(null);
  const [keepSource, setKeepSource] = useState(false);
  const [askMine, setAskMine] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState(false);

  const reading = query.data;
  if (!reading) {
    return (
      <Screen style={{ justifyContent: 'center' }}>
        <AppText variant="body" color={query.isError ? 'danger' : 'onSurfaceMuted'}>
          {t(query.isError ? 'checkin.error.generic' : 'inbody.loading')}
        </AppText>
      </Screen>
    );
  }

  const flagged = new Set(reading.fields_needing_review);
  const mark = (f: string) => setReviewed((prev) => new Set(prev).add(f));
  const set = (r: Reading) => queryClient.setQueryData(inbodyKeys.one(id), r);

  const saveCorrection = async (field: Field) => {
    const value = parseDecimal(text);
    const [lo, hi] = RANGES[field];
    if (value == null || value < lo || value > hi) {
      setFieldError(t('inbody.range', { min: formatDecimal(lo), max: formatDecimal(hi) }));
      return;
    }
    setBusy(true);
    try {
      set(await correct(reading, { [field]: value }));
      mark(field);
      setEditing(null);
    } catch {
      setFieldError(t('checkin.error.generic'));
    } finally {
      setBusy(false);
    }
  };

  const finish = async () => {
    setAskMine(false);
    setBusy(true);
    setError(false);
    try {
      await confirm(reading, [...flagged], keepSource);
      void queryClient.invalidateQueries({ queryKey: inbodyKeys.all });
      void queryClient.invalidateQueries({ queryKey: weightKeys.all }); // a confirmed reading adds a weigh-in
      navigation.replace('InBodyDetail', { id });
    } catch {
      setError(true);
    } finally {
      setBusy(false);
    }
  };

  const notMine = async () => {
    setAskMine(false);
    try {
      await api.request('DELETE', `/v1/inbody/${id}`);
    } finally {
      void queryClient.invalidateQueries({ queryKey: inbodyKeys.all });
      navigation.goBack();
    }
  };

  const otherFlags = [...flagged].filter((f) => !FIELDS.some(([k]) => k === f));
  const ready = canConfirm(reading, reviewed);

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.lg }}>
        <AppText variant="title" accessibilityRole="header">{t('inbody.reviewTitle')}</AppText>
        <AppText variant="body" color="onSurfaceMuted">
          {flagged.size ? t('inbody.reviewFlagged', { count: flagged.size }) : t('inbody.reviewClean')}
        </AppText>

        {sheetUri ? (
          <ScrollView
            style={{ height: 260, borderRadius: radii.md, backgroundColor: colors.track }}
            maximumZoomScale={4}
            minimumZoomScale={1}
            centerContent
            accessibilityLabel={t('inbody.sheetLabel')}
          >
            <Image source={{ uri: sheetUri }} style={{ width: '100%', height: 260 }} resizeMode="contain" />
          </ScrollView>
        ) : null}

        <View style={{ gap: spacing.sm }}>
          {otherFlags.map((f) => (
            <FlagRow key={f} label={t(`inbody.field.${f}`, { defaultValue: f })} value={formatDay(reading.local_date)}
              done={reviewed.has(f)} onRight={() => mark(f)} />
          ))}
          {FIELDS.map(([field, unit]) => {
            const value = reading.values[field];
            const isFlagged = flagged.has(field);
            const label = t(`inbody.field.${field}`);
            const shown = value == null ? t('inbody.notRead') : `${formatDecimal(value)}${unit ? ` ${unit}` : ''}`;
            if (!isFlagged) {
              return (
                <View key={field} style={{ flexDirection: 'row', justifyContent: 'space-between', paddingVertical: spacing.xs }}>
                  <AppText variant="body">{label}</AppText>
                  <AppText variant="body" numeric>{shown}</AppText>
                </View>
              );
            }
            return (
              <View key={field} style={{ gap: spacing.sm }}>
                <FlagRow label={label} value={shown} done={reviewed.has(field)} onRight={value == null ? undefined : () => mark(field)}
                  onCorrect={() => { setEditing(field); setText(value == null ? '' : String(value)); setFieldError(null); }} />
                {editing === field ? (
                  <View style={{ gap: spacing.sm }}>
                    <TextField label={t('inbody.correctField', { field: label })} value={text} onChangeText={setText}
                      keyboardType="decimal-pad" error={fieldError} autoFocus />
                    <Button label={t('inbody.saveCorrection')} busy={busy} block onPress={() => void saveCorrection(field)} />
                  </View>
                ) : null}
              </View>
            );
          })}
        </View>

        <Toggle label={t('inbody.keepSource')} detail={t('inbody.keepSourceDetail')} value={keepSource} onChange={setKeepSource} />
        {error ? <AppText variant="body" color="danger" accessibilityRole="alert">{t('checkin.error.generic')}</AppText> : null}
        {!ready ? <AppText variant="label" color="onSurfaceMuted">{t('inbody.reviewFirst')}</AppText> : null}
        <Button
          label={t('inbody.confirm')}
          disabled={!ready}
          busy={busy}
          block
          onPress={() => (reading.weight_mismatch ? setAskMine(true) : void finish())}
        />
      </ScrollView>

      <Sheet visible={askMine} title={t('inbody.mineTitle')} onClose={() => setAskMine(false)}>
        <View style={{ gap: spacing.md }}>
          <AppText variant="body">{t('inbody.mineBody')}</AppText>
          <Button label={t('inbody.mineYes')} block onPress={() => void finish()} />
          <Button label={t('inbody.mineNo')} variant="secondary" block onPress={() => void notMine()} />
        </View>
      </Sheet>
    </Screen>
  );
}

function FlagRow({ label, value, done, onRight, onCorrect }: {
  label: string; value: string; done: boolean; onRight?: () => void; onCorrect?: () => void;
}) {
  const { t } = useTranslation();
  const { spacing, colors, radii } = useTheme();
  return (
    <View
      style={{ gap: spacing.sm, padding: spacing.md, borderRadius: radii.sm, borderWidth: 2,
        borderColor: done ? colors.border : colors.warning }}
      accessibilityLabel={t(done ? 'inbody.flagDone' : 'inbody.flagOpen', { field: label })}
    >
      <View style={{ flexDirection: 'row', justifyContent: 'space-between' }}>
        <AppText variant="label">{label}</AppText>
        <AppText variant="body" numeric>{value}</AppText>
      </View>
      {!done ? (
        <View style={{ flexDirection: 'row', gap: spacing.sm }}>
          {onRight ? <Button label={t('inbody.looksRight')} variant="secondary" onPress={onRight} /> : null}
          {onCorrect ? <Button label={t('inbody.correctIt')} variant="ghost" onPress={onCorrect} /> : null}
        </View>
      ) : (
        <AppText variant="caption" color="onSurfaceMuted">{t('inbody.checked')}</AppText>
      )}
    </View>
  );
}
