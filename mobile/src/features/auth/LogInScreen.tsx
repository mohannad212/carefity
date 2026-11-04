// Log in with email and password, and "Forgot password?" (prd/08 §2). A wrong email or password
// gets one message that doesn't say which was wrong (prd/02 §4.4).
import React, { useRef, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { track } from '@/analytics/posthog';
import { Button, TextField, type TextFieldRef } from '@/components';
import type { AuthScreenProps } from '@/navigation/types';

import { AuthLayout } from './AuthLayout';
import { describeAuthError, forgotPassword, logIn, looksLikeEmail } from './service';
import { authDeps, signedIn } from './store';

export function LogInScreen({ navigation, route }: AuthScreenProps<'LogIn'>) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [email, setEmail] = useState(route.params?.email ?? '');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const [emailError, setEmailError] = useState<string | null>(null);
  const passwordRef = useRef<TextFieldRef>(null);

  const submit = async () => {
    if (!looksLikeEmail(email)) {
      setEmailError(t('auth.error.invalid.email'));
      return;
    }
    setEmailError(null);
    setMessage(null);
    setBusy(true);
    try {
      await logIn(authDeps, email, password);
      track('login_completed', { method: 'email' });
      await signedIn(queryClient);
    } catch (error) {
      const problem = describeAuthError(error);
      setMessage(t(`auth.error.${problem.key}`, problem.params));
    } finally {
      setBusy(false);
    }
  };

  return (
    <AuthLayout
      title={t('auth.logIn.title')}
      message={message}
      actions={
        <>
          <Button block busy={busy} label={t('auth.logIn.submit')} onPress={submit} />
          <Button block variant="ghost" label={t('auth.logIn.forgot')} onPress={() => navigation.navigate('ForgotPassword', { email })} />
        </>
      }
    >
      <TextField
        label={t('auth.field.email')}
        value={email}
        onChangeText={(v) => { setEmail(v); setEmailError(null); }}
        error={emailError}
        autoCapitalize="none"
        autoCorrect={false}
        autoComplete="email"
        keyboardType="email-address"
        textContentType="username"
        returnKeyType="next"
        onSubmitEditing={() => passwordRef.current?.focus()}
      />
      <TextField
        ref={passwordRef}
        label={t('auth.field.password')}
        value={password}
        onChangeText={setPassword}
        secureTextEntry
        autoComplete="current-password"
        textContentType="password"
        returnKeyType="go"
        onSubmitEditing={submit}
      />
    </AuthLayout>
  );
}

export function ForgotPasswordScreen({ route }: AuthScreenProps<'ForgotPassword'>) {
  const { t } = useTranslation();
  const [email, setEmail] = useState(route.params?.email ?? '');
  const [busy, setBusy] = useState(false);
  const [sentTo, setSentTo] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const send = async () => {
    if (!looksLikeEmail(email)) {
      setError(t('auth.error.invalid.email'));
      return;
    }
    setError(null);
    setMessage(null);
    setBusy(true);
    try {
      await forgotPassword(authDeps, email);
      setSentTo(email.trim());
    } catch (e) {
      setMessage(t(`auth.error.${describeAuthError(e).key}`));
    } finally {
      setBusy(false);
    }
  };

  if (sentTo) {
    return <AuthLayout title={t('auth.forgot.sentTitle')} subtitle={t('auth.forgot.sentBody', { email: sentTo })} actions={null} />;
  }
  return (
    <AuthLayout
      title={t('auth.forgot.title')}
      subtitle={t('auth.forgot.subtitle')}
      message={message}
      actions={<Button block busy={busy} label={t('auth.forgot.send')} onPress={send} />}
    >
      <TextField
        label={t('auth.field.email')}
        value={email}
        onChangeText={(v) => { setEmail(v); setError(null); }}
        error={error}
        autoCapitalize="none"
        autoCorrect={false}
        autoComplete="email"
        keyboardType="email-address"
        returnKeyType="send"
        onSubmitEditing={send}
      />
    </AuthLayout>
  );
}
