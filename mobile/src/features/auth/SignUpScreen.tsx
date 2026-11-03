// Sign up, step 1 of 3: name, email, password. Checked on the phone first (the server checks
// again); a register error about one of these fields comes back here, under that field.
import React, { useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';

import { Button, TextField, type TextFieldRef } from '@/components';
import type { AuthScreenProps } from '@/navigation/types';

import { AuthLayout } from './AuthLayout';
import { type AuthField, MIN_PASSWORD_LENGTH, looksLikeEmail } from './service';
import { useAuth } from './store';

export function SignUpScreen({ navigation }: AuthScreenProps<'SignUp'>) {
  const { t } = useTranslation();
  const draft = useAuth((s) => s.draft);
  const problem = useAuth((s) => s.problem);
  const [name, setName] = useState(draft.displayName);
  const [email, setEmail] = useState(draft.email);
  const [password, setPassword] = useState(draft.password);
  const [errors, setErrors] = useState<Partial<Record<AuthField, string>>>({});
  // A register error about these fields arrives after this screen was left, so follow it.
  useEffect(() => {
    if (problem?.field) setErrors({ [problem.field]: t(`auth.error.${problem.key}`, problem.params) });
  }, [problem, t]);
  const emailRef = useRef<TextFieldRef>(null);
  const passwordRef = useRef<TextFieldRef>(null);

  // An error goes away as soon as its field is edited.
  const edit = (field: AuthField, set: (v: string) => void) => (value: string) => {
    set(value);
    if (errors[field]) setErrors({ ...errors, [field]: undefined });
  };

  const next = () => {
    const found: Partial<Record<AuthField, string>> = {};
    if (!name.trim()) found.displayName = t('auth.error.invalid.displayName');
    if (!looksLikeEmail(email)) found.email = t('auth.error.invalid.email');
    if (password.length < MIN_PASSWORD_LENGTH) found.password = t('auth.error.passwordShort', { min: MIN_PASSWORD_LENGTH });
    setErrors(found);
    if (Object.keys(found).length) return;
    useAuth.getState().setProblem(null);
    useAuth.getState().updateDraft({ displayName: name.trim(), email: email.trim(), password });
    navigation.navigate('AgeGate');
  };

  return (
    <AuthLayout
      title={t('auth.signUp.title')}
      subtitle={t('auth.signUp.subtitle')}
      actions={<Button block label={t('auth.continue')} onPress={next} />}
    >
      <TextField
        label={t('auth.field.name')}
        value={name}
        onChangeText={edit('displayName', setName)}
        error={errors.displayName}
        autoComplete="name"
        textContentType="name"
        returnKeyType="next"
        maxLength={60}
        onSubmitEditing={() => emailRef.current?.focus()}
      />
      <TextField
        ref={emailRef}
        label={t('auth.field.email')}
        value={email}
        onChangeText={edit('email', setEmail)}
        error={errors.email}
        autoCapitalize="none"
        autoCorrect={false}
        autoComplete="email"
        keyboardType="email-address"
        textContentType="emailAddress"
        returnKeyType="next"
        maxLength={254}
        onSubmitEditing={() => passwordRef.current?.focus()}
      />
      <TextField
        ref={passwordRef}
        label={t('auth.field.password')}
        help={t('auth.field.passwordHelp', { min: MIN_PASSWORD_LENGTH })}
        value={password}
        onChangeText={edit('password', setPassword)}
        error={errors.password}
        secureTextEntry
        autoComplete="new-password"
        textContentType="newPassword"
        returnKeyType="done"
        maxLength={256}
        onSubmitEditing={next}
      />
    </AuthLayout>
  );
}
