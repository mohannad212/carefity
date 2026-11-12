// Adding an InBody result (prd/07 §2.1-2.2, prd/08 §2): a photo of the printed sheet or a
// LookinBody screenshot, from the camera or the library, then the reading job. The free
// allowance (1 a month) is shown; an unreadable photo says so and offers another.
import React, { useState } from 'react';
import { ScrollView, View } from 'react-native';
import { useTranslation } from 'react-i18next';

import { useMe } from '@/api/endpoints';
import { ApiError } from '@/api/errors';
import { AppText, Button, Screen } from '@/components';
import { formatDay } from '@/format/dates';
import type { AppScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { CameraRefused, type Source, pickPhoto } from '../checkin/service';
import { allowance, uploadSheet, waitForJob } from './service';

type State = { kind: 'idle' } | { kind: 'working'; step: 'uploading' | 'reading' } | { kind: 'failed'; message: string };

export function InBodyUploadScreen({ navigation }: AppScreenProps<'InBodyUpload'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const me = useMe();
  const [state, setState] = useState<State>({ kind: 'idle' });
  const left = allowance(me.data?.usage);
  const exhausted = left != null && left.used >= left.limit;

  const add = async (source: Source) => {
    let picked;
    try {
      picked = await pickPhoto(source);
    } catch (e) {
      setState({ kind: 'failed', message: t(e instanceof CameraRefused ? 'checkin.error.camera' : 'checkin.error.generic') });
      return;
    }
    if (!picked) return;
    try {
      setState({ kind: 'working', step: 'uploading' });
      const started = await uploadSheet(picked.uri);
      setState({ kind: 'working', step: 'reading' });
      const job = await waitForJob(started.job_id);
      if (job.status !== 'succeeded') {
        const code = job.error?.code;
        setState({ kind: 'failed', message: t(code === 'INBODY_UNREADABLE' ? 'inbody.unreadable' : 'inbody.failed') });
        return;
      }
      navigation.replace('InBodyReview', { id: started.inbody_id, sheetUri: picked.uri });
    } catch (e) {
      const code = e instanceof ApiError ? e.code : null;
      setState({ kind: 'failed', message: t(code === 'QUOTA_EXHAUSTED' ? 'inbody.quotaUsed' : 'inbody.failed') });
    }
  };

  if (state.kind === 'working') {
    return (
      <Screen style={{ justifyContent: 'center', gap: spacing.md }}>
        <AppText variant="title" accessibilityRole="header">{t(`inbody.${state.step}`)}</AppText>
        <AppText variant="body" color="onSurfaceMuted">{t('inbody.workingBody')}</AppText>
      </Screen>
    );
  }

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.lg, paddingVertical: spacing.lg }}>
        <AppText variant="title" accessibilityRole="header">{t('inbody.addTitle')}</AppText>
        <AppText variant="body">{t('inbody.addBody')}</AppText>
        <View style={{ gap: spacing.xs }}>
          {(t('inbody.tips', { returnObjects: true }) as string[]).map((tip) => (
            <AppText key={tip} variant="body">{`•  ${tip}`}</AppText>
          ))}
        </View>
        {left ? (
          <AppText variant="label" color={exhausted ? 'danger' : 'onSurfaceMuted'}>
            {exhausted
              ? t('inbody.allowanceUsed', { date: formatDay(left.resetsAt.slice(0, 10)) })
              : t('inbody.allowance', { used: left.used, limit: left.limit })}
          </AppText>
        ) : null}
        {state.kind === 'failed' ? <AppText variant="body" color="danger" accessibilityRole="alert">{state.message}</AppText> : null}
        <View style={{ gap: spacing.sm }}>
          <Button label={t('checkin.takePhoto')} disabled={exhausted} block onPress={() => void add('camera')} />
          <Button label={t('checkin.chooseLibrary')} variant="secondary" disabled={exhausted} block onPress={() => void add('library')} />
          <Button label={t('checkin.cancel')} variant="ghost" block onPress={() => navigation.goBack()} />
        </View>
      </ScrollView>
    </Screen>
  );
}
