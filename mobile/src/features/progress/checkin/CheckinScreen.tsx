// A new check-in (prd/07 §4.1–§4.2, B5 amended 2026-11-13; prd/08 §4.4): consent the first
// time, then for front, side and back an instruction screen, Take photo or Choose from library,
// and the server's verdict. A rejection (no person, more than one, nudity) asks for another
// photo; a photo kept with advice shows the first warning with Retake or Keep. The slot names
// the view, so nothing here guesses which way the person faces.
import React, { useState } from 'react';
import { Image, ScrollView, View as RNView } from 'react-native';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { useConfig, useConsents, useMe } from '@/api/endpoints';
import { ApiError } from '@/api/errors';
import { AppText, Button, Screen } from '@/components';
import { setConsent } from '@/features/settings/service';
import type { AppScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import {
  CameraRefused, type Checkin, type Picked, type Rejection, type Source, VIEWS, checkinKeys, completeCheckin,
  createCheckin, firstWarning, pickPhoto, uploadPhoto,
} from './service';

const CONSENT = 'body_photos_store';

type Step =
  | { kind: 'guide' }
  | { kind: 'uploading'; picked: Picked }
  | { kind: 'rejected'; picked: Picked; rejection: Rejection }
  | { kind: 'warned'; picked: Picked; warning: string }
  | { kind: 'done' };

export function CheckinScreen({ navigation }: AppScreenProps<'Checkin'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const me = useMe();
  const config = useConfig();
  const consents = useConsents();
  const [checkin, setCheckin] = useState<Checkin | null>(null);
  const [index, setIndex] = useState(0);
  const [step, setStep] = useState<Step>({ kind: 'guide' });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const view = VIEWS[index]!;
  const granted = consents.data?.[CONSENT]?.granted ?? me.data?.consents[CONSENT];
  const version = config.data?.legal?.[CONSENT] ?? '';

  const fail = (e: unknown) => {
    if (e instanceof CameraRefused) setError(t('checkin.error.camera'));
    else if (e instanceof ApiError) setError(t('checkin.error.server', { code: e.code }));
    else setError(t('checkin.error.generic'));
  };

  const next = async (id: string | undefined = checkin?.id) => {
    setError(null);
    if (index < VIEWS.length - 1) {
      setIndex(index + 1);
      setStep({ kind: 'guide' });
      return;
    }
    setBusy(true);
    try {
      if (!id) throw new Error('no check-in to complete');
      await completeCheckin(id);
      void queryClient.invalidateQueries({ queryKey: checkinKeys.latest });
      setStep({ kind: 'done' });
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  const add = async (source: Source) => {
    setError(null);
    let picked: Picked | null;
    try {
      picked = await pickPhoto(source);
    } catch (e) {
      fail(e);
      return;
    }
    if (!picked) return;
    setStep({ kind: 'uploading', picked });
    try {
      const current = checkin ?? (await createCheckin());
      setCheckin(current);
      const result = await uploadPhoto(current.id, view, picked);
      if (!result.ok) {
        setStep({ kind: 'rejected', picked, rejection: result.rejection });
        return;
      }
      setCheckin(result.checkin);
      const warning = firstWarning(result.photo);
      if (warning) setStep({ kind: 'warned', picked, warning });
      else await next(result.checkin.id);
    } catch (e) {
      setStep({ kind: 'guide' });
      fail(e);
    }
  };

  const agree = async () => {
    setBusy(true);
    setError(null);
    try {
      await setConsent(queryClient, CONSENT, true, version);
    } catch (e) {
      fail(e);
    } finally {
      setBusy(false);
    }
  };

  const errorText = error ? <AppText variant="body" color="danger" accessibilityRole="alert">{error}</AppText> : null;

  if (granted !== true) {
    return (
      <Screen>
        <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.lg }}>
          <AppText variant="title" accessibilityRole="header">{t('checkin.consent.title')}</AppText>
          <AppText variant="body">{t('checkin.consent.body')}</AppText>
          {errorText}
          <Button label={t('checkin.consent.agree')} busy={busy} disabled={!version} block onPress={() => void agree()} />
          <Button label={t('checkin.cancel')} variant="ghost" block onPress={() => navigation.goBack()} />
        </ScrollView>
      </Screen>
    );
  }

  if (step.kind === 'done') {
    return (
      <Screen style={{ justifyContent: 'center', gap: spacing.lg }}>
        <AppText variant="title" accessibilityRole="header">{t('checkin.done.title')}</AppText>
        <AppText variant="body" color="onSurfaceMuted">{t('checkin.done.body')}</AppText>
        <Button label={t('checkin.done.close')} block onPress={() => navigation.goBack()} />
      </Screen>
    );
  }

  if (step.kind !== 'guide') {
    const title = step.kind === 'uploading'
      ? t('checkin.checking')
      : step.kind === 'rejected'
        ? t(`checkin.hint.${step.rejection.check}`, { defaultValue: t('checkin.hint.one_person') })
        : t(`checkin.hint.${step.warning}`, { defaultValue: t('checkin.hint.generic') });
    return (
      <Screen>
        <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.lg }}>
          <AppText variant="label" color="onSurfaceMuted">{t('checkin.progress', { n: index + 1, view: t(`checkin.view.${view}`) })}</AppText>
          <Image
            source={{ uri: step.picked.uri }}
            style={{ width: '100%', aspectRatio: 3 / 4, borderRadius: 12 }}
            resizeMode="contain"
            accessibilityLabel={t(`checkin.view.${view}`)}
          />
          <AppText
            variant="headline"
            color={step.kind === 'rejected' ? 'danger' : step.kind === 'warned' ? 'warning' : 'onSurface'}
            accessibilityRole="alert"
          >
            {title}
          </AppText>
          {step.kind === 'warned' ? <AppText variant="body" color="onSurfaceMuted">{t('checkin.warnedBody')}</AppText> : null}
          {errorText}
          {step.kind === 'rejected' ? (
            <Button label={t('checkin.chooseAnother')} block onPress={() => setStep({ kind: 'guide' })} />
          ) : null}
          {step.kind === 'warned' ? (
            <RNView style={{ gap: spacing.sm }}>
              <Button label={t('checkin.retake')} block onPress={() => setStep({ kind: 'guide' })} />
              <Button label={t('checkin.keep')} variant="secondary" busy={busy} block onPress={() => void next()} />
            </RNView>
          ) : null}
        </ScrollView>
      </Screen>
    );
  }

  const tips = t(`checkin.guide.${view}.tips`, { returnObjects: true }) as string[];
  const common = t('checkin.guide.common', { returnObjects: true }) as string[];
  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.lg }}>
        <AppText variant="label" color="onSurfaceMuted">{t('checkin.progress', { n: index + 1, view: t(`checkin.view.${view}`) })}</AppText>
        <AppText variant="title" accessibilityRole="header">{t(`checkin.guide.${view}.title`)}</AppText>
        <RNView style={{ gap: spacing.xs }}>
          {[...tips, ...common].map((tip) => (
            <AppText key={tip} variant="body">{`•  ${tip}`}</AppText>
          ))}
        </RNView>
        <AppText variant="caption" color="onSurfaceMuted">{t('checkin.consistency')}</AppText>
        {errorText}
        <RNView style={{ gap: spacing.sm }}>
          <Button label={t('checkin.takePhoto')} block onPress={() => void add('camera')} />
          <Button label={t('checkin.chooseLibrary')} variant="secondary" block onPress={() => void add('library')} />
          <Button label={t('checkin.cancel')} variant="ghost" block onPress={() => navigation.goBack()} />
        </RNView>
      </ScrollView>
    </Screen>
  );
}
