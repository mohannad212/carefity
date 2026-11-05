// The training profile form (M5 decision 3): Settings → Training profile, and Train's "Set up
// my plan". It stands in for the onboarding chat (M6), which replaces the entry point and
// keeps this form. Goal, experience, days and minutes, where and with what, daily activity,
// and the body numbers the energy formula needs (height, weight, sex). Saving with no plan yet
// builds one; saving a change the server says affects the plan offers a rebuild on Train.
import React, { useEffect, useState } from 'react';
import { ScrollView, View } from 'react-native';
import { useQueryClient } from '@tanstack/react-query';
import { useTranslation } from 'react-i18next';

import { type Profile, type ProfileIn, useActivePlan, useMe, useProfile } from '@/api/endpoints';
import { AppText, Button, Checkbox, Chips, Screen, SkeletonList, Stepper, TextField } from '@/components';
import { formatDecimal, parseDecimal } from '@/format/numbers';
import type { AppScreenProps } from '@/navigation/types';
import { useTheme } from '@/theme';

import { planErrorText } from './messages';
import { type Sex, buildPlan, saveProfile } from './service';
import { useTrain } from './store';

type Goal = ProfileIn['goal'];
type Experience = ProfileIn['experience'];
type Location = ProfileIn['training_location'];
type Activity = ProfileIn['activity_level'];
type Equipment = NonNullable<ProfileIn['equipment']>[number];

const GOALS: Goal[] = ['lose_fat', 'build_muscle', 'recomp', 'get_fit', 'maintain'];
const EXPERIENCES: Experience[] = ['none', 'beginner', 'intermediate', 'advanced'];
const LOCATIONS: Location[] = ['gym', 'home', 'both'];
const ACTIVITIES: Activity[] = ['sedentary', 'light', 'moderate', 'active', 'very_active'];
const EQUIPMENT: Equipment[] = ['dumbbells', 'kettlebell', 'bands', 'bench', 'pull_up_bar', 'barbell', 'rack', 'machines',
                                'cables', 'bike', 'rower'];

interface FormState {
  goal: Goal;
  experience: Experience;
  days: number;
  minutes: number;
  location: Location;
  equipment: Equipment[];
  activity: Activity;
  height: string;
  weight: string;
  targetWeight: string;
  sex: Sex | 'unstated';
}

const initial = (profile: Profile | null | undefined, height: number | null | undefined, sex: Sex | null | undefined): FormState => ({
  goal: profile?.goal ?? 'get_fit',
  experience: profile?.experience ?? 'beginner',
  days: profile?.training_days_per_week ?? 3,
  minutes: profile?.session_minutes ?? 45,
  location: profile?.training_location ?? 'gym',
  equipment: (profile?.equipment ?? []) as Equipment[],
  activity: profile?.activity_level ?? 'light',
  height: height != null ? formatDecimal(height) : '',
  weight: '',
  targetWeight: profile?.target_weight_kg != null ? formatDecimal(profile.target_weight_kg) : '',
  sex: sex ?? 'unstated',
});

