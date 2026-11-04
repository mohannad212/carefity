// Sign up, step 3 of 3: the three consents every account needs (prd/12 L2), each its own active
// choice, never pre-checked, at the document versions `/meta/config` names. "Create account"
// sends the one register call. A problem with an earlier field goes back to that screen.
import React, { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { track } from '@/analytics/posthog';
import { useConfig } from '@/api/endpoints';
import { Button, Checkbox, StateView } from '@/components';
import type { AuthScreenProps } from '@/navigation/types';

import { AuthLayout } from './AuthLayout';
import { REQUIRED_CONSENTS, type RequiredConsent, describeAuthError, register, requiredVersions } from './service';
import { authDeps, signedIn, useAuth } from './store';

export function ConsentsScreen({ navigation }: AuthScreenProps<'Consents'>) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const config = useConfig();
  const [checked, setChecked] = useState<Record<RequiredConsent, boolean>>({ terms: false, privacy: false, health_data: false });
  const [missing, setMissing] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const versions = config.data ? requiredVersions(config.data) : null;
  if (!versions) {
    return config.error ? (
      <StateView state={{ kind: 'error', error: config.error, onRetry: () => void config.refetch() }} />
    ) : (
      <StateView state={{ kind: 'loading' }} />
    );
  }

  const create = async () => {
    if (!REQUIRED_CONSENTS.every((p) => checked[p])) {
      setMissing(true);
      setMessage(t('auth.consents.allRequired'));
      return;
    }
    setBusy(true);
    setMessage(null);
    try {
      await register(authDeps, { ...useAuth.getState().draft, consents: versions });
      track('signup_completed', { method: 'email' });
      await signedIn(queryClient);
    } catch (error) {
      const problem = describeAuthError(error);
      if (problem.field === 'email' || problem.field === 'password' || problem.field === 'displayName') {
        useAuth.getState().setProblem(problem);
        navigation.navigate('SignUp');
      } else if (problem.key === 'ageRestricted') {
        useAuth.getState().resetDraft();
        navigation.reset({ index: 1, routes: [{ name: 'Welcome' }, { name: 'AgeRefused' }] });
      } else {
        if (problem.field === 'consents') void config.refetch(); // the documents changed meanwhile
        setMessage(t(`auth.error.${problem.key}`, problem.params));
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthLayout
      title={t('auth.consents.title')}
      subtitle={t('auth.consents.subtitle')}
      message={message}
      actions={<Button block busy={busy} label={t('auth.consents.create')} onPress={create} />}
    >
      {REQUIRED_CONSENTS.map((p) => (
        <Checkbox
          key={p}
          checked={checked[p]}
          invalid={missing}
          onChange={(value) => {
            setChecked({ ...checked, [p]: value });
            setMessage(null);
          }}
          label={t(`auth.consents.${p}.label`)}
          detail={t(`auth.consents.${p}.detail`, { version: versions[p] })}
        />
      ))}
    </AuthLayout>
  );
}