export function ProfileScreen({ navigation }: AppScreenProps<'TrainingProfile'>) {
  const { t } = useTranslation();
  const { spacing } = useTheme();
  const queryClient = useQueryClient();
  const me = useMe();
  const profile = useProfile();
  const plan = useActivePlan();
  const setRebuild = useTrain((s) => s.setRebuildSuggested);
  const [form, setForm] = useState<FormState | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [invalid, setInvalid] = useState<Partial<Record<'height' | 'weight' | 'targetWeight', string>>>({});

  const loaded = profile.isFetched && me.data != null;
  useEffect(() => {
    if (loaded && form == null) setForm(initial(profile.data, me.data?.user.height_cm, me.data?.user.sex));
  }, [loaded, form, profile.data, me.data]);

  if (!form) {
    return <Screen><View style={{ paddingVertical: spacing.lg }}><SkeletonList rows={6} /></View></Screen>;
  }

  const set = <K extends keyof FormState>(key: K, value: FormState[K]) => setForm((f) => (f ? { ...f, [key]: value } : f));
  const hasPlan = plan.data != null;
  const firstTime = profile.data == null;

  const submit = async () => {
    const height = parseDecimal(form.height);
    const weight = form.weight.trim() === '' ? null : parseDecimal(form.weight);
    const target = form.targetWeight.trim() === '' ? null : parseDecimal(form.targetWeight);
    const problems: typeof invalid = {};
    if (height == null || height < 100 || height > 250) problems.height = t('profileForm.invalidHeight');
    if (form.weight.trim() !== '' && (weight == null || weight < 25 || weight > 350)) problems.weight = t('profileForm.invalidWeight');
    if (firstTime && weight == null && !problems.weight) problems.weight = t('profileForm.needWeight');
    if (form.targetWeight.trim() !== '' && (target == null || target < 30 || target > 300)) problems.targetWeight = t('profileForm.invalidTarget');
    setInvalid(problems);
    if (Object.keys(problems).length > 0) return;
    setBusy(true);
    setError(null);
    let saved = false;
    try {
      const result = await saveProfile(queryClient, {
        profile: {
          goal: form.goal, experience: form.experience, training_days_per_week: form.days, session_minutes: form.minutes,
          training_location: form.location, equipment: form.equipment, activity_level: form.activity,
          target_weight_kg: target, target_date: profile.data?.target_date ?? null,
          training_weekdays: profile.data?.training_weekdays ?? null,
          coaching_style: (profile.data?.coaching_style as ProfileIn['coaching_style']) ?? 'balanced',
          diet_pattern: (profile.data?.diet_pattern as ProfileIn['diet_pattern']) ?? null,
        },
        height_cm: height, sex: form.sex === 'unstated' ? null : form.sex, weight_kg: weight,
      });
      saved = true;
      if (!hasPlan) await buildPlan(queryClient, 'onboarding');
      else setRebuild(result.plan_update_suggested);
      navigation.goBack();
    } catch (e) {
      setError(saved ? planErrorText(t, e) : t('profileForm.saveError'));
    } finally {
      setBusy(false);
    }
  };

  const options = <T extends string>(values: readonly T[], group: string) =>
    values.map((value) => ({ value, label: t(`profileForm.${group}.${value}`) }));

  return (
    <Screen>
      <ScrollView contentContainerStyle={{ gap: spacing.xl, paddingVertical: spacing.lg }} keyboardShouldPersistTaps="handled">
        <View style={{ gap: spacing.xs }}>
          <AppText variant="title" accessibilityRole="header">{t('profileForm.title')}</AppText>
          <AppText variant="body" color="onSurfaceMuted">{t('profileForm.intro')}</AppText>
        </View>

        <Field label={t('profileForm.goal')}>
          <Chips label={t('profileForm.goal')} options={options(GOALS, 'goals')} value={form.goal} onChange={(v) => set('goal', v)} />
        </Field>
        <Field label={t('profileForm.experience')}>
          <Chips label={t('profileForm.experience')} options={options(EXPERIENCES, 'experiences')} value={form.experience}
                 onChange={(v) => set('experience', v)} />
        </Field>
        <Stepper label={t('profileForm.days')} value={form.days} onChange={(v) => set('days', v ?? 1)} step={1} min={1} max={7} />
        <Stepper label={t('profileForm.minutes')} value={form.minutes} onChange={(v) => set('minutes', v ?? 15)} step={15} min={15} max={180}
                 format={(n) => t('profileForm.minutesValue', { n })} />
        <Field label={t('profileForm.location')}>
          <Chips label={t('profileForm.location')} options={options(LOCATIONS, 'locations')} value={form.location}
                 onChange={(v) => set('location', v)} />
        </Field>
        {/* A gym user gets every piece of equipment (engine/service.py), so the list only matters at home. */}
        {form.location !== 'gym' && (
          <Field label={t('profileForm.equipment')} help={t('profileForm.equipmentHelp')}>
            {EQUIPMENT.map((e) => (
              <Checkbox key={e} label={t(`profileForm.equipments.${e}`)} checked={form.equipment.includes(e)}
                        onChange={(on) => set('equipment', on ? [...form.equipment, e] : form.equipment.filter((x) => x !== e))} />
            ))}
          </Field>
        )}
        <Field label={t('profileForm.activity')}>
          <Chips label={t('profileForm.activity')} options={options(ACTIVITIES, 'activities')} value={form.activity}
                 onChange={(v) => set('activity', v)} />
        </Field>

        <Field label={t('profileForm.body')}>
          <TextField label={t('profileForm.height')} value={form.height} onChangeText={(v) => set('height', v)}
                     keyboardType="decimal-pad" error={invalid.height ?? null} />
          <TextField label={t('profileForm.weight')} value={form.weight} onChangeText={(v) => set('weight', v)}
                     keyboardType="decimal-pad" error={invalid.weight ?? null}
                     help={firstTime ? undefined : t('profileForm.weightHelp')} />
          <TextField label={t('profileForm.targetWeight')} value={form.targetWeight} onChangeText={(v) => set('targetWeight', v)}
                     keyboardType="decimal-pad" error={invalid.targetWeight ?? null} />
          <Chips label={t('profileForm.sex')} options={options(['female', 'male', 'unstated'] as const, 'sexes')} value={form.sex}
                 onChange={(v) => set('sex', v)} />
        </Field>

        {error ? <AppText variant="body" color="danger" accessibilityLiveRegion="polite">{error}</AppText> : null}
        <Button block busy={busy} label={hasPlan ? t('profileForm.save') : t('profileForm.saveAndBuild')} onPress={() => void submit()} />
      </ScrollView>
    </Screen>
  );
}

function Field({ label, help, children }: { label: string; help?: string; children: React.ReactNode }) {
  const { spacing } = useTheme();
  return (
    <View style={{ gap: spacing.sm }}>
      <AppText variant="label" accessibilityRole="header">{label}</AppText>
      {help ? <AppText variant="caption" color="onSurfaceMuted">{help}</AppText> : null}
      {children}
    </View>
  );
}
